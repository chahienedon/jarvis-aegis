"""Multi-agent orchestration for Aegis.

Agents:
- Supervisor: plans and decomposes tasks, assigns to specialists
- Planner: creates step-by-step execution plans
- Coder: writes and edits code
- Reviewer: reviews code quality and suggests improvements
- Synthesizer: combines results into final output

The orchestrator manages the flow:
    Supervisor → Planner → Coder(s) → Reviewer → Synthesizer
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.agents")


class AgentRole(str, Enum):
    SUPERVISOR = "supervisor"
    PLANNER = "planner"
    CODER = "coder"
    REVIEWER = "reviewer"
    SYNTHESIZER = "synthesizer"


@dataclass
class AgentStep:
    id: int
    role: AgentRole
    description: str
    status: str = "pending"
    input_data: Optional[str] = None
    output: Optional[str] = None
    error: Optional[str] = None
    tool_used: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role.value,
            "description": self.description,
            "status": self.status,
            "input_data": self.input_data[:300] if self.input_data else None,
            "output": self.output[:500] if self.output else None,
            "error": self.error,
            "tool_used": self.tool_used,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }


@dataclass
class ExecutionPlan:
    task: str
    steps: List[AgentStep] = field(default_factory=list)
    status: str = "planning"
    final_result: Optional[str] = None
    created_at: str = ""
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "steps": [s.to_dict() for s in self.steps],
            "status": self.status,
            "final_result": self.final_result[:1000] if self.final_result else None,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


class BaseAgent:
    """Base class for all agents."""

    def __init__(self, role: AgentRole, brain: Any) -> None:
        self.role = role
        self.brain = brain

    async def execute(self, prompt: str, context: str = "") -> str:
        system = self._system_prompt()
        full_prompt = prompt
        if context:
            full_prompt = f"Context:\n{context}\n\nTask:\n{prompt}"
        try:
            return await self.brain.generate(full_prompt, system=system)
        except Exception as e:
            logger.error("Agent %s error: %s", self.role.value, e)
            return f"Error: {e}"

    def _system_prompt(self) -> str:
        return f"You are a {self.role.value} agent in the Aegis system."


class SupervisorAgent(BaseAgent):
    def __init__(self, brain: Any) -> None:
        super().__init__(AgentRole.SUPERVISOR, brain)

    async def decompose(self, task: str) -> List[Dict[str, str]]:
        system = (
            "You are the Supervisor agent. Analyze the task and decompose it into "
            "ordered steps. Each step should have a 'role' (planner/coder/reviewer/synthesizer) "
            "and a 'description'. Return a JSON array of steps. Example:\n"
            '[{"role":"planner","description":"Plan the approach"},'
            '{"role":"coder","description":"Implement the solution"},'
            '{"role":"reviewer","description":"Review the code"},'
            '{"role":"synthesizer","description":"Compile final result"}]'
        )
        response = await self.execute(task, context=system)
        try:
            # Try to extract JSON from the response
            start = response.find("[")
            end = response.rfind("]") + 1
            if start >= 0 and end > start:
                return json.loads(response[start:end])
        except json.JSONDecodeError:
            pass
        # Default plan
        return [
            {"role": "planner", "description": f"Plan approach for: {task[:100]}"},
            {"role": "coder", "description": "Implement the solution"},
            {"role": "reviewer", "description": "Review and verify"},
            {"role": "synthesizer", "description": "Compile final result"},
        ]


class PlannerAgent(BaseAgent):
    def __init__(self, brain: Any) -> None:
        super().__init__(AgentRole.PLANNER, brain)

    def _system_prompt(self) -> str:
        return (
            "You are the Planner agent. Create a detailed step-by-step plan for the given task. "
            "Be specific about what code to write, what files to modify, and what tests to run."
        )


class CoderAgent(BaseAgent):
    def __init__(self, brain: Any) -> None:
        super().__init__(AgentRole.CODER, brain)

    def _system_prompt(self) -> str:
        return (
            "You are the Coder agent. Write clean, well-structured Python code. "
            "Include proper error handling, docstrings, and follow PEP 8. "
            "Output only the code, no explanations."
        )


class ReviewerAgent(BaseAgent):
    def __init__(self, brain: Any) -> None:
        super().__init__(AgentRole.REVIEWER, brain)

    def _system_prompt(self) -> str:
        return (
            "You are the Reviewer agent. Review the code for bugs, security issues, "
            "performance problems, and style violations. Provide specific suggestions for improvement. "
            "Rate the code quality from 1-10."
        )


class SynthesizerAgent(BaseAgent):
    def __init__(self, brain: Any) -> None:
        super().__init__(AgentRole.SYNTHESIZER, brain)

    def _system_prompt(self) -> str:
        return (
            "You are the Synthesizer agent. Combine all intermediate results into a "
            "clear, concise final answer. Include the key code, any important notes, "
            "and verification steps."
        )


class MultiAgentOrchestrator:
    """Orchestrates multiple agents to complete complex tasks."""

    def __init__(self, brain: Any) -> None:
        self.brain = brain
        self.supervisor = SupervisorAgent(brain)
        self.planner = PlannerAgent(brain)
        self.coder = CoderAgent(brain)
        self.reviewer = ReviewerAgent(brain)
        self.synthesizer = SynthesizerAgent(brain)
        self._agents = {
            AgentRole.PLANNER: self.planner,
            AgentRole.CODER: self.coder,
            AgentRole.REVIEWER: self.reviewer,
            AgentRole.SYNTHESIZER: self.synthesizer,
        }

    async def execute(self, task: str) -> ExecutionPlan:
        from datetime import datetime
        plan = ExecutionPlan(
            task=task,
            created_at=datetime.now().isoformat(),
            status="planning",
        )

        # Step 1: Supervisor decomposes the task
        logger.info("Supervisor decomposing task...")
        raw_steps = await self.supervisor.decompose(task)

        # Build execution plan
        for i, step_def in enumerate(raw_steps):
            role_str = step_def.get("role", "coder")
            try:
                role = AgentRole(role_str)
            except ValueError:
                role = AgentRole.CODER
            plan.steps.append(AgentStep(
                id=i + 1,
                role=role,
                description=step_def.get("description", ""),
            ))

        plan.status = "executing"
        context_accumulator = f"Original task: {task}\n"

        # Step 2: Execute each step
        for step in plan.steps:
            logger.info("Step %d [%s]: %s", step.id, step.role.value, step.description[:60])
            step.status = "running"
            step.started_at = datetime.now().isoformat()

            agent = self._agents.get(step.role, self.coder)
            step.input_data = context_accumulator

            try:
                output = await agent.execute(step.description, context=context_accumulator)
                step.output = output
                step.status = "completed"
                context_accumulator += f"\n--- Step {step.id} ({step.role.value}) ---\n{output[:1000]}\n"
            except Exception as e:
                step.error = str(e)
                step.status = "failed"
                logger.error("Step %d failed: %s", step.id, e)

            step.completed_at = datetime.now().isoformat()

        # Step 3: Synthesize final result
        plan.status = "synthesizing"
        try:
            final = await self.synthesizer.execute(
                f"Synthesize the results of all steps for: {task}",
                context=context_accumulator,
            )
            plan.final_result = final
            plan.status = "completed"
        except Exception as e:
            plan.final_result = f"Synthesis failed: {e}"
            plan.status = "completed_with_errors"

        plan.completed_at = datetime.now().isoformat()
        return plan
