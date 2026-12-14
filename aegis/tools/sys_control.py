"""System & program control tool for Aegis (cross-platform, guarded).

This built-in tool gives Aegis real control over the machine: enumerate and
terminate processes, launch and stop programs, run system commands, and manage
services. It is deliberately layered on top of :mod:`core.safety`:

* **Read-only** functions (``list_processes``, ``find_processes``,
  ``process_info``, ``list_services``, ``service_status``) run freely.
* **State-changing** functions (``kill_process``, ``start_program``,
  ``run_command``, ``control_service``) are gated by a confirmation guard and
  **fail closed** when no approval is available. That means a synthesized tool
  running unattended in the executor sandbox cannot silently destroy anything —
  the action is denied unless a human (or explicit policy) approves it.

``psutil`` is used when available and the module degrades to native OS commands
(``tasklist``/``ps``, ``sc``/``systemctl``) otherwise. Every function returns a
plain ``dict``/``list`` so results are easy to print or feed back to the model.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Union

try:  # Optional but strongly recommended.
    import psutil  # type: ignore

    PSUTIL_AVAILABLE = True
except ImportError:  # pragma: no cover - environment dependent.
    psutil = None  # type: ignore
    PSUTIL_AVAILABLE = False

# Aegis safety layer. Imported lazily-safely: if the package layout is not on the
# path (e.g. the file is opened in isolation), the guarded functions raise a
# clear error instead of silently running unguarded.
try:
    from core.safety import (
        ApprovalFn,
        GuardResult,
        RiskLevel,
        confirm_action,
        confirm_command,
    )

    SAFETY_AVAILABLE = True
except Exception:  # pragma: no cover - only when core.* is not importable.
    SAFETY_AVAILABLE = False
    ApprovalFn = Any  # type: ignore

logger = logging.getLogger("aegis.sys_control")

def _protected_pids() -> set:
    """PIDs that must never be terminated (kernel/critical/self/parent).

    Computed per call so it is correct even when this module is imported inside
    an executor subprocess, where ``os.getpid()`` is the child — not the Aegis
    parent, which must also be protected.
    """
    protected = {0, os.getpid()}
    try:
        protected.add(os.getppid())
    except Exception:  # pragma: no cover - getppid not on every platform.
        pass
    protected.add(4 if os.name == "nt" else 1)  # Windows System / POSIX init
    return protected

_VALID_SERVICE_ACTIONS = {
    "status",
    "start",
    "stop",
    "restart",
    "enable",
    "disable",
}


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _require_security(security):
    """Resolve an effective SecurityConfig, loading config.yaml when omitted."""
    if not SAFETY_AVAILABLE:
        raise RuntimeError(
            "core.safety is unavailable; run system-control functions from "
            "within the Aegis package so destructive actions can be gated."
        )
    if security is not None:
        return security
    from core.config import Config

    return Config.load().security


def _governance():
    """Load the governance store, or None if unavailable (never raises)."""
    try:
        from core.config import Config
        from core.policy import GovernanceStore

        return GovernanceStore.for_base(Config.load().base_dir)
    except Exception:  # pragma: no cover - governance is optional
        return None


def _run(cmd: List[str], timeout: int = 30) -> Dict[str, Any]:
    """Run *cmd* (no shell), capturing output. Never raises for exit codes."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
    except FileNotFoundError as exc:
        return {"returncode": None, "stdout": "", "stderr": f"not found: {exc}"}
    except subprocess.TimeoutExpired:
        return {"returncode": None, "stdout": "", "stderr": "timed out"}


