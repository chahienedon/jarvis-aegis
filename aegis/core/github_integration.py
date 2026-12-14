"""GitHub Integration — PR creation, code review, issue management.

Inspired by Claude Code's GitHub Actions integration and Codex's @codex in PRs.
Provides git + GitHub operations through the shell.

Usage:
    from core.github_integration import GitHubIntegration
    gh = GitHubIntegration(base_dir)
    pr = await gh.create_pr(title="Fix login", body="...", branch="fix/login")
    review = await gh.review_pr(pr_number=42)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.github_integration")


@dataclass
class GitDiff:
    files_changed: List[str] = field(default_factory=list)
    insertions: int = 0
    deletions: int = 0
    raw: str = ""


@dataclass
class PRInfo:
    number: int = 0
    title: str = ""
    body: str = ""
    branch: str = ""
    state: str = ""
    url: str = ""


class GitHubIntegration:
    """Git and GitHub operations for Aegis."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)

    async def _run(self, cmd: List[str], cwd: Optional[str] = None) -> Dict[str, Any]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd or str(self.base_dir),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            return {
                "success": proc.returncode == 0,
                "stdout": (stdout or b"").decode(errors="replace").strip(),
                "stderr": (stderr or b"").decode(errors="replace").strip(),
                "returncode": proc.returncode,
            }
        except Exception as exc:
            return {"success": False, "stdout": "", "stderr": str(exc), "returncode": -1}

    def is_git_repo(self) -> bool:
        return (self.base_dir / ".git").is_dir()

    async def status(self) -> Dict[str, Any]:
        r = await self._run(["git", "status", "--porcelain"])
        files = [line.strip() for line in r["stdout"].split("\n") if line.strip()]
        return {"success": r["success"], "files": files, "count": len(files)}

    async def diff(self, staged: bool = False) -> GitDiff:
        cmd = ["git", "diff", "--stat"]
        if staged:
            cmd.append("--cached")
        r = await self._run(cmd)
        raw_r = await self._run(["git", "diff"] + (["--cached"] if staged else []))
        insertions = 0
        deletions = 0
        files = []
        for line in r["stdout"].split("\n"):
            if "insertion" in line:
                parts = line.split(",")
                for p in parts:
                    p = p.strip()
                    if "insertion" in p:
                        insertions += int(p.split()[0])
                    elif "deletion" in p:
                        deletions += int(p.split()[0])
            if "=>" in line or "|" in line:
                fname = line.split("|")[0].strip().split("=>")[0].strip()
                if fname:
                    files.append(fname)
        return GitDiff(files_changed=files, insertions=insertions, deletions=deletions, raw=raw_r["stdout"])

    async def log(self, count: int = 10) -> List[Dict[str, str]]:
        r = await self._run(["git", "log", f"--max-count={count}", "--format=%H|%s|%an|%ai"])
        entries = []
        for line in r["stdout"].split("\n"):
            if "|" in line:
                parts = line.split("|", 3)
                if len(parts) >= 4:
                    entries.append({
                        "hash": parts[0][:8],
                        "message": parts[1],
                        "author": parts[2],
                        "date": parts[3],
                    })
        return entries

    async def create_branch(self, name: str) -> bool:
        r = await self._run(["git", "checkout", "-b", name])
        return r["success"]

    async def commit(self, message: str, files: Optional[List[str]] = None) -> bool:
        if files:
            for f in files:
                await self._run(["git", "add", f])
        else:
            await self._run(["git", "add", "-A"])
        r = await self._run(["git", "commit", "-m", message])
        return r["success"]

    async def push(self, branch: str = "HEAD", setUpstream: bool = True) -> bool:
        cmd = ["git", "push"]
        if setUpstream:
            cmd = ["git", "push", "-u", "origin", branch.replace("HEAD", "HEAD")]
        else:
            cmd = ["git", "push", "origin", branch]
        r = await self._run(cmd)
        return r["success"]

    async def create_pr(self, title: str, body: str = "", branch: str = "") -> Dict[str, Any]:
        """Create a GitHub PR using gh CLI."""
        cmd = ["gh", "pr", "create", "--title", title]
        if body:
            cmd.extend(["--body", body])
        if branch:
            cmd.extend("--head", branch)
        r = await self._run(cmd)
        if r["success"]:
            url = ""
            for line in r["stdout"].split("\n"):
                if "github.com" in line:
                    url = line.strip()
                    break
            return {"success": True, "url": url, "output": r["stdout"]}
        return {"success": False, "error": r["stderr"] or r["stdout"]}

    async def list_prs(self, state: str = "open") -> List[Dict[str, str]]:
        r = await self._run(["gh", "pr", "list", "--state", state, "--json", "number,title,headRefName,url"])
        if r["success"]:
            try:
                return json.loads(r["stdout"])
            except json.JSONDecodeError:
                pass
        return []

    async def review_pr(self, pr_number: int) -> Dict[str, Any]:
        """Get PR details for review."""
        r = await self._run(["gh", "pr", "view", str(pr_number), "--json", "title,body,state,additions,deletions,files"])
        if r["success"]:
            try:
                return {"success": True, "pr": json.loads(r["stdout"])}
            except json.JSONDecodeError:
                pass
        return {"success": False, "error": r["stderr"]}

    async def list_issues(self, state: str = "open") -> List[Dict[str, str]]:
        r = await self._run(["gh", "issue", "list", "--state", state, "--json", "number,title,labels,url"])
        if r["success"]:
            try:
                return json.loads(r["stdout"])
            except json.JSONDecodeError:
                pass
        return []

    async def create_issue(self, title: str, body: str = "", labels: Optional[List[str]] = None) -> Dict[str, Any]:
        cmd = ["gh", "issue", "create", "--title", title]
        if body:
            cmd.extend(["--body", body])
        if labels:
            cmd.extend(["--label", ",".join(labels)])
        r = await self._run(cmd)
        return {"success": r["success"], "output": r["stdout"], "error": r["stderr"]}
