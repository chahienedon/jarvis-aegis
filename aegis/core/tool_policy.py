"""
Multi-Layer Tool Policy Pipeline for Aegis
==========================================

Inspired by OpenClaw's tool policy system, this module implements a layered
authorization pipeline that determines whether a tool invocation is allowed,
denied, or requires owner approval before execution.

Architecture
------------
Four policy layers are evaluated in order of increasing specificity:

  1. Global   — applies to every tool invocation across all agents.
  2. Agent    — scoped to a particular agent ID.
  3. Profile  — scoped to a named tool profile (e.g. "safe", "dangerous").
  4. Group    — scoped to a user-defined grouping of tools.

Each layer may declare one of three actions per tool:

  * ALLOW           — the tool may execute unconditionally.
  * DENY            — the tool is blocked; execution is refused.
  * REQUIRE_APPROVAL — execution proceeds only after explicit owner consent.

When multiple layers address the same tool, the most-specific layer wins
(Group > Profile > Agent > Global).  Within a single layer the highest
priority value takes precedence.

Dangerous and restricted profiles enforce owner-only gating: a non-owner
request is automatically denied regardless of lower-layer policy.

Default Profiles
----------------
  * safe      — sys_info, list_files (action: allow)
  * standard  — run_code, web_search  (action: allow)
  * dangerous — system_control, window_control (action: require_approval)
  * restricted— delete_file, format_disk (action: deny)
"""

from __future__ import annotations

import json
import logging
import os
import threading
from copy import deepcopy
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Action(str, Enum):
    """Possible disposition for a tool invocation."""
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class Scope(str, Enum):
    """Policy scope — determines evaluation precedence."""
    GLOBAL = "global"
    AGENT = "agent"
    PROFILE = "profile"
    GROUP = "group"


