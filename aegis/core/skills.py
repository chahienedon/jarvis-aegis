"""
Aegis Skills System — SKILL.md-Based Domain Capabilities
=========================================================

Inspired by OpenClaw's skills architecture, this module provides a structured way
for agents to learn and apply domain-specific capabilities. Skills are directories
containing a SKILL.md file with YAML frontmatter metadata and markdown instructions.

Architecture:
    Skills are discovered by scanning a base `skills/` directory for subdirectories
    containing SKILL.md files. Each SKILL.md defines:
      - YAML frontmatter: name, version, description, author, tools, triggers, category
      - Markdown body: detailed instructions the agent follows when the skill is active

    The SkillManager handles discovery, registration, enabling/disabling, and lookup.
    The SkillExecutor handles injecting skill context into agent tasks and auto-detecting
    relevant skills based on trigger keywords.

Usage:
    from core.skills import SkillManager, SkillExecutor, create_default_skills

    # Initialize and discover skills
    manager = SkillManager("path/to/project")
    manager.discover()

    # Enable specific skills
    manager.enable("web-research")

    # Get context for an agent task
    executor = SkillExecutor(manager)
    enriched_task = executor.wrap_with_skills("Research AI trends")
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class SkillManifest:
    """Parsed representation of a SKILL.md file.

    Attributes:
        name: Unique skill identifier (kebab-case).
        version: Semantic version string.
        description: Short human-readable description.
        author: Skill author name.
        tools: List of tool names this skill provides or uses.
        triggers: Keywords that activate this skill for auto-detection.
        category: One of 'system', 'web', 'data', 'devops'.
        instructions: The markdown body — agent instructions.
        path: Absolute path to the SKILL.md file.
        enabled: Whether this skill is currently active.
    """

    name: str
    version: str
    description: str
    author: str
    tools: List[str] = field(default_factory=list)
    triggers: List[str] = field(default_factory=list)
    category: str = "system"
    instructions: str = ""
    path: str = ""
    enabled: bool = True

    def __repr__(self) -> str:
        state = "enabled" if self.enabled else "disabled"
        return f"SkillManifest(name={self.name!r}, v={self.version}, {state})"

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("instructions", None)
        d.pop("path", None)
        return d

    def matches_trigger(self, text: str) -> bool:
        """Check if any trigger keyword appears in the given text."""
        text_lower = text.lower()
        return any(trigger.lower() in text_lower for trigger in self.triggers)


class SkillManager:
    """Discovers, manages, and queries SKILL.md-based skills.

    Scans a base directory for `skills/*/SKILL.md` files, parses them into
    SkillManifest objects, and provides lookup/enable/disable functionality.

    Args:
        base_dir: Root directory of the project containing a `skills/` folder.
    """

    SKILLS_SUBDIR = "skills"
    SKILL_FILENAME = "SKILL.md"
    STATE_FILENAME = "skills_state.json"
    STATE_DIR = "memory"

    def __init__(self, base_dir: str) -> None:
        self.base_dir = Path(base_dir)
        self.skills_dir = self.base_dir / self.SKILLS_SUBDIR
        self._skills: Dict[str, SkillManifest] = {}

    def discover(self) -> List[SkillManifest]:
        """Scan the skills directory and parse all SKILL.md files.

        Returns:
            List of newly discovered SkillManifest objects.
        """
        discovered: List[SkillManifest] = []

        if not self.skills_dir.is_dir():
            return discovered

        for entry in sorted(self.skills_dir.iterdir()):
            if not entry.is_dir():
                continue
            skill_md = entry / self.SKILL_FILENAME
            if not skill_md.is_file():
                continue
            manifest = self._parse_skill_md(skill_md)
            if manifest is not None:
                self._skills[manifest.name] = manifest
                discovered.append(manifest)

        return discovered

    def get_skill(self, name: str) -> Optional[SkillManifest]:
        """Retrieve a skill by name.

        Args:
            name: The skill identifier.

        Returns:
            The SkillManifest if found, else None.
        """
        return self._skills.get(name)

    def list_skills(self, enabled_only: bool = False) -> List[SkillManifest]:
        """List all discovered skills.

        Args:
            enabled_only: If True, return only enabled skills.

        Returns:
            List of SkillManifest objects.
        """
        skills = list(self._skills.values())
        if enabled_only:
            skills = [s for s in skills if s.enabled]
        return skills

    def enable(self, name: str) -> bool:
        """Enable a skill by name.

        Args:
            name: The skill identifier.

        Returns:
            True if the skill was found and enabled, False otherwise.
        """
        skill = self._skills.get(name)
        if skill is None:
            return False
        skill.enabled = True
        return True

    def disable(self, name: str) -> bool:
        """Disable a skill by name.

        Args:
            name: The skill identifier.

        Returns:
            True if the skill was found and disabled, False otherwise.
        """
        skill = self._skills.get(name)
        if skill is None:
            return False
        skill.enabled = False
        return True

    def get_tools_for_skill(self, name: str) -> List[str]:
        """Get the list of tools provided by a skill.

        Args:
            name: The skill identifier.

        Returns:
            List of tool names, empty if skill not found.
        """
        skill = self._skills.get(name)
        if skill is None:
            return []
        return list(skill.tools)

    def get_skill_for_trigger(self, trigger_text: str) -> Optional[SkillManifest]:
        """Find the first enabled skill whose triggers match the given text.

        Args:
            trigger_text: Text to match triggers against.

        Returns:
            The first matching SkillManifest, or None.
        """
        for skill in self._skills.values():
            if skill.enabled and skill.matches_trigger(trigger_text):
                return skill
        return None

    def get_context(self, name: str) -> str:
        """Return the skill's markdown instructions as context for an agent.

        Args:
            name: The skill identifier.

        Returns:
            The instruction text, or an empty string if skill not found.
        """
        skill = self._skills.get(name)
        if skill is None:
            return ""
        header = f"## Skill: {skill.name} (v{skill.version})\n"
        header += f"Category: {skill.category}\n"
        header += f"Description: {skill.description}\n\n"
        return header + skill.instructions

    def get_all_tools(self) -> Dict[str, List[str]]:
        """Map each enabled skill name to its list of tools.

        Returns:
            Dictionary of skill_name -> tool_list.
        """
        result: Dict[str, List[str]] = {}
        for skill in self._skills.values():
            if skill.enabled and skill.tools:
                result[skill.name] = list(skill.tools)
        return result

    def search(self, query: str) -> List[SkillManifest]:
        """Search skills by text query across name, description, and instructions.

        Args:
            query: Search string (case-insensitive substring match).

        Returns:
            List of matching SkillManifest objects, ordered by relevance.
        """
        query_lower = query.lower()
        results: List[SkillManifest] = []

        for skill in self._skills.values():
            score = 0
            if query_lower in skill.name.lower():
                score += 3
            if query_lower in skill.description.lower():
                score += 2
            if query_lower in skill.instructions.lower():
                score += 1
            if score > 0:
                results.append(skill)

        results.sort(key=lambda s: (
            query_lower in s.name.lower(),
            query_lower in s.description.lower(),
        ), reverse=True)
        return results

    def save_state(self) -> None:
        """Persist the enabled/disabled state of all skills to disk."""
        state_dir = self.base_dir / self.STATE_DIR
        state_dir.mkdir(parents=True, exist_ok=True)
        state_path = state_dir / self.STATE_FILENAME

        state = {
            skill.name: skill.enabled
            for skill in self._skills.values()
        }
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)

    def load_state(self) -> None:
        """Load enabled/disabled state from disk if available."""
        state_path = self.base_dir / self.STATE_DIR / self.STATE_FILENAME
        if not state_path.is_file():
            return

        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)

        for name, enabled in state.items():
            if name in self._skills:
                self._skills[name].enabled = bool(enabled)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _parse_skill_md(self, filepath: Path) -> Optional[SkillManifest]:
        """Parse a SKILL.md file into a SkillManifest.

        Handles YAML frontmatter delimited by `---` and the markdown body.
        Returns None if parsing fails.
        """
        try:
            text = filepath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

        frontmatter, body = self._split_frontmatter(text)
        if frontmatter is None:
            return None

        meta = self._parse_yaml_simple(frontmatter)
        if meta is None:
            return None

        name = meta.get("name", filepath.parent.name)
        version = meta.get("version", "0.0.0")
        description = meta.get("description", "")
        author = meta.get("author", "Unknown")
        category = meta.get("category", "system")
        tools = self._parse_list_field(meta.get("tools", ""))
        triggers = self._parse_list_field(meta.get("triggers", ""))

        return SkillManifest(
            name=str(name),
            version=str(version),
            description=str(description),
            author=str(author),
            tools=tools,
            triggers=triggers,
            category=str(category),
            instructions=body.strip(),
            path=str(filepath),
            enabled=True,
        )

    @staticmethod
    def _split_frontmatter(text: str) -> tuple[Optional[str], str]:
        """Split YAML frontmatter from markdown body.

        Returns:
            Tuple of (frontmatter_string, body_string).
            frontmatter_string is None if delimiters are not found.
        """
        lines = text.split("\n")
        if not lines or lines[0].strip() != "---":
            return None, text

        end_index = -1
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_index = i
                break

        if end_index == -1:
            return None, text

        frontmatter = "\n".join(lines[1:end_index])
        body = "\n".join(lines[end_index + 1:])
        return frontmatter, body

    @staticmethod
    def _parse_yaml_simple(yaml_text: str) -> Optional[Dict[str, str]]:
        """Minimal YAML parser for flat key-value pairs and inline lists.

        Supports:
          - key: value
          - key: [item1, item2, item3]

        Returns None on parse failure.
        """
        result: Dict[str, str] = {}
        lines = yaml_text.split("\n")

        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue

            colon_pos = line.find(":")
            if colon_pos == -1:
                continue

            key = line[:colon_pos].strip()
            value = line[colon_pos + 1:].strip()
            result[key] = value

        return result if result else None

    @staticmethod
    def _parse_list_field(value: str) -> List[str]:
        """Parse a YAML inline list like '[a, b, c]' into a Python list."""
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            if not inner:
                return []
            return [item.strip() for item in inner.split(",") if item.strip()]

        if value:
            return [value]
        return []


class SkillExecutor:
    """Injects skill context into agent tasks and auto-detects relevant skills.

    Args:
        skill_manager: A SkillManager instance with discovered skills.
    """

    def __init__(self, skill_manager: SkillManager) -> None:
        self.skill_manager = skill_manager

    def inject_skill_context(self, task: str, skills: List[str]) -> str:
        """Prepend skill instructions to a task string.

        Args:
            task: The original task/prompt.
            skills: List of skill names whose context should be injected.

        Returns:
            The enriched task with skill instructions prepended.
        """
        contexts: List[str] = []

        for name in skills:
            context = self.skill_manager.get_context(name)
            if context:
                contexts.append(context)

        if not contexts:
            return task

        prefix = "\n\n---\n\n".join(contexts)
        return f"{prefix}\n\n---\n\n# Task\n\n{task}"

    def auto_detect_skills(self, task: str) -> List[SkillManifest]:
        """Detect which skills are relevant to a task based on trigger keywords.

        Args:
            task: The task description to analyze.

        Returns:
            List of matching enabled SkillManifest objects.
        """
        matches: List[SkillManifest] = []
        seen_names: set[str] = set()

        for skill in self.skill_manager.list_skills(enabled_only=True):
            if skill.name not in seen_names and skill.matches_trigger(task):
                matches.append(skill)
                seen_names.add(skill.name)

        return matches

    def wrap_with_skills(self, task: str, auto: bool = True) -> str:
        """Auto-detect relevant skills and inject their context into the task.

        Args:
            task: The original task/prompt.
            auto: If True, auto-detect skills via triggers. If False, return task as-is.

        Returns:
            The enriched task string.
        """
        if not auto:
            return task

        detected = self.auto_detect_skills(task)
        if not detected:
            return task

        skill_names = [s.name for s in detected]
        return self.inject_skill_context(task, skill_names)


# ======================================================================
# Default Skills
# ======================================================================

DEFAULT_SKILLS: Dict[str, Dict[str, str]] = {
    "web-research": {
        "frontmatter": (
            "---\n"
            "name: web-research\n"
            "version: 1.0.0\n"
            "description: Web search, content extraction, and source analysis\n"
            "author: Aegis Team\n"
            "tools: [websearch, webfetch, scrape]\n"
            "triggers: [search, research, look up, find information, web, url, scrape, browse]\n"
            "category: web\n"
            "---"
        ),
        "body": (
            "# Web Research Skill\n"
            "\n"
            "Use this skill when the task involves finding, extracting, or analyzing information from the web.\n"
            "\n"
            "## Guidelines\n"
            "\n"
            "1. **Query Construction**: Break complex questions into multiple focused search queries. "
            "Use specific keywords rather than full sentences.\n"
            "2. **Source Evaluation**: Prioritize authoritative sources (official docs, .edu, .gov, "
            "peer-reviewed). Cross-reference claims across multiple sources.\n"
            "3. **Content Extraction**: Use webfetch to retrieve full page content when search snippets "
            "are insufficient. Summarize findings concisely.\n"
            "4. **Citation**: Always note the source URLs for any claims or data points.\n"
            "5. **Freshness**: For time-sensitive topics, prefer recent results. Check publication dates.\n"
            "\n"
            "## Workflow\n"
            "\n"
            "1. Identify the core question or information need.\n"
            "2. Execute 2-3 targeted web searches.\n"
            "3. Fetch and read the most relevant pages.\n"
            "4. Synthesize findings into a clear, cited summary.\n"
            "5. Flag any conflicting information or gaps in available data.\n"
        ),
    },
    "code-review": {
        "frontmatter": (
            "---\n"
            "name: code-review\n"
            "version: 1.0.0\n"
            "description: Code review, refactoring, and quality analysis\n"
            "author: Aegis Team\n"
            "tools: [read, edit, grep, glob, bash]\n"
            "triggers: [review, refactor, code quality, clean up, optimize, lint, fix]\n"
            "category: devops\n"
            "---"
        ),
        "body": (
            "# Code Review Skill\n"
            "\n"
            "Use this skill when reviewing, refactoring, or improving existing code.\n"
            "\n"
            "## Review Checklist\n"
            "\n"
            "1. **Correctness**: Does the code do what it claims? Are edge cases handled?\n"
            "2. **Readability**: Are names meaningful? Is logic easy to follow?\n"
            "3. **Security**: Are inputs validated? Any injection risks? Secrets exposed?\n"
            "4. **Performance**: Any unnecessary allocations, N+1 queries, or blocking I/O?\n"
            "5. **Tests**: Does the change include or require tests? Are existing tests sufficient?\n"
            "6. **Error Handling**: Are errors caught and handled appropriately?\n"
            "\n"
            "## Refactoring Guidelines\n"
            "\n"
            "- Preserve existing behavior unless explicitly asked to change it.\n"
            "- Follow the project's existing code style and conventions.\n"
            "- Break large functions into smaller, testable units.\n"
            "- Remove dead code and unused imports.\n"
            "- Use type hints where the project uses them.\n"
            "\n"
            "## Output Format\n"
            "\n"
            "For each issue found, provide:\n"
            "- File and line reference\n"
            "- Severity (critical / warning / suggestion)\n"
            "- Description of the issue\n"
            "- Recommended fix with code snippet\n"
        ),
    },
    "system-monitor": {
        "frontmatter": (
            "---\n"
            "name: system-monitor\n"
            "version: 1.0.0\n"
            "description: System monitoring, health checks, and alerting\n"
            "author: Aegis Team\n"
            "tools: [bash, read, webfetch]\n"
            "triggers: [monitor, health, status, metrics, alert, uptime, disk, memory, cpu, process]\n"
            "category: system\n"
            "---"
        ),
        "body": (
            "# System Monitor Skill\n"
            "\n"
            "Use this skill for system health checks, monitoring, diagnostics, and alerting.\n"
            "\n"
            "## Health Check Procedures\n"
            "\n"
            "1. **CPU & Memory**: Check load averages, top processes, memory usage.\n"
            "2. **Disk**: Verify disk space, I/O rates, and mounted filesystems.\n"
            "3. **Network**: Check connectivity, open ports, and active connections.\n"
            "4. **Processes**: Identify runaway processes, zombie processes, and resource hogs.\n"
            "5. **Services**: Verify critical services are running and responsive.\n"
            "\n"
            "## Diagnostic Commands\n"
            "\n"
            "- Use platform-appropriate commands (htop, ps, df, free, netstat, ss).\n"
            "- Capture timestamps with all readings.\n"
            "- Compare current metrics against baseline thresholds.\n"
            "\n"
            "## Alerting Rules\n"
            "\n"
            "- CPU usage > 90% for > 5 minutes: WARNING\n"
            "- Memory usage > 85%: WARNING\n"
            "- Disk usage > 90%: CRITICAL\n"
            "- Service down: CRITICAL\n"
            "- High I/O wait (> 20%): WARNING\n"
            "\n"
            "Always include a summary of findings with severity levels in your output.\n"
        ),
    },
    "data-analysis": {
        "frontmatter": (
            "---\n"
            "name: data-analysis\n"
            "version: 1.0.0\n"
            "description: Data processing, transformation, and visualization\n"
            "author: Aegis Team\n"
            "tools: [read, edit, bash, glob, grep]\n"
            "triggers: [data, analyze, parse, csv, json, transform, visualize, chart, statistics, dataset]\n"
            "category: data\n"
            "---"
        ),
        "body": (
            "# Data Analysis Skill\n"
            "\n"
            "Use this skill when processing, transforming, analyzing, or visualizing data.\n"
            "\n"
            "## Data Processing Pipeline\n"
            "\n"
            "1. **Ingest**: Read the data source. Identify format (CSV, JSON, XML, etc.).\n"
            "2. **Validate**: Check for missing values, type mismatches, and outliers.\n"
            "3. **Transform**: Clean, normalize, and reshape as needed.\n"
            "4. **Analyze**: Compute summary statistics, trends, and correlations.\n"
            "5. **Visualize**: Create charts or tables that communicate findings clearly.\n"
            "\n"
            "## Best Practices\n"
            "\n"
            "- Always inspect the data structure before processing.\n"
            "- Document assumptions made during cleaning.\n"
            "- Preserve original data; operate on copies.\n"
            "- Use appropriate statistical methods for the data type.\n"
            "- For large datasets, process in chunks to avoid memory issues.\n"
            "\n"
            "## Output Format\n"
            "\n"
            "- Provide a data summary (shape, types, missing values).\n"
            "- Present key statistics in tabular form.\n"
            "- Include code for reproducible transformations.\n"
            "- Suggest next steps for deeper analysis if applicable.\n"
        ),
    },
    "devops": {
        "frontmatter": (
            "---\n"
            "name: devops\n"
            "version: 1.0.0\n"
            "description: Deployment, infrastructure, CI/CD, and container management\n"
            "author: Aegis Team\n"
            "tools: [bash, read, edit, glob, grep]\n"
            "triggers: [deploy, docker, kubernetes, ci/cd, pipeline, infrastructure, terraform, "
            "ansible, nginx, server, build, release]\n"
            "category: devops\n"
            "---"
        ),
        "body": (
            "# DevOps Skill\n"
            "\n"
            "Use this skill for deployment, infrastructure management, CI/CD, and container orchestration.\n"
            "\n"
            "## Deployment Checklist\n"
            "\n"
            "1. **Pre-flight**: Verify all tests pass. Confirm build artifacts are up to date.\n"
            "2. **Configuration**: Check environment variables, secrets, and config files.\n"
            "3. **Backup**: Create backups or snapshots before destructive changes.\n"
            "4. **Deploy**: Execute deployment with rollback plan ready.\n"
            "5. **Verify**: Run smoke tests and health checks post-deployment.\n"
            "6. **Monitor**: Watch metrics and logs for anomalies.\n"
            "\n"
            "## Container Best Practices\n"
            "\n"
            "- Use multi-stage builds to minimize image size.\n"
            "- Pin base image versions, not just tags.\n"
            "- Run as non-root user in containers.\n"
            "- Use .dockerignore to exclude unnecessary files.\n"
            "- Implement health checks in Dockerfile.\n"
            "\n"
            "## CI/CD Guidelines\n"
            "\n"
            "- Keep pipeline definitions version-controlled.\n"
            "- Separate build, test, and deploy stages.\n"
            "- Cache dependencies between runs.\n"
            "- Use environment-specific deployment targets.\n"
            "- Implement automated rollback on failure.\n"
            "\n"
            "## Infrastructure as Code\n"
            "\n"
            "- All infrastructure changes must go through code review.\n"
            "- Use immutable infrastructure patterns where possible.\n"
            "- Tag all resources for cost tracking.\n"
            "- Document runbooks for manual operations.\n"
        ),
    },
}


def create_default_skills(base_dir: str) -> List[SkillManifest]:
    """Create the 5 default example skills under the skills/ directory.

    Writes SKILL.md files for each default skill if they do not already exist.
    Returns the list of created/existing SkillManifest objects.

    Args:
        base_dir: Root directory of the project.

    Returns:
        List of SkillManifest objects for the default skills.
    """
    skills_dir = Path(base_dir) / SkillManager.SKILLS_SUBDIR
    created: List[SkillManifest] = []

    for skill_name, content in DEFAULT_SKILLS.items():
        skill_dir = skills_dir / skill_name
        skill_file = skill_dir / SkillManager.SKILL_FILENAME

        if not skill_file.is_file():
            skill_dir.mkdir(parents=True, exist_ok=True)
            full_text = content["frontmatter"] + "\n" + content["body"]
            skill_file.write_text(full_text, encoding="utf-8")

        manifest = _parse_default_skill(skill_file, skill_name)
        if manifest is not None:
            created.append(manifest)

    return created


def _parse_default_skill(filepath: Path, fallback_name: str) -> Optional[SkillManifest]:
    """Parse a single SKILL.md file for the create_default_skills flow."""
    try:
        text = filepath.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    frontmatter, body = SkillManager._split_frontmatter(text)
    if frontmatter is None:
        return None

    meta = SkillManager._parse_yaml_simple(frontmatter)
    if meta is None:
        return None

    name = str(meta.get("name", fallback_name))
    version = str(meta.get("version", "1.0.0"))
    description = str(meta.get("description", ""))
    author = str(meta.get("author", "Aegis Team"))
    category = str(meta.get("category", "system"))
    tools = SkillManager._parse_list_field(meta.get("tools", ""))
    triggers = SkillManager._parse_list_field(meta.get("triggers", ""))

    return SkillManifest(
        name=name,
        version=version,
        description=description,
        author=author,
        tools=tools,
        triggers=triggers,
        category=category,
        instructions=body.strip(),
        path=str(filepath),
        enabled=True,
    )
