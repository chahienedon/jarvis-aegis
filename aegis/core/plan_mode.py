"""Plan Mode — read-only analysis before coding.

Inspired by Claude Code's /plan mode and Codex's /plan mode.
When active, the agent analyzes the task, reads relevant files, and produces
a structured plan WITHOUT making any file changes or running destructive commands.

Usage:
    from core.plan_mode import PlanMode
    pm = PlanMode(base_dir)
    plan = await pm.create_plan(task, brain)
    # plan contains steps, files_to_modify, risks, estimated effort
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.plan_mode")

PLAN_PROMPT_TEMPLATE = """You are in PLAN MODE — read-only analysis. Do NOT write code or make changes.
Analyze the task and produce a structured plan.

Task: {task}

Respond with a JSON object (no markdown fences) containing:
{{
  "summary": "One-paragraph overview of the approach",
  "steps": [
    {{"id": 1, "description": "What to do", "files": ["file.py"], "risk": "low|medium|high", "estimated_seconds": 30}}
  ],
  "files_to_modify": ["list", "of", "files"],
  "files_to_create": ["new", "files"],
  "dependencies": ["pip packages or tools needed"],
  "risks": ["potential issues or caveats"],
  "estimated_total_seconds": 120,
  "confidence": 0.85
}}

Be specific about file paths, function names, and concrete changes.
Base your analysis on the project context below.
"""


@dataclass
class PlanStep:
    id: int
    description: str
    files: List[str] = field(default_factory=list)
    risk: str = "low"
    estimated_seconds: int = 30
    status: str = "pending"


@dataclass
class Plan:
    task: str
    summary: str = ""
    steps: List[PlanStep] = field(default_factory=list)
    files_to_modify: List[str] = field(default_factory=list)
    files_to_create: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    risks: List[str] = field(default_factory=list)
    estimated_total_seconds: int = 0
    confidence: float = 0.5
    created_at: float = 0.0
    approved: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["steps"] = [asdict(s) for s in self.steps]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Plan":
        steps = [PlanStep(**s) for s in data.get("steps", [])]
        return cls(
            task=data.get("task", ""),
            summary=data.get("summary", ""),
            steps=steps,
            files_to_modify=data.get("files_to_modify", []),
            files_to_create=data.get("files_to_create", []),
            dependencies=data.get("dependencies", []),
            risks=data.get("risks", []),
            estimated_total_seconds=data.get("estimated_total_seconds", 0),
            confidence=data.get("confidence", 0.5),
            created_at=data.get("created_at", 0.0),
            approved=data.get("approved", False),
        )


class PlanMode:
    """Manages plan creation, storage, and approval."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.plans_dir = self.base_dir / "memory" / "plans"
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self._active_plan: Optional[Plan] = None

    @property
    def active_plan(self) -> Optional[Plan]:
        return self._active_plan

    def set_active(self, plan: Plan) -> None:
        self._active_plan = plan

    def clear_active(self) -> None:
        self._active_plan = None

    async def create_plan(self, task: str, brain: Any) -> Plan:
        """Use the LLM to create a read-only plan for the given task.

        Calls brain.generate() directly to avoid infinite recursion since
        handle_request routes plan_mode back here.
        """
        prompt = PLAN_PROMPT_TEMPLATE.format(task=task)
        try:
            raw = await brain.generate(prompt, system="You are a planning assistant. Respond only with valid JSON.")
            plan = self._parse_plan_response(task, raw)
        except Exception as exc:
            logger.warning("Plan generation failed: %s", exc)
            plan = Plan(
                task=task,
                summary=f"Plan generation failed: {exc}. Proceeding with manual analysis.",
                created_at=time.time(),
            )
        plan.created_at = time.time()
        self._active_plan = plan
        self._save_plan(plan)
        return plan

    def approve_plan(self) -> bool:
        if self._active_plan:
            self._active_plan.approved = True
            self._save_plan(self._active_plan)
            logger.info("Plan approved for: %s", self._active_plan.task[:80])
            return True
        return False

    def reject_plan(self) -> bool:
        if self._active_plan:
            self._active_plan.approved = False
            self._active_plan = None
            return True
        return False

    def list_plans(self, limit: int = 20) -> List[Dict[str, Any]]:
        plans = []
        for p in sorted(self.plans_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                plans.append({
                    "id": p.stem,
                    "task": data.get("task", "")[:100],
                    "summary": data.get("summary", "")[:200],
                    "steps": len(data.get("steps", [])),
                    "approved": data.get("approved", False),
                    "created_at": data.get("created_at", 0),
                    "confidence": data.get("confidence", 0),
                })
            except Exception:
                continue
        return plans

    def get_plan(self, plan_id: str) -> Optional[Plan]:
        path = self.plans_dir / f"{plan_id}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return Plan.from_dict(data)
        return None

    def _save_plan(self, plan: Plan) -> None:
        plan_id = f"plan_{int(plan.created_at * 1000)}"
        path = self.plans_dir / f"{plan_id}.json"
        path.write_text(json.dumps(plan.to_dict(), indent=2, default=str), encoding="utf-8")

    def _parse_plan_response(self, task: str, raw: str) -> Plan:
        """Parse LLM response into a Plan, handling markdown fences."""
        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return Plan(
                task=task,
                summary=raw[:500],
                created_at=time.time(),
            )
        steps = []
        for s in data.get("steps", []):
            steps.append(PlanStep(
                id=s.get("id", 0),
                description=s.get("description", ""),
                files=s.get("files", []),
                risk=s.get("risk", "low"),
                estimated_seconds=s.get("estimated_seconds", 30),
            ))
        return Plan(
            task=task,
            summary=data.get("summary", ""),
            steps=steps,
            files_to_modify=data.get("files_to_modify", []),
            files_to_create=data.get("files_to_create", []),
            dependencies=data.get("dependencies", []),
            risks=data.get("risks", []),
            estimated_total_seconds=data.get("estimated_total_seconds", 0),
            confidence=data.get("confidence", 0.5),
            created_at=time.time(),
        )
