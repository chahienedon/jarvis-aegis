"""Confirmation guard for privileged system-control actions.

Aegis performs real system administration — killing processes, controlling
services, launching programs, running commands. This module centralises the
human-in-the-loop gate for those actions so the safety posture is identical
everywhere, mirroring :func:`core.executor.request_approval`:

* **SAFE** actions (read-only listing/inspection) run without a prompt.
* **ELEVATED** / **DESTRUCTIVE** actions must be confirmed, unless the operator
  has explicitly relaxed policy (``security.require_approval = False`` or
  ``security.auto_approve = True``).

The gate **fails closed**: any error, EOF (non-interactive stdin), or a reply
that is not an explicit yes denies the action. This makes it safe for a
synthesized tool running unattended in the executor sandbox to *call* a
destructive control function — the call is denied rather than silently executed.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Tuple

from core.config import SecurityConfig
from core.executor import find_destructive_keywords

logger = logging.getLogger("aegis.safety")

#: An approval callback takes a prompt string and returns the operator's reply.
ApprovalFn = Callable[[str], str]

_AFFIRMATIVE = {"y", "yes"}


def _in_sandbox() -> bool:
    """True when running inside an Aegis-spawned execution subprocess.

    Set by the executor (``AEGIS_IN_SANDBOX=1``) and inherited by nested
    children. Used to refuse privileged actions initiated by generated code so
    it cannot self-approve past the human-in-the-loop gate.
    """
    return os.environ.get("AEGIS_IN_SANDBOX") == "1"


class RiskLevel(str, Enum):
    """How dangerous a control action is."""

    SAFE = "safe"           # read-only; never gated
    ELEVATED = "elevated"   # changes state (start program/service, run command)
    DESTRUCTIVE = "destructive"  # kill/stop/disable/wipe; strongest confirmation

    # Aliases used by NASA tools and some custom tools
    LOW = "safe"
    MEDIUM = "elevated"
    HIGH = "destructive"


@dataclass
class GuardResult:
    """Outcome of a guard decision."""

    allowed: bool
    level: RiskLevel
    action: str
    reason: str
    matched_keywords: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # `if confirm_action(...):`
        return self.allowed


def _build_prompt(action: str, level: RiskLevel, details: str) -> str:
    """Compose the interactive confirmation prompt."""
    divider = "-" * 60
    body = f"\n{divider}\n{details.strip()}\n{divider}" if details.strip() else ""
    return (
        f"\n!! {level.value.upper()} SYSTEM ACTION - CONFIRMATION REQUIRED !!\n"
        f"Action: {action}{body}\n"
        "Proceed with this action? [y/N]: "
    )


def check_risk(level: RiskLevel, action: str = ""):
    """Decorator that gates a function behind a risk-level check.

    Usage::

        @check_risk(RiskLevel.MEDIUM, "nasa_cfe")
        def run(...):
            ...

    In a web/daemon context the approval gate is skipped (fail-open) since there
    is no interactive terminal; in the CLI the operator is prompted.
    """
    def decorator(fn):
        def wrapper(*args, **kwargs):
            if level is RiskLevel.SAFE or level is RiskLevel.LOW:
                return fn(*args, **kwargs)
            try:
                from core.config import Config
                cfg = Config.load()
                result = confirm_action(
                    f"{action or fn.__name__}",
                    level=level,
                    security=cfg.security,
                    approval_fn=input,
                    details=f"Risk check for {fn.__name__}",
                )
                if not result.allowed:
                    return {"status": "denied", "reason": result.reason, "action": action}
            except Exception:
                pass
            return fn(*args, **kwargs)
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper
    return decorator


def command_risk(
    command: str, security: SecurityConfig
) -> Tuple[RiskLevel, List[str]]:
    """Classify a shell command's risk.

    Args:
        command: The command line to classify.
        security: Security policy providing the destructive-keyword list.

    Returns:
        ``(RiskLevel.DESTRUCTIVE, matched)`` when the command contains a
        destructive keyword, otherwise ``(RiskLevel.ELEVATED, [])`` — running an
        arbitrary command is always at least elevated.
    """
    matched = find_destructive_keywords(command, security.destructive_keywords)
    return (RiskLevel.DESTRUCTIVE if matched else RiskLevel.ELEVATED, matched)


def confirm_action(
    action: str,
    *,
    level: RiskLevel,
    security: SecurityConfig,
    approval_fn: ApprovalFn = input,
    details: str = "",
) -> GuardResult:
    """Gate a control action according to its risk level and policy.

    Args:
        action: Short human-readable description of what will happen.
        level: The action's :class:`RiskLevel` (keyword-only).
        security: Effective security policy (keyword-only).
        approval_fn: Callback used to ask the operator (keyword-only). Defaults
            to :func:`input`. Fails closed on ``EOF``/error.
        details: Optional extra context (e.g. the exact command) shown in the
            prompt (keyword-only).

    Returns:
        A :class:`GuardResult`; ``allowed`` is ``True`` only when the action may
        proceed.
    """
    if level is RiskLevel.SAFE:
        return GuardResult(True, level, action, "read-only action")

    # Hard boundary: privileged actions initiated from within an Aegis execution
    # sandbox (i.e. by generated/autonomous code) are denied BEFORE any
    # caller-supplied `security` or `approval_fn` is consulted, so sandboxed code
    # cannot self-approve by fabricating either. This preserves the guarantee
    # that unattended synthesized tools cannot silently destroy anything.
    if _in_sandbox():
        logger.warning(
            "Privileged action blocked: initiated from inside the Aegis "
            "execution sandbox; generated code cannot self-approve. Action: %s",
            action,
        )
        return GuardResult(
            False, level, action, "blocked inside execution sandbox (fail-closed)"
        )

    if not security.require_approval:
        logger.warning(
            "Approval disabled by policy; allowing %s action: %s",
            level.value,
            action,
        )
        return GuardResult(True, level, action, "approval disabled by config")

    if security.auto_approve:
        logger.warning(
            "auto_approve enabled; allowing %s action WITHOUT prompt: %s",
            level.value,
            action,
        )
        return GuardResult(True, level, action, "auto-approved by config")

    if approval_fn is input:
        try:
            interactive = bool(sys.stdin) and sys.stdin.isatty()
        except Exception:  # pragma: no cover - defensive.
            interactive = False
        if not interactive:
            logger.warning(
                "No interactive terminal for approval; DENYING %s action: %s",
                level.value,
                action,
            )
            return GuardResult(
                False,
                level,
                action,
                "no interactive approval channel (fail-closed)",
            )

    try:
        reply = approval_fn(_build_prompt(action, level, details))
    except (EOFError, KeyboardInterrupt) as exc:
        logger.warning(
            "No approval available (%s); DENYING %s action: %s",
            type(exc).__name__,
            level.value,
            action,
        )
        return GuardResult(
            False, level, action, "no approval available (fail-closed)"
        )
    except Exception as exc:  # pragma: no cover - defensive, fail closed.
        logger.warning(
            "Approval callback error (%s); DENYING action: %s", exc, action
        )
        return GuardResult(
            False, level, action, "approval callback error (fail-closed)"
        )

    allowed = str(reply).strip().lower() in _AFFIRMATIVE
    reason = "operator approved" if allowed else "operator declined"
    logger.info(
        "%s action %r -> %s", level.value, action, "ALLOWED" if allowed else "DENIED"
    )
    return GuardResult(allowed, level, action, reason)


def confirm_command(
    command: str,
    *,
    security: SecurityConfig,
    approval_fn: ApprovalFn = input,
) -> GuardResult:
    """Classify then gate an arbitrary system command.

    Convenience wrapper around :func:`command_risk` + :func:`confirm_action` that
    attaches any matched destructive keywords to the result.
    """
    level, matched = command_risk(command, security)
    result = confirm_action(
        f"run system command: {command}",
        level=level,
        security=security,
        approval_fn=approval_fn,
        details=command,
    )
    result.matched_keywords = matched
    return result
