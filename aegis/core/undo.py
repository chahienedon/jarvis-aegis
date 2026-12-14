"""Snapshot-based undo system for file changes.

Every file modification is backed up before writing. Users can:
- Undo the last N changes
- List recent changes
- Restore to a specific checkpoint
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.undo")


@dataclass
class FileSnapshot:
    id: str
    file_path: str
    backup_path: str
    operation: str  # "write", "edit", "delete"
    timestamp: str
    checksum: str
    size: int
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "file_path": self.file_path,
            "backup_path": self.backup_path,
            "operation": self.operation,
            "timestamp": self.timestamp,
            "checksum": self.checksum,
            "size": self.size,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "FileSnapshot":
        return cls(**d)


class UndoManager:
    """Manages file snapshots for undo/redo operations."""

    def __init__(self, snapshots_dir: Path, max_snapshots: int = 100) -> None:
        self.snapshots_dir = snapshots_dir
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.max_snapshots = max_snapshots
        self._snapshots: List[FileSnapshot] = []
        self._load_index()

    def _index_path(self) -> Path:
        return self.snapshots_dir / "index.json"

    def _load_index(self) -> None:
        idx = self._index_path()
        if idx.exists():
            try:
                data = json.loads(idx.read_text(encoding="utf-8"))
                self._snapshots = [FileSnapshot.from_dict(s) for s in data.get("snapshots", [])]
            except Exception as e:
                logger.error("Failed to load undo index: %s", e)
                self._snapshots = []

    def _save_index(self) -> None:
        idx = self._index_path()
        data = {"snapshots": [s.to_dict() for s in self._snapshots]}
        idx.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _checksum(self, file_path: str) -> str:
        try:
            h = hashlib.sha256()
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    h.update(chunk)
            return h.hexdigest()
        except Exception:
            return ""

    def snapshot(self, file_path: str, operation: str = "write", description: str = "") -> Optional[FileSnapshot]:
        """Create a snapshot of a file before modification."""
        p = Path(file_path)
        if not p.exists():
            return None

        snapshot_id = f"s_{int(time.time()*1000)}_{p.stem}"
        backup_dir = self.snapshots_dir / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"{snapshot_id}{p.suffix}"

        try:
            shutil.copy2(str(p), str(backup_path))
            checksum = self._checksum(str(p))
            snapshot = FileSnapshot(
                id=snapshot_id,
                file_path=str(p.resolve()),
                backup_path=str(backup_path),
                operation=operation,
                timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"),
                checksum=checksum,
                size=p.stat().st_size,
                description=description,
            )
            self._snapshots.append(snapshot)
            # Trim old snapshots
            if len(self._snapshots) > self.max_snapshots:
                removed = self._snapshots[:len(self._snapshots) - self.max_snapshots]
                for s in removed:
                    try:
                        Path(s.backup_path).unlink(missing_ok=True)
                    except Exception:
                        pass
                self._snapshots = self._snapshots[-self.max_snapshots:]
            self._save_index()
            return snapshot
        except Exception as e:
            logger.error("Snapshot failed for %s: %s", file_path, e)
            return None

    def undo_last(self) -> Optional[FileSnapshot]:
        """Undo the last file change."""
        if not self._snapshots:
            return None
        snapshot = self._snapshots.pop()
        try:
            backup = Path(snapshot.backup_path)
            if backup.exists():
                shutil.copy2(str(backup), snapshot.file_path)
                self._save_index()
                return snapshot
        except Exception as e:
            logger.error("Undo failed: %s", e)
            self._snapshots.append(snapshot)
        return None

    def undo_to(self, snapshot_id: str) -> Optional[FileSnapshot]:
        """Undo changes back to a specific snapshot."""
        for i, s in enumerate(self._snapshots):
            if s.id == snapshot_id:
                # Restore this snapshot and remove all after it
                snapshot = self._snapshots[i]
                try:
                    backup = Path(snapshot.backup_path)
                    if backup.exists():
                        shutil.copy2(str(backup), snapshot.file_path)
                        self._snapshots = self._snapshots[:i]
                        self._save_index()
                        return snapshot
                except Exception as e:
                    logger.error("Undo to %s failed: %s", snapshot_id, e)
                return None
        return None

    def list_snapshots(self, limit: int = 20) -> List[Dict[str, Any]]:
        return [s.to_dict() for s in reversed(self._snapshots[-limit:])]

    def get_checkpoint(self, name: str) -> str:
        """Create a named checkpoint."""
        checkpoint = {
            "name": name,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "snapshot_count": len(self._snapshots),
            "snapshots": [s.id for s in self._snapshots],
        }
        cp_path = self.snapshots_dir / "checkpoints" / f"{name}.json"
        cp_path.parent.mkdir(exist_ok=True)
        cp_path.write_text(json.dumps(checkpoint, indent=2), encoding="utf-8")
        return name

    def clear(self) -> int:
        """Clear all snapshots."""
        count = len(self._snapshots)
        for s in self._snapshots:
            try:
                Path(s.backup_path).unlink(missing_ok=True)
            except Exception:
                pass
        self._snapshots.clear()
        self._save_index()
        return count
