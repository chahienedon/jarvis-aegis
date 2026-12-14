"""Sandboxed code execution with a hard destructive-command approval gate.

This module is Aegis's *only* pathway for running LLM-generated scripts. It is a
security-critical component: any snippet that matches a configured destructive
keyword (e.g. ``rm -rf``, ``format``, ``mkfs``) is blocked behind a human
approval gate that **cannot** be bypassed when
:attr:`~core.config.SecurityConfig.require_approval` is ``True`` and
:attr:`~core.config.SecurityConfig.auto_approve` is ``False``.

Design goals:

* **Cross-platform.** Temp files are created with :mod:`tempfile`/:mod:`pathlib`;
  process trees are terminated with ``psutil`` when available and with
  platform-native fallbacks (``taskkill`` on Windows, ``os.killpg`` on POSIX)
  otherwise.
* **Never crash the caller.** Missing interpreters, spawn failures, timeouts and
  denied approvals are all converted into a populated :class:`ExecutionResult`
  rather than propagating exceptions.
* **Import-safe without optional deps.** ``psutil`` is guarded and exposed via
  :data:`PSUTIL_AVAILABLE`; the module imports fine when it is absent.

Public surface:
    :class:`ExecutionResult`, :func:`find_destructive_keywords`,
    :func:`request_approval`, :func:`execute_code`, and the :data:`ApprovalFn`
    type alias.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

# Intra-project import. ``main.py`` places the ``aegis/`` root on ``sys.path`` so
# this resolves as a top-level package. The fallback lets the module's own
# ``__main__`` demo run when the file is executed directly (CWD-dependent).
try:  # pragma: no cover - normal path when Aegis is on sys.path.
    from core.config import Config, SecurityConfig
except ModuleNotFoundError:  # pragma: no cover - direct-execution convenience.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from core.config import Config, SecurityConfig

# --------------------------------------------------------------------------- #
# Optional dependency: psutil (best-effort process-tree termination).
# --------------------------------------------------------------------------- #
try:  # pragma: no cover - availability is environment dependent.
    import psutil

    PSUTIL_AVAILABLE = True
except ImportError:  # pragma: no cover - graceful degradation.
    psutil = None  # type: ignore[assignment]
    PSUTIL_AVAILABLE = False


logger = logging.getLogger("aegis.executor")

#: Signature of a user-approval callback: it receives a prompt and returns the
#: user's typed reply. The default is the builtin :func:`input`.
ApprovalFn = Callable[[str], str]

# Interpreter defaults used when the config leaves them unset.
_DEFAULT_BASH = "bash"

# Per-language temp-file suffixes.
_LANGUAGE_SUFFIX = {"python": ".py", "bash": ".sh"}

# Replies (case-insensitive, stripped) that count as an affirmative approval.
_AFFIRMATIVE = {"y", "yes"}


@dataclass
class ExecutionResult:
    """Outcome of an attempted code execution.

    Attributes:
        success: ``True`` iff the process actually ran *and* exited with return
            code ``0``. Denied, timed-out and spawn-failed runs are ``False``.
        stdout: Captured standard output (may be empty).
        stderr: Captured standard error (may be empty).
        return_code: The process exit code, or ``None`` if it never completed
            normally (rejected by the approval gate, spawn failure, or timeout).
        timed_out: ``True`` if the wall-clock timeout fired and the process tree
            was killed.
        approved: ``False`` only when a required approval was explicitly denied;
            ``True`` in every other case (including when no gate was needed).
        command: The code string that was (or would have been) executed.
        language: Either ``"python"`` or ``"bash"``.
        script_path: Absolute path of the temp file used, if one was created.
        matched_keywords: Destructive keywords found in ``command`` (possibly
            empty).
    """

    success: bool
    stdout: str
    stderr: str
    return_code: Optional[int]
    timed_out: bool
    approved: bool
    command: str
    language: str
    script_path: Optional[str] = None
    matched_keywords: List[str] = field(default_factory=list)

    @property
    def error_text(self) -> str:
        """Human/LLM-readable error description for the self-healing loop.

        Returns:
            ``stderr`` when it carries content; otherwise a synthesized message
            explaining *why* there is no useful error output (denied, timed out,
            non-zero exit, etc.). Returns an empty string on success with no
            stderr.
        """
        if self.stderr and self.stderr.strip():
            return self.stderr
        if not self.approved:
            keywords = ", ".join(self.matched_keywords) or "destructive command"
            return (
                f"Execution denied by the approval gate "
                f"(matched: {keywords}); the code was not run."
            )
        if self.timed_out:
            return "Execution timed out before completion; no stderr was captured."
        if self.success:
            return ""
        rc = "unknown" if self.return_code is None else self.return_code
        return (
            f"Process exited with return code {rc} and produced no stderr output."
        )

    def __bool__(self) -> bool:
        """Truthiness mirrors :attr:`success` so results can gate control flow."""
        return self.success


def find_destructive_keywords(code: str, keywords: List[str]) -> List[str]:
    """Scan *code* for destructive keywords (case-insensitive substring match).

    Args:
        code: The source string to inspect.
        keywords: Destructive-keyword patterns to search for.

    Returns:
        The subset of *keywords* that appear as substrings of *code*, in the
        order they were supplied and de-duplicated. Empty when nothing matches.
    """
    if not code or not keywords:
        return []

    haystack = code.lower()
    matched: List[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        if not keyword:
            continue
        needle = keyword.lower()
        if needle in haystack and keyword not in seen:
            matched.append(keyword)
            seen.add(keyword)
    return matched


def request_approval(
    code: str,
    matched: List[str],
    security: SecurityConfig,
    approval_fn: ApprovalFn = input,
) -> bool:
    """Decide whether destructive *code* may run.

    The gate honours the security policy in this precedence order:

    1. If ``security.require_approval`` is ``False``, approval is not required
       and this returns ``True`` immediately.
    2. Else, if ``security.auto_approve`` is ``True``, a warning is logged and
       ``True`` is returned (approval is auto-granted — dangerous).
    3. Otherwise, *approval_fn* is called with a clear ``[Y/N]`` prompt listing
       the matched keywords and the code, and approval is granted only when the
       reply is an affirmative (``y``/``yes``, case-insensitive).

    Every decision is logged via ``aegis.executor``.

    Args:
        code: The code awaiting approval.
        matched: Destructive keywords detected in *code*.
        security: The active security configuration.
        approval_fn: Callback that presents the prompt and returns the reply.

    Returns:
        ``True`` if the code is cleared to run, ``False`` if it must be blocked.
    """
    if _in_sandbox():
        # Generated code (running in the sandbox) must not be able to spawn a
        # nested execution of destructive code by supplying its own config.
        logger.warning(
            "Destructive code blocked: nested execution inside the Aegis "
            "sandbox is not permitted (matched keywords: %s).",
            matched,
        )
        return False

    if not security.require_approval:
        logger.info(
            "Approval not required (require_approval=False); allowing code with "
            "matched keywords: %s",
            matched,
        )
        return True

    if security.auto_approve:
        logger.warning(
            "AUTO-APPROVING destructive code without human review "
            "(auto_approve=True). Matched keywords: %s",
            matched,
        )
        return True

    if approval_fn is input:
        try:
            interactive = bool(sys.stdin) and sys.stdin.isatty()
        except Exception:  # pragma: no cover - defensive.
            interactive = False
        if not interactive:
            logger.warning(
                "No interactive terminal for approval; failing closed (denying "
                "execution). Matched keywords: %s",
                matched,
            )
            return False

    prompt = _build_approval_prompt(code, matched)
    try:
        reply = approval_fn(prompt)
    except (EOFError, KeyboardInterrupt):
        # No interactive answer available -> fail closed (deny).
        logger.warning(
            "Approval prompt received no answer (EOF/interrupt); denying "
            "execution. Matched keywords: %s",
            matched,
        )
        return False
    except Exception:  # pragma: no cover - defensive: never trust the callback.
        logger.exception(
            "Approval callback raised; failing closed (denying execution)."
        )
        return False

    approved = str(reply).strip().lower() in _AFFIRMATIVE
    if approved:
        logger.warning(
            "User APPROVED destructive code. Matched keywords: %s", matched
        )
    else:
        logger.info(
            "User DENIED destructive code (reply=%r). Matched keywords: %s",
            reply,
            matched,
        )
    return approved


def _constraint_violations(text: str, config: Config) -> str:
    """Summary of governance hard-constraints *text* violates, or "" if none.

    Governance is optional and must never break execution wiring, so any failure
    to load it is treated as "no constraints".
    """
    try:
        from core.policy import GovernanceStore, constraint_violation_summary

        hits = GovernanceStore.for_base(config.base_dir).check_text(text)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Governance constraint check skipped: %s", exc)
        return ""
    return constraint_violation_summary(hits) if hits else ""


def execute_code(
    code_string: str,
    *,
    config: Config,
    language: str = "python",
    timeout: Optional[int] = None,
    approval_fn: ApprovalFn = input,
) -> ExecutionResult:
    """Execute *code_string* in a subprocess with a security gate and timeout.

    The code is written to a temporary file and run via
    :class:`subprocess.Popen`, capturing stdout/stderr under a wall-clock
    timeout. Before anything runs, the code is scanned with
    :func:`find_destructive_keywords` against
    ``config.security.destructive_keywords``; any match is gated through
    :func:`request_approval`. If approval is denied the code is **not** run and a
    result with ``success=False, approved=False`` is returned.

    Interpreters:
        * ``python`` runs ``<python_executable or sys.executable> -u <file>``.
        * ``bash`` runs ``<bash_executable or 'bash'> <file>``.

    The process is spawned in its own process group / session so that timeouts
    can terminate any children it forked.

    Args:
        code_string: The source code to execute.
        config: The resolved Aegis configuration (keyword-only).
        language: ``"python"`` or ``"bash"`` (keyword-only). Any other value
            yields a failed result rather than raising.
        timeout: Wall-clock timeout in seconds; defaults to
            ``config.executor.timeout_seconds``. A value ``<= 0`` disables the
            timeout (waits indefinitely).
        approval_fn: Callback used by the approval gate (keyword-only).

    Returns:
        A fully-populated :class:`ExecutionResult`. This function does not raise
        for expected failure modes (denied approval, missing interpreter, spawn
        error, or timeout).
    """
    language = (language or "python").strip().lower()

    # --- Hard constraints: un-bypassable governance limits -------------- #
    # Checked BEFORE the approval gate, so not even auto_approve/--approve-all
    # can run code that violates a constraint the operator has set.
    violated = _constraint_violations(code_string, config)
    if violated:
        logger.warning("Execution blocked by hard constraint(s): %s", violated)
        return ExecutionResult(
            success=False,
            stdout="",
            stderr=f"Blocked by hard constraint(s): {violated}",
            return_code=None,
            timed_out=False,
            approved=False,
            command=code_string,
            language=language,
            script_path=None,
            matched_keywords=[],
        )

    matched = find_destructive_keywords(
        code_string, config.security.destructive_keywords
    )

    # --- Security gate -------------------------------------------------- #
    if matched:
        approved = request_approval(
            code_string, matched, config.security, approval_fn
        )
        if not approved:
            logger.warning(
                "Blocked execution: approval denied for %d destructive "
                "keyword(s): %s",
                len(matched),
                matched,
            )
            return ExecutionResult(
                success=False,
                stdout="",
                stderr="",
                return_code=None,
                timed_out=False,
                approved=False,
                command=code_string,
                language=language,
                script_path=None,
                matched_keywords=matched,
            )

    # --- Validate language --------------------------------------------- #
    if language not in _LANGUAGE_SUFFIX:
        message = (
            f"Unsupported language {language!r}; expected 'python' or 'bash'."
        )
        logger.error(message)
        return ExecutionResult(
            success=False,
            stdout="",
            stderr=message,
            return_code=None,
            timed_out=False,
            approved=True,
            command=code_string,
            language=language,
            script_path=None,
            matched_keywords=matched,
        )

    # --- Resolve timeout ------------------------------------------------ #
    effective_timeout: Optional[int]
    effective_timeout = (
        timeout if timeout is not None else config.executor.timeout_seconds
    )
    if effective_timeout is not None and effective_timeout <= 0:
        effective_timeout = None  # No limit.

    # --- Write temp file ------------------------------------------------ #
    script_path: Optional[Path] = None
    try:
        script_path = _write_temp_script(
            code_string, language, config.executor.temp_dir
        )
    except OSError as exc:
        message = f"Failed to create temporary script file: {exc}"
        logger.error(message)
        return ExecutionResult(
            success=False,
            stdout="",
            stderr=message,
            return_code=None,
            timed_out=False,
            approved=True,
            command=code_string,
            language=language,
            script_path=None,
            matched_keywords=matched,
        )

    # --- Build the command --------------------------------------------- #
    command = _build_command(language, script_path, config)

    # --- Run ------------------------------------------------------------ #
    try:
        stdout, stderr, return_code, timed_out = _run_subprocess(
            command,
            effective_timeout,
            cwd=str(config.base_dir),
            env=_build_subprocess_env(config),
        )
    except FileNotFoundError as exc:
        interpreter = command[0] if command else "<interpreter>"
        message = (
            f"Interpreter not found: {interpreter!r} ({exc}). "
            f"Configure executor."
            f"{'python_executable' if language == 'python' else 'bash_executable'}"
            f" or install it and ensure it is on PATH."
        )
        logger.error(message)
        return ExecutionResult(
            success=False,
            stdout="",
            stderr=message,
            return_code=None,
            timed_out=False,
            approved=True,
            command=code_string,
            language=language,
            script_path=str(script_path),
            matched_keywords=matched,
        )
    except Exception as exc:  # pragma: no cover - defensive catch-all.
        message = f"Unexpected error while executing code: {exc}"
        logger.exception(message)
        return ExecutionResult(
            success=False,
            stdout="",
            stderr=message,
            return_code=None,
            timed_out=False,
            approved=True,
            command=code_string,
            language=language,
            script_path=str(script_path),
            matched_keywords=matched,
        )
    finally:
        _cleanup_temp_file(script_path)

    success = (not timed_out) and return_code == 0
    if timed_out:
        logger.warning(
            "Execution timed out after %ss and the process tree was killed.",
            effective_timeout,
        )
    else:
        logger.info(
            "Execution finished: language=%s return_code=%s success=%s",
            language,
            return_code,
            success,
        )

    return ExecutionResult(
        success=success,
        stdout=stdout,
        stderr=stderr,
        return_code=return_code,
        timed_out=timed_out,
        approved=True,
        command=code_string,
        language=language,
        script_path=str(script_path),
        matched_keywords=matched,
    )


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _build_approval_prompt(code: str, matched: List[str]) -> str:
    """Compose the interactive ``[Y/N]`` approval prompt string."""
    keyword_line = ", ".join(matched) if matched else "(none)"
    divider = "-" * 60
    return (
        "\n"
        "!! DESTRUCTIVE COMMAND DETECTED - APPROVAL REQUIRED !!\n"
        f"Matched keyword(s): {keyword_line}\n"
        f"{divider}\n"
        f"{code}\n"
        f"{divider}\n"
        "Run this code anyway? [y/N]: "
    )


def _write_temp_script(
    code_string: str, language: str, temp_dir: Optional[str]
) -> Path:
    """Write *code_string* to a new temp file and return its path.

    Args:
        code_string: The code to persist.
        language: Language key used to choose the file suffix.
        temp_dir: Optional directory for temp files; falls back to the system
            temp directory. Created if missing.

    Returns:
        The absolute :class:`~pathlib.Path` of the written script.

    Raises:
        OSError: If the directory cannot be created or the file cannot be
            written.
    """
    suffix = _LANGUAGE_SUFFIX.get(language, ".txt")

    dir_path: Optional[str] = None
    if temp_dir:
        directory = Path(temp_dir)
        directory.mkdir(parents=True, exist_ok=True)
        dir_path = str(directory)

    fd, raw_path = tempfile.mkstemp(prefix="aegis_", suffix=suffix, dir=dir_path)
    path = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(code_string)
    except Exception:
        # Best-effort cleanup if the write itself fails.
        _cleanup_temp_file(path)
        raise
    logger.debug("Wrote %s script to %s", language, path)
    return path


def _build_command(language: str, script_path: Path, config: Config) -> List[str]:
    """Build the argv list for running *script_path* with the right interpreter."""
    if language == "python":
        python_exe = config.executor.python_executable or sys.executable
        return [python_exe, "-u", str(script_path)]
    # language == "bash"
    bash_exe = config.executor.bash_executable or _DEFAULT_BASH
    return [bash_exe, str(script_path)]


def _popen_kwargs() -> dict:
    """Platform-specific :class:`subprocess.Popen` kwargs for group isolation."""
    if os.name == "nt":
        # New process group lets us send CTRL_BREAK / kill the tree via taskkill.
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags}
    # POSIX: start a new session so os.killpg can reap the whole group.
    return {"start_new_session": True}


def _in_sandbox() -> bool:
    """True when running inside an Aegis-spawned execution subprocess.

    The executor sets ``AEGIS_IN_SANDBOX=1`` in the child environment (inherited
    by any nested children). The safety layers use this to refuse privileged or
    destructive actions initiated by generated code, so a synthesized tool
    cannot self-approve its way past the human-in-the-loop gate.

    Note: this is an in-process guard rail, not a hardened sandbox. It stops
    accidental/hallucinated destruction by generated code; it does not defend
    against code that deliberately unsets the marker. For that, run Aegis itself
    inside a VM/container.
    """
    return os.environ.get("AEGIS_IN_SANDBOX") == "1"


def _build_subprocess_env(config: Config) -> dict:
    """Build a child-process environment exposing Aegis's first-party packages.

    The Aegis root (``config.base_dir``) is prepended to ``PYTHONPATH`` so a
    synthesized or reused tool can ``import tools.sys_info`` (and other
    first-party helpers) even though it executes from a temporary file outside
    the project tree. The parent environment is otherwise inherited unchanged.

    Args:
        config: The resolved Aegis configuration (used for ``base_dir``).

    Returns:
        A new environment mapping suitable for :class:`subprocess.Popen`.
    """
    env = os.environ.copy()
    root = str(config.base_dir)
    existing = env.get("PYTHONPATH", "")
    parts = [root] + ([existing] if existing else [])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    # Mark this as a sandboxed execution so the safety layer refuses to perform
    # (or self-approve) privileged system actions from within generated code.
    env["AEGIS_IN_SANDBOX"] = "1"
    return env


def _run_subprocess(
    command: List[str],
    timeout: Optional[int],
    *,
    cwd: Optional[str] = None,
    env: Optional[dict] = None,
) -> Tuple[str, str, Optional[int], bool]:
    """Spawn *command*, capture output under *timeout*, and reap the tree.

    Args:
        command: The argv list to execute.
        timeout: Wall-clock timeout in seconds, or ``None`` for no limit.

    Returns:
        A 4-tuple ``(stdout, stderr, return_code, timed_out)``. On timeout the
        return code is ``None`` and ``timed_out`` is ``True``.

    Raises:
        FileNotFoundError: If the interpreter executable does not exist.
    """
    logger.debug("Spawning subprocess: %s (timeout=%s)", command, timeout)
    proc = subprocess.Popen(  # noqa: S603 - trusted, gated, first-party invocation.
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
        **_popen_kwargs(),
    )

    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return stdout or "", stderr or "", proc.returncode, False
    except subprocess.TimeoutExpired:
        _terminate_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:  # pragma: no cover - drain best-effort.
            stdout, stderr = "", ""
        return stdout or "", stderr or "", None, True


def _terminate_process_tree(proc: "subprocess.Popen[str]") -> None:
    """Kill *proc* and every descendant it spawned, best-effort.

    Uses ``psutil`` when available for precise tree traversal; otherwise falls
    back to ``taskkill /F /T`` on Windows and ``os.killpg`` on POSIX. Never
    raises.
    """
    if proc.poll() is not None:
        return

    if PSUTIL_AVAILABLE:
        try:
            parent = psutil.Process(proc.pid)
            children = parent.children(recursive=True)
            for child in children:
                _safe_terminate(child)
            _safe_terminate(parent)

            targets = [parent, *children]
            _, alive = psutil.wait_procs(targets, timeout=3)
            for survivor in alive:
                _safe_kill(survivor)
            return
        except psutil.NoSuchProcess:
            return
        except Exception:  # pragma: no cover - fall through to native path.
            logger.debug("psutil termination failed; using native fallback.")

    _terminate_process_tree_native(proc)


def _safe_terminate(process: "psutil.Process") -> None:  # type: ignore[name-defined]
    """Send SIGTERM (graceful) to a psutil process, swallowing errors."""
    try:
        process.terminate()
    except Exception:  # pragma: no cover - process may already be gone.
        pass


def _safe_kill(process: "psutil.Process") -> None:  # type: ignore[name-defined]
    """Send SIGKILL (forceful) to a psutil process, swallowing errors."""
    try:
        process.kill()
    except Exception:  # pragma: no cover - process may already be gone.
        pass


def _terminate_process_tree_native(proc: "subprocess.Popen[str]") -> None:
    """Kill a process tree without psutil, using OS-native mechanisms."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return
        except Exception:  # pragma: no cover - fall back to a direct kill.
            logger.debug("taskkill failed; killing the process directly.")
        try:
            proc.kill()
        except Exception:  # pragma: no cover
            pass
        return

    # POSIX: kill the whole session/group started via start_new_session=True.
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        return
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except Exception:  # pragma: no cover
            pass


