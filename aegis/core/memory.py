"""Local JSON-backed memory of synthesized Aegis tools.

Aegis solves a task once, saves the working solution as a reusable tool under
``tools/``, and remembers it here so future requests can *reuse* rather than
re-synthesize. This module is the persistence + lookup layer for that memory.

Design goals:

* **Offline & dependency-free.** Storage is a single JSON file; search uses a
  lightweight token-overlap score rather than embeddings. No network, no native
  extensions — Aegis must run on an air-gapped box.
* **Atomic & crash-safe.** Every mutation writes to a sibling temp file and then
  :func:`os.replace` swaps it in, so a crash mid-write can never corrupt the
  index. A missing or corrupt index simply starts empty (with a warning).
* **Swappable search.** :meth:`Memory.search` returns ``(record, score)`` tuples
  ranked best-first, so a real vector backend could replace the scoring later
  without changing any caller.

Records are keyed by the ``(module_name, name)`` pair — a single tool module may
expose one primary function, but keying on both keeps the store unambiguous.

Example::

    from pathlib import Path
    from core.memory import Memory, ToolRecord

    mem = Memory(Path("memory/tools_index.json"))
    mem.add_tool(ToolRecord(
        name="get_disk_usage",
        description="Report free/used disk space per partition",
        module_name="get_disk_usage",
        file_path="tools/get_disk_usage.py",
        task="show me how full my drives are",
        tags=["disk", "storage"],
    ))
    for record, score in mem.search("how much disk space is left"):
        print(f"{score:.2f}  {record.module_name}.{record.name}")
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("aegis.memory")

# On-disk schema version, so a future format change can be migrated instead of
# silently misread.
_SCHEMA_VERSION = 1

# Tokens shorter than this are dropped from search text. Two characters keeps
# useful short words ("os", "io", "gb") while discarding single-letter noise.
_MIN_TOKEN_LEN = 2

# Small stopword set removed from both queries and record text so common English
# filler does not inflate overlap scores. Kept intentionally tiny — this is a
# heuristic, not a linguistics engine.
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "be",
        "it",
        "this",
        "that",
        "with",
        "as",
        "at",
        "by",
        "my",
        "me",
        "how",
        "do",
        "does",
        "can",
        "please",
        "show",
        "get",
    }
)

# Split on any run of non-alphanumeric characters (keeps unicode letters/digits).
_TOKEN_SPLIT_RE = re.compile(r"[^0-9a-z]+")


def _tokenize(text: str) -> List[str]:
    """Break *text* into normalized search tokens.

    The text is lowercased, split on any run of non-alphanumeric characters,
    then filtered to drop very short tokens and common stopwords. The result is
    order-preserving with duplicates removed, which is all the overlap score
    needs.

    Args:
        text: Arbitrary free text (a query, a description, joined tags, ...).

    Returns:
        A list of unique, lowercased tokens in first-seen order. Empty when the
        text contributes nothing meaningful.
    """
    if not text:
        return []

    seen: Dict[str, None] = {}
    for raw in _TOKEN_SPLIT_RE.split(text.lower()):
        if len(raw) < _MIN_TOKEN_LEN:
            continue
        if raw in _STOPWORDS:
            continue
        if raw not in seen:
            seen[raw] = None
    return list(seen.keys())


@dataclass
class ToolRecord:
    """Metadata for one synthesized tool, as persisted in the memory index.

    A record is identified by the ``(module_name, name)`` pair. ``file_path`` is
    stored so callers can locate the source on disk, but import happens through
    :class:`core.tools_mgr.ToolsManager`, not from here.

    Attributes:
        name: The tool's top-level function name (primary key with
            ``module_name``).
        description: Human/LLM-readable summary of what the tool does.
        module_name: The tool's module stem, imported as ``tools.<module_name>``.
        file_path: Absolute or project-relative path to the tool's ``.py`` file.
        task: The natural-language task the tool was synthesized to solve.
        tags: Optional freeform tags used to boost search relevance.
        created_at: ISO-8601 UTC timestamp; auto-filled on add when empty.
        usage_count: Number of times the tool has been reused.
    """

    name: str
    description: str
    module_name: str
    file_path: str
    task: str = ""
    tags: List[str] = field(default_factory=list)
    created_at: str = ""
    usage_count: int = 0

    def to_dict(self) -> Dict[str, object]:
        """Serialize this record to a JSON-safe dictionary.

        Returns:
            A plain ``dict`` with primitive values, suitable for
            :func:`json.dump`.
        """
        return {
            "name": self.name,
            "description": self.description,
            "module_name": self.module_name,
            "file_path": self.file_path,
            "task": self.task,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "usage_count": int(self.usage_count),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "ToolRecord":
        """Reconstruct a :class:`ToolRecord` from a persisted dictionary.

        Missing keys fall back to sensible defaults so an index written by an
        older/newer version still loads. Values are coerced to their expected
        types defensively.

        Args:
            d: A mapping as produced by :meth:`to_dict` (extra keys are ignored).

        Returns:
            The reconstructed :class:`ToolRecord`.
        """
        raw_tags = d.get("tags") or []
        if isinstance(raw_tags, (list, tuple)):
            tags = [str(t) for t in raw_tags]
        else:  # tolerate a stray scalar/string
            tags = [str(raw_tags)]

        try:
            usage_count = int(d.get("usage_count", 0) or 0)
        except (TypeError, ValueError):
            usage_count = 0

        return cls(
            name=str(d.get("name", "")),
            description=str(d.get("description", "")),
            module_name=str(d.get("module_name", "")),
            file_path=str(d.get("file_path", "")),
            task=str(d.get("task", "")),
            tags=tags,
            created_at=str(d.get("created_at", "")),
            usage_count=usage_count,
        )

    def search_text(self) -> str:
        """Return the concatenated fields used for token-overlap search.

        Returns:
            ``name``, ``description``, ``task`` and ``tags`` joined with spaces.
        """
        return " ".join(
            [self.name, self.description, self.task, " ".join(self.tags)]
        )


def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string (seconds precision).

    Returns:
        e.g. ``"2026-07-15T09:30:00+00:00"``.
    """
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Memory:
    """JSON-backed store of synthesized tools with token-overlap search.

    The full index is held in memory and mirrored to a JSON file on every
    mutation. Reads are served from memory; the file is only re-read on
    construction. All public methods are guarded by a re-entrant lock so the
    store is safe to share across threads (e.g. a sync executor callback firing
    while an async request loop runs).

    Attributes:
        index_path: Path to the backing JSON file.
    """

    def __init__(self, index_path: Path) -> None:
        """Create a memory store backed by *index_path*.

        The file is loaded immediately if it exists. A missing file yields an
        empty store; a corrupt file is logged and treated as empty (the corrupt
        contents are left on disk untouched until the next write).

        Args:
            index_path: Location of the JSON index. Parent directories are
                created lazily on the first write, not here.
        """
        self.index_path: Path = Path(index_path)
        self._lock = threading.RLock()
        # Keyed by (module_name, name) for unambiguous upsert semantics.
        self._records: Dict[Tuple[str, str], ToolRecord] = {}
        self._load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        """Populate the in-memory index from :attr:`index_path`.

        Never raises: a missing file is normal (empty store) and a corrupt or
        unreadable file is logged as a warning and skipped so Aegis can still
        start.
        """
        path = self.index_path
        if not path.exists():
            logger.debug("Memory index %s does not exist yet; starting empty.", path)
            return

        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            logger.warning(
                "Could not read memory index %s (%s); starting with an empty "
                "store. The file will be overwritten on the next write.",
                path,
                exc,
            )
            return

        # Accept both the versioned envelope and a bare list of records.
        if isinstance(data, dict):
            raw_tools = data.get("tools", [])
        elif isinstance(data, list):
            raw_tools = data
        else:
            logger.warning(
                "Memory index %s has an unexpected top-level type %s; "
                "starting empty.",
                path,
                type(data).__name__,
            )
            return

        loaded = 0
        for entry in raw_tools or []:
            if not isinstance(entry, dict):
                logger.warning("Skipping non-object entry in memory index: %r", entry)
                continue
            try:
                record = ToolRecord.from_dict(entry)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Skipping malformed memory entry %r (%s).", entry, exc)
                continue
            if not record.name or not record.module_name:
                logger.warning(
                    "Skipping memory entry missing name/module_name: %r", entry
                )
                continue
            self._records[(record.module_name, record.name)] = record
            loaded += 1

        logger.debug("Loaded %d tool record(s) from %s.", loaded, path)

    def _save(self) -> None:
        """Atomically persist the in-memory index to :attr:`index_path`.

        Writes to a temporary file in the same directory and then
        :func:`os.replace` swaps it into place, so readers never observe a
        partially written file. Parent directories are created as needed.

        Raises:
            OSError: If the directory cannot be created or the file cannot be
                written/replaced. Callers may let this propagate — a failure to
                persist is worth surfacing.
        """
        path = self.index_path
        path.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "version": _SCHEMA_VERSION,
            "tools": [record.to_dict() for record in self._records.values()],
        }

        # Unique-ish temp name in the same directory guarantees os.replace is a
        # cheap same-filesystem rename.
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError:
            # Best-effort cleanup of the temp file before re-raising.
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:  # pragma: no cover - cleanup best effort
                pass
            raise

    # ------------------------------------------------------------------ #
    # Mutations
    # ------------------------------------------------------------------ #
    def add_tool(self, record: ToolRecord) -> None:
        """Insert or update a tool record, then persist atomically.

        Upsert key is ``(module_name, name)``. When a record with the same key
        already exists it is replaced, but the original ``created_at`` and the
        larger of the two ``usage_count`` values are preserved so history is not
        lost. ``created_at`` is stamped with the current UTC time when empty.

        Args:
            record: The tool metadata to store. Mutated in place only to fill an
                empty ``created_at``.
        """
        with self._lock:
            key = (record.module_name, record.name)
            existing = self._records.get(key)

            if existing is not None:
                if not record.created_at:
                    record.created_at = existing.created_at or _now_iso()
                # Never regress the usage counter on update.
                record.usage_count = max(record.usage_count, existing.usage_count)
            elif not record.created_at:
                record.created_at = _now_iso()

            self._records[key] = record
            self._save()
            logger.debug(
                "Stored tool %s.%s (usage=%d).",
                record.module_name,
                record.name,
                record.usage_count,
            )

    def record_usage(self, name: str, module_name: Optional[str] = None) -> None:
        """Increment a tool's usage counter and persist.

        Args:
            name: The tool's function name.
            module_name: The tool's module. When ``None``, the first record
                whose ``name`` matches is used.

        Note:
            A lookup miss is logged at warning level and otherwise ignored — it
            is not an error to record usage for a tool that was never stored.
        """
        with self._lock:
            record = self._get_locked(name, module_name)
            if record is None:
                logger.warning(
                    "record_usage: no tool named %r%s in memory.",
                    name,
                    f" in module {module_name!r}" if module_name else "",
                )
                return
            record.usage_count += 1
            self._save()
            logger.debug(
                "Usage of %s.%s is now %d.",
                record.module_name,
                record.name,
                record.usage_count,
            )

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def get(self, name: str, module_name: Optional[str] = None) -> Optional[ToolRecord]:
        """Fetch a single tool record by name (and optional module).

        Args:
            name: The tool's function name.
            module_name: The tool's module. When ``None``, the first record
                whose ``name`` matches is returned.

        Returns:
            The matching :class:`ToolRecord`, or ``None`` if nothing matches.
        """
        with self._lock:
            return self._get_locked(name, module_name)

    def _get_locked(
        self, name: str, module_name: Optional[str]
    ) -> Optional[ToolRecord]:
        """Lookup helper; the caller must already hold :attr:`_lock`."""
        if module_name is not None:
            return self._records.get((module_name, name))
        for (mod, nm), record in self._records.items():  # noqa: B007 - mod unused
            if nm == name:
                return record
        return None

    def all(self) -> List[ToolRecord]:
        """Return every stored record.

        Returns:
            A list snapshot of all :class:`ToolRecord` objects (a copy of the
            internal collection; mutating the list does not affect the store).
        """
        with self._lock:
            return list(self._records.values())

    def __len__(self) -> int:
        """Return the number of stored tool records."""
        with self._lock:
            return len(self._records)

    def __contains__(self, key: object) -> bool:
        """Membership test.

        Args:
            key: Either a ``(module_name, name)`` tuple for an exact match, or a
                bare ``name`` string matched against any module.

        Returns:
            ``True`` if a matching record exists.
        """
        with self._lock:
            if isinstance(key, tuple) and len(key) == 2:
                return (str(key[0]), str(key[1])) in self._records
            if isinstance(key, str):
                return self._get_locked(key, None) is not None
            return False

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #
    def search(self, query: str, top_k: int = 5) -> List[Tuple[ToolRecord, float]]:
        """Rank stored tools by token overlap with *query*.

        Scoring is deliberately simple and dependency-free: both the query and
        each record's ``name + description + task + tags`` are tokenized
        (lowercased, split on non-alphanumerics, short/stopword tokens dropped),
        and the score is the fraction of *query* tokens found in the record,
        with a small bonus for how much of the record the query covers. Records
        with no overlap (score ``0``) are excluded.

        Args:
            query: The natural-language task or keywords to match against.
            top_k: Maximum number of results to return. Non-positive values
                return an empty list.

        Returns:
            Up to *top_k* ``(record, score)`` tuples sorted by score descending.
            Ties are broken by higher ``usage_count`` then by name for stable
            ordering. All returned scores are ``> 0``.
        """
        if top_k <= 0:
            return []

        query_tokens = set(_tokenize(query))
        if not query_tokens:
            return []

        with self._lock:
            records = list(self._records.values())

        scored: List[Tuple[ToolRecord, float]] = []
        for record in records:
            record_tokens = set(_tokenize(record.search_text()))
            if not record_tokens:
                continue
            overlap = query_tokens & record_tokens
            if not overlap:
                continue
            # Primary signal: share of the query that the record satisfies.
            # Secondary signal: how focused the record is on the query terms.
            recall = len(overlap) / len(query_tokens)
            precision = len(overlap) / len(record_tokens)
            score = recall + 0.25 * precision

            # Boost if query tokens match explicit tags (stronger intent signal)
            # Filter out generic words that appear in many tags
            GENERIC_TAG_WORDS = {"usage", "create", "get", "show", "list", "run", "check", "report", "each", "all", "python", "script"}
            tag_tokens = set()
            for tag in record.tags:
                tag_tokens.update(_tokenize(tag))
            meaningful_overlap = (tag_tokens & query_tokens) - GENERIC_TAG_WORDS
            if meaningful_overlap:
                score += 0.3

            scored.append((record, score))

        scored.sort(
            key=lambda pair: (pair[1], pair[0].usage_count, pair[0].name),
            reverse=True,
        )
        return scored[:top_k]


