"""Persistent daemon with task queue, heartbeat, and cron scheduling.

Runs Aegis as a background service that:
- Processes tasks from a SQLite-backed queue
- Monitors system health via heartbeat
- Supports scheduled (cron-like) recurring tasks
- Provides a REST API for task management
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import signal
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.daemon")


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DEAD_LETTER = "dead_letter"


class TaskPriority(int, Enum):
    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3


@dataclass
class Task:
    id: str
    prompt: str
    status: TaskStatus = TaskStatus.PENDING
    priority: TaskPriority = TaskPriority.NORMAL
    created_at: str = ""
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    result: Optional[str] = None
    error: Optional[str] = None
    retries: int = 0
    max_retries: int = 3
    scheduled_at: Optional[str] = None
    parent_task_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "status": self.status.value,
            "priority": self.priority.value,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "result": self.result[:500] if self.result else None,
            "error": self.error,
            "retries": self.retries,
            "max_retries": self.max_retries,
            "scheduled_at": self.scheduled_at,
            "parent_task_id": self.parent_task_id,
        }


@dataclass
class Schedule:
    id: str
    name: str
    prompt: str
    cron_expr: str
    enabled: bool = True
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    created_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "prompt": self.prompt,
            "cron_expr": self.cron_expr,
            "enabled": self.enabled,
            "last_run": self.last_run,
            "next_run": self.next_run,
            "created_at": self.created_at,
        }


class TaskQueue:
    """SQLite-backed task queue with priority and retry support."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    prompt TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    priority INTEGER DEFAULT 1,
                    created_at TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    result TEXT,
                    error TEXT,
                    retries INTEGER DEFAULT 0,
                    max_retries INTEGER DEFAULT 3,
                    scheduled_at TEXT,
                    parent_task_id TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    cron_expr TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    last_run TEXT,
                    next_run TEXT,
                    created_at TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    type TEXT,
                    message TEXT,
                    read INTEGER DEFAULT 0,
                    created_at TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_priority ON tasks(priority DESC)")
            conn.commit()
            conn.close()

    def enqueue(self, task: Task) -> Task:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute(
                "INSERT INTO tasks (id, prompt, status, priority, created_at, max_retries, scheduled_at, parent_task_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (task.id, task.prompt, task.status.value, task.priority.value,
                 task.created_at, task.max_retries, task.scheduled_at, task.parent_task_id),
            )
            conn.commit()
            conn.close()
        return task

    def dequeue(self) -> Optional[Task]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM tasks WHERE status='pending' ORDER BY priority DESC, created_at ASC LIMIT 1"
            ).fetchone()
            if row:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE tasks SET status='running', started_at=? WHERE id=?",
                    (now, row["id"]),
                )
                conn.commit()
                task = self._row_to_task(row, status="running", started_at=now)
                conn.close()
                return task
            conn.close()
            return None

    def complete(self, task_id: str, result: str) -> None:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            now = datetime.now().isoformat()
            conn.execute(
                "UPDATE tasks SET status='completed', result=?, completed_at=? WHERE id=?",
                (result[:10000], now, task_id),
            )
            conn.commit()
            conn.close()

    def fail(self, task_id: str, error: str) -> None:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            row = conn.execute("SELECT retries, max_retries FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row and row[0] < row[1]:
                conn.execute(
                    "UPDATE tasks SET status='pending', error=?, retries=retries+1 WHERE id=?",
                    (error[:2000], task_id),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET status='dead_letter', error=? WHERE id=?",
                    (error[:2000], task_id),
                )
            conn.commit()
            conn.close()

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute(
                "UPDATE tasks SET status='cancelled' WHERE id=? AND status IN ('pending','running')",
                (task_id,),
            )
            conn.commit()
            changed = conn.total_changes > 0
            conn.close()
            return changed

    def list_tasks(self, status: Optional[str] = None, limit: int = 50) -> List[Task]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            if status:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status=? ORDER BY priority DESC, created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY priority DESC, created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            conn.close()
            return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: str) -> Optional[Task]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.close()
            return self._row_to_task(row) if row else None

    def stats(self) -> Dict[str, int]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            counts = {}
            for status in ["pending", "running", "completed", "failed", "cancelled", "dead_letter"]:
                row = conn.execute("SELECT COUNT(*) FROM tasks WHERE status=?", (status,)).fetchone()
                counts[status] = row[0]
            counts["total"] = sum(counts.values())
            conn.close()
            return counts

    def add_alert(self, alert_type: str, message: str) -> None:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute(
                "INSERT INTO alerts (type, message, created_at) VALUES (?, ?, ?)",
                (alert_type, message, datetime.now().isoformat()),
            )
            conn.commit()
            conn.close()

    def get_alerts(self, unread_only: bool = False, limit: int = 20) -> List[Dict]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            if unread_only:
                rows = conn.execute(
                    "SELECT * FROM alerts WHERE read=0 ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM alerts ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            conn.close()
            return [dict(r) for r in rows]

    def mark_alerts_read(self) -> None:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute("UPDATE alerts SET read=1")
            conn.commit()
            conn.close()

    def add_schedule(self, schedule: Schedule) -> Schedule:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute(
                "INSERT INTO schedules (id, name, prompt, cron_expr, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (schedule.id, schedule.name, schedule.prompt, schedule.cron_expr,
                 1 if schedule.enabled else 0, schedule.created_at),
            )
            conn.commit()
            conn.close()
        return schedule

    def list_schedules(self) -> List[Schedule]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM schedules ORDER BY created_at DESC").fetchall()
            conn.close()
            return [Schedule(
                id=r["id"], name=r["name"], prompt=r["prompt"], cron_expr=r["cron_expr"],
                enabled=bool(r["enabled"]), last_run=r["last_run"], next_run=r["next_run"],
                created_at=r["created_at"],
            ) for r in rows]

    def delete_schedule(self, schedule_id: str) -> bool:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
            conn.commit()
            changed = conn.total_changes > 0
            conn.close()
            return changed

    @staticmethod
    def _row_to_task(row: sqlite3.Row, **overrides: Any) -> Task:
        d = dict(row)
        d.update(overrides)
        return Task(
            id=d["id"],
            prompt=d["prompt"],
            status=TaskStatus(d.get("status", "pending")),
            priority=TaskPriority(d.get("priority", 1)),
            created_at=d.get("created_at", ""),
            started_at=d.get("started_at"),
            completed_at=d.get("completed_at"),
            result=d.get("result"),
            error=d.get("error"),
            retries=d.get("retries", 0),
            max_retries=d.get("max_retries", 3),
            scheduled_at=d.get("scheduled_at"),
            parent_task_id=d.get("parent_task_id"),
        )


