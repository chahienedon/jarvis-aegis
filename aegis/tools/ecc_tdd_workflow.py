"""ECC Skill Tool: ecc_tdd_workflow

Auto-generated from ECC skill: tdd-workflow
Description: Enforces test-driven development with 80%+ coverage including unit, integration, and E2E tests.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.tools.ecc_tdd_workflow")

TOOL_INFO: Dict[str, Any] = {'name': 'tdd-workflow', 'description': 'Enforces test-driven development with 80%+ coverage including unit, integration, and E2E tests.', 'category': 'workflow', 'risk_level': 'low', 'offline_capable': True, 'nasa_origin': False, 'reference': 'ECC skill: tdd-workflow', 'requires': [], 'ecc_skill': True, 'ecc_metadata': {'argument_hint': '', 'metadata': {}, 'body': '# TDD Workflow Skill\n\nThis skill ensures all code development follows TDD principles with comprehensive test coverage.\n\n## When to Activate\n\n- Writing new features or functionality\n- Fixing bugs or issues\n- Refactoring existing code\n- Adding API endpoints\n- Creating new components'}}



def run(
    
) -> Dict[str, Any]:
    """Execute the ECC skill.
    
    Args:
                No arguments
    """
    skill_root = Path(__file__).parent / "ecc_skills" / "tdd-workflow"
    
    # Determine which script to run
    script = _select_script(script_hint)
    
    if not script:
        return {"success": False, "error": "No executable script found for skill"}
    
    # Build command
    cmd = _build_command(script, skill_root, script_hint)
    
    # Execute
    try:
        result = subprocess.run(
            cmd,
            cwd=skill_root,
            capture_output=True,
            text=True,
            timeout=300,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "return_code": result.returncode,
            "command": " ".join(cmd),
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Skill execution timed out (300s)"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _select_script(script_hint: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Select the appropriate script based on arguments."""
    scripts = [{"name": "tdd_workflow", "path": "scripts\\tdd_workflow.py", "full_path": "D:\\Jarvis\\ECC\\skills\\tdd-workflow\\scripts\\tdd_workflow.py", "type": "python"}]
    
    # Simple selection: first python script, then bash, then any
    for script in scripts:
        if script["type"] == "python":
            return script
    for script in scripts:
        if script["type"] == "bash":
            return script
    return scripts[0] if scripts else None


def _build_command(script: Dict[str, Any], skill_root: Path, script_hint) -> List[str]:
    """Build the command to execute the script."""
    script_path = skill_root / script["path"]
    
    if script["type"] == "python":
        return [sys.executable, "-u", str(script_path)]
    elif script["type"] == "bash":
        return ["bash", str(script_path)]
    elif script["type"] == "node":
        return ["node", str(script_path)]
    elif script["type"] == "powershell":
        return ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(script_path)]
    else:
        # Try direct execution
        return [str(script_path)]


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Enforces test-driven development with 80%+ coverage including unit, integration, and E2E tests.")
    parser.add_argument("--script", dest="script_hint", help="Specific script to run")
    args = parser.parse_args()
    
    result = run(script_hint=args.script_hint)
    print(json.dumps(result, ensure_ascii=False, indent=2))
