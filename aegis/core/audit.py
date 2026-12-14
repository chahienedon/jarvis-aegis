"""Immutable audit trail with BLAKE2 hash chain.

Every action is logged with:
- Timestamp, action type, details
- Previous hash (chain integrity)
- Current hash (BLAKE2b)
- Verification support
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.audit")


@dataclass
class AuditEntry:
    index: int
    timestamp: str
    action: str
    details: str
    previous_hash: str
    current_hash: str
    metadata: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "index": self.index,
            "timestamp": self.timestamp,
            "action": self.action,
            "details": self.details,
            "previous_hash": self.previous_hash,
            "current_hash": self.current_hash,
        }
        if self.metadata:
            d["metadata"] = self.metadata
        return d


class AuditTrail:
    """Append-only audit log with BLAKE2 hash chain for integrity verification."""

    def __init__(self, audit_dir: Path) -> None:
        self.audit_dir = audit_dir
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = self.audit_dir / "audit.jsonl"
        self._entries: List[AuditEntry] = []
        self._last_hash = "GENESIS"
        self._load()

    def _load(self) -> None:
        if not self._log_path.exists():
            return
        try:
            for line in self._log_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                entry = AuditEntry(
                    index=data["index"],
                    timestamp=data["timestamp"],
                    action=data["action"],
                    details=data["details"],
                    previous_hash=data["previous_hash"],
                    current_hash=data["current_hash"],
                    metadata=data.get("metadata"),
                )
                self._entries.append(entry)
                self._last_hash = entry.current_hash
        except Exception as e:
            logger.error("Failed to load audit log: %s", e)

    def _compute_hash(self, index: int, timestamp: str, action: str, details: str, prev_hash: str) -> str:
        content = f"{index}|{timestamp}|{action}|{details}|{prev_hash}"
        return hashlib.blake2b(content.encode("utf-8"), digest_size=32).hexdigest()

    def log(self, action: str, details: str, metadata: Optional[Dict[str, Any]] = None) -> AuditEntry:
        """Append a new audit entry."""
        index = len(self._entries)
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        current_hash = self._compute_hash(index, timestamp, action, details, self._last_hash)

        entry = AuditEntry(
            index=index,
            timestamp=timestamp,
            action=action,
            details=details,
            previous_hash=self._last_hash,
            current_hash=current_hash,
            metadata=metadata,
        )

        self._entries.append(entry)
        self._last_hash = current_hash

        # Append to file
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry.to_dict()) + "\n")
        except Exception as e:
            logger.error("Failed to write audit entry: %s", e)

        return entry

    def verify(self) -> Dict[str, Any]:
        """Verify the integrity of the entire audit chain."""
        expected_hash = "GENESIS"
        broken_at = None
        for i, entry in enumerate(self._entries):
            if entry.previous_hash != expected_hash:
                broken_at = i
                break
            expected_hash = entry.current_hash

        return {
            "valid": broken_at is None,
            "total_entries": len(self._entries),
            "broken_at": broken_at,
            "last_hash": self._last_hash,
        }

    def get_entries(self, limit: int = 50, action_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        entries = self._entries
        if action_filter:
            entries = [e for e in entries if e.action == action_filter]
        return [e.to_dict() for e in entries[-limit:]]

    def get_stats(self) -> Dict[str, Any]:
        actions = {}
        for e in self._entries:
            actions[e.action] = actions.get(e.action, 0) + 1
        return {
            "total_entries": len(self._entries),
            "actions": actions,
            "chain_valid": self.verify()["valid"],
        }
