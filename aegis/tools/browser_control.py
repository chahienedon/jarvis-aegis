"""Browser automation tool for Aegis (Selenium-backed, guarded).

This built-in tool gives Aegis real control over a web browser: open a Chrome
session, navigate to URLs, read page text, click elements, type into fields,
capture screenshots and (as a last resort) execute arbitrary JavaScript. Like
:mod:`aegis.tools.sys_control` it is layered on top of :mod:`core.safety`:

* **Read-only** functions (:func:`is_available`, :func:`current_url`,
  :func:`get_page_text`, :func:`get_title`) run freely.
* **State-changing** functions (:func:`open_browser`, :func:`navigate`,
  :func:`click`, :func:`type_into`, :func:`screenshot`, :func:`execute_js`) are
  gated by :func:`core.safety.confirm_action` and **fail closed** when no
  approval is available. A synthesized tool running unattended in the executor
  sandbox therefore cannot silently drive the browser — the action is denied
  unless a human (or explicit policy) approves it.

``selenium`` is an optional dependency: the module always imports, and every
guarded function reports a clear ``{"error": "selenium not installed; ..."}``
dict instead of crashing when it is absent. A single module-level WebDriver is
created lazily and reused as a singleton. Modern Selenium (>= 4.6) auto-resolves
the ChromeDriver via Selenium Manager, so only Chrome itself must be installed.

Governance: :func:`navigate` and :func:`execute_js` additionally run the
operator's hard constraints (:meth:`core.policy.GovernanceStore.check_text`)
against the URL / script and refuse outright on a match — a hard constraint
cannot be bypassed even by an approval.
"""

from __future__ import annotations

import logging
import os
import tempfile
from typing import Any, Dict, List, Optional

try:  # Optional third-party dependency.
    from selenium import webdriver  # type: ignore
    from selenium.webdriver.common.by import By  # type: ignore
    from selenium.webdriver.common.keys import Keys  # type: ignore
    from selenium.webdriver.chrome.options import Options as ChromeOptions  # type: ignore

    SELENIUM_AVAILABLE = True
except Exception:  # pragma: no cover - environment dependent.
    webdriver = None  # type: ignore
    By = None  # type: ignore
    Keys = None  # type: ignore
    ChromeOptions = None  # type: ignore
    SELENIUM_AVAILABLE = False

# Aegis safety layer. Imported defensively: if the package layout is not on the
# path (e.g. the file is opened in isolation), the guarded functions raise a
# clear error via ``_require_security`` instead of silently running unguarded.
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

logger = logging.getLogger("aegis.browser_control")

#: Message returned by every guarded function when Selenium is unavailable.
_NO_SELENIUM = "selenium not installed; pip install selenium (and Chrome)"

#: Lazily-created singleton WebDriver shared across calls in this process.
_driver: Any = None
_driver_headless: Optional[bool] = None


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _require_security(security):
    """Resolve an effective SecurityConfig, loading config.yaml when omitted.

    Args:
        security: A caller-supplied policy or ``None``.

    Returns:
        The effective ``SecurityConfig``.

    Raises:
        RuntimeError: If :mod:`core.safety` could not be imported, so the caller
            cannot accidentally run a privileged browser action unguarded.
    """
    if not SAFETY_AVAILABLE:
        raise RuntimeError(
            "core.safety is unavailable; run browser-control functions from "
            "within the Aegis package so state-changing actions can be gated."
        )
    if security is not None:
        return security
    from core.config import Config

    return Config.load().security


def _governance():
    """Load the governance store, or ``None`` if unavailable (never raises)."""
    try:
        from core.config import Config
        from core.policy import GovernanceStore

        return GovernanceStore.for_base(Config.load().base_dir)
    except Exception:  # pragma: no cover - governance is optional
        return None


def _constraint_hit(text: str) -> Optional[str]:
    """Return a constraint-violation summary if *text* is forbidden, else None.

    Args:
        text: The URL or script to check against the operator's hard constraints.

    Returns:
        A human-readable summary string when a hard constraint matches, otherwise
        ``None`` (including when governance is unavailable — it never raises).
    """
    gov = _governance()
    if gov is None:
        return None
    try:
        hits = gov.check_text(text)
    except Exception:  # pragma: no cover - defensive; governance is best-effort
        return None
    if not hits:
        return None
    try:
        from core.policy import constraint_violation_summary

        return constraint_violation_summary(hits)
    except Exception:  # pragma: no cover
        return "; ".join(getattr(c, "id", "?") for c in hits)


