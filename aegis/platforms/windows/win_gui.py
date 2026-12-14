"""Safe, thin wrappers over Windows GUI-automation backends for Aegis.

This module exposes a small, deliberately conservative surface for driving the
**live** Windows desktop: taking screenshots, moving the mouse, clicking,
typing, sending keystrokes, enumerating top-level windows and focusing a window
by title.  It is a thin adapter over three optional third-party libraries:

* `pyautogui <https://pyautogui.readthedocs.io/>`_ — mouse/keyboard/screenshot.
* `pygetwindow <https://pypi.org/project/PyGetWindow/>`_ — window enumeration
  and activation.
* `pywinauto <https://pywinauto.readthedocs.io/>`_ — used only as a fallback for
  window focusing when pygetwindow's activation misbehaves.

.. warning::

   **GUI automation performs real input on the live desktop.**  Calling these
   functions moves the actual mouse pointer, presses real keys and can activate
   or interact with whatever window is on screen.  Never run automation against
   an untrusted or unattended machine, and be aware that keystrokes may be
   delivered to whichever window happens to have focus.

Safety notes:

* Every optional backend import is guarded; the module imports cleanly even when
  none of the libraries are installed.  Check :data:`GUI_AVAILABLE` (or call
  :func:`is_available`) before use, and each public function raises a clear
  :class:`RuntimeError` with install guidance when its backend is missing.
* ``pyautogui``'s **fail-safe is left ON**: slamming the mouse into a screen
  corner raises ``pyautogui.FailSafeException`` and aborts the current action,
  giving a human an emergency stop.
"""

from __future__ import annotations

import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

_LOGGER = logging.getLogger("aegis.windows.gui")

# --------------------------------------------------------------------------- #
# Optional backend imports — guarded so the module always imports.
# --------------------------------------------------------------------------- #
try:  # Mouse, keyboard and screenshot primitives.
    import pyautogui  # type: ignore

    # Keep the emergency fail-safe enabled (mouse to a corner aborts).
    pyautogui.FAILSAFE = True
    PYAUTOGUI_AVAILABLE = True
except Exception:  # noqa: BLE001 - any import/display error must degrade, not crash.
    pyautogui = None  # type: ignore[assignment]
    PYAUTOGUI_AVAILABLE = False

try:  # Window enumeration / activation.
    import pygetwindow  # type: ignore

    PYGETWINDOW_AVAILABLE = True
except Exception:  # noqa: BLE001
    pygetwindow = None  # type: ignore[assignment]
    PYGETWINDOW_AVAILABLE = False

try:  # Fallback window control on Windows.
    from pywinauto import Application  # type: ignore

    PYWINAUTO_AVAILABLE = True
except Exception:  # noqa: BLE001
    Application = None  # type: ignore[assignment]
    PYWINAUTO_AVAILABLE = False


#: True when the core input/screenshot backend (``pyautogui``) is importable.
GUI_AVAILABLE: bool = PYAUTOGUI_AVAILABLE


# Install-guidance strings surfaced through raised errors.
_PYAUTOGUI_HINT = (
    "pyautogui is not available. Install the Windows GUI extras with "
    "`pip install pyautogui pillow` (Pillow is required for screenshots)."
)
_PYGETWINDOW_HINT = (
    "pygetwindow is not available. Install it with `pip install pygetwindow`."
)


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _require_pyautogui() -> None:
    """Ensure the pyautogui backend is importable.

    Raises:
        RuntimeError: If ``pyautogui`` could not be imported, including install
            guidance.
    """
    if not PYAUTOGUI_AVAILABLE or pyautogui is None:
        raise RuntimeError(_PYAUTOGUI_HINT)


def _require_pygetwindow() -> None:
    """Ensure the pygetwindow backend is importable.

    Raises:
        RuntimeError: If ``pygetwindow`` could not be imported, including install
            guidance.
    """
    if not PYGETWINDOW_AVAILABLE or pygetwindow is None:
        raise RuntimeError(_PYGETWINDOW_HINT)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def is_available() -> bool:
    """Report whether GUI automation is usable in this environment.

    Returns:
        ``True`` when the core ``pyautogui`` backend imported successfully,
        otherwise ``False``. Window-only helpers additionally require
        ``pygetwindow`` (see :data:`PYGETWINDOW_AVAILABLE`).
    """
    return GUI_AVAILABLE


