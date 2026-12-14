"""ECC Agent → SWARM Mapper.

Maps ECC's 67 specialized agents to AEGIS SWARM tiers for
enhanced multi-agent orchestration.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.ecc_agent_mapper")

# --------------------------------------------------------------------------- #
# Agent Tier Mapping
# --------------------------------------------------------------------------- #

# Mapping of ECC agent IDs to SWARM tiers
ECC_TO_SWARM_TIER = {
    # Core Tier (orchestration, planning)
    "planner": "core",
    "orchestrator": "core",
    "loop-operator": "core",
    "harness-optimizer": "core",
    
    # Analysis Tier (research, review, analysis)
    "code-reviewer": "analysis",
    "security-reviewer": "analysis",
    "spec-miner": "analysis",
    "research-ops": "analysis",
    "database-reviewer": "analysis",
    "mle-reviewer": "analysis",
    "agent-eval": "analysis",
    "architecture-decision-records": "analysis",
    
    # Creative Tier (implementation, generation)
    "tdd-guide": "creative",
    "architect": "creative",
    "backend-patterns": "creative",
    "frontend-patterns": "creative",
    "django-patterns": "creative",
    "springboot-patterns": "creative",
    "pytorch-patterns": "creative",
    "mle-workflow": "creative",
    "agentic-engineering": "creative",
    "agent-architecture-audit": "creative",
    
    # Support Tier (build, fix, docs, testing)
    "build-error-resolver": "support",
    "e2e-runner": "support",
    "refactor-cleaner": "support",
    "doc-updater": "support",
    "django-build-resolver": "support",
    "go-build-resolver": "support",
    "java-build-resolver": "support",
    "kotlin-build-resolver": "support",
    "pytorch-build-resolver": "support",
    "cpp-build-resolver": "support",
    "rust-build-resolver": "support",
    "verification-loop": "support",
    "eval-harness": "support",
    "benchmark": "support",
    "cost-tracking": "support",
    
    # Security Tier (dedicated security)
    "security-scan": "security",
    "security-bounty-hunter": "security",
    "defi-amm-security": "security",
    "llm-trading-agent-security": "security",
    "hipaa-compliance": "security",
    "healthcare-phi-compliance": "security",
    
    # Domain Tier (specialized domains)
    "django-reviewer": "domain",
    "django-tdd": "domain",
    "django-verification": "domain",
    "django-security": "domain",
    "django-celery": "domain",
    "go-reviewer": "domain",
    "golang-patterns": "domain",
    "golang-testing": "domain",
    "java-reviewer": "domain",
    "java-coding-standards": "domain",
    "springboot-patterns": "domain",
    "springboot-security": "domain",
    "springboot-tdd": "domain",
    "springboot-verification": "domain",
    "kotlin-reviewer": "domain",
    "kotlin-patterns": "domain",
    "kotlin-coroutines-flows": "domain",
    "kotlin-ktor-patterns": "domain",
    "kotlin-exposed-patterns": "domain",
    "kotlin-testing": "domain",
    "python-reviewer": "domain",
    "python-patterns": "domain",
    "python-testing": "domain",
    "pytorch-build-resolver": "domain",
    "typescript-reviewer": "domain",
    "react-patterns": "domain",
    "react-testing": "domain",
    "vue-patterns": "domain",
    "rust-reviewer": "domain",
    "rust-patterns": "domain",
    "rust-testing": "domain",
    "cpp-reviewer": "domain",
    "cpp-testing": "domain",
    "cpp-coding-standards": "domain",
    "fsharp-reviewer": "domain",
    "fsharp-testing": "domain",
    
    # Social Tier (communication, collaboration)
    "github-ops": "social",
    "jira-integration": "social",
    "customer-billing-ops": "social",
    "project-flow-ops": "social",
    "google-workspace-ops": "social",
    "connections-optimizer": "social",
    "social-graph-ranker": "social",
    "team-agent-orchestration": "social",
    "team-builder": "social",
}

# SWARM tier descriptions
SWARM_TIER_INFO = {
    "core": {
        "name": "Core",
        "description": "Orchestration, planning, and high-level coordination",
        "max_agents": 8,
    },
    "analysis": {
        "name": "Analysis",
        "description": "Research, review, and analytical tasks",
        "max_agents": 12,
    },
    "creative": {
        "name": "Creative",
        "description": "Implementation, design, and generative work",
        "max_agents": 15,
    },
    "support": {
        "name": "Support",
        "description": "Build, test, documentation, and maintenance",
        "max_agents": 20,
    },
    "security": {
        "name": "Security",
        "description": "Security auditing and vulnerability assessment",
        "max_agents": 8,
    },
    "domain": {
        "name": "Domain",
        "description": "Language/framework specialized expertise",
        "max_agents": 25,
    },
    "social": {
        "name": "Social",
        "description": "External integration, collaboration, operations",
        "max_agents": 12,
    },
}

# Agent capabilities
AGENT_CAPABILITIES = {
    "planner": ["planning", "task_decomposition", "milestone_tracking"],
    "architect": ["system_design", "scalability", "tech_stack_selection"],
    "tdd-guide": ["test_driven_development", "red_green_refactor", "coverage_enforcement"],
    "code-reviewer": ["code_quality", "best_practices", "regression_detection"],
    "security-reviewer": ["vulnerability_scanning", "owasp_top10", "secret_detection"],
    "spec-miner": ["brownfield_analysis", "spec_extraction", "documentation_generation"],
    "build-error-resolver": ["build_fixing", "dependency_resolution", "compilation_errors"],
    "e2e-runner": ["playwright", "critical_flows", "browser_automation"],
    "refactor-cleaner": ["dead_code_removal", "code_simplification", "pattern_enforcement"],
    "doc-updater": ["documentation_sync", "codemap_updates", "api_docs"],
    "loop-operator": ["autonomous_loops", "stall_detection", "intervention"],
    "harness-optimizer": ["config_tuning", "reliability", "cost_optimization"],
    "research-ops": ["deep_research", "literature_review", "competitive_analysis"],
    "mle-reviewer": ["ml_pipeline_review", "model_evaluation", "serving_monitoring"],
    "github-ops": ["github_actions", "pr_management", "release_automation"],
    "jira-integration": ["issue_tracking", "sprint_planning", "workflow_automation"],
    "customer-billing-ops": ["billing_automation", "subscription_mgmt", "invoicing"],
    "project-flow-ops": ["project_management", "workflow_design", "process_optimization"],
}


# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class ECCAgent:
    """ECC agent definition with SWARM mapping."""
    id: str
    name: str
    description: str
    category: str
    when_to_use: str
    tier: str
    capabilities: List[str] = field(default_factory=list)
    installed: bool = False
    swarm_config: Optional[Dict[str, Any]] = None


# --------------------------------------------------------------------------- #
# Mapper
# --------------------------------------------------------------------------- #

class ECCAgentMapper:
    """Maps ECC agents to AEGIS SWARM tiers."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.agents_dir = self.ecc_config.agents_dir
    
    def map_all(self) -> Dict[str, Any]:
        """Map all available ECC agents to SWARM tiers."""
        results = {"mapped": [], "errors": []}
        
        for agent_id, tier in ECC_TO_SWARM_TIER.items():
            try:
                result = self.map_agent(agent_id)
                if result.get("success"):
                    results["mapped"].append(result)
            except Exception as e:
                results["errors"].append({"agent_id": agent_id, "error": str(e)})
        
        return results
    
    def map_agent(self, agent_id: str) -> Dict[str, Any]:
        """Map a single ECC agent to SWARM."""
        # Check if already mapped
        if agent_id in self.ecc_config.installed_agents:
            return {
                "success": True,
                "agent_id": agent_id,
                "tier": self.ecc_config.installed_agents[agent_id].get("tier"),
                "already_mapped": True,
            }
        
        # Load agent definition
        agent_file = self.agents_dir / f"{agent_id}.md"
        if not agent_file.exists():
            # Try with underscore
            agent_file = self.agents_dir / f"{agent_id.replace('-', '_')}.md"
            if not agent_file.exists():
                return {"success": False, "error": f"Agent file not found: {agent_id}"}
        
        try:
            content = agent_file.read_text(encoding="utf-8")
            frontmatter = self._extract_frontmatter(content)
            
            tier = ECC_TO_SWARM_TIER.get(agent_id, "domain")
            capabilities = AGENT_CAPABILITIES.get(agent_id, [])
            
            agent = ECCAgent(
                id=agent_id,
                name=frontmatter.get("name", agent_id),
                description=frontmatter.get("description", ""),
                category=frontmatter.get("category", "general"),
                when_to_use=frontmatter.get("when_to_use", ""),
                tier=tier,
                capabilities=capabilities,
                installed=True,
            )
            
            # Generate SWARM agent config
            swarm_config = self._generate_swarm_config(agent)
            agent.swarm_config = swarm_config
            
            # Register
            self.ecc_config.installed_agents[agent_id] = {
                "tier": tier,
                "name": agent.name,
                "capabilities": capabilities,
                "swarm_config": swarm_config,
            }
            
            # Save SWARM config file
            self._save_swarm_config(agent_id, swarm_config)
            
            logger.info("Mapped ECC agent '%s' to SWARM tier '%s'", agent_id, tier)
            
            return {
                "success": True,
                "agent_id": agent_id,
                "tier": tier,
                "capabilities": capabilities,
                "swarm_config": swarm_config,
            }
            
        except Exception as e:
            logger.error("Failed to map agent %s: %s", agent_id, e)
            return {"success": False, "agent_id": agent_id, "error": str(e)}
    
    def unmap_agent(self, agent_id: str) -> Dict[str, Any]:
        """Remove an ECC agent from SWARM mapping."""
        if agent_id not in self.ecc_config.installed_agents:
            return {"success": False, "error": f"Agent not mapped: {agent_id}"}
        
        # Remove config file
        config_file = self.config.base_dir / "core" / "swarm" / "agents" / f"ecc_{agent_id}.json"
        if config_file.exists():
            config_file.unlink()
        
        # Remove from registry
        del self.ecc_config.installed_agents[agent_id]
        
        return {"success": True, "agent_id": agent_id}
    
    def get_tier_summary(self) -> Dict[str, Any]:
        """Get summary of agents per tier."""
        summary = {tier: {"count": 0, "agents": []} for tier in SWARM_TIER_INFO}
        
        for agent_id, tier in ECC_TO_SWARM_TIER.items():
            info = self.ecc_config.installed_agents.get(agent_id, {})
            summary[tier]["agents"].append({
                "id": agent_id,
                "name": info.get("name", agent_id),
                "installed": agent_id in self.ecc_config.installed_agents,
            })
            summary[tier]["count"] += 1
        
        return summary
    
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
    
    def _generate_swarm_config(self, agent: ECCAgent) -> Dict[str, Any]:
        """Generate SWARM agent configuration."""
        tier_info = SWARM_TIER_INFO.get(agent.tier, {})
        
        return {
            "name": f"ecc_{agent.id}",
            "display_name": agent.name,
            "tier": agent.tier,
            "tier_name": tier_info.get("name", agent.tier.title()),
            "description": agent.description,
            "capabilities": agent.capabilities,
            "when_to_use": agent.when_to_use,
            "ecc_origin": True,
            "ecc_agent_id": agent.id,
            # SWARM runtime config
            "max_concurrent": 3,
            "timeout_seconds": 300,
            "retry_attempts": 2,
            "tools": ["*"],  # All tools available
        }
    
    def _save_swarm_config(self, agent_id: str, swarm_config: Dict[str, Any]):
        """Save SWARM agent config to core/swarm/agents/."""
        swarm_dir = self.config.base_dir / "core" / "swarm" / "agents"
        swarm_dir.mkdir(parents=True, exist_ok=True)
        
        config_file = swarm_dir / f"ecc_{agent_id}.json"
        import json
        config_file.write_text(json.dumps(swarm_config, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #

def create_agent_mapper(bridge) -> ECCAgentMapper:
    """Factory for ECC agent mapper."""
    return ECCAgentMapper(bridge)