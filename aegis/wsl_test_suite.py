import asyncio
import sys
from pathlib import Path

# Add core to path
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.config import Config
from core.brain import Brain
from core.memory import Memory
from core.tools_mgr import ToolsManager
from core.executor import execute_code

async def main():
    print("=== AEGIS DRY-RUN TEST SUITE ===")
    
    print("[1] Loading configuration...")
    try:
        config = Config.load()
        print(f"    - Ollama Base URL: {config.ollama.base_url}")
        print(f"    - Auto-Approve: {config.security.auto_approve}")
        print("    OK.")
    except Exception as e:
        print(f"    FAIL: {e}")
        return

    print("\n[2] Testing Execution Gate (Benign Code)...")
    try:
        result = execute_code("print('execution_test_success')", config=config)
        print(f"    - Success flag: {result.success}")
        print(f"    - Output: {result.stdout.strip()}")
        if result.success and "execution_test_success" in result.stdout:
            print("    OK.")
        else:
            print(f"    FAIL: {result.error_text}")
    except Exception as e:
        print(f"    FAIL: {e}")

    print("\n[3] Testing LLM Provider Connection...")
    tools_mgr = ToolsManager(config.tools_path())
    memory = Memory(config.memory_path())
    brain = Brain(config, tools_mgr, memory)
    try:
        is_healthy = await brain.health_check()
        print(f"    - Connection Healthy: {is_healthy}")
        if is_healthy:
            print("    OK.")
        else:
            print(f"    WARN: Connection refused. Check if Ollama is running on host and accessible via {config.ollama.base_url}")
    except Exception as e:
        print(f"    FAIL: {e}")

    print("\n=== DRY-RUN COMPLETE ===")

if __name__ == "__main__":
    asyncio.run(main())