def take_screenshot(path: Optional[str] = None) -> str:
    """Capture the current screen to an image file.

    Args:
        path: Destination file path. When ``None``, a timestamped PNG is written
            to the system temporary directory. Parent directories are created as
            needed.

    Returns:
        The absolute path to the saved screenshot as a string.

    Raises:
        RuntimeError: If ``pyautogui`` (and its Pillow dependency) is unavailable
            or the capture fails.
    """
    _require_pyautogui()

    if path is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        target = Path(tempfile.gettempdir()) / f"aegis_screenshot_{stamp}.png"
    else:
        target = Path(path)

    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        # pyautogui.screenshot needs Pillow; surface a clear error if missing.
        image = pyautogui.screenshot()  # type: ignore[union-attr]
        image.save(str(target))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"Failed to capture screenshot to {target}: {exc}. "
            "Ensure Pillow is installed (`pip install pillow`)."
        ) from exc

    _LOGGER.info("Saved screenshot to %s", target)
    return str(target.resolve())


def move_mouse(x: int, y: int, duration: float = 0.0) -> None:
    """Move the mouse pointer to an absolute screen coordinate.

    Args:
        x: Target X coordinate in pixels from the left edge of the primary
            display.
        y: Target Y coordinate in pixels from the top edge of the primary
            display.
        duration: Seconds spent gliding to the target (``0.0`` jumps instantly).

    Raises:
        RuntimeError: If ``pyautogui`` is unavailable or the move fails.
    """
    _require_pyautogui()
    try:
        pyautogui.moveTo(x, y, duration=duration)  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to move mouse to ({x}, {y}): {exc}") from exc
    _LOGGER.debug("Moved mouse to (%s, %s) over %.3fs", x, y, duration)


def click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
) -> None:
    """Click a mouse button, optionally moving to a coordinate first.

    Args:
        x: Target X coordinate. When ``None`` the click occurs at the current
            pointer position.
        y: Target Y coordinate. When ``None`` the click occurs at the current
            pointer position.
        button: Which button to click: ``"left"``, ``"middle"`` or ``"right"``.

    Raises:
        RuntimeError: If ``pyautogui`` is unavailable or the click fails.
        ValueError: If *button* is not a recognised button name.
    """
    _require_pyautogui()

    button = button.lower()
    if button not in ("left", "middle", "right"):
        raise ValueError(
            f"Unknown mouse button {button!r}; expected 'left', 'middle' or 'right'."
        )

    try:
        if x is not None and y is not None:
            pyautogui.click(x=x, y=y, button=button)  # type: ignore[union-attr]
        else:
            pyautogui.click(button=button)  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to {button}-click: {exc}") from exc
    _LOGGER.debug("Clicked %s button at (%s, %s)", button, x, y)


def type_text(text: str, interval: float = 0.02) -> None:
    """Type a string as individual keystrokes into the focused window.

    Args:
        text: The literal text to type.
        interval: Seconds to wait between each keystroke (helps flaky targets
            keep up).

    Raises:
        RuntimeError: If ``pyautogui`` is unavailable or typing fails.
    """
    _require_pyautogui()
    try:
        pyautogui.write(text, interval=interval)  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to type text: {exc}") from exc
    _LOGGER.debug("Typed %d characters", len(text))


def press_key(key: str) -> None:
    """Press and release a single named key.

    Args:
        key: A pyautogui key name, e.g. ``"enter"``, ``"esc"``, ``"tab"`` or a
            single character such as ``"a"``.

    Raises:
        RuntimeError: If ``pyautogui`` is unavailable or the key press fails.
    """
    _require_pyautogui()
    try:
        pyautogui.press(key)  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to press key {key!r}: {exc}") from exc
    _LOGGER.debug("Pressed key %r", key)


