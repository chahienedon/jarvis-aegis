"""NASA IKOS (Inference Kernel for Open Static Analyzers) integration.

IKOS is a sound static analysis framework based on abstract interpretation.
It can detect bugs such as:
- Buffer overflows
- Null pointer dereferences
- Division by zero
- Uninitialized variables
- Memory leaks
- Concurrency errors

IKOS uses advanced abstract domains (intervals, polyhedra, etc.) to provide
high-precision analysis with low false-positive rates.

This tool is safety-gated because static analysis may require compilation
infrastructure and can be resource-intensive.

Reference: https://github.com/NASA-SW-Systems/ikos
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_ikos")


@dataclass
class IKOSBug:
    """A bug detected by IKOS."""

    bug_type: str
    severity: str  # "error", "warning", "info"
    file_path: str
    line_number: int
    column: int = 0
    message: str = ""
    explanation: str = ""
    trace: List[str] = field(default_factory=list)


@dataclass
class IKOSReport:
    """Analysis report from IKOS."""

    source_file: str
    status: str  # "completed", "error", "timeout"
    bugs_found: int = 0
    bugs: List[IKOSBug] = field(default_factory=list)
    analysis_time: float = 0.0
    memory_used: float = 0.0
    error_message: Optional[str] = None


def check_ikos_available() -> bool:
    """Check if IKOS is available."""
    try:
        result = subprocess.run(
            ["ikos", "--version"],
            capture_output=True,
            timeout=10
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def check_compiler_available() -> bool:
    """Check if a C/C++ compiler is available."""
    for compiler in ["gcc", "clang", "cl"]:
        try:
            result = subprocess.run(
                [compiler, "--version"],
                capture_output=True,
                timeout=10
            )
            if result.returncode == 0:
                return True
        except (subprocess.TimeoutExpired, FileNotFoundError):
            continue
    return False


def analyze_file(
    file_path: str,
    analysis_level: str = "sound",
    timeout: int = 300
) -> IKOSReport:
    """Analyze a C/C++ file with IKOS.

    Args:
        file_path: Path to C/C++ source file
        analysis_level: "quick", "sound", or "deep"
        timeout: Maximum analysis time in seconds

    Returns:
        IKOSReport with analysis results
    """
    if not check_ikos_available():
        return IKOSReport(
            source_file=file_path,
            status="error",
            error_message="IKOS not installed"
        )

    if not check_compiler_available():
        return IKOSReport(
            source_file=file_path,
            status="error",
            error_message="No C/C++ compiler found"
        )

    try:
        cmd = ["ikos", file_path]
        if analysis_level == "quick":
            cmd.extend(["--analysis-domain", "intervals"])
        elif analysis_level == "deep":
            cmd.extend(["--analysis-domain", "polyhedra"])

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout
        )

        bugs = parse_ikos_output(result.stdout + result.stderr)

        return IKOSReport(
            source_file=file_path,
            status="completed",
            bugs_found=len(bugs),
            bugs=bugs
        )

    except subprocess.TimeoutExpired:
        return IKOSReport(
            source_file=file_path,
            status="timeout",
            error_message=f"Analysis timed out after {timeout}s"
        )
    except Exception as e:
        return IKOSReport(
            source_file=file_path,
            status="error",
            error_message=str(e)
        )


def parse_ikos_output(output: str) -> List[IKOSBug]:
    """Parse IKOS output to extract bugs."""
    bugs = []
    current_bug = None

    for line in output.split('\n'):
        line = line.strip()

        if 'error:' in line.lower() or 'warning:' in line.lower():
            if current_bug:
                bugs.append(current_bug)

            severity = "error" if "error:" in line.lower() else "warning"
            parts = line.split(':', 2)
            if len(parts) >= 3:
                try:
                    location = parts[0].strip()
                    file_part, line_part = location.rsplit(':', 1)
                    file_path = file_part.strip()
                    line_num = int(line_part.strip())
                except (ValueError, IndexError):
                    file_path = "unknown"
                    line_num = 0

                current_bug = IKOSBug(
                    bug_type="static_analysis",
                    severity=severity,
                    file_path=file_path,
                    line_number=line_num,
                    message=parts[-1].strip()
                )
        elif current_bug and line:
            current_bug.explanation += line + " "

    if current_bug:
        bugs.append(current_bug)

    return bugs


def analyze_code(
    code: str,
    language: str = "c",
    properties: Optional[List[str]] = None
) -> IKOSReport:
    """Analyze code snippet with IKOS.

    Args:
        code: Source code to analyze
        language: "c" or "cpp"
        properties: Optional list of properties to check

    Returns:
        IKOSReport with analysis results
    """
    suffix = ".c" if language == "c" else ".cpp"

    with tempfile.NamedTemporaryFile(
        mode='w', suffix=suffix, delete=False
    ) as f:
        f.write(code)
        src_path = f.name

    try:
        report = analyze_file(src_path)
        return report
    finally:
        try:
            os.unlink(src_path)
        except OSError:
            pass


@check_risk(RiskLevel.HIGH, "nasa_ikos")
def run_analysis(
    target: str,
    language: str = "c",
    analysis_level: str = "sound",
    timeout: int = 300
) -> Dict[str, Any]:
    """Main entry point: analyze C/C++ code with IKOS.

    Args:
        target: Path to source file or directory
        language: "c" or "cpp"
        analysis_level: "quick", "sound", or "deep"
        timeout: Maximum analysis time

    Returns:
        Dictionary with analysis results
    """
    target_path = Path(target)

    if not target_path.exists():
        return {
            "success": False,
            "error": f"Target not found: {target}"
        }

    if target_path.is_file():
        report = analyze_file(str(target_path), analysis_level, timeout)
    else:
        return {
            "success": False,
            "error": "Target must be a file"
        }

    return {
        "success": True,
        "status": report.status,
        "bugs_found": report.bugs_found,
        "bugs": [
            {
                "type": b.bug_type,
                "severity": b.severity,
                "file": b.file_path,
                "line": b.line_number,
                "message": b.message
            }
            for b in report.bugs
        ],
        "error": report.error_message
    }


TOOL_INFO = {
    "name": "nasa_ikos",
    "description": "NASA IKOS static analyzer for C/C++ code using abstract interpretation",
    "category": "verification",
    "risk_level": "high",
    "requires": ["ikos", "compiler"],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-SW-Systems/ikos"
}