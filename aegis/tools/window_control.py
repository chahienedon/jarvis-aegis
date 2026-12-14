"""Window & tab management tool for Aegis (cross-platform, guarded).

Provides functions to list, open, close, minimize, maximize, resize, and
focus application windows. Also supports managing browser tabs.

Layered on top of :mod:`core.safety` so every state-changing action can be
gated by the operator's approval policy. Read-only functions (``list_windows``,
``get_window_info``) are never gated.

Backends: ``pygetwindow`` + ``pywinauto`` (Windows), with graceful degradation.

.. warning:: These actions drive the real desktop — use with care.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

# Optional backends -- guarded imports.
try:
    import pygetwindow as gw  # type: ignore

    PYGETWINDOW_AVAILABLE = True
except Exception:  # noqa: BLE001
    gw = None  # type: ignore
    PYGETWINDOW_AVAILABLE = False

try:
    import pywinauto  # type: ignore

    PYWINAUTO_AVAILABLE = True
except Exception:  # noqa: BLE001
    pywinauto = None  # type: ignore
    PYWINAUTO_AVAILABLE = False

try:
    import pyautogui  # type: ignore

    PYAUTOGUI_AVAILABLE = True
except Exception:  # noqa: BLE001
    pyautogui = None  # type: ignore
    PYAUTOGUI_AVAILABLE = False

# Safety layer -- defensive import.
try:
    from core.safety import (
        ApprovalFn,
        GuardResult,
        RiskLevel,
        confirm_action,
    )

    SAFETY_AVAILABLE = True
except Exception:  # pragma: no cover
    SAFETY_AVAILABLE = False
    ApprovalFn = Any  # type: ignore

logger = logging.getLogger("aegis.window_control")


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _require_security(security: Any = None) -> Any:
    if not SAFETY_AVAILABLE:
        raise RuntimeError(
            "window_control requires the Aegis safety layer (core.safety) to gate "
            "state-changing actions. Run from within the Aegis package."
        )
    if security is not None:
        return security
    from core.config import Config

    return Config.load().security


def _ok(**kw: Any) -> Dict[str, Any]:
    return {"denied": False, "ok": True, "error": None, **kw}


def _denied(reason: str) -> Dict[str, Any]:
    return {"denied": True, "ok": False, "error": reason}


def _fail(error: str, **kw: Any) -> Dict[str, Any]:
    return {"denied": False, "ok": False, "error": error, **kw}


# --------------------------------------------------------------------------- #
# Read-only functions
# --------------------------------------------------------------------------- #
def is_available() -> bool:
    """Return True if at least one window-management backend is available."""
    return PYGETWINDOW_AVAILABLE or PYWINAUTO_AVAILABLE


def list_windows() -> List[Dict[str, str]]:
    """Return a list of visible top-level windows with title and handle.

    Returns:
        List of dicts with keys ``title``, ``left``, ``top``, ``width``,
        ``height``.

    Raises:
        RuntimeError: If no backend is available.
    """
    if not PYGETWINDOW_AVAILABLE:
        raise RuntimeError(
            "pygetwindow is required for window listing. "
            "Install it with `pip install pygetwindow`."
        )
    windows = []
    for w in gw.getAllWindows():
        if not w.visible or not w.title.strip():
            continue
        windows.append(
            {
                "title": w.title,
                "left": w.left,
                "top": w.top,
                "width": w.width,
                "height": w.height,
            }
        )
    return windows


def get_window_info(title: str) -> Optional[Dict[str, Any]]:
    """Get detailed info about a window matching *title* (substring match).

    Returns:
        Dict with window properties, or None if not found.
    """
    windows = list_windows()
    title_lower = title.lower()
    for w in windows:
        if title_lower in w["title"].lower():
            return w
    return None


# --------------------------------------------------------------------------- #
# Gated (state-changing) functions
# --------------------------------------------------------------------------- #
def open_application(
    command: str,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Open an application or command.

    Args:
        command: The executable or command to run (e.g. ``notepad``, ``chrome``).
        security: Security config override.
        approval_fn: Approval callback.

    Returns:
        Result dict with ``pid`` on success.
    """
    security = _require_security(security)
    decision = confirm_action(
        f"Open application: {command}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"command={command}",
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        import subprocess

        proc = subprocess.Popen(
            command,
            shell=True,
            creationflags=0x00000008 if __import__("sys").platform == "win32" else 0,
        )
        logger.info("Opened application '%s' (pid=%s)", command, proc.pid)
        return _ok(pid=proc.pid, command=command)
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to open '%s': %s", command, exc)
        return _fail(str(exc), command=command)


def close_window(
    title: str,
    *,
    force: bool = False,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Close a window by title (substring match).

    Args:
        title: Window title substring to match.
        force: If True, kill the process instead of sending close signal.
        security: Security config override.
        approval_fn: Approval callback.

    Returns:
        Result dict.
    """
    security = _require_security(security)
    risk = RiskLevel.DESTRUCTIVE if force else RiskLevel.ELEVATED
    decision = confirm_action(
        f"{'Force close' if force else 'Close'} window: {title}",
        level=risk,
        security=security,
        approval_fn=approval_fn,
        details=f"title={title}, force={force}",
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        if not PYGETWINDOW_AVAILABLE:
            raise RuntimeError("pygetwindow required for window management.")

        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")

        w = windows[0]
        if force:
            if PYWINAUTO_AVAILABLE:
                app = pywinauto.Application().connect(handle=w._hWnd)
                app.kill()
            else:
                w.close()
        else:
            w.close()

        logger.info("Closed window '%s' (title=%s)", w.title, title)
        return _ok(title=w.title, title_search=title)
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to close window '%s': %s", title, exc)
        return _fail(str(exc), title_search=title)


def minimize_window(
    title: str,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Minimize a window by title."""
    security = _require_security(security)
    decision = confirm_action(
        f"Minimize window: {title}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        windows[0].minimize()
        logger.info("Minimized window '%s'", windows[0].title)
        return _ok(title=windows[0].title)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def maximize_window(
    title: str,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Maximize a window by title."""
    security = _require_security(security)
    decision = confirm_action(
        f"Maximize window: {title}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        windows[0].maximize()
        logger.info("Maximized window '%s'", windows[0].title)
        return _ok(title=windows[0].title)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def restore_window(
    title: str,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Restore a minimized window by title."""
    security = _require_security(security)
    decision = confirm_action(
        f"Restore window: {title}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        windows[0].restore()
        logger.info("Restored window '%s'", windows[0].title)
        return _ok(title=windows[0].title)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def focus_window(
    title: str,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Bring a window to the foreground by title."""
    security = _require_security(security)
    decision = confirm_action(
        f"Focus window: {title}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        w = windows[0]
        if not w.isActive:
            w.activate()
        logger.info("Focused window '%s'", w.title)
        return _ok(title=w.title)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def resize_window(
    title: str,
    width: int,
    height: int,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Resize a window to the specified dimensions."""
    security = _require_security(security)
    decision = confirm_action(
        f"Resize window '{title}' to {width}x{height}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"width={width}, height={height}",
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        w = windows[0]
        w.resizeTo(width, height)
        logger.info("Resized window '%s' to %dx%d", w.title, width, height)
        return _ok(title=w.title, width=width, height=height)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def move_window(
    title: str,
    x: int,
    y: int,
    *,
    security: Any = None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Move a window to the specified screen position."""
    security = _require_security(security)
    decision = confirm_action(
        f"Move window '{title}' to ({x}, {y})",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"x={x}, y={y}",
    )
    if not decision.allowed:
        return _denied(decision.reason)

    try:
        windows = gw.getWindowsWithTitle(title)
        if not windows:
            return _fail(f"No window found matching '{title}'")
        w = windows[0]
        w.moveTo(x, y)
        logger.info("Moved window '%s' to (%d, %d)", w.title, x, y)
        return _ok(title=w.title, x=x, y=y)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


def take_screenshot(
    region: Optional[Tuple[int, int, int, int]] = None,
) -> Dict[str, Any]:
    """Take a screenshot of the full screen or a specific region.

    Args:
        region: Optional (x, y, width, height) tuple. None = full screen.

    Returns:
        Dict with ``path`` to the saved screenshot.
    """
    if not PYAUTOGUI_AVAILABLE:
        raise RuntimeError(
            "pyautogui is required for screenshots. "
            "Install it with `pip install pyautogui`."
        )
    try:
        from pathlib import Path
        import time

        screenshot_dir = Path(__import__("os").getcwd()) / "memory" / "screenshots"
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        filename = f"screenshot_{int(time.time())}.png"
        filepath = screenshot_dir / filename

        img = pyautogui.screenshot(region=region)
        img.save(str(filepath))
        logger.info("Screenshot saved to %s", filepath)
        return _ok(path=str(filepath), region=region)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))


# --------------------------------------------------------------------------- #
# CLI demo
# --------------------------------------------------------------------------- #
def main() -> None:
    """Print a list of visible windows (read-only demo)."""
    if not is_available():
        print("No window management backend available.")
        return
    try:
        windows = list_windows()
        print(f"Found {len(windows)} visible windows:\n")
        for w in windows[:20]:
            print(f"  {w['title'][:60]:<60}  {w['width']}x{w['height']}")
    except Exception as exc:
        print(f"Error: {exc}")


if __name__ == "__main__":
    main()
