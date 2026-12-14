"""Linux performance monitor for Aegis.

This module reads live system performance data on Linux hosts. It prefers the
third-party :mod:`psutil` library when it is installed, and transparently falls
back to parsing the kernel's ``/proc`` and ``/sys`` pseudo-filesystems when it is
not. Every reader degrades to a sensible default (an empty mapping, ``None`` or a
zeroed tuple) instead of raising, so the module also imports and runs on
platforms where ``/proc`` and ``/sys`` do not exist (for example when the file is
syntax-checked on Windows).

Public API:

    read_loadavg() -> Tuple[float, float, float]
    read_meminfo() -> Dict[str, int]
    read_cpu_temperature() -> Optional[float]
    snapshot() -> Dict[str, Any]
    monitor(interval: float = 2.0, count: int = 5) -> None

The ``__main__`` guard runs a short live demonstration.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("aegis.platforms.linux.sys_monitor")

# --------------------------------------------------------------------------- #
# Optional third-party dependency: psutil.
# Guarded so the module imports cleanly when psutil is absent.
# --------------------------------------------------------------------------- #
try:
    import psutil  # type: ignore

    PSUTIL_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without psutil.
    psutil = None  # type: ignore
    PSUTIL_AVAILABLE = False


# Well-known locations in the kernel pseudo-filesystems. Declared with pathlib so
# no hard-coded separators leak in; they are only *read*, never created.
_PROC_LOADAVG = Path("/proc/loadavg")
_PROC_MEMINFO = Path("/proc/meminfo")
_PROC_STAT = Path("/proc/stat")
_SYS_THERMAL = Path("/sys/class/thermal")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def bytes_to_human(num_bytes: float, *, suffix: str = "B") -> str:
    """Render a byte count as a compact human-readable string.

    Args:
        num_bytes: The number of bytes (may be negative or fractional).
        suffix: The base unit suffix to append (defaults to ``"B"``).

    Returns:
        A string such as ``"7.8 GiB"`` using binary (1024-based) units.
    """
    value = float(num_bytes)
    sign = "-" if value < 0 else ""
    value = abs(value)
    for unit in ("", "Ki", "Mi", "Gi", "Ti", "Pi", "Ei", "Zi"):
        if value < 1024.0:
            return f"{sign}{value:.1f} {unit}{suffix}"
        value /= 1024.0
    return f"{sign}{value:.1f} Yi{suffix}"


def _utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string (seconds precision)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Load average
# --------------------------------------------------------------------------- #
def read_loadavg() -> Tuple[float, float, float]:
    """Read the 1/5/15-minute system load averages.

    Prefers :func:`os.getloadavg` (available on Unix). Falls back to parsing
    ``/proc/loadavg`` directly, and finally to psutil's ``getloadavg`` shim.

    Returns:
        A ``(load1, load5, load15)`` tuple of floats. On platforms where load
        average is unavailable (e.g. Windows), ``(0.0, 0.0, 0.0)`` is returned.
    """
    getloadavg = getattr(os, "getloadavg", None)
    if callable(getloadavg):
        try:
            one, five, fifteen = getloadavg()
            return (float(one), float(five), float(fifteen))
        except (OSError, ValueError) as exc:  # pragma: no cover - rare.
            logger.debug("os.getloadavg failed: %s", exc)

    # Fall back to the kernel pseudo-file.
    try:
        if _PROC_LOADAVG.exists():
            parts = _PROC_LOADAVG.read_text(encoding="utf-8").split()
            if len(parts) >= 3:
                return (float(parts[0]), float(parts[1]), float(parts[2]))
    except (OSError, ValueError) as exc:
        logger.debug("Failed to parse %s: %s", _PROC_LOADAVG, exc)

    # Last resort: psutil provides a cross-platform emulation.
    if PSUTIL_AVAILABLE:
        try:
            one, five, fifteen = psutil.getloadavg()  # type: ignore[union-attr]
            return (float(one), float(five), float(fifteen))
        except (OSError, AttributeError, ValueError) as exc:  # pragma: no cover
            logger.debug("psutil.getloadavg failed: %s", exc)

    return (0.0, 0.0, 0.0)


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #
def read_meminfo() -> Dict[str, int]:
    """Read memory statistics as integer kibibyte (kB) values.

    Parses ``/proc/meminfo`` when present. When it is not (or is unreadable),
    synthesizes an equivalent mapping from :mod:`psutil` so callers get the same
    keys and units regardless of source.

    Returns:
        A mapping of meminfo field names to integer values in kB. Common keys
        include ``MemTotal``, ``MemFree``, ``MemAvailable``, ``Buffers``,
        ``Cached``, ``SwapTotal`` and ``SwapFree``. Returns an empty mapping if
        no source is available.
    """
    info: Dict[str, int] = {}

    # Primary source: /proc/meminfo, whose values are already in kB.
    try:
        if _PROC_MEMINFO.exists():
            for line in _PROC_MEMINFO.read_text(encoding="utf-8").splitlines():
                key, _, rest = line.partition(":")
                key = key.strip()
                rest = rest.strip()
                if not key or not rest:
                    continue
                token = rest.split()[0]
                try:
                    info[key] = int(token)
                except ValueError:
                    continue
            if info:
                return info
    except OSError as exc:
        logger.debug("Failed to read %s: %s", _PROC_MEMINFO, exc)

    # Fallback: derive kB values from psutil (which reports bytes).
    if PSUTIL_AVAILABLE:
        try:
            vm = psutil.virtual_memory()  # type: ignore[union-attr]
            sm = psutil.swap_memory()  # type: ignore[union-attr]
            info = {
                "MemTotal": int(vm.total // 1024),
                "MemFree": int(getattr(vm, "free", 0) // 1024),
                "MemAvailable": int(getattr(vm, "available", 0) // 1024),
                "Buffers": int(getattr(vm, "buffers", 0) // 1024),
                "Cached": int(getattr(vm, "cached", 0) // 1024),
                "SwapTotal": int(sm.total // 1024),
                "SwapFree": int(getattr(sm, "free", 0) // 1024),
            }
        except (OSError, AttributeError) as exc:  # pragma: no cover - rare.
            logger.debug("psutil memory read failed: %s", exc)

    return info


def _memory_summary() -> Dict[str, Any]:
    """Build a rich memory summary combining raw kB values with derived fields.

    Returns:
        A mapping with total/available/used byte counts, a used percentage, and
        human-readable renderings. Values are ``0`` / ``0.0`` when no data source
        is available.
    """
    meminfo = read_meminfo()
    total_kb = meminfo.get("MemTotal", 0)
    # Prefer MemAvailable (kernel's best estimate); fall back to MemFree.
    available_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
    used_kb = max(total_kb - available_kb, 0)

    total_b = total_kb * 1024
    available_b = available_kb * 1024
    used_b = used_kb * 1024
    percent = (used_kb / total_kb * 100.0) if total_kb > 0 else 0.0

    return {
        "total_bytes": total_b,
        "available_bytes": available_b,
        "used_bytes": used_b,
        "percent": round(percent, 1),
        "total_human": bytes_to_human(total_b),
        "available_human": bytes_to_human(available_b),
        "used_human": bytes_to_human(used_b),
        "raw_kb": meminfo,
    }


# --------------------------------------------------------------------------- #
# CPU temperature
# --------------------------------------------------------------------------- #
def read_cpu_temperature() -> Optional[float]:
    """Read the current CPU temperature in degrees Celsius.

    Prefers scanning ``/sys/class/thermal/thermal_zone*/temp`` (values reported
    in milli-degrees Celsius), preferring a zone whose ``type`` looks CPU-like.
    Falls back to :func:`psutil.sensors_temperatures`.

    Returns:
        The temperature in degrees Celsius, or ``None`` if no sensor is readable
        (which is common in VMs, containers, and on non-Linux hosts).
    """
    reading = _read_thermal_zone_temperature()
    if reading is not None:
        return reading

    if PSUTIL_AVAILABLE:
        sensors = getattr(psutil, "sensors_temperatures", None)
        if callable(sensors):
            try:
                temps = sensors()
            except (OSError, AttributeError) as exc:  # pragma: no cover
                logger.debug("psutil.sensors_temperatures failed: %s", exc)
                temps = {}
            # Prefer well-known CPU sensor chips, else take the first reading.
            preferred_order = ("coretemp", "k10temp", "cpu_thermal", "acpitz")
            for chip in preferred_order:
                for entry in temps.get(chip, []):
                    if entry.current is not None:
                        return float(entry.current)
            for entries in temps.values():
                for entry in entries:
                    if entry.current is not None:
                        return float(entry.current)

    return None


def _read_thermal_zone_temperature() -> Optional[float]:
    """Scan ``/sys/class/thermal`` for a usable temperature reading.

    Returns:
        The best-guess CPU temperature in degrees Celsius, or ``None`` when the
        thermal sysfs tree is absent or unreadable.
    """
    try:
        if not _SYS_THERMAL.exists():
            return None
        zones = sorted(_SYS_THERMAL.glob("thermal_zone*"))
    except OSError as exc:  # pragma: no cover - permission edge cases.
        logger.debug("Failed to enumerate %s: %s", _SYS_THERMAL, exc)
        return None

    fallback: Optional[float] = None
    for zone in zones:
        temp_file = zone / "temp"
        try:
            raw = temp_file.read_text(encoding="utf-8").strip()
            milli = float(raw)
        except (OSError, ValueError):
            continue
        celsius = milli / 1000.0

        zone_type = ""
        try:
            zone_type = (zone / "type").read_text(encoding="utf-8").strip().lower()
        except OSError:
            zone_type = ""

        # Prefer a zone that self-identifies as CPU/core related.
        if any(tag in zone_type for tag in ("cpu", "core", "x86_pkg", "soc")):
            return celsius
        if fallback is None:
            fallback = celsius

    return fallback


# --------------------------------------------------------------------------- #
# CPU utilisation
# --------------------------------------------------------------------------- #
def _read_proc_stat_totals() -> Optional[Tuple[int, int]]:
    """Read aggregate CPU jiffies from ``/proc/stat``.

    Returns:
        A ``(idle_all, total)`` tuple of jiffies, or ``None`` if ``/proc/stat``
        cannot be read. ``idle_all`` combines ``idle`` and ``iowait``.
    """
    try:
        if not _PROC_STAT.exists():
            return None
        first_line = _PROC_STAT.read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError) as exc:
        logger.debug("Failed to read %s: %s", _PROC_STAT, exc)
        return None

    parts = first_line.split()
    if not parts or parts[0] != "cpu":
        return None
    try:
        values = [int(v) for v in parts[1:]]
    except ValueError:
        return None
    if len(values) < 5:
        return None

    idle = values[3]
    iowait = values[4]
    idle_all = idle + iowait
    total = sum(values)
    return (idle_all, total)


def read_cpu_percent(interval: float = 0.1) -> float:
    """Measure overall CPU utilisation as a percentage.

    Prefers :func:`psutil.cpu_percent`. Falls back to sampling ``/proc/stat``
    twice, ``interval`` seconds apart, and computing the busy fraction.

    Args:
        interval: Sampling window in seconds for the fallback path and for the
            psutil blocking measurement. Must be non-negative.

    Returns:
        CPU utilisation in the range ``0.0``–``100.0``. Returns ``0.0`` when no
        source is available.
    """
    interval = max(0.0, float(interval))

    if PSUTIL_AVAILABLE:
        try:
            return float(psutil.cpu_percent(interval=interval))  # type: ignore[union-attr]
        except (OSError, ValueError) as exc:  # pragma: no cover - rare.
            logger.debug("psutil.cpu_percent failed: %s", exc)

    first = _read_proc_stat_totals()
    if first is None:
        return 0.0
    time.sleep(interval if interval > 0 else 0.1)
    second = _read_proc_stat_totals()
    if second is None:
        return 0.0

    idle_delta = second[0] - first[0]
    total_delta = second[1] - first[1]
    if total_delta <= 0:
        return 0.0
    busy_fraction = (total_delta - idle_delta) / total_delta
    return round(max(0.0, min(1.0, busy_fraction)) * 100.0, 1)


# --------------------------------------------------------------------------- #
# Top processes
# --------------------------------------------------------------------------- #
def _top_processes(limit: int = 5) -> List[Dict[str, Any]]:
    """Return the most memory-hungry processes on the system.

    Uses :mod:`psutil` when available, ranking by resident memory percentage and
    annotating CPU usage. When psutil is missing, returns an empty list rather
    than parsing ``/proc/*/stat`` by hand (kept intentionally dependency-light).

    Args:
        limit: Maximum number of processes to return.

    Returns:
        A list of ``{pid, name, cpu_percent, memory_percent}`` dicts, ordered by
        descending memory usage. Possibly empty.
    """
    if not PSUTIL_AVAILABLE:
        return []

    procs: List[Dict[str, Any]] = []
    try:
        iterator = psutil.process_iter(  # type: ignore[union-attr]
            ["pid", "name", "memory_percent", "cpu_percent"]
        )
    except (OSError, AttributeError) as exc:  # pragma: no cover - rare.
        logger.debug("psutil.process_iter failed: %s", exc)
        return []

    for proc in iterator:
        try:
            info = proc.info  # type: ignore[attr-defined]
            procs.append(
                {
                    "pid": int(info.get("pid", -1)),
                    "name": info.get("name") or "?",
                    "cpu_percent": float(info.get("cpu_percent") or 0.0),
                    "memory_percent": round(float(info.get("memory_percent") or 0.0), 2),
                }
            )
        except (psutil.Error, ValueError, TypeError):  # type: ignore[union-attr]
            continue

    procs.sort(key=lambda p: p["memory_percent"], reverse=True)
    return procs[: max(0, limit)]


# --------------------------------------------------------------------------- #
# Snapshot & monitor
# --------------------------------------------------------------------------- #
def snapshot() -> Dict[str, Any]:
    """Capture a single point-in-time performance snapshot.

    Returns:
        A mapping with the following keys:

        * ``timestamp`` — ISO-8601 UTC capture time.
        * ``load_average`` — ``{"1min", "5min", "15min"}`` floats.
        * ``memory`` — summary from :func:`_memory_summary` (bytes, percent,
          human-readable strings, and the raw kB mapping).
        * ``cpu_percent`` — overall CPU utilisation (0–100).
        * ``cpu_temperature_c`` — temperature in Celsius or ``None``.
        * ``top_processes`` — list of the heaviest processes (may be empty).
        * ``psutil_available`` — whether psutil backed the readings.

    This function never raises; individual readers degrade gracefully.
    """
    load1, load5, load15 = read_loadavg()
    return {
        "timestamp": _utc_now_iso(),
        "load_average": {"1min": load1, "5min": load5, "15min": load15},
        "memory": _memory_summary(),
        "cpu_percent": read_cpu_percent(),
        "cpu_temperature_c": read_cpu_temperature(),
        "top_processes": _top_processes(),
        "psutil_available": PSUTIL_AVAILABLE,
    }


def _format_snapshot(snap: Dict[str, Any], index: int, total: int) -> str:
    """Render a snapshot as a compact multi-line human-readable block.

    Args:
        snap: A mapping produced by :func:`snapshot`.
        index: 1-based index of this snapshot in the current run.
        total: Total number of snapshots being taken.

    Returns:
        A formatted string suitable for printing to a console.
    """
    load = snap["load_average"]
    mem = snap["memory"]
    temp = snap["cpu_temperature_c"]
    temp_str = f"{temp:.1f} C" if isinstance(temp, (int, float)) else "n/a"

    lines = [
        f"[{index}/{total}] {snap['timestamp']}",
        f"  load avg     : {load['1min']:.2f} {load['5min']:.2f} {load['15min']:.2f}",
        f"  cpu usage    : {snap['cpu_percent']:.1f}%",
        f"  cpu temp     : {temp_str}",
        f"  memory       : {mem['used_human']} / {mem['total_human']} "
        f"({mem['percent']:.1f}%)",
    ]

    top = snap.get("top_processes") or []
    if top:
        lines.append("  top processes:")
        for proc in top:
            lines.append(
                f"    - {proc['name'][:24]:<24} "
                f"pid={proc['pid']:<7} "
                f"mem={proc['memory_percent']:.1f}% "
                f"cpu={proc['cpu_percent']:.1f}%"
            )
    else:
        lines.append("  top processes: n/a (psutil not installed)")

    return "\n".join(lines)


def monitor(interval: float = 2.0, count: int = 5) -> None:
    """Print a sequence of performance snapshots to stdout.

    Takes ``count`` snapshots, pausing ``interval`` seconds between them. Output
    is human-readable; use :func:`snapshot` directly to obtain structured data.

    Args:
        interval: Seconds to sleep between snapshots. Non-negative; clamped to 0.
        count: Number of snapshots to print. Non-positive values print nothing.

    Returns:
        None.
    """
    interval = max(0.0, float(interval))
    count = int(count)
    if count <= 0:
        return

    if not PSUTIL_AVAILABLE:
        logger.info(
            "psutil is not installed; using /proc and /sys fallbacks "
            "(top-process listing unavailable)."
        )

    try:
        for i in range(1, count + 1):
            snap = snapshot()
            print(_format_snapshot(snap, i, count))
            if i < count and interval > 0:
                time.sleep(interval)
    except KeyboardInterrupt:  # pragma: no cover - interactive convenience.
        print("\nInterrupted.")


if __name__ == "__main__":  # pragma: no cover - manual/demo execution.
    # Emit a machine-readable snapshot first, then a short live monitor run.
    print(json.dumps(snapshot(), indent=2, default=str))
    print("-" * 60)
    monitor(interval=1.0, count=3)
