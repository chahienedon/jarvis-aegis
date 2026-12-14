"""Central tool registry — metadata, versioning, enable/disable, and lookup.

Wraps :class:`ToolsManager` to add higher-level features:

* **Metadata** — per-tool category, risk_level, version, and tags.
* **Enable/disable** — persistent on/off state per tool.
* **Dependency graph** — which tools depend on which (for load ordering).
* **Fast lookup** — by name, category, or tag.

All state is persisted in ``memory/registry.json``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.tools_mgr import ToolFunction, ToolsManager

logger = logging.getLogger("aegis.registry")


@dataclass
class ToolMeta:
    """Extended metadata for a registered tool."""

    name: str
    module_name: str
    file_path: str
    category: str = "general"
    risk_level: str = "low"
    version: str = "1.0.0"
    tags: List[str] = field(default_factory=list)
    enabled: bool = True
    dependencies: List[str] = field(default_factory=list)
    last_updated: float = 0.0
    usage_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ToolMeta":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class ToolRegistry:
    """Central registry for Aegis tools with metadata, versioning, and lookup.

    Args:
        tools_dir: Path to the ``tools/`` directory.
        memory_dir: Path to the ``memory/`` directory (for persistence).
    """

    def __init__(self, tools_dir: Path, memory_dir: Path) -> None:
        self.tools_dir = Path(tools_dir)
        self.memory_dir = Path(memory_dir)
        self._file = memory_dir / "registry.json"
        self._lock = threading.Lock()
        self._tools: Dict[str, ToolMeta] = {}
        self._mgr = ToolsManager(tools_dir)
        self._load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        if self._file.exists():
            try:
                data = json.loads(self._file.read_text(encoding="utf-8"))
                for name, meta in data.items():
                    self._tools[name] = ToolMeta.from_dict(meta)
                logger.debug("Loaded %d tools from registry.", len(self._tools))
            except Exception as exc:
                logger.warning("Failed to load registry: %s", exc)

    def _save(self) -> None:
        try:
            self.memory_dir.mkdir(parents=True, exist_ok=True)
            data = {n: t.to_dict() for n, t in self._tools.items()}
            self._file.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to save registry: %s", exc)

    # ------------------------------------------------------------------ #
    # Sync with ToolsManager scan
    # ------------------------------------------------------------------ #
    def sync(self) -> int:
        """Re-scan ``tools/`` and merge new tools into the registry.

        Returns:
            Number of new tools added.
        """
        discovered = self._mgr.scan()
        new_count = 0
        now = time.time()
        with self._lock:
            existing = set(self._tools.keys())
            for tf in discovered:
                if tf.name not in self._tools:
                    self._tools[tf.name] = ToolMeta(
                        name=tf.name,
                        module_name=tf.module_name,
                        file_path=tf.file_path,
                        last_updated=now,
                    )
                    new_count += 1
                else:
                    # Update file path and module if changed
                    meta = self._tools[tf.name]
                    meta.file_path = tf.file_path
                    meta.module_name = tf.module_name
            # Mark removed tools as disabled
            current = {tf.name for tf in discovered}
            for name in existing - current:
                self._tools[name].enabled = False
            self._save()
        if new_count:
            logger.info("Registry sync: %d new tools added.", new_count)
        return new_count

    # ------------------------------------------------------------------ #
    # Enable / Disable
    # ------------------------------------------------------------------ #
    def enable(self, name: str) -> bool:
        with self._lock:
            if name in self._tools:
                self._tools[name].enabled = True
                self._save()
                return True
            return False

    def disable(self, name: str) -> bool:
        with self._lock:
            if name in self._tools:
                self._tools[name].enabled = False
                self._save()
                return True
            return False

    # ------------------------------------------------------------------ #
    # Lookup
    # ------------------------------------------------------------------ #
    def get(self, name: str) -> Optional[ToolMeta]:
        return self._tools.get(name)

    def list_all(self) -> List[ToolMeta]:
        return list(self._tools.values())

    def list_enabled(self) -> List[ToolMeta]:
        return [t for t in self._tools.values() if t.enabled]

    def by_category(self, category: str) -> List[ToolMeta]:
        return [t for t in self._tools.values() if t.category == category and t.enabled]

    def by_tag(self, tag: str) -> List[ToolMeta]:
        return [t for t in self._tools.values() if tag in t.tags and t.enabled]

    def categories(self) -> Set[str]:
        return {t.category for t in self._tools.values()}

    def all_tags(self) -> Set[str]:
        tags: Set[str] = set()
        for t in self._tools.values():
            tags.update(t.tags)
        return tags

    # ------------------------------------------------------------------ #
    # Usage tracking
    # ------------------------------------------------------------------ #
    def record_usage(self, name: str) -> None:
        with self._lock:
            if name in self._tools:
                self._tools[name].usage_count += 1
                self._save()

    def most_used(self, limit: int = 10) -> List[ToolMeta]:
        return sorted(self._tools.values(), key=lambda t: t.usage_count, reverse=True)[:limit]

    # ------------------------------------------------------------------ #
    # Summary
    # ------------------------------------------------------------------ #
    def summary(self) -> Dict[str, Any]:
        enabled = self.list_enabled()
        return {
            "total": len(self._tools),
            "enabled": len(enabled),
            "disabled": len(self._tools) - len(enabled),
            "categories": list(self.categories()),
            "tags": list(self.all_tags()),
            "most_used": [
                {"name": t.name, "usage_count": t.usage_count}
                for t in self.most_used(5)
            ],
        }