# --------------------------------------------------------------------------- #
# 1. Session Log — records every request with outcome and timing
# --------------------------------------------------------------------------- #

@dataclass
class SessionEntry:
    """A single request record in the session log."""

    id: str
    timestamp: str
    task: str
    success: bool
    tool_module: Optional[str]
    tool_function: Optional[str]
    attempts: int
    execution_time_ms: int
    output_preview: str
    error: Optional[str]
    reused_from_memory: bool
    memory_score: Optional[float]
    conversation_history: Optional[List[Dict[str, str]]] = None
    parent_session_id: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        d = {
            "id": self.id,
            "timestamp": self.timestamp,
            "task": self.task,
            "success": self.success,
            "tool_module": self.tool_module,
            "tool_function": self.tool_function,
            "attempts": self.attempts,
            "execution_time_ms": self.execution_time_ms,
            "output_preview": self.output_preview,
            "error": self.error,
            "reused_from_memory": self.reused_from_memory,
            "memory_score": self.memory_score,
        }
        if self.conversation_history:
            d["conversation_history"] = self.conversation_history
        if self.parent_session_id:
            d["parent_session_id"] = self.parent_session_id
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "SessionEntry":
        return cls(
            id=str(d.get("id", "")),
            timestamp=str(d.get("timestamp", "")),
            task=str(d.get("task", "")),
            success=bool(d.get("success", False)),
            tool_module=d.get("tool_module") if d.get("tool_module") else None,
            tool_function=d.get("tool_function") if d.get("tool_function") else None,
            attempts=int(d.get("attempts", 0) or 0),
            execution_time_ms=int(d.get("execution_time_ms", 0) or 0),
            output_preview=str(d.get("output_preview", "")),
            error=str(d.get("error", "")) if d.get("error") else None,
            reused_from_memory=bool(d.get("reused_from_memory", False)),
            memory_score=float(d["memory_score"]) if d.get("memory_score") else None,
            conversation_history=d.get("conversation_history") if d.get("conversation_history") else None,
            parent_session_id=str(d.get("parent_session_id", "")) if d.get("parent_session_id") else None,
        )