def hotkey(*keys: str) -> None:
    """Press a combination of keys together (a keyboard shortcut).

    Keys are pressed in order and released in reverse order, e.g.
    ``hotkey("ctrl", "shift", "esc")`` opens Task Manager.

    Args:
        *keys: The key names to hold simultaneously.

    Raises:
        RuntimeError: If ``pyautogui`` is unavailable or the shortcut fails.
        ValueError: If no keys are provided.
    """
    _require_pyautogui()
    if not keys:
        raise ValueError("hotkey() requires at least one key.")
    try:
        pyautogui.hotkey(*keys)  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"Failed to send hotkey {'+'.join(keys)}: {exc}"
        ) from exc
    _LOGGER.debug("Sent hotkey %s", "+".join(keys))


def list_windows() -> List[str]:
    """List the titles of all visible top-level windows.

    Returns:
        A list of non-empty window title strings, de-duplicated while preserving
        first-seen order.

    Raises:
        RuntimeError: If ``pygetwindow`` is unavailable or enumeration fails.
    """
    _require_pygetwindow()
    try:
        raw_titles = pygetwindow.getAllTitles()  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to enumerate windows: {exc}") from exc

    seen: set[str] = set()
    titles: List[str] = []
    for title in raw_titles:
        if title and title not in seen:
            seen.add(title)
            titles.append(title)
    _LOGGER.debug("Enumerated %d visible window(s)", len(titles))
    return titles


def focus_window(title_substring: str) -> bool:
    """Bring the first window whose title contains *title_substring* to the front.

    Matching is case-insensitive. The first matching window is activated
    (restored if minimised and raised to the foreground). If ``pygetwindow``'s
    activation raises, and ``pywinauto`` is available, a fallback activation is
    attempted.

    Args:
        title_substring: Substring to search for within window titles.

    Returns:
        ``True`` if a matching window was found and an activation was attempted
        successfully, ``False`` if no window matched.

    Raises:
        RuntimeError: If ``pygetwindow`` is unavailable or the search fails.
        ValueError: If *title_substring* is empty.
    """
    _require_pygetwindow()
    if not title_substring:
        raise ValueError("focus_window() requires a non-empty title substring.")

    needle = title_substring.lower()
    try:
        windows = pygetwindow.getAllWindows()  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to enumerate windows: {exc}") from exc

    match = None
    for window in windows:
        title = getattr(window, "title", "") or ""
        if needle in title.lower():
            match = window
            break

    if match is None:
        _LOGGER.info("No window title matched %r", title_substring)
        return False

    matched_title = getattr(match, "title", "") or ""
    try:
        # Restore first so activation works on minimised windows.
        if getattr(match, "isMinimized", False):
            match.minimize()  # toggle out of minimised reliably on some setups
            match.restore()
        match.activate()
        _LOGGER.info("Activated window %r", matched_title)
        return True
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "pygetwindow activation of %r failed (%s); trying pywinauto fallback",
            matched_title,
            exc,
        )

    # Fallback: pywinauto can connect by title and set focus.
    if PYWINAUTO_AVAILABLE and Application is not None and matched_title:
        try:
            app = Application(backend="uia").connect(title=matched_title)  # type: ignore[call-arg]
            app.window(title=matched_title).set_focus()
            _LOGGER.info("Activated window %r via pywinauto", matched_title)
            return True
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "pywinauto fallback failed for %r: %s", matched_title, exc
            )

    raise RuntimeError(
        f"Matched window {matched_title!r} but could not activate it."
    )


if __name__ == "__main__":  # pragma: no cover - guidance only, no live input.
    # This module intentionally performs NO automatic GUI actions on import or
    # execution, because every action would move the real mouse / keyboard.
    print("Aegis Windows GUI automation module")
    print("-" * 40)
    print(f"pyautogui  available: {PYAUTOGUI_AVAILABLE}")
    print(f"pygetwindow available: {PYGETWINDOW_AVAILABLE}")
    print(f"pywinauto  available: {PYWINAUTO_AVAILABLE}")
    print(f"GUI_AVAILABLE        : {GUI_AVAILABLE}")
    print()
    if not GUI_AVAILABLE:
        print(_PYAUTOGUI_HINT)
    if not PYGETWINDOW_AVAILABLE:
        print(_PYGETWINDOW_HINT)
    print()
    print(
        "WARNING: these functions drive the live desktop (real mouse/keyboard "
        "input). Call them deliberately from your own code; this module will "
        "not perform any actions on its own."
    )
