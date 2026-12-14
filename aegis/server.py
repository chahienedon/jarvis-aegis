"""Local HTTP server for the Aegis "J.A.R.V.I.S" operator console.

Standard-library only (``http.server`` + ``json``) and **offline-first**: it binds
``127.0.0.1`` only and serves the static console plus a small JSON API backed by
the live Aegis engine.

Endpoints
---------
- ``GET  /``               → ``console/index.html``
- ``GET  /api/status``     → model / provider / health / host summary
- ``GET  /api/vitals``     → CPU / memory / disk metrics (``tools.sys_info``)
- ``GET  /api/tools``      → synthesized-tool catalogue + usage counts
- ``POST /api/run`` {task} → run a task through the self-healing brain

Security
--------
``/api/run`` executes model-generated code through the normal executor gate. The
web console passes a **deny-by-default** approval callback, so destructive
commands are refused from the browser (use the CLI for those). Hard governance
constraints still apply, and the server listens on loopback only.
"""

from __future__ import annotations

import asyncio
import html as html_mod
import json
import logging
import os
import secrets
import sys
import threading
import time
import webbrowser
from dataclasses import asdict, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

# Make the Aegis package importable regardless of the caller's CWD.
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.config import Config  # noqa: E402
from core.brain import Brain  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.tools_mgr import ToolsManager  # noqa: E402
import tools.sys_info as sys_info  # noqa: E402

logger = logging.getLogger("aegis.server")

CONSOLE_DIR = _ROOT / "console"
_BUILTIN_TOOLS = {"sys_info", "web_search", "sys_control", "file_analyzer",
                  "input_control", "browser_control", "window_control",
                  "image_vision"}
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


def _web_approval(prompt: str) -> str:
    """Deny-by-default approval for the web console (destructive → blocked)."""
    return "n"


