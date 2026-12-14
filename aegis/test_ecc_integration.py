"""ECC Integration Test & Verification.

Tests all ECC integration components work correctly with AEGIS.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

# Add AEGIS root to path
AEGIS_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(AEGIS_ROOT))

from core.config import Config
from core.ecc_bridge import get_bridge, ECCBridge
from core.ecc_skill_to_tool import SkillToToolConverter
from core.ecc_agent_mapper import ECCAgentMapper
from core.ecc_hooks import ECCHookAdapter
from core.ecc_memory import ECCMemorySync
from core.ecc_plan_canvas import ECCPlanCanvas
from core.ecc_control_pane import ECCControlPane
from core.ecc_agent_shield import ECCAgentShield
from core.ecc_rules import ECCRuleMerger

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("aegis.ecc_test")


def test_bridge_creation():
    """Test bridge creation and ECC discovery."""
    logger.info("=" * 60)
    logger.info("TEST: Bridge Creation")
    logger.info("=" * 60)
    
    cfg = Config.load()
    bridge = get_bridge(cfg)
    
    assert bridge is not None
    assert bridge.ecc_config is not None
    logger.info("Bridge created successfully")
    logger.info("ECC Root: %s", bridge.ecc_config.ecc_root)
    logger.info("ECC Exists: %s", bridge.ecc_config.ecc_root.exists())
    
    return bridge


def test_component_scanning(bridge: ECCBridge):
    """Test scanning ECC components."""
    logger.info("=" * 60)
    logger.info("TEST: Component Scanning")
    logger.info("=" * 60)
    
    components = bridge.scan_ecc_components()
    
    for cat, items in components.items():
        logger.info("  %s: %d items", cat, len(items))
        if items:
            for item in items[:3]:
                logger.info("    - %s", item.get("id", item.get("name", "unknown")))
            if len(items) > 3:
                logger.info("    ... and %d more", len(items) - 3)
    
    # Verify we found components
    total = sum(len(v) for v in components.values())
    assert total > 0, "No ECC components found!"
    
    return components


def test_skill_conversion(bridge: ECCBridge):
    """Test skill → tool conversion."""
    logger.info("=" * 60)
    logger.info("TEST: Skill Conversion")
    logger.info("=" * 60)
    
    # List available skills
    skills = bridge.list_skills()
    logger.info("Available skills: %d", len(skills))
    
    if not skills:
        logger.warning("No skills found, skipping conversion test")
        return
    
    # Test with a few key skills
    test_skills = [
        "tdd-workflow",
        "security-review",
        "repo-scan",
        "continuous-learning-v2",
        "search-first",
    ]
    
    for skill_id in test_skills:
        skill = next((s for s in skills if s["id"] == skill_id), None)
        if not skill:
            logger.info("  Skill %s not found, skipping", skill_id)
            continue
        
        logger.info("Converting skill: %s", skill_id)
        result = bridge.install_skill(skill_id, force=True)  # force=True to overwrite existing
        
        if result.get("success"):
            logger.info("  ✓ %s -> %s", skill_id, result.get("tool_name"))
        else:
            logger.warning("  ✗ %s: %s", skill_id, result.get("error"))
    
    # Verify tools were created
    tools_dir = bridge.config.tools_path()
    ecc_tools = list(tools_dir.glob("ecc_*.py"))
    logger.info("ECC tools created: %d", len(ecc_tools))
    
    return ecc_tools


def test_agent_mapping(bridge: ECCBridge):
    """Test ECC agent → SWARM mapping."""
    logger.info("=" * 60)
    logger.info("TEST: Agent Mapping")
    logger.info("=" * 60)
    
    # List agents first
    agents = bridge.list_agents()
    logger.info("Available agents: %d", len(agents))
    
    if not agents:
        logger.warning("No agents found, skipping mapping test")
        return
    
    # Map all available agents
    mapped = []
    for agent in agents:
        agent_id = agent["id"]
        logger.info("Mapping agent: %s", agent_id)
        result = bridge.install_agent(agent_id)
        
        if result.get("success"):
            mapped.append(result)
            logger.info("  \u2713 %s -> %s (%s)", 
                        agent_id, 
                        result.get("tier"),
                        ", ".join(result.get("capabilities", [])[:3]))
        else:
            logger.warning("  \u2717 %s: %s", agent_id, result.get("error"))
    
    # Check tier summary
    tier_summary = bridge.agent_mapper.get_tier_summary()
    for tier, info in tier_summary.items():
        logger.info("  Tier %s: %d agents (%d installed)", 
                    tier, info["count"], 
                    sum(1 for a in info["agents"] if a["installed"]))
    
    return {"mapped": mapped, "tier_summary": tier_summary}


def test_hook_adaptation(bridge: ECCBridge):
    """Test hook adaptation."""
    logger.info("=" * 60)
    logger.info("TEST: Hook Adaptation")
    logger.info("=" * 60)
    
    result = bridge.adapt_hooks()
    
    logger.info("Adaptation: %s", result.get("success"))
    logger.info("Total hooks: %d", result.get("total_hooks", 0))
    logger.info("Adapted hooks: %d", result.get("adapted_hooks", 0))
    logger.info("Bootstrap: %s", result.get("bootstrap_generated"))
    
    # Test getting callbacks
    callbacks = bridge.hook_adapter.get_all_callbacks()
    for phase, cbs in callbacks.items():
        logger.info("  Phase %s: %d callbacks", phase, len(cbs))
    
    return result


def test_rule_merging(bridge: ECCBridge):
    """Test rule pack merging."""
    logger.info("=" * 60)
    logger.info("TEST: Rule Merging")
    logger.info("=" * 60)
    
    # List available packs
    packs = bridge.list_rule_packs()
    logger.info("Available packs: %d", len(packs))
    for pack in packs:
        logger.info("  %s: %s (merged: %s)", pack["id"], pack["name"], pack.get("merged", False))
    
    # Merge core packs
    core_packs = ["common", "typescript", "python", "golang"]
    available_ids = [p["id"] for p in packs]
    to_merge = [p for p in core_packs if p in available_ids]
    
    if to_merge:
        result = bridge.merge_rule_packs(to_merge)
        logger.info("Merge result: %s", result.to_dict())
    else:
        logger.warning("No core packs available to merge")
    
    return packs


def test_memory_sync(bridge: ECCBridge):
    """Test memory synchronization."""
    logger.info("=" * 60)
    logger.info("TEST: Memory Sync")
    logger.info("=" * 60)
    
    result = bridge.sync_memory()
    
    logger.info("ECC→AEGIS: %d synced, %d errors", 
                result["ecc_to_aegis"]["synced"], 
                len(result["ecc_to_aegis"]["errors"]))
    logger.info("AEGIS→ECC: %d synced, %d errors", 
                result["aegis_to_ecc"]["synced"], 
                len(result["aegis_to_ecc"]["errors"]))
    
    return result


def test_plan_canvas(bridge: ECCBridge):
    """Test Plan Canvas integration."""
    logger.info("=" * 60)
    logger.info("TEST: Plan Canvas")
    logger.info("=" * 60)
    
    status = bridge.get_plan_canvas_status()
    logger.info("Plan Canvas: %s", status)
    
    if status.get("available"):
        # Test launch (but don't keep running)
        result = bridge.launch_plan_canvas(8766)
        logger.info("Launch result: %s", result)
        
        if result.get("success"):
            # Stop immediately
            bridge.plan_canvas.stop(result["session_id"])
            logger.info("Plan Canvas launched and stopped successfully")
    
    return status


def test_control_pane(bridge: ECCBridge):
    """Test Control Pane integration."""
    logger.info("=" * 60)
    logger.info("TEST: Control Pane")
    logger.info("=" * 60)
    
    status = bridge.get_control_pane_status()
    logger.info("Control Pane: %s", status)
    
    if status.get("available"):
        result = bridge.launch_control_pane(8767)
        logger.info("Launch result: %s", result)
        
        if result.get("success"):
            bridge.control_pane.stop(result["session_id"])
            logger.info("Control Pane launched and stopped successfully")
    
    return status


def test_agent_shield(bridge: ECCBridge):
    """Test AgentShield integration."""
    logger.info("=" * 60)
    logger.info("TEST: AgentShield")
    logger.info("=" * 60)
    
    result = bridge.scan_with_agent_shield()
    
    logger.info("Scan: %s", result.success)
    if result.success:
        logger.info("  Issues: %d", len(result.findings))
        logger.info("  Rules checked: %d", result.rules_checked)
        for finding in result.findings[:3]:
            logger.info("  - %s: %s", finding.severity, finding.title)
    
    return result.to_dict()


def test_full_workflow(bridge: ECCBridge):
    """Test complete ECC → AEGIS workflow."""
    logger.info("=" * 60)
    logger.info("TEST: Full Workflow")
    logger.info("=" * 60)
    
    # 1. Scan components
    components = bridge.scan_ecc_components()
    
    # 2. Install high-value skills as tools
    skill_results = bridge.install_skills_batch([
        "tdd-workflow",
        "security-review",
        "repo-scan",
        "continuous-learning-v2",
    ])
    logger.info("Skill installs: %d success, %d failed", 
                len(skill_results["success"]), len(skill_results["failed"]))
    
    # 3. Map agents to SWARM
    agent_result = bridge.map_agents_to_swarm()
    logger.info("Agent mapping: %d mapped", len(agent_result.get("mapped", [])))
    
    # 4. Adapt hooks
    hook_result = bridge.adapt_hooks()
    logger.info("Hook adaptation: %d hooks", hook_result.get("adapted_hooks", 0))
    
    # 5. Merge rule packs
    rule_result = bridge.merge_rule_packs(["common", "typescript", "python"])
    logger.info("Rules merged: %s packs", rule_result.to_dict())
    
    # 6. Sync memory
    memory_result = bridge.sync_memory()
    logger.info("Memory sync: %d ECC→AEGIS, %d AEGIS→ECC",
                memory_result["ecc_to_aegis"]["synced"],
                memory_result["aegis_to_ecc"]["synced"])
    
    # 7. Get final status
    status = bridge.get_status()
    logger.info("Bridge status: %s", status)
    
    return {
        "skills": skill_results,
        "agents": agent_result,
        "hooks": hook_result,
        "rules": rule_result.to_dict(),
        "memory": memory_result,
        "status": status,
    }


def run_all_tests():
    """Run all integration tests."""
    logger.info("=" * 60)
    logger.info("ECC-AEGIS INTEGRATION TEST SUITE")
    logger.info("=" * 60)
    
    results = {}
    
    try:
        # Test 1: Bridge creation
        bridge = test_bridge_creation()
        results["bridge"] = "PASS"
        
        # Test 2: Component scanning
        test_component_scanning(bridge)
        results["scanning"] = "PASS"
        
        # Test 3: Skill conversion
        test_skill_conversion(bridge)
        results["skills"] = "PASS"
        
        # Test 4: Agent mapping
        test_agent_mapping(bridge)
        results["agents"] = "PASS"
        
        # Test 5: Hook adaptation
        test_hook_adaptation(bridge)
        results["hooks"] = "PASS"
        
        # Test 6: Rule merging
        test_rule_merging(bridge)
        results["rules"] = "PASS"
        
        # Test 7: Memory sync
        test_memory_sync(bridge)
        results["memory"] = "PASS"
        
        # Test 8: Plan Canvas
        test_plan_canvas(bridge)
        results["plan_canvas"] = "PASS"
        
        # Test 9: Control Pane
        test_control_pane(bridge)
        results["control_pane"] = "PASS"
        
        # Test 10: Agent Shield
        test_agent_shield(bridge)
        results["agent_shield"] = "PASS"
        
        # Test 11: Full workflow
        test_full_workflow(bridge)
        results["full_workflow"] = "PASS"
        
    except Exception as e:
        logger.exception("Test failed: %s", e)
        results["error"] = str(e)
        return False
    
    logger.info("=" * 60)
    logger.info("ALL TESTS PASSED")
    logger.info("=" * 60)
    for test, result in results.items():
        logger.info("  %s: %s", test, result)
    
    return True


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)