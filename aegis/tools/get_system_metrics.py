# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
import json
from tools.sys_info import collect_metrics

def get_system_metrics():
    """Collect and return a snapshot of system metrics.

    This function uses the built‑in ``collect_metrics`` helper from the
    ``tools.sys_info`` module to gather information about the operating
    system, CPU, memory, and disk usage. The returned value is a dictionary
    that can be serialized to JSON.

    Returns:
        dict: A dictionary containing the collected system metrics.
    """
    return collect_metrics()


if __name__ == "__main__":
    metrics = get_system_metrics()
    print(json.dumps(metrics, indent=2))