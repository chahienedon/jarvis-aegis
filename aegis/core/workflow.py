"""Workflow Engine — complex multi-step workflows with conditions and branching.

A Workflow is a directed graph of Steps. Each step can:
- Execute code via the brain
- Branch based on output (conditional)
- Require approval gates
- Loop or retry on failure
"""
import json
import time
import uuid
import logging
from pathlib import Path
from typing import Optional, List, Dict, Any, Callable
from dataclasses import dataclass, field, asdict
from enum import Enum

logger = logging.getLogger(__name__)


class StepType(str, Enum):
    EXECUTE = "execute"
    CONDITION = "condition"
    APPROVAL = "approval"
    PARALLEL = "parallel"
    LOOP = "loop"
    SCRIPT = "script"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    WAITING_APPROVAL = "waiting_approval"
    SKIPPED = "skipped"


@dataclass
class WorkflowStep:
    id: str = ""
    name: str = ""
    step_type: str = StepType.EXECUTE.value
    command: str = ""
    condition: str = ""
    true_branch: str = ""
    false_branch: str = ""
    max_retries: int = 0
    timeout: int = 120
    requires_approval: bool = False
    status: str = StepStatus.PENDING.value
    result: str = ""
    error: str = ""
    retries: int = 0
    started_at: float = 0.0
    completed_at: float = 0.0
    next_step: str = ""

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:8]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Workflow:
    id: str = ""
    name: str = ""
    description: str = ""
    steps: List[WorkflowStep] = field(default_factory=list)
    variables: Dict[str, str] = field(default_factory=dict)
    status: str = "draft"
    current_step_id: str = ""
    created_at: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0
    execution_log: List[Dict[str, Any]] = field(default_factory=list)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:8]
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["steps"] = [s.to_dict() if isinstance(s, WorkflowStep) else s for s in self.steps]
        return d

    @property
    def current_step(self) -> Optional[WorkflowStep]:
        for s in self.steps:
            if s.id == self.current_step_id:
                return s
        return None

    @property
    def progress(self) -> float:
        if not self.steps:
            return 0.0
        done = sum(1 for s in self.steps if s.status in (StepStatus.COMPLETED.value, StepStatus.SKIPPED.value))
        return done / len(self.steps)


