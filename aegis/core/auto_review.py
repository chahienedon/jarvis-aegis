"""Auto-Review — reviewer agent at execution boundaries.

Inspired by Codex's auto-review sub-agent that evaluates boundary-crossing
actions before they execute. Acts as a safety gate between planning and execution.

Usage:
    from core.auto_review import AutoReviewer
    reviewer = AutoReviewer(base_dir)
    result = await reviewer.review(proposed_action, context)
    if not result.approved:
        print("Reviewer blocked:", result.feedback)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.auto_review")

REVIEW_PROMPT = """You are a code review agent. Review the proposed action and provide feedback.

Proposed action:
{action}

Context:
{context}

Evaluate:
1. Is this action safe? (no data loss, no security issues)
2. Is this the right approach? (best practices, efficiency)
3. Are there risks? (edge cases, breaking changes)
4. Should it be approved, modified, or rejected?

Respond with JSON:
{{
  "approved": true/false,
  "confidence": 0.0-1.0,
  "feedback": "detailed feedback",
  "suggestions": ["suggestion1", "suggestion2"],
  "risks": ["risk1"],
  "severity": "low|medium|high|critical"
}}
"""


@dataclass
class ReviewResult:
    approved: bool = True
    confidence: float = 0.8
    feedback: str = ""
    suggestions: List[str] = field(default_factory=list)
    risks: List[str] = field(default_factory=list)
    severity: str = "low"
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "approved": self.approved,
            "confidence": self.confidence,
            "feedback": self.feedback,
            "suggestions": self.suggestions,
            "risks": self.risks,
            "severity": self.severity,
            "timestamp": self.timestamp,
        }


class AutoReviewer:
    """Reviews proposed actions before execution."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.reviews_dir = self.base_dir / "memory" / "reviews"
        self.reviews_dir.mkdir(parents=True, exist_ok=True)
        self._consecutive_denials = 0
        self._max_consecutive_denials = 3
        self._reviews_in_window = 0
        self._window_denials = 0
        self._window_start = time.time()
        self._window_limit = 50

    async def review(self, action: str, context: str = "", brain: Any = None) -> ReviewResult:
        """Review a proposed action. If brain is None, auto-approve low-risk."""
        if not brain:
            severity = self._quick_severity(action)
            result = ReviewResult(
                approved=severity in ("low", "medium"),
                confidence=0.7 if severity == "low" else 0.5,
                feedback=f"Auto-reviewed (no brain): severity={severity}",
                severity=severity,
                timestamp=time.time(),
            )
            self._record(result)
            return result
        prompt = REVIEW_PROMPT.format(action=action, context=context or "No additional context.")
        try:
            response = await brain.handle_request(prompt)
            raw = response.output if hasattr(response, "output") else str(response)
            result = self._parse_review(raw)
        except Exception as exc:
            logger.warning("Review failed: %s", exc)
            result = ReviewResult(
                approved=True,
                confidence=0.3,
                feedback=f"Review failed ({exc}), defaulting to approve",
                timestamp=time.time(),
            )
        self._record(result)
        return result

    def circuit_breaker_tripped(self) -> bool:
        now = time.time()
        if now - self._window_start > 300:
            self._reviews_in_window = 0
            self._window_denials = 0
            self._window_start = now
        return (
            self._consecutive_denials >= self._max_consecutive_denials
            or self._window_denials >= 10
        )

    def _quick_severity(self, action: str) -> str:
        action_lower = action.lower()
        critical = ["rm -rf", "drop table", "delete database", "force push", "format c:"]
        high = ["rm ", "delete", "remove", "git push", "shutdown", "reboot"]
        medium = ["edit", "modify", "update", "change"]
        for c in critical:
            if c in action_lower:
                return "critical"
        for h in high:
            if h in action_lower:
                return "high"
        for m in medium:
            if m in action_lower:
                return "medium"
        return "low"

    def _parse_review(self, raw: str) -> ReviewResult:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines)
        try:
            data = json.loads(text)
            return ReviewResult(
                approved=data.get("approved", True),
                confidence=data.get("confidence", 0.5),
                feedback=data.get("feedback", ""),
                suggestions=data.get("suggestions", []),
                risks=data.get("risks", []),
                severity=data.get("severity", "low"),
                timestamp=time.time(),
            )
        except json.JSONDecodeError:
            approved = "approve" in raw.lower() or "approved" in raw.lower()
            return ReviewResult(
                approved=approved,
                confidence=0.4,
                feedback=raw[:500],
                timestamp=time.time(),
            )

    def _record(self, result: ReviewResult) -> None:
        self._reviews_in_window += 1
        if not result.approved:
            self._consecutive_denials += 1
            self._window_denials += 1
        else:
            self._consecutive_denials = 0
        entry = {
            "approved": result.approved,
            "severity": result.severity,
            "confidence": result.confidence,
            "timestamp": result.timestamp,
        }
        log_file = self.reviews_dir / f"reviews_{int(time.time() / 86400)}.jsonl"
        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass
