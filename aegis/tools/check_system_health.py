import psutil

def check_system_health():
    """
    Check the health of the system by gathering information about CPU, memory, disk usage, and network.
    
    Returns:
        dict: A dictionary containing health metrics.
    """
    cpu_usage = psutil.cpu_percent(interval=1)
    memory_info = psutil.virtual_memory()
    disk_usage = psutil.disk_usage('/')
    net_io_counters = psutil.net_io_counters()

    return {
        'CPU Usage (%)': cpu_usage,
        'Memory Total (GB)': memory_info.total / (1024 ** 3),
        'Memory Used (GB)': memory_info.used / (1024 ** 3),
        'Disk Total (GB)': disk_usage.total / (1024 ** 3),
        'Disk Used (GB)': disk_usage.used / (1024 ** 3),
        'Bytes Sent': net_io_counters.bytes_sent,
        'Bytes Received': net_io_counters.bytes_recv
    }

if __name__ == "__main__":
    health_report = check_system_health()
    print("System Health Report:")
    for key, value in health_report.items():
        print(f"{key}: {value}")