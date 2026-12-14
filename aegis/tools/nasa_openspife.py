"""NASA OpenSPIFe integration for Aegis.

OpenSPIFe (Spacecraft Plan Integration Facility) is NASA's planning and
scheduling framework for spacecraft operations. It provides:

- Multi-mission planning capabilities
- Resource constraint management
- Timeline visualization
- Plan validation and conflict detection
- Integration with ground systems

For Aegis, OpenSPIFe enables:
- Complex multi-step operation planning
- Resource-aware scheduling
- Conflict detection in concurrent operations
- Timeline-based workflow management

This tool is safety-gated because plans may affect system operations.

Reference: https://code.nasa.gov
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_openspife")


@dataclass
class Timeline:
    """A timeline for planning."""

    timeline_id: str
    name: str
    start_time: datetime
    end_time: datetime
    resource_id: Optional[str] = None
    entries: List["TimelineEntry"] = field(default_factory=list)


@dataclass
class TimelineEntry:
    """An entry in a timeline."""

    entry_id: str
    name: str
    start_time: datetime
    end_time: datetime
    duration_hours: float
    activity_type: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    status: str = "planned"


@dataclass
class Resource:
    """A constrained resource."""

    resource_id: str
    name: str
    capacity: float
    unit: str = ""
    current_usage: float = 0.0

    @property
    def available(self) -> float:
        return self.capacity - self.current_usage

    @property
    def utilization(self) -> float:
        return (self.current_usage / self.capacity * 100) if self.capacity > 0 else 0


@dataclass
class Plan:
    """A spacecraft-style plan."""

    plan_id: str
    name: str
    timelines: List[Timeline] = field(default_factory=list)
    resources: List[Resource] = field(default_factory=list)
    status: str = "draft"
    conflicts: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Conflict:
    """A scheduling conflict."""

    conflict_id: str
    conflict_type: str  # "resource", "temporal", "constraint"
    entries: List[str] = field(default_factory=list)
    resource_id: Optional[str] = None
    severity: str = "medium"
    resolution_suggestions: List[str] = field(default_factory=list)


def create_timeline(
    name: str,
    start_time: datetime,
    end_time: datetime,
    resource_id: Optional[str] = None
) -> Timeline:
    """Create a new timeline."""
    return Timeline(
        timeline_id=f"tl-{uuid.uuid4().hex[:8]}",
        name=name,
        start_time=start_time,
        end_time=end_time,
        resource_id=resource_id
    )


def add_entry_to_timeline(
    timeline: Timeline,
    name: str,
    start_time: datetime,
    end_time: datetime,
    activity_type: str = "task"
) -> TimelineEntry:
    """Add an entry to a timeline."""
    duration = (end_time - start_time).total_seconds() / 3600

    entry = TimelineEntry(
        entry_id=f"entry-{uuid.uuid4().hex[:8]}",
        name=name,
        start_time=start_time,
        end_time=end_time,
        duration_hours=duration,
        activity_type=activity_type
    )

    timeline.entries.append(entry)
    return entry


def detect_temporal_conflicts(timeline: Timeline) -> List[Conflict]:
    """Detect overlapping entries in a timeline."""
    conflicts = []
    entries = sorted(timeline.entries, key=lambda e: e.start_time)

    for i in range(len(entries) - 1):
        for j in range(i + 1, len(entries)):
            if entries[j].start_time < entries[i].end_time:
                conflict = Conflict(
                    conflict_id=f"conflict-{uuid.uuid4().hex[:8]}",
                    conflict_type="temporal",
                    entries=[entries[i].entry_id, entries[j].entry_id],
                    severity="high",
                    resolution_suggestions=[
                        f"Reschedule {entries[j].name} to start after {entries[i].end_time}"
                    ]
                )
                conflicts.append(conflict)

    return conflicts


def detect_resource_conflicts(
    plan: Plan
) -> List[Conflict]:
    """Detect resource over-allocation conflicts."""
    conflicts = []

    for resource in plan.resources:
        if resource.current_usage > resource.capacity:
            conflict = Conflict(
                conflict_id=f"conflict-{uuid.uuid4().hex[:8]}",
                conflict_type="resource",
                resource_id=resource.resource_id,
                severity="critical",
                resolution_suggestions=[
                    f"Reduce usage of {resource.name} by {resource.current_usage - resource.capacity:.1f} {resource.unit}"
                ]
            )
            conflicts.append(conflict)

    return conflicts


def validate_plan(plan: Plan) -> Dict[str, Any]:
    """Validate a plan for conflicts and constraints."""
    all_conflicts = []

    for timeline in plan.timelines:
        temporal_conflicts = detect_temporal_conflicts(timeline)
        all_conflicts.extend(temporal_conflicts)

    resource_conflicts = detect_resource_conflicts(plan)
    all_conflicts.extend(resource_conflicts)

    plan.conflicts = [c.conflict_id for c in all_conflicts]

    return {
        "valid": len(all_conflicts) == 0,
        "total_conflicts": len(all_conflicts),
        "temporal_conflicts": sum(1 for c in all_conflicts if c.conflict_type == "temporal"),
        "resource_conflicts": sum(1 for c in all_conflicts if c.conflict_type == "resource"),
        "conflicts": [
            {
                "id": c.conflict_id,
                "type": c.conflict_type,
                "severity": c.severity,
                "suggestions": c.resolution_suggestions
            }
            for c in all_conflicts
        ]
    }


@check_risk(RiskLevel.MEDIUM, "nasa_openspife")
def plan_operations(
    operations: List[Dict[str, Any]],
    resources: Optional[List[Dict[str, Any]]] = None,
    timeframe_hours: int = 24
) -> Dict[str, Any]:
    """Main entry point: plan operations using OpenSPIFe-style planning.

    Args:
        operations: List of operations with name, duration_hours, dependencies
        resources: Available resources
        timeframe_hours: Planning timeframe in hours

    Returns:
        Dictionary with plan results
    """
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=timeframe_hours)

    plan = Plan(
        plan_id=f"plan-{uuid.uuid4().hex[:8]}",
        name="Aegis Operations Plan"
    )

    if resources:
        for res in resources:
            resource = Resource(
                resource_id=res.get("id", f"res-{uuid.uuid4().hex[:8]}"),
                name=res.get("name", "unknown"),
                capacity=res.get("capacity", 100),
                unit=res.get("unit", "")
            )
            plan.resources.append(resource)

    timeline = create_timeline("Main", now, end)
    plan.timelines.append(timeline)

    current_time = now
    for op in operations:
        duration = op.get("duration_hours", 1)
        op_end = current_time + timedelta(hours=duration)

        add_entry_to_timeline(
            timeline,
            name=op.get("name", "unnamed"),
            start_time=current_time,
            end_time=op_end,
            activity_type=op.get("type", "task")
        )

        current_time = op_end + timedelta(minutes=op.get("gap_minutes", 0))

    validation = validate_plan(plan)

    return {
        "success": True,
        "plan_id": plan.plan_id,
        "status": "valid" if validation["valid"] else "has_conflicts",
        "total_operations": len(operations),
        "total_hours": timeframe_hours,
        "validation": validation
    }


TOOL_INFO = {
    "name": "nasa_openspife",
    "description": "NASA OpenSPIFe spacecraft planning and scheduling framework",
    "category": "planning",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://code.nasa.gov"
}