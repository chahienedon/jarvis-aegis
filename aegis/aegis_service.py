"""Aegis Windows Service — runs Aegis console as a Windows service.

Installation (as Administrator):
    python aegis_service.py install
    python aegis_service.py start

Stop & Remove:
    python aegis_service.py stop
    python aegis_service.py remove
"""

from __future__ import annotations

import os
import sys
import time
import logging
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

logger = logging.getLogger("aegis.service")

try:
    import win32serviceutil
    import win32service
    import win32event
    import servicemanager
    _HAS_WIN32 = True
except ImportError:
    _HAS_WIN32 = False


if _HAS_WIN32:
    class AegisService(win32serviceutil.ServiceFramework):
        _svc_name_ = "AegisConsole"
        _svc_display_name_ = "Aegis J.A.R.V.I.S Console"
        _svc_description_ = (
            "Runs the Aegis AI operator console with WebSocket RPC, "
            "cron engine, heartbeat, and plugin system."
        )

        def __init__(self, args=None):
            if args is None:
                args = []
            win32serviceutil.ServiceFramework.__init__(self, args)
            self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)
            self.running = True
            self._server_thread = None
            self._httpd = None

        def SvcStop(self):  # noqa: N802
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            self.running = False
            if self._httpd:
                try:
                    self._httpd.shutdown()
                except Exception:
                    pass
            win32event.SetEvent(self.hWaitStop)
            logger.info("Aegis service stopping")

        def SvcDoRun(self):  # noqa: N802
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, ""),
            )
            logger.info("Aegis service starting")
            self._run_server()

        def _run_server(self):
            import threading

            # Start HTTP server IMMEDIATELY with a lightweight handler
            # that serves static files while the full state loads in background
            from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
            from core.config import Config

            config = Config.load()
            host = "0.0.0.0"
            port = 8765

            # Create a minimal handler that works before full state is ready
            class _WarmupHandler(SimpleHTTPRequestHandler):
                """Serves only /api/health until full state is loaded."""
                _ready = False
                _state = None
                _config = None

                def do_GET(self):
                    if self.path == "/api/health":
                        self._send_json({"status": "warming_up"})
                    elif self._ready and hasattr(self, '_real_handler'):
                        self._real_handler.do_GET()
                    else:
                        self._send_json({"status": "warming_up", "message": "Aegis is starting..."})

                def do_POST(self):
                    if self._ready and hasattr(self, '_real_handler'):
                        self._real_handler.do_POST()
                    else:
                        self._send_json({"status": "warming_up"}, 503)

                def _send_json(self, data, code=200):
                    import json
                    body = json.dumps(data).encode()
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", len(body))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, format, *args):
                    pass  # suppress startup noise

            self._httpd = ThreadingHTTPServer((host, port), _WarmupHandler)

            # Report RUNNING immediately — Windows won't timeout
            self.ReportServiceStatus(win32service.SERVICE_RUNNING)
            logger.info("Warmup server at http://%s:%s — loading full state in background", host, port)

            # Load full state in background thread
            def _init_full():
                try:
                    from server import ConsoleState, _make_handler_class
                    state = ConsoleState(config)
                    handler_cls = _make_handler_class(state, config)
                    _WarmupHandler._ready = True
                    _WarmupHandler._state = state
                    _WarmupHandler._config = config
                    self._httpd.RequestHandlerClass = handler_cls
                    logger.info("Full state loaded — console ready at http://%s:%s", host, port)
                except Exception as exc:
                    logger.error("Failed to load full state: %s", exc)

            t = threading.Thread(target=_init_full, daemon=True)
            t.start()

            # Start WebSocket in background
            try:
                from core.ws_server import AegisWSServer
                import secrets as _secrets
                ws_token = _secrets.token_urlsafe(16)
                ws_port = port + 1

                def _init_ws():
                    import asyncio
                    # Wait for full state to be ready
                    while not _WarmupHandler._ready and self.running:
                        time.sleep(1)
                    if not self.running:
                        return
                    try:
                        ws_server = AegisWSServer("127.0.0.1", ws_port, ws_token, _WarmupHandler._state)
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        loop.run_until_complete(ws_server.start())
                        loop.run_forever()
                    except Exception as exc:
                        logger.warning("WebSocket RPC disabled: %s", exc)

                t = threading.Thread(target=_init_ws, daemon=True)
                t.start()
            except Exception as exc:
                logger.warning("WebSocket RPC init failed: %s", exc)

            # Block until stopped
            win32event.WaitForSingleObject(self.hWaitStop, win32event.INFINITE)
            if self._httpd:
                try:
                    self._httpd.shutdown()
                    self._httpd.server_close()
                except Exception:
                    pass
            logger.info("Aegis service stopped")


def _run_standalone():
    from core.config import Config
    from server import serve
    logging.basicConfig(level=logging.INFO)
    config = Config.load()
    serve(config, host="0.0.0.0", port=8765, open_browser=True)


if __name__ == "__main__":
    if _HAS_WIN32:
        if len(sys.argv) == 1:
            servicemanager.Initialize()
            servicemanager.PrepareToHostSingle(AegisService)
            servicemanager.StartServiceCtrlDispatcher()
        elif sys.argv[1] == "debug":
            _run_standalone()
        else:
            win32serviceutil.HandleCommandLine(AegisService)
    else:
        print("pywin32 not available — running as standalone server")
        _run_standalone()
