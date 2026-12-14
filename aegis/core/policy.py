"""Governance for Aegis: taught knowledge, soft rules, and hard constraints.

Three kinds of operator-managed policy, persisted together in
``memory/governance.json``:

* **Knowledge (lessons)** — things you *teach* Aegis (`aegis learn ...`).
  Injected into the model's system prompt so Aegis knows and applies them.
* **Rules** — soft behavioural guidance (`aegis policy add-rule ...`), e.g.
  "prefer psutil", "always summarise results". Also injected into the prompt;
  advisory.
* **Constraints** — HARD limits Aegis must never cross
  (`aegis policy add-constraint ...`), e.g. "never touch ``D:\\``", "never kill
  ``sqlservr``". These are **enforced** by the executor and the control layer:
  matching code / commands / process targets are blocked outright — not even an
  operator approval or ``--approve-all`` can bypass a constraint.

Constraints are a guard rail against accidental or model-driven harm, evaluated
by pattern-matching the text of what is about to run. They are not a perfect
sandbox against deliberately obfuscated code; for that, run Aegis in a VM.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger("aegis.policy")

#: Valid constraint kinds.
CONSTRAINT_KINDS = ("forbid_keyword", "forbid_regex", "forbid_path", "forbid_process")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _next_id(prefix: str, existing: "set[str]") -> str:
    i = 1
    while f"{prefix}{i}" in existing:
        i += 1
    return f"{prefix}{i}"


@dataclass
class Lesson:
    """A piece of knowledge taught to Aegis."""

    id: str
    text: str
    tags: List[str] = field(default_factory=list)
    created_at: str = ""


@dataclass
class Rule:
    """Soft behavioural guidance injected into the system prompt."""

    id: str
    text: str
    created_at: str = ""


@dataclass
class Constraint:
    """A hard limit enforced by the executor / control layer."""

    id: str
    kind: str
    pattern: str
    description: str = ""
    created_at: str = ""

    def matches_text(self, text: str) -> bool:
        """True if *text* violates this constraint (keyword/path/regex kinds)."""
        body = text or ""
        if self.kind in ("forbid_keyword", "forbid_path"):
            return self.pattern.lower() in body.lower()
        if self.kind == "forbid_regex":
            try:
                return re.search(self.pattern, body) is not None
            except re.error:
                logger.warning("Invalid regex in constraint %s: %r", self.id, self.pattern)
                return False
        return False

    def matches_process(self, name: str) -> bool:
        """True if a process *name* is forbidden by this constraint."""
        if self.kind != "forbid_process":
            return False
        return self.pattern.lower() in (name or "").lower()


class GovernanceStore:
    """Loads, mutates and persists knowledge + rules + constraints."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.lessons: List[Lesson] = []
        self.rules: List[Rule] = []
        self.constraints: List[Constraint] = []
        self._load()

    @classmethod
    def for_base(cls, base_dir) -> "GovernanceStore":
        """Construct a store at ``<base_dir>/memory/governance.json``."""
        return cls(Path(base_dir) / "memory" / "governance.json")

    # ---- persistence -------------------------------------------------- #
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read governance file (%s); starting empty.", exc)
            return
        self.lessons = [Lesson(**d) for d in data.get("lessons", [])]
        self.rules = [Rule(**d) for d in data.get("rules", [])]
        self.constraints = [Constraint(**d) for d in data.get("constraints", [])]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "lessons": [asdict(x) for x in self.lessons],
            "rules": [asdict(x) for x in self.rules],
            "constraints": [asdict(x) for x in self.constraints],
        }
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:  # pragma: no cover
                    pass

    # ---- knowledge ---------------------------------------------------- #
    def add_lesson(self, text: str, tags: Optional[List[str]] = None) -> Lesson:
        """Teach Aegis a new lesson and persist it."""
        lesson = Lesson(
            _next_id("k", {x.id for x in self.lessons}),
            text.strip(),
            [t.strip() for t in (tags or []) if t.strip()],
            _now(),
        )
        self.lessons.append(lesson)
        self._save()
        return lesson

    def remove_lesson(self, lesson_id: str) -> bool:
        """Forget a lesson by id."""
        before = len(self.lessons)
        self.lessons = [x for x in self.lessons if x.id != lesson_id]
        changed = len(self.lessons) != before
        if changed:
            self._save()
        return changed

    # ---- rules -------------------------------------------------------- #
    def add_rule(self, text: str) -> Rule:
        """Add a soft operating rule and persist it."""
        rule = Rule(_next_id("r", {x.id for x in self.rules}), text.strip(), _now())
        self.rules.append(rule)
        self._save()
        return rule

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a rule by id."""
        before = len(self.rules)
        self.rules = [x for x in self.rules if x.id != rule_id]
        changed = len(self.rules) != before
        if changed:
            self._save()
        return changed

    # ---- constraints -------------------------------------------------- #
    def add_constraint(self, kind: str, pattern: str, description: str = "") -> Constraint:
        """Add a hard constraint. Raises ValueError on an unknown *kind*."""
        if kind not in CONSTRAINT_KINDS:
            raise ValueError(
                f"Unknown constraint kind {kind!r}; expected one of {CONSTRAINT_KINDS}."
            )
        if not pattern.strip():
            raise ValueError("Constraint pattern must not be empty.")
        if kind == "forbid_regex":
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid regex pattern: {exc}") from exc
        constraint = Constraint(
            _next_id("c", {x.id for x in self.constraints}),
            kind,
            pattern.strip(),
            description.strip(),
            _now(),
        )
        self.constraints.append(constraint)
        self._save()
        return constraint

    def remove_constraint(self, constraint_id: str) -> bool:
        """Remove a constraint by id."""
        before = len(self.constraints)
        self.constraints = [x for x in self.constraints if x.id != constraint_id]
        changed = len(self.constraints) != before
        if changed:
            self._save()
        return changed

    # ---- enforcement checks ------------------------------------------ #
    def check_text(self, text: str) -> List[Constraint]:
        """Return the constraints that *text* (code/command) violates."""
        return [c for c in self.constraints if c.matches_text(text)]

    def check_process(self, name: str) -> List[Constraint]:
        """Return the forbid_process constraints matching a process *name*."""
        return [c for c in self.constraints if c.matches_process(name)]

    # ---- prompt injection -------------------------------------------- #
    def prompt_block(self) -> str:
        """Render knowledge + rules + constraints for the model's system prompt."""
        parts: List[str] = []
        if self.lessons:
            parts.append("Things you have been taught (know and apply these):")
            parts.extend(f"- {x.text}" for x in self.lessons)
        if self.rules:
            parts.append("Operating rules you must follow:")
            parts.extend(f"- {x.text}" for x in self.rules)
        if self.constraints:
            parts.append(
                "HARD CONSTRAINTS — never generate code or commands that do these; "
                "they are blocked and will fail:"
            )
            parts.extend(
                f"- [{c.kind}] {c.pattern}" + (f" — {c.description}" if c.description else "")
                for c in self.constraints
            )
        return "\n".join(parts)


def constraint_violation_summary(constraints: List[Constraint]) -> str:
    """One-line summary of violated constraints for error messages/logs."""
    return "; ".join(f"{c.id}[{c.kind}]:{c.pattern}" for c in constraints)


def format_governance(store: GovernanceStore) -> str:
    """Render the full governance state as a readable block."""
    lines = ["=" * 64, "Aegis governance", "-" * 64]
    lines.append(f"Knowledge ({len(store.lessons)}):")
    for x in store.lessons:
        tag = f"  {{{', '.join(x.tags)}}}" if x.tags else ""
        lines.append(f"  {x.id}: {x.text}{tag}")
    lines.append(f"Rules ({len(store.rules)}):")
    for x in store.rules:
        lines.append(f"  {x.id}: {x.text}")
    lines.append(f"Constraints ({len(store.constraints)}) — HARD, enforced:")
    for x in store.constraints:
        desc = f" — {x.description}" if x.description else ""
        lines.append(f"  {x.id}: [{x.kind}] {x.pattern}{desc}")
    lines.append("=" * 64)
    return "\n".join(lines)
