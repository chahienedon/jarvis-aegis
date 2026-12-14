"""Custom Slash Commands — user-defined prompt templates.

Inspired by Claude Code's .claude/commands/*.md and Codex's / commands.
Users create markdown files that become /commands in the console.

Directory structure:
    .aegis/commands/*.md     → project-scoped commands
    ~/.aegis/commands/*.md   → global commands

File format:
    ---
    description: What this command does
    ---
    Your prompt template here.
    Use $ARGUMENTS for user input.

Usage:
    from core.slash_commands import SlashCommandManager
    mgr = SlashCommandManager(base_dir)
    commands = mgr.list_commands()
    result = mgr.render("deploy", arguments="--staging")
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.slash_commands")

BUILTIN_COMMANDS = {
    "plan": {
        "description": "Enter plan mode — analyze before coding",
        "template": "Enter plan mode for: $ARGUMENTS",
    },
    "compact": {
        "description": "Compact the conversation context",
        "template": "Summarize our conversation so far, keeping key decisions and context.",
    },
    "diff": {
        "description": "Show git diff of current changes",
        "template": "Run `git diff` and show me what has changed.",
    },
    "review": {
        "description": "Review current changes for issues",
        "template": "Review the current git diff for bugs, style issues, and improvements. $ARGUMENTS",
    },
    "commit": {
        "description": "Create a git commit with a good message",
        "template": "Stage relevant changes and create a commit with a clear, conventional commit message.",
    },
    "test": {
        "description": "Run the project test suite",
        "template": "Find and run the project's test suite. Report results. $ARGUMENTS",
    },
    "status": {
        "description": "Show session and provider status",
        "template": "Show current session status, active provider, and recent activity.",
    },
    "help": {
        "description": "Show available commands",
        "template": "List all available slash commands and their descriptions.",
    },
    "fork": {
        "description": "Fork current session with a new task",
        "template": "Fork this session with new focus: $ARGUMENTS",
    },
    "memory": {
        "description": "Show/edit memory files",
        "template": "Show current memory state and learned experiences.",
    },
}


class SlashCommandManager:
    """Manages custom and built-in slash commands."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.project_commands_dir = self.base_dir / ".aegis" / "commands"
        self.global_commands_dir = Path.home() / ".aegis" / "commands"
        self._commands: Optional[Dict[str, Dict[str, str]]] = None

    def list_commands(self) -> Dict[str, Dict[str, str]]:
        if self._commands is not None:
            return self._commands
        commands = dict(BUILTIN_COMMANDS)
        for cmd_dir in [self.project_commands_dir, self.global_commands_dir]:
            if cmd_dir.is_dir():
                for md_file in sorted(cmd_dir.glob("*.md")):
                    name = md_file.stem.lower()
                    try:
                        content = md_file.read_text(encoding="utf-8")
                        desc = ""
                        template = content
                        if content.startswith("---"):
                            lines = content.split("\n")
                            end = -1
                            for i, line in enumerate(lines[1:], 1):
                                if line.strip() == "---":
                                    end = i
                                    break
                                if line.startswith("description:"):
                                    desc = line.split(":", 1)[1].strip()
                            if end > 0:
                                template = "\n".join(lines[end + 1:]).strip()
                        commands[name] = {
                            "description": desc or f"Custom command: {name}",
                            "template": template,
                            "source": str(md_file),
                        }
                    except Exception as exc:
                        logger.warning("Failed to load command %s: %s", md_file, exc)
        self._commands = commands
        return commands

    def get_command(self, name: str) -> Optional[Dict[str, str]]:
        commands = self.list_commands()
        return commands.get(name.lower())

    def render(self, name: str, arguments: str = "") -> Optional[str]:
        cmd = self.get_command(name)
        if not cmd:
            return None
        template = cmd.get("template", "")
        return template.replace("$ARGUMENTS", arguments).strip()

    def create_command(self, name: str, description: str, template: str,
                       scope: str = "project") -> str:
        """Create a new slash command."""
        # Sanitize name: strip leading / and invalid chars
        name = name.lstrip("/").strip()
        if not name:
            raise ValueError("Command name cannot be empty")
        if scope == "global":
            cmd_dir = self.global_commands_dir
        else:
            cmd_dir = self.project_commands_dir
        cmd_dir.mkdir(parents=True, exist_ok=True)
        content = f"---\ndescription: {description}\n---\n\n{template}\n"
        # Use safe filename
        safe_name = name.replace("\\", "_").replace("/", "_").replace(":", "_")
        path = cmd_dir / f"{safe_name}.md"
        path.write_text(content, encoding="utf-8")
        self._commands = None
        logger.info("Created command /%s at %s", safe_name, path)
        return str(path)

    def delete_command(self, name: str) -> bool:
        for cmd_dir in [self.project_commands_dir, self.global_commands_dir]:
            path = cmd_dir / f"{name.lower()}.md"
            if path.exists():
                path.unlink()
                self._commands = None
                return True
        return False
