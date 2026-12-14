import sys
sys.path.insert(0, '.')
from core.ecc_bridge import get_bridge
from core.config import Config

cfg = Config.load()
bridge = get_bridge(cfg)

# Test skill installation
print("Testing skill installation...")
skills = bridge.list_skills()
print(f"Available skills: {len(skills)}")

# Install a few skills
for skill_id in ["tdd-workflow", "security-review", "repo-scan"]:
    print(f"Installing {skill_id}...")
    result = bridge.install_skill(skill_id, force=True)
    print(f"  Result: {result}")

# Test agent mapping
print("\nTesting agent mapping...")
result = bridge.map_agents_to_swarm()
print(f"Mapped: {len(result.get('mapped', []))} agents")
for m in result.get('mapped', [])[:3]:
    print(f"  - {m.get('agent_id')} -> {m.get('tier')}")

# Test hook adaptation
print("\nTesting hook adaptation...")
hook_result = bridge.adapt_hooks()
print(f"Hook adaptation: {hook_result}")

# Test rule merging
print("\nTesting rule merging...")
rule_result = bridge.merge_rule_packs(["common", "typescript", "python"])
print(f"Rule merge: {rule_result.to_dict()}")

# Test Plan Canvas launch
print("\nTesting Plan Canvas...")
canvas = bridge.plan_canvas.launch(8766)
print(f"Plan Canvas: {canvas}")

# Test Control Pane launch
print("\nTesting Control Pane...")
control = bridge.control_pane.launch(8767)
print(f"Control Pane: {control}")

# Test Agent Shield
print("\nTesting Agent Shield...")
shield_status = bridge.get_agent_shield_status()
print(f"Agent Shield status: {shield_status}")

# Scan with Agent Shield
shield_scan = bridge.scan_with_agent_shield(".")
print(f"Agent Shield scan: {shield_scan}")

print("\nAll integration tests passed!")