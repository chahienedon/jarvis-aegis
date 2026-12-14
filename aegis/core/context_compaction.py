"""Context Compaction Engine — OpenClaw-inspired token budget management.

Inspired by OpenClaw's approach to preventing token overflow in long-running
agent sessions, this module provides strategies for compacting conversation
histories when they exceed the model's context window.

Architecture overview
---------------------
The engine models a conversation as an ordered list of ``ContextMessage``
objects, each carrying metadata (role, token count, priority, flags for code
and errors).  A ``ContextCompactor`` enforces a configurable token budget by
applying one of four compaction strategies:

* **summarize** — Older messages are condensed into a single summary that
  preserves key decisions, code references, and error context.
* **truncate** — Only the most recent N messages are kept; everything else is
  dropped.
* **sliding_window** — A recent window of messages is retained verbatim while
  older messages are collapsed into a summary.
* **importance_based** — Messages are ranked by auto-assigned or explicit
  priority; low-priority messages are dropped first.

A ``ContextBudget`` helper allocates token budgets across logical sections
(system prompt, conversation history, tool outputs) and recommends the best
compaction strategy when overflow is detected.

Priority system (1-10)
~~~~~~~~~~~~~~~~~~~~~~
  10  system prompt
   9  error traces
   8  code blocks
   7  tool call results with critical data
   6  assistant decisions / conclusions
   5  recent user messages (within sliding window)
   4  older user messages
   3  tool call inputs
   2  routine acknowledgements
   1  filler / low-signal

Token estimation
~~~~~~~~~~~~~~~~
Tokens are approximated per language: ~1 token per 4 chars for English,
~1 token per 2 chars for Arabic/CJK.  This is a fast heuristic; a real
tokenizer can be substituted via the ``count_tokens`` override.

Usage::

    from core.context_compaction import (
        ContextCompactor, ContextBudget, ContextMessage,
    )

    compactor = ContextCompactor(max_tokens=8000)
    messages = [...]  # list of ContextMessage
    result = compactor.compact(messages, strategy="auto")
    for msg in result.messages:
        print(f"[{msg.role}] {msg.content[:80]}")
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|`[^`\n]+`", re.MULTILINE)
_ERROR_TRACE_RE = re.compile(
    r"(?:Traceback|Error|Exception|FAILED|CRITICAL|Traceback \(most recent call last\))",
    re.IGNORECASE,
)
_ARABIC_RANGE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_NON_SPACE_RE = re.compile(r"\S")


class Priority(IntEnum):
    """Priority levels for context messages (10 = highest)."""

    FILLER = 1
    ACK = 2
    TOOL_INPUT = 3
    OLDER_USER = 4
    RECENT_USER = 5
    ASSISTANT_DECISION = 6
    TOOL_RESULT_CRITICAL = 7
    CODE = 8
    ERROR = 9
    SYSTEM = 10


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class ContextMessage:
    """A single message in the conversation context."""

    role: str  # "system" | "user" | "assistant" | "tool"
    content: str
    timestamp: Optional[datetime] = field(default=None)
    token_count: Optional[int] = field(default=None)
    priority: Optional[int] = field(default=None)  # 1-10; None → auto
    is_code: bool = False
    is_error: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.timestamp is None:
            self.timestamp = datetime.now(timezone.utc)


@dataclass
class CompactionResult:
    """Output of a compaction operation."""

    messages: List[ContextMessage]
    tokens_before: int
    tokens_after: int
    strategy_used: str
    messages_dropped: int
    summary: Optional[str] = None


# ---------------------------------------------------------------------------
# Token counting helpers
# ---------------------------------------------------------------------------

_ARABIC_CHAR_RE = _ARABIC_RANGE
_LATIN_RE = _NON_SPACE_RE


def _char_class(char: str) -> str:
    """Return ``'arabic'`` or ``'other'`` for *char*."""
    if _ARABIC_CHAR_RE.match(char):
        return "arabic"
    return "other"


def approximate_token_count(text: str) -> int:
    """Fast heuristic token count.

    English / Latin text → ~1 token per 4 non-space chars.
    Arabic / CJK text   → ~1 token per 2 non-space chars.
    Punctuation and whitespace are not counted separately.
    """
    if not text:
        return 0
    arabic_chars = 0
    other_chars = 0
    for ch in text:
        if ch.isspace():
            continue
        if _ARABIC_CHAR_RE.match(ch):
            arabic_chars += 1
        else:
            other_chars += 1
    arabic_tokens = (arabic_chars + 1) // 2
    other_tokens = (other_chars + 1) // 4
    return arabic_tokens + other_tokens


# ---------------------------------------------------------------------------
# ContextCompactor
# ---------------------------------------------------------------------------


class ContextCompactor:
    """Enforces a token budget on a conversation history.

    Parameters
    ----------
    max_tokens:
        Hard upper bound on the total token count of the compacted output.
    reserve_system:
        Tokens reserved for the system prompt (never compacted away).
    """

    def __init__(self, max_tokens: int = 8000, reserve_system: int = 2000) -> None:
        self.max_tokens = max_tokens
        self.reserve_system = reserve_system
        self._total_compacted = 0
        self._total_before = 0
        self._total_after = 0
        self._compact_count = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def count_tokens(self, text: str) -> int:
        """Return approximate token count for *text*."""
        return approximate_token_count(text)

    def _ensure_token_count(self, msg: ContextMessage) -> int:
        if msg.token_count is None:
            msg.token_count = self.count_tokens(msg.content)
        return msg.token_count

    def analyze_messages(self, messages: List[ContextMessage]) -> Dict[str, Any]:
        """Return statistics about the given message list.

        Keys include ``total_tokens``, ``count``, ``role_distribution``,
        ``avg_tokens``, ``code_blocks``, ``errors``, and ``estimated_priority``.
        """
        total_tokens = 0
        roles: Dict[str, int] = {}
        code_count = 0
        error_count = 0
        priorities: List[int] = []

        for msg in messages:
            tokens = self._ensure_token_count(msg)
            total_tokens += tokens
            roles[msg.role] = roles.get(msg.role, 0) + 1
            if msg.is_code:
                code_count += 1
            if msg.is_error:
                error_count += 1
            priorities.append(self._resolve_priority(msg))

        count = len(messages)
        return {
            "total_tokens": total_tokens,
            "count": count,
            "avg_tokens": total_tokens // max(count, 1),
            "role_distribution": roles,
            "code_blocks": code_count,
            "errors": error_count,
            "priorities": priorities,
        }

    def compact(
        self, messages: List[ContextMessage], strategy: str = "auto"
    ) -> CompactionResult:
        """Compact *messages* to fit within the token budget.

        Parameters
        ----------
        messages:
            Ordered conversation history (oldest first).
        strategy:
            One of ``"auto"``, ``"summarize"``, ``"truncate"``,
            ``"sliding_window"``, or ``"importance_based"``.
        """
        if not messages:
            return CompactionResult(
                messages=[],
                tokens_before=0,
                tokens_after=0,
                strategy_used=strategy,
                messages_dropped=0,
                summary=None,
            )

        for msg in messages:
            self._ensure_token_count(msg)

        tokens_before = sum(m.token_count for m in messages)

        if strategy == "auto":
            strategy = self._pick_strategy(messages, tokens_before)

        dispatch = {
            "summarize": self._compact_summarize,
            "truncate": self._compact_truncate,
            "sliding_window": self._compact_sliding_window,
            "importance_based": self._compact_importance_based,
        }
        handler = dispatch.get(strategy)
        if handler is None:
            raise ValueError(f"Unknown compaction strategy: {strategy!r}")

        compacted, summary = handler(messages)
        tokens_after = sum(self._ensure_token_count(m) for m in compacted)
        dropped = len(messages) - len(compacted)

        self._total_compacted += dropped
        self._total_before += tokens_before
        self._total_after += tokens_after
        self._compact_count += 1

        return CompactionResult(
            messages=compacted,
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            strategy_used=strategy,
            messages_dropped=dropped,
            summary=summary,
        )

    def get_stats(self) -> Dict[str, Any]:
        """Aggregate statistics across all compactions performed."""
        avg_ratio = 0.0
        if self._total_before > 0:
            avg_ratio = self._total_after / self._total_before
        return {
            "total_compactions": self._compact_count,
            "total_messages_compacted": self._total_compacted,
            "total_tokens_before": self._total_before,
            "total_tokens_after": self._total_after,
            "avg_compression_ratio": round(avg_ratio, 4),
        }

    # ------------------------------------------------------------------
    # Strategy implementations
    # ------------------------------------------------------------------

    def _compact_summarize(
        self, messages: List[ContextMessage]
    ) -> Tuple[List[ContextMessage], Optional[str]]:
        """Condense older messages into a single summary message."""
        system_msgs = [m for m in messages if m.role == "system"]
        non_system = [m for m in messages if m.role != "system"]

        if not non_system:
            return messages, None

        budget = self.max_tokens - self.reserve_system
        summary_token_budget = max(budget // 4, 200)

        kept: List[ContextMessage] = []
        to_summarize: List[ContextMessage] = []
        running = 0

        for msg in reversed(non_system):
            msg_tokens = self._ensure_token_count(msg)
            if running + msg_tokens <= budget - summary_token_budget:
                kept.insert(0, msg)
                running += msg_tokens
            else:
                to_summarize.insert(0, msg)

        summary_text = None
        if to_summarize:
            summary_text = self._summarize(to_summarize)
            summary_msg = ContextMessage(
                role="assistant",
                content=summary_text,
                priority=Priority.ASSISTANT_DECISION,
            )
            summary_msg.token_count = self.count_tokens(summary_text)
            kept.insert(0, summary_msg)

        return system_msgs + kept, summary_text

    def _compact_truncate(
        self, messages: List[ContextMessage]
    ) -> Tuple[List[ContextMessage], Optional[str]]:
        """Keep only the most recent messages that fit the budget."""
        system_msgs = [m for m in messages if m.role == "system"]
        non_system = [m for m in messages if m.role != "system"]

        budget = self.max_tokens - self.reserve_system
        kept: List[ContextMessage] = []
        running = 0

        for msg in reversed(non_system):
            msg_tokens = self._ensure_token_count(msg)
            if running + msg_tokens <= budget:
                kept.insert(0, msg)
                running += msg_tokens
            else:
                break

        return system_msgs + kept, None

    def _compact_sliding_window(
        self, messages: List[ContextMessage]
    ) -> Tuple[List[ContextMessage], Optional[str]]:
        """Keep a recent window verbatim; summarize older messages."""
        system_msgs = [m for m in messages if m.role == "system"]
        non_system = [m for m in messages if m.role != "system"]

        if not non_system:
            return messages, None

        budget = self.max_tokens - self.reserve_system
        summary_token_budget = max(budget // 4, 200)
        window_budget = budget - summary_token_budget

        window: List[ContextMessage] = []
        running = 0
        for msg in reversed(non_system):
            msg_tokens = self._ensure_token_count(msg)
            if running + msg_tokens <= window_budget:
                window.insert(0, msg)
                running += msg_tokens
            else:
                break

        window_set = set(id(m) for m in window)
        to_summarize = [m for m in non_system if id(m) not in window_set]

        summary_text = None
        compacted = list(system_msgs)
        if to_summarize:
            summary_text = self._summarize(to_summarize)
            summary_msg = ContextMessage(
                role="assistant",
                content=summary_text,
                priority=Priority.ASSISTANT_DECISION,
            )
            summary_msg.token_count = self.count_tokens(summary_text)
            compacted.append(summary_msg)

        compacted.extend(window)
        return compacted, summary_text

    def _compact_importance_based(
        self, messages: List[ContextMessage]
    ) -> Tuple[List[ContextMessage], Optional[str]]:
        """Keep messages by priority, dropping lowest first."""
        system_msgs = [m for m in messages if m.role == "system"]
        non_system = [m for m in messages if m.role != "system"]

        budget = self.max_tokens - self.reserve_system

        scored: List[Tuple[int, int, ContextMessage]] = []
        for idx, msg in enumerate(non_system):
            priority = self._resolve_priority(msg)
            scored.append((priority, idx, msg))

        scored.sort(key=lambda t: (t[0], -t[1]), reverse=True)

        kept: List[ContextMessage] = []
        running = 0
        for _pri, _idx, msg in scored:
            msg_tokens = self._ensure_token_count(msg)
            if running + msg_tokens <= budget:
                kept.append(msg)
                running += msg_tokens

        kept.sort(key=lambda m: next(
            (i for i, orig in enumerate(non_system) if id(orig) == id(m)), 0
        ))

        return system_msgs + kept, None

    # ------------------------------------------------------------------
    # Summary generation
    # ------------------------------------------------------------------

    def _summarize(self, messages: List[ContextMessage]) -> str:
        """Create a condensed summary of *messages*.

        The summary preserves:
        - Key decisions made by the assistant
        - Error traces and their resolution
        - Code block references
        - User intent / questions
        """
        if not messages:
            return ""

        parts: List[str] = ["[Context Summary — older messages condensed]"]
        decision_lines: List[str] = []
        error_lines: List[str] = []
        code_refs: List[str] = []
        user_intents: List[str] = []

        for msg in messages:
            preview = msg.content[:200].replace("\n", " ").strip()
            if not preview:
                continue

            if msg.is_error:
                error_lines.append(f"Error encountered: {preview}")
            elif msg.is_code:
                code_refs.append(f"Code discussed: {preview}")
            elif msg.role == "assistant":
                if any(kw in preview.lower() for kw in ("decide", "recommend", "will", "plan", "approach")):
                    decision_lines.append(f"Decision: {preview}")
                else:
                    decision_lines.append(f"Assistant: {preview}")
            elif msg.role == "user":
                user_intents.append(f"User asked: {preview}")

        if user_intents:
            parts.append("User intents: " + "; ".join(user_intents[:5]))
        if decision_lines:
            parts.append("Key decisions: " + "; ".join(decision_lines[:5]))
        if error_lines:
            parts.append("Errors: " + "; ".join(error_lines[:3]))
        if code_refs:
            parts.append("Code: " + "; ".join(code_refs[:3]))

        summary = " | ".join(parts)
        return summary

    # ------------------------------------------------------------------
    # Priority estimation
    # ------------------------------------------------------------------

    def _resolve_priority(self, msg: ContextMessage) -> int:
        """Return the effective priority, using auto-estimation when needed."""
        if msg.priority is not None:
            return max(1, min(10, msg.priority))
        return self._estimate_priority(msg)

    def _estimate_priority(self, msg: ContextMessage) -> int:
        """Auto-assign priority based on role, content, and flags."""
        if msg.role == "system":
            return Priority.SYSTEM

        if msg.is_error or _ERROR_TRACE_RE.search(msg.content):
            return Priority.ERROR

        if msg.is_code or _CODE_BLOCK_RE.search(msg.content):
            return Priority.CODE

        if msg.role == "tool":
            content_lower = msg.content[:500].lower()
            if any(kw in content_lower for kw in ("error", "failed", "critical", "exception")):
                return Priority.TOOL_RESULT_CRITICAL
            return Priority.TOOL_INPUT

        if msg.role == "assistant":
            content_lower = msg.content[:500].lower()
            if any(kw in content_lower for kw in (
                "decide", "recommend", "plan", "approach", "therefore",
                "conclusion", "strategy", "solution",
            )):
                return Priority.ASSISTANT_DECISION
            return Priority.OLDER_USER

        if msg.role == "user":
            if msg.metadata.get("is_recent", False):
                return Priority.RECENT_USER
            return Priority.OLDER_USER

        return Priority.FILLER

    # ------------------------------------------------------------------
    # Strategy selection
    # ------------------------------------------------------------------

    def _pick_strategy(self, messages: List[ContextMessage], total_tokens: int) -> str:
        """Automatically choose the best strategy based on analysis."""
        budget = self.max_tokens - self.reserve_system
        if total_tokens <= budget:
            return "truncate"

        analysis = self.analyze_messages(messages)
        overflow_ratio = total_tokens / max(budget, 1)

        if analysis["errors"] > 2 and analysis["code_blocks"] > 1:
            return "importance_based"

        if overflow_ratio > 3.0:
            return "sliding_window"

        if analysis["count"] > 20:
            return "summarize"

        if analysis["code_blocks"] > analysis["count"] * 0.3:
            return "importance_based"

        return "sliding_window"


# ---------------------------------------------------------------------------
# ContextBudget
# ---------------------------------------------------------------------------


class ContextBudget:
    """Allocates token budgets across logical sections of a prompt.

    Parameters
    ----------
    max_tokens:
        Total token budget for the entire context window.
    """

    DEFAULT_SECTIONS: Dict[str, float] = {
        "system": 0.25,
        "conversation": 0.55,
        "tools": 0.15,
        "reserve": 0.05,
    }

    def __init__(self, max_tokens: int) -> None:
        self.max_tokens = max_tokens

    def allocate(self, sections: Optional[Dict[str, float]] = None) -> Dict[str, int]:
        """Distribute *max_tokens* across sections by weight.

        Parameters
        ----------
        sections:
            Mapping of section name → weight (must sum to ~1.0).
            Defaults to ``DEFAULT_SECTIONS``.

        Returns
        -------
        Dict mapping section name → token allocation (integer).
        """
        weights = sections or self.DEFAULT_SECTIONS
        total_weight = sum(weights.values())
        if total_weight <= 0:
            raise ValueError("Section weights must sum to a positive number")

        allocations: Dict[str, int] = {}
        for name, weight in weights.items():
            allocations[name] = int(self.max_tokens * weight / total_weight)
        return allocations

    def check_overflow(self, messages: List[ContextMessage]) -> bool:
        """Return ``True`` if *messages* exceed the token budget."""
        total = 0
        for msg in messages:
            if msg.token_count is None:
                msg.token_count = approximate_token_count(msg.content)
            total += msg.token_count
        return total > self.max_tokens

    def suggest_compaction(self, messages: List[ContextMessage]) -> Dict[str, Any]:
        """Recommend a compaction strategy with expected savings.

        Returns a dict with keys ``strategy``, ``current_tokens``,
        ``budget``, ``expected_tokens``, and ``expected_savings``.
        """
        total_tokens = 0
        for msg in messages:
            if msg.token_count is None:
                msg.token_count = approximate_token_count(msg.content)
            total_tokens += msg.token_count

        budget = self.max_tokens
        overflow = total_tokens - budget

        if overflow <= 0:
            return {
                "strategy": "none",
                "current_tokens": total_tokens,
                "budget": budget,
                "expected_tokens": total_tokens,
                "expected_savings": 0,
            }

        compactor = ContextCompactor(max_tokens=budget)
        analysis = compactor.analyze_messages(messages)
        strategy = compactor._pick_strategy(messages, total_tokens)

        savings_estimates = {
            "truncate": int(overflow * 0.85),
            "sliding_window": int(overflow * 0.75),
            "summarize": int(overflow * 0.70),
            "importance_based": int(overflow * 0.65),
        }

        expected_savings = savings_estimates.get(strategy, int(overflow * 0.7))
        expected_tokens = max(total_tokens - expected_savings, budget)

        return {
            "strategy": strategy,
            "current_tokens": total_tokens,
            "budget": budget,
            "expected_tokens": expected_tokens,
            "expected_savings": expected_savings,
            "analysis": analysis,
        }
