# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
from tools.sys_info import get_os_info, get_cpu_info, get_memory_info, collect_metrics
from typing import Dict, Any


def list_all_skills() -> Dict[str, Any]:
    """List all system skills and information available."""
    metrics = collect_metrics()
    return metrics


if __name__ == "__main__":
    import json
    print(json.dumps(list_all_skills(), indent=2, default=str))
