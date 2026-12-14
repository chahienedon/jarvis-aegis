"""Built-in Aegis tool: cross-platform system information & health metrics.

This module gathers OS, CPU, memory and disk information for the local machine.
It is *offline-first* and has **no hard dependencies**: when the optional
``psutil`` package is available it is used for rich, accurate metrics; otherwise
the module transparently falls back to the Python standard library
(:mod:`platform`, :func:`os.cpu_count`, :func:`shutil.disk_usage`, ...).

The module is safe to import on any platform even when optional dependencies are
missing — every optional import is guarded and exposed via an availability flag
(:data:`PSUTIL_AVAILABLE`), and no OS-specific assumptions are made at import
time.

Public API:
    * :func:`get_os_info`
    * :func:`get_cpu_info`
    * :func:`get_memory_info`
    * :func:`get_disk_info`
    * :func:`collect_metrics`
    * :func:`bytes_to_human`
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import socket
import sys
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger("aegis.sys_info")

# --- Optional dependency: psutil -------------------------------------------
# Guard the import so the module still loads (and degrades gracefully) when the
# package is absent.
try:
    import psutil  # type: ignore

    PSUTIL_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on environment
    psutil = None  # type: ignore[assignment]
    PSUTIL_AVAILABLE = False


# --- Constants --------------------------------------------------------------
_BYTE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB")


def bytes_to_human(num_bytes: float, *, precision: int = 2) -> str:
    """Convert a byte count into a human-readable, base-1024 string.

    Args:
        num_bytes: The number of bytes. Negative values are rendered with a
            leading minus sign. Non-numeric values yield ``"0 B"``.
        precision: Number of decimal places to keep for units above bytes.

    Returns:
        A human-readable string such as ``"1.50 GB"`` or ``"512 B"``.

    Examples:
        >>> bytes_to_human(0)
        '0 B'
        >>> bytes_to_human(1536)
        '1.50 KB'
    """
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        return "0 B"

    sign = "-" if value < 0 else ""
    value = abs(value)

    unit_index = 0
    while value >= 1024.0 and unit_index < len(_BYTE_UNITS) - 1:
        value /= 1024.0
        unit_index += 1

    if unit_index == 0:
        # Whole bytes: no decimals.
        return f"{sign}{int(value)} {_BYTE_UNITS[unit_index]}"
    return f"{sign}{value:.{precision}f} {_BYTE_UNITS[unit_index]}"


def get_os_info() -> Dict[str, Any]:
    """Collect basic operating-system and Python runtime information.

    Uses only the standard library, so this function is always available and
    never raises.

    Returns:
        A dictionary with the following keys:
            * ``system``: OS name (e.g. ``"Windows"``, ``"Linux"``, ``"Darwin"``).
            * ``release``: OS release (e.g. ``"11"`` or ``"6.5.0-14-generic"``).
            * ``version``: Detailed OS version string.
            * ``machine``: Machine hardware name (e.g. ``"AMD64"``, ``"x86_64"``).
            * ``processor``: Processor identifier (may be empty on some systems).
            * ``hostname``: Network host name of the machine.
            * ``python``: Running Python version (e.g. ``"3.11.4"``).
            * ``python_implementation``: e.g. ``"CPython"``.
            * ``architecture``: Pointer size / bit-ness (e.g. ``"64bit"``).
    """
    try:
        hostname = socket.gethostname()
    except OSError as exc:  # pragma: no cover - very rare
        logger.warning("Could not resolve hostname: %s", exc)
        hostname = platform.node() or "unknown"

    try:
        architecture = platform.architecture()[0]
    except Exception as exc:  # pragma: no cover - platform quirks
        logger.debug("platform.architecture() failed: %s", exc)
        architecture = f"{sys.maxsize.bit_length() + 1}bit"

    return {
        "system": platform.system() or "unknown",
        "release": platform.release() or "unknown",
        "version": platform.version() or "unknown",
        "machine": platform.machine() or "unknown",
        "processor": platform.processor() or "",
        "hostname": hostname or "unknown",
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "architecture": architecture,
    }


def get_cpu_info() -> Dict[str, Any]:
    """Collect CPU topology, frequency and current load.

    Prefers :mod:`psutil` for physical-core count, per-CPU load and live
    frequency. When ``psutil`` is unavailable it falls back to
    :func:`os.cpu_count` (logical cores) and, where possible,
    :func:`os.getloadavg` for a coarse load estimate.

    Returns:
        A dictionary with the following keys:
            * ``logical_cores``: Number of logical CPUs, or ``None`` if unknown.
            * ``physical_cores``: Number of physical cores (``None`` without psutil).
            * ``load_percent``: Overall CPU utilisation in percent, or ``None``.
            * ``per_cpu_percent``: List of per-core utilisation percentages
              (empty without psutil).
            * ``frequency_mhz``: Current CPU frequency in MHz, or ``None``.
            * ``frequency_max_mhz``: Maximum CPU frequency in MHz, or ``None``.
            * ``load_average``: ``(1, 5, 15)``-minute load averages as a list,
              or ``None`` if the platform does not provide it.
            * ``source``: ``"psutil"`` or ``"stdlib"``.
    """
    info: Dict[str, Any] = {
        "logical_cores": os.cpu_count(),
        "physical_cores": None,
        "load_percent": None,
        "per_cpu_percent": [],
        "frequency_mhz": None,
        "frequency_max_mhz": None,
        "load_average": None,
        "source": "stdlib",
    }

    # Load average is available on POSIX regardless of psutil.
    load_avg = _get_load_average()
    if load_avg is not None:
        info["load_average"] = list(load_avg)

    if PSUTIL_AVAILABLE and psutil is not None:
        info["source"] = "psutil"
        try:
            info["logical_cores"] = psutil.cpu_count(logical=True)
            info["physical_cores"] = psutil.cpu_count(logical=False)
        except Exception as exc:  # pragma: no cover - platform quirks
            logger.debug("psutil.cpu_count failed: %s", exc)

        try:
            # A non-blocking call (interval=None) compares against the previous
            # call; a tiny blocking interval gives a meaningful instantaneous
            # reading without stalling callers noticeably.
            info["load_percent"] = psutil.cpu_percent(interval=0.1)
            info["per_cpu_percent"] = list(
                psutil.cpu_percent(interval=None, percpu=True)
            )
        except Exception as exc:  # pragma: no cover - platform quirks
            logger.debug("psutil.cpu_percent failed: %s", exc)

        try:
            freq = psutil.cpu_freq()
            if freq is not None:
                info["frequency_mhz"] = getattr(freq, "current", None)
                info["frequency_max_mhz"] = getattr(freq, "max", None) or None
        except Exception as exc:  # pragma: no cover - not all platforms expose freq
            logger.debug("psutil.cpu_freq failed: %s", exc)
    else:
        # Best-effort load percentage from the 1-minute load average.
        if load_avg is not None and info["logical_cores"]:
            try:
                info["load_percent"] = round(
                    min(100.0, (load_avg[0] / info["logical_cores"]) * 100.0), 1
                )
            except (ZeroDivisionError, TypeError):  # pragma: no cover
                info["load_percent"] = None

    return info


def _get_load_average() -> tuple[float, float, float] | None:
    """Return the (1, 5, 15) minute load averages, or ``None`` if unavailable.

    Returns:
        A 3-tuple of floats on POSIX systems that support load averages;
        ``None`` on platforms (such as most Windows builds) that do not.
    """
    getloadavg = getattr(os, "getloadavg", None)
    if getloadavg is None:
        return None
    try:
        one, five, fifteen = getloadavg()
        return (float(one), float(five), float(fifteen))
    except (OSError, ValueError):  # pragma: no cover - platform dependent
        return None


def get_memory_info() -> Dict[str, Any]:
    """Collect virtual (RAM) and swap memory statistics.

    Prefers :mod:`psutil` for full totals/available/used/percent figures. When
    ``psutil`` is unavailable, attempts a couple of standard-library fallbacks
    (``os.sysconf`` on POSIX) and otherwise reports ``None`` values while never
    raising.

    Returns:
        A dictionary with byte-valued keys plus human-readable companions:
            * ``total``/``available``/``used``/``free``: bytes, or ``None``.
            * ``percent``: percentage of RAM used, or ``None``.
            * ``total_human``/``available_human``/``used_human``: formatted
              strings via :func:`bytes_to_human`.
            * ``swap_total``/``swap_used``/``swap_free``: swap bytes, or ``None``.
            * ``swap_percent``: percentage of swap used, or ``None``.
            * ``source``: ``"psutil"`` or ``"stdlib"``.
    """
    info: Dict[str, Any] = {
        "total": None,
        "available": None,
        "used": None,
        "free": None,
        "percent": None,
        "swap_total": None,
        "swap_used": None,
        "swap_free": None,
        "swap_percent": None,
        "source": "stdlib",
    }

    if PSUTIL_AVAILABLE and psutil is not None:
        info["source"] = "psutil"
        try:
            vmem = psutil.virtual_memory()
            info["total"] = int(vmem.total)
            info["available"] = int(vmem.available)
            info["used"] = int(vmem.used)
            info["free"] = int(getattr(vmem, "free", vmem.available))
            info["percent"] = float(vmem.percent)
        except Exception as exc:  # pragma: no cover - platform quirks
            logger.debug("psutil.virtual_memory failed: %s", exc)

        try:
            swap = psutil.swap_memory()
            info["swap_total"] = int(swap.total)
            info["swap_used"] = int(swap.used)
            info["swap_free"] = int(swap.free)
            info["swap_percent"] = float(swap.percent)
        except Exception as exc:  # pragma: no cover - platform quirks
            logger.debug("psutil.swap_memory failed: %s", exc)
    else:
        total, available = _stdlib_memory_fallback()
        if total is not None:
            info["total"] = total
            info["available"] = available
            if available is not None:
                info["used"] = max(0, total - available)
                info["free"] = available
                try:
                    info["percent"] = round((info["used"] / total) * 100.0, 1)
                except ZeroDivisionError:  # pragma: no cover
                    info["percent"] = None

    # Attach human-readable companions where numbers are known.
    info["total_human"] = bytes_to_human(info["total"] or 0)
    info["available_human"] = bytes_to_human(info["available"] or 0)
    info["used_human"] = bytes_to_human(info["used"] or 0)
    return info


def _stdlib_memory_fallback() -> tuple[int | None, int | None]:
    """Best-effort RAM totals without psutil.

    Uses :func:`os.sysconf` on POSIX systems that expose the relevant keys.
    Windows and other platforms without these keys return ``(None, None)``.

    Returns:
        A ``(total_bytes, available_bytes)`` tuple; either element may be
        ``None`` when the figure cannot be determined.
    """
    sysconf = getattr(os, "sysconf", None)
    sysconf_names = getattr(os, "sysconf_names", {})
    if sysconf is None or not sysconf_names:
        return (None, None)

    try:
        page_size = None
        if "SC_PAGE_SIZE" in sysconf_names:
            page_size = sysconf("SC_PAGE_SIZE")
        elif "SC_PAGESIZE" in sysconf_names:
            page_size = sysconf("SC_PAGESIZE")

        total = None
        if page_size and "SC_PHYS_PAGES" in sysconf_names:
            phys_pages = sysconf("SC_PHYS_PAGES")
            if phys_pages and phys_pages > 0:
                total = int(page_size) * int(phys_pages)

        available = None
        if page_size and "SC_AVPHYS_PAGES" in sysconf_names:
            avail_pages = sysconf("SC_AVPHYS_PAGES")
            if avail_pages and avail_pages >= 0:
                available = int(page_size) * int(avail_pages)

        return (total, available)
    except (ValueError, OSError):  # pragma: no cover - platform dependent
        return (None, None)


def get_disk_info() -> List[Dict[str, Any]]:
    """Collect per-partition disk usage for mounted filesystems.

    Prefers :mod:`psutil` to enumerate partitions and their filesystem types.
    Without ``psutil`` it falls back to a small set of candidate mount points
    (the root ``/`` on POSIX, or each drive letter / the current drive on
    Windows) probed with :func:`shutil.disk_usage`.

    Returns:
        A list of dictionaries, one per partition, each containing:
            * ``device``: Device identifier (e.g. ``"C:\\"`` or ``"/dev/sda1"``).
            * ``mountpoint``: Where the filesystem is mounted.
            * ``fstype``: Filesystem type (empty string if unknown).
            * ``total``/``used``/``free``: capacity in bytes, or ``None``.
            * ``percent``: percentage of space used, or ``None``.
            * ``total_human``/``used_human``/``free_human``: formatted strings.
        Returns an empty list if no partition information can be obtained.
    """
    partitions: List[Dict[str, Any]] = []

    if PSUTIL_AVAILABLE and psutil is not None:
        try:
            for part in psutil.disk_partitions(all=False):
                entry: Dict[str, Any] = {
                    "device": part.device,
                    "mountpoint": part.mountpoint,
                    "fstype": part.fstype or "",
                    "total": None,
                    "used": None,
                    "free": None,
                    "percent": None,
                }
                try:
                    usage = psutil.disk_usage(part.mountpoint)
                    entry["total"] = int(usage.total)
                    entry["used"] = int(usage.used)
                    entry["free"] = int(usage.free)
                    entry["percent"] = float(usage.percent)
                except (PermissionError, OSError) as exc:
                    # E.g. an empty CD-ROM drive on Windows; skip usage but keep
                    # the partition listed.
                    logger.debug(
                        "disk_usage failed for %s: %s", part.mountpoint, exc
                    )
                _attach_disk_human(entry)
                partitions.append(entry)
        except Exception as exc:  # pragma: no cover - platform quirks
            logger.warning("psutil.disk_partitions failed: %s", exc)

    if partitions:
        return partitions

    # --- Fallback path (no psutil, or it returned nothing) -----------------
    for mount in _candidate_mount_points():
        entry = {
            "device": mount,
            "mountpoint": mount,
            "fstype": "",
            "total": None,
            "used": None,
            "free": None,
            "percent": None,
        }
        try:
            usage = shutil.disk_usage(mount)
            entry["total"] = int(usage.total)
            entry["used"] = int(usage.used)
            entry["free"] = int(usage.free)
            if usage.total > 0:
                entry["percent"] = round((usage.used / usage.total) * 100.0, 1)
        except (OSError, ValueError) as exc:
            logger.debug("shutil.disk_usage failed for %s: %s", mount, exc)
            continue
        _attach_disk_human(entry)
        partitions.append(entry)

    return partitions


def _attach_disk_human(entry: Dict[str, Any]) -> None:
    """Add ``*_human`` string companions to a disk-usage entry in place.

    Args:
        entry: A partition dictionary containing ``total``/``used``/``free``
            byte values (any of which may be ``None``).
    """
    entry["total_human"] = bytes_to_human(entry.get("total") or 0)
    entry["used_human"] = bytes_to_human(entry.get("used") or 0)
    entry["free_human"] = bytes_to_human(entry.get("free") or 0)


def _candidate_mount_points() -> List[str]:
    """Return plausible mount points to probe when psutil is unavailable.

    Returns:
        On Windows, existing drive roots (``C:\\``, ``D:\\``, ...) or, failing
        that, the current drive. On POSIX, the root filesystem ``/``. The
        current working directory's anchor is always included as a safe
        default.
    """
    candidates: List[str] = []

    if os.name == "nt":
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{letter}:\\"
            if Path(root).exists():
                candidates.append(root)
        if not candidates:
            candidates.append(str(Path(os.getcwd()).anchor or "C:\\"))
    else:
        candidates.append("/")

    # Always include the current drive/root anchor as a guaranteed probe.
    anchor = Path(os.getcwd()).anchor
    if anchor and anchor not in candidates:
        candidates.append(anchor)

    # De-duplicate while preserving order.
    seen: set[str] = set()
    unique: List[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    return unique


def collect_metrics() -> Dict[str, Any]:
    """Aggregate all system metrics into a single snapshot.

    This is the primary entry point used by the Aegis CLI (``main.py sysinfo``)
    and by other tools. It never raises: individual collectors already degrade
    gracefully, and any unexpected failure of a collector is captured and
    reported inline rather than propagated.

    Returns:
        A dictionary with the keys:
            * ``os``: result of :func:`get_os_info`.
            * ``cpu``: result of :func:`get_cpu_info`.
            * ``memory``: result of :func:`get_memory_info`.
            * ``disk``: result of :func:`get_disk_info`.
            * ``psutil_available``: whether the ``psutil`` backend was used.
    """
    metrics: Dict[str, Any] = {"psutil_available": PSUTIL_AVAILABLE}

    for key, collector in (
        ("os", get_os_info),
        ("cpu", get_cpu_info),
        ("memory", get_memory_info),
        ("disk", get_disk_info),
    ):
        try:
            metrics[key] = collector()
        except Exception as exc:  # pragma: no cover - defensive catch-all
            logger.warning("Collector %r failed: %s", key, exc)
            metrics[key] = {"error": str(exc)}

    return metrics


def main() -> None:
    """Pretty-print the full metrics snapshot as JSON to stdout."""
    metrics = collect_metrics()
    print(json.dumps(metrics, indent=2, default=str, sort_keys=False))


if __name__ == "__main__":
    main()
