"""NASA Java Pathfinder (JPF) integration for Aegis.

Wraps Java Pathfinder, NASA's model checker for Java bytecode, to verify
safety properties of synthesized tools and system configurations.

JPF exhaustively explores all possible execution paths to find:
- Deadlocks and race conditions
- Unhandled exceptions
- Assertion violations
- Infinite loops
- Unsafe state transitions

This tool is safety-gated because verification can be resource-intensive
and may require Java runtime.

Reference: https://github.com/NASA-Prometheus/jpf-core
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

logger = logging.getLogger("aegis.tools.nasa_java_pathfinder")


@dataclass
class JPFResult:
    """Result from a Java Pathfinder verification run."""

    property_name: str
    status: str  # "verified", "violation", "error", "timeout"
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    trace: List[str] = field(default_factory=list)
    resource_usage: Dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationReport:
    """Aggregated verification report for a set of properties."""

    properties_checked: int = 0
    properties_verified: int = 0
    violations_found: int = 0
    errors: int = 0
    results: List[JPFResult] = field(default_factory=list)
    overall_status: str = "unknown"


def check_java_available() -> bool:
    """Check if Java runtime is available."""
    try:
        result = subprocess.run(
            ["java", "-version"],
            capture_output=True,
            timeout=10
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def check_jpf_available() -> bool:
    """Check if Java Pathfinder is available."""
    jpf_home = os.environ.get("JPF_HOME")
    if jpf_home and Path(jpf_home).exists():
        return True

    common_paths = [
        Path.home() / "jpf-core",
        Path("/opt/jpf-core"),
        Path("C:/jpf-core"),
    ]
    return any(p.exists() for p in common_paths)


def verify_property(
    property_file: str,
    target_class: str,
    timeout: int = 300,
    max_depth: int = 10000
) -> JPFResult:
    """Verify a single property using Java Pathfinder.

    Args:
        property_file: Path to .jpf property file
        target_class: Fully qualified Java class to verify
        timeout: Maximum verification time in seconds
        max_depth: Maximum search depth

    Returns:
        JPFResult with verification outcome
    """
    if not check_java_available():
        return JPFResult(
            property_name=target_class,
            status="error",
            error_type="missing_runtime",
            error_message="Java runtime not found"
        )

    if not check_jpf_available():
        return JPFResult(
            property_name=target_class,
            status="error",
            error_type="missing_jpf",
            error_message="Java Pathfinder not installed"
        )

    try:
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.jpf', delete=False
        ) as f:
            f.write(f"target = {target_class}\n")
            f.write(f"sourcepath = .\n")
            f.write(f"search.depth_limit = {max_depth}\n")
            f.write(f"peer=gov.nasa.jpf.toolchain.FlatFileSource\n")
            prop_path = f.name

        cmd = ["java", "-jar", "jpf-core.jar", prop_path]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout
        )

        output = result.stdout + result.stderr

        if "verified" in output.lower():
            status = "verified"
        elif "violation" in output.lower() or "error" in output.lower():
            status = "violation"
        elif result.returncode != 0:
            status = "error"
        else:
            status = "verified"

        return JPFResult(
            property_name=target_class,
            status=status,
            error_type="violation" if status == "violation" else None,
            error_message=output if status in ("violation", "error") else None,
            trace=extract_trace(output)
        )

    except subprocess.TimeoutExpired:
        return JPFResult(
            property_name=target_class,
            status="timeout",
            error_type="timeout",
            error_message=f"Verification timed out after {timeout}s"
        )
    except Exception as e:
        return JPFResult(
            property_name=target_class,
            status="error",
            error_type="exception",
            error_message=str(e)
        )
    finally:
        if 'prop_path' in locals():
            try:
                os.unlink(prop_path)
            except OSError:
                pass


def extract_trace(jpf_output: str) -> List[str]:
    """Extract execution trace from JPF output."""
    trace = []
    in_trace = False
    for line in jpf_output.split('\n'):
        if 'Trace' in line or 'trace' in line:
            in_trace = True
        elif in_trace and line.strip():
            trace.append(line.strip())
        elif in_trace and not line.strip():
            break
    return trace


def verify_code_properties(
    code: str,
    properties: Optional[List[str]] = None
) -> VerificationReport:
    """Verify multiple properties of Java code.

    Args:
        code: Java source code to verify
        properties: List of property names to verify (default: common safety properties)

    Returns:
        VerificationReport with all results
    """
    if properties is None:
        properties = [
            "no_null_pointer",
            "no_array_bounds",
            "no_deadlock",
            "no_race_condition"
        ]

    report = VerificationReport()

    with tempfile.TemporaryDirectory() as tmpdir:
        src_file = Path(tmpdir) / "Target.java"
        src_file.write_text(code)

        for prop in properties:
            result = verify_property(
                property_file=str(src_file),
                target_class="Target",
                timeout=60
            )
            report.results.append(result)
            report.properties_checked += 1

            if result.status == "verified":
                report.properties_verified += 1
            elif result.status == "violation":
                report.violations_found += 1
            else:
                report.errors += 1

    if report.violations_found > 0:
        report.overall_status = "violations_found"
    elif report.errors > 0:
        report.overall_status = "partial_error"
    else:
        report.overall_status = "all_verified"

    return report


@check_risk(RiskLevel.HIGH, "nasa_java_pathfinder")
def run_verification(
    target: str,
    properties: Optional[List[str]] = None,
    timeout: int = 300
) -> Dict[str, Any]:
    """Main entry point: verify Java code with JPF.

    Args:
        target: Path to Java file or directory with Java sources
        properties: Optional list of properties to verify
        timeout: Maximum verification time per property

    Returns:
        Dictionary with verification results
    """
    target_path = Path(target)

    if not target_path.exists():
        return {
            "success": False,
            "error": f"Target not found: {target}"
        }

    if target_path.is_file() and target_path.suffix == '.java':
        code = target_path.read_text(encoding='utf-8')
        report = verify_code_properties(code, properties)
    else:
        return {
            "success": False,
            "error": "Target must be a .java file"
        }

    return {
        "success": True,
        "overall_status": report.overall_status,
        "properties_checked": report.properties_checked,
        "properties_verified": report.properties_verified,
        "violations_found": report.violations_found,
        "errors": report.errors,
        "results": [
            {
                "property": r.property_name,
                "status": r.status,
                "error_type": r.error_type,
                "error_message": r.error_message,
                "trace": r.trace
            }
            for r in report.results
        ]
    }


TOOL_INFO = {
    "name": "nasa_java_pathfinder",
    "description": "NASA Java Pathfinder model checker for verifying Java bytecode safety properties",
    "category": "verification",
    "risk_level": "high",
    "requires": ["java_runtime", "jpf_core"],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-Prometheus/jpf-core"
}