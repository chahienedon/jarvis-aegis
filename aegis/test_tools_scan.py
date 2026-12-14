import sys
sys.path.insert(0, 'D:\\Jarvis\\aegis')

from core.config import Config
from core.tools_mgr import ToolsManager

cfg = Config.load()
tm = ToolsManager(cfg.tools_path())
tools = tm.scan()

print(f"Found {len(tools)} tools:")
for t in tools:
    if t.module_name.startswith('ecc_'):
        print(f"  {t.module_name}.{t.name}{t.signature}")
        print(f"    {t.docstring[:80]}...")

# Test render
print("\n--- Rendered Catalogue ---")
print(tm.render_available_functions())