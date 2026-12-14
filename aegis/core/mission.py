"""Mission Mode — complex goals broken into plans with approval gates.

A Mission is a high-level goal decomposed into ordered Steps.
Each step requires explicit user approval before execution.
Steps can be approved, rejected, or modified interactively.
"""
import json
import time
import uuid
from pathlib import Path
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field, asdict
from enum import Enum


class StepStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"


class MissionStatus(str, Enum):
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Step:
    id: str = ""
    title: str = ""
    description: str = ""
    command: str = ""
    status: str = StepStatus.PENDING.value
    result: str = ""
    error: str = ""
    approved_by_user: bool = False
    created_at: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:8]
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Mission:
    id: str = ""
    goal: str = ""
    steps: List[Step] = field(default_factory=list)
    status: str = MissionStatus.PLANNING.value
    result: str = ""
    created_at: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0
    current_step_index: int = 0

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:8]
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["steps"] = [s.to_dict() if isinstance(s, Step) else s for s in self.steps]
        return d

    @property
    def progress(self) -> float:
        if not self.steps:
            return 0.0
        done = sum(1 for s in self.steps if s.status in (StepStatus.COMPLETED.value, StepStatus.SKIPPED.value))
        return done / len(self.steps)

    @property
    def current_step(self) -> Optional[Step]:
        if self.current_step_index < len(self.steps):
            return self.steps[self.current_step_index]
        return None


class MissionManager:
    """Manages missions with plan generation and step execution."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.missions_dir = self.base_dir / "memory" / "missions"
        self.missions_dir.mkdir(parents=True, exist_ok=True)
        self._active_mission: Optional[Mission] = None

    def _mission_path(self, mission_id: str) -> Path:
        return self.missions_dir / f"{mission_id}.json"

    def _save(self, mission: Mission):
        path = self._mission_path(mission.id)
        path.write_text(json.dumps(mission.to_dict(), indent=2, default=str), encoding="utf-8")

    def _load(self, mission_id: str) -> Optional[Mission]:
        path = self._mission_path(mission_id)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        mission = Mission(**{k: v for k, v in data.items() if k != "steps"})
        mission.steps = [Step(**s) for s in data.get("steps", [])]
        return mission

    def create_mission(self, goal: str) -> Mission:
        mission = Mission(goal=goal, status=MissionStatus.PLANNING.value)
        self._active_mission = mission
        self._save(mission)
        return mission

    def set_steps(self, mission_id: str, steps: List[Dict[str, str]]) -> Mission:
        mission = self._load(mission_id)
        if not mission:
            raise ValueError(f"Mission {mission_id} not found")
        mission.steps = [Step(
            title=s.get("title", ""),
            description=s.get("description", ""),
            command=s.get("command", ""),
        ) for s in steps]
        mission.status = MissionStatus.AWAITING_APPROVAL.value
        self._save(mission)
        return mission

    def approve_step(self, mission_id: str, step_id: str) -> Mission:
        mission = self._load(mission_id)
        if not mission:
            raise ValueError(f"Mission {mission_id} not found")
        for step in mission.steps:
            if step.id == step_id:
                step.status = StepStatus.APPROVED.value
                step.approved_by_user = True
                break
        self._save(mission)
        return mission

    def reject_step(self, mission_id: str, step_id: str, reason: str = "") -> Mission:
        mission = self._load(mission_id)
        if not mission:
            raise ValueError(f"Mission {mission_id} not found")
        for step in mission.steps:
            if step.id == step_id:
                step.status = StepStatus.REJECTED.value
                step.error = reason
                break
        self._save(mission)
        return mission

    def approve_all(self, mission_id: str) -> Mission:
        mission = self._load(mission_id)
        if not mission:
            raise ValueError(f"Mission {mission_id} not found")
        for step in mission.steps:
            if step.status == StepStatus.PENDING.value:
                step.status = StepStatus.APPROVED.value
                step.approved_by_user = True
        mission.status = MissionStatus.RUNNING.value
        self._save(mission)
        return mission

    def execute_step(self, mission_id: str, step_id: str, brain) -> Mission:
        mission = self._load(mission_id)
        if not mission:
            raise ValueError(f"Mission {mission_id} not found")
        step = None
        for s in mission.steps:
            if s.id == step_id:
                step = s
                break
        if not step:
            raise ValueError(f"Step {step_id} not found")
        step.status = StepStatus.RUNNING.value
        step.started_at = time.time()
        self._save(mission)
        try:
            result = brain.run(step.command)
            step.result = result.get("output", "")
            step.status = StepStatus.COMPLETED.value
        except Exception as e:
            step.error = str(e)
            step.status = StepStatus.FAILED.value
        step.completed_at = time.time()
        # Advance to next step
        mission.current_step_index = min(mission.current_step_index + 1, len(mission.steps) - 1)
        # Check if all done
        all_done = all(s.status in (StepStatus.COMPLETED.value, StepStatus.SKIPPED.value, StepStatus.FAILED.value) for s in mission.steps)
        if all_done:
            failed = any(s.status == StepStatus.FAILED.value for s in mission.steps)
            mission.status = MissionStatus.FAILED.value if failed else MissionStatus.COMPLETED.value
            mission.completed_at = time.time()
        self._save(mission)
        return mission

    def get_mission(self, mission_id: str) -> Optional[Mission]:
        return self._load(mission_id)

    def list_missions(self, limit: int = 20) -> List[Dict[str, Any]]:
        missions = []
        for f in sorted(self.missions_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                missions.append({
                    "id": data.get("id"),
                    "goal": data.get("goal"),
                    "status": data.get("status"),
                    "progress": len([s for s in data.get("steps", []) if s.get("status") in ("completed", "skipped")]) / max(len(data.get("steps", [])), 1),
                    "steps_count": len(data.get("steps", [])),
                    "created_at": data.get("created_at"),
                })
            except Exception:
                continue
        return missions

    def delete_mission(self, mission_id: str) -> bool:
        path = self._mission_path(mission_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def plan_from_goal(self, goal: str) -> List[Dict[str, str]]:
        """Generate a basic plan structure. The brain should refine this."""
        return [
            {"title": "Analyze requirements", "description": f"Break down the goal: {goal}", "command": f"Analyze what is needed to accomplish: {goal}"},
            {"title": "Prepare environment", "description": "Check prerequisites and set up", "command": "Check system state and prepare for execution"},
            {"title": "Execute core task", "description": "Implement the main solution", "command": goal},
            {"title": "Verify results", "description": "Test and validate the output", "command": "Verify the result is correct and complete"},
        ]
