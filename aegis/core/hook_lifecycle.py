"""Hook Lifecycle System — PreToolUse, PostToolUse, SessionStart events.

Inspired by Claude Code's hook system and Codex's lifecycle hooks.
Hooks allow users to enforce safety, automate workflows, and add guardrails.

Hook types:
    PreToolUse   — fires before a tool is executed (can block/modify)
    PostToolUse  — fires after a tool completes (can log/enrich)
    SessionStart — fires when a session begins (can inject context)
    TaskComplete — fires after a task finishes

Usage:
    from core.hook_lifecycle import HookManager
    hm = HookManager(base_dir)
    result = await hm.fire("PreToolUse", {"tool": "Bash", "command": "rm -rf /"})
    if result.blocked:
        print("Hook blocked the action:", result.reason)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.hook_lifecycle")

HOOK_TYPES = ("PreToolUse", "PostToolUse", "SessionStart", "TaskComplete", "ErrorOccurred")


@dataclass
class HookResult:
    blocked: bool = False
    reason: str = ""
    modified_payload: Optional[Dict[str, Any]] = None
    extra_context: str = ""


@dataclass
class HookDefinition:
    name: str
    hook_type: str
    command: Optional[str] = None
    script_path: Optional[str] = None
    matcher: Optional[Dict[str, Any]] = None
    enabled: bool = True
    priority: int = 0
    source: str = ""


class HookManager:
    """Manages lifecycle hooks — registration, matching, firing."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.hooks_dir = self.base_dir / ".aegis" / "hooks"
        self.hooks_dir.mkdir(parents=True, exist_ok=True)
        self._hooks: List[HookDefinition] = []
        self._builtin_hooks: List[Callable] = []
        self._load_hooks()

    def register_builtin(self, hook_type: str, fn: Callable) -> None:
        """Register a Python function as a hook."""
        self._builtin_hooks.append(fn)

    async def fire(self, hook_type: str, payload: Dict[str, Any]) -> HookResult:
        """Fire all hooks of the given type. Returns combined result."""
        result = HookResult()
        if hook_type not in HOOK_TYPES:
            return result
        for hook in sorted(self._hooks, key=lambda h: h.priority):
            if not hook.enabled or hook.hook_type != hook_type:
                continue
            if hook.matcher and not self._match(hook.matcher, payload):
                continue
            try:
                sub_result = await self._execute_hook(hook, payload)
                if sub_result.blocked:
                    result.blocked = True
                    result.reason = sub_result.reason or f"Blocked by hook: {hook.name}"
                    return result
                if sub_result.extra_context:
                    result.extra_context += sub_result.extra_context + "\n"
                if sub_result.modified_payload:
                    payload = sub_result.modified_payload
                    result.modified_payload = payload
            except Exception as exc:
                logger.warning("Hook %s failed: %s", hook.name, exc)
        for fn in self._builtin_hooks:
            try:
                r = fn(hook_type, payload)
                if hasattr(r, "__await__"):
                    r = await r
                if isinstance(r, HookResult) and r.blocked:
                    result.blocked = True
                    result.reason = r.reason
                    return result
            except Exception as exc:
                logger.debug("Builtin hook error: %s", exc)
        return result

    def add_hook(self, name: str, hook_type: str, command: Optional[str] = None,
                 matcher: Optional[Dict[str, Any]] = None, priority: int = 0) -> HookDefinition:
        hook = HookDefinition(
            name=name,
            hook_type=hook_type,
            command=command,
            matcher=matcher,
            priority=priority,
            source="user",
        )
        self._hooks.append(hook)
        self._persist_hooks()
        return hook

    def remove_hook(self, name: str) -> bool:
        before = len(self._hooks)
        self._hooks = [h for h in self._hooks if h.name != name]
        if len(self._hooks) < before:
            self._persist_hooks()
            return True
        return False

    def list_hooks(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": h.name,
                "hook_type": h.hook_type,
                "command": h.command,
                "matcher": h.matcher,
                "enabled": h.enabled,
                "priority": h.priority,
                "source": h.source,
            }
            for h in self._hooks
        ]

    def _load_hooks(self) -> None:
        hooks_file = self.hooks_dir / "hooks.json"
        if hooks_file.exists():
            try:
                data = json.loads(hooks_file.read_text(encoding="utf-8"))
                for h in data:
                    self._hooks.append(HookDefinition(**h))
            except Exception as exc:
                logger.warning("Failed to load hooks: %s", exc)
        self._add_safety_hooks()

    def _add_safety_hooks(self) -> None:
        """Register built-in safety hooks."""
        dangerous_commands = ["rm -rf", "rm -fr", "rmdir /s", "del /s", "format ", "> /dev/sd"]
        def _block_dangerous(hook_type: str, payload: Dict[str, Any]) -> HookResult:
            if hook_type != "PreToolUse":
                return HookResult()
            cmd = payload.get("command", "")
            for dc in dangerous_commands:
                if dc in cmd.lower():
                    return HookResult(blocked=True, reason=f"Dangerous command blocked: contains '{dc}'")
            return HookResult()
        self._builtin_hooks.append(_block_dangerous)

    def _persist_hooks(self) -> None:
        hooks_file = self.hooks_dir / "hooks.json"
        data = [
            {
                "name": h.name,
                "hook_type": h.hook_type,
                "command": h.command,
                "matcher": h.matcher,
                "enabled": h.enabled,
                "priority": h.priority,
                "source": h.source,
            }
            for h in self._hooks
            if h.source == "user"
        ]
        hooks_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _match(self, matcher: Dict[str, Any], payload: Dict[str, Any]) -> bool:
        for key, pattern in matcher.items():
            value = str(payload.get(key, ""))
            if isinstance(pattern, str):
                if pattern not in value:
                    return False
            elif isinstance(pattern, list):
                if not any(p in value for p in pattern):
                    return False
        return True

    async def _execute_hook(self, hook: HookDefinition, payload: Dict[str, Any]) -> HookResult:
        import asyncio
        if hook.command:
            proc = await asyncio.create_subprocess_shell(
                hook.command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
            output = (stdout or b"").decode(errors="replace").strip()
            if proc.returncode != 0:
                return HookResult(blocked=True, reason=output or f"Hook {hook.name} failed")
            return HookResult(extra_context=output)
        return HookResult()
