"""Git Integration — version control from the Aegis console.

Provides Git operations: status, diff, commit, push, pull, branch, log.
Designed to work with any Git repository.
"""
import subprocess
import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)


@dataclass
class GitStatus:
    branch: str = ""
    ahead: int = 0
    behind: int = 0
    staged: List[str] = None
    modified: List[str] = None
    untracked: List[str] = None
    clean: bool = True

    def __post_init__(self):
        if self.staged is None:
            self.staged = []
        if self.modified is None:
            self.modified = []
        if self.untracked is None:
            self.untracked = []

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GitCommit:
    hash: str = ""
    author: str = ""
    date: str = ""
    message: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class GitIntegration:
    """Manages Git operations for a repository."""

    def __init__(self, repo_path: str | Path):
        self.repo_path = Path(repo_path)

    def _run(self, args: List[str], timeout: int = 30) -> Dict[str, Any]:
        """Run a git command and return result."""
        try:
            result = subprocess.run(
                ["git"] + args,
                cwd=str(self.repo_path),
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            return {
                "success": result.returncode == 0,
                "stdout": result.stdout.strip(),
                "stderr": result.stderr.strip(),
                "exit_code": result.returncode,
            }
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Command timed out"}
        except FileNotFoundError:
            return {"success": False, "error": "Git not found"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def is_repo(self) -> bool:
        r = self._run(["rev-parse", "--is-inside-work-tree"])
        return r.get("success", False) and "true" in r.get("stdout", "")

    def init(self) -> Dict[str, Any]:
        return self._run(["init"])

    def status(self) -> GitStatus:
        gs = GitStatus()
        # Branch
        r = self._run(["branch", "--show-current"])
        gs.branch = r.get("stdout", "")
        # Porcelain status
        r = self._run(["status", "--porcelain"])
        if r.get("success"):
            for line in r["stdout"].split("\n"):
                if not line.strip():
                    continue
                x = line[0:1]   # staging status
                y = line[1:2]   # working-tree status
                file = line[3:]
                if x != " " and x != "?":
                    gs.staged.append(file)
                if y == "M":
                    gs.modified.append(file)
                elif line.startswith("??"):
                    gs.untracked.append(file)
            gs.clean = not (gs.staged or gs.modified or gs.untracked)
        # Ahead/behind
        r = self._run(["rev-list", "--left-right", "--count", "HEAD...@{upstream}"])
        if r.get("success"):
            parts = r["stdout"].split("\t")
            gs.ahead = int(parts[0]) if len(parts) > 0 else 0
            gs.behind = int(parts[1]) if len(parts) > 1 else 0
        return gs

    def diff(self, file: str = "") -> Dict[str, Any]:
        args = ["diff"]
        if file:
            args.append(file)
        return self._run(args)

    def diff_staged(self) -> Dict[str, Any]:
        return self._run(["diff", "--staged"])

    def log(self, count: int = 20) -> List[GitCommit]:
        r = self._run(["log", f"--max-count={count}", "--format=%H|%an|%ai|%s"])
        if not r.get("success"):
            return []
        commits = []
        for line in r["stdout"].split("\n"):
            if not line.strip():
                continue
            parts = line.split("|", 3)
            if len(parts) >= 4:
                commits.append(GitCommit(
                    hash=parts[0][:12],
                    author=parts[1],
                    date=parts[2],
                    message=parts[3],
                ))
        return commits

    def commit(self, message: str, files: Optional[List[str]] = None) -> Dict[str, Any]:
        if files:
            for f in files:
                self._run(["add", f])
        else:
            self._run(["add", "-A"])
        return self._run(["commit", "-m", message])

    def push(self, remote: str = "origin", branch: str = "") -> Dict[str, Any]:
        if not branch:
            branch = self.status().branch
        return self._run(["push", remote, branch])

    def pull(self, remote: str = "origin", branch: str = "") -> Dict[str, Any]:
        if not branch:
            branch = self.status().branch
        return self._run(["pull", remote, branch])

    def checkout(self, branch: str) -> Dict[str, Any]:
        return self._run(["checkout", branch])

    def create_branch(self, name: str) -> Dict[str, Any]:
        return self._run(["checkout", "-b", name])

    def delete_branch(self, name: str) -> Dict[str, Any]:
        return self._run(["branch", "-d", name])

    def branches(self) -> List[str]:
        r = self._run(["branch", "--list"])
        if not r.get("success"):
            return []
        return [b.strip().lstrip("* ") for b in r["stdout"].split("\n") if b.strip()]

    def remotes(self) -> List[str]:
        r = self._run(["remote"])
        if not r.get("success"):
            return []
        return [r.strip() for r in r["stdout"].split("\n") if r.strip()]

    def stash(self) -> Dict[str, Any]:
        return self._run(["stash"])

    def stash_pop(self) -> Dict[str, Any]:
        return self._run(["stash", "pop"])

    def reset(self, file: str = "") -> Dict[str, Any]:
        args = ["reset", "HEAD"]
        if file:
            args.append(file)
        return self._run(args)

    def get_status(self) -> Dict[str, Any]:
        return {
            "is_repo": self.is_repo(),
            "repo_path": str(self.repo_path),
            "git_available": self._run(["--version"]).get("success", False),
        }
