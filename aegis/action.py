from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class ActionResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    success: bool
    observation: str

    def to_dict(self) -> dict:
        return {
            "command": self.command,
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "success": self.success,
            "observation": self.observation,
        }


def run_command(command: str, cwd: Optional[str | os.PathLike[str]] = None, timeout: Optional[int] = None) -> ActionResult:
    """Execute a shell command and capture stdout/stderr."""
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd) if cwd is not None else None,
            shell=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired as exc:
        return ActionResult(
            command=command,
            returncode=-1,
            stdout=str(exc.stdout or ""),
            stderr=str(exc.stderr or "") or "Command timed out",
            success=False,
            observation="Command timed out while executing.",
        )
    except OSError as exc:
        return ActionResult(
            command=command,
            returncode=-1,
            stdout="",
            stderr=str(exc),
            success=False,
            observation=f"Unable to start command: {exc}",
        )

    output = completed.stdout.strip()
    error = completed.stderr.strip()
    if completed.returncode == 0:
        observation = output or "Command completed successfully with no output."
    else:
        observation = (error or output or "Command failed without diagnostic output.").strip()

    return ActionResult(
        command=command,
        returncode=completed.returncode,
        stdout=output,
        stderr=error,
        success=completed.returncode == 0,
        observation=observation,
    )


def observe_and_correct(command: str, cwd: Optional[str | os.PathLike[str]] = None, timeout: Optional[int] = None, max_retries: int = 2) -> ActionResult:
    """Run a command and, when it fails, provide an observation that can be used for correction."""
    result = run_command(command, cwd=cwd, timeout=timeout)
    if result.success or max_retries <= 0:
        return result

    corrected = infer_correction(command, result.observation)
    if not corrected:
        return result

    retry_result = run_command(corrected, cwd=cwd, timeout=timeout)
    if retry_result.success:
        retry_result.observation = f"Initial failure: {result.observation}\nRetry success with: {corrected}"
        return retry_result

    retry_result.observation = (
        f"Initial failure: {result.observation}\nRetry also failed with: {retry_result.observation}"
    )
    return retry_result


def infer_correction(command: str, observation: str) -> Optional[str]:
    """Offer a simple correction hint based on common shell errors."""
    lower = observation.lower()
    unknown_command_patterns = (
        "not recognized",
        "command not found",
        "n'est pas reconnu",
        "n’est pas reconnu",
    )
    if any(pattern in lower for pattern in unknown_command_patterns):
        if "pwd" in command.lower():
            return "echo %CD%" if os.name == "nt" else "pwd"
        if "ls" in command.lower() and os.name == "nt":
            return "dir"
        if "pip" in lower and "python" not in command:
            return "python -m pip install -r requirements.txt"
        if "dir" in command.lower() and sys.platform.startswith("win"):
            return "where ."
    if "no such file or directory" in lower:
        parts = shlex.split(command, posix=(os.name != "nt"))
        if parts:
            target = parts[-1]
            if target.startswith("-"):
                return None
            candidate = str(Path(target).resolve())
            if os.name == "nt":
                return f"mkdir {shlex.quote(candidate)}"
            return f"mkdir -p {shlex.quote(candidate)}"
    return None