def _cleanup_temp_file(path: Optional[Path]) -> None:
    """Delete the temp script *path* if it exists, swallowing errors."""
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
        logger.debug("Removed temp script %s", path)
    except Exception:  # pragma: no cover - cleanup must never break the caller.
        logger.debug("Could not remove temp script %s", path, exc_info=True)


# --------------------------------------------------------------------------- #
# Smoke / demo block
# --------------------------------------------------------------------------- #
if __name__ == "__main__":  # pragma: no cover - manual demonstration only.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    # Build a fully-defaulted config without needing a config.yaml on disk.
    demo_config = Config.from_dict({}, base_dir=Path(tempfile.gettempdir()))

    print("=" * 70)
    print("1) Benign Python snippet -> should run and succeed")
    print("=" * 70)
    benign = execute_code("print('hello')", config=demo_config)
    print(f"success       : {benign.success}")
    print(f"return_code   : {benign.return_code}")
    print(f"stdout        : {benign.stdout!r}")
    print(f"stderr        : {benign.stderr!r}")
    print(f"bool(result)  : {bool(benign)}")

    print()
    print("=" * 70)
    print("2) Destructive-looking snippet + auto-deny -> gate must block it")
    print("=" * 70)
    # 'rm -rf' appears inside a comment; the keyword scanner still catches it.
    destructive_code = "# rm -rf /\nprint('this line must never execute')"
    denied = execute_code(
        destructive_code,
        config=demo_config,
        approval_fn=lambda _prompt: "n",  # auto-deny
    )
    print(f"approved         : {denied.approved}")
    print(f"success          : {denied.success}")
    print(f"return_code      : {denied.return_code}")
    print(f"matched_keywords : {denied.matched_keywords}")
    print(f"stdout           : {denied.stdout!r}")
    print(f"error_text       : {denied.error_text}")
    assert denied.approved is False, "Approval gate failed to block the code!"
    assert denied.stdout == "", "Denied code produced output — it ran!"
    print("\nApproval gate held: destructive code was NOT executed.")
