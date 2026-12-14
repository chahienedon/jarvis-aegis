"""Enhanced Plugin Hooks System for Aegis
==========================================

Inspired by OpenClaw's plugin hook architecture, this module provides a
typed, priority-ordered hook registry that lets plugins intercept and
modify tool calls, agent lifecycle events, and error handling.

Hook Types
----------
  before_tool_call   — fired before a tool executes; may block or alter context
  after_tool_call    — fired after a tool executes; may modify the output
  before_agent_run   — fired before an agent task begins; may alter task context
  after_agent_run    — fired after an agent task completes; may alter the result
  on_error           — fired when an agent or tool raises an exception
  on_session_start   — fired when a new session is created
  on_session_end     — fired when a session is torn down

Lifecycle
---------
1. Plugins register callbacks via ``HookRegistry.register``.
2. The registry keeps hooks sorted by priority (higher fires first).
3. ``emit_before_tool`` / ``emit_after_tool`` provide the primary
   interception points for tool execution pipelines.
4. ``BeforeToolCallInterceptor`` and ``AfterToolCallInterceptor`` wrap
   the registry with convenience methods for the executor.
5. ``AgentRunHooks`` wraps the registry for the agent run lifecycle.

Thread Safety
-------------
All mutable state is protected by an ``RLock`` so hooks can be registered
and emitted concurrently without corruption.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hook type constants
# ---------------------------------------------------------------------------

BEFORE_TOOL_CALL = "before_tool_call"
AFTER_TOOL_CALL = "after_tool_call"
BEFORE_AGENT_RUN = "before_agent_run"
AFTER_AGENT_RUN = "after_agent_run"
ON_ERROR = "on_error"
ON_SESSION_START = "on_session_start"
ON_SESSION_END = "on_session_end"

VALID_HOOK_TYPES = frozenset({
    BEFORE_TOOL_CALL,
    AFTER_TOOL_CALL,
    BEFORE_AGENT_RUN,
    AFTER_AGENT_RUN,
    ON_ERROR,
    ON_SESSION_START,
    ON_SESSION_END,
})


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class HookEvent:
    """Represents a single hook invocation event."""
    hook_type: str
    tool_name: str
    context: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)
    result: Optional[Any] = None


@dataclass
class HookResult:
    """Returned by every hook invocation to convey the hook's decision."""
    allowed: bool = True
    modified_context: Optional[Dict[str, Any]] = None
    reason: str = ""
    override_output: Optional[str] = None


