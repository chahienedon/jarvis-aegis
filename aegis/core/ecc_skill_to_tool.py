"""ECC Skill → AEGIS Tool Converter.

Converts ECC skill definitions (SKILL.md + scripts) into AEGIS tools
that can be discovered, executed, and managed by ToolsManager.
"""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.tools_mgr import ToolsManager

logger = logging.getLogger("aegis.ecc_skill_to_tool")

# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #

@dataclass
class SkillSpec:
    """Parsed skill specification."""
    id: str
    name: str
    description: str
    category: str = "workflow"
    risk_level: str = "low"
    origin: str = "ECC"
    arguments: List[Dict[str, Any]] = field(default_factory=list)
    scripts: List[Dict[str, Any]] = field(default_factory=list)
    triggers: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    source_path: str = ""
    
    def to_tool_info(self) -> Dict[str, Any]:
        """Convert to AEGIS TOOL_INFO format."""
        return {
            "name": self.id,
            "description": self.description,
            "category": self.category,
            "risk_level": self.risk_level,
            "offline_capable": True,
            "nasa_origin": False,
            "reference": f"ECC skill: {self.id}",
            "requires": self.dependencies,
            "ecc_skill": True,
            "ecc_metadata": self.metadata,
        }

# --------------------------------------------------------------------------- #
# Skill Parser
# --------------------------------------------------------------------------- #

