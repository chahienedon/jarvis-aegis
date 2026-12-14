"""File system watcher — monitors directories and triggers Aegis on changes.

Features:
- Polls directories for file changes using os.stat()
- Skips common non-source directories (.git, node_modules, __pycache__)
- Debounces rapid changes (500ms)
- Integrates with the daemon task queue
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

logger = logging.getLogger("aegis.watcher")

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", ".idea", ".vscode", ".tox", ".mypy_cache",
    ".pytest_cache", "egg-info", ".eggs",
}

SKIP_EXTENSIONS = {
    ".pyc", ".pyo", ".class", ".o", ".so", ".dll", ".exe",
    ".log", ".tmp", ".swp", ".swo", ".bak",
}


class FileWatcher:
    """Monitors a directory for file changes and triggers callbacks."""

    def __init__(
        self,
        watch_path: str,
        callback: Optional[Callable[[str, str], None]] = None,
        poll_interval: float = 2.0,
        debounce_ms: int = 500,
    ) -> None:
        self.watch_path = Path(watch_path)
        self.callback = callback
        self.poll_interval = poll_interval
        self.debounce_ms = debounce_ms
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._file_mtimes: Dict[str, float] = {}
        self._pending_changes: Dict[str, tuple] = {}
        self._pending_lock = threading.Lock()
        self._stats = {"files_scanned": 0, "changes_detected": 0, "triggers_fired": 0}

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._scan_directory()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="aegis-watcher")
        self._thread.start()
        logger.info("Watcher started on %s (%d files tracked)", self.watch_path, len(self._file_mtimes))

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("Watcher stopped")

    def get_stats(self) -> Dict[str, Any]:
        return {
            "watching": self._running,
            "path": str(self.watch_path),
            "tracked_files": len(self._file_mtimes),
            **self._stats,
        }

    def _scan_directory(self) -> None:
        new_mtimes: Dict[str, float] = {}
        count = 0
        try:
            for root, dirs, files in os.walk(self.watch_path):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for fname in files:
                    if any(fname.endswith(ext) for ext in SKIP_EXTENSIONS):
                        continue
                    fpath = os.path.join(root, fname)
                    try:
                        st = os.stat(fpath)
                        new_mtimes[fpath] = st.st_mtime
                        count += 1
                    except OSError:
                        pass
        except OSError as e:
            logger.error("Scan error: %s", e)
        self._file_mtimes = new_mtimes
        self._stats["files_scanned"] = count

    def _poll_loop(self) -> None:
        while self._running:
            time.sleep(self.poll_interval)
            try:
                self._check_changes()
                self._process_pending()
            except Exception as e:
                logger.error("Poll error: %s", e)

    def _check_changes(self) -> None:
        new_mtimes: Dict[str, float] = {}
        count = 0
        try:
            for root, dirs, files in os.walk(self.watch_path):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for fname in files:
                    if any(fname.endswith(ext) for ext in SKIP_EXTENSIONS):
                        continue
                    fpath = os.path.join(root, fname)
                    try:
                        st = os.stat(fpath)
                        new_mtimes[fpath] = st.st_mtime
                        count += 1
                        old_mtime = self._file_mtimes.get(fpath)
                        if old_mtime is None:
                            self._schedule_change(fpath, "created")
                        elif st.st_mtime > old_mtime:
                            self._schedule_change(fpath, "modified")
                    except OSError:
                        pass
        except OSError:
            pass
        # Detect deletions
        for fpath in self._file_mtimes:
            if fpath not in new_mtimes:
                self._schedule_change(fpath, "deleted")
        self._file_mtimes = new_mtimes
        self._stats["files_scanned"] = count

    def _schedule_change(self, fpath: str, change_type: str) -> None:
        now = time.time() * 1000
        with self._pending_lock:
            existing = self._pending_changes.get(fpath)
            if existing and (now - existing[0]) < self.debounce_ms:
                return
            self._pending_changes[fpath] = (now, change_type)
            self._stats["changes_detected"] += 1

    def _process_pending(self) -> None:
        now = time.time() * 1000
        ready: List[str] = []
        with self._pending_lock:
            for fpath, (ts, ctype) in list(self._pending_changes.items()):
                if (now - ts) >= self.debounce_ms:
                    ready.append(fpath)
                    del self._pending_changes[fpath]
        for fpath in ready:
            change_type = "modified"
            if not os.path.exists(fpath):
                change_type = "deleted"
            elif fpath not in self._file_mtimes:
                change_type = "created"
            self._stats["triggers_fired"] += 1
            if self.callback:
                try:
                    self.callback(fpath, change_type)
                except Exception as e:
                    logger.error("Callback error for %s: %s", fpath, e)


class WatchManager:
    """Manages multiple file watchers."""

    def __init__(self) -> None:
        self._watchers: Dict[str, FileWatcher] = {}
        self._lock = threading.Lock()

    def add_watch(
        self,
        watch_id: str,
        path: str,
        callback: Optional[Callable[[str, str], None]] = None,
    ) -> bool:
        with self._lock:
            if watch_id in self._watchers:
                return False
            watcher = FileWatcher(path, callback=callback)
            watcher.start()
            self._watchers[watch_id] = watcher
            return True

    def remove_watch(self, watch_id: str) -> bool:
        with self._lock:
            watcher = self._watchers.pop(watch_id, None)
            if watcher:
                watcher.stop()
                return True
            return False

    def list_watches(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {"id": wid, **w.get_stats()}
                for wid, w in self._watchers.items()
            ]

    def stop_all(self) -> None:
        with self._lock:
            for w in self._watchers.values():
                w.stop()
            self._watchers.clear()
