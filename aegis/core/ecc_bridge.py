"""ECC Bridge — Integrates ECC components into AEGIS.

This module provides the main integration layer between ECC (Engineering Control Center)
and AEGIS, handling:
- ECC component discovery (skills, agents, commands, rules, hooks)
- Skill → Tool conversion and installation
- Agent → SWARM tier mapping
- Hook adaptation
- Rule pack → GovernanceStore merge
- Memory Vault sync
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.config import Config

logger = logging.getLogger("aegis.ecc_bridge")

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

@dataclass
class ECCConfig:
    """ECC integration configuration."""
    
    # Paths
    ecc_root: Path
    skills_dir: Path
    agents_dir: Path
    commands_dir: Path
    rules_dir: Path
    hooks_dir: Path
    scripts_dir: Path
    mcp_configs_dir: Path
    contexts_dir: Path
    
    # State
    installed_skills: Dict[str, Any] = field(default_factory=dict)
    installed_agents: Dict[str, Any] = field(default_factory=dict)
    selected_rule_packs: List[str] = field(default_factory=list)
    
    # Feature flags
    enable_skill_tool_conversion: bool = True
    enable_agent_swarm_mapping: bool = True
    enable_hook_adaptation: bool = True
    enable_rule_merge: bool = True
    enable_memory_sync: bool = True
    enable_plan_canvas: bool = True
    enable_control_pane: bool = True
    enable_agent_shield: bool = True
    
    @classmethod
    def from_config(cls, config: Config) -> "ECCConfig":
        """Create from AEGIS config with sensible defaults."""
        # Try to find ECC root
        ecc_root = cls._find_ecc_root()
        
        if ecc_root is None:
            # Use default relative location
            ecc_root = config.base_dir / "ECC"
        
        return cls(
            ecc_root=ecc_root,
            skills_dir=ecc_root / "skills",
            agents_dir=ecc_root / "agents",
            commands_dir=ecc_root / "commands",
            rules_dir=ecc_root / "rules",
            hooks_dir=ecc_root / "hooks",
            scripts_dir=ecc_root / "scripts",
            mcp_configs_dir=ecc_root / "mcp-configs",
            contexts_dir=ecc_root / "contexts",
        )
    
    @staticmethod
    def _find_ecc_root() -> Optional[Path]:
        """Find ECC installation root."""
        # Check common locations
        candidates = [
            Path(os.environ.get("ECC_ROOT", "")) if os.environ.get("ECC_ROOT") else None,
            Path.cwd() / "ECC",
            Path(__file__).resolve().parent.parent.parent / "ECC",  # aegis/../ECC
            Path.home() / "ECC",
            Path("/opt/ECC"),
        ]
        
        for candidate in candidates:
            if candidate and candidate.exists() and (candidate / "skills").exists():
                return candidate
        return None
    
    def save_state(self, state_dir: Path):
        """Persist bridge state."""
        state_dir.mkdir(parents=True, exist_ok=True)
        state = {
            "installed_skills": self.installed_skills,
            "installed_agents": self.installed_agents,
            "selected_rule_packs": self.selected_rule_packs,
        }
        (state_dir / "ecc_bridge_state.json").write_text(
            json.dumps(state, indent=2, default=str), encoding="utf-8"
        )
    
    def load_state(self, state_dir: Path):
        """Load bridge state."""
        state_file = state_dir / "ecc_bridge_state.json"
        if state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                self.installed_skills = data.get("installed_skills", {})
                self.installed_agents = data.get("installed_agents", {})
                self.selected_rule_packs = data.get("selected_rule_packs", [])
            except Exception as e:
                logger.warning("Failed to load ECC bridge state: %s", e)


# --------------------------------------------------------------------------- #
# Component Scanners
# --------------------------------------------------------------------------- #

class ECCComponentScanner:
    """Scans ECC directories for components."""
    
    def __init__(self, ecc_config: ECCConfig):
        self.config = ecc_config
    
    def scan_all(self) -> Dict[str, List[Dict[str, Any]]]:
        """Scan all ECC component types."""
        return {
            "skills": self.scan_skills(),
            "agents": self.scan_agents(),
            "commands": self.scan_commands(),
            "rule_packs": self.scan_rule_packs(),
            "hooks": self.scan_hooks(),
            "mcp_servers": self.scan_mcp_servers(),
        }
    
    def scan_skills(self) -> List[Dict[str, Any]]:
        """Scan for ECC skills."""
        skills = []
        if not self.config.skills_dir.exists():
            return skills
        
        for skill_dir in sorted(self.config.skills_dir.iterdir()):
            if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                continue
            
            skill_file = skill_dir / "SKILL.md"
            if not skill_file.exists():
                continue
            
            try:
                content = skill_file.read_text(encoding="utf-8")
                frontmatter = self._extract_frontmatter(content)
                
                skills.append({
                    "id": skill_dir.name,
                    "name": frontmatter.get("name", skill_dir.name.replace("-", " ").title()),
                    "description": frontmatter.get("description", "")[:200],
                    "category": frontmatter.get("category", "workflow"),
                    "risk_level": frontmatter.get("risk_level", "low"),
                    "has_scripts": (skill_dir / "scripts").exists(),
                    "installed": skill_dir.name in self.config.installed_skills,
                })
            except Exception as e:
                logger.warning("Failed to scan skill %s: %s", skill_dir.name, e)
        
        return skills
    
    def scan_agents(self) -> List[Dict[str, Any]]:
        """Scan for ECC agents."""
        agents = []
        if not self.config.agents_dir.exists():
            return agents
        
        for agent_file in sorted(self.config.agents_dir.glob("*.md")):
            try:
                content = agent_file.read_text(encoding="utf-8")
                frontmatter = self._extract_frontmatter(content)
                
                agents.append({
                    "id": agent_file.stem,
                    "name": frontmatter.get("name", agent_file.stem),
                    "description": frontmatter.get("description", "")[:200],
                    "category": frontmatter.get("category", "general"),
                    "when_to_use": frontmatter.get("when_to_use", ""),
                    "installed": agent_file.stem in self.config.installed_agents,
                })
            except Exception as e:
                logger.warning("Failed to scan agent %s: %s", agent_file.name, e)
        
        return agents
    
    def scan_commands(self) -> List[Dict[str, Any]]:
        """Scan for ECC commands."""
        commands = []
        if not self.config.commands_dir.exists():
            return commands
        
        for cmd_file in sorted(self.config.commands_dir.glob("*.md")):
            try:
                content = cmd_file.read_text(encoding="utf-8")
                first_line = content.split("\n")[0] if content else ""
                
                commands.append({
                    "id": cmd_file.stem,
                    "name": cmd_file.stem.replace("-", " ").title(),
                    "description": first_line[:200] if first_line else "",
                    "is_slash_command": first_line.startswith("/"),
                })
            except Exception as e:
                logger.warning("Failed to scan command %s: %s", cmd_file.name, e)
        
        return commands
    
    def scan_rule_packs(self) -> List[Dict[str, Any]]:
        """Scan for rule packs."""
        packs = []
        if not self.config.rules_dir.exists():
            return packs
        
        # Always include common
        if (self.config.rules_dir / "common").exists():
            packs.append({
                "id": "common",
                "name": "Common Standards",
                "description": "Universal coding standards and best practices",
                "required": True,
            })
        
        # Language-specific packs
        for lang_dir in sorted(self.config.rules_dir.iterdir()):
            if lang_dir.is_dir() and lang_dir.name != "common" and not lang_dir.name.startswith("."):
                packs.append({
                    "id": lang_dir.name,
                    "name": f"{lang_dir.name.title()} Standards",
                    "description": f"Language-specific rules for {lang_dir.name}",
                    "required": False,
                })
        
        return packs
    
    def scan_hooks(self) -> List[Dict[str, Any]]:
        """Scan ECC hooks configuration."""
        hooks = []
        hooks_file = self.config.hooks_dir / "hooks.json"
        if hooks_file.exists():
            try:
                data = json.loads(hooks_file.read_text(encoding="utf-8"))
                for hook_type, hook_list in data.get("hooks", {}).items():
                    for hook in hook_list:
                        hooks.append({
                            "type": hook_type,
                            "id": hook.get("id", "unknown"),
                            "description": hook.get("description", "")[:200],
                            "matcher": hook.get("matcher", "*"),
                        })
            except Exception as e:
                logger.warning("Failed to scan hooks: %s", e)
        return hooks
    
    def scan_mcp_servers(self) -> List[Dict[str, Any]]:
        """Scan MCP server configurations."""
        servers = []
        mcp_file = self.config.mcp_configs_dir / "mcp-servers.json"
        if mcp_file.exists():
            try:
                data = json.loads(mcp_file.read_text(encoding="utf-8"))
                for server in data.get("mcpServers", []):
                    servers.append({
                        "name": server.get("name", "unknown"),
                        "command": server.get("command", ""),
                        "args": server.get("args", []),
                        "env": server.get("env", {}),
                    })
            except Exception as e:
                logger.warning("Failed to scan MCP servers: %s", e)
        return servers
    
    def _extract_frontmatter(self, content: str) -> Dict[str, Any]:
        """Extract YAML frontmatter from markdown."""
        if content.startswith("---"):
            end = content.find("---", 3)
            if end != -1:
                try:
                    import yaml
                    return yaml.safe_load(content[3:end]) or {}
                except Exception:
                    pass
        return {}


# --------------------------------------------------------------------------- #
# ECC Bridge Main Class
# --------------------------------------------------------------------------- #

class ECCBridge:
    """Main integration bridge between ECC and AEGIS."""
    
    def __init__(self, config: Config):
        self.config = config
        self.ecc_config = ECCConfig.from_config(config)
        self.scanner = ECCComponentScanner(self.ecc_config)
        
        # Lazy-loaded converters
        self._skill_converter = None
        self._agent_mapper = None
        self._hook_adapter = None
        self._rule_merger = None
        self._memory_sync = None
        self._plan_canvas = None
        self._control_pane = None
        self._agent_shield = None
    
    # --- Lazy component loading ---
    
    @property
    def skill_converter(self):
        if self._skill_converter is None:
            from core.ecc_skill_to_tool import SkillToToolConverter
            self._skill_converter = SkillToToolConverter(self)
        return self._skill_converter
    
    @property
    def agent_mapper(self):
        if self._agent_mapper is None:
            from core.ecc_agent_mapper import ECCAgentMapper
            self._agent_mapper = ECCAgentMapper(self)
        return self._agent_mapper
    
    @property
    def hook_adapter(self):
        if self._hook_adapter is None:
            from core.ecc_hooks import ECCHookAdapter
            self._hook_adapter = ECCHookAdapter(self)
        return self._hook_adapter
    
    @property
    def rule_merger(self):
        if self._rule_merger is None:
            from core.ecc_rules import ECCRuleMerger
            self._rule_merger = ECCRuleMerger(self)
        return self._rule_merger
    
    @property
    def memory_sync(self):
        if self._memory_sync is None:
            from core.ecc_memory import ECCMemorySync
            self._memory_sync = ECCMemorySync(self)
        return self._memory_sync
    
    @property
    def plan_canvas(self):
        if self._plan_canvas is None:
            from core.ecc_plan_canvas import ECCPlanCanvas
            self._plan_canvas = ECCPlanCanvas(self)
        return self._plan_canvas
    
    @property
    def control_pane(self):
        if self._control_pane is None:
            from core.ecc_control_pane import ECCControlPane
            self._control_pane = ECCControlPane(self)
        return self._control_pane
    
    @property
    def agent_shield(self):
        if self._agent_shield is None:
            from core.ecc_agent_shield import ECCAgentShield
            self._agent_shield = ECCAgentShield(self)
        return self._agent_shield
    
    # --- Public API ---
    
    def scan_ecc_components(self) -> Dict[str, List[Dict[str, Any]]]:
        """Scan all available ECC components."""
        return self.scanner.scan_all()
    
    def install_skill(self, skill_id: str, force: bool = False) -> Dict[str, Any]:
        """Install an ECC skill as AEGIS tool."""
        if not self.ecc_config.enable_skill_tool_conversion:
            return {"success": False, "error": "Skill-to-tool conversion disabled"}
        return self.skill_converter.convert_and_install(skill_id, force)
    
    def uninstall_skill(self, skill_id: str) -> Dict[str, Any]:
        """Uninstall an ECC skill tool."""
        return self.skill_converter.uninstall_skill(skill_id)
    
    def list_skills(self) -> List[Dict[str, Any]]:
        """List all ECC skills with install status."""
        return self.skill_converter.list_available_skills()
    
    def install_skills_batch(self, skill_ids: List[str]) -> Dict[str, Any]:
        """Install multiple skills as tools."""
        return self.skill_converter.install_skills_batch(skill_ids)
    
    def install_agent(self, agent_id: str) -> Dict[str, Any]:
        """Map an ECC agent to SWARM."""
        if not self.ecc_config.enable_agent_swarm_mapping:
            return {"success": False, "error": "Agent-to-SWARM mapping disabled"}
        return self.agent_mapper.map_agent(agent_id)
    
    def map_agents_to_swarm(self) -> Dict[str, Any]:
        """Map all available ECC agents to SWARM tiers."""
        return self.agent_mapper.map_all()
    
    def uninstall_agent(self, agent_id: str) -> Dict[str, Any]:
        """Remove an ECC agent from SWARM."""
        return self.agent_mapper.unmap_agent(agent_id)
    
    def list_agents(self) -> List[Dict[str, Any]]:
        """List all ECC agents with SWARM mapping status."""
        return self.scanner.scan_agents()
    
    def adapt_hooks(self) -> Dict[str, Any]:
        """Adapt ECC hooks for AEGIS executor."""
        if not self.ecc_config.enable_hook_adaptation:
            return {"success": False, "error": "Hook adaptation disabled"}
        return self.hook_adapter.adapt_all()
    
    def merge_rule_packs(self, pack_ids: List[str]) -> Dict[str, Any]:
        """Merge ECC rule packs into GovernanceStore."""
        if not self.ecc_config.enable_rule_merge:
            return {"success": False, "error": "Rule merge disabled"}
        self.ecc_config.selected_rule_packs = pack_ids
        return self.rule_merger.merge_packs(pack_ids)
    
    def list_rule_packs(self) -> List[Dict[str, Any]]:
        """List available rule packs."""
        return self.scanner.scan_rule_packs()
    
    def sync_memory(self) -> Dict[str, Any]:
        """Sync ECC Memory Vault with AEGIS memory."""
        if not self.ecc_config.enable_memory_sync:
            return {"success": False, "error": "Memory sync disabled"}
        return self.memory_sync.sync()
    
    def get_plan_canvas_status(self) -> Dict[str, Any]:
        """Get Plan Canvas integration status."""
        if not self.ecc_config.enable_plan_canvas:
            return {"enabled": False}
        
        canvas_script = self.ecc_config.scripts_dir / "plan-canvas.js"
        return {
            "enabled": True,
            "available": canvas_script.exists(),
            "script_path": str(canvas_script) if canvas_script.exists() else None,
        }
    
    def get_plan_canvas_status(self) -> Dict[str, Any]:
        """Get Plan Canvas integration status."""
        if not self.ecc_config.enable_plan_canvas:
            return {"enabled": False}
        
        canvas_script = self.ecc_config.scripts_dir / "plan-canvas.js"
        return {
            "enabled": True,
            "available": canvas_script.exists(),
            "script_path": str(canvas_script) if canvas_script.exists() else None,
        }
    
    def launch_plan_canvas(self, port: int = 8766) -> Dict[str, Any]:
        """Launch Plan Canvas server."""
        return self.plan_canvas.launch(port)
    
    def launch_control_pane(self, port: int = 8767) -> Dict[str, Any]:
        """Launch Control Pane server."""
        return self.control_pane.launch(port)
    
    def get_control_pane_status(self) -> Dict[str, Any]:
        """Get Control Pane integration status."""
        if not self.ecc_config.enable_control_pane:
            return {"enabled": False}
        
        pane_script = self.ecc_config.scripts_dir / "control-pane.js"
        return {
            "enabled": True,
            "available": pane_script.exists(),
            "script_path": str(pane_script) if pane_script.exists() else None,
            "port": 8766,  # Different from JARVIS (8765)
        }
    
    def get_agent_shield_status(self) -> Dict[str, Any]:
        """Get AgentShield availability status."""
        if not self.ecc_config.enable_agent_shield:
            return {"enabled": False}
        
        return self.agent_shield.get_status()
    
    def scan_with_agent_shield(self, target_path: Optional[Path] = None) -> Dict[str, Any]:
        """Run AgentShield security scan."""
        if not self.ecc_config.enable_agent_shield:
            return {"success": False, "error": "AgentShield integration disabled"}
        
        return self.agent_shield.scan(target_path or self.config.base_dir)
    
    def scan_code_with_agent_shield(self, code: str, filename: str = "snippet.py") -> Dict[str, Any]:
        """Scan code snippet with AgentShield."""
        if not self.ecc_config.enable_agent_shield:
            return {"success": False, "error": "AgentShield integration disabled"}
        
        return self.agent_shield.scan_code(code, filename)
    
    def get_status(self) -> Dict[str, Any]:
        """Get bridge status summary."""
        return {
            "ecc_root": str(self.ecc_config.ecc_root),
            "ecc_exists": self.ecc_config.ecc_root.exists(),
            "installed_skills": len(self.ecc_config.installed_skills),
            "installed_agents": len(self.ecc_config.installed_agents),
            "selected_rule_packs": self.ecc_config.selected_rule_packs,
        }
    
    def save_state(self):
        """Persist bridge state."""
        self.ecc_config.save_state(self.config.base_dir / "memory")
    
    def load_state(self):
        """Load bridge state."""
        self.ecc_config.load_state(self.config.base_dir / "memory")


# --------------------------------------------------------------------------- #
# Module-level convenience
# --------------------------------------------------------------------------- #

_bridge_instance: Optional[ECCBridge] = None


def get_bridge(config: Config) -> ECCBridge:
    """Get or create the singleton bridge instance."""
    global _bridge_instance
    if _bridge_instance is None:
        _bridge_instance = ECCBridge(config)
        _bridge_instance.load_state()
    return _bridge_instance


def reset_bridge():
    """Reset the singleton (for testing)."""
    global _bridge_instance
    _bridge_instance = None


if __name__ == "__main__":
    # Quick test
    logging.basicConfig(level=logging.INFO)
    try:
        cfg = Config.load()
        bridge = get_bridge(cfg)
        components = bridge.scan_ecc_components()
        print("ECC Components Found:")
        for cat, items in components.items():
            print(f"  {cat}: {len(items)} items")
            for item in items[:3]:
                print(f"    - {item.get('id', item.get('name', 'unknown'))}")
            if len(items) > 3:
                print(f"    ... and {len(items) - 3} more")
    except Exception as e:
        print(f"Error: {e}")