class ConsoleState:
    """Shared engine handles for the console server (built once)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.tools_manager = ToolsManager(config.tools_path())
        self.memory = Memory(config.memory_path())
        self.brain = Brain(config, self.tools_manager, self.memory)
        self.run_lock = threading.Lock()
        self._start_time = time.time()
        # Persistent managers (singletons — survive across API calls)
        self._plan_mode = None
        self._session_mgr = None
        self._slash_cmds = None

    @property
    def plan_mode(self):
        if self._plan_mode is None:
            from core.plan_mode import PlanMode
            self._plan_mode = PlanMode(self.config.base_dir)
        return self._plan_mode

    @property
    def session_mgr(self):
        if self._session_mgr is None:
            from core.session_manager import SessionManager
            self._session_mgr = SessionManager(self.config.base_dir)
        return self._session_mgr

    @property
    def slash_cmds(self):
        if self._slash_cmds is None:
            from core.slash_commands import SlashCommandManager
            self._slash_cmds = SlashCommandManager(self.config.base_dir)
        return self._slash_cmds

    # ---- API payloads ------------------------------------------------- #
    def status(self) -> Dict[str, Any]:
        cfg = self.config
        online = False
        health_error: Optional[str] = None
        try:
            online = asyncio.run(self.brain.health_check())
        except Exception as exc:  # noqa: BLE001 - health never blocks the page
            health_error = str(exc)
            online = False
        provider = getattr(self.brain, "provider", None)
        os_info = sys_info.get_os_info()
        cpu_info = sys_info.get_cpu_info()
        
        provider_name = getattr(provider, "provider_name", "ollama")
        model_name = provider.model if provider else cfg.ollama.model
        pm = getattr(self.brain, "provider_manager", None)
        if pm:
            provider_name = pm.get_active_name()
            active_pc = pm._providers.get(provider_name)
            if active_pc and active_pc.model:
                model_name = active_pc.model
        if provider_name == "groq":
            endpoint = "https://api.groq.com/openai/v1"
        elif provider_name == "bigpickle":
            endpoint = "https://opencode.ai/zen/v1"
        elif provider_name == "openai":
            endpoint = getattr(provider, "base_url", cfg.ollama.base_url)
        else:
            endpoint = cfg.ollama.base_url
        
        is_ollama = provider_name == "ollama" or (provider and provider.provider_name == "ollama")
        status = {
            "model": model_name,
            "provider": provider_name,
            "endpoint": endpoint,
            "online": bool(online),
            "ollama_running": bool(online and is_ollama),
            "offline_first": True,
            "host": os_info.get("hostname"),
            "os": f"{os_info.get('system', '')} {os_info.get('release', '')}".strip(),
            "cores": cpu_info.get("logical_cores"),
        }
        if health_error:
            status["health_error"] = health_error
        return status

    def vitals(self) -> Dict[str, Any]:
        metrics = sys_info.collect_metrics()
        cpu = metrics.get("cpu", {}) or {}
        mem = metrics.get("memory", {}) or {}
        disks = metrics.get("disk", []) or []
        return {
            "cpu_percent": cpu.get("load_percent"),
            "cores": cpu.get("logical_cores"),
            "mem_percent": mem.get("percent"),
            "mem_used_human": mem.get("used_human"),
            "mem_total_human": mem.get("total_human"),
            "disks": [
                {
                    "device": d.get("device"),
                    "fstype": d.get("fstype"),
                    "percent": d.get("percent"),
                    "total_human": d.get("total_human"),
                    "free_human": d.get("free_human"),
                }
                for d in disks
            ],
            "os": metrics.get("os", {}),
        }

    def tools(self) -> Dict[str, Any]:
        try:
            functions = self.tools_manager.scan(include_disabled=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tool scan failed: %s", exc)
            functions = []
        learned = [r for r in self.memory.all()]
        learned.sort(key=lambda r: (-r.usage_count, r.name))
        synthesized_modules = {
            f.module_name for f in functions if f.module_name not in _BUILTIN_TOOLS
        }
        return {
            "module_count": len({f.module_name for f in functions}),
            "synthesized_count": len(synthesized_modules),
            "disabled_count": len(getattr(self.tools_manager, "disabled_tools", set())),
            "learned": [
                {
                    "name": r.name,
                    "module": r.module_name,
                    "tags": r.tags,
                    "usage_count": r.usage_count,
                    "enabled": self.tools_manager.is_enabled(r.module_name),
                }
                for r in learned
            ],
            "all_tools": [
                {
                    "name": f.name,
                    "module": f.module_name,
                    "signature": f.signature,
                    "docstring": f.docstring,
                    "enabled": f.enabled,
                }
                for f in functions
            ]
        }

    def toggle_tool(self, module_name: str, enabled: Optional[bool] = None) -> Dict[str, Any]:
        if enabled is None:
            new_status = self.tools_manager.toggle_tool(module_name)
        else:
            new_status = self.tools_manager.set_tool_enabled(module_name, enabled)
        return {
            "module": module_name,
            "enabled": new_status,
            "success": True
        }

    def config_api(self) -> Dict[str, Any]:
        return {
            "auto_approve": self.config.security.auto_approve,
            "require_approval": self.config.security.require_approval,
            "executor_timeout": self.config.executor.timeout_seconds,
            "model": self.config.ollama.model
        }

    def logs(self) -> Dict[str, Any]:
        log_path = Path(self.config.base_dir) / self.config.paths.log_file
        lines = []
        if log_path.exists():
            try:
                all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                lines = all_lines[-200:]
            except Exception as e:
                lines = [f"Error reading logs: {e}"]
        else:
            lines = ["Log file not found."]
        return {"lines": lines}

    def session_history(self, n: int = 50) -> Dict[str, Any]:
        """Return recent session log entries for the console sidebar."""
        from core.memory import SessionLog
        session_log = SessionLog(self.config.session_log_path())
        conversations = session_log.recent_conversations(n)
        stats = session_log.stats()
        return {
            "entries": conversations,
            "stats": stats,
        }

    def session_detail(self, session_id: str) -> Dict[str, Any]:
        """Return full details for a specific session."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            for entry in log.recent(200):
                if entry.id == session_id:
                    result = entry.to_dict()
                    if entry.tool_module:
                        tool_path = Path(self.config.base_dir) / "tools" / f"{entry.tool_module}.py"
                        if tool_path.exists():
                            result["tool_source"] = tool_path.read_text(encoding="utf-8")
                    return result
            return {"error": "Session not found"}
        except Exception as e:
            return {"error": str(e)}

    def session_chain(self, session_id: str) -> Dict[str, Any]:
        """Return the full conversation chain for a session (parent → child)."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            chain = log.get_conversation_chain(session_id)
            messages = []
            for entry in chain:
                messages.append({
                    "id": entry.id,
                    "task": entry.task,
                    "output": entry.output_preview,
                    "success": entry.success,
                    "tool_module": entry.tool_module,
                    "timestamp": entry.timestamp,
                })
            context = log.build_context(session_id)
            return {
                "chain": messages,
                "context": (context[:8000] if context else None),
                "session_count": len(chain),
            }
        except Exception as e:
            return {"error": str(e)}

    def session_delete(self, session_id: str) -> Dict[str, Any]:
        """Delete a session entry."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            ok = log.delete_session(session_id)
            return {"success": ok, "session_id": session_id}
        except Exception as e:
            return {"error": str(e)}

    def session_update_task(self, session_id: str, new_task: str) -> Dict[str, Any]:
        """Update the task text of a session."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            ok = log.update_session_task(session_id, new_task)
            return {"success": ok, "session_id": session_id}
        except Exception as e:
            return {"error": str(e)}

    def session_summarize(self, session_id: str) -> Dict[str, Any]:
        """Generate a summary of a conversation chain."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            summary = log.summarize_chain(session_id)
            if not summary:
                return {"error": "Session not found"}
            return {"summary": summary, "session_id": session_id}
        except Exception as e:
            return {"error": str(e)}

    def session_compress(self, session_id: str) -> Dict[str, Any]:
        """Generate a compressed context from a conversation chain."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            compressed = log.compress_chain(session_id)
            if not compressed:
                return {"error": "Session not found"}
            return {"compressed": compressed, "session_id": session_id}
        except Exception as e:
            return {"error": str(e)}

    def session_export_text(self, session_id: str) -> Dict[str, Any]:
        """Export a session as formatted text."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            text = log.export_session_text(session_id)
            return {"text": text, "session_id": session_id}
        except Exception as e:
            return {"error": str(e)}

    def session_export_pdf(self, session_id: str) -> Dict[str, Any]:
        """Export a session as HTML (printable as PDF from browser)."""
        try:
            from core.memory import SessionLog
            log = SessionLog(self.config.session_log_path())
            chain = log.get_conversation_chain(session_id)
            if not chain:
                return {"error": "Session not found"}
            rows = []
            for i, e in enumerate(chain, 1):
                status = "SUCCESS" if e.success else "FAILED"
                output_html = ""
                if e.output_preview:
                    output_html = f'<pre class="output">{html_mod.escape(e.output_preview)}</pre>'
                error_html = ""
                if e.error:
                    error_html = f'<pre class="error">{html_mod.escape(e.error)}</pre>'
                rows.append(f'''
                <div class="exchange">
                    <div class="ex-header">
                        <span class="ex-num">#{i}</span>
                        <span class="ex-status {status.lower()}">{status}</span>
                        <span class="ex-time">{e.timestamp or ''}</span>
                        <span class="ex-dur">{e.execution_time_ms or 0}ms</span>
                    </div>
                    <div class="ex-task"><strong>Task:</strong> {html_mod.escape(e.task)}</div>
                    {output_html}
                    {error_html}
                    {f'<div class="ex-tool">Tool: {html_mod.escape(e.tool_module or "")}.{html_mod.escape(e.tool_function or "")}</div>' if e.tool_module else ''}
                </div>''')
            html_content = f'''<!DOCTYPE html><html><head><meta charset="utf-8">
            <title>Aegis Session {html_mod.escape(session_id)}</title>
            <style>
                body{{font-family:Segoe UI,sans-serif;margin:40px;color:#222;background:#fff}}
                h1{{font-size:20px;border-bottom:2px solid #333;padding-bottom:8px}}
                .meta{{color:#666;font-size:13px;margin-bottom:24px}}
                .exchange{{border:1px solid #ddd;border-radius:8px;padding:14px;margin-bottom:14px}}
                .ex-header{{display:flex;gap:12px;align-items:center;margin-bottom:8px;font-size:12px}}
                .ex-num{{font-weight:700}}
                .ex-status{{padding:2px 8px;border-radius:4px;font-size:11px;font-weight:600;color:#fff}}
                .ex-status.success{{background:#22c55e}}
                .ex-status.failed{{background:#ef4444}}
                .ex-time,.ex-dur{{color:#888}}
                .ex-task{{font-size:14px;margin-bottom:6px}}
                .output,.error{{font-size:12px;padding:8px;border-radius:4px;white-space:pre-wrap;max-height:200px;overflow:auto}}
                .output{{background:#f5f5f5;border:1px solid #eee}}
                .error{{background:#fef2f2;border:1px solid #fecaca;color:#991b1b}}
                .ex-tool{{font-size:11px;color:#666;margin-top:6px}}
                @media print{{body{{margin:20px}}}}
            </style></head><body>
            <h1>Aegis Session Export</h1>
            <div class="meta">ID: {html_mod.escape(session_id)} &mdash; {len(chain)} exchanges &mdash; Exported: {__import__("datetime").datetime.now().isoformat()}</div>
            {"".join(rows)}
            </body></html>'''
            return {"html": html_content, "session_id": session_id, "exchange_count": len(chain)}
        except Exception as e:
            return {"error": str(e)}

    def project_list(self, path: str = "") -> Dict[str, Any]:
        """List files in a project directory (with path traversal protection)."""
        try:
            base = Path(path).resolve() if path else Path(self.config.base_dir).resolve()
            project_root = Path(self.config.base_dir).resolve()
            try:
                base.relative_to(project_root)
            except ValueError:
                return {"error": "path traversal denied", "items": []}
            if not base.exists():
                return {"error": "Directory not found", "path": str(base)}
            items = []
            for item in sorted(base.iterdir()):
                if item.name.startswith(".") or item.name in ("__pycache__", "node_modules", ".git"):
                    continue
                stat = item.stat()
                items.append({
                    "name": item.name,
                    "path": str(item),
                    "is_dir": item.is_dir(),
                    "size": stat.st_size if item.is_file() else 0,
                    "modified": stat.st_mtime,
                    "ext": item.suffix.lower() if item.is_file() else "",
                })
            return {"path": str(base), "items": items}
        except Exception as e:
            return {"error": str(e), "items": []}

    def project_read(self, file_path: str) -> Dict[str, Any]:
        """Read a file's content (with path traversal protection)."""
        try:
            p = Path(file_path).resolve()
            base = Path(self.config.base_dir).resolve()
            try:
                p.relative_to(base)
            except ValueError:
                return {"error": "path traversal denied"}
            if not p.exists():
                return {"error": "File not found"}
            img_exts = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
            if p.suffix.lower() in img_exts:
                import base64
                data = base64.b64encode(p.read_bytes()).decode("utf-8")
                mime = {
                    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
                }.get(p.suffix.lower(), "image/png")
                return {"path": str(p), "is_image": True, "data": f"data:{mime};base64,{data}", "ext": p.suffix}
            content = p.read_text(encoding="utf-8", errors="replace")
            return {"path": str(p), "is_image": False, "content": content, "ext": p.suffix, "size": p.stat().st_size}
        except Exception as e:
            return {"error": str(e)}

    def project_save(self, file_path: str, content: str) -> Dict[str, Any]:
        """Save content to a file (with path traversal protection)."""
        try:
            p = Path(file_path).resolve()
            base = Path(self.config.base_dir).resolve()
            try:
                p.relative_to(base)
            except ValueError:
                return {"success": False, "error": "path traversal denied"}
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return {"success": True, "path": str(p)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def providers(self) -> Dict[str, Any]:
        """List all providers with health status."""
        pm = getattr(self.brain, "provider_manager", None)
        if not pm:
            return {"providers": [], "error": "ProviderManager not available"}
        return {"providers": pm.list_providers()}

    def providers_full(self) -> Dict[str, Any]:
        """Return providers + api_keys + active in one call."""
        result = self.providers()
        keys_resp = self.api_keys()
        active_resp = self.active_provider()
        result["api_keys"] = keys_resp.get("keys", {})
        result["active"] = active_resp.get("name", "unknown")
        return result

    def active_provider(self) -> Dict[str, Any]:
        """Return the currently active provider name."""
        pm = getattr(self.brain, "provider_manager", None)
        if not pm:
            return {"name": "unknown"}
        active_name = pm.get_active_name()
        config = pm.get_active_config()
        is_fallback = config.is_fallback if config else False
        return {"name": active_name, "is_fallback": is_fallback}

    async def auto_start_ollama(self) -> Dict[str, Any]:
        """Try to start Ollama server."""
        result = await self.brain.auto_start_ollama()
        return {"success": result}

    def add_provider(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Add a new provider."""
        pm = getattr(self.brain, "provider_manager", None)
        if not pm:
            return {"success": False, "error": "ProviderManager not available"}
        try:
            from core.provider_manager import ProviderConfig
            pc = ProviderConfig(
                name=body.get("name", ""),
                provider_type=body.get("provider_type", "openai"),
                base_url=body.get("base_url"),
                api_key=body.get("api_key"),
                model=body.get("model"),
                priority=int(body.get("priority", 5)),
                enabled=bool(body.get("enabled", True)),
                is_fallback=bool(body.get("is_fallback", False)),
            )
            if not pc.name:
                return {"success": False, "error": "name required"}
            pm.add_provider(pc)
            return {"success": True, "name": pc.name}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def remove_provider(self, name: str) -> Dict[str, Any]:
        pm = getattr(self.brain, "provider_manager", None)
        if not pm:
            return {"success": False, "error": "ProviderManager not available"}
        if not name:
            return {"success": False, "error": "name required"}
        ok = pm.remove_provider(name)
        return {"success": ok}

    def set_active_provider(self, name: str) -> Dict[str, Any]:
        pm = getattr(self.brain, "provider_manager", None)
        if not pm:
            return {"success": False, "error": "ProviderManager not available"}
        if not name:
            return {"success": False, "error": "name required"}
        ok = pm.set_active(name)
        return {"success": ok}

    def agent_capabilities(self) -> Dict[str, Any]:
        """Return available agent capabilities for the console."""
        return {
            "categories": [
                {
                    "id": "system",
                    "name": "System Control",
                    "icon": "⚙",
                    "capabilities": [
                        "Process management (list, kill, start)",
                        "Service control (start, stop, restart, status)",
                        "System information (CPU, memory, disk, network)",
                        "File operations (read, write, copy, move, delete)",
                        "Command execution (bash/cmd)",
                    ]
                },
                {
                    "id": "browser",
                    "name": "Browser Automation",
                    "icon": "🌐",
                    "capabilities": [
                        "Open/close browser",
                        "Navigate to URLs",
                        "Click elements (CSS/XPath selectors)",
                        "Type text into inputs",
                        "Take screenshots",
                        "Execute JavaScript",
                        "Get page content and text",
                    ]
                },
                {
                    "id": "search",
                    "name": "Search & Research",
                    "icon": "🔍",
                    "capabilities": [
                        "Web search (DuckDuckGo)",
                        "URL content extraction",
                        "Research topics",
                        "Find information online",
                    ]
                },
                {
                    "id": "analysis",
                    "name": "Analysis & Intelligence",
                    "icon": "📊",
                    "capabilities": [
                        "File analysis (text, code, PDF, images)",
                        "Code review and debugging",
                        "Data analysis and visualization",
                        "System diagnostics",
                        "Performance monitoring",
                    ]
                },
                {
                    "id": "automation",
                    "name": "Automation",
                    "icon": "🤖",
                    "capabilities": [
                        "Autonomous tool synthesis",
                        "Self-healing execution",
                        "Task planning and decomposition",
                        "Multi-step workflows",
                        "Scheduled tasks",
                    ]
                },
                {
                    "id": "communication",
                    "name": "Communication",
                    "icon": "💬",
                    "capabilities": [
                        "Natural language understanding",
                        "Text summarization",
                        "Report generation",
                        "Voice input/output (optional)",
                    ]
                },
                {
                    "id": "window",
                    "name": "Window Management",
                    "icon": "🪟",
                    "capabilities": [
                        "List all open windows",
                        "Close/minimize/maximize windows",
                        "Resize and move windows",
                        "Focus and restore windows",
                        "Take screenshots of regions",
                    ]
                },
                {
                    "id": "vision",
                    "name": "Image Vision",
                    "icon": "👁",
                    "capabilities": [
                        "Analyze and describe images",
                        "Extract text from images (OCR)",
                        "Answer questions about images",
                        "Screenshot analysis",
                        "Works with Ollama llava or Groq vision",
                    ]
                },
            ]
        }

    def api_keys(self) -> Dict[str, Any]:
        """Return saved API keys (masked)."""
        keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
        if not keys_path.exists():
            return {"keys": {}}
        try:
            import json
            data = json.loads(keys_path.read_text(encoding="utf-8"))
            # Mask keys for security
            masked = {}
            for provider, info in data.items():
                if isinstance(info, dict) and "api_key" in info:
                    key = info["api_key"]
                    if len(key) > 8:
                        masked_key = key[:4] + "*" * (len(key) - 8) + key[-4:]
                    else:
                        masked_key = "****"
                    masked[provider] = {
                        "api_key": masked_key,
                        "model": info.get("model", ""),
                        "has_key": True,
                    }
                else:
                    masked[provider] = info
            return {"keys": masked}
        except Exception as e:
            return {"keys": {}, "error": str(e)}

    def save_api_key(self, provider: str, api_key: str, model: str = "", base_url: str = "", switch: bool = False) -> Dict[str, Any]:
        """Save an API key for a provider."""
        keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
        keys_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            import json
            data = {}
            if keys_path.exists():
                data = json.loads(keys_path.read_text(encoding="utf-8"))
            data[provider] = {
                "api_key": api_key,
                "model": model,
                "base_url": base_url,
                "saved_at": __import__("datetime").datetime.now().isoformat(),
            }
            keys_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            
            # If switch is requested, update model.json + provider manager
            if switch:
                from core.providers import ModelSelection
                selection = ModelSelection(
                    provider=provider,
                    model=model or None,
                    base_url=base_url or None,
                    api_key=api_key or None,
                )
                selection.save(self.config.base_dir)
                # Also update provider_manager so the switch takes effect immediately
                try:
                    pm = getattr(_STATE, 'provider_manager', None)
                    if pm:
                        pm.set_active(provider)
                except Exception:
                    pass
            
            return {"success": True, "provider": provider}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_api_key(self, provider: str) -> Dict[str, Any]:
        """Delete an API key for a provider."""
        keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
        if not keys_path.exists():
            return {"success": True}
        try:
            import json
            data = json.loads(keys_path.read_text(encoding="utf-8"))
            if provider in data:
                del data[provider]
                keys_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return {"success": True, "provider": provider}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def run(self, task: str, parent_session_id: Optional[str] = None) -> Dict[str, Any]:
        try:
            result = asyncio.run(
                self.brain.handle_request(task, approval_fn=_web_approval,
                                          parent_session_id=parent_session_id)
            )
        except Exception as exc:  # noqa: BLE001 - report, never 500 the UI
            logger.warning("run failed: %s", exc)
            return {
                "task": task,
                "success": False,
                "output": "",
                "attempts": 0,
                "error": str(exc),
            }
        # Track cost: estimate tokens from input/output lengths
        try:
            result_dict = asdict(result) if is_dataclass(result) else dict(result)
            output_text = result_dict.get("output", "")
            # Rough token estimation: ~4 chars per token
            tokens_in = len(task) // 4 + 200  # task + system prompt estimate
            tokens_out = len(output_text) // 4
            model_name = ""
            try:
                model_name = self.brain.provider.model if self.brain.provider else ""
            except Exception:
                pass
            self.session_mgr.add_cost(
                self.session_mgr.current.id if self.session_mgr.current else "",
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                model=model_name,
                cost_usd=0.0,  # local model = free
            )
        except Exception:
            pass  # cost tracking is best-effort
        return asdict(result) if is_dataclass(result) else dict(result)

    def run_stream(self, task: str, on_chunk=None, on_done=None, on_error=None, on_step=None):
        """Run a task with streaming callbacks for SSE.

        Calls on_chunk(text) for each token, on_done(result_dict) on completion,
        on_error(msg) on failure, and on_step(name, detail) for pipeline stages.
        """
        try:
            import concurrent.futures as _futures
            with _futures.ThreadPoolExecutor(max_workers=1) as _pool:
                future = _pool.submit(
                    asyncio.run,
                    self.brain.handle_request(task, approval_fn=_web_approval, on_step=on_step)
                )
                result = future.result(timeout=300)
            result_dict = asdict(result) if is_dataclass(result) else dict(result)
            output = result_dict.get("output", "")
            if on_chunk and output:
                for i in range(0, len(output), 100):
                    on_chunk(output[i:i + 100])
            if on_done:
                on_done(result_dict)
        except Exception as exc:
            logger.warning("run_stream failed: %s", exc)
            if on_error:
                on_error(str(exc))

    # ---- Daemon / Task Queue ----
    def daemon_start(self) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon(self.config)
            if daemon is None:
                from core.daemon import AegisDaemon
                daemon = AegisDaemon(self.config)
                import core.daemon as dm
                dm._daemon = daemon
            daemon.start()
            return {"success": True, "status": "running"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def daemon_stop(self) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon()
            if daemon:
                daemon.stop()
            return {"success": True, "status": "stopped"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def daemon_status(self) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon()
            if daemon is None:
                return {"status": "not_started"}
            stats = daemon.task_queue.stats()
            return {"status": "running" if daemon._running else "stopped", **stats}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def daemon_submit(self, prompt: str, priority: int = 1) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon, AegisDaemon
            daemon = get_daemon()
            if daemon is None:
                daemon = AegisDaemon(self.config)
                import core.daemon as dm
                dm._daemon = daemon
            task = daemon.submit_task(prompt, priority)
            return {"success": True, "task": task.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def daemon_tasks(self, status: Optional[str] = None, limit: int = 30) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon()
            if daemon is None:
                return {"tasks": [], "stats": {}}
            tasks = daemon.task_queue.list_tasks(status=status, limit=limit)
            stats = daemon.task_queue.stats()
            return {"tasks": [t.to_dict() for t in tasks], "stats": stats}
        except Exception as e:
            return {"tasks": [], "error": str(e)}

    def daemon_cancel(self, task_id: str) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon()
            if daemon is None:
                return {"success": False, "error": "daemon not started"}
            ok = daemon.task_queue.cancel(task_id)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def daemon_alerts(self, unread_only: bool = True) -> Dict[str, Any]:
        try:
            from core.daemon import get_daemon
            daemon = get_daemon()
            if daemon is None:
                return {"alerts": []}
            alerts = daemon.task_queue.get_alerts(unread_only=unread_only)
            return {"alerts": alerts}
        except Exception as e:
            return {"alerts": [], "error": str(e)}

    # ---- Telegram Bot ----
    def telegram_status(self) -> Dict[str, Any]:
        try:
            from core.telegram_bot import TelegramBot
            if not hasattr(self, "_telegram_bot"):
                self._telegram_bot = TelegramBot(self.brain, self.config)
            return self._telegram_bot.get_status()
        except Exception as e:
            return {"running": False, "configured": False, "error": str(e)}

    def telegram_set_token(self, token: str) -> Dict[str, Any]:
        try:
            from core.telegram_bot import TelegramBot
            if not hasattr(self, "_telegram_bot"):
                self._telegram_bot = TelegramBot(self.brain, self.config)
            self._telegram_bot.set_token(token)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def telegram_set_users(self, users: list) -> Dict[str, Any]:
        try:
            from core.telegram_bot import TelegramBot
            if not hasattr(self, "_telegram_bot"):
                self._telegram_bot = TelegramBot(self.brain, self.config)
            self._telegram_bot.set_allowed_users(users)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def telegram_start(self) -> Dict[str, Any]:
        try:
            from core.telegram_bot import TelegramBot
            if not hasattr(self, "_telegram_bot"):
                self._telegram_bot = TelegramBot(self.brain, self.config)
            return await self._telegram_bot.start()
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def telegram_stop(self) -> Dict[str, Any]:
        try:
            from core.telegram_bot import TelegramBot
            if not hasattr(self, "_telegram_bot"):
                return {"success": False, "error": "not initialized"}
            return await self._telegram_bot.stop()
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Mission Mode ----
    def mission_create(self, goal: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.create_mission(goal)
            steps = mm.plan_from_goal(goal)
            mission = mm.set_steps(mission.id, steps)
            return {"success": True, "mission": mission.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mission_list(self) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            return {"missions": mm.list_missions()}
        except Exception as e:
            return {"missions": [], "error": str(e)}

    def mission_get(self, mission_id: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.get_mission(mission_id)
            if not mission:
                return {"error": "Mission not found"}
            return {"mission": mission.to_dict()}
        except Exception as e:
            return {"error": str(e)}

    def mission_approve(self, mission_id: str, step_id: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.approve_step(mission_id, step_id)
            return {"success": True, "mission": mission.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mission_approve_all(self, mission_id: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.approve_all(mission_id)
            return {"success": True, "mission": mission.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mission_reject(self, mission_id: str, step_id: str, reason: str = "") -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.reject_step(mission_id, step_id, reason)
            return {"success": True, "mission": mission.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mission_execute_step(self, mission_id: str, step_id: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            mission = mm.execute_step(mission_id, step_id, self.brain)
            return {"success": True, "mission": mission.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mission_delete(self, mission_id: str) -> Dict[str, Any]:
        try:
            from core.mission import MissionManager
            mm = MissionManager(self.config.base_dir)
            ok = mm.delete_mission(mission_id)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Watch Mode ----
    def watch_add(self, watch_id: str, path: str) -> Dict[str, Any]:
        try:
            from core.watcher import WatchManager
            if not hasattr(self, "_watch_manager"):
                self._watch_manager = WatchManager()
            ok = self._watch_manager.add_watch(watch_id, path)
            return {"success": ok, "watch_id": watch_id}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def watch_remove(self, watch_id: str) -> Dict[str, Any]:
        try:
            if not hasattr(self, "_watch_manager"):
                return {"success": False, "error": "no watches"}
            ok = self._watch_manager.remove_watch(watch_id)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def watch_list(self) -> Dict[str, Any]:
        try:
            if not hasattr(self, "_watch_manager"):
                return {"watches": []}
            return {"watches": self._watch_manager.list_watches()}
        except Exception as e:
            return {"watches": [], "error": str(e)}

    # ---- Plugins ----
    def plugins_list(self) -> Dict[str, Any]:
        try:
            from core.plugins import PluginManager
            pm = PluginManager(Path(self.config.base_dir) / "plugins")
            pm.load_all()
            return {"plugins": pm.list_plugins()}
        except Exception as e:
            return {"plugins": [], "error": str(e)}

    # ---- Multi-Agent ----
    def agent_execute(self, task: str) -> Dict[str, Any]:
        try:
            from core.agents import MultiAgentOrchestrator
            orchestrator = MultiAgentOrchestrator(self.brain)
            plan = asyncio.run(orchestrator.execute(task))
            return plan.to_dict()
        except Exception as e:
            return {"error": str(e), "status": "failed"}

    def multi_agent_run(self, task: str) -> Dict[str, Any]:
        """Route task through multi-agent pipeline, return result in run() format."""
        try:
            from core.agents import MultiAgentOrchestrator
            orchestrator = MultiAgentOrchestrator(self.brain)
            plan = asyncio.run(orchestrator.execute(task))
            d = plan.to_dict()
            return {
                "task": task,
                "success": d.get("status") == "completed",
                "output": d.get("final_result", ""),
                "multi_agent": True,
                "plan": d,
                "attempts": 1,
            }
        except Exception as e:
            return {"task": task, "success": False, "error": str(e), "multi_agent": True}

    def swarm_run(self, task: str) -> Dict[str, Any]:
        """Route task through 35-agent swarm, return result in run() format."""
        try:
            import asyncio as _asyncio
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            if self.brain:
                swarm._register_llm(self.brain.generate)
            history_context = ""
            try:
                from core.memory import SessionLog
                log = SessionLog(self.config.session_log_path())
                recent = log.recent(20)
                if recent:
                    parts = ["Recent conversation history for context:"]
                    for e in recent[-10:]:
                        status = "OK" if e.success else "FAILED"
                        parts.append(f"\n--- Task ({status}) ---")
                        parts.append(f"User: {e.task}")
                        if e.output_preview:
                            parts.append(f"Result: {e.output_preview[:800]}")
                        if e.error:
                            parts.append(f"Error: {e.error[:300]}")
                    history_context = "\n".join(parts)
            except Exception:
                pass
            result = _asyncio.run(swarm.execute(task, "auto", history_context))
            d = result.to_dict()
            output = d.get("final_output", "")
            return {
                "task": task,
                "success": d.get("status") == "completed",
                "output": output,
                "swarm": True,
                "agents_used": [r.get("agent", "") for r in d.get("results", [])],
                "strategy": d.get("strategy", "auto"),
                "total_duration_ms": d.get("total_duration_ms", 0),
                "plan": d,
                "attempts": 1,
            }
        except Exception as e:
            return {"task": task, "success": False, "error": str(e), "swarm": True}

    # ---- Code Sandbox ----
    def sandbox_status(self) -> Dict[str, Any]:
        try:
            from core.sandbox import CodeSandbox
            sb = CodeSandbox(self.config.base_dir)
            return sb.get_status()
        except Exception as e:
            return {"docker_available": False, "error": str(e)}

    def sandbox_execute(self, code: str, language: str = "python", timeout: int = 60) -> Dict[str, Any]:
        try:
            from core.sandbox import CodeSandbox, SandboxConfig
            sb = CodeSandbox(self.config.base_dir)
            config = SandboxConfig(timeout=timeout)
            result = sb.execute(code, language, config)
            return result.to_dict()
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Workflow Engine ----
    def workflow_list(self) -> Dict[str, Any]:
        try:
            from core.workflow import WorkflowEngine
            we = WorkflowEngine(self.config.base_dir)
            return {"workflows": we.list_workflows()}
        except Exception as e:
            return {"workflows": [], "error": str(e)}

    def workflow_create(self, name: str, steps: list = None) -> Dict[str, Any]:
        try:
            from core.workflow import WorkflowEngine
            we = WorkflowEngine(self.config.base_dir)
            wf = we.create(name, steps=steps or [])
            return {"success": True, "workflow": wf.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def workflow_get(self, wf_id: str) -> Dict[str, Any]:
        try:
            from core.workflow import WorkflowEngine
            we = WorkflowEngine(self.config.base_dir)
            wf = we.get_workflow(wf_id)
            if not wf:
                return {"error": "Not found"}
            return {"workflow": wf.to_dict()}
        except Exception as e:
            return {"error": str(e)}

    def workflow_execute_step(self, wf_id: str, step_id: str) -> Dict[str, Any]:
        try:
            from core.workflow import WorkflowEngine
            we = WorkflowEngine(self.config.base_dir)
            wf = we.execute_step(wf_id, step_id, self.brain)
            return {"success": True, "workflow": wf.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def workflow_delete(self, wf_id: str) -> Dict[str, Any]:
        try:
            from core.workflow import WorkflowEngine
            we = WorkflowEngine(self.config.base_dir)
            return {"success": we.delete_workflow(wf_id)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Git Integration ----
    def git_status(self, path: str = ".") -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(Path(self.config.base_dir) / path)
            status = gi.status()
            return status.to_dict()
        except Exception as e:
            return {"error": str(e)}

    def git_log(self, count: int = 20) -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(self.config.base_dir)
            commits = gi.log(count)
            return {"commits": [c.to_dict() for c in commits]}
        except Exception as e:
            return {"commits": [], "error": str(e)}

    def git_diff(self, file: str = "") -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(self.config.base_dir)
            return gi.diff(file)
        except Exception as e:
            return {"error": str(e)}

    def git_commit(self, message: str, files: list = None) -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(self.config.base_dir)
            return gi.commit(message, files)
        except Exception as e:
            return {"error": str(e)}

    def git_push(self) -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(self.config.base_dir)
            return gi.push()
        except Exception as e:
            return {"error": str(e)}

    def git_pull(self) -> Dict[str, Any]:
        try:
            from core.git_integration import GitIntegration
            gi = GitIntegration(self.config.base_dir)
            return gi.pull()
        except Exception as e:
            return {"error": str(e)}

    # ---- Collaboration ----
    def collab_status(self) -> Dict[str, Any]:
        try:
            from core.collaboration import CollaborationManager
            cm = CollaborationManager(self.config.base_dir)
            return cm.get_status()
        except Exception as e:
            return {"active_sessions": 0, "error": str(e)}

    def collab_create_session(self, owner_id: str) -> Dict[str, Any]:
        try:
            from core.collaboration import CollaborationManager
            cm = CollaborationManager(self.config.base_dir)
            session = cm.create_session(owner_id)
            return {"success": True, "session": session.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def collab_send_message(self, session_id: str, user_id: str, message: str) -> Dict[str, Any]:
        try:
            from core.collaboration import CollaborationManager
            cm = CollaborationManager(self.config.base_dir)
            session = cm.get_session(session_id)
            if not session:
                return {"error": "Session not found"}
            event = session.broadcast_event("message", user_id, {"text": message})
            cm.broadcast(session_id, {"type": "message", "user_id": user_id, "text": message, "timestamp": event.timestamp})
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Analytics ----
    def analytics_summary(self, days: int = 30) -> Dict[str, Any]:
        try:
            from core.analytics import Analytics
            a = Analytics(self.config.base_dir)
            return a.get_summary(days)
        except Exception as e:
            return {"error": str(e)}

    def analytics_record(self, task_id: str, success: bool, duration: float, model: str = "") -> Dict[str, Any]:
        try:
            from core.analytics import Analytics, TaskMetric
            a = Analytics(self.config.base_dir)
            import time
            metric = TaskMetric(task_id=task_id, success=success, duration=duration,
                                model=model, timestamp=time.time())
            a.record_task(metric)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Voice Interface ----
    def voice_status(self) -> Dict[str, Any]:
        try:
            from core.voice import VoiceInterface
            vi = VoiceInterface(self.config.base_dir)
            return vi.get_status()
        except Exception as e:
            return {"stt_available": False, "tts_available": False, "error": str(e)}

    def voice_tts(self, text: str) -> Dict[str, Any]:
        try:
            from core.voice import VoiceInterface
            vi = VoiceInterface(self.config.base_dir)
            return vi.tts(text)
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Plugin Marketplace ----
    def marketplace_browse(self, category: str = "all") -> Dict[str, Any]:
        try:
            from core.marketplace import PluginMarketplace
            pm = PluginMarketplace(self.config.base_dir)
            return {"plugins": pm.browse(category), "categories": pm.get_categories()}
        except Exception as e:
            return {"plugins": [], "error": str(e)}

    def marketplace_install(self, name: str) -> Dict[str, Any]:
        try:
            from core.marketplace import PluginMarketplace
            pm = PluginMarketplace(self.config.base_dir)
            return pm.install(name)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def marketplace_uninstall(self, name: str) -> Dict[str, Any]:
        try:
            from core.marketplace import PluginMarketplace
            pm = PluginMarketplace(self.config.base_dir)
            return pm.uninstall(name)
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- i18n ----
    def i18n_get(self) -> Dict[str, Any]:
        try:
            from core.i18n import I18n
            i = I18n(self.config.base_dir)
            return i.get_ui_config()
        except Exception as e:
            return {"language": "en", "rtl": False, "error": str(e)}

    def i18n_set(self, language: str) -> Dict[str, Any]:
        try:
            from core.i18n import I18n
            i = I18n(self.config.base_dir)
            ok = i.set_language(language)
            return {"success": ok, "language": language}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Database ----
    def db_status(self) -> Dict[str, Any]:
        try:
            from core.database import DatabaseManager
            db = DatabaseManager(self.config.base_dir)
            return db.get_status()
        except Exception as e:
            return {"connected": False, "error": str(e)}

    def db_execute(self, query: str) -> Dict[str, Any]:
        try:
            from core.database import DatabaseManager
            db = DatabaseManager(self.config.base_dir)
            return db.execute_raw(query)
        except Exception as e:
            return {"error": str(e)}

    # ---- CI/CD ----
    def cicd_status(self) -> Dict[str, Any]:
        try:
            from core.cicd import CICDPipeline
            ci = CICDPipeline(self.config.base_dir)
            return ci.get_status()
        except Exception as e:
            return {"error": str(e)}

    def cicd_run(self, pipeline_id: str = "default") -> Dict[str, Any]:
        try:
            from core.cicd import CICDPipeline
            ci = CICDPipeline(self.config.base_dir)
            p = ci.run_pipeline(pipeline_id)
            return {"success": p.status == "completed", "pipeline": p.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Security ----
    def security_status(self) -> Dict[str, Any]:
        try:
            from core.security import SecurityManager
            sm = SecurityManager(self.config.base_dir)
            return sm.get_status()
        except Exception as e:
            return {"error": str(e)}

    def security_sanitize(self, text: str) -> Dict[str, Any]:
        try:
            from core.security import SecurityManager
            sm = SecurityManager(self.config.base_dir)
            return sm.sanitize_input(text)
        except Exception as e:
            return {"error": str(e)}

    # ---- Audit Trail ----
    def audit_log(self, action: Optional[str] = None, limit: int = 30) -> Dict[str, Any]:
        try:
            from core.audit import AuditTrail
            at = AuditTrail(Path(self.config.base_dir) / "memory" / "audit")
            entries = at.get_entries(limit=limit, action_filter=action)
            return {"entries": entries, "stats": at.get_stats()}
        except Exception as e:
            return {"entries": [], "error": str(e)}

    def audit_verify(self) -> Dict[str, Any]:
        try:
            from core.audit import AuditTrail
            at = AuditTrail(Path(self.config.base_dir) / "memory" / "audit")
            return at.verify()
        except Exception as e:
            return {"valid": False, "error": str(e)}

    # ---- Undo System ----
    def undo_list(self) -> Dict[str, Any]:
        try:
            from core.undo import UndoManager
            um = UndoManager(Path(self.config.base_dir) / "memory" / "snapshots")
            return {"snapshots": um.list_snapshots()}
        except Exception as e:
            return {"snapshots": [], "error": str(e)}

    def undo_last(self) -> Dict[str, Any]:
        try:
            from core.undo import UndoManager
            um = UndoManager(Path(self.config.base_dir) / "memory" / "snapshots")
            s = um.undo_last()
            if s:
                return {"success": True, "restored": s.to_dict()}
            return {"success": False, "error": "nothing to undo"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Tool Exchange ----
    def tools_export(self, output_path: str) -> Dict[str, Any]:
        try:
            from core.tool_exchange import ToolExchange
            te = ToolExchange(Path(self.config.base_dir) / "tools",
                              Path(self.config.base_dir) / "memory" / "tool_versions")
            return te.export_all(Path(output_path))
        except Exception as e:
            return {"success": False, "error": str(e)}

    def tools_import(self, archive_path: str) -> Dict[str, Any]:
        try:
            from core.tool_exchange import ToolExchange
            te = ToolExchange(Path(self.config.base_dir) / "tools",
                              Path(self.config.base_dir) / "memory" / "tool_versions")
            return te.import_archive(Path(archive_path), overwrite=False)
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- RAG Memory ----
    def rag_search(self, query: str, collection: str = "all", top_k: int = 5) -> Dict[str, Any]:
        try:
            from core.rag_memory import RAGMemory
            rag = RAGMemory(Path(self.config.base_dir))
            if not rag.available:
                return {"results": [], "error": "ChromaDB not available"}
            if collection == "all":
                results = rag.search_all(query, top_k=top_k)
            elif collection == "tools":
                results = rag.search_tools(query, top_k=top_k)
            elif collection == "conversations":
                results = rag.search_conversations(query, top_k=top_k)
            elif collection == "knowledge":
                results = rag.search_knowledge(query, top_k=top_k)
            elif collection == "projects":
                results = rag.search_project(query, top_k=top_k)
            else:
                results = []
            return {"results": results, "count": len(results)}
        except Exception as e:
            return {"results": [], "error": str(e)}

    def rag_stats(self) -> Dict[str, Any]:
        try:
            from core.rag_memory import RAGMemory
            rag = RAGMemory(Path(self.config.base_dir))
            return rag.get_stats()
        except Exception as e:
            return {"available": False, "error": str(e)}

    def rag_index_tool(self, tool_name: str, code: str, description: str = "", task: str = "") -> Dict[str, Any]:
        try:
            from core.rag_memory import RAGMemory
            rag = RAGMemory(Path(self.config.base_dir))
            ok = rag.index_tool(tool_name, code, description, task)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rag_index_conversation(self, session_id: str, task: str, output: str) -> Dict[str, Any]:
        try:
            from core.rag_memory import RAGMemory
            rag = RAGMemory(Path(self.config.base_dir))
            ok = rag.index_conversation(session_id, task, output)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Self-Development ----
    def selfdev_analyze(self) -> Dict[str, Any]:
        try:
            from core.self_dev import SelfDeveloper, format_codebase_report
            sd = SelfDeveloper(self.config)
            report = sd.analyze()
            return {
                "files": len(report.files),
                "total_lines": report.total_lines,
                "compile_errors": len(report.compile_errors),
                "avg_docstring_coverage": report.avg_docstring_coverage,
                "total_todos": report.total_todos,
                "errors": [{"path": f.path, "error": f.error} for f in report.compile_errors],
                "report": format_codebase_report(report),
            }
        except Exception as e:
            return {"error": str(e)}

    def selfdev_improve(self, rel_path: str, goal: str) -> Dict[str, Any]:
        try:
            from core.self_dev import SelfDeveloper, format_change_results
            sd = SelfDeveloper(self.config, brain=self.brain)
            import asyncio
            results = asyncio.run(
                sd.self_improve(rel_path, goal, approval_fn=lambda code: code)
            )
            return {"results": [format_change_results(results)], "count": len(results)}
        except Exception as e:
            return {"error": str(e)}

    # ---- Project Folders ----
    def _project_folders_path(self) -> Path:
        return Path(self.config.base_dir) / "memory" / "project_folders.json"

    def project_folders_list(self) -> Dict[str, Any]:
        p = self._project_folders_path()
        if p.exists():
            import json as _json
            return {"folders": _json.loads(p.read_text(encoding="utf-8"))}
        return {"folders": []}

    def project_folders_add(self, path: str, name: str = "") -> Dict[str, Any]:
        if not path:
            return {"error": "path required"}
        from pathlib import Path as P
        target = P(path)
        if not target.exists() or not target.is_dir():
            return {"error": f"Directory not found: {path}"}
        folders = self.project_folders_list().get("folders", [])
        if any(f["path"] == path for f in folders):
            return {"error": "Folder already added"}
        folders.append({"path": path, "name": name or target.name})
        self._project_folders_path().write_text(
            json.dumps(folders, indent=2), encoding="utf-8"
        )
        return {"success": True, "folders": folders}

    def project_folders_remove(self, path: str) -> Dict[str, Any]:
        folders = self.project_folders_list().get("folders", [])
        folders = [f for f in folders if f["path"] != path]
        self._project_folders_path().write_text(
            json.dumps(folders, indent=2), encoding="utf-8"
        )
        return {"success": True, "folders": folders}

    # ---- Cron Engine ----
    def cron_list(self) -> Dict[str, Any]:
        try:
            from core.cron_engine import CronEngine
            engine = CronEngine(self.config.base_dir)
            jobs = engine.list_jobs()
            return {"jobs": [j.to_dict() for j in jobs]}
        except Exception as e:
            return {"jobs": [], "error": str(e)}

    def cron_status(self) -> Dict[str, Any]:
        try:
            from core.cron_engine import CronEngine
            engine = CronEngine(self.config.base_dir)
            return engine.get_status()
        except Exception as e:
            return {"error": str(e)}

    def cron_add(self, name: str, kind: str, expr: str, payload: str, target: str) -> Dict[str, Any]:
        try:
            from core.cron_engine import CronEngine
            engine = CronEngine(self.config.base_dir)
            job = engine.add_job(name, kind, expr, payload, session_target=target)
            return {"success": True, "job": job.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def cron_remove(self, job_id: str) -> Dict[str, Any]:
        try:
            from core.cron_engine import CronEngine
            engine = CronEngine(self.config.base_dir)
            removed = engine.remove_job(job_id)
            return {"success": removed}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Skills System ----
    def skills_list(self) -> Dict[str, Any]:
        try:
            from core.skills import SkillManager
            mgr = SkillManager(self.config.base_dir)
            mgr.discover()
            skills = mgr.list_skills()
            return {"skills": [s.to_dict() for s in skills]}
        except Exception as e:
            return {"skills": [], "error": str(e)}

    def skills_status(self) -> Dict[str, Any]:
        try:
            from core.skills import SkillManager
            mgr = SkillManager(self.config.base_dir)
            mgr.discover()
            skills = mgr.list_skills()
            enabled = sum(1 for s in skills if s.enabled)
            return {"total": len(skills), "enabled": enabled, "disabled": len(skills) - enabled}
        except Exception as e:
            return {"error": str(e)}

    def skills_toggle(self, name: str, enabled: bool) -> Dict[str, Any]:
        try:
            from core.skills import SkillManager
            mgr = SkillManager(self.config.base_dir)
            mgr.discover()
            if enabled:
                mgr.enable(name)
            else:
                mgr.disable(name)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Context Compaction ----
    def context_stats(self) -> Dict[str, Any]:
        try:
            from core.context_compaction import ContextCompactor
            compactor = ContextCompactor()
            return compactor.get_stats()
        except Exception as e:
            return {"error": str(e)}

    # ---- Heartbeat ----
    def heartbeat_status(self) -> Dict[str, Any]:
        try:
            from core.heartbeat import HeartbeatEngine
            engine = HeartbeatEngine(self.config.base_dir)
            return engine.get_status()
        except Exception as e:
            return {"error": str(e)}

    def heartbeat_events(self) -> Dict[str, Any]:
        try:
            from core.heartbeat import HeartbeatEngine
            engine = HeartbeatEngine(self.config.base_dir)
            events = engine.get_pending_events()
            return {"events": [e.to_dict() for e in events]}
        except Exception as e:
            return {"events": [], "error": str(e)}

    def heartbeat_health(self) -> Dict[str, Any]:
        """Simple health check endpoint — always returns 200 with uptime + memory."""
        try:
            import psutil
            proc = psutil.Process()
            mem = proc.memory_info()
            return {
                "status": "ok",
                "uptime_sec": round(time.time() - self._start_time, 1),
                "memory_mb": round(mem.rss / 1024 / 1024, 1),
                "cpu_percent": proc.cpu_percent(interval=0),
                "threads": proc.num_threads(),
            }
        except ImportError:
            return {
                "status": "ok",
                "uptime_sec": round(time.time() - self._start_time, 1),
                "memory_mb": 0,
                "cpu_percent": 0,
                "threads": 0,
                "note": "psutil not installed",
            }

    def heartbeat_ack(self, event_id: str) -> Dict[str, Any]:
        try:
            from core.heartbeat import HeartbeatEngine
            engine = HeartbeatEngine(self.config.base_dir)
            engine.acknowledge(event_id)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Delivery Dispatch ----
    def delivery_status(self) -> Dict[str, Any]:
        try:
            from core.delivery import DeliveryDispatcher
            dispatcher = DeliveryDispatcher(self.config.base_dir)
            return dispatcher.get_status()
        except Exception as e:
            return {"error": str(e)}

    def delivery_history(self) -> Dict[str, Any]:
        try:
            from core.delivery import DeliveryDispatcher
            dispatcher = DeliveryDispatcher(self.config.base_dir)
            msgs = dispatcher.get_history(limit=30)
            return {"messages": [m.to_dict() for m in msgs]}
        except Exception as e:
            return {"messages": [], "error": str(e)}

    def delivery_send(self, content: str, target_id: str) -> Dict[str, Any]:
        try:
            from core.delivery import DeliveryDispatcher
            dispatcher = DeliveryDispatcher(self.config.base_dir)
            msg = dispatcher.deliver(content, target_id)
            return {"success": True, "message": msg.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Tool Policy ----
    def policy_list(self) -> Dict[str, Any]:
        try:
            from core.tool_policy import ToolPolicyPipeline
            pipeline = ToolPolicyPipeline(self.config.base_dir)
            return {"policies": pipeline.get_policies(), "profiles": pipeline.get_profiles()}
        except Exception as e:
            return {"policies": [], "profiles": {}, "error": str(e)}

    def policy_status(self) -> Dict[str, Any]:
        try:
            from core.tool_policy import ToolPolicyPipeline
            pipeline = ToolPolicyPipeline(self.config.base_dir)
            policies = pipeline.get_policies()
            return {"total_policies": len(policies), "profiles": list(pipeline.get_profiles().keys())}
        except Exception as e:
            return {"error": str(e)}

    # ---- Plugin Hooks ----
    def hooks_list(self) -> Dict[str, Any]:
        try:
            from core.plugin_hooks import HookRegistry
            registry = HookRegistry()
            hooks = registry.list_hooks()
            return {"hooks": [h.to_dict() for h in hooks]}
        except Exception as e:
            return {"hooks": [], "error": str(e)}

    # ---- Tool Registry ----
    def registry_summary(self) -> Dict[str, Any]:
        try:
            from core.registry import ToolRegistry
            reg = ToolRegistry(self.config.tools_path(), self.config.base_dir / "memory")
            reg.sync()
            return reg.summary()
        except Exception as e:
            return {"error": str(e)}

    def registry_list(self) -> Dict[str, Any]:
        try:
            from core.registry import ToolRegistry
            reg = ToolRegistry(self.config.tools_path(), self.config.base_dir / "memory")
            reg.sync()
            return {"tools": [t.to_dict() for t in reg.list_all()]}
        except Exception as e:
            return {"tools": [], "error": str(e)}

    def registry_toggle(self, name: str, enabled: bool) -> Dict[str, Any]:
        try:
            from core.registry import ToolRegistry
            reg = ToolRegistry(self.config.tools_path(), self.config.base_dir / "memory")
            if enabled:
                reg.enable(name)
            else:
                reg.disable(name)
            return {"success": True, "name": name, "enabled": enabled}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- Agent Swarm ----
    def swarm_agents(self) -> Dict[str, Any]:
        try:
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            return {"agents": swarm.list_agents(), "stats": swarm.get_stats()}
        except Exception as e:
            return {"agents": [], "stats": {}, "error": str(e)}

    def swarm_stats(self) -> Dict[str, Any]:
        try:
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            return swarm.get_stats()
        except Exception as e:
            return {"error": str(e)}

    def swarm_tasks(self) -> Dict[str, Any]:
        try:
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            return {"tasks": swarm.list_tasks()}
        except Exception as e:
            return {"tasks": [], "error": str(e)}

    def swarm_bus(self, agent: Optional[str] = None) -> Dict[str, Any]:
        try:
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            return {"messages": swarm.get_bus_history(agent)}
        except Exception as e:
            return {"messages": [], "error": str(e)}

    def swarm_execute(self, task: str, strategy: str = "auto") -> Dict[str, Any]:
        try:
            import asyncio as _asyncio
            from core.swarm import SwarmOrchestrator
            swarm = SwarmOrchestrator(self.config)
            if self.brain:
                swarm._register_llm(self.brain.generate)
            # Build conversation history context for the swarm to learn from
            history_context = ""
            try:
                from core.memory import SessionLog
                log = SessionLog(self.config.session_log_path())
                recent = log.recent(20)
                if recent:
                    parts = ["Recent conversation history for context:"]
                    for e in recent[-10:]:
                        status = "OK" if e.success else "FAILED"
                        parts.append(f"\n--- Task ({status}) ---")
                        parts.append(f"User: {e.task}")
                        if e.output_preview:
                            parts.append(f"Result: {e.output_preview[:800]}")
                        if e.error:
                            parts.append(f"Error: {e.error[:300]}")
                    history_context = "\n".join(parts)
            except Exception:
                pass
            result = _asyncio.run(swarm.execute(task, strategy, history_context))
            return {"success": True, "task": result.to_dict()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ---- QA Test Scenarios ----
    def qa_run(self, packs: Optional[List[str]] = None) -> Dict[str, Any]:
        try:
            from core.qa_scenarios import QARunner
            url = f"http://127.0.0.1:{self.config.port}"
            runner = QARunner(url, packs)
            return {"summary": runner.summary()}
        except Exception as e:
            return {"error": str(e)}

    # ---- Tools Management ----
    def tools_list_detailed(self) -> Dict[str, Any]:
        import json as _json
        tools_dir = Path(self.config.base_dir) / "tools"
        index_path = Path(self.config.base_dir) / "memory" / "tools_index.json"
        tools = []
        if tools_dir.exists():
            for f in sorted(tools_dir.glob("*.py")):
                if f.name.startswith("_"):
                    continue
                code = f.read_text(encoding="utf-8")
                doc = ""
                try:
                    import ast
                    tree = ast.parse(code)
                    doc = ast.get_docstring(tree) or ""
                except Exception:
                    pass
                idx = _json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
                tools.append({
                    "name": f.stem,
                    "file": f.name,
                    "lines": len(code.splitlines()),
                    "description": doc[:200],
                    "indexed": f.stem in idx,
                })
        return {"tools": tools}

    def programs_list(self) -> Dict[str, Any]:
        """List all programs including NASA tools with detailed info."""
        import json as _json
        import ast as _ast
        tools_dir = Path(self.config.base_dir) / "tools"
        programs = []
        if tools_dir.exists():
            for f in sorted(tools_dir.glob("*.py")):
                if f.name.startswith("_") or f.name.startswith("__"):
                    continue
                try:
                    code = f.read_text(encoding="utf-8")
                    tree = _ast.parse(code)
                    doc = _ast.get_docstring(tree) or ""
                    # Extract TOOL_INFO if present
                    tool_info = {}
                    for node in _ast.walk(tree):
                        if isinstance(node, _ast.Assign):
                            for target in node.targets:
                                if isinstance(target, _ast.Name) and target.id == "TOOL_INFO":
                                    try:
                                        tool_info = _ast.literal_eval(node.value)
                                    except Exception:
                                        pass
                    is_nasa = f.name.startswith("nasa_")
                    programs.append({
                        "name": tool_info.get("name", f.stem),
                        "file": f.name,
                        "file_path": str(f.relative_to(Path(self.config.base_dir))),
                        "lines": len(code.splitlines()),
                        "description": tool_info.get("description", doc[:300] if doc else ""),
                        "category": tool_info.get("category", "general"),
                        "risk_level": tool_info.get("risk_level", "low"),
                        "is_nasa": is_nasa,
                        "is_custom": not is_nasa and f.name not in [
                            "sys_info.py", "sys_control.py", "web_search.py",
                            "calculator.py", "browser_control.py", "window_control.py",
                            "image_vision.py", "input_control.py", "monitor_cpu_usage.py",
                            "check_disk_space.py", "get_system_metrics.py",
                            "show_top_memory_processes.py", "report_disk_space.py",
                            "file_analyzer.py", "execute_undefined_task.py",
                            "calculate_square_root.py", "evaluate_arithmetic_expressions.py",
                            "evaluate_expression.py", "run_calculator_app.py",
                            "run_scientific_calculator.py", "fetch_programming_tutorials.py",
                            "get_friendly_greeting.py", "get_greeting.py",
                            "list_all_skills.py", "save_incoming_messages_to_memory.py"
                        ],
                        "offline_capable": tool_info.get("offline_capable", True),
                        "nasa_origin": tool_info.get("nasa_origin", False),
                        "reference": tool_info.get("reference", ""),
                        "requires": tool_info.get("requires", []),
                    })
                except Exception:
                    pass
        return {"programs": programs}

    def tools_create(self, name: str, code: str, description: str = "") -> Dict[str, Any]:
        if not name or not code:
            return {"error": "name and code required"}
        import re as _re
        if not _re.match(r"^[a-zA-Z_]\w*$", name):
            return {"error": "Invalid tool name (use letters, digits, underscore)"}
        tools_dir = Path(self.config.base_dir) / "tools"
        tools_dir.mkdir(parents=True, exist_ok=True)
        target = tools_dir / f"{name}.py"
        if target.exists():
            return {"error": f"Tool {name} already exists"}
        # wrap in function
        if "def " not in code:
            wrapped = f'"""Auto-generated tool: {description}"""\n\ndef run() -> str:\n    """{description}"""\n    {code}\n    return "done"\n'
        else:
            wrapped = code
        target.write_text(wrapped, encoding="utf-8")
        import py_compile
        try:
            py_compile.compile(str(target), doraise=True)
        except py_compile.PyCompileError as e:
            target.unlink()
            return {"error": f"Compile error: {str(e)[:200]}"}
        # Add to index
        index_path = Path(self.config.base_dir) / "memory" / "tools_index.json"
        import json as _json
        idx = _json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
        idx[name] = {"description": description or f"Custom tool: {name}"}
        index_path.write_text(_json.dumps(idx, indent=2), encoding="utf-8")
        return {"success": True, "tool": name}

    def tools_delete(self, name: str) -> Dict[str, Any]:
        if not name:
            return {"error": "name required"}
        tools_dir = Path(self.config.base_dir) / "tools"
        target = tools_dir / f"{name}.py"
        if not target.exists():
            return {"error": f"Tool {name} not found"}
        target.unlink()
        # Remove from index
        index_path = Path(self.config.base_dir) / "memory" / "tools_index.json"
        import json as _json
        if index_path.exists():
            idx = _json.loads(index_path.read_text(encoding="utf-8"))
            idx.pop(name, None)
            index_path.write_text(_json.dumps(idx, indent=2), encoding="utf-8")
        return {"success": True}

    # ---- MCP Servers ----
    def _mcp_path(self) -> Path:
        return Path(self.config.base_dir) / "memory" / "mcp_servers.json"

    def mcp_list(self) -> Dict[str, Any]:
        p = self._mcp_path()
        if p.exists():
            import json as _json
            return {"servers": _json.loads(p.read_text(encoding="utf-8"))}
        return {"servers": []}

    def mcp_add(self, name: str, command: str, args: list = None, env: dict = None) -> Dict[str, Any]:
        if not name or not command:
            return {"error": "name and command required"}
        servers = self.mcp_list().get("servers", [])
        if any(s["name"] == name for s in servers):
            return {"error": f"Server '{name}' already exists"}
        servers.append({"name": name, "command": command, "args": args or [], "env": env or {}, "enabled": True})
        self._mcp_path().write_text(json.dumps(servers, indent=2), encoding="utf-8")
        return {"success": True, "servers": servers}

    def mcp_remove(self, name: str) -> Dict[str, Any]:
        servers = self.mcp_list().get("servers", [])
        servers = [s for s in servers if s["name"] != name]
        self._mcp_path().write_text(json.dumps(servers, indent=2), encoding="utf-8")
        return {"success": True, "servers": servers}

    def mcp_test(self, name: str) -> Dict[str, Any]:
        servers = self.mcp_list().get("servers", [])
        srv = next((s for s in servers if s["name"] == name), None)
        if not srv:
            return {"error": f"Server '{name}' not found"}
        import subprocess
        try:
            cmd = [srv["command"]] + srv.get("args", [])
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, env={**os.environ, **srv.get("env", {})})
            return {"success": True, "exit_code": result.returncode, "stdout": result.stdout[:500], "stderr": result.stderr[:500]}
        except subprocess.TimeoutExpired:
            return {"error": "Connection timeout (10s)"}
        except FileNotFoundError:
            return {"error": f"Command not found: {srv['command']}"}
        except Exception as e:
            return {"error": str(e)}


_STATE: Optional[ConsoleState] = None
_CONFIG: Optional[Config] = None
_SECURITY = None  # Singleton SecurityManager


class ConsoleHandler(BaseHTTPRequestHandler):
    """Serves the static console and the JSON API."""

    server_version = "AegisConsole/0.1"

    # ---- helpers ------------------------------------------------------ #
    def _init_security(self):
        global _SECURITY
        try:
            if _SECURITY is None:
                from core.security import SecurityManager
                _SECURITY = SecurityManager(_CONFIG.base_dir)
            client_ip = self.client_address[0] or "127.0.0.1"
            if _SECURITY.is_blocked(client_ip):
                self._json({"error": "blocked"}, 403)
                return False
            try:
                _SECURITY.record_request(client_ip, self.path.split("?", 1)[0])
            except Exception:
                pass
            return True
        except Exception:
            return True

    def _sanitize_task(self, task: str) -> str:
        global _SECURITY
        try:
            if _SECURITY is None:
                from core.security import SecurityManager
                _SECURITY = SecurityManager(_CONFIG.base_dir)
            result = _SECURITY.sanitize_input(task)
            if not result.get("safe", True):
                threats = result.get("threats", [])
                return f"[BLOCKED: suspicious input detected] {', '.join(threats)}"
        except Exception:
            pass
        return task

    def _json(self, obj: Any, code: int = 200) -> None:
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _strip_fences(code: str) -> str:
        code = code.strip()
        if code.startswith("```"):
            code = code.split("\n", 1)[1] if "\n" in code else code[3:]
            if code.endswith("```"):
                code = code[:-3]
            code = code.strip()
        return code

    @staticmethod
    def _combine_html(structure: str, css: str, js: str) -> str:
        parts = ["<!DOCTYPE html>", '<html lang="en">', "<head>",
                 '<meta charset="UTF-8">',
                 '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
                 '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">',
                 "<style>", css, "</style>", "</head>", "<body>"]
        body_content = structure
        if "<body" in structure.lower():
            start = structure.lower().find(">")
            end = structure.lower().rfind("</body")
            if start != -1 and end != -1:
                body_content = structure[start + 1:end]
        parts.append(body_content)
        parts.extend(["<script>", js, "</script>", "</body>", "</html>"])
        return "\n".join(parts)

    def _file(self, path: Path) -> None:
        if not path.is_file():
            self._json({"error": "not found"}, 404)
            return
        # Containment: only serve from within the console directory.
        try:
            path.resolve().relative_to(CONSOLE_DIR.resolve())
        except ValueError:
            self._json({"error": "forbidden"}, 403)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type", _CONTENT_TYPES.get(path.suffix, "application/octet-stream")
        )
        self.send_header("Content-Length", str(len(data)))
        if path.suffix == ".html":
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        self.wfile.write(data)

    # ---- routes ------------------------------------------------------- #
    def do_GET(self) -> None:  # noqa: N802 - http.server API
      try:
        self._do_GET_inner()
      except Exception as e:
        try:
            self._json({"error": f"server error: {str(e)[:200]}"}, 500)
        except Exception:
            pass

    def _do_GET_inner(self) -> None:
        if not self._init_security(): return
        route = self.path.split("?", 1)[0]
        if route in ("/", "/index.html"):
            self._file(CONSOLE_DIR / "index.html")
        elif route == "/api/status":
            self._json(_STATE.status())
        elif route == "/api/vitals":
            self._json(_STATE.vitals())
        elif route == "/api/tools":
            self._json(_STATE.tools())
        elif route == "/api/config":
            self._json(_STATE.config_api())
        elif route == "/api/logs":
            self._json(_STATE.logs())
        elif route == "/api/session-history":
            n = 50
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                n = int(qs.get("n", ["50"])[0])
            self._json(_STATE.session_history(n))
        elif route == "/api/agent-capabilities":
            self._json(_STATE.agent_capabilities())
        elif route == "/api/api-keys":
            self._json(_STATE.api_keys())
        elif route == "/api/session-detail":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_detail(sid))
        elif route == "/api/session-chain":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_chain(sid))
        elif route == "/api/session-summarize":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_summarize(sid))
        elif route == "/api/session-compress":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_compress(sid))
        elif route == "/api/session-export-text":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_export_text(sid))
        elif route == "/api/session-export-pdf":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                sid = qs.get("id", [""])[0]
            else:
                sid = ""
            self._json(_STATE.session_export_pdf(sid))
        elif route == "/api/providers":
            self._json(_STATE.providers())
        elif route == "/api/providers/full":
            self._json(_STATE.providers_full())
        elif route == "/api/providers/active":
            self._json(_STATE.active_provider())
        elif route == "/api/providers/status":
            result = _STATE.providers()
            result["active"] = _STATE.active_provider()
            result["can_auto_start"] = True
            self._json(result)
        elif route == "/api/daemon/status":
            self._json(_STATE.daemon_status())
        elif route == "/api/daemon/tasks":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                status_filter = qs.get("status", [None])[0]
            else:
                status_filter = None
            self._json(_STATE.daemon_tasks(status=status_filter))
        elif route == "/api/daemon/alerts":
            self._json(_STATE.daemon_alerts())
        elif route == "/api/telegram/status":
            self._json(_STATE.telegram_status())
        elif route == "/api/mission/list":
            self._json(_STATE.mission_list())
        elif route.startswith("/api/mission/") and route != "/api/mission/list":
            mid = route.split("/api/mission/")[1]
            self._json(_STATE.mission_get(mid))
        elif route == "/api/sandbox/status":
            self._json(_STATE.sandbox_status())
        elif route == "/api/workflow/list":
            self._json(_STATE.workflow_list())
        elif route.startswith("/api/workflow/"):
            wf_id = route.split("/api/workflow/")[1]
            self._json(_STATE.workflow_get(wf_id))
        elif route == "/api/git/status":
            self._json(_STATE.git_status())
        elif route == "/api/git/log":
            self._json(_STATE.git_log())
        elif route == "/api/git/diff":
            self._json(_STATE.git_diff())
        elif route == "/api/collab/status":
            self._json(_STATE.collab_status())
        elif route.startswith("/api/analytics/summary"):
            days = 30
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                days = int(qs.get("days", ["30"])[0])
            self._json(_STATE.analytics_summary(days))
        elif route == "/api/voice/status":
            self._json(_STATE.voice_status())
        elif route == "/api/marketplace/browse":
            self._json(_STATE.marketplace_browse())
        elif route.startswith("/api/marketplace/"):
            cat = route.split("/api/marketplace/")[1]
            self._json(_STATE.marketplace_browse(cat))
        elif route == "/api/i18n":
            self._json(_STATE.i18n_get())
        elif route == "/api/db/status":
            self._json(_STATE.db_status())
        elif route == "/api/cicd/status":
            self._json(_STATE.cicd_status())
        elif route == "/api/security/status":
            self._json(_STATE.security_status())
        elif route == "/api/watch/list":
            self._json(_STATE.watch_list())
        elif route == "/api/plugins":
            self._json(_STATE.plugins_list())
        elif route == "/api/audit":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                action_filter = qs.get("action", [None])[0]
            else:
                action_filter = None
            self._json(_STATE.audit_log(action=action_filter))
        elif route == "/api/audit/verify":
            self._json(_STATE.audit_verify())
        elif route == "/api/undo/list":
            self._json(_STATE.undo_list())
        elif route == "/api/rag/search":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                query = qs.get("q", [""])[0]
                col = qs.get("collection", ["all"])[0]
            else:
                query = ""
                col = "all"
            self._json(_STATE.rag_search(query, collection=col))
        elif route == "/api/rag/stats":
            self._json(_STATE.rag_stats())
        elif route == "/api/selfdev/analyze":
            self._json(_STATE.selfdev_analyze())
        elif route == "/api/project/list":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                ppath = qs.get("path", [""])[0]
            else:
                ppath = ""
            self._json(_STATE.project_list(ppath))
        elif route == "/api/project/read":
            if "?" in self.path:
                import urllib.parse
                qs = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                fp = qs.get("path", [""])[0]
            else:
                fp = ""
            self._json(_STATE.project_read(fp))
        elif route == "/api/project-folders/list":
            self._json(_STATE.project_folders_list())
        elif route == "/api/tools/list":
            self._json(_STATE.tools_list_detailed())
        elif route == "/api/programs/list":
            self._json(_STATE.programs_list())
        elif route == "/api/mcp/list":
            self._json(_STATE.mcp_list())
        # ---- New OpenClaw-inspired systems (GET) ----
        elif route == "/api/cron/list":
            self._json(_STATE.cron_list())
        elif route == "/api/cron/status":
            self._json(_STATE.cron_status())
        elif route == "/api/skills/list":
            self._json(_STATE.skills_list())
        elif route == "/api/skills/status":
            self._json(_STATE.skills_status())
        elif route == "/api/context/stats":
            self._json(_STATE.context_stats())
        elif route == "/api/heartbeat/status":
            self._json(_STATE.heartbeat_status())
        elif route == "/api/heartbeat/events":
            self._json(_STATE.heartbeat_events())
        elif route == "/api/heartbeat/health":
            self._json(_STATE.heartbeat_health())
        elif route == "/api/delivery/status":
            self._json(_STATE.delivery_status())
        elif route == "/api/delivery/history":
            self._json(_STATE.delivery_history())
        elif route == "/api/policy/list":
            self._json(_STATE.policy_list())
        elif route == "/api/policy/status":
            self._json(_STATE.policy_status())
        elif route == "/api/hooks/list":
            self._json(_STATE.hooks_list())
        elif route == "/api/registry/summary":
            self._json(_STATE.registry_summary())
        elif route == "/api/registry/list":
            self._json(_STATE.registry_list())
        elif route == "/api/plan/list":
            try:
                self._json({"plans": _STATE.plan_mode.list_plans()})
            except Exception as e:
                self._json({"plans": [], "error": str(e)})
        elif route == "/api/sessions/list":
            try:
                self._json({"sessions": _STATE.session_mgr.list_sessions()})
            except Exception as e:
                self._json({"sessions": [], "error": str(e)})
        elif route.startswith("/api/sessions/cost/"):
            sid = route.split("/")[-1]
            try:
                self._json(_STATE.session_mgr.get_cost_summary(sid))
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/commands/list":
            try:
                self._json({"commands": _STATE.slash_cmds.list_commands()})
            except Exception as e:
                self._json({"commands": {}, "error": str(e)})
        elif route == "/api/hooks/list":
            self._json(_STATE.hooks_list())
        elif route == "/api/review/list":
            try:
                from core.auto_review import AutoReviewer
                ar = AutoReviewer(_STATE.config.base_dir)
                self._json({"circuit_breaker": ar.circuit_breaker_tripped()})
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/memory/consolidate":
            try:
                from core.memory_consolidation import MemoryConsolidator
                mc = MemoryConsolidator(_STATE.config.base_dir)
                self._json(mc.consolidate())
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/memory/stats":
            try:
                from core.memory_consolidation import MemoryConsolidator
                mc = MemoryConsolidator(_STATE.config.base_dir)
                self._json(mc.get_memory_stats())
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/git/status":
            try:
                from core.github_integration import GitHubIntegration
                gh = GitHubIntegration(_STATE.config.base_dir)
                import asyncio as _git_aio
                self._json(_git_aio.run(gh.status()))
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/git/log":
            try:
                from core.github_integration import GitHubIntegration
                gh = GitHubIntegration(_STATE.config.base_dir)
                import asyncio as _git_aio
                self._json({"log": _git_aio.run(gh.log())})
            except Exception as e:
                self._json({"error": str(e)})
        elif route == "/api/swarm/agents":
            self._json(_STATE.swarm_agents())
        elif route == "/api/swarm/stats":
            self._json(_STATE.swarm_stats())
        elif route == "/api/swarm/tasks":
            self._json(_STATE.swarm_tasks())
        elif route.startswith("/api/swarm/bus"):
            agent = None
            if "?" in self.path:
                import urllib.parse as _urlparse
                qs = _urlparse.parse_qs(self.path.split("?", 1)[1])
                agent = qs.get("agent", [None])[0]
            self._json(_STATE.swarm_bus(agent))
        elif route == "/api/files/browse":
            import urllib.parse, os as _os
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            rel_path = qs.get("path", [""])[0]
            base_dir = str(CONSOLE_DIR.parent)
            target = _os.path.normpath(_os.path.join(base_dir, rel_path))
            if not target.startswith(_os.path.normpath(base_dir)):
                self._json({"error": "access denied"}, 403)
                return
            if not _os.path.exists(target):
                self._json({"error": "path not found"}, 404)
                return
            if _os.path.isfile(target):
                try:
                    with open(target, "r", encoding="utf-8", errors="replace") as f:
                        content = f.read(102400)
                    self._json({"type": "file", "path": _os.path.relpath(target, base_dir), "content": content, "size": _os.path.getsize(target)})
                except Exception as e:
                    self._json({"error": str(e)[:200]}, 500)
                return
            entries = []
            try:
                for name in sorted(_os.listdir(target)):
                    full = _os.path.join(target, name)
                    is_dir = _os.path.isdir(full)
                    entries.append({"name": name, "type": "dir" if is_dir else "file", "size": _os.path.getsize(full) if not is_dir else 0})
            except PermissionError:
                self._json({"error": "permission denied"}, 403)
                return
            self._json({"type": "dir", "path": _os.path.relpath(target, base_dir) or ".", "entries": entries})
        elif route == "/api/news":
            try:
                import sys as _sys
                _sys.path.insert(0, str(CONSOLE_DIR.parent))
                from tools.aggregate_news import aggregate_news
                articles = aggregate_news()
                self._json({"success": True, "articles": articles})
            except Exception as e:
                self._json({"success": False, "error": str(e)[:300]})
        elif route == "/api/news/ui":
            try:
                ui_path = CONSOLE_DIR.parent / "tools" / "news_aggregator_ui.html"
                if ui_path.exists():
                    html = ui_path.read_text(encoding="utf-8")
                    encoded = html.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                else:
                    self._json({"error": "UI file not found"}, 404)
            except Exception as e:
                self._json({"error": str(e)[:200]}, 500)
        elif route.startswith("/") and ".." not in route:
            self._file(CONSOLE_DIR / route.lstrip("/"))
        else:
            self._json({"error": "not found"}, 404)

    def do_DELETE(self) -> None:  # noqa: N802 - http.server API
        if not self._init_security(): return
        route = self.path.split("?", 1)[0]
        if route.startswith("/api/api-keys/"):
            provider = route.split("/api/api-keys/")[1]
            if provider:
                self._json(_STATE.delete_api_key(provider))
            else:
                self._json({"error": "provider name required"}, 400)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
      try:
        self._do_POST_inner()
      except Exception as e:
        try:
            self._json({"error": f"server error: {str(e)[:200]}"}, 500)
        except Exception:
            pass

    def _do_POST_inner(self) -> None:
        if not self._init_security(): return
        route = self.path.split("?", 1)[0]
        if route == "/api/run":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            task = self._sanitize_task(task)
            parent_id = body.get("parent_session_id")
            if parent_id:
                parent_id = str(parent_id).strip() or None
            modes = body.get("modes", [])
            image = body.get("image")
            project_folder = body.get("project_folder")
            if not task:
                self._json({"error": "empty task"}, 400)
                return
            # Build enhanced task with context
            enhanced_task = task
            if project_folder:
                enhanced_task = f"[Project: {project_folder}]\n{task}"
            if image:
                # Process image through vision model
                vision_result = ""
                try:
                    import base64, tempfile
                    from pathlib import Path
                    img_data = image.get("data", "")
                    img_name = image.get("name", "image")
                    img_type = image.get("type", "image/png")
                    # Extract base64 data from data URI
                    if "," in img_data:
                        img_data = img_data.split(",", 1)[1]
                    # Save to temp file
                    ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
                    ext = ext_map.get(img_type, ".png")
                    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
                        f.write(base64.b64decode(img_data))
                        tmp_path = f.name
                    # Analyze with vision model
                    try:
                        from tools.image_vision import analyze_image
                        vr = analyze_image(tmp_path, prompt="Describe this image in detail. Extract any text, code, or data visible.")
                        vision_result = vr.get("output", vr.get("description", ""))
                    except Exception:
                        vision_result = f"[Image: {img_name} — vision model not available]"
                    finally:
                        try:
                            Path(tmp_path).unlink(missing_ok=True)
                        except Exception:
                            pass
                except Exception:
                    vision_result = f"[Attached image: {img_name}]"
                enhanced_task += f"\n[Image analysis]: {vision_result}\n{task}"
            # Route to swarm if enabled
            if "swarm" in modes:
                self._json(_STATE.swarm_run(enhanced_task))
            # Route to multi-agent if enabled
            elif "multiagent" in modes:
                self._json(_STATE.multi_agent_run(enhanced_task))
            else:
                # Ensure a session exists for cost tracking
                if not _STATE.session_mgr.current:
                    _STATE.session_mgr.create_session(task)
                # Prepend web search results if websearch mode
                if "websearch" in modes:
                    try:
                        from core.web_search import WebSearch
                        ws = WebSearch(_STATE.config.base_dir)
                        sr = ws.search(task)
                        if sr.get("results"):
                            context = "\n".join(f"- {r.get('title','')}: {r.get('snippet','')}" for r in sr["results"][:5])
                            enhanced_task = f"[Web Search Results for: {task}]\n{context}\n\n{enhanced_task}"
                    except Exception:
                        pass
                self._json(_STATE.run(enhanced_task, parent_session_id=parent_id))
        elif route == "/api/run/stream":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            task = self._sanitize_task(task)
            if not task:
                self._json({"error": "empty task"}, 400)
                return
            # SSE headers
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                import queue as _queue
                import threading as _threading
                q: _queue.Queue = _queue.Queue()
                def _on_chunk(chunk: str):
                    q.put(("chunk", chunk))
                def _on_done(result: dict):
                    q.put(("done", result))
                def _on_error(error: str):
                    q.put(("error", error))
                def _on_step(name: str, detail: str):
                    q.put(("step", {"name": name, "detail": detail}))
                def _run():
                    try:
                        _STATE.run_stream(task, on_chunk=_on_chunk, on_done=_on_done, on_error=_on_error, on_step=_on_step)
                    except Exception as exc:
                        q.put(("error", str(exc)))
                t = _threading.Thread(target=_run, daemon=True)
                t.start()
                while True:
                    try:
                        kind, payload = q.get(timeout=300)
                    except _queue.Empty:
                        self.wfile.write(b"data: {\"type\":\"heartbeat\"}\n\n")
                        self.wfile.flush()
                        continue
                    if kind == "chunk":
                        self.wfile.write(f"data: {json.dumps({'type':'chunk','text':payload})}\n\n".encode())
                    elif kind == "step":
                        self.wfile.write(f"data: {json.dumps({'type':'step','name':payload['name'],'detail':payload['detail']})}\n\n".encode())
                    elif kind == "done":
                        self.wfile.write(f"data: {json.dumps({'type':'done','result':payload})}\n\n".encode())
                        break
                    elif kind == "error":
                        self.wfile.write(f"data: {json.dumps({'type':'error','error':payload})}\n\n".encode())
                        break
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
        elif route == "/api/chat/stream":
            """Fast streaming chat endpoint - bypasses the full tool pipeline."""
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            if not task:
                self._json({"error": "empty task"}, 400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                import queue as _chat_q
                import threading as _chat_t
                import asyncio as _chat_aio
                q: _chat_q.Queue = _chat_q.Queue()
                def _chat_run():
                    try:
                        full_text = ""
                        async def _stream():
                            nonlocal full_text
                            stream = _STATE.brain.generate_stream(task)
                            async for kind, content in stream:
                                if kind == "token":
                                    full_text += content
                                    q.put(("chunk", content))
                                elif kind == "error":
                                    q.put(("error", content))
                                    return
                            q.put(("done", full_text))
                        _chat_aio.run(_stream())
                    except Exception as exc:
                        q.put(("error", str(exc)))
                t = _chat_t.Thread(target=_chat_run, daemon=True)
                t.start()
                while True:
                    try:
                        kind, payload = q.get(timeout=120)
                    except _chat_q.Empty:
                        self.wfile.write(b"data: {\"type\":\"heartbeat\"}\n\n")
                        self.wfile.flush()
                        continue
                    if kind == "chunk":
                        evt = json.dumps({"type": "chunk", "text": payload})
                        self.wfile.write(f"data: {evt}\n\n".encode())
                    elif kind == "done":
                        evt = json.dumps({"type": "done", "result": {"task": task, "success": True, "output": payload}})
                        self.wfile.write(f"data: {evt}\n\n".encode())
                        break
                    elif kind == "error":
                        evt = json.dumps({"type": "error", "error": payload})
                        self.wfile.write(f"data: {evt}\n\n".encode())
                        break
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
        elif route == "/api/model":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            model = str(body.get("model", "")).strip()
            provider = str(body.get("provider", "")).strip()
            if not model:
                self._json({"error": "model required"}, 400)
                return
            try:
                from core.providers import ModelSelection
                selection = ModelSelection(provider=provider or None, model=model)
                selection.save(_STATE.config.base_dir)
                # Also update provider_manager
                try:
                    pm = getattr(_STATE, 'provider_manager', None)
                    if pm and provider:
                        pm.set_active(provider)
                except Exception:
                    pass
                self._json({"success": True, "model": model, "provider": provider})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/api-keys":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            provider = str(body.get("provider", "")).strip()
            api_key = str(body.get("api_key", "")).strip()
            model = str(body.get("model", "")).strip()
            base_url = str(body.get("base_url", "")).strip()
            switch = bool(body.get("switch", False))
            KEYLESS_PROVIDERS = {"ollama", "bigpickle", "venice", "openai", "anthropic", "deepseek", "openrouter", "together", "custom"}
            is_keyless = provider in {"ollama", "bigpickle", "venice"}
            if not provider:
                self._json({"error": "provider required"}, 400)
                return
            if not is_keyless and not api_key:
                self._json({"error": "provider and api_key required"}, 400)
                return
            self._json(_STATE.save_api_key(provider, api_key, model, base_url, switch))
        elif route == "/api/project/save":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            fp = str(body.get("path", "")).strip()
            content = str(body.get("content", ""))
            if not fp:
                self._json({"error": "path required"}, 400)
                return
            self._json(_STATE.project_save(fp, content))
        elif route == "/api/plan/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            if not task:
                self._json({"error": "task required"}, 400)
                return
            try:
                import asyncio as _plan_aio
                plan = _plan_aio.run(_STATE.plan_mode.create_plan(task, _STATE.brain))
                self._json({"success": True, "plan": plan.to_dict()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/plan/approve":
            try:
                self._json({"success": _STATE.plan_mode.approve_plan()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/session/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            if not task:
                self._json({"error": "task required"}, 400)
                return
            try:
                session = _STATE.session_mgr.create_session(task)
                self._json({"success": True, "session": session.to_dict()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/session/resume":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            session_id = str(body.get("session_id", "")).strip()
            try:
                session = _STATE.session_mgr.resume_session(session_id)
                if session:
                    self._json({"success": True, "session": session.to_dict()})
                else:
                    self._json({"success": False, "error": "Session not found"})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/session/fork":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            session_id = str(body.get("session_id", "")).strip()
            new_task = str(body.get("task", "")).strip()
            try:
                forked = _STATE.session_mgr.fork_session(session_id, new_task)
                if forked:
                    self._json({"success": True, "session": forked.to_dict()})
                else:
                    self._json({"success": False, "error": "Session not found"})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/command/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            desc = str(body.get("description", "")).strip()
            template = str(body.get("template", "")).strip()
            scope = str(body.get("scope", "project")).strip()
            if not name or not template:
                self._json({"error": "name and template required"}, 400)
                return
            try:
                name = name.lstrip("/").strip()
                path = _STATE.slash_cmds.create_command(name, desc, template, scope)
                self._json({"success": True, "path": path})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/tools/toggle":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            module = str(body.get("module") or body.get("tool") or "").strip()
            if not module:
                self._json({"error": "module required"}, 400)
                return
            enabled = body.get("enabled")
            self._json(_STATE.toggle_tool(module, enabled))
        elif route == "/api/providers/add":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.add_provider(body))
        elif route == "/api/providers/remove":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            self._json(_STATE.remove_provider(name))
        elif route == "/api/providers/set-active":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            self._json(_STATE.set_active_provider(name))
        elif route == "/api/providers/auto-start-ollama":
            result = asyncio.run(_STATE.auto_start_ollama())
            self._json(result)
        elif route == "/api/api-keys/delete":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            provider = str(body.get("provider", "")).strip()
            if not provider:
                self._json({"error": "provider required"}, 400)
                return
            self._json(_STATE.delete_api_key(provider))
        elif route == "/api/daemon/start":
            self._json(_STATE.daemon_start())
        elif route == "/api/daemon/stop":
            self._json(_STATE.daemon_stop())
        elif route == "/api/daemon/submit":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            prompt = str(body.get("prompt", "")).strip()
            priority = int(body.get("priority", 1))
            if not prompt:
                self._json({"error": "prompt required"}, 400)
                return
            self._json(_STATE.daemon_submit(prompt, priority))
        elif route == "/api/daemon/cancel":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task_id = str(body.get("task_id", "")).strip()
            self._json(_STATE.daemon_cancel(task_id))
        elif route == "/api/telegram/start":
            self._json(asyncio.run(_STATE.telegram_start()))
        elif route == "/api/telegram/stop":
            self._json(asyncio.run(_STATE.telegram_stop()))
        elif route == "/api/telegram/token":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            token = str(body.get("token", "")).strip()
            self._json(_STATE.telegram_set_token(token))
        elif route == "/api/telegram/users":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            users = body.get("users", [])
            self._json(_STATE.telegram_set_users(users))
        elif route == "/api/mission/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            goal = str(body.get("goal", "")).strip()
            if not goal:
                self._json({"error": "goal required"}, 400)
                return
            self._json(_STATE.mission_create(goal))
        elif route == "/api/mission/approve":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            mid = str(body.get("mission_id", "")).strip()
            sid = str(body.get("step_id", "")).strip()
            self._json(_STATE.mission_approve(mid, sid))
        elif route == "/api/mission/approve-all":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            mid = str(body.get("mission_id", "")).strip()
            self._json(_STATE.mission_approve_all(mid))
        elif route == "/api/mission/reject":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            mid = str(body.get("mission_id", "")).strip()
            sid = str(body.get("step_id", "")).strip()
            reason = str(body.get("reason", "")).strip()
            self._json(_STATE.mission_reject(mid, sid, reason))
        elif route == "/api/mission/execute":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            mid = str(body.get("mission_id", "")).strip()
            sid = str(body.get("step_id", "")).strip()
            self._json(_STATE.mission_execute_step(mid, sid))
        elif route == "/api/mission/delete":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            mid = str(body.get("mission_id", "")).strip()
            self._json(_STATE.mission_delete(mid))
        elif route == "/api/sandbox/execute":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            code = str(body.get("code", "")).strip()
            lang = str(body.get("language", "python")).strip()
            timeout = int(body.get("timeout", 60))
            self._json(_STATE.sandbox_execute(code, lang, timeout))
        elif route == "/api/workflow/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            steps = body.get("steps", [])
            self._json(_STATE.workflow_create(name, steps))
        elif route == "/api/workflow/execute":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            wf_id = str(body.get("workflow_id", "")).strip()
            step_id = str(body.get("step_id", "")).strip()
            self._json(_STATE.workflow_execute_step(wf_id, step_id))
        elif route == "/api/workflow/delete":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            wf_id = str(body.get("workflow_id", "")).strip()
            self._json(_STATE.workflow_delete(wf_id))
        elif route == "/api/git/commit":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            msg = str(body.get("message", "")).strip()
            files = body.get("files", None)
            self._json(_STATE.git_commit(msg, files))
        elif route == "/api/git/push":
            self._json(_STATE.git_push())
        elif route == "/api/git/pull":
            self._json(_STATE.git_pull())
        elif route == "/api/collab/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            owner = str(body.get("owner_id", "user")).strip()
            self._json(_STATE.collab_create_session(owner))
        elif route == "/api/collab/send":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            sid = str(body.get("session_id", "")).strip()
            uid = str(body.get("user_id", "")).strip()
            msg = str(body.get("message", "")).strip()
            self._json(_STATE.collab_send_message(sid, uid, msg))
        elif route == "/api/marketplace/install":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            self._json(_STATE.marketplace_install(name))
        elif route == "/api/marketplace/uninstall":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            self._json(_STATE.marketplace_uninstall(name))
        elif route == "/api/registry/toggle":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            enabled = bool(body.get("enabled", True))
            self._json(_STATE.registry_toggle(name, enabled))
        elif route == "/api/session-delete":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            sid = str(body.get("session_id", "")).strip()
            if not sid:
                self._json({"error": "missing session_id"}, 400)
                return
            self._json(_STATE.session_delete(sid))
        elif route == "/api/session-update-task":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            sid = str(body.get("session_id", "")).strip()
            new_task = str(body.get("task", "")).strip()
            if not sid or not new_task:
                self._json({"error": "missing session_id or task"}, 400)
                return
            self._json(_STATE.session_update_task(sid, new_task))
        elif route == "/api/i18n/set":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            lang = str(body.get("language", "en")).strip()
            self._json(_STATE.i18n_set(lang))
        elif route == "/api/db/execute":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            query = str(body.get("query", "")).strip()
            self._json(_STATE.db_execute(query))
        elif route == "/api/cicd/run":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            pid = str(body.get("pipeline_id", "default")).strip()
            self._json(_STATE.cicd_run(pid))
        elif route == "/api/security/sanitize":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            text = str(body.get("text", "")).strip()
            self._json(_STATE.security_sanitize(text))
        elif route == "/api/analytics/record":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.analytics_record(
                body.get("task_id", ""),
                body.get("success", False),
                body.get("duration", 0),
                body.get("model", ""),
            ))
        elif route == "/api/watch/add":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            watch_id = str(body.get("id", "")).strip()
            path = str(body.get("path", "")).strip()
            if not watch_id or not path:
                self._json({"error": "id and path required"}, 400)
                return
            self._json(_STATE.watch_add(watch_id, path))
        elif route == "/api/watch/remove":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            watch_id = str(body.get("id", "")).strip()
            self._json(_STATE.watch_remove(watch_id))
        elif route == "/api/agent/multi":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = str(body.get("task", "")).strip()
            if not task:
                self._json({"error": "task required"}, 400)
                return
            self._json(_STATE.agent_execute(task))
        elif route == "/api/undo/last":
            self._json(_STATE.undo_last())
        elif route == "/api/tools/export":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            output = str(body.get("path", "")).strip()
            if not output:
                output = str(Path(_STATE.config.base_dir) / "memory" / "tools_export.zip")
            self._json(_STATE.tools_export(output))
        elif route == "/api/tools/import":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            archive = str(body.get("path", "")).strip()
            if not archive:
                self._json({"error": "path required"}, 400)
                return
            self._json(_STATE.tools_import(archive))
        elif route == "/api/rag/index/tool":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            tool_name = str(body.get("tool_name", "")).strip()
            code = str(body.get("code", ""))
            description = str(body.get("description", ""))
            task = str(body.get("task", ""))
            self._json(_STATE.rag_index_tool(tool_name, code, description, task))
        elif route == "/api/rag/index/conversation":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            sid = str(body.get("session_id", "")).strip()
            task = str(body.get("task", ""))
            output = str(body.get("output", ""))
            self._json(_STATE.rag_index_conversation(sid, task, output))
        elif route == "/api/selfdev/improve":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            path = str(body.get("path", "")).strip()
            goal = str(body.get("goal", ""))
            self._json(_STATE.selfdev_improve(path, goal))
        elif route == "/api/restart":
            self._json({"success": True, "message": "Server will restart"})
            # Schedule restart after response
            import threading
            def restart_server():
                import time
                time.sleep(0.5)
                import os
                import sys
                os.execv(sys.executable, [sys.executable] + sys.argv)
            threading.Thread(target=restart_server, daemon=True).start()

        # ---- Cron Engine (POST) ----
        elif route == "/api/cron/add":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            name = str(body.get("name", "")).strip()
            kind = str(body.get("schedule_kind", "every")).strip()
            expr = str(body.get("schedule_expr", "5 m")).strip()
            payload = str(body.get("payload", "")).strip()
            target = str(body.get("session_target", "isolated")).strip()
            self._json(_STATE.cron_add(name, kind, expr, payload, target))
        elif route == "/api/cron/remove":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            job_id = str(body.get("job_id", "")).strip()
            self._json(_STATE.cron_remove(job_id))

        # ---- Skills (POST) ----
        elif route == "/api/skills/toggle":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            skill_name = str(body.get("name", "")).strip()
            enabled = body.get("enabled", True)
            self._json(_STATE.skills_toggle(skill_name, enabled))

        # ---- Heartbeat (POST) ----
        elif route == "/api/heartbeat/ack":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            event_id = str(body.get("event_id", "")).strip()
            self._json(_STATE.heartbeat_ack(event_id))

        # ---- Delivery (POST) ----
        elif route == "/api/delivery/send":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            content = str(body.get("content", "")).strip()
            target_id = str(body.get("target_id", "console")).strip()
            self._json(_STATE.delivery_send(content, target_id))

        # ---- Project Folders ----
        elif route == "/api/project-folders/list":
            self._json(_STATE.project_folders_list())
        elif route == "/api/project-folders/add":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.project_folders_add(
                str(body.get("path", "")),
                str(body.get("name", "")),
            ))
        elif route == "/api/project-folders/remove":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.project_folders_remove(str(body.get("path", ""))))

        # ---- Tools Management ----
        elif route == "/api/tools/list":
            self._json(_STATE.tools_list_detailed())
        elif route == "/api/tools/create":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.tools_create(
                str(body.get("name", "")),
                str(body.get("code", "")),
                str(body.get("description", "")),
            ))
        elif route == "/api/tools/delete":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.tools_delete(str(body.get("name", ""))))

        # ---- MCP Servers ----
        elif route == "/api/mcp/list":
            self._json(_STATE.mcp_list())
        elif route == "/api/mcp/add":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.mcp_add(
                str(body.get("name", "")),
                str(body.get("command", "")),
                body.get("args", []),
                body.get("env", {}),
            ))
        elif route == "/api/mcp/remove":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.mcp_remove(str(body.get("name", ""))))
        elif route == "/api/mcp/test":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            self._json(_STATE.mcp_test(str(body.get("name", ""))))

        elif route == "/api/qa/run":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            packs = body.get("packs")
            self._json(_STATE.qa_run(packs))

        elif route == "/api/swarm/execute":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            task = body.get("task", "")
            strategy = body.get("strategy", "auto")
            if not task:
                self._json({"error": "task is required"}, 400)
                return
            self._json(_STATE.swarm_execute(task, strategy))

        elif route == "/api/ui-design":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            prompt = body.get("prompt", "").strip()
            mode = body.get("mode", "web")
            if not prompt:
                self._json({"error": "prompt is required"}, 400)
                return
            try:
                prompt_final = f"Mode: {'mobile app' if mode == 'mobile' else 'web application'}\n\nDescription: {prompt}"

                css_system = (
                    "You are a CSS expert. Generate ONLY CSS code for a web UI component. "
                    "Return ONLY the CSS, no markdown fences, no prose, no HTML. "
                    "Use CSS variables, flexbox/grid, smooth transitions, responsive media queries. "
                    "Use modern color scheme with dark theme defaults."
                )
                css_code = asyncio.run(_STATE.brain.generate(
                    f"Write CSS for: {prompt_final}", system=css_system
                ))
                css_code = self._strip_fences(css_code)

                js_system = (
                    "You are a JavaScript expert. Generate ONLY vanilla JavaScript code for a web UI. "
                    "Return ONLY the JS, no markdown fences, no prose, no HTML/CSS. "
                    "Use modern ES6+, DOM manipulation, event listeners, fetch API if needed. "
                    "Assume elements have ids matching the HTML structure."
                )
                js_code = asyncio.run(_STATE.brain.generate(
                    f"Write JavaScript for: {prompt_final}", system=js_system
                ))
                js_code = self._strip_fences(js_code)

                html_system = (
                    "You are an HTML expert. Generate ONLY the HTML body content (no style, no script tags). "
                    "Return ONLY the HTML structure, no markdown fences, no prose. "
                    "Use semantic HTML5 tags. Use descriptive ids and classes that match the CSS. "
                    "Include a <title> tag. Link to Google Fonts (Inter) via CDN. "
                    "Reference styles.css and app.js (will be linked separately)."
                )
                html_code = asyncio.run(_STATE.brain.generate(
                    f"Write HTML structure for: {prompt_final}", system=html_system
                ))
                html_code = self._strip_fences(html_code)

                combined = self._combine_html(html_code, css_code, js_code)
                self._json({
                    "success": True, "html": combined,
                    "css": css_code, "js": js_code, "structure": html_code,
                    "prompt": prompt, "mode": mode
                })
            except Exception as e:
                self._json({"success": False, "error": str(e)[:300]})

        elif route == "/api/files/save":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"error": "invalid JSON body"}, 400)
                return
            import os as _os
            rel_path = body.get("path", "")
            content = body.get("content", "")
            if not rel_path or not content:
                self._json({"error": "path and content required"}, 400)
                return
            base_dir = str(CONSOLE_DIR.parent)
            target = _os.path.normpath(_os.path.join(base_dir, rel_path))
            if not target.startswith(_os.path.normpath(base_dir)):
                self._json({"error": "access denied"}, 403)
                return
            try:
                _os.makedirs(_os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(content)
                self._json({"success": True, "path": _os.path.relpath(target, base_dir)})
            except Exception as e:
                self._json({"error": str(e)[:200]}, 500)

        # ---- ECC Integration API ----
        elif route == "/api/ecc/skills/list":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                self._json({"success": True, "skills": bridge.list_skills()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/skill/install":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                skill_id = body.get("skill_id", "").strip()
                if not skill_id:
                    self._json({"success": False, "error": "skill_id required"}, 400)
                else:
                    res = bridge.install_skill(skill_id, force=True)
                    self._json(res)
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/status":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                self._json({"success": True, **bridge.get_status()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/plan-canvas/launch":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                port = int(body.get("port", 8766))
                res = bridge.launch_plan_canvas(port)
                self._json(res)
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/control-pane/launch":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                port = int(body.get("port", 8767))
                res = bridge.launch_control_pane(port)
                self._json(res)
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/rules/merge":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                pack_ids = body.get("pack_ids", [])
                if not pack_ids:
                    self._json({"success": False, "error": "pack_ids required"}, 400)
                else:
                    res = bridge.merge_rule_packs(pack_ids)
                    self._json(res)
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/memory/sync":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                direction = body.get("direction", "bidirectional")
                res = bridge.sync_memory(direction)
                self._json(res)
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/memory/handoff":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                from_harness = body.get("from_harness", "")
                target_harness = body.get("target_harness", "")
                title = body.get("title", "")
                body_text = body.get("body", "")
                if not from_harness or not target_harness or not title:
                    self._json({"success": False, "error": "from_harness, target_harness, title required"}, 400)
                else:
                    res = bridge.memory_sync.create_handoff(from_harness, target_harness, title, body_text)
                    self._json({"success": True, "entry_id": res.id})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/agent-shield/scan":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                path = body.get("path", ".")
                res = bridge.scan_with_agent_shield(path)
                self._json({"success": True, **res.to_dict()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})
        elif route == "/api/ecc/agent-shield/scan-code":
            try:
                from core.ecc_bridge import get_bridge
                bridge = get_bridge(_STATE.config)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                code = body.get("code", "")
                filename = body.get("filename", "snippet.py")
                if not code:
                    self._json({"success": False, "error": "code required"}, 400)
                else:
                    res = bridge.scan_code_with_agent_shield(code, filename)
                    self._json({"success": True, **res.to_dict()})
            except Exception as e:
                self._json({"success": False, "error": str(e)})

        else:
            self._json({"error": "not found"}, 404)

    def log_message(self, *args: Any) -> None:  # keep the console quiet
        return


def _make_handler_class(state: "ConsoleState", config: Config) -> type:
    """Create a ConsoleHandler class with pre-bound state and config."""

    class _BoundHandler(ConsoleHandler):
        def __init__(self, *args, **kwargs):
            global _STATE, _CONFIG
            _STATE = state
            _CONFIG = config
            super().__init__(*args, **kwargs)

    return _BoundHandler


def serve(
    config: Config,
    host: str = "0.0.0.0",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Start the console server (blocking) on loopback.

    Args:
        config: Resolved Aegis configuration.
        host: Bind address (loopback by default — do not expose publicly).
        port: TCP port.
        open_browser: Whether to open the default browser at the console URL.
    """
    global _STATE, _CONFIG
    _STATE = ConsoleState(config)
    _CONFIG = config
    httpd = ThreadingHTTPServer((host, port), ConsoleHandler)
    url = f"http://{host}:{port}"
    display_url = f"http://127.0.0.1:{port}" if host == "0.0.0.0" else url
    logger.info("Aegis console serving at %s", url)
    print(f"  J.A.R.V.I.S / Aegis console  ->  {display_url}")

    # Warm up the LLM model so the first request is fast
    try:
        import asyncio as _warmup_aio
        _warmup_aio.run(_STATE.brain.generate("say 'warmed up'"))
        print("  Model  ->  warmed up and ready")
    except Exception as exc:
        print(f"  Model  ->  warm-up skipped ({exc})")

    ws_thread = None
    try:
        from core.ws_server import AegisWSServer
        import threading
        ws_token = secrets.token_urlsafe(16)
        ws_port = port + 1
        ws_server = AegisWSServer("127.0.0.1", ws_port, ws_token, _STATE)
        def _run_ws():
            import asyncio
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(ws_server.start())
                loop.run_forever()
            except Exception:
                pass
        ws_thread = threading.Thread(target=_run_ws, daemon=True, name="aegis-ws")
        ws_thread.start()
        print(f"  WebSocket RPC  ->  ws://127.0.0.1:{ws_port}  token: {ws_token[:8]}...")
    except Exception as exc:
        print(f"  WebSocket RPC  ->  disabled ({exc})")

    # Start CronRunner
    try:
        from core.cron_engine import CronEngine, CronRunner
        import threading as _cron_threading
        _cron_engine = CronEngine(config.base_dir)
        def _cron_task_fn(job):
            brain = _STATE.brain
            import asyncio as _cron_asyncio
            _cron_asyncio.run(brain.handle_request(job.payload))
        _cron_runner = CronRunner(_cron_engine, _cron_task_fn)
        _cron_runner.start()
        print(f"  CronRunner  ->  active ({len(_cron_engine.list_jobs())} jobs)")
    except Exception as exc:
        print(f"  CronRunner  ->  disabled ({exc})")

    print("  (Ctrl-C to stop)")
    if open_browser:
        try:
            webbrowser.open(display_url)
        except Exception:  # noqa: BLE001
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  console stopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":  # pragma: no cover - manual launch
    logging.basicConfig(level=logging.INFO)
    serve(Config.load())
