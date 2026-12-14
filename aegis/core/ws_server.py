"""WebSocket RPC server for Aegis — JSON-RPC 2.0 over ``websockets``.

Architecture (OpenClaw-inspired)
=================================
Inspired by the OpenClaw project's pattern of exposing an agent engine through
a stateless, typed RPC layer, this module wraps Aegis's ``ConsoleState`` behind
a WebSocket endpoint that speaks **JSON-RPC 2.0**.  Clients authenticate with a
shared token on the very first message, after which they can call any of the
registered RPC methods (``agent.run``, ``session.list``, …) as standard
JSON-RPC requests.  Server-side events (heartbeats, task completions) are
pushed as **notifications** (JSON-RPC messages without an ``id``).

The design keeps the compute-heavy Brain execution inside ``ConsoleState`` and
uses asyncio locks so multiple WebSocket clients can safely share a single
engine instance.  Connection metadata (UUID, connect-time, last-seen) is
tracked per-client so that operators and dashboards get real-time visibility
into connected consumers.

Usage::

    from core.config import Config
    from server import ConsoleState
    from core.ws_server import AegisWSServer

    cfg = Config.load()
    state = ConsoleState(cfg)
    server = AegisWSServer("127.0.0.1", 8765, "my-secret-token", state)
    import asyncio
    asyncio.run(server.start())

JSON-RPC 2.0 wire format
-------------------------
Request::

    {"jsonrpc": "2.0", "method": "agent.run", "params": {"task": "disk report"}, "id": 1}

Success response::

    {"jsonrpc": "2.0", "result": {"task": "disk report", "success": true, ...}, "id": 1}

Error response::

    {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid token"}, "id": 1}
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

try:
    import websockets
    from websockets import State
    from websockets.asyncio.server import Server as WSServer
    from websockets.server import ServerConnection
    WEBSOCKETS_AVAILABLE = True
except ImportError:
    WEBSOCKETS_AVAILABLE = False
    websockets = None  # type: ignore[assignment]
    WSServer = None  # type: ignore[assignment,misc]
    ServerConnection = None  # type: ignore[assignment,misc]

logger = logging.getLogger("aegis.ws_server")

# JSON-RPC 2.0 error codes ------------------------------------------------ #
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


@dataclass
class ClientInfo:
    """Metadata tracked for every authenticated WebSocket client."""

    client_id: str
    websocket: ServerConnection
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    authenticated: bool = False
    request_count: int = 0


class AegisWSServer:
    """Async WebSocket RPC server backed by Aegis ``ConsoleState``.

    Parameters
    ----------
    host : str
        Bind address (``"127.0.0.1"`` recommended for local-only access).
    port : int
        TCP port to listen on.
    auth_token : str
        Shared secret that clients must send as the first message body.
    state : ConsoleState
        Shared engine handle (from :mod:`server`).
    """

    def __init__(
        self,
        host: str,
        port: int,
        auth_token: str,
        state: Any,
    ) -> None:
        self._host = host
        self._port = port
        self._auth_token = auth_token
        self._state = state
        self._clients: Dict[str, ClientInfo] = {}
        self._heartbeat_interval: float = 30.0
        self._started_at: Optional[float] = None
        self._server: Optional[WSServer] = None
        self._broadcast_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

        self._methods: Dict[str, Callable] = {
            "agent.run": self._rpc_agent_run,
            "agent.status": self._rpc_agent_status,
            "session.create": self._rpc_session_create,
            "session.list": self._rpc_session_list,
            "session.delete": self._rpc_session_delete,
            "tool.call": self._rpc_tool_call,
            "heartbeat.ping": self._rpc_heartbeat_ping,
            "cron.list": self._rpc_cron_list,
            "cron.add": self._rpc_cron_add,
        }

    # ------------------------------------------------------------------ #
    # Lifecycle                                                           #
    # ------------------------------------------------------------------ #

    async def start(self) -> None:
        """Start the WebSocket server and background heartbeat broadcaster."""
        if not WEBSOCKETS_AVAILABLE:
            raise ImportError(
                "The 'websockets' package is required. Install with: pip install websockets"
            )
        self._started_at = time.time()
        self._server = await websockets.serve(
            self._handle_client,
            self._host,
            self._port,
            ping_interval=self._heartbeat_interval,
            ping_timeout=10,
        )
        self._heartbeat_task = asyncio.ensure_future(self._heartbeat_loop())
        logger.info(
            "WS-RPC server listening on ws://%s:%s",
            self._host,
            self._port,
        )

    async def stop(self) -> None:
        """Gracefully shut down the server and close all client connections."""
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass

        if self._broadcast_task and not self._broadcast_task.done():
            self._broadcast_task.cancel()
            try:
                await self._broadcast_task
            except asyncio.CancelledError:
                pass

        async with self._lock:
            for ci in self._clients.values():
                if ci.websocket.state is State.OPEN:
                    ci.websocket.fail(1001, "server shutting down")

        if self._server:
            self._server.close()
            await self._server.wait_closed()

        self._clients.clear()
        logger.info("WS-RPC server stopped")

    # ------------------------------------------------------------------ #
    # Public helpers                                                      #
    # ------------------------------------------------------------------ #

    async def broadcast(self, event: str, data: Dict[str, Any]) -> None:
        """Send a JSON-RPC notification to every connected, authenticated client.

        Parameters
        ----------
        event : str
            Event name used as the ``method`` field in the notification.
        data : dict
            Payload placed in the ``params`` field.
        """
        notification = json.dumps({
            "jsonrpc": "2.0",
            "method": event,
            "params": data,
        })
        async with self._lock:
            stale: List[str] = []
            for cid, info in self._clients.items():
                if not info.authenticated:
                    continue
                try:
                    await info.websocket.send(notification)
                except websockets.ConnectionClosed:
                    stale.append(cid)
            for cid in stale:
                self._clients.pop(cid, None)
        logger.debug("broadcast %s to %d clients", event, len(self._clients))

    def get_status(self) -> Dict[str, Any]:
        """Return server status: connection count, uptime, and client list."""
        uptime = time.time() - self._started_at if self._started_at else 0
        return {
            "listening": self._server is not None and bool(self._server.sockets),
            "host": self._host,
            "port": self._port,
            "connected_clients": len(self._clients),
            "uptime_seconds": round(uptime, 2),
            "clients": [
                {
                    "client_id": ci.client_id,
                    "authenticated": ci.authenticated,
                    "connected_at": ci.connected_at,
                    "last_seen": ci.last_seen,
                    "request_count": ci.request_count,
                }
                for ci in self._clients.values()
            ],
        }

    # ------------------------------------------------------------------ #
    # Client handler                                                      #
    # ------------------------------------------------------------------ #

    async def _handle_client(
        self,
        websocket: ServerConnection,
    ) -> None:
        """Handle a single WebSocket connection lifecycle.

        The very first text message must be a JSON object ``{"token": "…"}``.
        Subsequent messages are treated as JSON-RPC 2.0 requests.
        """
        client_id = str(uuid.uuid4())
        info = ClientInfo(client_id=client_id, websocket=websocket)
        async with self._lock:
            self._clients[client_id] = info
        logger.info("client connected: %s", client_id)

        try:
            async for raw_message in websocket:
                if isinstance(raw_message, bytes):
                    await self._send_error(
                        websocket, None, INVALID_REQUEST,
                        "binary messages are not supported",
                    )
                    continue

                info.last_seen = time.time()

                if not info.authenticated:
                    await self._handle_auth(info, raw_message)
                    continue

                await self._process_rpc(client_id, raw_message)

        except websockets.ConnectionClosed as exc:
            logger.info("client disconnected: %s (%s)", client_id, exc.code)
        except Exception:
            logger.exception("unhandled error for client %s", client_id)
        finally:
            async with self._lock:
                self._clients.pop(client_id, None)

    async def _handle_auth(self, info: ClientInfo, raw: str) -> None:
        """Validate the token from the first message."""
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            await self._send_error(
                info.websocket, None, PARSE_ERROR,
                "first message must be valid JSON",
            )
            return

        token = msg.get("token") if isinstance(msg, dict) else None
        if token != self._auth_token:
            await self._send_error(
                info.websocket, msg.get("id") if isinstance(msg, dict) else None,
                INVALID_REQUEST, "Invalid token",
            )
            info.websocket.fail(4001, "authentication failed")
            return

        info.authenticated = True
        logger.info("client authenticated: %s", info.client_id)
        resp = {
            "jsonrpc": "2.0",
            "result": {
                "authenticated": True,
                "client_id": info.client_id,
                "server_version": "1.0.0",
            },
            "id": msg.get("id"),
        }
        await info.websocket.send(json.dumps(resp))

    # ------------------------------------------------------------------ #
    # RPC dispatcher                                                      #
    # ------------------------------------------------------------------ #

    async def _process_rpc(self, client_id: str, raw: str) -> None:
        """Parse a JSON-RPC 2.0 request, route to the handler, and respond."""
        async with self._lock:
            info = self._clients.get(client_id)
        if info is None:
            return

        try:
            request = json.loads(raw)
        except json.JSONDecodeError:
            await self._send_error(info.websocket, None, PARSE_ERROR, "Parse error")
            return

        if not isinstance(request, dict):
            await self._send_error(
                info.websocket, None, INVALID_REQUEST,
                "Request must be a JSON object",
            )
            return

        rpc_id = request.get("id")
        method_name = request.get("method")
        params = request.get("params", {}) or {}

        if request.get("jsonrpc") != "2.0":
            await self._send_error(
                info.websocket, rpc_id, INVALID_REQUEST,
                "Only JSON-RPC 2.0 is supported",
            )
            return

        if not method_name or not isinstance(method_name, str):
            await self._send_error(
                info.websocket, rpc_id, INVALID_REQUEST,
                "Missing or invalid 'method' field",
            )
            return

        handler = self._methods.get(method_name)
        if handler is None:
            await self._send_error(
                info.websocket, rpc_id, METHOD_NOT_FOUND,
                f"Unknown method: {method_name}",
            )
            return

        info.request_count += 1

        try:
            result = await handler(client_id, params)
        except Exception as exc:
            logger.exception("RPC method %s raised an error", method_name)
            await self._send_error(
                info.websocket, rpc_id, INTERNAL_ERROR,
                str(exc),
            )
            return

        response = {
            "jsonrpc": "2.0",
            "result": result,
            "id": rpc_id,
        }
        await info.websocket.send(json.dumps(response))

    # ------------------------------------------------------------------ #
    # RPC method implementations                                          #
    # ------------------------------------------------------------------ #

    async def _rpc_agent_run(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Execute a task through the Aegis brain (blocking, runs in executor)."""
        task = params.get("task", "")
        if not task:
            raise ValueError("'task' parameter is required")
        parent_session_id = params.get("parent_session_id")
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self._state.run(task, parent_session_id=parent_session_id),
        )
        return result

    async def _rpc_agent_status(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return engine/model/provider status."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._state.status)

    async def _rpc_session_create(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Create a new session and return the entry."""
        task = params.get("task", "")
        parent_session_id = params.get("parent_session_id")
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self._state.run(task, parent_session_id=parent_session_id),
        )
        return result

    async def _rpc_session_list(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """List recent sessions."""
        n = int(params.get("limit", 50))
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, lambda: self._state.session_history(n),
        )

    async def _rpc_session_delete(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Delete a session by ID."""
        session_id = params.get("session_id", "")
        if not session_id:
            raise ValueError("'session_id' parameter is required")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, lambda: self._state.session_delete(session_id),
        )

    async def _rpc_tool_call(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Call a specific tool module function.

        Expects ``{"module": "sys_info", "function": "get_cpu_info", "args": {}, "kwargs": {}}``.
        """
        module_name = params.get("module", "")
        function_name = params.get("function", "")
        if not module_name or not function_name:
            raise ValueError("'module' and 'function' parameters are required")

        args = params.get("args", [])
        kwargs = params.get("kwargs", {})
        tm = self._state.tools_manager
        loop = asyncio.get_running_loop()

        def _invoke() -> Dict[str, Any]:
            import importlib
            import sys as _sys

            tools_dir = str(tm.tools_dir)
            if tools_dir not in _sys.path:
                _sys.path.insert(0, tools_dir)
            try:
                mod = importlib.import_module(module_name)
                func = getattr(mod, function_name, None)
                if func is None:
                    return {"error": f"Function '{function_name}' not found in '{module_name}'"}
                result = func(*args, **kwargs)
                if isinstance(result, dict):
                    return result
                return {"result": result}
            except Exception as exc:
                return {"error": str(exc)}

        return await loop.run_in_executor(None, _invoke)

    async def _rpc_heartbeat_ping(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return a pong with server and client timestamps."""
        return {
            "pong": True,
            "server_time": time.time(),
            "client_id": client_id,
            "uptime_seconds": round(
                time.time() - self._started_at, 2
            ) if self._started_at else 0,
        }

    async def _rpc_cron_list(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """List scheduled recurring tasks from the daemon."""
        loop = asyncio.get_running_loop()

        def _list() -> Dict[str, Any]:
            try:
                from core.daemon import get_daemon
                daemon = get_daemon()
                if daemon is None:
                    return {"schedules": []}
                return {"schedules": daemon.task_queue.list_schedules()}
            except Exception as exc:
                return {"schedules": [], "error": str(exc)}

        return await loop.run_in_executor(None, _list)

    async def _rpc_cron_add(
        self, client_id: str, params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Add a new cron-like schedule.

        Expects ``{"name": "...", "prompt": "...", "cron_expr": "0 * * * *"}``.
        """
        name = params.get("name", "")
        prompt = params.get("prompt", "")
        cron_expr = params.get("cron_expr", "")
        if not name or not prompt or not cron_expr:
            raise ValueError("'name', 'prompt', and 'cron_expr' are required")

        loop = asyncio.get_running_loop()

        def _add() -> Dict[str, Any]:
            try:
                from core.daemon import get_daemon
                daemon = get_daemon()
                if daemon is None:
                    return {"error": "daemon not started"}
                schedule = daemon.task_queue.add_schedule(name, prompt, cron_expr)
                return {"success": True, "schedule": schedule.to_dict()}
            except Exception as exc:
                return {"success": False, "error": str(exc)}

        return await loop.run_in_executor(None, _add)

    # ------------------------------------------------------------------ #
    # Background heartbeat broadcaster                                     #
    # ------------------------------------------------------------------ #

    async def _heartbeat_loop(self) -> None:
        """Periodically push heartbeat notifications to all clients."""
        while True:
            await asyncio.sleep(self._heartbeat_interval)
            payload = {
                "server_time": time.time(),
                "connected_clients": len(self._clients),
                "uptime_seconds": round(
                    time.time() - self._started_at, 2
                ) if self._started_at else 0,
            }
            await self.broadcast("heartbeat.tick", payload)

    # ------------------------------------------------------------------ #
    # Low-level helpers                                                   #
    # ------------------------------------------------------------------ #

    @staticmethod
    async def _send_error(
        websocket: ServerConnection,
        rpc_id: Any,
        code: int,
        message: str,
    ) -> None:
        """Send a JSON-RPC 2.0 error response, catching connection errors."""
        response = {
            "jsonrpc": "2.0",
            "error": {"code": code, "message": message},
            "id": rpc_id,
        }
        try:
            if websocket.state is State.OPEN:
                await websocket.send(json.dumps(response))
        except websockets.ConnectionClosed:
            pass
