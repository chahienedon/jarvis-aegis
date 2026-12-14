"""Self-analysis, self-correction, and self-improvement for Aegis.

Lets Aegis inspect its OWN source tree, and — via the local model — fix its own
compile errors and apply targeted improvements to its own code, recovering
automatically when a change breaks something.

Safety model (this is the important part):

* **Read-only analysis** (`analyze`, `check`) never modifies anything.
* **Writing to Aegis's own source is a DESTRUCTIVE action** routed through
  :func:`core.safety.confirm_action`. It therefore requires confirmation and
  **fails closed inside the executor sandbox** — a synthesized/autonomous tool
  cannot rewrite Aegis.
* The safety-critical files are **PROTECTED** (`core/safety.py`,
  `core/executor.py`, `core/self_dev.py`, `config.yaml`). The engine refuses to
  modify them, so a model-driven change can never disable or weaken Aegis's own
  guard rails. Edit those by hand if you must.
* Every applied change is **backed up**, **re-verified** with ``py_compile``, and
  **rolled back** automatically if it no longer compiles.

This is deliberately human-in-the-loop: fully-unattended self-modification is
not enabled, because a program that can silently rewrite itself can silently
remove its own safeguards.
"""

from __future__ import annotations

import ast
import difflib
import logging
import py_compile
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional

from core.config import Config
from core.safety import RiskLevel, confirm_action

if TYPE_CHECKING:  # avoid importing the (heavier) brain unless actually used
    from core.brain import Brain

logger = logging.getLogger("aegis.self_dev")

#: Files whose modification could weaken Aegis's safety posture. Never auto-edited.
PROTECTED_FILES = frozenset(
    {
        "core/safety.py",
        "core/executor.py",
        "core/self_dev.py",
        "config.yaml",
    }
)

#: Directory names skipped while walking the source tree.
_SKIP_DIRS = {"__pycache__", ".venv", "venv", "env", ".git", "logs", "memory"}

_TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
_CODE_BLOCK_RE = re.compile(r"```(?:python)?\s*(.*?)```", re.DOTALL)


class SelfDevError(Exception):
    """Raised when a self-development action cannot proceed."""


@dataclass
class FileReport:
    """Analysis of a single source file."""

    path: str  # POSIX-style path relative to the project root
    lines: int
    compiles: bool
    error: Optional[str] = None
    docstring_coverage: Optional[float] = None  # % of defs/classes documented
    todos: int = 0
    protected: bool = False


@dataclass
class CodebaseReport:
    """Aggregate analysis of the Aegis source tree."""

    root: str
    files: List[FileReport] = field(default_factory=list)
    total_lines: int = 0

    @property
    def compile_errors(self) -> List[FileReport]:
        return [f for f in self.files if not f.compiles]

    @property
    def avg_docstring_coverage(self) -> float:
        vals = [f.docstring_coverage for f in self.files if f.docstring_coverage is not None]
        return round(sum(vals) / len(vals), 1) if vals else 100.0

    @property
    def total_todos(self) -> int:
        return sum(f.todos for f in self.files)


@dataclass
class ChangeResult:
    """The outcome of attempting to modify one source file."""

    path: str
    status: str  # applied | reverted | denied | protected | failed | no_change
    backup: Optional[str] = None
    error: Optional[str] = None
    detail: str = ""


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _extract_code_block(text: str) -> str:
    """Return the first fenced ```python code block, else the whole text."""
    match = _CODE_BLOCK_RE.search(text or "")
    return (match.group(1) if match else (text or "")).strip()


def _compile_check(path: Path) -> tuple[bool, Optional[str]]:
    """Syntax-check a Python file with ``py_compile`` (no bytecode written)."""
    try:
        py_compile.compile(str(path), doraise=True)
        return True, None
    except py_compile.PyCompileError as exc:
        return False, str(exc).strip()
    except (SyntaxError, ValueError) as exc:  # pragma: no cover - defensive
        return False, f"{type(exc).__name__}: {exc}"


