"""NASA F' (FPrime) integration for Aegis.

FPrime (F') is NASA's flight software framework for embedded systems. It provides:

- Component-based architecture
- Telemetry and command handling
-健康管理 (Health Monitoring)
- Event logging
- Parameter management
- Serial communication

For Aegis, FPrime enables:
- Embedded system management
- Health monitoring patterns
- Telemetry collection
- Command/control architecture

This tool is safety-gated because flight software patterns affect system reliability.

Reference: https://github.com/nasa/fprime
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_fprime")


class ComponentState(Enum):
    """FPrime component states."""

    CREATED = "created"
    INITIALIZED = "initialized"
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"


class EventType(Enum):
    """Event types."""

    ACTIVITY_LOW = "activity_low"
    ACTIVITY_MED = "activity_med"
    ACTIVITY_HIGH = "activity_high"
    COMMAND = "command"
    TELEMETRY = "telemetry"
    WARNING_LOW = "warning_low"
    WARNING_MED = "warning_med"
    WARNING_HI = "warning_hi"
    DIAGNOSTIC = "diagnostic"


@dataclass
class TelemetryChannel:
    """A telemetry channel."""

    channel_id: str
    name: str
    data_type: str = "float"
    value: Any = 0.0
    units: str = ""
    update_time: str = ""


@dataclass
class Command:
    """A command definition."""

    command_id: str
    name: str
    opcode: int
    description: str = ""
    handler: Optional[Callable] = None


@dataclass
class Event:
    """An event record."""

    event_id: str
    event_type: EventType
    message: str
    timestamp: str
    component: str = ""
    severity: int = 0


@dataclass
class Parameter:
    """A configurable parameter."""

    param_id: str
    name: str
    value: Any = None
    default_value: Any = None
    description: str = ""


@dataclass
class FPrimeComponent:
    """An FPrime-style component."""

    component_id: str
    name: str
    state: ComponentState = ComponentState.CREATED
    telemetry: List[TelemetryChannel] = field(default_factory=list)
    commands: List[Command] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)
    parameters: List[Parameter] = field(default_factory=list)


def create_component(name: str) -> FPrimeComponent:
    """Create an FPrime component."""
    return FPrimeComponent(
        component_id=f"comp-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_telemetry_channel(
    name: str,
    data_type: str = "float",
    units: str = ""
) -> TelemetryChannel:
    """Create a telemetry channel."""
    return TelemetryChannel(
        channel_id=f"tel-{uuid.uuid4().hex[:8]}",
        name=name,
        data_type=data_type,
        units=units
    )


def create_command(
    name: str,
    opcode: int,
    handler: Optional[Callable] = None
) -> Command:
    """Create a command."""
    return Command(
        command_id=f"cmd-{uuid.uuid4().hex[:8]}",
        name=name,
        opcode=opcode,
        handler=handler
    )


def create_parameter(
    name: str,
    default_value: Any = None
) -> Parameter:
    """Create a parameter."""
    return Parameter(
        param_id=f"param-{uuid.uuid4().hex[:8]}",
        name=name,
        value=default_value,
        default_value=default_value
    )


def add_telemetry(component: FPrimeComponent, channel: TelemetryChannel):
    """Add telemetry channel to component."""
    component.telemetry.append(channel)


def add_command_to_component(component: FPrimeComponent, command: Command):
    """Add command to component."""
    component.commands.append(command)


def add_parameter_to_component(component: FPrimeComponent, parameter: Parameter):
    """Add parameter to component."""
    component.parameters.append(parameter)


def update_telemetry(channel: TelemetryChannel, value: Any):
    """Update telemetry channel value."""
    channel.value = value
    channel.update_time = datetime.now(timezone.utc).isoformat()


def log_event(
    component: FPrimeComponent,
    event_type: EventType,
    message: str,
    severity: int = 0
) -> Event:
    """Log an event."""
    event = Event(
        event_id=f"evt-{uuid.uuid4().hex[:8]}",
        event_type=event_type,
        message=message,
        timestamp=datetime.now(timezone.utc).isoformat(),
        component=component.name,
        severity=severity
    )
    component.events.append(event)
    return event


def execute_command(
    component: FPrimeComponent,
    command_name: str,
    args: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Execute a command on a component."""
    cmd = next((c for c in component.commands if c.name == command_name), None)
    if not cmd:
        return {"success": False, "error": f"Command not found: {command_name}"}

    try:
        if cmd.handler:
            result = cmd.handler(args or {})
        else:
            result = {"success": True}

        log_event(component, EventType.COMMAND, f"Executed {command_name}")
        return result
    except Exception as e:
        log_event(component, EventType.WARNING_HI, f"Command failed: {e}")
        return {"success": False, "error": str(e)}


def get_health_status(component: FPrimeComponent) -> Dict[str, Any]:
    """Get component health status."""
    return {
        "component_id": component.component_id,
        "name": component.name,
        "state": component.state.value,
        "telemetry_count": len(component.telemetry),
        "command_count": len(component.commands),
        "event_count": len(component.events),
        "parameter_count": len(component.parameters),
        "recent_events": [
            {"type": e.event_type.value, "message": e.message}
            for e in component.events[-5:]
        ]
    }


@check_risk(RiskLevel.MEDIUM, "nasa_fprime")
def setup_flight_software(
    components: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Main entry point: set up flight software components.

    Args:
        components: List of component configurations

    Returns:
        Dictionary with setup results
    """
    created_components = []

    for comp_config in components:
        comp = create_component(comp_config.get("name", "unnamed"))

        for tel_config in comp_config.get("telemetry", []):
            channel = create_telemetry_channel(
                name=tel_config.get("name", ""),
                data_type=tel_config.get("type", "float"),
                units=tel_config.get("units", "")
            )
            add_telemetry(comp, channel)

        for cmd_config in comp_config.get("commands", []):
            command = create_command(
                name=cmd_config.get("name", ""),
                opcode=cmd_config.get("opcode", 0)
            )
            add_command_to_component(comp, command)

        for param_config in comp_config.get("parameters", []):
            param = create_parameter(
                name=param_config.get("name", ""),
                default_value=param_config.get("default")
            )
            add_parameter_to_component(comp, param)

        comp.state = ComponentState.INITIALIZED
        created_components.append(comp)

    return {
        "success": True,
        "components": [
            {
                "id": c.component_id,
                "name": c.name,
                "state": c.state.value
            }
            for c in created_components
        ]
    }


TOOL_INFO = {
    "name": "nasa_fprime",
    "description": "NASA F' (FPrime) flight software framework for embedded systems",
    "category": "embedded",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/nasa/fprime"
}