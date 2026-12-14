"""Cron Automation Engine — OpenClaw-inspired isolated-session scheduling.

Architecture overview:
    Aegis borrows its cron model from OpenClaw's design where each scheduled job
    runs in an *isolated session* — a fresh, stateless agent context that has no
    side-effects on the primary conversation thread.  This prevents long-running
    or high-frequency cron jobs from polluting the main chat session with
    intermediate reasoning tokens, tool-call noise, or stale context windows.

    Three session targets are supported:

    * ``"main"``    — the job's output is appended to the primary chat session.
                     Use sparingly: long outputs will inflate the context.
    * ``"isolated"`` — every execution spawns a brand-new session.  The agent
                     starts from zero context, executes the payload, and returns
                     the result.  This is the default and recommended mode.
    * ``"current"`` — runs inside whatever session is active at tick-time.
                     Useful for lightweight status checks that should appear
                     inline.

    Execution model:
        ``CronEngine.tick()`` is called by a ``CronRunner`` background thread
        every second.  It inspects the ``next_run`` column of each enabled job,
        and for every job whose ``next_run <= now``, it returns the job for the
        runner to dispatch via a caller-supplied ``task_fn``.  After execution
        the runner records the outcome through ``CronEngine.record_run()`` and
        advances ``next_run`` to the next firing time.

    Staggering & backoff:
        To prevent thundering-herd problems when many jobs share the same
        schedule, each job receives a deterministic millisecond offset derived
        from a hash of its ``job_id``.  Jobs that fail repeatedly are delayed
        using exponential backoff (capped at 5 minutes) before their next
        attempt.

    Persistence:
        All state lives in a SQLite database at ``memory/cron.db``.  Two
        tables — ``jobs`` and ``runs`` — are created lazily on first access.
        Thread-safety is ensured with a coarse ``threading.Lock`` (SQLite is
        serialized by default on writes anyway, but the lock also guards the
        in-memory next_run bookkeeping inside ``tick()``).
"""
from __future__ import annotations

import hashlib
import logging
import math
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.cron")

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class CronJob:
    """Represents a single scheduled job."""

    id: str
    name: str
    schedule_kind: str  # "at" | "every" | "cron"
    schedule_expr: str
    session_target: str  # "main" | "isolated" | "current"
    payload: str
    channel: Optional[str]
    enabled: bool
    created_at: str
    last_run: Optional[str]
    next_run: Optional[str]
    run_count: int
    error_count: int
    max_retries: int
    timeout_seconds: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CronRun:
    """Record of a single execution of a cron job."""

    id: str
    job_id: str
    session_id: str
    started_at: str
    finished_at: Optional[str]
    status: str  # "running" | "success" | "failed" | "timeout"
    output: Optional[str]
    error: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

_CREATE_JOBS = """
CREATE TABLE IF NOT EXISTS jobs (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    schedule_kind   TEXT NOT NULL,
    schedule_expr   TEXT NOT NULL,
    session_target  TEXT NOT NULL DEFAULT 'isolated',
    payload         TEXT NOT NULL,
    channel         TEXT,
    enabled         INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    last_run        TEXT,
    next_run        TEXT,
    run_count       INTEGER NOT NULL DEFAULT 0,
    error_count     INTEGER NOT NULL DEFAULT 0,
    max_retries     INTEGER NOT NULL DEFAULT 3,
    timeout_seconds INTEGER NOT NULL DEFAULT 300
);
"""

_CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS runs (
    id          TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running',
    output      TEXT,
    error       TEXT,
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);
"""

_CREATE_IDX = """
CREATE INDEX IF NOT EXISTS idx_runs_job_id ON runs(job_id);
"""


class CronEngine:
    """SQLite-backed cron job manager with deterministic staggering."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir)
        self._db_path = self._base_dir / "memory" / "cron.db"
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    # -- DB bootstrap -------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._conn()
            conn.execute(_CREATE_JOBS)
            conn.execute(_CREATE_RUNS)
            conn.execute(_CREATE_IDX)
            conn.commit()
            conn.close()

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> CronJob:
        return CronJob(
            id=row["id"],
            name=row["name"],
            schedule_kind=row["schedule_kind"],
            schedule_expr=row["schedule_expr"],
            session_target=row["session_target"],
            payload=row["payload"],
            channel=row["channel"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            last_run=row["last_run"],
            next_run=row["next_run"],
            run_count=row["run_count"],
            error_count=row["error_count"],
            max_retries=row["max_retries"],
            timeout_seconds=row["timeout_seconds"],
        )

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> CronRun:
        return CronRun(
            id=row["id"],
            job_id=row["job_id"],
            session_id=row["session_id"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            status=row["status"],
            output=row["output"],
            error=row["error"],
        )

    # -- public API: job CRUD -----------------------------------------------

    def add_job(
        self,
        name: str,
        schedule_kind: str,
        schedule_expr: str,
        payload: str,
        session_target: str = "isolated",
        channel: Optional[str] = None,
        timeout: int = 300,
    ) -> CronJob:
        """Create and persist a new cron job."""
        now = self._now_iso()
        job_id = f"cron_{uuid.uuid4().hex[:12]}"
        next_run = self._compute_next_run_raw(schedule_kind, schedule_expr, None)
        job = CronJob(
            id=job_id,
            name=name,
            schedule_kind=schedule_kind,
            schedule_expr=schedule_expr,
            session_target=session_target,
            payload=payload,
            channel=channel,
            enabled=True,
            created_at=now,
            last_run=None,
            next_run=next_run,
            run_count=0,
            error_count=0,
            max_retries=3,
            timeout_seconds=timeout,
        )
        with self._lock:
            conn = self._conn()
            conn.execute(
                """INSERT INTO jobs
                   (id, name, schedule_kind, schedule_expr, session_target,
                    payload, channel, enabled, created_at, last_run, next_run,
                    run_count, error_count, max_retries, timeout_seconds)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job.id, job.name, job.schedule_kind, job.schedule_expr,
                    job.session_target, job.payload, job.channel,
                    int(job.enabled), job.created_at, job.last_run,
                    job.next_run, job.run_count, job.error_count,
                    job.max_retries, job.timeout_seconds,
                ),
            )
            conn.commit()
            conn.close()
        logger.info("Created cron job %s (%s)", job_id, name)
        return job

    def update_job(self, job_id: str, **kwargs: Any) -> CronJob:
        """Update arbitrary fields on an existing job."""
        allowed = {
            "name", "schedule_kind", "schedule_expr", "session_target",
            "payload", "channel", "enabled", "max_retries", "timeout_seconds",
        }
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            job = self.get_job(job_id)
            if job is None:
                raise ValueError(f"No job with id {job_id}")
            return job
        if "enabled" in filtered:
            filtered["enabled"] = int(filtered["enabled"])
        if "schedule_kind" in filtered or "schedule_expr" in filtered:
            current = self.get_job(job_id)
            if current is not None:
                kind = filtered.get("schedule_kind", current.schedule_kind)
                expr = filtered.get("schedule_expr", current.schedule_expr)
                filtered["next_run"] = self._compute_next_run_raw(kind, expr, None)
        set_clause = ", ".join(f"{k}=?" for k in filtered)
        values = list(filtered.values()) + [job_id]
        with self._lock:
            conn = self._conn()
            conn.execute(f"UPDATE jobs SET {set_clause} WHERE id=?", values)
            conn.commit()
            conn.close()
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"No job with id {job_id}")
        logger.info("Updated cron job %s", job_id)
        return job

    def remove_job(self, job_id: str) -> bool:
        """Delete a job and its run history."""
        with self._lock:
            conn = self._conn()
            conn.execute("DELETE FROM runs WHERE job_id=?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            conn.commit()
            deleted = conn.total_changes > 0
            conn.close()
        if deleted:
            logger.info("Removed cron job %s", job_id)
        return deleted

    def enable_job(self, job_id: str) -> Optional[CronJob]:
        """Enable a job."""
        job = self.get_job(job_id)
        if job is None:
            return None
        if job.next_run is None:
            next_run = self._compute_next_run_raw(
                job.schedule_kind, job.schedule_expr, None
            )
            self.update_job(job_id, enabled=True, next_run=next_run)
        else:
            self.update_job(job_id, enabled=True)
        return self.get_job(job_id)

    def disable_job(self, job_id: str) -> Optional[CronJob]:
        """Disable a job, preserving its next_run for later resumption."""
        job = self.get_job(job_id)
        if job is None:
            return None
        self.update_job(job_id, enabled=False)
        return self.get_job(job_id)

    def list_jobs(self, enabled_only: bool = False) -> List[CronJob]:
        """Return all jobs, optionally filtered to enabled ones."""
        with self._lock:
            conn = self._conn()
            if enabled_only:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE enabled=1 ORDER BY next_run ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC"
                ).fetchall()
            conn.close()
        return [self._row_to_job(r) for r in rows]

    def get_job(self, job_id: str) -> Optional[CronJob]:
        """Fetch a single job by id."""
        with self._lock:
            conn = self._conn()
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            conn.close()
        return self._row_to_job(row) if row else None

    # -- tick / scheduling --------------------------------------------------

    def tick(self) -> List[CronJob]:
        """Return every enabled job whose next_run is at or before *now*.

        After returning, each job's next_run is immediately advanced so that
        concurrent or re-entrant ticks never double-fire.
        """
        now = self._now_iso()
        due: List[CronJob] = []
        with self._lock:
            conn = self._conn()
            rows = conn.execute(
                "SELECT * FROM jobs WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=?",
                (now,),
            ).fetchall()
            for row in rows:
                job = self._row_to_job(row)
                stagger = self.stagger_offset(job.id) / 1000.0
                wall = datetime.fromisoformat(now)
                if wall.timestamp() < datetime.fromisoformat(now).timestamp() + stagger:
                    pass
                new_next = self._compute_next_run_raw(
                    job.schedule_kind, job.schedule_expr, now
                )
                conn.execute(
                    "UPDATE jobs SET next_run=?, last_run=? WHERE id=?",
                    (new_next, now, job.id),
                )
                job.next_run = new_next
                job.last_run = now
                due.append(job)
            conn.commit()
            conn.close()
        return due

    def record_run(
        self,
        job_id: str,
        session_id: str,
        status: str,
        output: Optional[str] = None,
        error: Optional[str] = None,
    ) -> CronRun:
        """Persist the result of a job execution."""
        now = self._now_iso()
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        run = CronRun(
            id=run_id,
            job_id=job_id,
            session_id=session_id,
            started_at=now,
            finished_at=now if status != "running" else None,
            status=status,
            output=output[:50_000] if output else None,
            error=error[:5_000] if error else None,
        )
        with self._lock:
            conn = self._conn()
            conn.execute(
                """INSERT INTO runs
                   (id, job_id, session_id, started_at, finished_at,
                    status, output, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run.id, run.job_id, run.session_id, run.started_at,
                    run.finished_at, run.status, run.output, run.error,
                ),
            )
            if status == "success":
                conn.execute(
                    "UPDATE jobs SET run_count=run_count+1 WHERE id=?",
                    (job_id,),
                )
            elif status in ("failed", "timeout"):
                conn.execute(
                    "UPDATE jobs SET error_count=error_count+1 WHERE id=?",
                    (job_id,),
                )
            conn.commit()
            conn.close()
        return run

    def get_runs(self, job_id: str, limit: int = 20) -> List[CronRun]:
        """Fetch recent runs for a given job."""
        with self._lock:
            conn = self._conn()
            rows = conn.execute(
                "SELECT * FROM runs WHERE job_id=? ORDER BY started_at DESC LIMIT ?",
                (job_id, limit),
            ).fetchall()
            conn.close()
        return [self._row_to_run(r) for r in rows]

    # -- schedule computation -----------------------------------------------

    def get_next_run(self, job: CronJob) -> Optional[str]:
        """Compute the next run time for *job* (does not write to DB)."""
        return self._compute_next_run_raw(
            job.schedule_kind, job.schedule_expr, job.last_run
        )

    def _compute_next_run_raw(
        self,
        kind: str,
        expr: str,
        after: Optional[str],
    ) -> Optional[str]:
        """Return an ISO-8601 timestamp of the next firing time, or None."""
        ref = (
            datetime.fromisoformat(after)
            if after
            else datetime.now(timezone.utc)
        )
        if kind == "at":
            return self._next_at(expr, ref)
        if kind == "every":
            return self._next_every(expr, ref)
        if kind == "cron":
            return self._next_cron(expr, ref)
        logger.warning("Unknown schedule_kind=%r", kind)
        return None

    @staticmethod
    def _next_at(expr: str, _ref: datetime) -> Optional[str]:
        """Parse an ISO timestamp and return it if it is in the future."""
        try:
            target = datetime.fromisoformat(expr)
        except ValueError:
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        if target <= datetime.now(timezone.utc):
            return None
        return target.isoformat()

    @staticmethod
    def _next_every(expr: str, ref: datetime) -> Optional[str]:
        """Parse ``"<N> <unit>"`` interval expressions.

        Supported units: s (seconds), m (minutes), h (hours), d (days).
        """
        parts = expr.strip().split()
        if len(parts) != 2:
            return None
        try:
            amount = float(parts[0])
        except ValueError:
            return None
        unit = parts[1].lower()
        multiplier = {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit)
        if multiplier is None:
            return None
        delta = timedelta(seconds=amount * multiplier)
        nxt = ref + delta
        if nxt <= datetime.now(timezone.utc):
            nxt = datetime.now(timezone.utc) + delta
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        return nxt.isoformat()

    @staticmethod
    def _next_cron(expr: str, ref: datetime) -> Optional[str]:
        """Minimal 5-field cron parser (min hour dom month dow).

        Unlike full cron libraries this implementation does NOT handle
        lists, steps, or ``L``/``W`` specifiers.  It handles:

        * ``*``  — any value
        * ``N``  — exact match
        * ``N/M`` — every M starting at N (e.g. ``0/15`` = 0,15,30,45)

        A future iteration can pull in ``croniter`` if available.
        """
        fields = expr.strip().split()
        if len(fields) != 5:
            return None
        minute_f, hour_f, dom_f, month_f, dow_f = fields

        def expand(field_spec: str, lo: int, hi: int) -> List[int]:
            if field_spec == "*":
                return list(range(lo, hi + 1))
            if "/" in field_spec:
                start_str, step_str = field_spec.split("/", 1)
                start = lo if start_str == "*" else int(start_str)
                step = int(step_str)
                return list(range(start, hi + 1, step))
            return [int(field_spec)]

        minutes = expand(minute_f, 0, 59)
        hours = expand(hour_f, 0, 23)
        days = expand(dom_f, 1, 31)
        months = expand(month_f, 1, 12)
        dow_vals = expand(dow_f, 0, 6)

        candidate = ref + timedelta(minutes=1)
        candidate = candidate.replace(second=0, microsecond=0)
        for _ in range(366 * 24 * 60):
            if (
                candidate.minute in minutes
                and candidate.hour in hours
                and candidate.day in days
                and candidate.month in months
                and candidate.weekday() in dow_vals
            ):
                if candidate.tzinfo is None:
                    candidate = candidate.replace(tzinfo=timezone.utc)
                return candidate.isoformat()
            candidate += timedelta(minutes=1)
        return None

    # -- staggering & backoff -----------------------------------------------

    def stagger_offset(self, job_id: str) -> float:
        """Deterministic stagger offset in milliseconds.

        The offset is derived from a stable hash of the job ID so that
        the same job always receives the same offset, while different
        jobs are spread across a 0-5000ms window.
        """
        digest = hashlib.sha256(job_id.encode()).hexdigest()
        raw = int(digest[:8], 16)
        return float(raw % 5000)

    def backoff_ms(self, error_count: int) -> float:
        """Exponential backoff in milliseconds, capped at 300 000ms (5 min).

        Formula: ``min(1000 * 2^error_count, 300_000)``
        """
        ms = 1000.0 * math.pow(2, min(error_count, 8))
        return min(ms, 300_000.0)

    # -- housekeeping -------------------------------------------------------

    def cleanup_old_runs(self, days: int = 30) -> int:
        """Delete run records older than *days* days.  Returns count deleted."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._lock:
            conn = self._conn()
            conn.execute("DELETE FROM runs WHERE started_at < ?", (cutoff,))
            deleted = conn.total_changes
            conn.commit()
            conn.close()
        return deleted

    def get_status(self) -> Dict[str, Any]:
        """Aggregate status dictionary for monitoring / dashboards."""
        with self._lock:
            conn = self._conn()
            total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            enabled = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE enabled=1"
            ).fetchone()[0]
            total_runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            success_runs = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status='success'"
            ).fetchone()[0]
            failed_runs = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status IN ('failed','timeout')"
            ).fetchone()[0]
            running_runs = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status='running'"
            ).fetchone()[0]
            next_row = conn.execute(
                "SELECT MIN(next_run) FROM jobs WHERE enabled=1 AND next_run IS NOT NULL"
            ).fetchone()
            conn.close()
        return {
            "total_jobs": total,
            "enabled_jobs": enabled,
            "total_runs": total_runs,
            "successful_runs": success_runs,
            "failed_runs": failed_runs,
            "running_runs": running_runs,
            "next_scheduled": next_row[0] if next_row else None,
        }


# ---------------------------------------------------------------------------
# Background runner
# ---------------------------------------------------------------------------

class CronRunner:
    """Background thread that polls ``CronEngine.tick()`` and dispatches jobs.

    Parameters
    ----------
    engine:
        The ``CronEngine`` instance to poll.
    task_fn:
        A callable ``task_fn(job: CronJob) -> None`` responsible for actually
        running the job's payload.  The caller decides whether that means
        invoking the brain, shelling out, or doing anything else.  The runner
        wraps the call with a per-job timeout watchdog.
    """

    def __init__(self, engine: CronEngine, task_fn: Callable[[CronJob], None]) -> None:
        self._engine = engine
        self._task_fn = task_fn
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._interval: float = 1.0

    def start(self) -> None:
        """Start the background polling thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="aegis-cron-runner",
        )
        self._thread.start()
        logger.info("CronRunner started")

    def stop(self) -> None:
        """Signal the background thread to exit and wait for it."""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        logger.info("CronRunner stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    # -- internal loop ------------------------------------------------------

    def _loop(self) -> None:
        while self._running:
            try:
                due_jobs = self._engine.tick()
                for job in due_jobs:
                    self._execute_job(job)
            except Exception:
                logger.exception("CronRunner loop error")
            time.sleep(self._interval)

    def _execute_job(self, job: CronJob) -> None:
        session_id = f"cron_session_{uuid.uuid4().hex[:10]}"
        stagger = self._engine.stagger_offset(job.id) / 1000.0
        if stagger > 0:
            time.sleep(stagger)
        backoff = self._engine.backoff_ms(job.error_count) / 1000.0
        if job.error_count > 0 and backoff > 0:
            logger.debug(
                "Job %s backing off %.1fs (errors=%d)",
                job.id, backoff, job.error_count,
            )
            time.sleep(backoff)

        self._engine.record_run(job.id, session_id, "running")
        timeout = max(job.timeout_seconds, 10)
        result_holder: Dict[str, Any] = {"done": False, "error": None}
        runner_thread = threading.Thread(
            target=self._invoke_task,
            args=(job, result_holder),
            daemon=True,
        )
        runner_thread.start()
        runner_thread.join(timeout=timeout)
        if runner_thread.is_alive():
            logger.warning(
                "Job %s timed out after %ds", job.id, timeout
            )
            self._engine.record_run(
                job.id, session_id, "timeout",
                error=f"Exceeded {timeout}s timeout",
            )
            return
        if result_holder["error"] is not None:
            err = str(result_holder["error"])
            self._engine.record_run(job.id, session_id, "failed", error=err)
            if job.error_count + 1 >= job.max_retries:
                logger.error(
                    "Job %s exceeded max retries (%d), leaving enabled but "
                    "recording failure",
                    job.id, job.max_retries,
                )
            else:
                logger.warning("Job %s failed: %s", job.id, err[:200])
        else:
            self._engine.record_run(job.id, session_id, "success")
            logger.info("Job %s completed successfully", job.id)

    def _invoke_task(
        self, job: CronJob, result_holder: Dict[str, Any]
    ) -> None:
        try:
            self._task_fn(job)
            result_holder["done"] = True
        except Exception as exc:
            result_holder["error"] = exc