def _by(by: str):
    """Map a friendly ``by`` string to a Selenium :class:`By` strategy.

    Args:
        by: One of ``"css"`` (default), ``"xpath"`` or ``"id"`` (case-insensitive).

    Returns:
        The corresponding ``selenium.webdriver.common.by.By`` constant; unknown
        values fall back to ``By.CSS_SELECTOR``.
    """
    mapping = {
        "css": By.CSS_SELECTOR,
        "xpath": By.XPATH,
        "id": By.ID,
    }
    return mapping.get((by or "css").strip().lower(), By.CSS_SELECTOR)


def _new_driver(headless: bool):
    """Create a Chrome WebDriver, applying sensible automation defaults."""
    options = ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1280,900")
    driver = webdriver.Chrome(options=options)
    try:
        driver.implicitly_wait(5)
    except Exception:  # pragma: no cover - best effort
        pass
    return driver


# --------------------------------------------------------------------------- #
# Read-only (SAFE — never gated)
# --------------------------------------------------------------------------- #
def is_available() -> bool:
    """Return ``True`` if Selenium is importable in this environment (read-only)."""
    return SELENIUM_AVAILABLE


def current_url() -> Optional[str]:
    """Return the active tab's URL, or ``None`` if no browser is open (read-only)."""
    if not SELENIUM_AVAILABLE or _driver is None:
        return None
    try:
        return _driver.current_url
    except Exception as exc:  # pragma: no cover - driver may have crashed
        logger.debug("current_url failed: %s", exc)
        return None


def get_title() -> Optional[str]:
    """Return the active page's ``<title>``, or ``None`` if unavailable (read-only)."""
    if not SELENIUM_AVAILABLE or _driver is None:
        return None
    try:
        return _driver.title
    except Exception as exc:  # pragma: no cover
        logger.debug("get_title failed: %s", exc)
        return None


def get_page_text(max_chars: int = 20000) -> str:
    """Return the visible text of the current page (read-only).

    Args:
        max_chars: Maximum number of characters to return; longer text is
            truncated with a trailing note.

    Returns:
        The page's inner text (empty string if no browser is open or Selenium is
        unavailable). Never raises.
    """
    if not SELENIUM_AVAILABLE or _driver is None:
        return ""
    text = ""
    try:
        text = _driver.execute_script("return document.body.innerText;") or ""
    except Exception:  # pragma: no cover - fall back to element text
        try:
            text = _driver.find_element(By.TAG_NAME, "body").text or ""
        except Exception as exc:
            logger.debug("get_page_text failed: %s", exc)
            return ""
    if max_chars and len(text) > max_chars:
        return text[:max_chars] + f"\n... [truncated at {max_chars} chars]"
    return text


