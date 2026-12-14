"""ECC AgentShield → AEGIS Security Integration.

Runs AgentShield's 102 security rules as a pre-execution scan
in AEGIS's executor pipeline.
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config
from core.safety import RiskLevel

logger = logging.getLogger("aegis.ecc_agent_shield")

# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class ShieldFinding:
    """Security finding from AgentShield."""
    rule_id: str
    severity: str  # critical, high, medium, low, info
    category: str  # prompts, hooks, mcp, permissions, secrets, agents
    title: str
    description: str
    file_path: Optional[str] = None
    line_number: Optional[int] = None
    remediation: Optional[str] = None


@dataclass
class ShieldScanResult:
    """Result of an AgentShield scan."""
    success: bool
    findings: List[ShieldFinding] = field(default_factory=list)
    scan_time_ms: float = 0
    files_scanned: int = 0
    rules_checked: int = 0
    error: Optional[str] = None
    
    @property
    def has_critical(self) -> bool:
        return any(f.severity == "critical" for f in self.findings)
    
    @property
    def has_high(self) -> bool:
        return any(f.severity == "high" for f in self.findings)
    
    @property
    def blocked(self) -> bool:
        """Whether execution should be blocked."""
        return self.has_critical or self.has_high
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "blocked": self.blocked,
            "findings": [
                {
                    "rule_id": f.rule_id,
                    "severity": f.severity,
                    "category": f.category,
                    "title": f.title,
                    "description": f.description,
                    "file_path": f.file_path,
                    "line_number": f.line_number,
                    "remediation": f.remediation,
                }
                for f in self.findings
            ],
            "stats": {
                "files_scanned": self.files_scanned,
                "rules_checked": self.rules_checked,
                "critical": sum(1 for f in self.findings if f.severity == "critical"),
                "high": sum(1 for f in self.findings if f.severity == "high"),
                "medium": sum(1 for f in self.findings if f.severity == "medium"),
                "low": sum(1 for f in self.findings if f.severity == "low"),
            },
            "scan_time_ms": self.scan_time_ms,
            "error": self.error,
        }


# --------------------------------------------------------------------------- #
# Scanner
# --------------------------------------------------------------------------- #

class ECCAgentShield:
    """Integrates AgentShield with AEGIS executor."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.ecc_root = self.ecc_config.ecc_root
        
        # AgentShield script (part of ECC)
        self.shield_script = self.ecc_root / "scripts" / "agent-shield.js"
        self.shield_binary = self.ecc_root / "node_modules" / ".bin" / "ecc-agentshield"
    
    def scan(self, target_path: Optional[Path] = None) -> ShieldScanResult:
        """Run AgentShield scan on target path."""
        import time
        start = time.time()
        
        target = Path(target_path) if target_path else self.config.base_dir
        
        if not target.exists():
            return ShieldScanResult(
                success=False,
                error=f"Target path does not exist: {target}",
            )
        
        # Try npx ecc-agentshield first, then direct script
        return self._run_shield(target)
    
    def scan_code(self, code: str, filename: str = "snippet.py") -> ShieldScanResult:
        """Scan a code snippet for security issues."""
        import time
        start = time.time()
        
        # Write to temp file and scan
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=Path(filename).suffix, delete=False
        ) as f:
            f.write(code)
            temp_path = Path(f.name)
        
        try:
            result = self._run_shield(temp_path)
            result.files_scanned = 1
            return result
        finally:
            temp_path.unlink(missing_ok=True)
    
    def _run_shield(self, target: Path) -> ShieldScanResult:
        """Run AgentShield and parse results."""
        import time
        start = time.time()
        
        # Check if ecc-agentshield is available
        shield_cmd = None
        
        if self.shield_binary.exists():
            shield_cmd = [str(self.shield_binary)]
        elif self.shield_script.exists():
            shield_cmd = ["node", str(self.shield_script)]
        else:
            # Try npx
            shield_cmd = ["npx", "-y", "ecc-agentshield@latest"]
        
        cmd = shield_cmd + ["scan", "--json", str(target)]
        
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(self.ecc_root),
            )
            
            scan_time = (time.time() - start) * 1000
            
            if proc.returncode not in (0, 1):  # 1 = findings found
                return ShieldScanResult(
                    success=False,
                    error=f"AgentShield failed (rc={proc.returncode}): {proc.stderr[:500]}",
                    scan_time_ms=scan_time,
                )
            
            # Parse JSON output
            try:
                data = json.loads(proc.stdout)
                findings = self._parse_findings(data)
                
                return ShieldScanResult(
                    success=True,
                    findings=findings,
                    scan_time_ms=scan_time,
                    files_scanned=data.get("filesScanned", 0),
                    rules_checked=data.get("rulesChecked", 102),
                )
            except json.JSONDecodeError:
                # Try parsing text output
                findings = self._parse_text_output(proc.stdout)
                return ShieldScanResult(
                    success=True,
                    findings=findings,
                    scan_time_ms=scan_time,
                    files_scanned=1,
                    rules_checked=102,
                )
                
        except subprocess.TimeoutExpired:
            return ShieldScanResult(
                success=False,
                error="AgentShield scan timed out (60s)",
                scan_time_ms=(time.time() - start) * 1000,
            )
        except FileNotFoundError:
            return ShieldScanResult(
                success=False,
                error="AgentShield not found. Install with: npm install -g ecc-agentshield",
                scan_time_ms=(time.time() - start) * 1000,
            )
        except Exception as e:
            return ShieldScanResult(
                success=False,
                error=f"AgentShield error: {e}",
                scan_time_ms=(time.time() - start) * 1000,
            )
    
    def _parse_findings(self, data: Dict[str, Any]) -> List[ShieldFinding]:
        """Parse JSON findings from AgentShield."""
        findings = []
        
        for finding in data.get("findings", []):
            findings.append(ShieldFinding(
                rule_id=finding.get("ruleId", "unknown"),
                severity=finding.get("severity", "medium").lower(),
                category=finding.get("category", "general"),
                title=finding.get("title", "Security Issue"),
                description=finding.get("description", ""),
                file_path=finding.get("file"),
                line_number=finding.get("line"),
                remediation=finding.get("remediation"),
            ))
        
        return findings
    
    def _parse_text_output(self, text: str) -> List[ShieldFinding]:
        """Parse text output as fallback."""
        findings = []
        
        # Simple line-by-line parsing for common patterns
        for line in text.split("\n"):
            line = line.strip()
            if not line or line.startswith("Scanning") or line.startswith("Rules"):
                continue
            
            # Try to extract severity
            severity = "medium"
            if "[CRITICAL]" in line or "CRITICAL:" in line:
                severity = "critical"
            elif "[HIGH]" in line or "HIGH:" in line:
                severity = "high"
            elif "[LOW]" in line or "LOW:" in line:
                severity = "low"
            elif "[INFO]" in line or "INFO:" in line:
                severity = "info"
            
            findings.append(ShieldFinding(
                rule_id="parsed",
                severity=severity,
                category="general",
                title="AgentShield Finding",
                description=line[:500],
            ))
        
        return findings
    
    def get_status(self) -> Dict[str, Any]:
        """Get AgentShield availability status."""
        return {
            "available": self.shield_binary.exists() or self.shield_script.exists(),
            "binary_path": str(self.shield_binary) if self.shield_binary.exists() else None,
            "script_path": str(self.shield_script) if self.shield_script.exists() else None,
            "version": self._get_version(),
        }
    
    def _get_version(self) -> Optional[str]:
        """Get AgentShield version."""
        try:
            if self.shield_binary.exists():
                result = subprocess.run(
                    [str(self.shield_binary), "--version"],
                    capture_output=True, text=True, timeout=5
                )
                return result.stdout.strip()
        except Exception:
            pass
        return None


