"""Proactive heartbeat engine — OpenClaw-inspired background awareness system.

Architecture overview
=====================
Inspired by OpenClaw's proactive heartbeat model, this module gives Aegis the
ability to *wake itself up* on a configurable interval and perform a round of
ambient checks — pending tasks, system resource alerts, cron jobs due, and
memory/RAG insights — without waiting for a user prompt.

The design decouples three concerns:

1. **Event detection** (``HeartbeatEngine``) — a pure-logic layer that runs
   every check, produces ``HeartbeatEvent`` objects, persists them, and
   exposes acknowledgement/lifecycle APIs.

2. **Scheduling** (``HeartbeatRunner``) — a thin background thread that sleeps
   for the configured interval, calls ``engine.tick()``, and hands the
   resulting events to a caller-supplied callback.  The runner is
   intentionally stateless so callers can swap it for asyncio tasks or
   OS-level schedulers.

3. **Wake requests** — an external thread or signal handler can call
   ``engine.wake()`` to force an immediate heartbeat tick, bypassing the
   sleep cycle.  If the agent is currently processing (busy), the wake is
   silently dropped to avoid re-entrance.

Quiet hours
-----------
During configured quiet hours (e.g. 23:00 – 07:00), only ``CRITICAL``-level
events are surfaced; routine ``ping`` and ``insight`` events are suppressed
to avoid noisy off-hours notifications.

Persistence
-----------
Event history is persisted to ``memory/heartbeat_events.json`` so events
survive restarts.  The heartbeat config lives alongside it at
``memory/heartbeat.json``.

Usage::

    from core.heartbeat import HeartbeatEngine, HeartbeatRunner, HeartbeatConfig

    config = HeartbeatConfig(interval_seconds=60)
    engine = HeartbeatEngine(base_dir, config)
    runner = HeartbeatRunner(engine, callback=lambda evts: print(evts))
    runner.start()
    # … later …
    runner.stop()
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.heartbeat")


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

class HeartbeatKind(str, Enum):
    """Category of heartbeat event."""
    PING = "ping"
    ALERT = "alert"
    REMINDER = "reminder"
    INSIGHT = "insight"


@dataclass
class HeartbeatEvent:
    """A single occurrence surfaced by the heartbeat engine."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    kind: str = HeartbeatKind.PING.value
    source: str = ""
    message: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    acknowledged: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HeartbeatEvent":
        return cls(
            id=d.get("id", uuid.uuid4().hex[:12]),
            timestamp=d.get("timestamp", ""),
            kind=d.get("kind", HeartbeatKind.PING.value),
            source=d.get("source", ""),
            message=d.get("message", ""),
            data=d.get("data", {}),
            acknowledged=d.get("acknowledged", False),
        )


@dataclass
class HeartbeatConfig:
    """Configuration for the heartbeat engine."""
    interval_seconds: int = 300
    enabled: bool = True
    check_pending_tasks: bool = True
    check_system_alerts: bool = True
    check_cron_jobs: bool = True
    check_memory_insights: bool = True
    quiet_hours_start: int = 23
    quiet_hours_end: int = 7

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HeartbeatConfig":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# Heartbeat engine
# ---------------------------------------------------------------------------

