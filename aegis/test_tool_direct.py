import sys
sys.path.insert(0, 'D:\\Jarvis\\aegis')

from core.config import Config
from core.tools_mgr import ToolsManager

cfg = Config.load()
tm = ToolsManager(cfg.tools_path())
tools = tm.scan()

print("ECC Tools found:")
for t in tools:
    if t.module_name.startswith('ecc_'):
        print(f"  {t.module_name}.{t.name}{t.signature}")
        print(f"    {t.docstring[:80]}...")

# Try loading one
print("\nLoading ecc_tdd_workflow...")
module = tm.load_module("ecc_tdd_workflow")
print(f"Module: {module}")
if module:
    func = tm.get_callable("ecc_tdd_workflow", "run")
    print(f"Function: {func}")
    if func:
        import inspect
        sig = inspect.signature(func)
        print(f"Signature: {sig}")
        result = func()
        print(f"Result: {result}")