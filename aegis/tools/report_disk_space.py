# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
from tools.sys_info import get_disk_info, bytes_to_human

def report_disk_space():
    """
    Report the used and free space and percent used for each disk partition.

    Returns:
        str: A human-readable string summarizing disk space usage.
    """
    disk_info = get_disk_info()
    
    result = []
    for partition in disk_info:
        total = bytes_to_human(partition['total'])
        used = bytes_to_human(partition['used'])
        free = bytes_to_human(partition['free'])
        percent_used = partition['percent']
        
        result.append(f"Partition: {partition['device']}")
        result.append(f"  Total: {total}, Used: {used}, Free: {free}")
        result.append(f"  Percent Used: {percent_used}%")
        result.append("")
    
    return "\n".join(result)

if __name__ == "__main__":
    print(report_disk_space())