class WorkflowEngine:
    """Executes workflows step by step with branching and approval gates."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.workflows_dir = self.base_dir / "memory" / "workflows"
        self.workflows_dir.mkdir(parents=True, exist_ok=True)

    def _wf_path(self, wf_id: str) -> Path:
        return self.workflows_dir / f"{wf_id}.json"

    def _save(self, wf: Workflow):
        path = self._wf_path(wf.id)
        path.write_text(json.dumps(wf.to_dict(), indent=2, default=str), encoding="utf-8")

    def _load(self, wf_id: str) -> Optional[Workflow]:
        path = self._wf_path(wf_id)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        wf = Workflow(**{k: v for k, v in data.items() if k != "steps"})
        wf.steps = [WorkflowStep(**s) for s in data.get("steps", [])]
        wf.execution_log = data.get("execution_log", [])
        return wf

    def create(self, name: str, description: str = "",
               steps: Optional[List[Dict]] = None,
               variables: Optional[Dict[str, str]] = None) -> Workflow:
        wf = Workflow(name=name, description=description,
                      variables=variables or {})
        if steps:
            wf.steps = [WorkflowStep(**s) for s in steps]
        if wf.steps:
            wf.current_step_id = wf.steps[0].id
        self._save(wf)
        return wf

    def add_step(self, wf_id: str, step_data: Dict[str, Any]) -> Workflow:
        wf = self._load(wf_id)
        if not wf:
            raise ValueError(f"Workflow {wf_id} not found")
        step = WorkflowStep(**step_data)
        wf.steps.append(step)
        if not wf.current_step_id:
            wf.current_step_id = step.id
        self._save(wf)
        return wf

    def approve_step(self, wf_id: str, step_id: str) -> Workflow:
        wf = self._load(wf_id)
        if not wf:
            raise ValueError(f"Workflow {wf_id} not found")
        for s in wf.steps:
            if s.id == step_id and s.status == StepStatus.WAITING_APPROVAL.value:
                s.status = StepStatus.COMPLETED.value
                s.completed_at = time.time()
                wf.execution_log.append({
                    "step": s.id, "action": "approved",
                    "time": time.time()
                })
                break
        self._save(wf)
        return wf

    def execute_step(self, wf_id: str, step_id: str, brain) -> Workflow:
        wf = self._load(wf_id)
        if not wf:
            raise ValueError(f"Workflow {wf_id} not found")

        step = None
        for s in wf.steps:
            if s.id == step_id:
                step = s
                break
        if not step:
            raise ValueError(f"Step {step_id} not found")

        # Check approval gate
        if step.requires_approval and step.status != StepStatus.COMPLETED.value:
            step.status = StepStatus.WAITING_APPROVAL.value
            wf.execution_log.append({
                "step": step.id, "action": "awaiting_approval",
                "time": time.time()
            })
            self._save(wf)
            return wf

        # Execute
        step.status = StepStatus.RUNNING.value
        step.started_at = time.time()
        wf.status = "running"
        self._save(wf)

        try:
            # Substitute variables in command
            cmd = step.command
            for k, v in wf.variables.items():
                cmd = cmd.replace(f"{{{k}}}", v)

            if step.step_type == StepType.CONDITION.value:
                result = brain.run(cmd)
                output = result.get("output", "").strip().lower()
                step.result = output
                step.status = StepStatus.COMPLETED.value
                # Follow branch
                branch = step.true_branch if output in ("true", "yes", "1", "ok") else step.false_branch
                if branch:
                    wf.current_step_id = branch
                else:
                    # Find next step in order
                    idx = next((i for i, s in enumerate(wf.steps) if s.id == step.id), -1)
                    if idx + 1 < len(wf.steps):
                        wf.current_step_id = wf.steps[idx + 1].id

            elif step.step_type == StepType.EXECUTE.value:
                result = brain.run(cmd)
                step.result = result.get("output", "")
                step.status = StepStatus.COMPLETED.value
                # Find next step
                idx = next((i for i, s in enumerate(wf.steps) if s.id == step.id), -1)
                if step.next_step:
                    wf.current_step_id = step.next_step
                elif idx + 1 < len(wf.steps):
                    wf.current_step_id = wf.steps[idx + 1].id

            elif step.step_type == StepType.APPROVAL.value:
                step.status = StepStatus.WAITING_APPROVAL.value

            step.completed_at = time.time()
            wf.execution_log.append({
                "step": step.id, "action": "completed",
                "duration": step.completed_at - step.started_at,
                "time": time.time()
            })

        except Exception as e:
            step.error = str(e)
            if step.retries < step.max_retries:
                step.retries += 1
                step.status = StepStatus.PENDING.value
                wf.execution_log.append({
                    "step": step.id, "action": f"retry {step.retries}",
                    "error": str(e), "time": time.time()
                })
            else:
                step.status = StepStatus.FAILED.value
                wf.status = "failed"
                wf.execution_log.append({
                    "step": step.id, "action": "failed",
                    "error": str(e), "time": time.time()
                })

        # Check if workflow is complete
        all_done = all(s.status in (StepStatus.COMPLETED.value, StepStatus.SKIPPED.value,
                                     StepStatus.FAILED.value, StepStatus.WAITING_APPROVAL.value)
                       for s in wf.steps)
        if all_done:
            has_failed = any(s.status == StepStatus.FAILED.value for s in wf.steps)
            has_waiting = any(s.status == StepStatus.WAITING_APPROVAL.value for s in wf.steps)
            if has_failed:
                wf.status = "failed"
            elif has_waiting:
                wf.status = "awaiting_approval"
            else:
                wf.status = "completed"
                wf.completed_at = time.time()

        self._save(wf)
        return wf

    def get_workflow(self, wf_id: str) -> Optional[Workflow]:
        return self._load(wf_id)

    def list_workflows(self, limit: int = 20) -> List[Dict[str, Any]]:
        workflows = []
        for f in sorted(self.workflows_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                steps = data.get("steps", [])
                workflows.append({
                    "id": data.get("id"),
                    "name": data.get("name"),
                    "description": data.get("description"),
                    "status": data.get("status"),
                    "progress": sum(1 for s in steps if s.get("status") in ("completed", "skipped")) / max(len(steps), 1),
                    "steps_count": len(steps),
                    "created_at": data.get("created_at"),
                })
            except Exception:
                continue
        return workflows

    def delete_workflow(self, wf_id: str) -> bool:
        path = self._wf_path(wf_id)
        if path.exists():
            path.unlink()
            return True
        return False
