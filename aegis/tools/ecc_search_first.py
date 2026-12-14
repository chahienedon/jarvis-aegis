"""ECC Skill Tool: ecc_search_first

Auto-generated from ECC skill: search-first
Description: Research-first approach using search tools before implementation.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.tools.ecc_search_first")

TOOL_INFO: Dict[str, Any] = {'name': 'search-first', 'description': 'Research-first approach using search tools before implementation.', 'category': 'workflow', 'risk_level': 'low', 'offline_capable': True, 'nasa_origin': False, 'reference': 'ECC skill: search-first', 'requires': [], 'ecc_skill': True, 'ecc_metadata': {'argument_hint': '', 'metadata': {}, 'body': '# Search First Skill\n\nEnsures research is done before implementation to avoid reinventing the wheel.\n\n## When to Activate\n\n- Starting new features\n- Exploring unknown domains\n- Before architectural decisions'}}



def run(
    
) -> Dict[str, Any]:
    """Execute the ECC skill.
    
    Args:
                No arguments
    """
    skill_root = Path(__file__).parent / "ecc_skills" / "search-first"
    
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
    scripts = [{"name": "search_first", "path": "scripts\\search_first.py", "full_path": "D:\\Jarvis\\ECC\\skills\\search-first\\scripts\\search_first.py", "type": "python"}]
    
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
    
    parser = argparse.ArgumentParser(description="Research-first approach using search tools before implementation.")
    parser.add_argument("--script", dest="script_hint", help="Specific script to run")
    args = parser.parse_args()
    
    result = run(script_hint=args.script_hint)
    print(json.dumps(result, ensure_ascii=False, indent=2))