class Heartbeat:
    """Periodic system health check."""

    def __init__(self, task_queue: TaskQueue) -> None:
        self.task_queue = task_queue
        self._running = False

    def check(self) -> Dict[str, Any]:
        import platform
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            health = {
                "status": "healthy",
                "cpu_percent": cpu,
                "memory_percent": mem.percent,
                "memory_used_gb": round(mem.used / (1024**3), 1),
                "disk_percent": disk.percent,
                "disk_free_gb": round(disk.free / (1024**3), 1),
                "platform": platform.system(),
                "timestamp": datetime.now().isoformat(),
            }
            if cpu > 90:
                self.task_queue.add_alert("warning", f"High CPU: {cpu}%")
                health["status"] = "degraded"
            if mem.percent > 90:
                self.task_queue.add_alert("warning", f"High memory: {mem.percent}%")
                health["status"] = "degraded"
            if disk.percent > 95:
                self.task_queue.add_alert("critical", f"Low disk: {disk.percent}% used")
                health["status"] = "critical"
            return health
        except ImportError:
            return {"status": "unknown", "error": "psutil not installed", "timestamp": datetime.now().isoformat()}


class AegisDaemon:
    """Main daemon that runs the task queue processing loop."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self.task_queue = TaskQueue(Path(config.base_dir) / "memory" / "daemon.db")
        self.heartbeat = Heartbeat(self.task_queue)
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._brain: Any = None

    def _get_brain(self) -> Any:
        if self._brain is None:
            from core.brain import Brain
            from core.config import Config
            from core.memory import Memory
            from core.tools_mgr import ToolsManager
            if isinstance(self.config, Config):
                config = self.config
            else:
                from core.config import load_config
                config = load_config(str(self.config.base_dir) + "/config.yaml")
            tools_mgr = ToolsManager(config.tools_path())
            memory = Memory(config.memory_path())
            self._brain = Brain(config, tools_mgr, memory)
        return self._brain

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="aegis-daemon")
        self._thread.start()
        logger.info("Aegis daemon started")

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=10)
        logger.info("Aegis daemon stopped")

    def _loop(self) -> None:
        last_heartbeat = 0
        while self._running:
            try:
                now = time.time()
                # Heartbeat every 60 seconds
                if now - last_heartbeat > 60:
                    self.heartbeat.check()
                    last_heartbeat = now
                # Process tasks
                task = self.task_queue.dequeue()
                if task:
                    self._process_task(task)
                else:
                    time.sleep(5)
            except Exception as e:
                logger.error("Daemon loop error: %s", e)
                time.sleep(10)

    def _process_task(self, task: Task) -> None:
        logger.info("Processing task %s: %s", task.id, task.prompt[:60])
        try:
            brain = self._get_brain()
            result = asyncio.run(brain.handle_request(task.prompt))
            if result.success:
                self.task_queue.complete(task.id, result.output or "")
                logger.info("Task %s completed", task.id)
            else:
                self.task_queue.fail(task.id, result.error or "Unknown error")
                logger.warning("Task %s failed: %s", task.id, result.error)
        except Exception as e:
            self.task_queue.fail(task.id, str(e))
            logger.error("Task %s error: %s", task.id, e)

    def submit_task(self, prompt: str, priority: int = 1) -> Task:
        task_id = f"t_{int(time.time()*1000)}_{hashlib.md5(prompt.encode()).hexdigest()[:6]}"
        task = Task(
            id=task_id,
            prompt=prompt,
            priority=TaskPriority(priority),
            created_at=datetime.now().isoformat(),
        )
        return self.task_queue.enqueue(task)


_daemon: Optional[AegisDaemon] = None


def get_daemon(config: Any = None) -> Optional[AegisDaemon]:
    global _daemon
    if _daemon is None and config is not None:
        _daemon = AegisDaemon(config)
    return _daemon