# --------------------------------------------------------------------------- #
# Read-only: processes
# --------------------------------------------------------------------------- #
def list_processes(limit: int = 25, sort_by: str = "memory") -> List[Dict[str, Any]]:
    """List running processes (read-only).

    Args:
        limit: Maximum number of processes to return.
        sort_by: ``"memory"`` or ``"cpu"`` — the metric to sort by, descending.

    Returns:
        A list of dicts with ``pid``, ``name``, ``username``, ``memory_mb`` and
        ``cpu_percent`` keys (fields best-effort; missing values are ``None``).
    """
    procs: List[Dict[str, Any]] = []
    if PSUTIL_AVAILABLE:
        for proc in psutil.process_iter(
            ["pid", "name", "username", "memory_info", "cpu_percent"]
        ):
            try:
                info = proc.info
                mem = info.get("memory_info")
                procs.append(
                    {
                        "pid": info.get("pid"),
                        "name": info.get("name"),
                        "username": info.get("username"),
                        "memory_mb": round(mem.rss / (1024 * 1024), 1) if mem else None,
                        "cpu_percent": info.get("cpu_percent"),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        key = "cpu_percent" if sort_by == "cpu" else "memory_mb"
        procs.sort(key=lambda p: p.get(key) or 0, reverse=True)
        return procs[: max(1, limit)]

    # Fallback: native listing.
    if os.name == "nt":
        out = _run(["tasklist", "/fo", "csv", "/nh"])
        for line in out["stdout"].splitlines():
            parts = [c.strip('"') for c in line.split('","')]
            if len(parts) >= 5:
                name, pid = parts[0].strip('"'), parts[1]
                mem = parts[4].replace(" K", "").replace(",", "").strip('"')
                procs.append(
                    {
                        "pid": int(pid) if pid.isdigit() else pid,
                        "name": name,
                        "username": None,
                        "memory_mb": round(int(mem) / 1024, 1) if mem.isdigit() else None,
                        "cpu_percent": None,
                    }
                )
    else:
        out = _run(["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%mem"])
        for line in out["stdout"].splitlines()[1:]:
            fields = line.split(None, 3)
            if len(fields) >= 4:
                procs.append(
                    {
                        "pid": int(fields[0]) if fields[0].isdigit() else fields[0],
                        "name": fields[1],
                        "username": None,
                        "memory_mb": None,
                        "cpu_percent": float(fields[2]) if fields[2] else None,
                    }
                )
    return procs[: max(1, limit)]


def find_processes(name: str) -> List[Dict[str, Any]]:
    """Return processes whose name contains *name* (case-insensitive, read-only)."""
    needle = (name or "").lower()
    return [
        p
        for p in list_processes(limit=10_000)
        if needle and needle in str(p.get("name") or "").lower()
    ]


def process_info(pid: int) -> Dict[str, Any]:
    """Return detailed information for a single PID (read-only).

    Raises:
        RuntimeError: If ``psutil`` is unavailable or the PID does not exist.
    """
    if not PSUTIL_AVAILABLE:
        raise RuntimeError("process_info requires psutil (pip install psutil).")
    try:
        proc = psutil.Process(pid)
        with proc.oneshot():
            return {
                "pid": proc.pid,
                "name": proc.name(),
                "status": proc.status(),
                "username": proc.username(),
                "cpu_percent": proc.cpu_percent(interval=0.1),
                "memory_mb": round(proc.memory_info().rss / (1024 * 1024), 1),
                "create_time": proc.create_time(),
                "cmdline": " ".join(proc.cmdline()),
            }
    except psutil.NoSuchProcess as exc:
        raise RuntimeError(f"No process with PID {pid}.") from exc
    except psutil.AccessDenied as exc:
        raise RuntimeError(f"Access denied to PID {pid}.") from exc


# --------------------------------------------------------------------------- #
# Guarded: processes & programs
# --------------------------------------------------------------------------- #
def kill_process(
    identifier: Union[int, str],
    *,
    force: bool = False,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Terminate process(es) by PID or name (DESTRUCTIVE — confirmation required).

    Args:
        identifier: A PID (``int`` or digit string) or a name substring; all
            matching processes are targeted.
        force: Send SIGKILL / hard-kill instead of a graceful terminate.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``targets``, ``killed`` (pids), ``skipped``, ``denied`` and
        ``errors``.
    """
    security = _require_security(security)

    # Resolve targets (capture names for the confirmation prompt).
    if isinstance(identifier, int) or (
        isinstance(identifier, str) and identifier.lstrip("-").isdigit()
    ):
        pid_val = int(identifier)
        pname = None
        if PSUTIL_AVAILABLE:
            try:  # resolve the name so forbid_process constraints apply to PIDs too
                pname = psutil.Process(pid_val).name()
            except Exception:
                pname = None
        matches: List[Dict[str, Any]] = [{"pid": pid_val, "name": pname}]
    else:
        matches = find_processes(str(identifier))

    protected = _protected_pids()
    targets: List[int] = []
    names: Dict[int, Any] = {}
    for match in matches:
        raw = match.get("pid")
        pid = int(raw) if isinstance(raw, int) or str(raw).lstrip("-").isdigit() else None
        # Only positive, non-protected PIDs. Rejecting pid <= 0 is essential:
        # a negative value like -1 would signal a whole POSIX process group.
        if pid is None or pid <= 0 or pid in protected:
            continue
        targets.append(pid)
        names[pid] = match.get("name")

    # Governance: never kill a process forbidden by a hard constraint.
    gov = _governance()
    constraint_skipped: List[int] = []
    if gov is not None:
        for pid in list(targets):
            if gov.check_process(str(names.get(pid) or "")):
                constraint_skipped.append(pid)
                targets.remove(pid)
        if constraint_skipped:
            logger.warning(
                "kill_process: PIDs %s blocked by forbid_process constraint(s)",
                constraint_skipped,
            )

    if not targets:
        return {
            "targets": [],
            "killed": [],
            "skipped": constraint_skipped,
            "denied": False,
            "errors": [
                "no killable process (matches were protected, invalid PID, or "
                "constraint-forbidden)"
            ],
        }

    verb = "force-kill" if force else "terminate"
    target_desc = ", ".join(
        f"{pid}" + (f" ({names[pid]})" if names.get(pid) else "") for pid in targets
    )
    decision = confirm_action(
        f"{verb} {len(targets)} process(es): {target_desc}",
        level=RiskLevel.DESTRUCTIVE,
        security=security,
        approval_fn=approval_fn,
        details=f"identifier={identifier!r} force={force}\ntargets: {target_desc}",
    )
    if not decision.allowed:
        logger.warning("kill_process denied for %s (%s)", targets, decision.reason)
        return {
            "targets": targets,
            "killed": [],
            "skipped": targets,
            "denied": True,
            "errors": [f"not approved: {decision.reason}"],
        }

    killed: List[int] = []
    errors: List[str] = []
    for pid in targets:
        try:
            if PSUTIL_AVAILABLE:
                proc = psutil.Process(pid)
                proc.kill() if force else proc.terminate()
                killed.append(pid)
            else:
                if os.name == "nt":
                    res = _run(["taskkill", "/PID", str(pid)] + (["/F"] if force else []))
                else:
                    res = _run(["kill", "-9" if force else "-15", str(pid)])
                (killed if res["returncode"] == 0 else errors).append(
                    pid if res["returncode"] == 0 else f"pid {pid}: {res['stderr']}"
                )
        except Exception as exc:  # noqa: BLE001 - report per-target failures.
            errors.append(f"pid {pid}: {exc}")
    logger.info("kill_process terminated %s (force=%s)", killed, force)
    return {
        "targets": targets,
        "killed": killed,
        "skipped": constraint_skipped,
        "denied": False,
        "errors": errors,
    }


def start_program(
    path: str,
    args: Optional[List[str]] = None,
    *,
    cwd: Optional[str] = None,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Launch a program as a detached process (ELEVATED — confirmation required).

    Args:
        path: Executable or command to launch.
        args: Optional argument list.
        cwd: Optional working directory.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``pid`` (or ``None``), ``denied`` and ``error``.
    """
    security = _require_security(security)
    argv = [path] + list(args or [])

    decision = confirm_action(
        f"launch program: {' '.join(argv)}",
        level=RiskLevel.ELEVATED,
        security=security,
        approval_fn=approval_fn,
        details=f"cwd={cwd or os.getcwd()}",
    )
    if not decision.allowed:
        return {"pid": None, "denied": True, "error": decision.reason}

    kwargs: Dict[str, Any] = {"cwd": cwd}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **kwargs)  # noqa: S603 - gated launch.
        logger.info("Launched %s (pid=%s)", argv, proc.pid)
        return {"pid": proc.pid, "denied": False, "error": None}
    except Exception as exc:  # noqa: BLE001 - surface launch failure.
        logger.error("start_program failed: %s", exc)
        return {"pid": None, "denied": False, "error": str(exc)}


def run_command(
    command: str,
    *,
    shell: bool = True,
    timeout: int = 60,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Run a system command (gated: DESTRUCTIVE if it matches a keyword, else ELEVATED).

    The command string is scanned with the configured destructive-keyword list;
    any match escalates the confirmation. Running an arbitrary command is always
    at least elevated, so a prompt is required unless policy relaxes it.

    Args:
        command: The command line to run.
        shell: Whether to run through the shell (default ``True``).
        timeout: Wall-clock timeout in seconds.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``returncode``, ``stdout``, ``stderr``, ``denied`` and
        ``matched_keywords``.
    """
    security = _require_security(security)

    # Hard constraints take precedence over any approval.
    gov = _governance()
    if gov is not None:
        hits = gov.check_text(command)
        if hits:
            from core.policy import constraint_violation_summary

            summary = constraint_violation_summary(hits)
            logger.warning("run_command blocked by constraint(s): %s", summary)
            return {
                "returncode": None,
                "stdout": "",
                "stderr": f"blocked by hard constraint(s): {summary}",
                "denied": True,
                "matched_keywords": [],
            }

    decision = confirm_command(command, security=security, approval_fn=approval_fn)
    if not decision.allowed:
        logger.warning("run_command denied: %s (%s)", command, decision.reason)
        return {
            "returncode": None,
            "stdout": "",
            "stderr": f"not approved: {decision.reason}",
            "denied": True,
            "matched_keywords": decision.matched_keywords,
        }
    try:
        proc = subprocess.run(  # noqa: S602 - gated, operator-approved command.
            command,
            shell=shell,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        logger.info("run_command exit=%s: %s", proc.returncode, command)
        return {
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
            "denied": False,
            "matched_keywords": decision.matched_keywords,
        }
    except subprocess.TimeoutExpired:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": f"timed out after {timeout}s",
            "denied": False,
            "matched_keywords": decision.matched_keywords,
        }


# --------------------------------------------------------------------------- #
# Services (Windows services / systemd units)
# --------------------------------------------------------------------------- #
def list_services(name_filter: str = "") -> List[Dict[str, Any]]:
    """List system services/units (read-only).

    Returns:
        A list of dicts with at least ``name`` and ``status`` (plus
        ``display_name`` on Windows / ``description`` on Linux where available).
    """
    needle = (name_filter or "").lower()
    results: List[Dict[str, Any]] = []

    if PSUTIL_AVAILABLE and hasattr(psutil, "win_service_iter"):
        for svc in psutil.win_service_iter():  # type: ignore[attr-defined]
            try:
                info = svc.as_dict()
                name = info.get("name", "")
                display = info.get("display_name", "") or ""
                if not needle or needle in name.lower() or needle in display.lower():
                    results.append(
                        {
                            "name": name,
                            "display_name": display,
                            "status": info.get("status"),
                            "start_type": info.get("start_type"),
                        }
                    )
            except Exception:  # pragma: no cover - per-service best effort.
                continue
        return results

    if shutil.which("systemctl"):
        out = _run(
            [
                "systemctl",
                "list-units",
                "--type=service",
                "--all",
                "--no-pager",
                "--no-legend",
            ]
        )
        for line in out["stdout"].splitlines():
            fields = line.split(None, 4)
            if len(fields) >= 4:
                name = fields[0]
                if not needle or needle in name.lower():
                    results.append(
                        {
                            "name": name,
                            "status": fields[3],
                            "description": fields[4] if len(fields) > 4 else "",
                        }
                    )
        return results

    if os.name == "nt":  # last-resort Windows fallback
        out = _run(["sc", "query", "type=", "service", "state=", "all"])
        for line in out["stdout"].splitlines():
            line = line.strip()
            if line.upper().startswith("SERVICE_NAME:"):
                name = line.split(":", 1)[1].strip()
                if not needle or needle in name.lower():
                    results.append({"name": name, "status": None})
    return results


def service_status(name: str) -> Dict[str, Any]:
    """Return a named service's status (read-only)."""
    if os.name == "nt":
        if PSUTIL_AVAILABLE and hasattr(psutil, "win_service_get"):
            try:
                svc = psutil.win_service_get(name)  # type: ignore[attr-defined]
                return svc.as_dict()
            except Exception as exc:  # pragma: no cover
                return {"name": name, "error": str(exc)}
        return {"name": name, **_run(["sc", "query", name])}
    return {"name": name, **_run(["systemctl", "status", name, "--no-pager"])}


def control_service(
    name: str,
    action: str,
    *,
    security=None,
    approval_fn: "ApprovalFn" = input,
) -> Dict[str, Any]:
    """Control a service (status is read-only; other actions are gated).

    Args:
        name: Service/unit name.
        action: One of ``status``, ``start``, ``stop``, ``restart``, ``enable``,
            ``disable``.
        security: Effective security policy (defaults to config.yaml).
        approval_fn: Confirmation callback (fails closed when unavailable).

    Returns:
        A dict with ``action``, ``returncode``, ``stdout``, ``stderr`` and
        ``denied``. ``stop``/``disable``/``restart`` are treated as DESTRUCTIVE.
    """
    action = (action or "").strip().lower()
    if action not in _VALID_SERVICE_ACTIONS:
        return {
            "action": action,
            "returncode": None,
            "stdout": "",
            "stderr": f"invalid action; expected one of {sorted(_VALID_SERVICE_ACTIONS)}",
            "denied": False,
        }

    if action == "status":
        return {"action": action, "denied": False, **service_status(name)}

    security = _require_security(security)
    level = (
        RiskLevel.DESTRUCTIVE
        if action in {"stop", "disable", "restart"}
        else RiskLevel.ELEVATED
    )
    decision = confirm_action(
        f"{action} service '{name}'",
        level=level,
        security=security,
        approval_fn=approval_fn,
        details=f"service={name} action={action}",
    )
    if not decision.allowed:
        return {
            "action": action,
            "returncode": None,
            "stdout": "",
            "stderr": f"not approved: {decision.reason}",
            "denied": True,
        }

    if os.name == "nt":
        mapping = {
            "start": ["sc", "start", name],
            "stop": ["sc", "stop", name],
            "enable": ["sc", "config", name, "start=", "auto"],
            "disable": ["sc", "config", name, "start=", "disabled"],
        }
        if action == "restart":
            _run(["sc", "stop", name])
            res = _run(["sc", "start", name])
        else:
            res = _run(mapping[action])
    else:
        res = _run(["systemctl", action, name])

    logger.info("control_service %s %s -> rc=%s", action, name, res.get("returncode"))
    return {"action": action, "denied": False, **res}


def main() -> None:
    """Print a short read-only demo (top processes + service count)."""
    print(f"psutil available: {PSUTIL_AVAILABLE}")
    print("\nTop 5 processes by memory:")
    for proc in list_processes(limit=5):
        print(f"  {proc['pid']:>7}  {proc.get('memory_mb')} MB  {proc.get('name')}")
    print(f"\nServices discovered: {len(list_services())}")


if __name__ == "__main__":
    main()
