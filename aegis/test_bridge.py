import sys
sys.path.insert(0, '.')
from core.ecc_bridge import get_bridge
from core.config import Config

cfg = Config.load()
bridge = get_bridge(cfg)

# Test component scanning
components = bridge.scan_ecc_components()
print('Components found:')
for k, v in components.items():
    print(f'  {k}: {len(v)} items')

# Test skill listing
skills = bridge.list_skills()
print(f'Skills available: {len(skills)}')
for s in skills[:3]:
    print(f'  - {s["id"]}: installed={s["installed"]}')

# Test agent listing
agents = bridge.list_agents()
print(f'Agents available: {len(agents)}')

# Test rule packs
packs = bridge.list_rule_packs()
print(f'Rule packs: {len(packs)}')

# Test bridge status
status = bridge.get_status()
print(f'Bridge status: {status}')

print('All tests passed!')