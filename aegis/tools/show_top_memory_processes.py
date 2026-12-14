# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
from tools.sys_control import list_processes

def show_top_memory_processes():
    """
    Show the top 5 processes by memory usage.

    Returns:
        str: A human-readable string listing the top 5 processes by memory usage.
    """
    processes = list_processes(limit=5, sort_by='memory')
    result = "Top 5 Processes by Memory Usage:\n"
    for process in processes:
        mem = process.get('memory_mb')
        result += f"PID: {process['pid']}, Name: {process['name']}, Memory: {mem} MB\n" if mem else f"PID: {process['pid']}, Name: {process['name']}, Memory: Unknown\n"
    return result

if __name__ == "__main__":
    print(show_top_memory_processes())