"""Aegis Desktop App — native Windows wrapper using pywebview + pystray.

Launches the full Aegis console server (with WebSocket RPC, cron, heartbeat,
delivery, skills — everything) in a background thread and opens it inside a
native webview window.  A system tray icon provides quick access.

Usage:
    python aegis_desktop.py
"""

from __future__ import annotations

import os
import sys
import time
import threading
import webbrowser
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _start_full_server(port: int = 8765, ready_event: threading.Event | None = None):
    """Start the FULL Aegis server (uses serve() which includes everything)."""
    from core.config import Config
    from server import serve
    config = Config.load()
    if ready_event:
        ready_event.set()
    serve(config, host="127.0.0.1", port=port, open_browser=False)


def _wait_for_server(url: str, timeout: float = 30.0) -> bool:
    """Poll the server until it responds or timeout."""
    import urllib.request
    from urllib.error import URLError
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/status", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (URLError, OSError):
            pass
        time.sleep(0.5)
    return False


def _create_tray_icon():
    """Create a system tray icon with menu."""
    import pystray
    from PIL import Image, ImageDraw

    def _make_icon(color: str):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        colors = {"amber": (232, 163, 61), "green": (70, 208, 126), "red": (240, 87, 76)}
        draw.ellipse([16, 16, 48, 48], fill=colors.get(color, colors["amber"]))
        return img

    window_ref = {"window": None}

    def on_show(icon, item):
        w = window_ref.get("window")
        if w:
            w.show()

    def on_hide(icon, item):
        w = window_ref.get("window")
        if w:
            w.hide()

    def on_open_browser(icon, item):
        webbrowser.open("http://127.0.0.1:8765")

    def on_quit(icon, item):
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem("Show Console", on_show, default=True),
        pystray.MenuItem("Hide to Tray", on_hide),
        pystray.MenuItem("Open in Browser", on_open_browser),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Aegis", on_quit),
    )

    icon = pystray.Icon("Aegis", _make_icon("amber"), "Aegis J.A.R.V.I.S", menu)
    return icon, window_ref


def main():
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    logger = logging.getLogger("aegis.desktop")

    port = 8765
    url = f"http://127.0.0.1:{port}"

    # Start the FULL server in background thread
    logger.info("Starting Aegis server (full)...")
    server_thread = threading.Thread(
        target=_start_full_server, args=(port,), daemon=True
    )
    server_thread.start()

    # Wait until server is actually responding
    logger.info("Waiting for server to be ready...")
    if _wait_for_server(url, timeout=30):
        logger.info("Server ready at %s", url)
    else:
        logger.warning("Server may not be fully ready, continuing anyway...")

    # Create tray icon
    icon, window_ref = _create_tray_icon()
    tray_thread = threading.Thread(target=icon.run, daemon=True)
    tray_thread.start()

    # Turn icon green
    def _green():
        time.sleep(1)
        try:
            from PIL import Image, ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.ellipse([16, 16, 48, 48], fill=(70, 208, 126))
            icon.icon = img
        except Exception:
            pass
    threading.Thread(target=_green, daemon=True).start()

    # Open webview
    try:
        import webview
        window = webview.create_window(
            "Aegis J.A.R.V.I.S",
            url,
            width=1400,
            height=900,
            min_size=(800, 600),
            background_color="#0a0b0d",
            text_select=True,
        )
        window_ref["window"] = window
        webview.start(debug=False)
    except ImportError:
        logger.warning("pywebview not installed — opening in browser")
        webbrowser.open(url)
        tray_thread.join()
    except Exception as e:
        logger.error("Desktop error: %s", e)
        webbrowser.open(url)
        tray_thread.join()


if __name__ == "__main__":
    main()
