"""NASA Core Flight Executive (cFE) integration for Aegis.

cFE is NASA's core software executive for flight systems. It provides:

- Executive services (ES)
- Software Bus (SB) messaging
- Table services
- Event services
- Time services
- File services

For Aegis, cFE enables:
- Message bus architecture
- Table-driven configuration
- Event logging
- Time synchronization patterns

This tool is safety-gated because flight executive patterns affect system architecture.

Reference: https://github.com/nasa/cFE
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_cfe")


class MessagePriority(Enum):
    """Software Bus message priorities."""

    LOW = 0
    MEDIUM = 1
    HIGH = 2
    CRITICAL = 3


class TableStatus(Enum):
    """Table status."""

    UNUSED = "unused"
    LOADED = "loaded"
    UPDATED = "updated"


@dataclass
class SBMessage:
    """A Software Bus message."""

    message_id: str
    stream_id: int
    command_code: int
    data: Any = None
    length: int = 0
    priority: MessagePriority = MessagePriority.MEDIUM
    timestamp: str = ""


@dataclass
class SBSubscription:
    """A Software Bus subscription."""

    subscription_id: str
    message_id: int
    callback: Callable[[SBMessage], None]
    queue_depth: int = 10


@dataclass
class Table:
    """A cFE table."""

    table_id: str
    name: str
    data: Dict[str, Any] = field(default_factory=dict)
    status: TableStatus = TableStatus.UNUSED
    size: int = 0


@dataclass
class EventRecord:
    """An event log record."""

    event_id: str
    event_type: str
    message: str
    app_id: str
    timestamp: str = ""
    sequence: int = 0


@dataclass
class cFEApp:
    """A cFE application."""

    app_id: str
    name: str
    tables: List[Table] = field(default_factory=list)
    events: List[EventRecord] = field(default_factory=list)
    subscriptions: List[SBSubscription] = field(default_factory=list)


class SoftwareBus:
    """cFE Software Bus implementation."""

    def __init__(self):
        self.subscriptions: Dict[int, List[SBSubscription]] = defaultdict(list)
        self.message_count = 0

    def subscribe(self, msg_id: int, callback: Callable[[SBMessage], None]) -> SBSubscription:
        """Subscribe to a message ID."""
        sub = SBSubscription(
            subscription_id=f"sub-{uuid.uuid4().hex[:8]}",
            message_id=msg_id,
            callback=callback
        )
        self.subscriptions[msg_id].append(sub)
        return sub

    def publish(self, message: SBMessage) -> bool:
        """Publish a message to the bus."""
        self.message_count += 1
        message.timestamp = datetime.now(timezone.utc).isoformat()

        delivered = False
        for sub in self.subscriptions.get(message.message_id, []):
            try:
                sub.callback(message)
                delivered = True
            except Exception as e:
                logger.error(f"Delivery failed: {e}")

        return delivered

    def unsubscribe(self, sub: SBSubscription):
        """Remove a subscription."""
        subs = self.subscriptions.get(sub.message_id, [])
        self.subscriptions[sub.message_id] = [s for s in subs if s.subscription_id != sub.subscription_id]


def create_app(name: str) -> cFEApp:
    """Create a cFE application."""
    return cFEApp(
        app_id=f"app-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_table(name: str, data: Optional[Dict[str, Any]] = None) -> Table:
    """Create a table."""
    return Table(
        table_id=f"tbl-{uuid.uuid4().hex[:8]}",
        name=name,
        data=data or {},
        status=TableStatus.LOADED,
        size=len(data) if data else 0
    )


def create_message(
    stream_id: int,
    command_code: int,
    data: Any = None
) -> SBMessage:
    """Create a Software Bus message."""
    return SBMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        stream_id=stream_id,
        command_code=command_code,
        data=data,
        length=len(str(data)) if data else 0
    )


def log_event(app: cFEApp, event_type: str, message: str) -> EventRecord:
    """Log an event."""
    event = EventRecord(
        event_id=f"evt-{uuid.uuid4().hex[:8]}",
        event_type=event_type,
        message=message,
        app_id=app.app_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        sequence=len(app.events)
    )
    app.events.append(event)
    return event


def update_table(app: cFEApp, table_name: str, new_data: Dict[str, Any]) -> bool:
    """Update table data."""
    table = next((t for t in app.tables if t.name == table_name), None)
    if not table:
        return False

    table.data.update(new_data)
    table.status = TableStatus.UPDATED
    table.size = len(table.data)
    return True


@check_risk(RiskLevel.MEDIUM, "nasa_cfe")
def setup_flight_executive(
    apps: List[Dict[str, Any]],
    message_bus: Optional[SoftwareBus] = None
) -> Dict[str, Any]:
    """Main entry point: set up cFE flight executive.

    Args:
        apps: List of application configurations
        message_bus: Optional shared message bus

    Returns:
        Dictionary with setup results
    """
    if message_bus is None:
        message_bus = SoftwareBus()

    created_apps = []

    for app_config in apps:
        app = create_app(app_config.get("name", "unnamed"))

        for table_config in app_config.get("tables", []):
            table = create_table(
                name=table_config.get("name", ""),
                data=table_config.get("data", {})
            )
            app.tables.append(table)

        log_event(app, "ACTIVITY_LOW", f"Application {app.name} initialized")
        created_apps.append(app)

    return {
        "success": True,
        "apps": [
            {"id": a.app_id, "name": a.name, "tables": len(a.tables)}
            for a in created_apps
        ],
        "bus_message_count": message_bus.message_count
    }


TOOL_INFO = {
    "name": "nasa_cfe",
    "description": "NASA Core Flight Executive (cFE) software bus and executive services",
    "category": "embedded",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/nasa/cFE"
}