@dataclass
class PluginHook:
    """A single registered hook entry."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    plugin_name: str = ""
    hook_type: str = ""
    priority: int = 0
    callback: Optional[Callable[..., Any]] = field(default=None, repr=False)
    enabled: bool = True

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "plugin_name": self.plugin_name,
            "hook_type": self.hook_type,
            "priority": self.priority,
            "enabled": self.enabled,
        }


# ---------------------------------------------------------------------------
# HookRegistry
# ---------------------------------------------------------------------------

class HookRegistry:
    """Central registry that stores, orders, and fires plugin hooks.

    Hooks are sorted by ``priority`` descending (highest priority fires
    first).  Priority 0 is the default.
    """

    def __init__(self) -> None:
        self._hooks: Dict[str, List[PluginHook]] = {ht: [] for ht in VALID_HOOK_TYPES}
        self._lock = threading.RLock()
        self._sorted: Dict[str, bool] = {ht: True for ht in VALID_HOOK_TYPES}

    # -- registration -------------------------------------------------------

    def register(
        self,
        plugin_name: str,
        hook_type: str,
        callback: Callable[..., Any],
        priority: int = 0,
    ) -> PluginHook:
        """Register a hook and return the created ``PluginHook``."""
        if hook_type not in VALID_HOOK_TYPES:
            raise ValueError(
                f"Invalid hook type {hook_type!r}. "
                f"Valid types: {', '.join(sorted(VALID_HOOK_TYPES))}"
            )
        hook = PluginHook(
            plugin_name=plugin_name,
            hook_type=hook_type,
            priority=priority,
            callback=callback,
        )
        with self._lock:
            self._hooks[hook_type].append(hook)
            self._sorted[hook_type] = False
        logger.info(
            "Registered hook %s (%s) from plugin %s with priority %d",
            hook.id, hook_type, plugin_name, priority,
        )
        return hook

    def unregister(self, hook_id: str) -> bool:
        """Remove a hook by its id. Returns True if found and removed."""
        with self._lock:
            for hook_type in self._hooks:
                for idx, hook in enumerate(self._hooks[hook_type]):
                    if hook.id == hook_id:
                        self._hooks[hook_type].pop(idx)
                        logger.info("Unregistered hook %s", hook_id)
                        return True
        return False

    # -- enable / disable ---------------------------------------------------

    def enable(self, hook_id: str) -> bool:
        """Re-enable a previously disabled hook."""
        with self._lock:
            for hook_type in self._hooks:
                for hook in self._hooks[hook_type]:
                    if hook.id == hook_id:
                        hook.enabled = True
                        return True
        return False

    def disable(self, hook_id: str) -> bool:
        """Disable a hook without removing it."""
        with self._lock:
            for hook_type in self._hooks:
                for hook in self._hooks[hook_type]:
                    if hook.id == hook_id:
                        hook.enabled = False
                        return True
        return False

    # -- queries ------------------------------------------------------------

    def list_hooks(self, hook_type: Optional[str] = None) -> List[PluginHook]:
        """Return all hooks, optionally filtered by type. Sorted by priority."""
        with self._lock:
            if hook_type is not None:
                return sorted(self._hooks.get(hook_type, []), key=lambda h: -h.priority)
            result: List[PluginHook] = []
            for ht in self._hooks:
                result.extend(self._hooks[ht])
            return sorted(result, key=lambda h: -h.priority)

    def get_plugin_hooks(self, plugin_name: str) -> List[PluginHook]:
        """Return all hooks registered by *plugin_name*."""
        with self._lock:
            result: List[PluginHook] = []
            for hooks in self._hooks.values():
                for hook in hooks:
                    if hook.plugin_name == plugin_name:
                        result.append(hook)
            return sorted(result, key=lambda h: -h.priority)

    # -- internal helpers ---------------------------------------------------

    def _ensure_sorted(self, hook_type: str) -> None:
        if not self._sorted[hook_type]:
            self._hooks[hook_type].sort(key=lambda h: -h.priority)
            self._sorted[hook_type] = True

    def _active_hooks(self, hook_type: str) -> List[PluginHook]:
        self._ensure_sorted(hook_type)
        return [h for h in self._hooks[hook_type] if h.enabled and h.callback is not None]

    # -- emission -----------------------------------------------------------

    def emit(self, hook_type: str, context: Dict[str, Any]) -> List[HookResult]:
        """Fire all enabled hooks of *hook_type* and return collected results.

        Each hook callback receives ``(context: dict)`` and is expected to
        return a ``HookResult``.  Non-HookResult return values are wrapped.
        """
        results: List[HookResult] = []
        active = self._active_hooks(hook_type)
        for hook in active:
            try:
                raw = hook.callback(deepcopy(context))
                if isinstance(raw, HookResult):
                    results.append(raw)
                else:
                    results.append(HookResult(allowed=True, reason=str(raw) if raw else ""))
            except Exception as exc:
                logger.error(
                    "Hook %s (plugin=%s, type=%s) raised: %s",
                    hook.id, hook.plugin_name, hook_type, exc,
                )
                results.append(HookResult(allowed=False, reason=f"Hook error: {exc}"))
        return results

    def emit_before_tool(self, tool_name: str, context: Dict[str, Any]) -> HookResult:
        """Emit ``before_tool_call`` hooks and merge results into one.

        If *any* hook sets ``allowed=False`` the merged result blocks the
        call.  Modified contexts are merged in priority order (highest
        priority wins for overlapping keys).
        """
        merged_ctx = deepcopy(context)
        combined = HookResult(allowed=True, modified_context=merged_ctx)
        ctx = {
            **merged_ctx,
            "_tool_name": tool_name,
            "_hook_type": BEFORE_TOOL_CALL,
        }
        for hook_result in self.emit(BEFORE_TOOL_CALL, ctx):
            if not hook_result.allowed:
                combined.allowed = False
                combined.reason = hook_result.reason or combined.reason
            if hook_result.modified_context:
                merged_ctx.update(hook_result.modified_context)
        combined.modified_context = merged_ctx
        return combined

    def emit_after_tool(
        self,
        tool_name: str,
        context: Dict[str, Any],
        result: str = "",
    ) -> HookResult:
        """Emit ``after_tool_call`` hooks and merge results.

        The first hook that supplies an ``override_output`` wins.
        """
        combined = HookResult(allowed=True, override_output=result)
        ctx = {
            **deepcopy(context),
            "_tool_name": tool_name,
            "_hook_type": AFTER_TOOL_CALL,
            "_result": result,
        }
        for hook_result in self.emit(AFTER_TOOL_CALL, ctx):
            if not hook_result.allowed:
                combined.allowed = False
                combined.reason = hook_result.reason or combined.reason
            if hook_result.override_output is not None and combined.override_output is None:
                combined.override_output = hook_result.override_output
            if hook_result.modified_context:
                if combined.modified_context is None:
                    combined.modified_context = {}
                combined.modified_context.update(hook_result.modified_context)
        return combined


# ---------------------------------------------------------------------------
# BeforeToolCallInterceptor
# ---------------------------------------------------------------------------

class BeforeToolCallInterceptor:
    """Convenience wrapper around ``HookRegistry`` for pre-execution checks."""

    def __init__(self, registry: HookRegistry) -> None:
        self._registry = registry

    def check(self, tool_name: str, context: Dict[str, Any]) -> HookResult:
        """Run before_tool_call hooks and return the merged result."""
        return self._registry.emit_before_tool(tool_name, context)

    def should_block(self, tool_name: str, context: Dict[str, Any]) -> bool:
        """Return True if any hook blocks the tool call."""
        return not self.check(tool_name, context).allowed

    def get_modified_context(self, tool_name: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """Return the context after all hook modifications have been applied."""
        result = self.check(tool_name, context)
        return result.modified_context if result.modified_context is not None else deepcopy(context)


# ---------------------------------------------------------------------------
# AfterToolCallInterceptor
# ---------------------------------------------------------------------------

class AfterToolCallInterceptor:
    """Convenience wrapper around ``HookRegistry`` for post-execution notification."""

    def __init__(self, registry: HookRegistry) -> None:
        self._registry = registry

    def notify(self, tool_name: str, context: Dict[str, Any], result: str = "") -> HookResult:
        """Notify all after_tool_call hooks and return the merged result."""
        return self._registry.emit_after_tool(tool_name, context, result)

    def can_modify_output(self, tool_name: str) -> bool:
        """Check whether any active after_tool_call hook exists for *tool_name*."""
        active = self._registry._active_hooks(AFTER_TOOL_CALL)  # noqa: SLF001
        for hook in active:
            ctx: Dict[str, Any] = {"_tool_name": tool_name}
            try:
                if hook.callback and hasattr(hook.callback, "__code__"):
                    params = list(hook.callback.__code__.co_varnames[: hook.callback.__code__.co_argcount])
                    if len(params) >= 1:
                        return True
            except Exception:
                pass
        return len(active) > 0

    def get_modified_output(self, tool_name: str, result: str) -> str:
        """Return the possibly-modified output after all hooks have processed it."""
        hook_result = self.notify(tool_name, {}, result)
        return hook_result.override_output if hook_result.override_output is not None else result


# ---------------------------------------------------------------------------
# AgentRunHooks
# ---------------------------------------------------------------------------

class AgentRunHooks:
    """Lifecycle hooks for agent task execution.

    Wraps the registry to provide ``before_run``, ``after_run``, and
    ``on_error`` convenience methods used by the agent executor.
    """

    def __init__(self, registry: HookRegistry) -> None:
        self._registry = registry

    def before_run(self, task: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """Emit ``before_agent_run`` and return the (possibly modified) context."""
        ctx = {
            **deepcopy(context),
            "_task": task,
            "_hook_type": BEFORE_AGENT_RUN,
        }
        merged = deepcopy(ctx)
        for hook_result in self._registry.emit(BEFORE_AGENT_RUN, ctx):
            if hook_result.modified_context:
                merged.update(hook_result.modified_context)
        return merged

    def after_run(self, task: str, result: str) -> Dict[str, Any]:
        """Emit ``after_agent_run`` and return a dict with the (possibly modified) result."""
        ctx = {
            "_task": task,
            "_result": result,
            "_hook_type": AFTER_AGENT_RUN,
        }
        merged: Dict[str, Any] = {"result": result}
        for hook_result in self._registry.emit(AFTER_AGENT_RUN, ctx):
            if hook_result.override_output is not None:
                merged["result"] = hook_result.override_output
            if hook_result.modified_context:
                merged.update(hook_result.modified_context)
        return merged

    def on_error(self, task: str, error: Exception) -> str:
        """Emit ``on_error`` hooks. Returns the first non-empty override reason
        or the original error message."""
        ctx = {
            "_task": task,
            "_error": str(error),
            "_error_type": type(error).__name__,
            "_hook_type": ON_ERROR,
        }
        for hook_result in self._registry.emit(ON_ERROR, ctx):
            if hook_result.override_output:
                return hook_result.override_output
        return str(error)
