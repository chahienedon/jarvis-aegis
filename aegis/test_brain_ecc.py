import sys
sys.path.insert(0, 'D:\\Jarvis\\aegis')

import asyncio
from core.config import Config
from core.brain import Brain
from core.tools_mgr import ToolsManager
from core.memory import Memory

async def test_brain_with_ecc():
    cfg = Config.load()
    tm = ToolsManager(cfg.tools_path())
    mem = Memory(cfg.memory_path())
    brain = Brain(cfg, tm, mem)
    
    # Check health
    print("Checking health...")
    healthy = await brain.health_check()
    print(f"Health check: {healthy}")
    
    if not healthy:
        print("Provider not available, skipping full test")
        return
    
    # Test a simple task that could use ECC tools
    print("\nTesting brain with ECC task...")
    result = await brain.handle_request("run the tdd workflow skill")
    print(f"Success: {result.success}")
    print(f"Output: {result.output[:500]}")
    print(f"Tool: {result.tool_module}.{result.tool_function}")
    print(f"Attempts: {result.attempts}")

asyncio.run(test_brain_with_ecc())