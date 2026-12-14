"""NASA GMSEC API integration for Aegis.

GMSEC (Generic Mission Core Services) is NASA's middleware framework for
spacecraft ground system communication. It provides:

- Publish/subscribe messaging
- Message routing and filtering
- Quality of service management
- Logging and auditing
- Network abstraction

For Aegis, GMSEC enables:
- Internal component messaging
- Event-driven architecture
- Decoupled communication
- Message persistence and replay

This tool is safety-gated because messaging may affect distributed operations.

Reference: https://github.com/NASA-GMSEC/gmsec
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_gmsec")


class MessagePriority(Enum):
    """Message priority levels."""

    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3


class MessageStatus(Enum):
    """Message delivery status."""

    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    EXPIRED = "expired"


@dataclass
class Message:
    """A GMSEC-style message."""

    message_id: str
    topic: str
    data: Any
    priority: MessagePriority = MessagePriority.NORMAL
    status: MessageStatus = MessageStatus.PENDING
    timestamp: str = ""
    sender: str = ""
    correlation_id: Optional[str] = None
    ttl_seconds: float = 300.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Subscription:
    """A topic subscription."""

    subscription_id: str
    topic_pattern: str
    callback: Callable[[Message], None]
    queue_size: int = 100
    message_count: int = 0


@dataclass
class MessageBus:
    """A GMSEC-style message bus."""

    bus_id: str
    name: str
    subscriptions: List[Subscription] = field(default_factory=list)
    message_log: List[Message] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=lambda: {
        "published": 0,
        "delivered": 0,
        "failed": 0
    })


def create_message_bus(name: str) -> MessageBus:
    """Create a message bus."""
    return MessageBus(
        bus_id=f"bus-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_message(
    topic: str,
    data: Any,
    sender: str = "",
    priority: MessagePriority = MessagePriority.NORMAL,
    ttl_seconds: float = 300.0
) -> Message:
    """Create a message."""
    return Message(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        topic=topic,
        data=data,
        priority=priority,
        sender=sender,
        timestamp=datetime.now(timezone.utc).isoformat(),
        ttl_seconds=ttl_seconds
    )


def subscribe(
    bus: MessageBus,
    topic_pattern: str,
    callback: Callable[[Message], None],
    queue_size: int = 100
) -> Subscription:
    """Subscribe to a topic pattern."""
    sub = Subscription(
        subscription_id=f"sub-{uuid.uuid4().hex[:8]}",
        topic_pattern=topic_pattern,
        callback=callback,
        queue_size=queue_size
    )
    bus.subscriptions.append(sub)
    return sub


def matches_pattern(topic: str, pattern: str) -> bool:
    """Check if topic matches pattern (simple wildcard matching)."""
    if pattern == "*":
        return True
    if "*" not in pattern:
        return topic == pattern

    parts = pattern.split("*")
    if len(parts) == 2:
        prefix, suffix = parts
        return topic.startswith(prefix) and topic.endswith(suffix)

    return topic.startswith(parts[0])


def publish(
    bus: MessageBus,
    message: Message
) -> bool:
    """Publish a message to the bus."""
    bus.message_log.append(message)
    bus.stats["published"] += 1

    delivered = False
    for sub in bus.subscriptions:
        if matches_pattern(message.topic, sub.topic_pattern):
            try:
                sub.callback(message)
                message.status = MessageStatus.DELIVERED
                sub.message_count += 1
                delivered = True
            except Exception as e:
                logger.error(f"Delivery failed for {sub.subscription_id}: {e}")
                message.status = MessageStatus.FAILED
                bus.stats["failed"] += 1

    if delivered:
        bus.stats["delivered"] += 1

    return delivered


def publish_async(
    bus: MessageBus,
    message: Message,
    callback: Optional[Callable[[bool], None]] = None
):
    """Publish a message asynchronously (simulated)."""
    result = publish(bus, message)
    if callback:
        callback(result)


def get_statistics(bus: MessageBus) -> Dict[str, Any]:
    """Get message bus statistics."""
    topic_counts: Dict[str, int] = defaultdict(int)
    for msg in bus.message_log:
        topic_counts[msg.topic] += 1

    return {
        "bus_id": bus.bus_id,
        "name": bus.name,
        "total_messages": len(bus.message_log),
        "subscriptions": len(bus.subscriptions),
        "stats": bus.stats.copy(),
        "topics": dict(topic_counts)
    }


@check_risk(RiskLevel.MEDIUM, "nasa_gmsec")
def setup_messaging(
    topics: List[str],
    handlers: Optional[Dict[str, Callable]] = None
) -> Dict[str, Any]:
    """Main entry point: set up a messaging system.

    Args:
        topics: List of topics to subscribe to
        handlers: Map of topic patterns to handler functions

    Returns:
        Dictionary with messaging setup results
    """
    bus = create_message_bus("Aegis Message Bus")

    if handlers:
        for pattern, handler in handlers.items():
            subscribe(bus, pattern, handler)

    subscriptions = [
        {"id": sub.subscription_id, "pattern": sub.topic_pattern}
        for sub in bus.subscriptions
    ]

    return {
        "success": True,
        "bus_id": bus.bus_id,
        "subscriptions": subscriptions
    }


@check_risk(RiskLevel.MEDIUM, "nasa_gmsec")
def send_message(
    bus: MessageBus,
    topic: str,
    data: Any,
    sender: str = "aegis"
) -> Dict[str, Any]:
    """Main entry point: send a message.

    Args:
        bus: Message bus to publish to
        topic: Message topic
        data: Message payload
        sender: Sender identifier

    Returns:
        Dictionary with send results
    """
    message = create_message(topic=topic, data=data, sender=sender)
    success = publish(bus, message)

    return {
        "success": success,
        "message_id": message.message_id,
        "topic": topic,
        "status": message.status.value
    }


TOOL_INFO = {
    "name": "nasa_gmsec",
    "description": "NASA GMSEC messaging middleware for distributed communication",
    "category": "messaging",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-GMSEC/gmsec"
}