# --------------------------------------------------------------------------- #
# Executor Integration
# --------------------------------------------------------------------------- #

def create_shield_validator(bridge) -> Callable[[str, Dict[str, Any]], Optional[str]]:
    """Create a validator function for executor integration.
    
    Returns a function that can be used as an executor callback
    to scan code before execution.
    """
    shield = ECCAgentShield(bridge)
    
    def validator(code: str, context: Dict[str, Any]) -> Optional[str]:
        """Validate code with AgentShield before execution.
        
        Returns error message if blocked, None if allowed.
        """
        # Skip for safe operations
        risk = context.get("risk_level", "safe")
        if risk == "safe":
            return None
        
        # Scan
        result = shield.scan_code(code, context.get("filename", "snippet.py"))
        
        if not result.success:
            logger.warning("AgentShield scan failed: %s", result.error)
            return None  # Fail open on scan error
        
        if result.blocked:
            critical = [f for f in result.findings if f.severity == "critical"]
            high = [f for f in result.findings if f.severity == "high"]
            
            msg = "AgentShield blocked execution:\n"
            if critical:
                msg += f"\n🔴 CRITICAL ({len(critical)}):\n"
                for f in critical[:3]:
                    msg += f"  - {f.title}: {f.description[:100]}\n"
            if high:
                msg += f"\n🟠 HIGH ({len(high)}):\n"
                for f in high[:3]:
                    msg += f"  - {f.title}: {f.description[:100]}\n"
            
            return msg
        
        return None
    
    return validator


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #

def create_agent_shield(bridge) -> ECCAgentShield:
    """Factory for ECC AgentShield."""
    return ECCAgentShield(bridge)