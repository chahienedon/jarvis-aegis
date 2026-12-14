"""Real-Time Collaboration — WebSocket-based multi-user session sharing.

Multiple users can connect to the same session, see live task execution,
share context, and collaborate on complex tasks.
"""
import json
import time
import asyncio
import logging
import threading
from pathlib import Path
from typing import Optional, Dict, Any, Set, Callable
from dataclasses import dataclass, field, asdict

logger = logging.getLogger(__name__)


@dataclass
class Collaborator:
    id: str = ""
    name: str = ""
    role: str = "operator"
    connected_at: float = 0.0
    last_seen: float = 0.0
    cursor_pos: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SessionEvent:
    type: str = ""
    user_id: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = time.time()

    def to_dict(self) -> dict:
        return asdict(self)


class CollaborationSession:
    """A single collaborative session with multiple users."""

    def __init__(self, session_id: str, owner_id: str):
        self.session_id = session_id
        self.owner_id = owner_id
        self.collaborators: Dict[str, Collaborator] = {}
        self.event_log: list = []
        self.shared_context: Dict[str, Any] = {}
        self.created_at = time.time()

    def add_user(self, user: Collaborator):
        self.collaborators[user.id] = user
        self._log_event("user_joined", user.id, {"name": user.name})

    def remove_user(self, user_id: str):
        if user_id in self.collaborators:
            name = self.collaborators[user_id].name
            del self.collaborators[user_id]
            self._log_event("user_left", user_id, {"name": name})

    def update_cursor(self, user_id: str, position: str):
        if user_id in self.collaborators:
            self.collaborators[user_id].cursor_pos = position
            self.collaborators[user_id].last_seen = time.time()

    def broadcast_event(self, event_type: str, user_id: str, data: dict):
        event = SessionEvent(type=event_type, user_id=user_id, data=data)
        self.event_log.append(event.to_dict())
        return event

    def _log_event(self, event_type: str, user_id: str, data: dict):
        self.event_log.append(SessionEvent(
            type=event_type, user_id=user_id, data=data
        ).to_dict())

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "owner_id": self.owner_id,
            "collaborators": {k: v.to_dict() for k, v in self.collaborators.items()},
            "event_count": len(self.event_log),
            "created_at": self.created_at,
            "shared_context": self.shared_context,
        }


class CollaborationManager:
    """Manages WebSocket collaboration sessions."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.sessions: Dict[str, CollaborationSession] = {}
        self._ws_connections: Dict[str, Set] = {}  # session_id -> set of websockets

    def create_session(self, owner_id: str, session_id: str = "") -> CollaborationSession:
        if not session_id:
            session_id = f"collab_{int(time.time())}"
        session = CollaborationSession(session_id, owner_id)
        self.sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> Optional[CollaborationSession]:
        return self.sessions.get(session_id)

    def join_session(self, session_id: str, user: Collaborator) -> bool:
        session = self.sessions.get(session_id)
        if not session:
            return False
        session.add_user(user)
        return True

    def leave_session(self, session_id: str, user_id: str):
        session = self.sessions.get(session_id)
        if session:
            session.remove_user(user_id)

    def broadcast(self, session_id: str, message: dict):
        """Broadcast message to all connected WebSocket clients."""
        connections = self._ws_connections.get(session_id, set())
        dead = set()
        for ws in connections:
            try:
                ws.send(json.dumps(message))
            except Exception:
                dead.add(ws)
        connections -= dead

    def list_sessions(self) -> list:
        return [s.to_dict() for s in self.sessions.values()]

    def get_status(self) -> Dict[str, Any]:
        return {
            "active_sessions": len(self.sessions),
            "total_users": sum(len(s.collaborators) for s in self.sessions.values()),
            "sessions": self.list_sessions(),
        }
