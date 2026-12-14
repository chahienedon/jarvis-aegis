# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
import platform
from tools.check_system_health import check_system_health

def check_system():
    """
    Check the health of the system by gathering information about CPU, memory, disk usage, and network.
    
    Returns:
        dict: A dictionary containing system health information.
    """
    return check_system_health()

if __name__ == "__main__":
    system_info = check_system()
    print(system_info)