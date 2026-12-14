"""Autonomous tool development for Aegis.

Given a high-level goal, :class:`AutonomousAgent` asks the local model to
decompose it into the discrete tools required, reuses any that already exist in
the catalogue, and synthesizes + self-heals + saves the missing ones through the
:class:`~core.brain.Brain`. This lets Aegis *grow its own toolset* to accomplish
tasks it was never preloaded for.

The pipeline is:

1. :meth:`AutonomousAgent.plan` — model decomposes the goal into tool steps,
   flagging which map to existing tools.
2. :meth:`AutonomousAgent.build_missing` — every step without a reuse mapping is
   built via ``brain.handle_request`` (full synthesis + self-healing + save).
3. :meth:`AutonomousAgent.develop` — orchestrates the two and returns a report.

Building a tool never performs destructive actions on its own: synthesized code
runs through the executor's approval gate, and any control functions it calls
(:mod:`tools.sys_control`) fail closed without confirmation.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import List, Optional

from core.brain import Brain, BrainError
from core.memory import Memory
from core.tools_mgr import ToolsManager

logger = logging.getLogger("aegis.autonomy")


@dataclass
class PlanStep:
    """One tool the model deems necessary for the goal."""

    name: str
    task: str
    reuse: Optional[str] = None  # "module.function" to reuse, or None
    rationale: str = ""


@dataclass
class ToolBuildResult:
    """The outcome of realising a single :class:`PlanStep`."""

    step: PlanStep
    status: str  # "reused" | "built" | "failed"
    module: Optional[str] = None
    function: Optional[str] = None
    tool_path: Optional[str] = None
    output: str = ""
    error: Optional[str] = None


@dataclass
class AutonomyResult:
    """The full result of an autonomous development run."""

    goal: str
    steps: List[PlanStep] = field(default_factory=list)
    built: List[ToolBuildResult] = field(default_factory=list)
    summary: str = ""

    @property
    def reused(self) -> int:
        return sum(1 for b in self.built if b.status == "reused")

    @property
    def newly_built(self) -> int:
        return sum(1 for b in self.built if b.status == "built")

    @property
    def failed(self) -> int:
        return sum(1 for b in self.built if b.status == "failed")


class AutonomyError(Exception):
    """Raised when planning cannot produce a usable result."""


class AutonomousAgent:
    """Plans and self-builds the tools required to achieve a goal."""

    def __init__(
        self, brain: Brain, tools_manager: ToolsManager, memory: Memory
    ) -> None:
        """Initialise the agent.

        Args:
            brain: The reasoning core used for planning and tool synthesis.
            tools_manager: Registry used to discover existing tools.
            memory: Tool memory (passed through to the brain's reuse path).
        """
        self.brain = brain
        self.tools_manager = tools_manager
        self.memory = memory
        self._logger = logger

    # ------------------------------------------------------------------ #
    # Planning
    # ------------------------------------------------------------------ #
    def _plan_prompt(self, goal: str) -> str:
        """Build the user prompt asking the model to decompose *goal*."""
        return (
            f"Goal:\n{goal}\n\n"
            "You are the planner of a local system-administration engine. Break "
            "this goal into the MINIMAL set of discrete Python tools needed to "
            "achieve it. Reuse the tools listed in the system prompt whenever one "
            "already fits.\n"
            "Return ONLY a JSON array (no prose). Each element is an object:\n"
            '  {"name": "<snake_case_tool_name>",\n'
            '   "task": "<one precise, self-contained sentence a code generator '
            'could implement>",\n'
            '   "reuse": "<module.function to reuse, or null>",\n'
            '   "rationale": "<why this tool is needed>"}\n'
            "Keep it to at most 5 tools. Prefer reuse over new tools."
        )

    async def plan(self, goal: str) -> List[PlanStep]:
        """Ask the model to decompose *goal* into tool steps.

        Args:
            goal: The high-level objective.

        Returns:
            A list of :class:`PlanStep`. Falls back to a single step (the whole
            goal) if the model does not return usable JSON.

        Raises:
            BrainError: If the local model cannot be reached.
        """
        system = self.brain.build_system_prompt()
        raw = await self.brain.generate(self._plan_prompt(goal), system=system)
        steps = self._parse_plan(raw)
        if not steps:
            self._logger.warning(
                "Planner returned no usable steps; treating the whole goal as one tool."
            )
            steps = [PlanStep(name="goal_tool", task=goal, reuse=None)]
        self._logger.info("Planned %d step(s) for goal.", len(steps))
        return steps

    @staticmethod
    def _parse_plan(raw: str) -> List[PlanStep]:
        """Extract a list of :class:`PlanStep` from a model response.

        Tries each JSON-array candidate (a fenced block, then the outermost
        ``[...]`` span) until one parses, so a nested bracket in one candidate
        does not defeat parsing.
        """
        for block in AutonomousAgent._json_array_candidates(raw):
            try:
                data = json.loads(block)
            except json.JSONDecodeError:
                continue
            if isinstance(data, list):
                return AutonomousAgent._steps_from_list(data)
        return []

    @staticmethod
    def _steps_from_list(data: list) -> List[PlanStep]:
        """Build :class:`PlanStep` objects from a parsed JSON list."""
        steps: List[PlanStep] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            task = str(item.get("task") or item.get("description") or "").strip()
            if not task:
                continue
            reuse = item.get("reuse")
            reuse = (
                str(reuse).strip()
                if reuse and str(reuse).lower() != "null"
                else None
            )
            steps.append(
                PlanStep(
                    name=str(item.get("name") or "tool").strip(),
                    task=task,
                    reuse=reuse,
                    rationale=str(item.get("rationale") or "").strip(),
                )
            )
        return steps

    @staticmethod
    def _json_array_candidates(text: str):
        """Yield candidate JSON-array substrings, most-specific first."""
        fenced = re.search(r"```(?:json)?\s*(\[.*\])\s*```", text, re.DOTALL)
        if fenced:
            yield fenced.group(1)
        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end != -1 and end > start:
            yield text[start : end + 1]

    # ------------------------------------------------------------------ #
    # Building
    # ------------------------------------------------------------------ #
    async def build_missing(
        self, steps: List[PlanStep], approval_fn=input
    ) -> List[ToolBuildResult]:
        """Realise each step: reuse an existing tool or synthesize a new one.

        Args:
            steps: The plan produced by :meth:`plan`.
            approval_fn: Approval callback forwarded to the executor gate.

        Returns:
            A :class:`ToolBuildResult` per step.
        """
        results: List[ToolBuildResult] = []
        for step in steps:
            if step.reuse and self._reuse_exists(step.reuse):
                module, _, function = step.reuse.partition(".")
                self._logger.info("Step '%s' reuses %s.", step.name, step.reuse)
                results.append(
                    ToolBuildResult(
                        step=step,
                        status="reused",
                        module=module or None,
                        function=function or None,
                    )
                )
                continue

            self._logger.info("Building tool for step '%s': %s", step.name, step.task)
            try:
                req = await self.brain.handle_request(step.task, approval_fn=approval_fn)
            except BrainError as exc:
                results.append(
                    ToolBuildResult(step=step, status="failed", error=str(exc))
                )
                continue
            results.append(
                ToolBuildResult(
                    step=step,
                    status="built" if req.success else "failed",
                    module=req.tool_module,
                    function=req.tool_function,
                    tool_path=req.saved_tool_path,
                    output=req.output or "",
                    error=None if req.success else req.error,
                )
            )
        return results

    def _reuse_exists(self, reuse: str) -> bool:
        """Return True if a ``module.function`` reference matches a known tool."""
        module, _, function = reuse.partition(".")
        module = module.strip()
        function = function.strip()
        try:
            for tool in self.tools_manager.scan():
                if tool.module_name == module and (
                    not function or tool.name == function
                ):
                    return True
        except Exception as exc:  # pragma: no cover - scan is best-effort.
            self._logger.warning("Tool scan during reuse check failed: %s", exc)
        return False

    # ------------------------------------------------------------------ #
    # Orchestration
    # ------------------------------------------------------------------ #
    async def develop(self, goal: str, approval_fn=input) -> AutonomyResult:
        """Plan the goal, build/reuse every required tool, and report.

        Args:
            goal: The high-level objective.
            approval_fn: Approval callback forwarded to the executor gate.

        Returns:
            A fully-populated :class:`AutonomyResult`. Does not raise for expected
            build failures; those are captured per step. Raises only if the model
            is unreachable during planning.
        """
        self._logger.info("Autonomous development for goal: %s", goal)
        steps = await self.plan(goal)
        built = await self.build_missing(steps, approval_fn=approval_fn)
        result = AutonomyResult(goal=goal, steps=steps, built=built)
        result.summary = (
            f"{len(steps)} step(s): {result.newly_built} built, "
            f"{result.reused} reused, {result.failed} failed."
        )
        self._logger.info("Autonomy complete — %s", result.summary)
        return result


def format_autonomy_result(result: AutonomyResult) -> str:
    """Render an :class:`AutonomyResult` as a readable report block."""
    lines: List[str] = ["=" * 64, f"Goal     : {result.goal}", "-" * 64]
    for i, build in enumerate(result.built, 1):
        step = build.step
        badge = {"built": "[+] BUILT ", "reused": "[=] REUSED", "failed": "[!] FAILED"}.get(
            build.status, "[?]"
        )
        lines.append(f"{badge} {i}. {step.name} — {step.task}")
        if build.status == "reused" and build.module:
            lines.append(f"        reuses: {build.module}.{build.function or ''}")
        if build.tool_path:
            lines.append(f"        saved : {build.tool_path}")
        if build.error:
            lines.append(f"        error : {build.error.strip()[:200]}")
    lines.append("-" * 64)
    lines.append(result.summary)
    lines.append("=" * 64)
    return "\n".join(lines)
