"""
Delivery Dispatch System — OpenClaw-Inspired Multi-Channel Output Routing

Aegis delivery dispatch routes agent output to configurable targets: console,
Telegram, webhooks, and email. Inspired by OpenClaw's delivery architecture,
this module provides:

    - DeliveryTarget: named endpoints with channel-specific config
    - DeliveryPlan: multi-target routing with triggers and conditions
    - DeliveryDispatcher: central hub for sending, retrying, and tracking
    - DeliveryRunner: background thread handling deferred retries with backoff

Each channel has its own formatting pipeline (markdown, plain text, HTML) and
the dispatcher maintains full delivery history in a local SQLite database.

Usage:
    dispatcher = DeliveryDispatcher(base_dir)
    target = dispatcher.add_target("ops-alerts", "webhook",
                                   {"url": "https://hooks.example.com/alert"})
    dispatcher.deliver("System healthy", target.id)
"""

from __future__ import annotations

import json
import logging
import re
import smtplib
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen
from urllib.error import URLError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DeliveryTarget:
    id: str
    name: str
    kind: str  # console | telegram | webhook | email
    config: Dict[str, Any]
    enabled: bool = True
    priority: int = 0


@dataclass
class DeliveryMessage:
    id: str
    target_id: str
    content: str
    format: str  # markdown | plain | html
    status: str  # pending | sent | failed | retrying
    attempts: int = 0
    last_error: Optional[str] = None
    created_at: str = ""
    sent_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DeliveryPlan:
    id: str
    name: str
    targets: List[str]
    trigger: str = "manual"  # auto | manual | cron
    condition: Optional[str] = None


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS targets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    target_ids_json TEXT NOT NULL DEFAULT '[]',
    trigger TEXT NOT NULL DEFAULT 'manual',
    condition TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL,
    content TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT 'markdown',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DeliveryDispatcher:
    """Central delivery hub: manage targets, plans, send messages, retry."""

    def __init__(self, base_dir: str) -> None:
        import os

        self._base_dir = base_dir
        db_dir = os.path.join(base_dir, "memory")
        os.makedirs(db_dir, exist_ok=True)
        self._db_path = os.path.join(db_dir, "delivery.db")

        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._lock = threading.Lock()

        self._ensure_console_target()

    # -- internal helpers ---------------------------------------------------

    def _ensure_console_target(self) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM targets WHERE kind = 'console' LIMIT 1"
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO targets (id, name, kind, config_json, enabled, priority) "
                    "VALUES ('console', 'console', 'console', '{}', 1, -1000)",
                )
                self._conn.commit()
            elif row["id"] != "console":
                self._conn.execute(
                    "UPDATE targets SET id = 'console' WHERE id = ?", (row["id"],)
                )
                self._conn.commit()

    def _row_to_target(self, row: sqlite3.Row) -> DeliveryTarget:
        return DeliveryTarget(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            config=json.loads(row["config_json"]),
            enabled=bool(row["enabled"]),
            priority=row["priority"],
        )

    def _row_to_plan(self, row: sqlite3.Row) -> DeliveryPlan:
        return DeliveryPlan(
            id=row["id"],
            name=row["name"],
            targets=json.loads(row["target_ids_json"]),
            trigger=row["trigger"],
            condition=row["condition"],
        )

    def _row_to_message(self, row: sqlite3.Row) -> DeliveryMessage:
        return DeliveryMessage(
            id=row["id"],
            target_id=row["target_id"],
            content=row["content"],
            format=row["format"],
            status=row["status"],
            attempts=row["attempts"],
            last_error=row["last_error"],
            created_at=row["created_at"],
            sent_at=row["sent_at"],
        )

    def _get_target(self, target_id: str) -> Optional[DeliveryTarget]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM targets WHERE id = ?", (target_id,)
            ).fetchone()
        return self._row_to_target(row) if row else None

    # -- target management --------------------------------------------------

    def add_target(
        self, name: str, kind: str, config: Dict[str, Any], priority: int = 0
    ) -> DeliveryTarget:
        if kind not in ("console", "telegram", "webhook", "email"):
            raise ValueError(f"Unknown delivery kind: {kind}")
        tid = str(uuid.uuid4())
        target = DeliveryTarget(id=tid, name=name, kind=kind, config=config, priority=priority)
        with self._lock:
            self._conn.execute(
                "INSERT INTO targets (id, name, kind, config_json, enabled, priority) "
                "VALUES (?, ?, ?, ?, 1, ?)",
                (tid, name, kind, json.dumps(config), priority),
            )
            self._conn.commit()
        logger.info("Added delivery target %s (%s/%s)", tid, name, kind)
        return target

    def remove_target(self, target_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM targets WHERE id = ?", (target_id,))
            self._conn.commit()
        removed = cur.rowcount > 0
        if removed:
            logger.info("Removed delivery target %s", target_id)
        return removed

    def list_targets(self) -> List[DeliveryTarget]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM targets ORDER BY priority DESC, name").fetchall()
        return [self._row_to_target(r) for r in rows]

    # -- plan management ----------------------------------------------------

    def add_plan(
        self,
        name: str,
        target_ids: List[str],
        trigger: str = "manual",
        condition: Optional[str] = None,
    ) -> DeliveryPlan:
        if trigger not in ("auto", "manual", "cron"):
            raise ValueError(f"Unknown trigger type: {trigger}")
        pid = str(uuid.uuid4())
        plan = DeliveryPlan(id=pid, name=name, targets=target_ids, trigger=trigger, condition=condition)
        with self._lock:
            self._conn.execute(
                "INSERT INTO plans (id, name, target_ids_json, trigger, condition) "
                "VALUES (?, ?, ?, ?, ?)",
                (pid, name, json.dumps(target_ids), trigger, condition),
            )
            self._conn.commit()
        logger.info("Added delivery plan %s (%s)", pid, name)
        return plan

    def remove_plan(self, plan_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
            self._conn.commit()
        removed = cur.rowcount > 0
        if removed:
            logger.info("Removed delivery plan %s", plan_id)
        return removed

    def list_plans(self) -> List[DeliveryPlan]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM plans ORDER BY name").fetchall()
        return [self._row_to_plan(r) for r in rows]

    # -- formatting ---------------------------------------------------------

    def format_content(self, content: str, fmt: str) -> str:
        """Translate content into the requested wire format."""
        if fmt == "plain":
            return self._to_plain(content)
        if fmt == "html":
            return self._to_html(content)
        # markdown is the default / passthrough
        return content

    @staticmethod
    def _to_plain(text: str) -> str:
        plain = text
        # strip markdown bold/italic
        plain = re.sub(r"\*{1,2}(.+?)\*{1,2}", r"\1", plain)
        # strip markdown headers
        plain = re.sub(r"^#{1,6}\s+", "", plain, flags=re.MULTILINE)
        # strip markdown links
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
        # strip inline code
        plain = re.sub(r"`([^`]+)`", r"\1", plain)
        return plain

    @staticmethod
    def _to_html(text: str) -> str:
        import html as _html

        safe = _html.escape(text)
        # bold **text** -> <b>text</b>
        safe = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)
        # italic *text* -> <i>text</i>
        safe = re.sub(r"\*(.+?)\*", r"<i>\1</i>", safe)
        # headers
        safe = re.sub(r"^### (.+)$", r"<h3>\1</h3>", safe, flags=re.MULTILINE)
        safe = re.sub(r"^## (.+)$", r"<h2>\1</h2>", safe, flags=re.MULTILINE)
        safe = re.sub(r"^# (.+)$", r"<h1>\1</h1>", safe, flags=re.MULTILINE)
        # inline code
        safe = re.sub(r"`([^`]+)`", r"<code>\1</code>", safe)
        # links
        safe = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', safe)
        # newlines
        safe = safe.replace("\n", "<br>")
        return f"<div>{safe}</div>"

    # -- channel senders ----------------------------------------------------

    def _send_console(self, target: DeliveryTarget, content: str, fmt: str) -> bool:
        formatted = self.format_content(content, fmt)
        print(f"[CONSOLE:{target.name}] {formatted}")
        return True

    def _send_telegram(self, target: DeliveryTarget, content: str, fmt: str) -> bool:
        token = target.config.get("token", "")
        chat_id = target.config.get("chat_id", "")
        if not token or not chat_id:
            raise ValueError("Telegram target missing token or chat_id")

        # Telegram supports MarkdownV2 and HTML; always send HTML for safety
        formatted = self.format_content(content, "html") if fmt != "html" else content

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps({
            "chat_id": chat_id,
            "text": formatted,
            "parse_mode": "HTML",
        }).encode("utf-8")

        req = Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode())
            if not body.get("ok"):
                raise RuntimeError(f"Telegram API error: {body}")
        return True

    def _send_webhook(self, target: DeliveryTarget, content: str, fmt: str) -> bool:
        url = target.config.get("url", "")
        if not url:
            raise ValueError("Webhook target missing url")

        headers: Dict[str, str] = dict(target.config.get("headers", {}))
        if fmt == "json":
            payload = json.dumps({"content": content, "format": fmt}).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif fmt == "html":
            payload = content.encode("utf-8")
            headers.setdefault("Content-Type", "text/html")
        else:
            formatted = self.format_content(content, fmt)
            payload = formatted.encode("utf-8")
            headers.setdefault("Content-Type", "text/plain")

        method = target.config.get("method", "POST").upper()
        req = Request(url, data=payload, headers=headers, method=method)
        with urlopen(req, timeout=30) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Webhook returned {resp.status}")
        return True

    def _send_email(self, target: DeliveryTarget, content: str, fmt: str) -> bool:
        smtp_host = target.config.get("smtp_host", "")
        smtp_port = int(target.config.get("smtp_port", 587))
        username = target.config.get("username", "")
        password = target.config.get("password", "")
        to_addr = target.config.get("to", "")
        from_addr = target.config.get("from", username)
        subject = target.config.get("subject", "Aegis Delivery")

        if not smtp_host or not to_addr:
            raise ValueError("Email target missing smtp_host or to")

        formatted = self.format_content(content, fmt)
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = to_addr

        plain_text = self.format_content(content, "plain")
        msg.attach(MIMEText(plain_text, "plain"))

        if fmt == "html":
            msg.attach(MIMEText(formatted, "html"))
        else:
            msg.attach(MIMEText(formatted, "plain"))

        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.starttls()
            if username and password:
                server.login(username, password)
            server.sendmail(from_addr, [to_addr], msg.as_string())
        return True

    _SENDERS = {
        "console": _send_console,
        "telegram": _send_telegram,
        "webhook": _send_webhook,
        "email": _send_email,
    }

    def _dispatch_one(self, msg: DeliveryMessage, target: DeliveryTarget) -> DeliveryMessage:
        sender = self._SENDERS.get(target.kind)
        if sender is None:
            msg.status = "failed"
            msg.last_error = f"No sender for kind '{target.kind}'"
            msg.attempts += 1
            self._update_message(msg)
            return msg

        msg.attempts += 1
        try:
            sender(self, target, msg.content, msg.format)
            msg.status = "sent"
            msg.sent_at = _now_iso()
            msg.last_error = None
        except Exception as exc:
            msg.status = "failed"
            msg.last_error = str(exc)[:500]
            logger.warning(
                "Delivery %s to %s failed (attempt %d): %s",
                msg.id, target.id, msg.attempts, exc,
            )
        self._update_message(msg)
        return msg

    def _update_message(self, msg: DeliveryMessage) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE messages SET status=?, attempts=?, last_error=?, sent_at=? WHERE id=?",
                (msg.status, msg.attempts, msg.last_error, msg.sent_at, msg.id),
            )
            self._conn.commit()

    # -- public send API ----------------------------------------------------

    def deliver(
        self,
        content: str,
        target_id: str,
        fmt: str = "markdown",
    ) -> DeliveryMessage:
        target = self._get_target(target_id)
        if target is None:
            raise ValueError(f"Unknown target: {target_id}")
        if not target.enabled:
            raise ValueError(f"Target {target_id} is disabled")

        msg = DeliveryMessage(
            id=str(uuid.uuid4()),
            target_id=target_id,
            content=content,
            format=fmt,
            status="pending",
            created_at=_now_iso(),
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (id, target_id, content, format, status, attempts, last_error, created_at, sent_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (msg.id, msg.target_id, msg.content, msg.format, msg.status, msg.attempts, msg.last_error, msg.created_at, msg.sent_at),
            )
            self._conn.commit()

        return self._dispatch_one(msg, target)

    def deliver_to_plan(
        self,
        plan_id: str,
        content: str,
        fmt: str = "markdown",
    ) -> List[DeliveryMessage]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM plans WHERE id = ?", (plan_id,)
            ).fetchone()
        if row is None:
            raise ValueError(f"Unknown plan: {plan_id}")
        plan = self._row_to_plan(row)

        # check condition
        if plan.condition:
            try:
                if not re.search(plan.condition, content):
                    logger.info("Plan %s condition not met, skipping", plan_id)
                    return []
            except re.error as exc:
                logger.warning("Bad condition regex in plan %s: %s", plan_id, exc)
                return []

        messages: List[DeliveryMessage] = []
        for tid in plan.targets:
            target = self._get_target(tid)
            if target is None or not target.enabled:
                continue
            msg = DeliveryMessage(
                id=str(uuid.uuid4()),
                target_id=tid,
                content=content,
                format=fmt,
                status="pending",
                created_at=_now_iso(),
            )
            with self._lock:
                self._conn.execute(
                    "INSERT INTO messages (id, target_id, content, format, status, attempts, last_error, created_at, sent_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (msg.id, msg.target_id, msg.content, msg.format, msg.status, msg.attempts, msg.last_error, msg.created_at, msg.sent_at),
                )
                self._conn.commit()
            messages.append(self._dispatch_one(msg, target))
        return messages

    # -- retry --------------------------------------------------------------

    def retry_failed(self, max_retries: int = 3) -> int:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE status = 'failed'"
            ).fetchall()

        retried = 0
        for row in rows:
            msg = self._row_to_message(row)
            if msg.attempts >= max_retries:
                continue
            target = self._get_target(msg.target_id)
            if target is None or not target.enabled:
                continue

            # exponential backoff: 2^attempts seconds
            backoff = min(2 ** msg.attempts, 300)
            time.sleep(min(backoff, 1))

            msg.status = "retrying"
            self._update_message(msg)
            self._dispatch_one(msg, target)
            retried += 1
        return retried

    # -- history / stats ----------------------------------------------------

    def get_history(
        self, target_id: Optional[str] = None, limit: int = 50
    ) -> List[DeliveryMessage]:
        with self._lock:
            if target_id:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE target_id = ? ORDER BY created_at DESC LIMIT ?",
                    (target_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM messages ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def get_status(self) -> dict:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) c FROM messages").fetchone()["c"]
            sent = self._conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE status = 'sent'"
            ).fetchone()["c"]
            failed = self._conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE status = 'failed'"
            ).fetchone()["c"]
            pending = self._conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE status = 'pending'"
            ).fetchone()["c"]
            retrying = self._conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE status = 'retrying'"
            ).fetchone()["c"]
            targets = self._conn.execute("SELECT COUNT(*) c FROM targets").fetchone()["c"]
            plans = self._conn.execute("SELECT COUNT(*) c FROM plans").fetchone()["c"]

        return {
            "total_messages": total,
            "sent": sent,
            "failed": failed,
            "pending": pending,
            "retrying": retrying,
            "targets": targets,
            "plans": plans,
        }

    # -- persistence (explicit file export) ---------------------------------

    def save(self) -> None:
        export_path = self._db_path + ".export.json"
        data = {"targets": [], "plans": []}
        with self._lock:
            for row in self._conn.execute("SELECT * FROM targets").fetchall():
                data["targets"].append(dict(row))
            for row in self._conn.execute("SELECT * FROM plans").fetchall():
                data["plans"].append(dict(row))
        with open(export_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        logger.info("Saved delivery state to %s", export_path)

    def load(self) -> None:
        import os
        export_path = self._db_path + ".export.json"
        if not os.path.exists(export_path):
            return
        with open(export_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        with self._lock:
            for t in data.get("targets", []):
                self._conn.execute(
                    "INSERT OR REPLACE INTO targets (id, name, kind, config_json, enabled, priority) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (t["id"], t["name"], t["kind"], t["config_json"], t["enabled"], t["priority"]),
                )
            for p in data.get("plans", []):
                self._conn.execute(
                    "INSERT OR REPLACE INTO plans (id, name, target_ids_json, trigger, condition) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (p["id"], p["name"], p["target_ids_json"], p["trigger"], p.get("condition")),
                )
            self._conn.commit()
        logger.info("Loaded delivery state from %s", export_path)


# ---------------------------------------------------------------------------
# Background runner
# ---------------------------------------------------------------------------

class DeliveryRunner:
    """Background thread that retries pending / failed deliveries with backoff."""

    def __init__(
        self,
        dispatcher: DeliveryDispatcher,
        interval: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._dispatcher = dispatcher
        self._interval = interval
        self._max_retries = max_retries
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="delivery-runner")
        self._thread.start()
        logger.info("DeliveryRunner started (interval=%.1fs)", self._interval)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval + 5)
            self._thread = None
        logger.info("DeliveryRunner stopped")

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                retried = self._dispatcher.retry_failed(max_retries=self._max_retries)
                if retried:
                    logger.info("DeliveryRunner retried %d messages", retried)
            except Exception as exc:
                logger.error("DeliveryRunner loop error: %s", exc)
            self._stop_event.wait(timeout=self._interval)
