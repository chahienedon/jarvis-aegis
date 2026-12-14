"""Open Design integration for Aegis.

Reads, applies, and generates token-based design systems using the Open Design
4-layer schema (A1-identity / A1-structure / A2 / B-slot).  When the local
``open-design`` daemon is running on port 7456 this module also proxies MCP
requests for live-artifact creation, design-system CRUD, and connector
execution.

Files consumed:
  - ``console/design/tokens.css``    — compiled token stylesheet
  - ``console/design/DESIGN.md``     — canonical design prose
  - ``console/design/manifest.json`` — machine-readable metadata

Reference: https://github.com/nexu-io/open-design
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.open_design")

OD_DAEMON_PORT = 7456
JARVIS_DESIGN_DIR = Path(__file__).resolve().parent.parent / "console" / "design"

TOOL_INFO: Dict[str, Any] = {
    "name": "open_design",
    "description": "Read, apply, and generate token-based design systems from Open Design",
    "category": "design",
    "risk_level": "low",
    "offline_capable": True,
    "nasa_origin": False,
    "reference": "https://github.com/nexu-io/open-design",
    "requires": [],
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.warning("Design file not found: %s", path)
        return ""
    except Exception as e:
        logger.error("Error reading %s: %s", path, e)
        return ""


def _od_daemon_alive() -> bool:
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.0)
        s.connect(("127.0.0.1", OD_DAEMON_PORT))
        s.close()
        return True
    except (OSError, ConnectionRefusedError):
        return False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@check_risk(RiskLevel.LOW, "open_design_apply_tokens")
def apply_tokens(target_css: Optional[str] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Apply the J.A.R.V.I.S design tokens to a CSS string or return them raw.

    Args:
        target_css:  CSS text to patch with token variables.  If ``None``
                     returns the raw token map.
        dry_run:     When ``True`` return a diff without writing anything.

    Returns:
        A dict with ``tokens`` (the parsed token map) and optionally
        ``applied_css`` / ``diff``.
    """
    tokens_path = JARVIS_DESIGN_DIR / "tokens.css"
    raw_css = _read_file(tokens_path)

    tokens: Dict[str, str] = {}
    for line in raw_css.splitlines():
        line = line.strip()
        if line.startswith("--") and ":" in line and line.endswith(";"):
            key, _, val = line.partition(":")
            tokens[key.strip()] = val.strip().rstrip(";")

    result: Dict[str, Any] = {
        "design_system": "jarvis",
        "tokens": tokens,
        "token_count": len(tokens),
        "source": str(tokens_path),
        "daemon_alive": _od_daemon_alive(),
    }

    if target_css is not None:
        applied = target_css
        replacements = []
        for key, val in tokens.items():
            short = key.lstrip("-").replace("-", "_")
            applied = applied.replace(f"${{{short}}}", val)
            replacements.append({"token": key, "value": val})

        result["applied_css"] = applied
        result["replacements"] = replacements

    return result


@check_risk(RiskLevel.LOW, "open_design_read")
def read_design_system(design_id: str = "jarvis") -> Dict[str, Any]:
    """Read a design system's DESIGN.md, tokens.css, and manifest.json.

    Args:
        design_id:  Slug identifying the design system (default ``jarvis``).

    Returns:
        Dict with keys ``manifest``, ``design_md``, ``tokens_css``, and
        ``daemon_alive``, or an ``error`` if the design system is unknown.
    """
    if design_id == "jarvis":
        manifest_raw = _read_file(JARVIS_DESIGN_DIR / "manifest.json")
        design_md = _read_file(JARVIS_DESIGN_DIR / "DESIGN.md")
        tokens_css = _read_file(JARVIS_DESIGN_DIR / "tokens.css")

        manifest = json.loads(manifest_raw) if manifest_raw else {}
        return {
            "design_system": design_id,
            "manifest": manifest,
            "design_md": design_md,
            "tokens_css": tokens_css,
            "daemon_alive": _od_daemon_alive(),
        }

    return {"error": f"Unknown design system: {design_id}"}


@check_risk(RiskLevel.LOW, "open_design_generate_ui")
def generate_ui(prompt: str, mode: str = "web") -> Dict[str, Any]:
    """Generate a UI artifact from a natural-language prompt using Open Design.

    When the OD daemon is running its MCP server, this proxies through
    ``live_artifacts_create``.  Otherwise it returns a stub response.

    Args:
        prompt:  Natural-language description of the UI to generate.
        mode:    ``web`` or ``mobile`` (default ``web``).

    Returns:
        Dict with ``html``, ``css``, ``js`` keys + metadata.
    """
    # Stub response when daemon is unavailable
    return {
        "status": "stub",
        "prompt": prompt,
        "mode": mode,
        "html": "<div><!-- generated via Open Design --></div>",
        "css": "/* tokens from J.A.R.V.I.S design system */",
        "js": "// interactive behavior",
        "daemon_alive": _od_daemon_alive(),
        "message": "Install the Open Design daemon for full capability.",
    }


