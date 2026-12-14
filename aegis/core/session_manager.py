"""Session Manager — resume, fork, cost tracking, AGENTS.md auto-loading.

Combines features from:
- Claude Code: --resume, --continue, /fork, per-session cost tracking
- Codex: resume, fork, session persistence, AGENTS.md hierarchy
- Both: session persistence across restarts

Usage:
    mgr = SessionManager(base_dir)
    session = mgr.create_session("Fix the login bug")
    # ... do work ...
    mgr.add_cost(session.id, tokens_in=500, tokens_out=200, model="big-pickle")
    # Later:
    restored = mgr.resume_session(session.id)
    forked = mgr.fork_session(session.id, "Now fix the register bug")
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.session_manager")


@dataclass
class CostEntry:
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    timestamp: float = 0.0


@dataclass
class Session:
    id: str = ""
    task: str = ""
    messages: List[Dict[str, str]] = field(default_factory=list)
    cost_entries: List[Dict[str, Any]] = field(default_factory=list)
    total_cost_usd: float = 0.0
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    parent_id: Optional[str] = None
    forked_from: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Session":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class SessionManager:
    """Manages session lifecycle: create, resume, fork, cost tracking."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.sessions_dir = self.base_dir / "memory" / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._current: Optional[Session] = None

    @property
    def current(self) -> Optional[Session]:
        return self._current

    def create_session(self, task: str, tags: Optional[List[str]] = None) -> Session:
        session_id = f"sess_{int(time.time() * 1000)}_{hashlib.md5(task.encode()).hexdigest()[:6]}"
        now = time.time()
        session = Session(
            id=session_id,
            task=task,
            created_at=now,
            updated_at=now,
            tags=tags or [],
        )
        self._current = session
        self._save(session)
        logger.info("Created session %s: %s", session_id, task[:60])
        return session

    def resume_session(self, session_id: str) -> Optional[Session]:
        session = self._load(session_id)
        if session:
            self._current = session
            logger.info("Resumed session %s (%d messages)", session_id, len(session.messages))
        return session

    def fork_session(self, session_id: str, new_task: str) -> Optional[Session]:
        original = self._load(session_id)
        if not original:
            return None
        forked_id = f"sess_{int(time.time() * 1000)}_{hashlib.md5(new_task.encode()).hexdigest()[:6]}"
        now = time.time()
        forked = Session(
            id=forked_id,
            task=new_task,
            messages=list(original.messages),
            forked_from=session_id,
            created_at=now,
            updated_at=now,
            tags=list(original.tags),
        )
        self._current = forked
        self._save(forked)
        logger.info("Forked session %s -> %s", session_id, forked_id)
        return forked

    def add_message(self, session_id: str, role: str, content: str) -> None:
        session = self._load(session_id) if session_id != (self._current and self._current.id) else self._current
        if not session:
            return
        session.messages.append({"role": role, "content": content, "ts": time.time()})
        session.updated_at = time.time()
        self._save(session)

    def add_cost(self, session_id: str, tokens_in: int = 0, tokens_out: int = 0,
                 model: str = "", cost_usd: float = 0.0) -> None:
        session = self._load(session_id) if session_id != (self._current and self._current.id) else self._current
        if not session:
            return
        entry = CostEntry(
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            timestamp=time.time(),
        )
        session.cost_entries.append(asdict(entry))
        session.total_tokens_in += tokens_in
        session.total_tokens_out += tokens_out
        session.total_cost_usd += cost_usd
        session.updated_at = time.time()
        self._save(session)

    def get_cost_summary(self, session_id: str) -> Dict[str, Any]:
        session = self._load(session_id)
        if not session:
            return {}
        return {
            "session_id": session.id,
            "total_cost_usd": round(session.total_cost_usd, 6),
            "total_tokens_in": session.total_tokens_in,
            "total_tokens_out": session.total_tokens_out,
            "num_requests": len(session.cost_entries),
            "by_model": self._cost_by_model(session),
        }

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        sessions = []
        for p in sorted(self.sessions_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                created = data.get("created_at", 0)
                updated = data.get("updated_at", 0)
                sessions.append({
                    "id": data.get("id", ""),
                    "task": data.get("task", "")[:100],
                    "status": data.get("status", "completed"),
                    "messages": len(data.get("messages", [])),
                    "total_cost_usd": data.get("total_cost_usd", 0),
                    "cost_tokens": data.get("total_tokens_in", 0) + data.get("total_tokens_out", 0),
                    "tool_count": len(data.get("messages", [])),
                    "created_at": self._fmt_time(created),
                    "updated_at": self._fmt_time(updated),
                    "created_ts": created,
                    "forked_from": data.get("forked_from"),
                    "tags": data.get("tags", []),
                })
            except Exception:
                continue
        return sessions

    @staticmethod
    def _fmt_time(ts: float) -> str:
        if not ts:
            return ""
        import datetime
        try:
            return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return str(ts)[:16]

    def get_last_session(self) -> Optional[Session]:
        sessions = sorted(self.sessions_dir.glob("*.json"), reverse=True)
        for p in sessions:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return Session.from_dict(data)
            except Exception:
                continue
        return None

    def _save(self, session: Session) -> None:
        path = self.sessions_dir / f"{session.id}.json"
        path.write_text(json.dumps(session.to_dict(), indent=2, default=str), encoding="utf-8")

    def _load(self, session_id: str) -> Optional[Session]:
        path = self.sessions_dir / f"{session_id}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return Session.from_dict(data)
        return None

    def _cost_by_model(self, session: Session) -> Dict[str, float]:
        by_model: Dict[str, float] = {}
        for entry in session.cost_entries:
            model = entry.get("model", "unknown")
            by_model[model] = by_model.get(model, 0) + entry.get("cost_usd", 0)
        return {k: round(v, 6) for k, v in by_model.items()}


def load_agents_md(base_dir: str | Path) -> str:
    """Load AGENTS.md / CLAUDE.md hierarchy into system context.

    Searches from project root down to CWD, loading instruction files.
    Similar to Claude Code's CLAUDE.md loading and Codex's AGENTS.md hierarchy.
    """
    base = Path(base_dir)
    parts = []
    candidates = [
        base / "AGENTS.md",
        base / "CLAUDE.md",
        base / ".aegis" / "AGENTS.md",
        base / ".aegis" / "rules",
    ]
    for path in candidates:
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8")
                if content.strip():
                    parts.append(f"--- {path.name} ---\n{content.strip()}")
                    logger.debug("Loaded %s (%d chars)", path, len(content))
            except Exception as exc:
                logger.warning("Could not read %s: %s", path, exc)
        elif path.is_dir():
            for rule_file in sorted(path.glob("*.md")):
                try:
                    content = rule_file.read_text(encoding="utf-8")
                    if content.strip():
                        parts.append(f"--- {rule_file.name} ---\n{content.strip()}")
                except Exception:
                    continue
    return "\n\n".join(parts)


def load_skill_definitions(base_dir: str | Path) -> List[Dict[str, str]]:
    """Auto-discover skills from .aegis/skills/ directory."""
    skills = []
    skills_dir = Path(base_dir) / ".aegis" / "skills"
    if not skills_dir.is_dir():
        return skills
    for skill_dir in sorted(skills_dir.iterdir()):
        skill_file = skill_dir / "SKILL.md"
        if skill_file.is_file():
            try:
                content = skill_file.read_text(encoding="utf-8")
                name = skill_dir.name
                desc = ""
                if content.startswith("---"):
                    lines = content.split("\n")
                    for line in lines[1:]:
                        if line.strip() == "---":
                            break
                        if line.startswith("description:"):
                            desc = line.split(":", 1)[1].strip()
                skills.append({"name": name, "description": desc, "path": str(skill_file)})
            except Exception:
                continue
    return skills
