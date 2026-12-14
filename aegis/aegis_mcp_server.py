"""AEGIS MCP Server — connects opencode to AEGIS design & system tools.

Launched as a local stdio MCP server by opencode. Provides design-system
read/apply/export tools backed by Ollama (free, local, no API key).

Usage:
    python aegis_mcp_server.py

Protocol: JSON-RPC 2.0 via stdin/stdout (MCP spec).
Tools:
  - open_design_apply   — apply J.A.R.V.I.S design tokens to CSS
  - open_design_read    — read DESIGN.md / tokens.css / manifest.json
  - open_design_export  — export tokens as CSS, JSON, or Markdown
  - system_status       — AEGIS health, model, vitals
  - system_run          — run a natural-language task through AEGIS brain
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
logger = logging.getLogger("aegis-mcp")

AEGIS_ROOT = Path(__file__).resolve().parent
DESIGN_DIR = AEGIS_ROOT / "console" / "design"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:7b")

PROTOCOL_VERSION = "2025-03-26"

# ---------------------------------------------------------------------------
# MCP protocol helpers
# ---------------------------------------------------------------------------

def rpc_send(msg: Dict[str, Any]) -> None:
    line = json.dumps(msg, ensure_ascii=False)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()

def rpc_error(id: Optional[int], code: int, message: str, data: Any = None) -> None:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    rpc_send({"jsonrpc": "2.0", "id": id, "error": err})

def rpc_result(id: Optional[int], result: Any) -> None:
    rpc_send({"jsonrpc": "2.0", "id": id, "result": result})

# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_design_apply",
        "description": "Apply J.A.R.V.I.S design tokens to CSS. Returns the parsed token map and optionally patched CSS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "css": {
                    "type": "string",
                    "description": "CSS text to patch with token variables (optional — returns raw tokens if omitted)",
                },
                "format": {
                    "type": "string",
                    "enum": ["raw", "json", "css"],
                    "description": "Output format (default: raw)",
                },
            },
        },
    },
    {
        "name": "open_design_read",
        "description": "Read J.A.R.V.I.S design system files: DESIGN.md, tokens.css, manifest.json, or all three.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "enum": ["DESIGN.md", "tokens.css", "manifest.json", "all"],
                    "description": "Which file to read (default: all)",
                },
            },
        },
    },
    {
        "name": "open_design_export",
        "description": "Export J.A.R.V.I.S design tokens as CSS, JSON, or Markdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "enum": ["css", "json", "md"],
                    "description": "Export format (default: css)",
                },
            },
        },
    },
    {
        "name": "system_status",
        "description": "Get current AEGIS system status: Ollama health, model name, CPU/memory vitals.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "system_run",
        "description": "Run a natural-language task through AEGIS brain (Ollama, free, no API key).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Task description in natural language",
                },
            },
            "required": ["task"],
        },
    },
]

# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def _read_file(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except Exception as e:
        logger.warning("Error reading %s: %s", path, e)
        return None


def _parse_tokens(css_text: str) -> Dict[str, str]:
    tokens: Dict[str, str] = {}
    for line in css_text.splitlines():
        line = line.strip()
        if line.startswith("--") and ":" in line and line.endswith(";"):
            key, _, val = line.partition(":")
            tokens[key.strip()] = val.strip().rstrip(";")
    return tokens


def _ollama_generate(prompt: str, system: Optional[str] = None) -> Optional[str]:
    import urllib.request
    body: Dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
    }
    if system:
        body["system"] = system
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        result = json.loads(resp.read())
        return result.get("response", "")
    except Exception as e:
        logger.warning("Ollama generate failed: %s", e)
        return None


def _ollama_healthy() -> bool:
    import urllib.request
    try:
        resp = urllib.request.urlopen(
            f"{OLLAMA_URL}/api/tags", timeout=5
        )
        return resp.status == 200
    except Exception:
        return False


# ---- tool handlers ----


def handle_design_apply(args: Dict[str, Any]) -> Dict[str, Any]:
    css_input = args.get("css")
    fmt = args.get("format", "raw")

    raw_css = _read_file(DESIGN_DIR / "tokens.css")
    if not raw_css:
        return {"error": "tokens.css not found"}

    tokens = _parse_tokens(raw_css)
    result: Dict[str, Any] = {
        "design_system": "jarvis",
        "token_count": len(tokens),
        "tokens": tokens,
    }

    if css_input:
        applied = css_input
        for key, val in tokens.items():
            short = key.lstrip("-").replace("-", "_")
            applied = applied.replace(f"${{{short}}}", val)
        result["applied_css"] = applied

    if fmt == "json":
        result["tokens_json"] = json.dumps(tokens, indent=2)

    return result


def handle_design_read(args: Dict[str, Any]) -> Dict[str, Any]:
    file = args.get("file", "all")
    result: Dict[str, Any] = {"design_system": "jarvis"}

    if file in ("manifest.json", "all"):
        content = _read_file(DESIGN_DIR / "manifest.json")
        if content:
            result["manifest"] = json.loads(content)

    if file in ("DESIGN.md", "all"):
        content = _read_file(DESIGN_DIR / "DESIGN.md")
        if content:
            result["design_md"] = content

    if file in ("tokens.css", "all"):
        content = _read_file(DESIGN_DIR / "tokens.css")
        if content:
            result["tokens_css"] = content
            result["tokens"] = _parse_tokens(content)

    return result


def handle_design_export(args: Dict[str, Any]) -> Dict[str, Any]:
    fmt = args.get("format", "css")

    if fmt == "json":
        raw_css = _read_file(DESIGN_DIR / "tokens.css")
        tokens = _parse_tokens(raw_css) if raw_css else {}
        return {
            "format": "json",
            "content": json.dumps(tokens, indent=2),
            "filename": "jarvis-tokens.json",
        }
    elif fmt == "md":
        content = _read_file(DESIGN_DIR / "DESIGN.md")
        return {
            "format": "markdown",
            "content": content or "DESIGN.md not found",
            "filename": "JARVIS_DESIGN.md",
        }
    else:
        content = _read_file(DESIGN_DIR / "tokens.css")
        return {
            "format": "css",
            "content": content or "tokens.css not found",
            "filename": "tokens.css",
        }


def handle_system_status() -> Dict[str, Any]:
    healthy = _ollama_healthy()
    return {
        "online": healthy,
        "ollama_running": healthy,
        "model": OLLAMA_MODEL,
        "endpoint": OLLAMA_URL,
        "design_system": "jarvis",
    }


def handle_system_run(args: Dict[str, Any]) -> Dict[str, Any]:
    task = args.get("task", "")
    if not task:
        return {"error": "task is required"}

    system_prompt = (
        "You are AEGIS, a system-administration and diagnostic engine. "
        "Generate a Python script or direct answer for the given task. "
        "Be concise and functional."
    )
    result = _ollama_generate(task, system=system_prompt)
    if result is None:
        return {"success": False, "error": "Ollama generation failed"}
    return {"success": True, "task": task, "output": result}


# ---------------------------------------------------------------------------
# Request dispatcher
# ---------------------------------------------------------------------------

HANDLERS: Dict[str, Any] = {
    "open_design_apply": handle_design_apply,
    "open_design_read": handle_design_read,
    "open_design_export": handle_design_export,
    "system_status": lambda _: handle_system_status(),
    "system_run": handle_system_run,
}


def handle_request(msg: Dict[str, Any]) -> None:
    msg_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params", {})

    if method == "initialize":
        rpc_result(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {
                "tools": {},
            },
            "serverInfo": {
                "name": "aegis-mcp",
                "version": "0.1.0",
            },
        })
        return

    if method == "notifications/initialized":
        return

    if method == "tools/list":
        rpc_result(msg_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        name = params.get("name", "")
        arguments = params.get("arguments", {})
        handler = HANDLERS.get(name)
        if not handler:
            rpc_error(msg_id, -32601, f"Unknown tool: {name}")
            return
        try:
            result = handler(arguments)
            rpc_result(msg_id, {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]})
        except Exception as e:
            logger.exception("Tool %s failed", name)
            rpc_error(msg_id, -32603, str(e))
        return

    if method.startswith("prompts/"):
        rpc_error(msg_id, -32601, "Prompts not supported")
        return

    if method.startswith("resources/"):
        rpc_error(msg_id, -32601, "Resources not supported")
        return

    rpc_error(msg_id, -32601, f"Unknown method: {method}")


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main() -> None:
    logger.info("AEGIS MCP server starting (model=%s)", OLLAMA_MODEL)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            rpc_error(None, -32700, f"Parse error: {e}")
            continue
        try:
            handle_request(msg)
        except Exception as e:
            logger.exception("Fatal error handling request")
            rpc_error(msg.get("id"), -32603, str(e))


if __name__ == "__main__":
    main()