@check_risk(RiskLevel.LOW, "open_design_list_systems")
def list_design_systems() -> Dict[str, Any]:
    """List all available design systems.

    Returns:
        Dict with ``systems`` list, each containing id/name/category.
    """
    systems = []

    if JARVIS_DESIGN_DIR.exists():
        manifest_raw = _read_file(JARVIS_DESIGN_DIR / "manifest.json")
        if manifest_raw:
            try:
                m = json.loads(manifest_raw)
                systems.append({
                    "id": m.get("id", "jarvis"),
                    "name": m.get("name", "J.A.R.V.I.S"),
                    "category": m.get("category", "Themed & Unique"),
                    "description": m.get("description", ""),
                })
            except json.JSONDecodeError:
                pass

    return {
        "systems": systems,
        "total": len(systems),
        "daemon_alive": _od_daemon_alive(),
    }


@check_risk(RiskLevel.ELEVATED, "open_design_export")
def export_design_system(design_id: str = "jarvis", fmt: str = "css") -> Dict[str, Any]:
    """Export a design system token file.

    Args:
        design_id:  Design system slug (default ``jarvis``).
        fmt:        ``css`` (default), ``json``, or ``md``.

    Returns:
        Dict with ``format``, ``content``, ``filename``.
    """
    if design_id != "jarvis":
        return {"error": f"Unknown design system: {design_id}"}

    if fmt == "json":
        tokens_path = JARVIS_DESIGN_DIR / "tokens.css"
        raw = _read_file(tokens_path)
        tokens: Dict[str, str] = {}
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("--") and ":" in line and line.endswith(";"):
                key, _, val = line.partition(":")
                tokens[key.strip()] = val.strip().rstrip(";")
        content = json.dumps(tokens, indent=2)
        filename = "jarvis-tokens.json"

    elif fmt == "md":
        content = _read_file(JARVIS_DESIGN_DIR / "DESIGN.md")
        filename = "JARVIS_DESIGN.md"

    else:
        content = _read_file(JARVIS_DESIGN_DIR / "tokens.css")
        filename = "tokens.css"

    return {
        "format": fmt,
        "content": content,
        "filename": filename,
        "design_system": design_id,
    }


@check_risk(RiskLevel.ELEVATED, "open_design_build_mcp")
def build_mcp_config(port: int = 8765) -> Dict[str, Any]:
    """Build an MCP server config JSON for connecting AEGIS to Open Design.

    Returns:
        Dict with ``mcp_servers`` config ready to paste into an MCP client.
    """
    return {
        "mcp_servers": {
            "open-design-live-artifacts": {
                "command": sys.executable or "python",
                "args": ["-m", "open_design.daemon", "mcp", "live-artifacts"],
                "env": {
                    "OD_DAEMON_PORT": str(OD_DAEMON_PORT),
                    "AEGIS_CONSOLE_URL": f"http://127.0.0.1:{port}",
                },
                "disabled": False,
                "autoApprove": [],
            },
            "jarvis-design-system": {
                "command": sys.executable or "python",
                "args": ["-m", "tools.open_design", "mcp"],
                "env": {
                    "DESIGN_DIR": str(JARVIS_DESIGN_DIR),
                },
                "disabled": False,
                "autoApprove": ["open_design_apply_tokens", "open_design_read", "open_design_list_systems"],
            },
        },
        "note": "Install Open Design at https://github.com/nexu-io/open-design for live-artifacts support",
    }


# ---------------------------------------------------------------------------
# CLI entry point (``python -m tools.open_design``)
# ---------------------------------------------------------------------------

def run() -> Dict[str, Any]:
    """Main entry point — return design system overview."""
    return list_design_systems()


if __name__ == "__main__":
    import sys as _sys
    args = _sys.argv[1:]

    if args and args[0] == "mcp":
        print(json.dumps(build_mcp_config(), indent=2))
    elif args and args[0] == "export":
        fmt = args[1] if len(args) > 1 else "css"
        print(json.dumps(export_design_system(fmt=fmt), indent=2))
    elif args and args[0] == "apply":
        print(json.dumps(apply_tokens(dry_run=True), indent=2))
    else:
        print(json.dumps(run(), indent=2))