# Scope ordering: lower index = lower specificity.
_SCOPE_ORDER: Dict[Scope, int] = {
    Scope.GLOBAL: 0,
    Scope.AGENT: 1,
    Scope.PROFILE: 2,
    Scope.GROUP: 3,
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ToolPolicy:
    """A single policy rule for a tool."""
    tool_name: str
    action: Action
    scope: Scope
    priority: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "action": self.action.value,
            "scope": self.scope.value,
            "priority": self.priority,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ToolPolicy":
        return cls(
            tool_name=data["tool_name"],
            action=Action(data["action"]),
            scope=Scope(data["scope"]),
            priority=data.get("priority", 0),
        )


@dataclass
class ToolProfile:
    """A named collection of tool → action mappings."""
    name: str
    tools: Dict[str, str]
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "tools": dict(self.tools),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ToolProfile":
        return cls(
            name=data["name"],
            tools=dict(data.get("tools", {})),
            description=data.get("description", ""),
        )


# ---------------------------------------------------------------------------
# Built-in default profiles
# ---------------------------------------------------------------------------

_DEFAULT_PROFILES: Dict[str, ToolProfile] = {
    "safe": ToolProfile(
        name="safe",
        tools={
            "sys_info": Action.ALLOW.value,
            "list_files": Action.ALLOW.value,
        },
        description="Read-only system information tools that pose minimal risk.",
    ),
    "standard": ToolProfile(
        name="standard",
        tools={
            "run_code": Action.ALLOW.value,
            "web_search": Action.ALLOW.value,
        },
        description="General-purpose tools with moderate capabilities.",
    ),
    "dangerous": ToolProfile(
        name="dangerous",
        tools={
            "system_control": Action.REQUIRE_APPROVAL.value,
            "window_control": Action.REQUIRE_APPROVAL.value,
        },
        description=(
            "Tools that can alter system state; require explicit owner approval."
        ),
    ),
    "restricted": ToolProfile(
        name="restricted",
        tools={
            "delete_file": Action.DENY.value,
            "format_disk": Action.DENY.value,
        },
        description="Destructive tools that are denied by default.",
    ),
}


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

class ToolPolicyPipeline:
    """Central policy engine that resolves tool permissions across layers.

    Parameters
    ----------
    base_dir : str | Path
        Project root (or ``memory`` parent) used to locate
        ``memory/tool_policies.json``.
    """

    _FILE_NAME = "tool_policies.json"

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir)
        self._memory_dir = self._base_dir / "memory"
        self._file_path = self._memory_dir / self._FILE_NAME

        # Pools keyed by scope → list[ToolPolicy]
        self._policies: Dict[Scope, List[ToolPolicy]] = {s: [] for s in Scope}
        # Named profiles
        self._profiles: Dict[str, ToolProfile] = {}
        # Lock for thread-safety on mutations
        self._lock = threading.Lock()

        # Seed default profiles (deep copy so callers cannot mutate shared refs)
        for name, profile in _DEFAULT_PROFILES.items():
            self._profiles[name] = deepcopy(profile)

        # Attempt to load persisted state
        self.load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _ensure_memory_dir(self) -> None:
        self._memory_dir.mkdir(parents=True, exist_ok=True)

    def save(self) -> None:
        """Persist current policies and profiles to ``memory/tool_policies.json``."""
        self._ensure_memory_dir()
        payload = {
            "policies": [
                p.to_dict()
                for scope in Scope
                for p in self._policies[scope]
            ],
            "profiles": {
                name: prof.to_dict()
                for name, prof in self._profiles.items()
            },
        }
        with self._lock:
            tmp_path = self._file_path.with_suffix(".tmp")
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            # Atomic-ish replace on Windows (will overwrite).
            if self._file_path.exists():
                self._file_path.unlink()
            tmp_path.rename(self._file_path)
        logger.debug("Policy pipeline saved to %s", self._file_path)

    def load(self) -> None:
        """Load policies and profiles from disk (if the file exists)."""
        if not self._file_path.exists():
            logger.debug("No persisted policy file found; using defaults.")
            return
        try:
            with open(self._file_path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Failed to load policy file: %s", exc)
            return

        with self._lock:
            for pd in payload.get("policies", []):
                try:
                    pol = ToolPolicy.from_dict(pd)
                    self._policies[pol.scope].append(pol)
                except (KeyError, ValueError) as exc:
                    logger.warning("Skipping malformed policy entry %s: %s", pd, exc)

            for name, prof_dict in payload.get("profiles", {}).items():
                try:
                    self._profiles[name] = ToolProfile.from_dict(prof_dict)
                except (KeyError, ValueError) as exc:
                    logger.warning("Skipping malformed profile %s: %s", name, exc)

        logger.debug(
            "Loaded %d policies and %d profiles from %s",
            sum(len(v) for v in self._policies.values()),
            len(self._profiles),
            self._file_path,
        )

    # ------------------------------------------------------------------
    # Mutation helpers
    # ------------------------------------------------------------------

    def add_policy(
        self,
        tool_name: str,
        action: str | Action,
        scope: str | Scope,
        priority: int = 0,
    ) -> None:
        """Register a new policy rule (or replace an existing one for the
        same tool + scope combination)."""
        if isinstance(action, str):
            action = Action(action)
        if isinstance(scope, str):
            scope = Scope(scope)

        with self._lock:
            # Remove any existing rule for the same (tool, scope) pair so
            # that the latest addition wins.
            self._policies[scope] = [
                p for p in self._policies[scope]
                if not (p.tool_name == tool_name)
            ]
            self._policies[scope].append(
                ToolPolicy(
                    tool_name=tool_name,
                    action=action,
                    scope=scope,
                    priority=priority,
                )
            )
        logger.debug("Added policy %s/%s → %s (priority=%d)", scope.value, tool_name, action.value, priority)

    def remove_policy(self, tool_name: str, scope: str | Scope) -> bool:
        """Remove the policy for *tool_name* in *scope*.  Returns ``True``
        if a matching rule existed."""
        if isinstance(scope, str):
            scope = Scope(scope)

        with self._lock:
            before = len(self._policies[scope])
            self._policies[scope] = [
                p for p in self._policies[scope]
                if not (p.tool_name == tool_name)
            ]
            removed = len(self._policies[scope]) < before

        if removed:
            logger.debug("Removed policy %s/%s", scope.value, tool_name)
        return removed

    # ------------------------------------------------------------------
    # Profile management
    # ------------------------------------------------------------------

    def create_profile(
        self,
        name: str,
        tools: Dict[str, str],
        description: str = "",
    ) -> None:
        """Create (or overwrite) a named tool profile."""
        # Validate all action values.
        for tool, act in tools.items():
            Action(act)  # raises ValueError if invalid
        self._profiles[name] = ToolProfile(
            name=name, tools=dict(tools), description=description
        )
        logger.debug("Created/updated profile '%s' with %d tools", name, len(tools))

    def get_profiles(self) -> Dict[str, dict]:
        """Return serialised representations of all profiles."""
        return {name: prof.to_dict() for name, prof in self._profiles.items()}

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------

    def get_policies(self) -> List[dict]:
        """Return serialised representations of every registered policy."""
        return [
            p.to_dict()
            for scope in Scope
            for p in self._policies[scope]
        ]

    # ------------------------------------------------------------------
    # Resolution engine
    # ------------------------------------------------------------------

    def _collect_candidates(
        self,
        tool_name: str,
        agent_id: Optional[str],
        profile: Optional[str],
        group: Optional[str],
    ) -> List[ToolPolicy]:
        """Gather every policy that could apply to *tool_name*.

        Matching rules by scope:
          * Global  — all global policies for *tool_name*.
          * Agent   — policies whose tool_name encodes ``agent_id:tool_name``
            OR the bare tool_name (allowing per-agent overrides that still
            match on bare name).
          * Profile — policies whose tool_name is ``profile:tool_name`` or
            bare tool_name.  Additionally, if a named profile is active, its
            own tool→action mappings are injected as implicit PROFILE-scoped
            candidates (priority 0).
          * Group   — policies whose tool_name is ``group:tool_name`` or
            bare tool_name.

        This keeps the schema flat (a single ``tool_name`` field) while
        enabling scope-aware lookup.
        """
        candidates: List[ToolPolicy] = []

        for scope in Scope:
            for pol in self._policies[scope]:
                if scope == Scope.GLOBAL:
                    if pol.tool_name == tool_name:
                        candidates.append(pol)

                elif scope == Scope.AGENT:
                    namespaced = f"{agent_id}:{tool_name}" if agent_id else None
                    if pol.tool_name == tool_name or (namespaced and pol.tool_name == namespaced):
                        candidates.append(pol)

                elif scope == Scope.PROFILE:
                    namespaced = f"{profile}:{tool_name}" if profile else None
                    if pol.tool_name == tool_name or (namespaced and pol.tool_name == namespaced):
                        candidates.append(pol)

                elif scope == Scope.GROUP:
                    namespaced = f"{group}:{tool_name}" if group else None
                    if pol.tool_name == tool_name or (namespaced and pol.tool_name == namespaced):
                        candidates.append(pol)

        # Inject implicit candidates from the active profile's tool mappings.
        if profile and profile in self._profiles:
            prof = self._profiles[profile]
            if tool_name in prof.tools:
                candidates.append(
                    ToolPolicy(
                        tool_name=tool_name,
                        action=Action(prof.tools[tool_name]),
                        scope=Scope.PROFILE,
                        priority=0,
                    )
                )

        return candidates

    def resolve(
        self,
        tool_name: str,
        agent_id: Optional[str] = None,
        profile: Optional[str] = None,
        group: Optional[str] = None,
        is_owner: bool = True,
    ) -> ToolPolicy:
        """Resolve the effective policy for *tool_name*.

        Precedence (most specific wins):
          Group > Profile > Agent > Global

        Within the same scope the highest ``priority`` value wins.

        If no explicit rule exists the tool is allowed by default.
        """
        candidates = self._collect_candidates(tool_name, agent_id, profile, group)

        if not candidates:
            # No rule → default allow.
            return ToolPolicy(
                tool_name=tool_name,
                action=Action.ALLOW,
                scope=Scope.GLOBAL,
                priority=-1,
            )

        # Sort: most specific scope first, then highest priority.
        candidates.sort(
            key=lambda p: (_SCOPE_ORDER[p.scope], p.priority),
            reverse=True,
        )

        best = candidates[0]

        # Owner-only enforcement for dangerous / restricted profiles.
        dangerous_profiles = {"dangerous", "restricted"}
        if (
            not is_owner
            and profile in dangerous_profiles
            and best.action == Action.ALLOW
        ):
            # Non-owner using a dangerous profile → escalate to deny.
            return ToolPolicy(
                tool_name=tool_name,
                action=Action.DENY,
                scope=Scope.PROFILE,
                priority=best.priority + 1,
            )

        return best

    # ------------------------------------------------------------------
    # Convenience checks
    # ------------------------------------------------------------------

    def is_allowed(self, tool_name: str, **kwargs: Any) -> bool:
        """Return ``True`` when the tool may execute without further gating."""
        policy = self.resolve(tool_name, **kwargs)
        return policy.action == Action.ALLOW

    def requires_approval(self, tool_name: str, **kwargs: Any) -> bool:
        """Return ``True`` when explicit owner approval is needed."""
        policy = self.resolve(tool_name, **kwargs)
        return policy.action == Action.REQUIRE_APPROVAL


# ---------------------------------------------------------------------------
# BeforeToolCallHook — intercept tool invocations
# ---------------------------------------------------------------------------

class BeforeToolCallHook:
    """Wraps tool functions so that the policy pipeline is consulted before
    every invocation.

    Usage::

        pipeline = ToolPolicyPipeline(project_root)
        hook = BeforeToolCallHook(pipeline)

        # Wrap a tool function:
        safe_tool = hook.wrap(dangerous_function, "system_control")

        # Or use check() directly:
        result = hook.check("run_code", {"agent_id": "main"})
        if result["allowed"]:
            ...
    """

    def __init__(self, pipeline: ToolPolicyPipeline) -> None:
        self._pipeline = pipeline

    def check(
        self,
        tool_name: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Evaluate the policy for *tool_name* against *context*.

        Returns a dict with keys:

        * ``allowed``            — ``True`` if the tool may execute.
        * ``requires_approval``  — ``True`` if owner approval is needed.
        * ``reason``             — human-readable explanation.
        * ``policy``             — the resolved ``ToolPolicy`` as a dict.
        """
        ctx = context or {}
        policy = self._pipeline.resolve(
            tool_name,
            agent_id=ctx.get("agent_id"),
            profile=ctx.get("profile"),
            group=ctx.get("group"),
            is_owner=ctx.get("is_owner", True),
        )

        allowed = policy.action == Action.ALLOW
        requires_approval = policy.action == Action.REQUIRE_APPROVAL

        reasons = {
            Action.ALLOW: f"Tool '{tool_name}' is explicitly allowed by {policy.scope.value} policy.",
            Action.DENY: f"Tool '{tool_name}' is denied by {policy.scope.value} policy.",
            Action.REQUIRE_APPROVAL: (
                f"Tool '{tool_name}' requires owner approval "
                f"(source: {policy.scope.value} policy)."
            ),
        }

        return {
            "allowed": allowed,
            "requires_approval": requires_approval,
            "reason": reasons[policy.action],
            "policy": policy.to_dict(),
        }

    def wrap(
        self,
        tool_fn: Callable[..., Any],
        tool_name: str,
    ) -> Callable[..., Any]:
        """Return a wrapper around *tool_fn* that checks the pipeline before
        every call.

        If the tool is denied a ``PermissionError`` is raised.  If approval
        is required a ``RuntimeError`` is raised (in production, an async
        approval callback would replace this).  On allow the original
        function is invoked normally.
        """
        pipeline = self._pipeline

        def _guarded(*args: Any, **kwargs: Any) -> Any:
            # Build a lightweight context from kwargs if present.
            context: Dict[str, Any] = {}
            for key in ("agent_id", "profile", "group", "is_owner"):
                if key in kwargs:
                    context[key] = kwargs[key]

            result = pipeline.resolve(
                tool_name,
                agent_id=context.get("agent_id"),
                profile=context.get("profile"),
                group=context.get("group"),
                is_owner=context.get("is_owner", True),
            )
            allowed = result.action == Action.ALLOW
            requires_approval = result.action == Action.REQUIRE_APPROVAL

            if not allowed:
                raise PermissionError(
                    f"Tool '{tool_name}' is denied by the policy pipeline."
                )
            if requires_approval:
                raise RuntimeError(
                    f"Tool '{tool_name}' requires owner approval before execution."
                )

            # Strip context keys before forwarding to the real function.
            _CONTEXT_KEYS = {"agent_id", "profile", "group", "is_owner"}
            forward_kwargs = {k: v for k, v in kwargs.items() if k not in _CONTEXT_KEYS}
            return tool_fn(*args, **forward_kwargs)

        _guarded.__name__ = f"guarded_{tool_name}"
        _guarded.__doc__ = (
            f"Policy-guarded wrapper for '{tool_name}'. "
            "Delegates to the underlying function only when allowed."
        )
        return _guarded