def _doc_coverage(source: str) -> Optional[float]:
    """Percentage of top-level+nested defs/classes carrying a docstring."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    total = documented = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            total += 1
            if ast.get_docstring(node):
                documented += 1
    return round(documented / total * 100, 1) if total else 100.0


def _unified_diff(old: str, new: str, rel_path: str, max_lines: int = 200) -> str:
    """Compact unified diff between two file contents."""
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm="",
        )
    )
    if len(diff) > max_lines:
        diff = diff[:max_lines] + [f"... (+{len(diff) - max_lines} more diff lines)"]
    return "\n".join(diff)


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class SelfDeveloper:
    """Analyzes, corrects, and improves the Aegis codebase itself."""

    def __init__(self, config: Config, brain: "Optional[Brain]" = None) -> None:
        """Initialise the engine.

        Args:
            config: Resolved configuration (its ``base_dir`` is the project root).
            brain: Optional reasoning core; required for ``propose_fix`` /
                ``self_correct`` / ``self_improve`` (analysis works without it).
        """
        self.config = config
        self.brain = brain
        self.root = config.base_dir.resolve()

    # ---- analysis (read-only) ---------------------------------------- #
    def iter_source_files(self) -> List[Path]:
        """Return every ``*.py`` file in the project (skipping caches/venvs)."""
        files: List[Path] = []
        for path in sorted(self.root.rglob("*.py")):
            if any(part in _SKIP_DIRS for part in path.relative_to(self.root).parts):
                continue
            files.append(path)
        return files

    def _rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def analyze(self) -> CodebaseReport:
        """Compile-check every source file and collect simple health metrics."""
        report = CodebaseReport(root=str(self.root))
        for path in self.iter_source_files():
            rel = self._rel(path)
            try:
                source = path.read_text(encoding="utf-8")
            except OSError as exc:
                report.files.append(
                    FileReport(rel, 0, False, error=f"unreadable: {exc}")
                )
                continue
            compiles, error = _compile_check(path)
            report.files.append(
                FileReport(
                    path=rel,
                    lines=source.count("\n") + 1,
                    compiles=compiles,
                    error=error,
                    docstring_coverage=_doc_coverage(source) if compiles else None,
                    todos=len(_TODO_RE.findall(source)),
                    protected=self.is_protected(rel),
                )
            )
            report.total_lines += source.count("\n") + 1
        logger.info(
            "Analyzed %d files (%d lines); %d compile error(s).",
            len(report.files),
            report.total_lines,
            len(report.compile_errors),
        )
        return report

    # ---- protection --------------------------------------------------- #
    def is_protected(self, rel_path: str) -> bool:
        """True if *rel_path* is a safety-critical file that must not be auto-edited."""
        return rel_path.replace("\\", "/") in PROTECTED_FILES

    # ---- writing (gated + verified + reversible) ---------------------- #
    def apply_change(
        self,
        rel_path: str,
        new_content: str,
        *,
        approval_fn=input,
        reason: str = "",
    ) -> ChangeResult:
        """Write *new_content* to a source file, gated and verified.

        The write is refused for protected files, confirmed via the safety guard
        (so it fails closed in the sandbox), backed up to ``<file>.bak``, and
        rolled back automatically if the result no longer compiles.
        """
        rel = rel_path.replace("\\", "/")
        target = (self.root / rel).resolve()

        # Containment: never write outside the project root.
        if self.root not in target.parents and target != self.root:
            return ChangeResult(rel, "denied", detail="path escapes project root")

        if self.is_protected(rel):
            logger.warning("Refusing to modify protected safety file: %s", rel)
            return ChangeResult(
                rel, "protected", detail="safety-critical file; edit it manually"
            )
        if not target.exists():
            return ChangeResult(rel, "failed", detail="file does not exist")

        old = target.read_text(encoding="utf-8")
        if old == new_content:
            return ChangeResult(rel, "no_change", detail="content identical")

        diff = _unified_diff(old, new_content, rel)
        decision = confirm_action(
            f"modify Aegis source file: {rel}",
            level=RiskLevel.DESTRUCTIVE,
            security=self.config.security,
            approval_fn=approval_fn,
            details=(f"{reason}\n\n{diff}" if reason else diff)[:4000],
        )
        if not decision.allowed:
            return ChangeResult(rel, "denied", detail=decision.reason)

        backup = target.with_suffix(target.suffix + ".bak")
        backup.write_text(old, encoding="utf-8")
        target.write_text(new_content, encoding="utf-8")

        if target.suffix == ".py":
            ok, err = _compile_check(target)
            if not ok:
                target.write_text(old, encoding="utf-8")  # rollback
                logger.warning("Change to %s did not compile; rolled back.", rel)
                return ChangeResult(
                    rel,
                    "reverted",
                    backup=str(backup),
                    error=err,
                    detail="change did not compile — automatically rolled back",
                )
        logger.info("Applied and verified change to %s (backup: %s)", rel, backup)
        return ChangeResult(
            rel, "applied", backup=str(backup), detail="applied and verified"
        )

    # ---- LLM-driven correction / improvement -------------------------- #
    def _require_brain(self) -> "Brain":
        if self.brain is None:
            raise SelfDevError(
                "This action needs the reasoning core; construct SelfDeveloper "
                "with a Brain."
            )
        return self.brain

    async def propose_fix(self, rel_path: str, error: str, content: str) -> str:
        """Ask the model for a corrected version of a failing source file."""
        brain = self._require_brain()
        prompt = (
            f"A Python file from the Aegis codebase fails to compile.\n"
            f"File: {rel_path}\nError:\n{error}\n\n"
            f"Current content:\n```python\n{content}\n```\n\n"
            "Return the COMPLETE corrected file as a single fenced ```python code "
            "block. Preserve every import, public API, class, function and "
            "docstring; change only what is required to fix the error. No prose."
        )
        return _extract_code_block(await brain.generate(prompt))

    async def propose_improvement(self, rel_path: str, goal: str, content: str) -> str:
        """Ask the model to improve a source file toward *goal*."""
        brain = self._require_brain()
        prompt = (
            f"You are improving the Aegis codebase. File: {rel_path}.\n"
            f"Improvement goal: {goal}.\n\n"
            f"Current content:\n```python\n{content}\n```\n\n"
            "Return the COMPLETE improved file as a single fenced ```python code "
            "block. Keep all public APIs and behaviour backward-compatible unless "
            "the goal requires otherwise; preserve type hints and docstrings. "
            "No prose."
        )
        return _extract_code_block(await brain.generate(prompt))

    async def self_correct(self, approval_fn=input) -> List[ChangeResult]:
        """Detect compile errors in Aegis's own code and fix them (gated).

        Protected files are reported but never auto-edited. Each fix is applied
        through :meth:`apply_change` (confirmed, verified, auto-rolled-back).
        """
        self._require_brain()
        report = self.analyze()
        results: List[ChangeResult] = []
        for fr in report.compile_errors:
            if self.is_protected(fr.path):
                results.append(
                    ChangeResult(
                        fr.path, "protected", error=fr.error, detail="fix manually"
                    )
                )
                continue
            content = (self.root / fr.path).read_text(encoding="utf-8")
            fixed = await self.propose_fix(fr.path, fr.error or "", content)
            if not fixed.strip():
                results.append(
                    ChangeResult(fr.path, "failed", detail="model returned no code")
                )
                continue
            results.append(
                self.apply_change(
                    fr.path,
                    fixed,
                    approval_fn=approval_fn,
                    reason=f"self-correct compile error: {fr.error}",
                )
            )
        if not report.compile_errors:
            logger.info("Self-correct: no compile errors found.")
        return results

    async def self_improve(
        self, rel_path: str, goal: str, approval_fn=input
    ) -> List[ChangeResult]:
        """Improve a single named source file toward *goal* (gated)."""
        self._require_brain()
        rel = rel_path.replace("\\", "/")
        if self.is_protected(rel):
            return [ChangeResult(rel, "protected", detail="safety-critical file")]
        target = (self.root / rel).resolve()
        if not target.exists() or target.suffix != ".py":
            return [ChangeResult(rel, "failed", detail="no such .py file in project")]
        content = target.read_text(encoding="utf-8")
        improved = await self.propose_improvement(rel, goal, content)
        if not improved.strip():
            return [ChangeResult(rel, "failed", detail="model returned no code")]
        return [
            self.apply_change(
                rel, improved, approval_fn=approval_fn, reason=f"self-improve: {goal}"
            )
        ]


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def format_codebase_report(report: CodebaseReport) -> str:
    """Render a :class:`CodebaseReport` as a readable block."""
    lines = [
        "=" * 64,
        f"Aegis self-analysis — {report.root}",
        "-" * 64,
        f"Files            : {len(report.files)}",
        f"Total lines      : {report.total_lines}",
        f"Compile errors   : {len(report.compile_errors)}",
        f"Avg docstrings   : {report.avg_docstring_coverage}%",
        f"TODO/FIXME marks : {report.total_todos}",
        "-" * 64,
    ]
    for fr in sorted(report.files, key=lambda f: (-f.lines)):
        flag = " [PROTECTED]" if fr.protected else ""
        status = "OK " if fr.compiles else "ERR"
        cov = f"{fr.docstring_coverage:>5}%" if fr.docstring_coverage is not None else "   - "
        lines.append(f"  {status} {fr.lines:>5}L  doc {cov}  {fr.path}{flag}")
        if not fr.compiles and fr.error:
            lines.append(f"        -> {fr.error.strip().splitlines()[0][:100]}")
    lines.append("=" * 64)
    return "\n".join(lines)


def format_change_results(results: List[ChangeResult]) -> str:
    """Render a list of :class:`ChangeResult` as a readable block."""
    if not results:
        return "No changes were required."
    badge = {
        "applied": "[+] APPLIED  ",
        "reverted": "[~] REVERTED ",
        "denied": "[x] DENIED   ",
        "protected": "[#] PROTECTED",
        "failed": "[!] FAILED   ",
        "no_change": "[=] NO-CHANGE",
    }
    lines = ["=" * 64]
    for r in results:
        lines.append(f"{badge.get(r.status, '[?]')} {r.path} — {r.detail}")
        if r.backup and r.status in {"applied", "reverted"}:
            lines.append(f"        backup: {r.backup}")
        if r.error:
            lines.append(f"        error : {r.error.strip().splitlines()[0][:120]}")
    lines.append("=" * 64)
    return "\n".join(lines)
