"""ECC Skill Tool: ecc_continuous_learning_v2

Auto-generated from ECC skill: continuous-learning-v2
Description: Instinct-based learning with confidence scoring, import/export, and evolution.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.tools.ecc_continuous_learning_v2")

TOOL_INFO: Dict[str, Any] = {'name': 'continuous-learning-v2', 'description': 'Instinct-based learning with confidence scoring, import/export, and evolution.', 'category': 'workflow', 'risk_level': 'low', 'offline_capable': True, 'nasa_origin': False, 'reference': 'ECC skill: continuous-learning-v2', 'requires': [], 'ecc_skill': True, 'ecc_metadata': {'argument_hint': '', 'metadata': {}, 'body': '# Continuous Learning v2 Skill\n\nCaptures patterns from real sessions with confidence scoring.\n\n## When to Activate\n\n- After completing significant tasks\n- When discovering new patterns\n- For team knowledge sharing'}}



def run(
    
) -> Dict[str, Any]:
    """Execute the ECC skill.
    
    Args:
                No arguments
    """
    skill_root = Path(__file__).parent / "ecc_skills" / "continuous-learning-v2"
    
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
    scripts = [{"name": "continuous_learning_v2", "path": "scripts\\continuous_learning_v2.py", "full_path": "D:\\Jarvis\\ECC\\skills\\continuous-learning-v2\\scripts\\continuous_learning_v2.py", "type": "python"}]
    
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
    
    parser = argparse.ArgumentParser(description="Instinct-based learning with confidence scoring, import/export, and evolution.")
    parser.add_argument("--script", dest="script_hint", help="Specific script to run")
    args = parser.parse_args()
    
    result = run(script_hint=args.script_hint)
    print(json.dumps(result, ensure_ascii=False, indent=2))
