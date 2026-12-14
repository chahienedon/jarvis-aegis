"""Mouse & keyboard control tool for Aegis (cross-platform, guarded).

This built-in tool gives Aegis real control over the machine's **physical input
devices**: it moves the mouse, clicks, drags, scrolls, types text, presses keys,
fires key combinations, and captures the screen. Every one of these actions
drives the **REAL desktop** the operator is sitting at — a stray click or an
errant hotkey affects whatever window currently has focus. Treat it accordingly.

Like :mod:`aegis.tools.sys_control`, it is layered on top of :mod:`core.safety`:

* **Read-only** functions (``is_available``, ``mouse_position``, ``screen_size``)
  run freely — they only inspect state.
* **State-changing** functions (``move_mouse``, ``click``, ``double_click``,
  ``right_click``, ``drag``, ``scroll``, ``type_text``, ``press_key``,
  ``hotkey``, ``screenshot``) are gated by a confirmation guard and **fail
  closed** when no approval is available. A synthesized tool running unattended
  in the executor sandbox therefore cannot silently seize the mouse/keyboard —
  the action is denied unless a human (or explicit policy) approves it.

Input injection is performed with ``pyautogui`` when available; the module still
imports cleanly when it is absent, and the gated functions then return a plain
error dict (``ok=False``) instead of crashing. ``pyautogui.FAILSAFE`` is left
enabled, so slamming the mouse into a screen corner aborts an in-flight action.
Every function returns a plain ``dict``/tuple so results are easy to print or
feed back to the model.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

try:  # Optional: the actual input-injection backend.
    import pyautogui  # type: ignore

    # A corner-of-screen escape hatch: yanking the mouse to (0, 0) raises
    # FailSafeException and aborts whatever automated action is in progress.
    pyautogui.FAILSAFE = True
    PYAUTOGUI_AVAILABLE = True
except Exception:  # pragma: no cover - environment dependent (import or display).
    pyautogui = None  # type: ignore
    PYAUTOGUI_AVAILABLE = False

# Aegis safety layer. Imported lazily-safely: if the package layout is not on the
# path (e.g. the file is opened in isolation), the guarded functions raise a
# clear error instead of silently running unguarded.
try:
    from core.safety import (
        ApprovalFn,
        GuardResult,
        RiskLevel,
        confirm_action,
    )

    SAFETY_AVAILABLE = True
except Exception:  # pragma: no cover - only when core.* is not importable.
    SAFETY_AVAILABLE = False
    ApprovalFn = Any  # type: ignore

logger = logging.getLogger("aegis.input_control")

#: Returned inside a result dict when ``pyautogui`` is not installed. Gated
#: functions stay dict-returning (they never raise for a missing backend) so the
#: caller always gets a structured result.
_PYAUTOGUI_MISSING = "pyautogui not installed; pip install pyautogui"

#: Raised by the read-only tuple-returning helpers, which cannot return a dict.
_PYAUTOGUI_HINT = (
    "pyautogui is required for input control; install it with "
    "`pip install pyautogui`."
)

_VALID_BUTTONS = {"left", "right", "middle"}


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _require_security(security):
    """Resolve an effective SecurityConfig, loading config.yaml when omitted.

    Args:
        security: An explicit ``SecurityConfig`` or ``None`` to load the default.

    Returns:
        The effective ``SecurityConfig``.

    Raises:
        RuntimeError: If :mod:`core.safety` could not be imported, so gated
            input actions cannot be run unguarded.
    """
    if not SAFETY_AVAILABLE:
        raise RuntimeError(
            "core.safety is unavailable; run input-control functions from "
            "within the Aegis package so state-changing actions can be gated."
        )
    if security is not None:
        return security
    from core.config import Config

    return Config.load().security


def _gate(
    action: str,
    level: "RiskLevel",
    security,
    approval_fn: "ApprovalFn",
    details: str = "",
) -> "GuardResult":
    """Resolve security and run the central confirmation gate.

    Args:
        action: Short human-readable description of what will happen.
        level: The action's :class:`~core.safety.RiskLevel`.
        security: Effective security policy (or ``None`` to load config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).
        details: Optional extra context shown in the confirmation prompt.

    Returns:
        The :class:`~core.safety.GuardResult`; ``allowed`` is ``True`` only when
        the action may proceed.
    """
    security = _require_security(security)
    return confirm_action(
        action,
        level=level,
        security=security,
        approval_fn=approval_fn,
        details=details,
    )


def _missing() -> Dict[str, Any]:
    """Standard result for an approved action with no backend installed."""
    return {"denied": False, "ok": False, "error": _PYAUTOGUI_MISSING}


def _denied(decision: "GuardResult") -> Dict[str, Any]:
    """Standard denial result for a gate that refused the action."""
    logger.warning("input action denied: %s (%s)", decision.action, decision.reason)
    return {"denied": True, "ok": False, "error": decision.reason}


# --------------------------------------------------------------------------- #
# Read-only (SAFE — never gated)
# --------------------------------------------------------------------------- #
def is_available() -> bool:
    """Return whether the ``pyautogui`` input backend is importable (read-only)."""
    return PYAUTOGUI_AVAILABLE


def mouse_position() -> Tuple[int, int]:
    """Return the current mouse cursor position as ``(x, y)`` (read-only).

    Returns:
        The cursor's ``(x, y)`` pixel coordinates.

    Raises:
        RuntimeError: If ``pyautogui`` is not installed.
    """
    if not PYAUTOGUI_AVAILABLE:
        raise RuntimeError(_PYAUTOGUI_HINT)
    pos = pyautogui.position()
    return (int(pos[0]), int(pos[1]))


def screen_size() -> Tuple[int, int]:
    """Return the primary screen size as ``(width, height)`` (read-only).

    Returns:
        The screen's ``(width, height)`` in pixels.

    Raises:
        RuntimeError: If ``pyautogui`` is not installed.
    """
    if not PYAUTOGUI_AVAILABLE:
        raise RuntimeError(_PYAUTOGUI_HINT)
    size = pyautogui.size()
    return (int(size[0]), int(size[1]))


# --------------------------------------------------------------------------- #
# Gated: mouse control (ELEVATED)
# --------------------------------------------------------------------------- #
def move_mouse(
    x: int,
    y: int,
    duration: float = 0.1,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Move the mouse cursor to ``(x, y)`` (ELEVATED — confirmation required).

    Args:
        x: Target x coordinate in pixels.
        y: Target y coordinate in pixels.
        duration: Seconds to spend gliding to the target (``0`` = instant).
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the target ``x``/``y`` (or ``error``).
    """
    decision = _gate(
        f"move mouse to ({x}, {y})",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"duration={duration}s",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.moveTo(x, y, duration=max(0.0, duration))
        logger.info("move_mouse -> (%s, %s)", x, y)
        return {"denied": False, "ok": True, "x": int(x), "y": int(y)}
    except Exception as exc:  # noqa: BLE001 - surface backend failure as data.
        logger.error("move_mouse failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
    clicks: int = 1,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Click the mouse (ELEVATED — confirmation required).

    Args:
        x: X coordinate to click at, or ``None`` to click at the current spot.
        y: Y coordinate to click at, or ``None`` to click at the current spot.
        button: ``"left"``, ``"right"`` or ``"middle"``.
        clicks: Number of clicks to perform.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the click parameters (or ``error``).
    """
    button = (button or "left").strip().lower()
    if button not in _VALID_BUTTONS:
        return {
            "denied": False,
            "ok": False,
            "error": f"invalid button; expected one of {sorted(_VALID_BUTTONS)}",
        }
    clicks = max(1, int(clicks))
    where = f"({x}, {y})" if x is not None and y is not None else "current position"
    decision = _gate(
        f"{button}-click x{clicks} at {where}",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"button={button} clicks={clicks} x={x} y={y}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.click(x=x, y=y, clicks=clicks, button=button)
        logger.info("click button=%s clicks=%s at %s", button, clicks, where)
        return {
            "denied": False,
            "ok": True,
            "button": button,
            "clicks": clicks,
            "x": x,
            "y": y,
        }
    except Exception as exc:  # noqa: BLE001
        logger.error("click failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def double_click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Double-click the left mouse button (ELEVATED — confirmation required).

    Args:
        x: X coordinate, or ``None`` for the current cursor position.
        y: Y coordinate, or ``None`` for the current cursor position.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the position (or ``error``).
    """
    where = f"({x}, {y})" if x is not None and y is not None else "current position"
    decision = _gate(
        f"double-click at {where}",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"x={x} y={y}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.doubleClick(x=x, y=y)
        logger.info("double_click at %s", where)
        return {"denied": False, "ok": True, "x": x, "y": y}
    except Exception as exc:  # noqa: BLE001
        logger.error("double_click failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def right_click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Right-click the mouse (ELEVATED — confirmation required).

    Args:
        x: X coordinate, or ``None`` for the current cursor position.
        y: Y coordinate, or ``None`` for the current cursor position.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the position (or ``error``).
    """
    where = f"({x}, {y})" if x is not None and y is not None else "current position"
    decision = _gate(
        f"right-click at {where}",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"x={x} y={y}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.rightClick(x=x, y=y)
        logger.info("right_click at %s", where)
        return {"denied": False, "ok": True, "x": x, "y": y}
    except Exception as exc:  # noqa: BLE001
        logger.error("right_click failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    duration: float = 0.2,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Drag the mouse from ``(x1, y1)`` to ``(x2, y2)`` (ELEVATED — gated).

    Args:
        x1: Start x coordinate.
        y1: Start y coordinate.
        x2: End x coordinate.
        y2: End y coordinate.
        duration: Seconds to spend on the drag stroke.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the start/end coordinates (or
        ``error``).
    """
    decision = _gate(
        f"drag mouse from ({x1}, {y1}) to ({x2}, {y2})",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"duration={duration}s",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.moveTo(x1, y1)
        pyautogui.dragTo(x2, y2, duration=max(0.0, duration), button="left")
        logger.info("drag (%s, %s) -> (%s, %s)", x1, y1, x2, y2)
        return {
            "denied": False,
            "ok": True,
            "from": [int(x1), int(y1)],
            "to": [int(x2), int(y2)],
        }
    except Exception as exc:  # noqa: BLE001
        logger.error("drag failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def scroll(
    amount: int,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Scroll the mouse wheel (ELEVATED — confirmation required).

    Args:
        amount: Scroll "clicks"; positive scrolls up, negative scrolls down.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and ``amount`` (or ``error``).
    """
    amount = int(amount)
    direction = "up" if amount >= 0 else "down"
    decision = _gate(
        f"scroll {direction} ({amount})",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"amount={amount}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.scroll(amount)
        logger.info("scroll %s", amount)
        return {"denied": False, "ok": True, "amount": amount}
    except Exception as exc:  # noqa: BLE001
        logger.error("scroll failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


# --------------------------------------------------------------------------- #
# Gated: keyboard control
# --------------------------------------------------------------------------- #
def type_text(
    text: str,
    interval: float = 0.02,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Type a string of text into the focused window (ELEVATED — gated).

    Args:
        text: The literal text to type.
        interval: Seconds between individual keystrokes.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and ``chars`` typed (or ``error``).
    """
    text = "" if text is None else str(text)
    preview = text if len(text) <= 60 else text[:57] + "..."
    decision = _gate(
        f"type {len(text)} character(s) into the focused window",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"text={preview!r} interval={interval}s",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.write(text, interval=max(0.0, interval))
        logger.info("type_text wrote %s char(s)", len(text))
        return {"denied": False, "ok": True, "chars": len(text)}
    except Exception as exc:  # noqa: BLE001
        logger.error("type_text failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def press_key(
    key: str,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Press (and release) a single key (ELEVATED — confirmation required).

    Args:
        key: A ``pyautogui`` key name, e.g. ``"enter"``, ``"esc"``, ``"tab"``,
            ``"f5"`` or a single character.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the ``key`` pressed (or ``error``).
    """
    key = (key or "").strip()
    if not key:
        return {"denied": False, "ok": False, "error": "no key specified"}
    decision = _gate(
        f"press key '{key}'",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"key={key}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.press(key)
        logger.info("press_key %s", key)
        return {"denied": False, "ok": True, "key": key}
    except Exception as exc:  # noqa: BLE001
        logger.error("press_key failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


def hotkey(
    *keys: str,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Press a key combination such as Ctrl+Alt+Del (DESTRUCTIVE — gated).

    Key combinations are treated as DESTRUCTIVE because a single combo can log
    the user out, close an app without saving, or quit the session.

    Args:
        *keys: The keys to hold together, e.g. ``"ctrl", "s"`` or
            ``"ctrl", "alt", "delete"``.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok`` and the ``keys`` combo (or ``error``).
    """
    combo = [str(k).strip() for k in keys if str(k).strip()]
    if not combo:
        return {"denied": False, "ok": False, "error": "no keys specified"}
    decision = _gate(
        f"press hotkey combination: {'+'.join(combo)}",
        RiskLevel.DESTRUCTIVE,
        security,
        approval_fn,
        details=f"keys={combo}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        pyautogui.hotkey(*combo)
        logger.info("hotkey %s", "+".join(combo))
        return {"denied": False, "ok": True, "keys": combo}
    except Exception as exc:  # noqa: BLE001
        logger.error("hotkey failed: %s", exc)
        return {"denied": False, "ok": False, "error": str(exc)}


# --------------------------------------------------------------------------- #
# Gated: screen capture (ELEVATED — captures whatever is on screen)
# --------------------------------------------------------------------------- #
def screenshot(
    path: Optional[str] = None,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Capture the screen (ELEVATED — a screenshot can expose private content).

    Args:
        path: Where to save the PNG. If ``None`` the image is captured but not
            written to disk (only its dimensions are returned).
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``width``/``height``, ``saved`` and the
        resolved ``path`` (or ``error``). Requires Pillow for the actual
        capture; a missing image backend is reported via ``ok=False``.
    """
    target = str(path) if path else None
    decision = _gate(
        "capture a screenshot of the desktop",
        RiskLevel.ELEVATED,
        security,
        approval_fn,
        details=f"path={target or '<in-memory only>'}",
    )
    if not decision.allowed:
        return _denied(decision)
    if not PYAUTOGUI_AVAILABLE:
        return _missing()
    try:
        image = pyautogui.screenshot()
        width, height = int(image.width), int(image.height)
        saved = False
        if target:
            from pathlib import Path

            out = Path(target)
            if out.parent and not out.parent.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
            image.save(str(out))
            target = str(out)
            saved = True
        logger.info("screenshot %sx%s saved=%s", width, height, saved)
        return {
            "denied": False,
            "ok": True,
            "width": width,
            "height": height,
            "saved": saved,
            "path": target,
        }
    except Exception as exc:  # noqa: BLE001 - Pillow missing / capture failure.
        logger.error("screenshot failed: %s", exc)
        return {
            "denied": False,
            "ok": False,
            "error": f"{exc} (screen capture needs Pillow: pip install Pillow)",
        }


def main() -> None:
    """Print a short read-only demo (availability + cursor/screen geometry)."""
    print(f"pyautogui available: {PYAUTOGUI_AVAILABLE}")
    if PYAUTOGUI_AVAILABLE:
        try:
            print(f"screen size:     {screen_size()}")
            print(f"mouse position:  {mouse_position()}")
        except Exception as exc:  # pragma: no cover - headless/no display.
            print(f"(read-only query failed: {exc})")
    else:
        print("Install it with `pip install pyautogui` to enable input control.")


if __name__ == "__main__":
    main()