class HeartbeatEngine:
    """Core heartbeat logic — runs checks and manages events.

    Parameters
    ----------
    base_dir:
        Root directory of the Aegis project (used to locate ``memory/``).
    config:
        Optional override; otherwise loaded from ``memory/heartbeat.json``.
    """

    # Thresholds for system-alert checks
    CPU_THRESHOLD: float = 90.0
    MEMORY_THRESHOLD: float = 90.0
    DISK_THRESHOLD: float = 95.0

    def __init__(self, base_dir: str | Path, config: Optional[HeartbeatConfig] = None) -> None:
        self.base_dir = Path(base_dir)
        self.memory_dir = self.base_dir / "memory"
        self.memory_dir.mkdir(parents=True, exist_ok=True)

        self._config_path = self.memory_dir / "heartbeat.json"
        self._events_path = self.memory_dir / "heartbeat_events.json"
        self._lock = threading.Lock()
        self._busy = False
        self._running = False

        # Events ring buffer (in-memory mirror of persisted events)
        self._events: List[HeartbeatEvent] = []
        self._last_tick: Optional[str] = None
        self._tick_count: int = 0

        # Load config
        if config is not None:
            self._config = config
        else:
            self._config = self._load_config()

        # Load persisted events
        self._load_events()

    # -- Configuration -------------------------------------------------------

    @property
    def config(self) -> HeartbeatConfig:
        return self._config

    def configure(self, **kwargs: Any) -> None:
        """Update one or more config fields at runtime."""
        for key, value in kwargs.items():
            if hasattr(self._config, key):
                setattr(self._config, key, value)
            else:
                logger.warning("Unknown heartbeat config key: %s", key)
        self._save_config()

    def _load_config(self) -> HeartbeatConfig:
        if self._config_path.exists():
            try:
                with open(self._config_path, "r", encoding="utf-8") as fh:
                    return HeartbeatConfig.from_dict(json.load(fh))
            except Exception:
                logger.warning("Failed to load heartbeat config; using defaults")
        return HeartbeatConfig()

    def _save_config(self) -> None:
        try:
            tmp = self._config_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._config.to_dict(), fh, indent=2)
            os.replace(str(tmp), str(self._config_path))
        except Exception:
            logger.exception("Failed to persist heartbeat config")

    # -- Lifecycle ------------------------------------------------------------

    def start(self) -> None:
        """Mark engine as active."""
        self._running = True
        logger.info("HeartbeatEngine started (interval=%ds)", self._config.interval_seconds)

    def stop(self) -> None:
        """Mark engine as inactive and persist final state."""
        self._running = False
        self._save_events()
        logger.info("HeartbeatEngine stopped")

    # -- Busy state -----------------------------------------------------------

    def is_busy(self) -> bool:
        """Return ``True`` if the agent is actively processing a request."""
        return self._busy

    def set_busy(self, busy: bool) -> None:
        """Set the busy flag.  When busy, ``wake()`` requests are dropped."""
        self._busy = busy

    # -- Wake -----------------------------------------------------------------

    def wake(self) -> bool:
        """Force an immediate heartbeat tick.

        Returns ``True`` if the tick was executed, ``False`` if skipped because
        the agent is busy.
        """
        if self._busy:
            logger.debug("Wake requested but agent is busy — skipping")
            return False
        logger.info("Wake requested — running immediate tick")
        events = self.tick()
        return True

    # -- Tick -----------------------------------------------------------------

    def tick(self) -> List[HeartbeatEvent]:
        """Execute all configured checks and return newly产生的 events."""
        if not self._config.enabled:
            return []

        events: List[HeartbeatEvent] = []

        if self._config.check_pending_tasks:
            ev = self._check_pending_tasks()
            if ev is not None:
                events.append(ev)

        if self._config.check_system_alerts:
            events.extend(self._check_system_alerts())

        if self._config.check_cron_jobs:
            events.extend(self._check_cron_jobs())

        if self._config.check_memory_insights:
            ev = self._check_memory_insights()
            if ev is not None:
                events.append(ev)

        # Suppress routine events during quiet hours (keep alerts & reminders)
        if self._is_quiet_hours():
            events = [
                e for e in events
                if e.kind in (HeartbeatKind.ALERT.value, HeartbeatKind.REMINDER.value)
            ]

        with self._lock:
            self._events.extend(events)
            self._last_tick = datetime.now(timezone.utc).isoformat()
            self._tick_count += 1

        if events:
            logger.info("Heartbeat tick produced %d event(s)", len(events))
            self._save_events()
        else:
            logger.debug("Heartbeat tick produced 0 events")

        return events

    # -- Event management -----------------------------------------------------

    def acknowledge(self, event_id: str) -> bool:
        """Mark an event as acknowledged. Returns ``True`` if found."""
        with self._lock:
            for ev in self._events:
                if ev.id == event_id and not ev.acknowledged:
                    ev.acknowledged = True
                    self._save_events()
                    logger.debug("Event %s acknowledged", event_id)
                    return True
        logger.debug("Event %s not found or already acknowledged", event_id)
        return False

    def get_pending_events(self) -> List[HeartbeatEvent]:
        """Return all unacknowledged events."""
        with self._lock:
            return [e for e in self._events if not e.acknowledged]

    def get_history(self, limit: int = 50) -> List[HeartbeatEvent]:
        """Return the most recent events (acknowledged or not), newest first."""
        with self._lock:
            return list(reversed(self._events[-limit:]))

    def get_status(self) -> Dict[str, Any]:
        """Return engine statistics and metadata."""
        with self._lock:
            pending = sum(1 for e in self._events if not e.acknowledged)
            return {
                "enabled": self._config.enabled,
                "busy": self._busy,
                "running": self._running,
                "interval_seconds": self._config.interval_seconds,
                "tick_count": self._tick_count,
                "last_tick": self._last_tick,
                "total_events": len(self._events),
                "pending_events": pending,
                "quiet_hours_active": self._is_quiet_hours(),
            }

    # -- Internal checks ------------------------------------------------------

    def _check_pending_tasks(self) -> Optional[HeartbeatEvent]:
        """Check the daemon task queue for items needing attention."""
        try:
            import sqlite3 as _sqlite3

            db_path = self.base_dir / "memory" / "daemon.db"
            if not db_path.exists():
                return None

            conn = _sqlite3.connect(str(db_path))
            try:
                pending = conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE status='pending'"
                ).fetchone()[0]
                dead_letter = conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE status='dead_letter'"
                ).fetchone()[0]
            finally:
                conn.close()

            if dead_letter > 0:
                return HeartbeatEvent(
                    kind=HeartbeatKind.REMINDER.value,
                    source="pending_tasks",
                    message=f"{dead_letter} task(s) in dead-letter queue need review",
                    data={"pending": pending, "dead_letter": dead_letter},
                )
            if pending > 5:
                return HeartbeatEvent(
                    kind=HeartbeatKind.REMINDER.value,
                    source="pending_tasks",
                    message=f"{pending} tasks queued for processing",
                    data={"pending": pending, "dead_letter": dead_letter},
                )
        except Exception:
            logger.debug("Could not check daemon task queue", exc_info=True)
        return None

    def _check_system_alerts(self) -> List[HeartbeatEvent]:
        """Monitor CPU, memory, and disk usage for threshold breaches."""
        events: List[HeartbeatEvent] = []
        try:
            import psutil  # type: ignore[import-untyped]
        except ImportError:
            logger.debug("psutil not available — skipping system alerts")
            return events

        try:
            cpu = psutil.cpu_percent(interval=0.1)
            if cpu >= self.CPU_THRESHOLD:
                events.append(HeartbeatEvent(
                    kind=HeartbeatKind.ALERT.value,
                    source="system_cpu",
                    message=f"High CPU usage: {cpu:.1f}%",
                    data={"cpu_percent": cpu, "threshold": self.CPU_THRESHOLD},
                ))
        except Exception:
            logger.debug("CPU check failed", exc_info=True)

        try:
            mem = psutil.virtual_memory()
            if mem.percent >= self.MEMORY_THRESHOLD:
                events.append(HeartbeatEvent(
                    kind=HeartbeatKind.ALERT.value,
                    source="system_memory",
                    message=f"High memory usage: {mem.percent:.1f}%",
                    data={"memory_percent": mem.percent, "threshold": self.MEMORY_THRESHOLD},
                ))
        except Exception:
            logger.debug("Memory check failed", exc_info=True)

        try:
            # Check the primary drive (works cross-platform)
            disk = psutil.disk_usage("/")
            if disk.percent >= self.DISK_THRESHOLD:
                events.append(HeartbeatEvent(
                    kind=HeartbeatKind.ALERT.value,
                    source="system_disk",
                    message=f"Low disk space: {disk.percent:.1f}% used",
                    data={"disk_percent": disk.percent, "threshold": self.DISK_THRESHOLD},
                ))
        except Exception:
            logger.debug("Disk check failed", exc_info=True)

        return events

    def _check_cron_jobs(self) -> List[HeartbeatEvent]:
        """Check whether any cron jobs are due for execution."""
        events: List[HeartbeatEvent] = []
        try:
            import sqlite3 as _sqlite3

            db_path = self.base_dir / "memory" / "cron.db"
            if not db_path.exists():
                return events

            conn = _sqlite3.connect(str(db_path))
            try:
                now = datetime.now(timezone.utc).isoformat()
                rows = conn.execute(
                    "SELECT id, name, payload FROM jobs WHERE enabled=1 AND next_run <= ?",
                    (now,),
                ).fetchall()
            finally:
                conn.close()

            for job_id, name, payload in rows:
                events.append(HeartbeatEvent(
                    kind=HeartbeatKind.REMINDER.value,
                    source="cron_job",
                    message=f"Cron job '{name}' is due for execution",
                    data={"job_id": job_id, "name": name, "payload_preview": payload[:200]},
                ))
        except Exception:
            logger.debug("Could not check cron database", exc_info=True)
        return events

    def _check_memory_insights(self) -> Optional[HeartbeatEvent]:
        """Check the memory index for new insights worth surfacing."""
        try:
            index_path = self.base_dir / "memory" / "tools_index.json"
            if not index_path.exists():
                return None

            with open(index_path, "r", encoding="utf-8") as fh:
                index = json.load(fh)

            records = index.get("records", [])
            # Detect recently added tools (within last heartbeat interval)
            recent_threshold = time.time() - self._config.interval_seconds
            new_tools: List[str] = []
            for rec in records:
                created = rec.get("created_at", "")
                if created:
                    try:
                        dt = datetime.fromisoformat(created)
                        ts = dt.timestamp() if dt.tzinfo else dt.replace(
                            tzinfo=timezone.utc
                        ).timestamp()
                        if ts >= recent_threshold:
                            new_tools.append(rec.get("name", "unknown"))
                    except (ValueError, TypeError):
                        pass

            if new_tools:
                return HeartbeatEvent(
                    kind=HeartbeatKind.INSIGHT.value,
                    source="memory_insights",
                    message=f"{len(new_tools)} new tool(s) added to memory: {', '.join(new_tools[:5])}",
                    data={"new_tools": new_tools},
                )
        except Exception:
            logger.debug("Could not check memory index", exc_info=True)
        return None

    # -- Quiet hours ----------------------------------------------------------

    def _is_quiet_hours(self) -> bool:
        """Return ``True`` if the current time falls within quiet hours."""
        hour = datetime.now().hour
        start = self._config.quiet_hours_start
        end = self._config.quiet_hours_end
        if start > end:
            # Wraps around midnight, e.g. 23 → 7
            return hour >= start or hour < end
        return start <= hour < end

    # -- Persistence ----------------------------------------------------------

    def _save_events(self) -> None:
        """Persist the event list to disk."""
        try:
            payload = [e.to_dict() for e in self._events]
            tmp = self._events_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(str(tmp), str(self._events_path))
        except Exception:
            logger.exception("Failed to persist heartbeat events")

    def _load_events(self) -> None:
        """Load persisted events from disk."""
        if not self._events_path.exists():
            return
        try:
            with open(self._events_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self._events = [HeartbeatEvent.from_dict(d) for d in data]
            logger.debug("Loaded %d persisted heartbeat events", len(self._events))
        except Exception:
            logger.warning("Failed to load heartbeat events; starting fresh")
            self._events = []


# ---------------------------------------------------------------------------
# Background runner
# ---------------------------------------------------------------------------

class HeartbeatRunner:
    """Background thread that drives the heartbeat engine on a fixed interval.

    Parameters
    ----------
    engine:
        The ``HeartbeatEngine`` instance to tick.
    callback:
        Invoked with ``List[HeartbeatEvent]`` each time the engine produces
        events (empty list included when nothing was found).
    """

    def __init__(
        self,
        engine: HeartbeatEngine,
        callback: Callable[[List[HeartbeatEvent]], None],
    ) -> None:
        self._engine = engine
        self._callback = callback
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._wake_event = threading.Event()

    def start(self) -> None:
        """Begin the background heartbeat loop."""
        if self._running:
            return
        self._running = True
        self._engine.start()
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="aegis-heartbeat",
        )
        self._thread.start()
        logger.info("HeartbeatRunner started")

    def stop(self) -> None:
        """Signal the loop to exit and wait for the thread to finish."""
        self._running = False
        self._wake_event.set()  # interrupt any sleep
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self._engine.stop()
        logger.info("HeartbeatRunner stopped")

    def wake(self) -> bool:
        """Request an immediate tick from outside the loop.

        Returns ``True`` if the engine executed the tick.
        """
        return self._engine.wake()

    def _loop(self) -> None:
        """Core loop: sleep → tick → callback."""
        while self._running:
            # Respect quiet-hours interval stretch (double the interval when quiet)
            interval = self._engine.config.interval_seconds
            if self._engine._is_quiet_hours():
                interval *= 2

            # Wait for either the interval to elapse or a manual wake
            self._wake_event.clear()
            self._wake_event.wait(timeout=max(interval, 1))

            if not self._running:
                break

            events = self._engine.tick()
            try:
                self._callback(events)
            except Exception:
                logger.exception("Heartbeat callback raised an exception")
