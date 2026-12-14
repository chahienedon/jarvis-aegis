"""Memory Consolidation — dedup, stale removal, importance ranking.

Inspired by Codex's two-phase memory pipeline and Claude Code's Auto Dream.
Periodically cleans up the memory store by removing duplicates, stale entries,
and promoting frequently-used knowledge.

Usage:
    from core.memory_consolidation import MemoryConsolidator
    mc = MemoryConsolidator(base_dir)
    stats = mc.consolidate()
    print(f"Removed {stats['removed']} stale entries, merged {stats['merged']} duplicates")
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.memory_consolidation")

STALE_DAYS = 30
MIN_USE_COUNT = 2
DEDUP_SIMILARITY = 0.9


class MemoryConsolidator:
    """Consolidates memory stores: dedup, prune stale, rank by importance."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.memory_dir = self.base_dir / "memory"

    def consolidate(self) -> Dict[str, Any]:
        stats = {"removed": 0, "merged": 0, "promoted": 0, "entries_reviewed": 0}
        exp_file = self.memory_dir / "experiences.json"
        if exp_file.exists():
            try:
                data = json.loads(exp_file.read_text(encoding="utf-8"))
                entries = data if isinstance(data, list) else data.get("experiences", [])
                stats["entries_reviewed"] = len(entries)
                cleaned = self._consolidate_list(entries)
                stats["removed"] = len(entries) - len(cleaned)
                stats["merged"] = self._merge_duplicates(cleaned)
                cleaned = [e for e in cleaned if not e.get("_remove")]
                if isinstance(data, list):
                    out = cleaned
                else:
                    data["experiences"] = cleaned
                    out = data
                exp_file.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
            except Exception as exc:
                logger.warning("Consolidation failed for experiences.json: %s", exc)
        tools_file = self.memory_dir / "tools_index.json"
        if tools_file.exists():
            try:
                data = json.loads(tools_file.read_text(encoding="utf-8"))
                tools = data if isinstance(data, list) else data.get("tools", [])
                cleaned = self._consolidate_list(tools)
                stats["removed"] += len(tools) - len(cleaned)
            except Exception as exc:
                logger.warning("Consolidation failed for tools_index.json: %s", exc)
        return stats

    def _consolidate_list(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        now = time.time()
        stale_threshold = now - (STALE_DAYS * 86400)
        result = []
        for entry in entries:
            last_used = entry.get("last_used") or entry.get("last_access") or entry.get("timestamp", 0)
            if isinstance(last_used, str):
                try:
                    last_used = float(last_used)
                except (ValueError, TypeError):
                    last_used = 0
            use_count = entry.get("use_count", entry.get("count", 0))
            if last_used and last_used < stale_threshold and use_count < MIN_USE_COUNT:
                entry["_remove"] = True
                continue
            result.append(entry)
        return result

    def _merge_duplicates(self, entries: List[Dict[str, Any]]) -> int:
        merged = 0
        seen_signatures: Dict[str, int] = {}
        for i, entry in enumerate(entries):
            sig = self._signature(entry)
            if sig in seen_signatures:
                j = seen_signatures[sig]
                entries[j]["use_count"] = entries[j].get("use_count", 0) + entry.get("use_count", 0)
                entry["_remove"] = True
                merged += 1
            else:
                seen_signatures[sig] = i
        return merged

    def _signature(self, entry: Dict[str, Any]) -> str:
        name = entry.get("name", entry.get("tool", entry.get("task", "")))
        desc = entry.get("description", entry.get("solution", ""))[:100]
        return f"{name}::{desc}".lower().strip()

    def get_memory_stats(self) -> Dict[str, Any]:
        stats: Dict[str, Any] = {}
        for f in self.memory_dir.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    stats[f.name] = len(data)
                elif isinstance(data, dict):
                    stats[f.name] = sum(len(v) for v in data.values() if isinstance(v, list))
            except Exception:
                continue
        return stats
