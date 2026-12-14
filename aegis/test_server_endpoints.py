import asyncio
from pathlib import Path
from core.config import Config
from server import ConsoleState

def test_endpoints():
    print("=== TESTING AEGIS CONSOLE SERVER API ===")
    config = Config.load()
    state = ConsoleState(config)
    
    print("\n[1] Testing status() endpoint...")
    status = state.status()
    print("    - Model:", status.get("model"))
    print("    - Provider:", status.get("provider"))
    print("    - Online:", status.get("online"))
    print("    - Host:", status.get("host"))
    
    print("\n[2] Testing vitals() endpoint...")
    vitals = state.vitals()
    print("    - CPU Percent:", vitals.get("cpu_percent"))
    print("    - Memory Percent:", vitals.get("mem_percent"))
    print("    - Disks Count:", len(vitals.get("disks", [])))
    
    print("\n[3] Testing tools() endpoint...")
    tools = state.tools()
    print("    - Module Count:", tools.get("module_count"))
    print("    - Synthesized Count:", tools.get("synthesized_count"))
    print("    - Learned Tools Count:", len(tools.get("learned", [])))
    
    print("\n[4] Testing config_api() endpoint...")
    cfg = state.config_api()
    print("    - Auto Approve:", cfg.get("auto_approve"))
    print("    - Require Approval:", cfg.get("require_approval"))
    print("    - Model:", cfg.get("model"))
    
    print("\n[5] Testing logs() endpoint...")
    logs = state.logs()
    print("    - Log Lines Returned:", len(logs.get("lines", [])))
    
    print("\n=== ALL SERVER ENDPOINTS TESTED SUCCESSFULLY ===")

if __name__ == "__main__":
    test_endpoints()
