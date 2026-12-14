# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
from tools.sys_info import get_disk_info, bytes_to_human
from typing import Dict, Any, List


def check_disk_space() -> Dict[str, Any]:
    """Check disk space on all drives and return a structured report."""
    disk_info = get_disk_info()
    result: List[Dict[str, Any]] = []
    for partition in disk_info:
        result.append({
            "device": partition.get("device", ""),
            "total": bytes_to_human(partition["total"]),
            "used": bytes_to_human(partition["used"]),
            "free": bytes_to_human(partition["free"]),
            "percent": partition.get("percent", 0),
        })
    return {"partitions": result}


if __name__ == "__main__":
    import json
    print(json.dumps(check_disk_space(), indent=2))
