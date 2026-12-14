#!/usr/bin/env python3
"""
CPU usage monitor.

Continuously records the system's CPU utilization once per second,
appending a timestamped entry to a log file. By default the monitor
runs for 10 seconds to avoid indefinite execution in automated test
environments; a custom duration can be supplied via the ``--duration``
argument.

The function returns the absolute path to the generated log file.
"""

import argparse
import datetime
import pathlib
import sys
import time
from typing import Optional

import psutil


def monitor_cpu_usage(
    log_path: str = "cpu_usage.log",
    duration: Optional[int] = None,
) -> pathlib.Path:
    """Record CPU usage every second.

    Args:
        log_path: Destination file for log entries. If a relative path is
            supplied it is interpreted relative to the current working
            directory.
        duration: Total number of seconds to monitor. If ``None`` a safe
            default of 10 seconds is used to prevent endless runs in
            non‑interactive contexts.

    Returns:
        pathlib.Path: Absolute path to the created log file.

    Raises:
        ValueError: If ``duration`` is provided and is not a positive integer.
        OSError: If the log file cannot be opened for writing.
    """
    # Apply a sensible default when no explicit duration is given.
    if duration is None:
        duration = 10  # seconds

    if duration <= 0:
        raise ValueError("duration must be a positive integer")

    log_file = pathlib.Path(log_path).expanduser().resolve()
    log_file.parent.mkdir(parents=True, exist_ok=True)

    start_time = time.time()
    elapsed = 0

    # Open the file using a context manager to guarantee cleanup.
    with log_file.open("a", encoding="utf-8") as fh:
        while elapsed < duration:
            # psutil blocks for the interval, returning the % CPU usage.
            cpu_percent = psutil.cpu_percent(interval=1.0)

            timestamp = datetime.datetime.utcnow().isoformat() + "Z"
            line = f"{timestamp} CPU: {cpu_percent:.2f}%\n"
            fh.write(line)
            fh.flush()

            elapsed = int(time.time() - start_time)

    return log_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Monitor CPU usage and log it to a file."
    )
    parser.add_argument(
        "-d",
        "--duration",
        type=int,
        default=None,
        help=(
            "Number of seconds to monitor. If omitted a safe default of 10 seconds "
            "is used to avoid indefinite execution."
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        default="cpu_usage.log",
        help="Path to the log file (default: cpu_usage.log).",
    )
    args = parser.parse_args()

    try:
        log_path = monitor_cpu_usage(log_path=args.output, duration=args.duration)
        print(f"CPU usage has been logged to: {log_path}")
    except KeyboardInterrupt:
        # Graceful exit on user interrupt; the context manager already performed cleanup.
        print("\nMonitoring stopped by user.", file=sys.stderr)
        sys.exit(0)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise