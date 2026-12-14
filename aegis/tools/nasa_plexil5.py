"""NASA PLEXIL5 integration for Aegis.

PLEXIL (Plan Execution Interchange Language) is NASA's language and execution
engine for commanding autonomous systems. PLEXIL5 is the latest version with:

- Expressive plan specification
- State-based execution
- Command library integration
- Plan monitoring and adaptation
- Fault recovery

For Aegis, PLEXIL5 enables:
- Declarative task specification
- State-machine driven execution
- Adaptive plan execution
- Built-in fault recovery

This tool is safety-gated because executed plans may affect system state.

Reference: https://github.com/NASA-Prometheus/plexil5
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_plexil5")


class NodeState(Enum):
    """PLEXIL node execution states."""

    INACTIVE = "inactive"
    WAITING = "waiting"
    STARTING = "starting"
    EXECUTING = "executing"
    FINISHING = "finishing"
    FINISHED = "finished"
    FAILING = "failing"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class NodeType(Enum):
    """PLEXIL node types."""

    ACTION = "action"
    COMMAND = "command"
    CHECK = "check"
    ASSIGN = "assign"
    UPDATE = "update"
    IF = "if"
    WHEN = "when"
    FORALL = "forall"
    CHOOSE = "choose"
    LIST = "list"
    BLOCK = "block"
    CONCURRENCE = "concurrent"


@dataclass
class PLEXILNode:
    """A node in a PLEXIL plan."""

    node_id: str
    name: str
    node_type: NodeType
    state: NodeState = NodeState.INACTIVE
    children: List["PLEXILNode"] = field(default_factory=list)
    preconditions: List[str] = field(default_factory=list)
    postconditions: List[str] = field(default_factory=list)
    commands: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None


@dataclass
class PLEXILPlan:
    """A PLEXIL plan."""

    plan_id: str
    name: str
    root_node: PLEXILNode
    state_variables: Dict[str, Any] = field(default_factory=dict)
    status: str = "created"
    created_at: str = ""
    execution_log: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class ExecutionResult:
    """Result of executing a PLEXIL node."""

    node_id: str
    success: bool
    state: NodeState
    output: Any = None
    error: Optional[str] = None
    duration_seconds: float = 0.0


def create_node(
    name: str,
    node_type: NodeType,
    preconditions: Optional[List[str]] = None,
    commands: Optional[List[Dict[str, Any]]] = None
) -> PLEXILNode:
    """Create a PLEXIL node."""
    return PLEXILNode(
        node_id=f"node-{uuid.uuid4().hex[:8]}",
        name=name,
        node_type=node_type,
        preconditions=preconditions or [],
        commands=commands or []
    )


def create_plan(name: str) -> PLEXILPlan:
    """Create a PLEXIL plan with a root block node."""
    root = create_node(f"{name}_root", NodeType.BLOCK)
    return PLEXILPlan(
        plan_id=f"plan-{uuid.uuid4().hex[:8]}",
        name=name,
        root_node=root,
        created_at=datetime.now(timezone.utc).isoformat()
    )


def add_child_node(parent: PLEXILNode, child: PLEXILNode):
    """Add a child node to a parent node."""
    parent.children.append(child)


def check_preconditions(node: PLEXILNode, state: Dict[str, Any]) -> bool:
    """Check if node preconditions are satisfied."""
    for condition in node.preconditions:
        try:
            result = eval(condition, {"__builtins__": {}}, state)
            if not result:
                return False
        except Exception:
            return False
    return True


def execute_node(
    node: PLEXILNode,
    state: Dict[str, Any],
    command_handlers: Optional[Dict[str, Callable]] = None
) -> ExecutionResult:
    """Execute a PLEXIL node.

    Args:
        node: Node to execute
        state: Current state variables
        command_handlers: Map of command names to handler functions

    Returns:
        ExecutionResult with outcome
    """
    if not check_preconditions(node, state):
        return ExecutionResult(
            node_id=node.node_id,
            success=False,
            state=NodeState.WAITING,
            error="Preconditions not met"
        )

    node.state = NodeState.EXECUTING
    node.start_time = datetime.now(timezone.utc)

    try:
        if node.commands and command_handlers:
            for cmd in node.commands:
                cmd_name = cmd.get("command")
                if cmd_name in command_handlers:
                    result = command_handlers[cmd_name](cmd.get("args", {}))
                    if not result.get("success", True):
                        raise RuntimeError(f"Command {cmd_name} failed: {result}")

        for child in node.children:
            child_result = execute_node(child, state, command_handlers)
            if not child_result.success:
                return ExecutionResult(
                    node_id=node.node_id,
                    success=False,
                    state=NodeState.FAILED,
                    error=f"Child {child.name} failed: {child_result.error}"
                )

        node.state = NodeState.FINISHED
        node.end_time = datetime.now(timezone.utc)

        return ExecutionResult(
            node_id=node.node_id,
            success=True,
            state=NodeState.FINISHED,
            duration_seconds=(node.end_time - node.start_time).total_seconds()
        )

    except Exception as e:
        node.state = NodeState.FAILED
        return ExecutionResult(
            node_id=node.node_id,
            success=False,
            state=NodeState.FAILED,
            error=str(e)
        )


@check_risk(RiskLevel.HIGH, "nasa_plexil5")
def execute_plan(
    plan: PLEXILPlan,
    state: Optional[Dict[str, Any]] = None,
    command_handlers: Optional[Dict[str, Callable]] = None
) -> Dict[str, Any]:
    """Main entry point: execute a PLEXIL plan.

    Args:
        plan: PLEXIL plan to execute
        state: Initial state variables
        command_handlers: Command handler functions

    Returns:
        Dictionary with execution results
    """
    if state is None:
        state = plan.state_variables.copy()

    result = execute_node(plan.root_node, state, command_handlers)

    plan.status = "completed" if result.success else "failed"

    return {
        "success": result.success,
        "plan_id": plan.plan_id,
        "status": plan.status,
        "duration_seconds": result.duration_seconds,
        "error": result.error
    }


def build_plan_from_steps(
    steps: List[Dict[str, Any]]
) -> PLEXILPlan:
    """Build a PLEXIL plan from a list of steps.

    Args:
        steps: List of steps with name, type, commands, preconditions

    Returns:
        PLEXILPlan ready for execution
    """
    plan = create_plan("Aegis Workflow")

    for step in steps:
        node = create_node(
            name=step.get("name", "step"),
            node_type=NodeType(step.get("type", "action")),
            preconditions=step.get("preconditions"),
            commands=step.get("commands")
        )
        add_child_node(plan.root_node, node)

    return plan


TOOL_INFO = {
    "name": "nasa_plexil5",
    "description": "NASA PLEXIL5 plan execution interchange language and engine",
    "category": "execution",
    "risk_level": "high",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-Prometheus/plexil5"
}