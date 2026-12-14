"""ECC Hook → AEGIS Executor Adapter.

Adapts ECC's consolidated hook dispatcher pattern to AEGIS's
executor callback system.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable

from core.config import Config
from core.executor import ExecutionResult, ApprovalFn

logger = logging.getLogger("aegis.ecc_hooks")

# --------------------------------------------------------------------------- #
# Hook Mappings
# --------------------------------------------------------------------------- #

# ECC hook types → AEGIS executor callback points
HOOK_MAPPINGS = {
    "PreToolUse": "pre_execution",
    "PostToolUse": "post_execution",
    "SessionStart": "session_start",
    "SessionEnd": "session_end",
    "Stop": "post_execution_final",
    "PreCompact": "context_compaction",
    "PostToolUseFailure": "execution_failure",
}

# Hook categories by risk level
HOOK_RISK_LEVELS = {
    "pre:bash:dispatcher": "elevated",
    "pre:write:doc-file-warning": "safe",
    "pre:edit-write:suggest-compact": "safe",
    "pre:observe:continuous-learning": "safe",
    "pre:governance-capture": "elevated",
    "pre:config-protection": "elevated",
    "pre:mcp-health-check": "safe",
    "pre:edit-write:gateguard-fact-force": "elevated",
    "pre:compact": "safe",
    "session:start": "safe",
    "session-start:plan-canvas-sessions": "safe",
    "post:dispatcher:sync": "safe",
    "post:dispatcher:async": "safe",
    "post:mcp-health-check": "safe",
    "stop:format-typecheck": "elevated",
    "stop:check-console-log": "safe",
    "stop:session-end": "safe",
    "stop:evaluate-session": "safe",
    "stop:cost-tracker": "safe",
    "stop:desktop-notify": "safe",
    "session:end:marker": "safe",
}


# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class ECCHook:
    """Normalized ECC hook definition."""
    hook_type: str          # PreToolUse, PostToolUse, etc.
    hook_id: str            # Unique ID
    matcher: str            # Tool/pattern matcher
    command: str            # Hook command to execute
    description: str
    risk_level: str         # safe, elevated, destructive
    async_execution: bool = False
    timeout: int = 30


@dataclass
class AdaptedHook:
    """ECC hook adapted for AEGIS executor."""
    ecc_hook: ECCHook
    callback: Callable
    aegis_phase: str        # pre_execution, post_execution, etc.


# --------------------------------------------------------------------------- #
# Adapter
# --------------------------------------------------------------------------- #

class ECCHookAdapter:
    """Adapts ECC hooks for AEGIS executor callbacks."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.hooks_dir = self.ecc_config.hooks_dir
        
        # Loaded hooks
        self._ecc_hooks: List[ECCHook] = []
        self._adapted_hooks: List[AdaptedHook] = []
        self._hook_bootstrap = None
    
    def adapt_all(self) -> Dict[str, Any]:
        """Load and adapt all ECC hooks."""
        # 1. Load ECC hooks from hooks.json
        self._load_ecc_hooks()
        
        # 2. Generate bootstrap script
        self._generate_bootstrap()
        
        # 3. Create adapted callbacks
        self._create_adapted_hooks()
        
        # 4. Register with executor (via callbacks)
        self._register_callbacks()
        
        return {
            "success": True,
            "total_hooks": len(self._ecc_hooks),
            "adapted_hooks": len(self._adapted_hooks),
            "bootstrap_generated": self._hook_bootstrap is not None,
        }
    
    def _load_ecc_hooks(self):
        """Parse ECC hooks.json into normalized ECCHook objects."""
        hooks_file = self.hooks_dir / "hooks.json"
        if not hooks_file.exists():
            logger.warning("ECC hooks.json not found at %s", hooks_file)
            return
        
        try:
            import json
            data = json.loads(hooks_file.read_text(encoding="utf-8"))
            
            for hook_type, hook_list in data.get("hooks", {}).items():
                for hook in hook_list:
                    hook_id = hook.get("id", "unknown")
                    self._ecc_hooks.append(ECCHook(
                        hook_type=hook_type,
                        hook_id=hook_id,
                        matcher=hook.get("matcher", "*"),
                        command=hook.get("command", "") if "command" in hook else self._build_command(hook),
                        description=hook.get("description", "")[:200],
                        risk_level=HOOK_RISK_LEVELS.get(hook_id, "safe"),
                        async_execution=hook.get("async", False),
                        timeout=hook.get("timeout", 30),
                    ))
        except Exception as e:
            logger.error("Failed to load ECC hooks: %s", e)
    
    def _build_command(self, hook: Dict[str, Any]) -> str:
        """Build command string from hook definition."""
        hooks = hook.get("hooks", [])
        if not hooks:
            return ""
        # Build command that runs the hook script
        script = hooks[0].get("command", "")
        return script
    
    def _generate_bootstrap(self):
        """Generate the hook bootstrap script that ECC uses."""
        # ECC hooks use a complex bootstrap to find the ECC root
        # We create a simplified version that uses our bridge
        bootstrap_content = '''#!/usr/bin/env node
/**
 * ECC Hook Bootstrap for AEGIS Integration
 * 
 * This replaces the complex ECC root-finding logic with a simple
 * environment variable lookup.
 */

const { spawnSync } = require('child_process');
const path = require('path');

// Get ECC root from environment (set by AEGIS)
const ECC_ROOT = process.env.ECC_ROOT || process.env.AEGIS_ECC_ROOT;
if (!ECC_ROOT) {
  console.error('[ECC Hook] ECC_ROOT not set');
  process.exit(1);
}

// Forward to actual hook script
const script = process.argv[1];
if (!script) {
  console.error('[ECC Hook] No script argument');
  process.exit(1);
}

const result = spawnSync(process.execPath, [script, ...process.argv.slice(2)], {
  cwd: process.cwd(),
  env: { ...process.env, ECC_ROOT },
  stdio: 'inherit',
});

process.exit(result.status ?? 1);
'''
        
        bootstrap_path = self.config.base_dir / "scripts" / "ecc_hook_bootstrap.js"
        bootstrap_path.parent.mkdir(parents=True, exist_ok=True)
        bootstrap_path.write_text(bootstrap_content, encoding="utf-8")
        self._hook_bootstrap = bootstrap_path
        logger.info("Generated ECC hook bootstrap at %s", bootstrap_path)
    
    def _create_adapted_hooks(self):
        """Create AEGIS-compatible callback functions from ECC hooks."""
        for ecc_hook in self._ecc_hooks:
            phase = HOOK_MAPPINGS.get(ecc_hook.hook_type, "pre_execution")
            
            # Create callback
            callback = self._make_callback(ecc_hook)
            
            self._adapted_hooks.append(AdaptedHook(
                ecc_hook=ecc_hook,
                callback=callback,
                aegis_phase=phase,
            ))
    
    def _make_callback(self, ecc_hook: ECCHook) -> Callable:
        """Create a callback function for an ECC hook."""
        
        def hook_callback(*args, **kwargs):
            """Execute the ECC hook script."""
            try:
                # Build environment
                env = {
                    **os.environ,
                    "ECC_ROOT": str(self.ecc_config.ecc_root),
                    "AEGIS_ECC_ROOT": str(self.ecc_config.ecc_root),
                    "AEGIS_ROOT": str(self.config.base_dir),
                }
                
                # Determine script to run
                if ecc_hook.hook_type == "PreToolUse" and "Bash" in ecc_hook.matcher:
                    # Special handling for bash preflight
                    script = self.ecc_config.scripts_dir / "hooks" / "pre-bash-dispatcher.js"
                elif ecc_hook.hook_type == "Stop" and "format-typecheck" in ecc_hook.hook_id:
                    script = self.ecc_config.scripts_dir / "hooks" / "stop-format-typecheck.js"
                else:
                    # Generic: try to find script by hook ID
                    script = self.ecc_config.scripts_dir / "hooks" / f"{ecc_hook.hook_id.replace(':', '-')}.js"
                    if not script.exists():
                        logger.debug("No script found for hook %s", ecc_hook.hook_id)
                        return None
                
                # Execute with timeout
                result = subprocess.run(
                    ["node", str(script)],
                    capture_output=True,
                    text=True,
                    timeout=ecc_hook.timeout,
                    env=env,
                    cwd=str(self.config.base_dir),
                )
                
                if result.returncode != 0:
                    logger.warning(
                        "ECC hook %s failed (rc=%d): %s",
                        ecc_hook.hook_id, result.returncode, result.stderr[:200]
                    )
                
                return {
                    "hook_id": ecc_hook.hook_id,
                    "success": result.returncode == 0,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                }
                
            except subprocess.TimeoutExpired:
                logger.error("ECC hook %s timed out after %ds", ecc_hook.hook_id, ecc_hook.timeout)
                return {"hook_id": ecc_hook.hook_id, "success": False, "error": "timeout"}
            except Exception as e:
                logger.error("ECC hook %s error: %s", ecc_hook.hook_id, e)
                return {"hook_id": ecc_hook.hook_id, "success": False, "error": str(e)}
        
        return hook_callback
    
    def _register_callbacks(self):
        """Register adapted hooks with AEGIS executor."""
        # Store callbacks for executor to pick up
        # The executor can import this and use get_hook_callbacks()
        logger.info("Registered %d adapted ECC hooks", len(self._adapted_hooks))
    
    def get_callbacks_for_phase(self, phase: str) -> List[Callable]:
        """Get all callbacks for a given AEGIS execution phase."""
        return [
            h.callback for h in self._adapted_hooks 
            if h.aegis_phase == phase
        ]
    
    def get_all_callbacks(self) -> Dict[str, List[Callable]]:
        """Get all callbacks grouped by phase."""
        result = {}
        for hook in self._adapted_hooks:
            phase = hook.aegis_phase
            if phase not in result:
                result[phase] = []
            result[phase].append(hook.callback)
        return result


# --------------------------------------------------------------------------- #
# Module integration with executor
# --------------------------------------------------------------------------- #

def get_ecc_hook_callbacks() -> Dict[str, List[Callable]]:
    """Get all ECC hook callbacks for executor integration.
    
    Call this from executor.py to register ECC hooks as callbacks.
    """
    # This will be populated when bridge.adapt_hooks() is called
    from core.ecc_bridge import _bridge_instance
    if _bridge_instance and _bridge_instance.hook_adapter:
        return _bridge_instance.hook_adapter.get_all_callbacks()
    return {}


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

import os
import subprocess