class SkillParser:
    """Parses ECC SKILL.md files and associated scripts."""
    
    FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
    
    def parse(self, skill_dir: Path) -> Optional[SkillSpec]:
        """Parse a skill directory."""
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.exists():
            logger.warning("No SKILL.md in %s", skill_dir)
            return None
        
        try:
            content = skill_file.read_text(encoding="utf-8")
            frontmatter = self._extract_frontmatter(content)
            body = self._extract_body(content)
            
            spec = SkillSpec(
                id=skill_dir.name,
                name=frontmatter.get("name", skill_dir.name.replace("-", " ").title()),
                description=frontmatter.get("description", ""),
                category=frontmatter.get("category", "workflow"),
                risk_level=self._map_risk_level(frontmatter.get("risk_level", "low")),
                origin="ECC",
                arguments=frontmatter.get("arguments", []),
                triggers=frontmatter.get("triggers", []),
                dependencies=frontmatter.get("dependencies", []),
                metadata={
                    "argument_hint": frontmatter.get("argument-hint", ""),
                    "metadata": frontmatter.get("metadata", {}),
                    "body": body[:2000],  # Truncate for storage
                },
                source_path=str(skill_dir),
            )
            
            # Scan for scripts
            spec.scripts = self._scan_scripts(skill_dir)
            
            return spec
            
        except Exception as e:
            logger.error("Failed to parse skill %s: %s", skill_dir.name, e)
            return None
    
    def _extract_frontmatter(self, content: str) -> Dict[str, Any]:
        match = self.FRONTMATTER_RE.search(content)
        if match:
            try:
                return yaml.safe_load(match.group(1)) or {}
            except Exception:
                pass
        return {}
    
    def _extract_body(self, content: str) -> str:
        match = self.FRONTMATTER_RE.search(content)
        if match:
            return content[match.end():].strip()
        return content.strip()
    
    def _map_risk_level(self, ecc_risk: str) -> str:
        mapping = {
            "low": "low",
            "medium": "medium",
            "high": "high",
            "critical": "high",
        }
        return mapping.get(ecc_risk.lower(), "low")
    
    def _scan_scripts(self, skill_dir: Path) -> List[Dict[str, Any]]:
        scripts = []
        scripts_dir = skill_dir / "scripts"
        if not scripts_dir.exists():
            return scripts
        
        for script_file in scripts_dir.rglob("*"):
            if script_file.is_file() and not script_file.name.startswith("."):
                rel_path = script_file.relative_to(skill_dir)
                scripts.append({
                    "name": script_file.stem,
                    "path": str(rel_path),
                    "full_path": str(script_file),
                    "type": self._detect_script_type(script_file),
                })
        return scripts
    
    def _detect_script_type(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in {".py"}:
            return "python"
        elif suffix in {".sh", ".bash"}:
            return "bash"
        elif suffix in {".js", ".mjs"}:
            return "node"
        elif suffix in {".ps1"}:
            return "powershell"
        return "unknown"


# --------------------------------------------------------------------------- #
# Tool Generator
# --------------------------------------------------------------------------- #

class ToolGenerator:
    """Generates AEGIS tool Python files from skill specifications."""
    
    TEMPLATE = '''"""ECC Skill Tool: {tool_name}

Auto-generated from ECC skill: {skill_id}
Description: {description}
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.tools.{tool_name}")

TOOL_INFO: Dict[str, Any] = {tool_info}

{script_helpers}

def run(
    {arg_params}
) -> Dict[str, Any]:
    """Execute the ECC skill.
    
    Args:
        {arg_docs}
    """
    skill_root = Path(__file__).parent / "ecc_skills" / "{skill_id}"
    
    # Determine which script to run
    script = _select_script(script_hint)
    
    if not script:
        return {{"success": False, "error": "No executable script found for skill"}}
    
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
        return {{
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "return_code": result.returncode,
            "command": " ".join(cmd),
        }}
    except subprocess.TimeoutExpired:
        return {{"success": False, "error": "Skill execution timed out (300s)"}}
    except Exception as e:
        return {{"success": False, "error": str(e)}}


def _select_script(script_hint: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Select the appropriate script based on arguments."""
    scripts = {scripts_list}
    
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
    
    parser = argparse.ArgumentParser(description="{description}")
    {arg_parser_args}
    args = parser.parse_args()
    
    result = run({run_args})
    print(json.dumps(result, ensure_ascii=False, indent=2))
'''
    
    def __init__(self, tools_dir: Path, ecc_skills_dir: Path):
        self.tools_dir = tools_dir
        self.ecc_skills_dir = ecc_skills_dir
        self.tools_dir.mkdir(parents=True, exist_ok=True)
    
    def generate(self, spec: SkillSpec) -> Path:
        """Generate tool file and copy skill assets."""
        tool_name = f"ecc_{spec.id.replace('-', '_')}"
        tool_file = self.tools_dir / f"{tool_name}.py"
        
        # Copy skill directory to tools/ecc_skills/
        skill_target = self.tools_dir / "ecc_skills" / spec.id
        skill_target.parent.mkdir(parents=True, exist_ok=True)
        self._copy_skill_assets(spec.source_path, skill_target)
        
        # Render template
        content = self._render_template(spec, tool_name)
        tool_file.write_text(content, encoding="utf-8")
        
        logger.info("Generated tool: %s", tool_file)
        return tool_file
    
    def _copy_skill_assets(self, source: str, target: Path):
        """Copy skill directory to tools/ecc_skills/."""
        import shutil
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
    
    def _render_template(self, spec: SkillSpec, tool_name: str) -> str:
        # Build argument params
        arg_params = []
        arg_docs = []
        arg_parser_args = []
        run_args = []
        cmd_params = []
        
        for arg in spec.arguments:
            arg_name = arg.get("name", "param")
            arg_type = arg.get("type", "str")
            arg_required = arg.get("required", False)
            arg_default = arg.get("default", None)
            arg_desc = arg.get("description", "")
            
            # Function parameter
            if arg_required:
                arg_params.append(f"{arg_name}: {arg_type}")
            else:
                default_repr = f" = {arg_default!r}" if arg_default is not None else " = None"
                arg_params.append(f"{arg_name}: Optional[{arg_type}]{default_repr}")
            
            # Docstring
            arg_docs.append(f"        {arg_name}: {arg_desc}")
            
            # Argument parser
            parser_arg = f'parser.add_argument("--{arg_name.replace("_", "-")}"'
            if arg_required:
                parser_arg += ', required=True'
            if arg_type == "bool":
                parser_arg += ', action="store_true"'
            else:
                parser_arg += f', type={arg_type}'
            if arg_desc:
                parser_arg += f', help="{arg_desc}"'
            parser_arg += ")"
            arg_parser_args.append(parser_arg)
            
            # Run call
            run_args.append(f"{arg_name}=args.{arg_name}")
            
            # Command builder params
            cmd_params.append(arg_name)
        
        # Build script selection logic
        script_selection = ""
        if spec.scripts:
            script_selection = "script_hint: Optional[str] = None"
            cmd_params.append("script_hint")
            run_args.append("script_hint=args.script_hint")
            arg_parser_args.append('parser.add_argument("--script", dest="script_hint", help="Specific script to run")')
        
        # Script list for template - use json.dumps for proper serialization
        import json
        scripts_list = json.dumps(spec.scripts)
        
        # Command builder args
        py_args = ", ".join([f'args.{p}' for p in [a.get("name", "param") for a in spec.arguments]]) or '""'
        bash_args = " ".join([f'${{{a.get("name", "param")}}}' for a in spec.arguments]) or '""'
        node_args = py_args
        ps_args = py_args
        generic_args = py_args
        
        # Template values
        tool_info = spec.to_tool_info()
        
        return self.TEMPLATE.format(
            tool_name=tool_name,
            skill_id=spec.id,
            description=spec.description,
            tool_info=repr(tool_info),
            arg_params=",\n    ".join(arg_params) if arg_params else "",
            arg_docs="\n".join(arg_docs) if arg_docs else "        No arguments",
            arg_parser_args="\n    ".join(arg_parser_args) if arg_parser_args else "",
            run_args=",\n    ".join(run_args) if run_args else "",
            script_selection=script_selection,
            scripts_list=scripts_list,
            cmd_params=", ".join(cmd_params) if cmd_params else "",
            py_args=py_args,
            bash_args=bash_args,
            node_args=node_args,
            ps_args=ps_args,
            generic_args=generic_args,
            script_helpers=self._generate_script_helpers(spec),
        )
    
    def _generate_script_helpers(self, spec: SkillSpec) -> str:
        """Generate any helper functions for complex skills."""
        if not spec.scripts:
            return ""
        
        # Check for multi-script skills that need orchestration
        py_scripts = [s for s in spec.scripts if s["type"] == "python"]
        if len(py_scripts) > 1:
            return f'''
# Multi-script orchestration helpers
SCRIPT_REGISTRY = {{
    {", ".join(f'"{s["name"]}": {{"type": "python", "path": "{s["path"]}"}}' for s in py_scripts)}
}}
'''
        return ""


# --------------------------------------------------------------------------- #
# Main Converter
# --------------------------------------------------------------------------- #

class SkillToToolConverter:
    """Converts ECC skills to AEGIS tools."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        
        self.parser = SkillParser()
        self.generator = ToolGenerator(
            tools_dir=self.config.tools_path(),
            ecc_skills_dir=self.ecc_config.skills_dir,
        )
        self.tools_manager = ToolsManager(self.config.tools_path())
    
    def convert_and_install(self, skill_id: str, force: bool = False) -> Dict[str, Any]:
        """Convert a skill and install as AEGIS tool."""
        skill_dir = self.ecc_config.skills_dir / skill_id
        if not skill_dir.exists():
            return {"success": False, "error": f"Skill not found: {skill_id}"}
        
        # Check if already installed
        tool_name = f"ecc_{skill_id.replace('-', '_')}"
        # Check if tool file exists (tools_manager doesn't have get_tool method)
        tool_file = self.config.tools_path() / f"{tool_name}.py"
        if tool_file.exists() and not force:
            return {"success": False, "error": f"Tool already exists: {tool_name}. Use force=True to overwrite."}
        
        # Parse skill
        spec = self.parser.parse(skill_dir)
        if not spec:
            return {"success": False, "error": "Failed to parse skill"}
        
        # Generate tool
        tool_file = self.generator.generate(spec)
        
        # Re-scan tools
        self.tools_manager.scan()
        
        # Register in bridge config
        self.ecc_config.installed_skills[skill_id] = {
            "tool_name": tool_name,
            "tool_file": str(tool_file),
            "spec": {
                "id": spec.id,
                "name": spec.name,
                "description": spec.description,
                "category": spec.category,
                "risk_level": spec.risk_level,
            },
        }
        
        logger.info("Installed ECC skill '%s' as tool '%s'", skill_id, tool_name)
        return {
            "success": True,
            "skill_id": skill_id,
            "tool_name": tool_name,
            "tool_file": str(tool_file),
        }
    
    def list_available_skills(self) -> List[Dict[str, Any]]:
        """List all available ECC skills with install status."""
        skills = []
        for skill_info in self.bridge.scan_ecc_components()["skills"]:
            skill_id = skill_info["id"]
            installed = skill_id in self.ecc_config.installed_skills
            skills.append({
                **skill_info,
                "installed": installed,
                "tool_name": f"ecc_{skill_id.replace('-', '_')}" if installed else None,
            })
        return skills
    
    def install_skills_batch(self, skill_ids: List[str]) -> Dict[str, Any]:
        """Install multiple skills as tools."""
        results = {"success": [], "failed": []}
        for skill_id in skill_ids:
            try:
                result = self.convert_and_install(skill_id, force=True)
                if result.get("success"):
                    results["success"].append(result)
                else:
                    results["failed"].append({"skill_id": skill_id, "error": result.get("error")})
            except Exception as e:
                results["failed"].append({"skill_id": skill_id, "error": str(e)})
        return results
    
    def uninstall_skill(self, skill_id: str) -> Dict[str, Any]:
        """Uninstall an ECC skill tool."""
        tool_name = f"ecc_{skill_id.replace('-', '_')}"
        tool_file = self.config.tools_path() / f"{tool_name}.py"
        
        if tool_file.exists():
            tool_file.unlink()
        
        # Remove skill assets
        skill_assets = self.config.tools_path() / "ecc_skills" / skill_id
        if skill_assets.exists():
            import shutil
            shutil.rmtree(skill_assets)
        
        # Re-scan
        self.tools_manager.scan()
        
        # Remove from bridge config
        self.ecc_config.installed_skills.pop(skill_id, None)
        
        return {"success": True, "skill_id": skill_id}