class SessionLog:
    """JSON-backed log of every Aegis request with outcome and timing.

    Stores a rolling list of session entries (capped at ``max_entries``) in a
    single JSON file with atomic writes.
    """

    def __init__(self, log_path: Path, max_entries: int = 5000) -> None:
        self.log_path = Path(log_path)
        self.max_entries = max_entries
        self._lock = threading.RLock()
        self._entries: List[SessionEntry] = []
        self._load()

    def _load(self) -> None:
        if not self.log_path.exists():
            return
        try:
            with self.log_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            logger.warning("Could not read session log %s: %s", self.log_path, exc)
            return
        raw = data.get("entries", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        for entry in raw or []:
            if isinstance(entry, dict):
                self._entries.append(SessionEntry.from_dict(entry))

    def _save(self) -> None:
        path = self.log_path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "entries": [e.to_dict() for e in self._entries]}
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def add(self, entry: SessionEntry) -> None:
        """Add a session entry and persist atomically. Rolls over if over cap."""
        with self._lock:
            self._entries.append(entry)
            if len(self._entries) > self.max_entries:
                self._entries = self._entries[-self.max_entries:]
            self._save()

    def recent(self, n: int = 20) -> List[SessionEntry]:
        """Return the last *n* session entries."""
        with self._lock:
            return list(self._entries[-n:])

    def recent_conversations(self, n: int = 50) -> List[Dict[str, object]]:
        """Return the last *n* unique conversations (grouped by chain).

        Each conversation shows its root entry + chain metadata.
        Returns newest conversations first.
        """
        with self._lock:
            if not self._entries:
                return []

            # Build parent→children map and find root entries
            by_id = {e.id: e for e in self._entries}
            child_to_parent = {}
            for e in self._entries:
                if e.parent_session_id and e.parent_session_id in by_id:
                    child_to_parent[e.id] = e.parent_session_id

            # Find root entries (entries that are not children of any other entry in the list)
            roots = []
            for e in self._entries:
                if e.id not in child_to_parent:
                    roots.append(e)

            # For each root, find the latest descendant (end of chain)
            conversations = []
            for root in roots:
                # Walk to the end of the chain
                current = root
                chain_length = 1
                while True:
                    # Find next child
                    found = False
                    for e in self._entries:
                        if e.parent_session_id == current.id:
                            current = e
                            chain_length += 1
                            found = True
                            break
                    if not found:
                        break

                # Use root's task as the conversation title
                conv = current.to_dict()
                conv["chain_length"] = chain_length
                conv["root_task"] = root.task
                conv["root_id"] = root.id
                conversations.append(conv)

            # Sort by timestamp of the latest entry (newest first)
            conversations.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
            return conversations[:n]

    def all(self) -> List[SessionEntry]:
        """Return all session entries."""
        with self._lock:
            return list(self._entries)

    def stats(self) -> Dict[str, object]:
        """Return aggregate stats over all sessions."""
        with self._lock:
            total = len(self._entries)
            successes = sum(1 for e in self._entries if e.success)
            failures = total - successes
            reused = sum(1 for e in self._entries if e.reused_from_memory)
            avg_attempts = (
                sum(e.attempts for e in self._entries) / total if total else 0
            )
            return {
                "total_requests": total,
                "successful": successes,
                "failed": failures,
                "reused_from_memory": reused,
                "avg_attempts": round(avg_attempts, 2),
            }

    def get_conversation_chain(self, session_id: str) -> List[SessionEntry]:
        """Return the full conversation chain for a session (parent → child)."""
        with self._lock:
            # Build a map of id → entry
            by_id = {e.id: e for e in self._entries}
            # Find the entry
            entry = by_id.get(session_id)
            if not entry:
                return []
            # Walk up to the root parent
            chain = []
            current = entry
            visited = set()
            while current and current.id not in visited:
                visited.add(current.id)
                chain.append(current)
                if current.parent_session_id and current.parent_session_id in by_id:
                    current = by_id[current.parent_session_id]
                else:
                    break
            chain.reverse()
            return chain

    def build_context(self, session_id: str) -> str:
        """Build a context string from the conversation chain for the LLM."""
        chain = self.get_conversation_chain(session_id)
        if not chain:
            return ""
        parts = ["Previous conversation context:"]
        for e in chain:
            status = "OK" if e.success else "FAILED"
            parts.append(f"\n--- Task ({status}) ---")
            parts.append(f"User: {e.task}")
            if e.output_preview:
                parts.append(f"Result: {e.output_preview[:500]}")
            if e.error:
                parts.append(f"Error: {e.error[:300]}")
            if e.tool_module:
                parts.append(f"Tool used: {e.tool_module}.{e.tool_function or ''}")
        parts.append("\n--- Continue from here ---")
        return "\n".join(parts)

    def delete_session(self, session_id: str) -> bool:
        """Delete a session entry by ID. Returns True if found and removed."""
        with self._lock:
            for i, entry in enumerate(self._entries):
                if entry.id == session_id:
                    self._entries.pop(i)
                    self._save()
                    return True
            return False

    def update_session_task(self, session_id: str, new_task: str) -> bool:
        """Update the task text of a session entry."""
        with self._lock:
            for entry in self._entries:
                if entry.id == session_id:
                    entry.task = new_task
                    self._save()
                    return True
            return False

    def summarize_chain(self, session_id: str) -> str:
        """Build a concise summary of a conversation chain."""
        chain = self.get_conversation_chain(session_id)
        if not chain:
            return ""
        lines = [f"Conversation Summary ({len(chain)} exchanges):"]
        lines.append("=" * 50)
        for i, e in enumerate(chain, 1):
            status = "OK" if e.success else "FAIL"
            lines.append(f"\n[{i}] ({status}) Task: {e.task}")
            if e.output_preview:
                lines.append(f"    Result: {e.output_preview[:300]}")
            if e.error:
                lines.append(f"    Error: {e.error[:200]}")
            if e.tool_module:
                lines.append(f"    Tool: {e.tool_module}")
        return "\n".join(lines)

    def compress_chain(self, session_id: str) -> str:
        """Create a compressed version of a conversation chain — only key
        facts and results, removing redundancy."""
        chain = self.get_conversation_chain(session_id)
        if not chain:
            return ""
        facts = []
        facts.append(f"Compressed context ({len(chain)} exchanges):")
        for e in chain:
            if e.success and e.output_preview:
                brief = e.output_preview[:200].replace("\n", " ")
                facts.append(f"- {e.task} => {brief}")
            elif e.error:
                facts.append(f"- {e.task} => ERROR: {e.error[:100]}")
        return "\n".join(facts)

    def export_session_text(self, session_id: str) -> str:
        """Export a session (with chain) as formatted text."""
        chain = self.get_conversation_chain(session_id)
        if not chain:
            return "Session not found."
        lines = []
        lines.append("=" * 60)
        lines.append("AEGIS SESSION EXPORT")
        lines.append("=" * 60)
        lines.append(f"Session ID: {session_id}")
        lines.append(f"Total Exchanges: {len(chain)}")
        lines.append(f"Exported: {_now_iso()}")
        lines.append("=" * 60)
        for i, e in enumerate(chain, 1):
            status = "SUCCESS" if e.success else "FAILED"
            lines.append(f"\n--- Exchange #{i} [{status}] ---")
            lines.append(f"Time: {e.timestamp}")
            lines.append(f"Task: {e.task}")
            if e.output_preview:
                lines.append(f"Output:\n{e.output_preview}")
            if e.error:
                lines.append(f"Error: {e.error}")
            if e.tool_module:
                lines.append(f"Tool: {e.tool_module}.{e.tool_function or ''}")
            if e.execution_time_ms:
                lines.append(f"Duration: {e.execution_time_ms}ms")
        lines.append("\n" + "=" * 60)
        lines.append("END OF EXPORT")
        lines.append("=" * 60)
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 2. Tool Versioning — backup old versions before overwriting
# --------------------------------------------------------------------------- #