# --------------------------------------------------------------------------- #
# Guarded: session lifecycle & navigation
# --------------------------------------------------------------------------- #
def open_browser(
    headless: bool = False,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Open (or reuse) the singleton Chrome session (ELEVATED — gated).

    Args:
        headless: Launch Chrome without a visible window when ``True``.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``headless``, ``already_open`` and
        ``error``.
    """
    global _driver, _driver_headless
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    if _driver is not None:
        return {
            "denied": False,
            "ok": True,
            "headless": _driver_headless,
            "already_open": True,
            "error": None,
        }

    security = _require_security(security)
    decision = confirm_action(
        f"open a Chrome browser (headless={headless})",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"headless={headless}",
    )
    if not decision.allowed:
        logger.warning("open_browser denied (%s)", decision.reason)
        return {"denied": True, "ok": False, "error": decision.reason}

    try:
        _driver = _new_driver(headless)
        _driver_headless = headless
        logger.info("Opened Chrome browser (headless=%s)", headless)
        return {
            "denied": False,
            "ok": True,
            "headless": headless,
            "already_open": False,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - surface launch failure as a dict.
        logger.error("open_browser failed: %s", exc)
        _driver = None
        _driver_headless = None
        return {"denied": False, "ok": False, "error": str(exc)}


def navigate(
    url: str,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Navigate the browser to *url* (ELEVATED — gated + governance-checked).

    A hard constraint matching the URL blocks navigation outright, before any
    approval is considered. If no browser is open yet one is created lazily
    (still behind this function's confirmation gate).

    Args:
        url: The destination URL.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``url``, ``title`` and ``error``.
    """
    global _driver, _driver_headless
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    security = _require_security(security)

    # Hard constraints take precedence over any approval.
    hit = _constraint_hit(url)
    if hit:
        logger.warning("navigate blocked by constraint(s): %s", hit)
        return {
            "denied": True,
            "ok": False,
            "url": url,
            "error": f"blocked by hard constraint(s): {hit}",
        }

    decision = confirm_action(
        f"navigate browser to: {url}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"url={url}",
    )
    if not decision.allowed:
        logger.warning("navigate denied for %s (%s)", url, decision.reason)
        return {"denied": True, "ok": False, "url": url, "error": decision.reason}

    try:
        if _driver is None:
            _driver = _new_driver(False)
            _driver_headless = False
        _driver.get(url)
        logger.info("Navigated to %s", url)
        return {
            "denied": False,
            "ok": True,
            "url": current_url(),
            "title": get_title(),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - surface navigation failure.
        logger.error("navigate failed: %s", exc)
        return {"denied": False, "ok": False, "url": url, "error": str(exc)}


def click(
    selector: str,
    by: str = "css",
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Click the first element matching *selector* (ELEVATED — gated).

    Args:
        selector: The element selector.
        by: Selector strategy — ``"css"`` (default), ``"xpath"`` or ``"id"``.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``selector``, ``by`` and ``error``.
    """
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    security = _require_security(security)
    decision = confirm_action(
        f"click element [{by}]: {selector}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"selector={selector!r} by={by}",
    )
    if not decision.allowed:
        logger.warning("click denied for %r (%s)", selector, decision.reason)
        return {"denied": True, "ok": False, "selector": selector, "error": decision.reason}

    if _driver is None:
        return {
            "denied": False,
            "ok": False,
            "selector": selector,
            "error": "no browser open; call open_browser() or navigate() first",
        }
    try:
        element = _driver.find_element(_by(by), selector)
        element.click()
        logger.info("Clicked element [%s] %s", by, selector)
        return {"denied": False, "ok": True, "selector": selector, "by": by, "error": None}
    except Exception as exc:  # noqa: BLE001 - surface click failure.
        logger.error("click failed: %s", exc)
        return {"denied": False, "ok": False, "selector": selector, "by": by, "error": str(exc)}


def type_into(
    selector: str,
    text: str,
    by: str = "css",
    submit: bool = False,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Type *text* into the element matching *selector* (gated).

    Typing is ELEVATED; setting ``submit=True`` also presses Enter to submit the
    form, which is treated as DESTRUCTIVE (it can trigger an irreversible action)
    and therefore requires the strongest confirmation.

    Args:
        selector: The target element selector.
        text: The text to type.
        by: Selector strategy — ``"css"`` (default), ``"xpath"`` or ``"id"``.
        submit: Press Enter after typing to submit the form.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``selector``, ``submitted`` and ``error``.
    """
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    security = _require_security(security)
    level = RiskLevel.DESTRUCTIVE if submit else RiskLevel.ELEVATED
    action = f"type into element [{by}]: {selector}" + (" and submit" if submit else "")
    decision = confirm_action(
        action,
        level=level,
        security=security,
        approval_fn=approval_fn,
        details=f"selector={selector!r} by={by} submit={submit} chars={len(text or '')}",
    )
    if not decision.allowed:
        logger.warning("type_into denied for %r (%s)", selector, decision.reason)
        return {"denied": True, "ok": False, "selector": selector, "error": decision.reason}

    if _driver is None:
        return {
            "denied": False,
            "ok": False,
            "selector": selector,
            "error": "no browser open; call open_browser() or navigate() first",
        }
    try:
        element = _driver.find_element(_by(by), selector)
        element.send_keys(text)
        if submit:
            element.send_keys(Keys.RETURN)
        logger.info("Typed into element [%s] %s (submit=%s)", by, selector, submit)
        return {
            "denied": False,
            "ok": True,
            "selector": selector,
            "by": by,
            "submitted": submit,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - surface typing failure.
        logger.error("type_into failed: %s", exc)
        return {
            "denied": False,
            "ok": False,
            "selector": selector,
            "by": by,
            "submitted": False,
            "error": str(exc),
        }


def screenshot(
    path: Optional[str] = None,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Capture a PNG screenshot of the current page (ELEVATED — gated).

    Args:
        path: Destination file path; a temp file is created when omitted.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``path`` and ``error``.
    """
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    security = _require_security(security)
    if path:
        target = path
    else:  # secure allocation (avoids the mktemp symlink/TOCTOU race)
        _fd, target = tempfile.mkstemp(prefix="aegis_screenshot_", suffix=".png")
        os.close(_fd)
    decision = confirm_action(
        f"capture a browser screenshot to: {target}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"path={target}",
    )
    if not decision.allowed:
        logger.warning("screenshot denied (%s)", decision.reason)
        return {"denied": True, "ok": False, "path": None, "error": decision.reason}

    if _driver is None:
        return {
            "denied": False,
            "ok": False,
            "path": None,
            "error": "no browser open; call open_browser() or navigate() first",
        }
    try:
        ok = _driver.save_screenshot(target)
        logger.info("Saved browser screenshot to %s (ok=%s)", target, ok)
        return {
            "denied": False,
            "ok": bool(ok),
            "path": target if ok else None,
            "error": None if ok else "driver reported screenshot failure",
        }
    except Exception as exc:  # noqa: BLE001 - surface screenshot failure.
        logger.error("screenshot failed: %s", exc)
        return {"denied": False, "ok": False, "path": None, "error": str(exc)}


def execute_js(
    script: str,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Execute arbitrary JavaScript in the page (DESTRUCTIVE — gated + governed).

    Running arbitrary JS can do anything the page can, so it carries the strongest
    risk level. A hard constraint matching the script blocks it outright, before
    any approval is considered.

    Args:
        script: The JavaScript source to execute.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``denied``, ``ok``, ``result`` and ``error``.
    """
    if not SELENIUM_AVAILABLE:
        return {"denied": False, "ok": False, "error": _NO_SELENIUM}

    security = _require_security(security)

    # Hard constraints take precedence over any approval.
    hit = _constraint_hit(script)
    if hit:
        logger.warning("execute_js blocked by constraint(s): %s", hit)
        return {
            "denied": True,
            "ok": False,
            "result": None,
            "error": f"blocked by hard constraint(s): {hit}",
        }

    decision = confirm_action(
        "execute JavaScript in the browser",
        level=RiskLevel.DESTRUCTIVE,
        security=security,
        approval_fn=approval_fn,
        details=script if len(script) <= 500 else script[:500] + " ...",
    )
    if not decision.allowed:
        logger.warning("execute_js denied (%s)", decision.reason)
        return {"denied": True, "ok": False, "result": None, "error": decision.reason}

    if _driver is None:
        return {
            "denied": False,
            "ok": False,
            "result": None,
            "error": "no browser open; call open_browser() or navigate() first",
        }
    try:
        result = _driver.execute_script(script)
        # Keep the return value JSON-friendly for downstream printing/model use.
        if not isinstance(result, (str, int, float, bool, list, dict, type(None))):
            result = str(result)
        logger.info("Executed JavaScript (%d chars)", len(script))
        return {"denied": False, "ok": True, "result": result, "error": None}
    except Exception as exc:  # noqa: BLE001 - surface JS failure.
        logger.error("execute_js failed: %s", exc)
        return {"denied": False, "ok": False, "result": None, "error": str(exc)}


def close_browser() -> Dict[str, Any]:
    """Close the singleton browser session if open (SAFE cleanup — not gated).

    Returns:
        A dict with ``ok``, ``closed`` and ``error``.
    """
    global _driver, _driver_headless
    if _driver is None:
        return {"ok": True, "closed": False, "error": None}
    try:
        _driver.quit()
        logger.info("Closed browser session")
        return {"ok": True, "closed": True, "error": None}
    except Exception as exc:  # noqa: BLE001 - report but still clear the handle.
        logger.error("close_browser failed: %s", exc)
        return {"ok": False, "closed": False, "error": str(exc)}
    finally:
        _driver = None
        _driver_headless = None


def main() -> None:
    """Print availability only — never launches a browser (read-only demo)."""
    print(f"selenium available: {SELENIUM_AVAILABLE}")
    print(f"core.safety available: {SAFETY_AVAILABLE}")
    if not SELENIUM_AVAILABLE:
        print(f"note: {_NO_SELENIUM}")
    print(f"browser open: {_driver is not None}")
    print(f"current url: {current_url()}")


if __name__ == "__main__":
    main()