@dataclass
class ToolVersion:
    """Metadata for one version of a tool."""

    version: int
    timestamp: str
    file_path: str
    description: str
    task: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "version": self.version,
            "timestamp": self.timestamp,
            "file_path": self.file_path,
            "description": self.description,
            "task": self.task,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "ToolVersion":
        return cls(
            version=int(d.get("version", 1) or 1),
            timestamp=str(d.get("timestamp", "")),
            file_path=str(d.get("file_path", "")),
            description=str(d.get("description", "")),
            task=str(d.get("task", "")),
        )


class VersionStore:
    """Tracks versions of synthesized tools, backing up old code on update.

    Each tool gets a directory under ``versions_dir/<module_name>/`` containing
    numbered ``.py`` files and a ``manifest.json`` that tracks all versions.
    """

    def __init__(self, versions_dir: Path) -> None:
        self.versions_dir = Path(versions_dir)
        self._lock = threading.RLock()

    def backup_tool(
        self, module_name: str, code: str, description: str = "", task: str = ""
    ) -> ToolVersion:
        """Back up the current code as a new version before overwriting.

        Returns the new ToolVersion metadata.
        """
        with self._lock:
            tool_dir = self.versions_dir / module_name
            tool_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = tool_dir / "manifest.json"
            manifest = self._load_manifest(manifest_path)
            next_version = len(manifest) + 1
            version_file = tool_dir / f"v{next_version}.py"
            version_file.write_text(code, encoding="utf-8")
            tv = ToolVersion(
                version=next_version,
                timestamp=_now_iso(),
                file_path=str(version_file),
                description=description,
                task=task,
            )
            manifest.append(tv.to_dict())
            self._save_manifest(manifest_path, manifest)
            logger.info(
                "Backed up tool %s as version %d", module_name, next_version
            )
            return tv

    def list_versions(self, module_name: str) -> List[ToolVersion]:
        """List all versions of a tool."""
        with self._lock:
            tool_dir = self.versions_dir / module_name
            manifest_path = tool_dir / "manifest.json"
            if not manifest_path.exists():
                return []
            manifest = self._load_manifest(manifest_path)
            return [ToolVersion.from_dict(v) for v in manifest]

    def get_version_code(self, module_name: str, version: int) -> Optional[str]:
        """Read the source code of a specific version."""
        path = self.versions_dir / module_name / f"v{version}.py"
        if path.is_file():
            return path.read_text(encoding="utf-8")
        return None

    def current_version(self, module_name: str) -> int:
        """Return the latest version number, or 0 if none."""
        with self._lock:
            tool_dir = self.versions_dir / module_name
            manifest_path = tool_dir / "manifest.json"
            if not manifest_path.exists():
                return 0
            manifest = self._load_manifest(manifest_path)
            return len(manifest)

    @staticmethod
    def _load_manifest(path: Path) -> List[Dict[str, object]]:
        if not path.exists():
            return []
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data.get("versions", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    @staticmethod
    def _save_manifest(path: Path, versions: List[Dict[str, object]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"versions": versions}
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise


# --------------------------------------------------------------------------- #
# 3. Daily Digest — per-day summary of activity
# --------------------------------------------------------------------------- #

@dataclass
class DigestSummary:
    """Aggregated stats for a single day."""

    date: str
    total_requests: int = 0
    successful: int = 0
    failed: int = 0
    new_tools_created: int = 0
    tools_reused: int = 0
    avg_attempts: float = 0.0
    tools_created: List[str] = field(default_factory=list)
    top_tasks: List[str] = field(default_factory=list)
    errors: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "date": self.date,
            "summary": {
                "total_requests": self.total_requests,
                "successful": self.successful,
                "failed": self.failed,
                "new_tools_created": self.new_tools_created,
                "tools_reused": self.tools_reused,
                "avg_attempts": self.avg_attempts,
            },
            "tools_created": self.tools_created,
            "top_tasks": self.top_tasks,
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "DigestSummary":
        summary = d.get("summary", {}) or {}
        return cls(
            date=str(d.get("date", "")),
            total_requests=int(summary.get("total_requests", 0) or 0),
            successful=int(summary.get("successful", 0) or 0),
            failed=int(summary.get("failed", 0) or 0),
            new_tools_created=int(summary.get("new_tools_created", 0) or 0),
            tools_reused=int(summary.get("tools_reused", 0) or 0),
            avg_attempts=float(summary.get("avg_attempts", 0) or 0),
            tools_created=list(d.get("tools_created", []) or []),
            top_tasks=list(d.get("top_tasks", []) or []),
            errors=list(d.get("errors", []) or []),
        )


class DailyDigest:
    """Tracks per-day activity summaries by consuming session entries.

    Digest files are stored as ``<digest_dir>/YYYY-MM-DD.json``.
    """

    def __init__(self, digest_dir: Path) -> None:
        self.digest_dir = Path(digest_dir)
        self._lock = threading.RLock()

    def _digest_path(self, date_str: str) -> Path:
        return self.digest_dir / f"{date_str}.json"

    def update_from_session(self, entry: SessionEntry) -> None:
        """Incrementally update today's digest from a new session entry."""
        date_str = entry.timestamp[:10] if entry.timestamp else _now_iso()[:10]
        with self._lock:
            self.digest_dir.mkdir(parents=True, exist_ok=True)
            digest = self._load(date_str)
            digest.total_requests += 1
            if entry.success:
                digest.successful += 1
                if entry.reused_from_memory:
                    digest.tools_reused += 1
                if entry.tool_module and entry.tool_module not in digest.tools_created and not entry.reused_from_memory:
                    digest.tools_created.append(entry.tool_module)
                    digest.new_tools_created += 1
            else:
                digest.failed += 1
                if entry.error:
                    digest.errors.append({
                        "task": entry.task,
                        "error": entry.error[:200],
                        "timestamp": entry.timestamp,
                    })
            # Track top tasks (keep top 10)
            if entry.task not in digest.top_tasks:
                digest.top_tasks.append(entry.task)
            if len(digest.top_tasks) > 10:
                digest.top_tasks = digest.top_tasks[-10:]
            # Running average: (prev_avg * prev_count + new_value) / new_count
            prev_count = digest.total_requests - 1
            if prev_count > 0:
                digest.avg_attempts = round(
                    (digest.avg_attempts * prev_count + entry.attempts)
                    / digest.total_requests,
                    2,
                )
            else:
                digest.avg_attempts = float(entry.attempts)
            self._save(date_str, digest)

    def get(self, date_str: str) -> Optional[DigestSummary]:
        """Load the digest for a specific date."""
        with self._lock:
            return self._load(date_str)

    def recent(self, n: int = 7) -> List[DigestSummary]:
        """Return digests for the last *n* days that exist."""
        with self._lock:
            if not self.digest_dir.exists():
                return []
            files = sorted(self.digest_dir.glob("*.json"), reverse=True)[:n]
            results = []
            for f in files:
                try:
                    with f.open("r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    results.append(DigestSummary.from_dict(data))
                except (OSError, ValueError):
                    continue
            return results

    def _load(self, date_str: str) -> DigestSummary:
        path = self._digest_path(date_str)
        if not path.exists():
            return DigestSummary(date=date_str)
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return DigestSummary.from_dict(data)
        except (OSError, ValueError):
            return DigestSummary(date=date_str)

    def _save(self, date_str: str, digest: DigestSummary) -> None:
        path = self._digest_path(date_str)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(digest.to_dict(), fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise


# --------------------------------------------------------------------------- #
# 4. Experience Store — task/solution pairs for semantic reuse
# --------------------------------------------------------------------------- #

@dataclass
class Experience:
    """A task/solution pair stored for future reuse."""

    id: str
    task: str
    solution: str
    tool_module: Optional[str]
    success: bool
    tags: List[str] = field(default_factory=list)
    created_at: str = ""
    usage_count: int = 0

    def to_dict(self) -> Dict[str, object]:
        return {
            "id": self.id,
            "task": self.task,
            "solution": self.solution,
            "tool_module": self.tool_module,
            "success": self.success,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "usage_count": int(self.usage_count),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "Experience":
        return cls(
            id=str(d.get("id", "")),
            task=str(d.get("task", "")),
            solution=str(d.get("solution", "")),
            tool_module=d.get("tool_module") if d.get("tool_module") else None,
            success=bool(d.get("success", False)),
            tags=list(d.get("tags", []) or []),
            created_at=str(d.get("created_at", "")),
            usage_count=int(d.get("usage_count", 0) or 0),
        )

    def search_text(self) -> str:
        return f"{self.task} {self.solution} {' '.join(self.tags)}"


class ExperienceStore:
    """JSON-backed store of task/solution pairs with token-overlap search.

    Experiences are saved after every successful request and can be searched
    to find solutions to similar past tasks.
    """

    def __init__(self, store_path: Path) -> None:
        self.store_path = Path(store_path)
        self._lock = threading.RLock()
        self._experiences: Dict[str, Experience] = {}
        self._load()

    def _load(self) -> None:
        if not self.store_path.exists():
            return
        try:
            with self.store_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            logger.warning("Could not read experience store %s: %s", self.store_path, exc)
            return
        raw = data.get("experiences", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        for entry in raw or []:
            if isinstance(entry, dict):
                exp = Experience.from_dict(entry)
                if exp.id:
                    self._experiences[exp.id] = exp

    def _save(self) -> None:
        path = self.store_path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "experiences": [e.to_dict() for e in self._experiences.values()],
        }
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def add(self, experience: Experience) -> None:
        """Add or update an experience record."""
        with self._lock:
            existing = self._experiences.get(experience.id)
            if existing and not experience.created_at:
                experience.created_at = existing.created_at
            experience.usage_count = max(experience.usage_count, existing.usage_count) if existing else experience.usage_count
            if not experience.created_at:
                experience.created_at = _now_iso()
            self._experiences[experience.id] = experience
            self._save()

    def record_usage(self, experience_id: str) -> None:
        """Increment usage counter for an experience."""
        with self._lock:
            exp = self._experiences.get(experience_id)
            if exp:
                exp.usage_count += 1
                self._save()

    def search(self, query: str, top_k: int = 5) -> List[Tuple[Experience, float]]:
        """Search experiences by token overlap with *query*."""
        if top_k <= 0:
            return []
        query_tokens = set(_tokenize(query))
        if not query_tokens:
            return []
        with self._lock:
            experiences = list(self._experiences.values())
        scored: List[Tuple[Experience, float]] = []
        for exp in experiences:
            exp_tokens = set(_tokenize(exp.search_text()))
            if not exp_tokens:
                continue
            overlap = query_tokens & exp_tokens
            if not overlap:
                continue
            recall = len(overlap) / len(query_tokens)
            precision = len(overlap) / len(exp_tokens)
            score = recall + 0.25 * precision
            scored.append((exp, score))
        scored.sort(
            key=lambda pair: (pair[1], pair[0].usage_count),
            reverse=True,
        )
        return scored[:top_k]

    def all(self) -> List[Experience]:
        """Return all experiences."""
        with self._lock:
            return list(self._experiences.values())

    def get(self, experience_id: str) -> Optional[Experience]:
        """Get an experience by ID."""
        with self._lock:
            return self._experiences.get(experience_id)

    def __len__(self) -> int:
        with self._lock:
            return len(self._experiences)


# --------------------------------------------------------------------------- #
# Smoke / demo
# --------------------------------------------------------------------------- #
def _demo() -> None:
    """Create a throwaway memory store, add records, and print a ranked search."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "tools_index.json"
        memory = Memory(index)

        memory.add_tool(
            ToolRecord(
                name="get_disk_usage",
                description="Report free and used disk space for each partition.",
                module_name="get_disk_usage",
                file_path=str(Path("tools") / "get_disk_usage.py"),
                task="show me how full my drives are",
                tags=["disk", "storage", "partition"],
            )
        )
        memory.add_tool(
            ToolRecord(
                name="list_processes",
                description="List running processes sorted by memory consumption.",
                module_name="list_processes",
                file_path=str(Path("tools") / "list_processes.py"),
                task="which programs are using the most RAM",
                tags=["process", "memory", "ram"],
            )
        )

        query = "how much disk space is left on my drives"
        print(f"Query: {query!r}\n")
        results = memory.search(query, top_k=5)
        if not results:
            print("No matches.")
        for rank, (record, score) in enumerate(results, start=1):
            print(
                f"{rank}. {score:.3f}  {record.module_name}.{record.name}"
                f"  ->  {record.description}"
            )

        print(f"\nTotal records stored: {len(memory)}")
        print("Index written to:", index)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    _demo()
