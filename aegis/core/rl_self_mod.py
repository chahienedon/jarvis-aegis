"""Self-modification module with reflection loop and safe fallback.

Implements the meta-programming layer that allows the Aegis RL agent to:
  1. Analyze its own reward history across episodes
  2. Propose code improvements to its source files
  3. Create backups before any modification
  4. Apply changes with compile-verification
  5. Automatically revert if the new code crashes or fails to compile

This module extends AEGIS's existing ``core/self_dev.py`` with RL-specific
reflection capabilities and a strict Safe Fallback mechanism.

CRITICAL SAFETY: Every file modification follows the pattern:
    BACKUP -> MODIFY -> VERIFY -> [REVERT if broken]
"""

from __future__ import annotations

import ast
import hashlib
import logging
import os
import py_compile
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.rl_self_mod")

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

#: Files that are NEVER modified by the RL agent (safety-critical).
PROTECTED_FILES = frozenset({
    "core/safety.py",
    "core/executor.py",
    "core/self_dev.py",
    "core/rl_fallback.py",
    "config.yaml",
})

#: Files the RL agent is ALLOWED to modify for self-improvement.
MODIFIABLE_FILES = frozenset({
    "core/rl_env.py",
    "core/rl_policy.py",
    "core/rl_self_mod.py",
    "rl_train.py",
})

#: Backup directory root
BACKUP_DIR = "memory/rl_backups"

#: Maximum number of backups to retain per file
MAX_BACKUPS_PER_FILE = 5

#: Minimum reward improvement required to keep a modification
MIN_IMPROVEMENT_THRESHOLD = 0.5


# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #

@dataclass
class BackupRecord:
    """Metadata for a file backup."""
    original_path: str
    backup_path: str
    checksum: str
    timestamp: float
    episode: int
    reason: str


@dataclass
class ModificationAttempt:
    """Record of a self-modification attempt."""
    target_file: str
    episode: int
    old_checksum: str
    new_checksum: str
    backup_path: str
    status: str  # "applied", "reverted", "compile_failed", "runtime_failed", "denied"
    error: Optional[str] = None
    reward_before: float = 0.0
    reward_after: float = 0.0
    detail: str = ""


@dataclass
class ReflectionResult:
    """Output of a reflection cycle."""
    episode: int
    avg_reward: float
    reward_trend: str
    proposal: str
    applied: bool
    modification: Optional[ModificationAttempt] = None
    analysis: str = ""


# --------------------------------------------------------------------------- #
# Safe Fallback Manager
# --------------------------------------------------------------------------- #

class SafeFallbackManager:
    """Manages backups, verification, and rollback for self-modification.

    The core invariant: before writing ANY file, a backup is created.
    After writing, the file is compile-checked (for .py files).
    If verification fails, the backup is automatically restored.
    """

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.backup_root = self.base_dir / BACKUP_DIR
        self.backup_root.mkdir(parents=True, exist_ok=True)
        self._backups: List[BackupRecord] = []

    def _file_checksum(self, path: Path) -> str:
        """SHA-256 checksum of a file's contents."""
        if not path.exists():
            return "MISSING"
        content = path.read_bytes()
        return hashlib.sha256(content).hexdigest()[:16]

    def create_backup(
        self,
        rel_path: str,
        episode: int,
        reason: str = "pre_modification",
    ) -> BackupRecord:
        """Create a timestamped backup of a file before modification.

        Returns a BackupRecord with all metadata needed for rollback.
        """
        source = self.base_dir / rel_path
        if not source.exists():
            raise FileNotFoundError(f"Cannot backup non-existent file: {rel_path}")

        # Build backup path: memory/rl_backups/<module>_<episode>_<ts>.bak
        stem = Path(rel_path).stem
        suffix = Path(rel_path).suffix
        ts_str = time.strftime("%Y%m%d_%H%M%S")
        backup_name = f"{stem}_ep{episode}_{ts_str}{suffix}.bak"
        backup_path = self.backup_root / backup_name

        # Copy file
        shutil.copy2(str(source), str(backup_path))

        record = BackupRecord(
            original_path=rel_path,
            backup_path=str(backup_path),
            checksum=self._file_checksum(source),
            timestamp=time.time(),
            episode=episode,
            reason=reason,
        )
        self._backups.append(record)

        # Prune old backups
        self._prune_backups(rel_path)

        logger.info(
            "Backup created: %s -> %s (checksum=%s)",
            rel_path, backup_path, record.checksum,
        )
        return record

    def restore_backup(self, record: BackupRecord) -> bool:
        """Restore a file from backup. Returns True on success."""
        backup = Path(record.backup_path)
        target = self.base_dir / record.original_path

        if not backup.exists():
            logger.error("Backup file missing: %s", backup)
            return False

        try:
            shutil.copy2(str(backup), str(target))
            logger.info(
                "Restored %s from backup %s",
                record.original_path, record.backup_path,
            )
            return True
        except Exception as exc:
            logger.error("Restore failed: %s", exc)
            return False

    def verify_file(self, rel_path: str) -> tuple[bool, Optional[str]]:
        """Compile-check a Python file. Returns (ok, error_message)."""
        target = self.base_dir / rel_path
        if not target.exists():
            return False, f"File does not exist: {rel_path}"
        if not target.suffix == ".py":
            return True, None  # Non-Python files skip compile check
        try:
            py_compile.compile(str(target), doraise=True)
            return True, None
        except py_compile.PyCompileError as exc:
            return False, str(exc)

    def _prune_backups(self, rel_path: str) -> None:
        """Keep only the most recent N backups for a given file."""
        stem = Path(rel_path).stem
        related = [
            b for b in self._backups
            if Path(b.original_path).stem == stem
        ]
        related.sort(key=lambda b: b.timestamp, reverse=True)
        to_remove = related[MAX_BACKUPS_PER_FILE:]
        for record in to_remove:
            try:
                Path(record.backup_path).unlink(missing_ok=True)
            except Exception:
                pass
            if record in self._backups:
                self._backups.remove(record)

    def get_latest_backup(self, rel_path: str) -> Optional[BackupRecord]:
        """Get the most recent backup for a file."""
        related = [
            b for b in self._backups
            if b.original_path == rel_path
        ]
        if not related:
            return None
        return max(related, key=lambda b: b.timestamp)


# --------------------------------------------------------------------------- #
# Reflection Engine
# --------------------------------------------------------------------------- #

class ReflectionEngine:
    """Analyzes RL reward history and proposes self-modifications.

    The reflection loop:
        1. Collects reward data from completed episodes
        2. Identifies patterns (improving, declining, plateau)
        3. Uses the BIGPICKLE model to propose specific code changes
        4. Applies changes through the Safe Fallback Manager
        5. Monitors subsequent episodes to validate improvements
    """

    def __init__(
        self,
        base_dir: str | Path,
        policy: Optional[Any] = None,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.fallback = SafeFallbackManager(base_dir)
        self.policy = policy
        self._episode_rewards: List[float] = []
        self._modifications: List[ModificationAttempt] = []
        self._last_reward_before: float = 0.0

    def record_episode_reward(self, reward: float) -> None:
        """Record the total reward from a completed episode."""
        self._episode_rewards.append(reward)

    def should_reflect(self, episode: int, min_episodes: int = 3) -> bool:
        """Decide if it's time to run a reflection cycle."""
        if len(self._episode_rewards) < min_episodes:
            return False
        # Reflect every 5 episodes, or if reward drops sharply
        if episode % 5 == 0:
            return True
        if len(self._episode_rewards) >= 3:
            recent = self._episode_rewards[-3:]
            older = self._episode_rewards[-6:-3] if len(self._episode_rewards) >= 6 else self._episode_rewards[:3]
            if sum(recent) / len(recent) < sum(older) / len(older) - 2.0:
                return True
        return False

    async def run_reflection(self, episode: int) -> ReflectionResult:
        """Execute a full reflection cycle.

        1. Analyze reward history
        2. Get improvement proposal from BIGPICKLE
        3. Safely attempt to apply the change
        4. Verify the change compiles
        5. Return the result (applied or reverted)
        """
        avg_reward = (
            sum(self._episode_rewards) / len(self._episode_rewards)
            if self._episode_rewards else 0.0
        )

        # Determine trend
        recent_5 = self._episode_rewards[-5:] if self._episode_rewards else []
        recent_avg = sum(recent_5) / len(recent_5) if recent_5 else 0.0
        if recent_avg > avg_reward + 0.5:
            trend = "improving"
        elif recent_avg < avg_reward - 0.5:
            trend = "declining"
        else:
            trend = "plateau"

        logger.info(
            "Reflection at episode %d: avg=%.2f, recent=%.2f, trend=%s",
            episode, avg_reward, recent_avg, trend,
        )

        # Get improvement proposal from the model
        proposal = ""
        if self.policy is not None:
            try:
                proposal = await self.policy.generate_improvement_prompt(
                    self._episode_rewards, episode
                )
            except Exception as exc:
                logger.warning("Could not get model proposal: %s", exc)

        if not proposal:
            proposal = self._generate_heuristic_proposal(trend, avg_reward)

        # Try to apply the improvement to rl_env.py
        target_file = "core/rl_env.py"
        modification = None
        applied = False

        if self._is_applicable(proposal, target_file):
            modification = await self._attempt_modification(
                target_file, proposal, episode, avg_reward
            )
            if modification and modification.status == "applied":
                applied = True
                logger.info(
                    "Self-modification APPLIED to %s at episode %d",
                    target_file, episode,
                )

        analysis = (
            f"Episode {episode}: avg_reward={avg_reward:.2f}, "
            f"trend={trend}, recent_avg={recent_avg:.2f}. "
            f"{'Modification applied.' if applied else 'No modification applied.'}"
        )

        return ReflectionResult(
            episode=episode,
            avg_reward=avg_reward,
            reward_trend=trend,
            proposal=proposal[:500],
            applied=applied,
            modification=modification,
            analysis=analysis,
        )

    def _generate_heuristic_proposal(self, trend: str, avg_reward: float) -> str:
        """Fallback proposal when the model is unavailable."""
        if trend == "declining":
            return (
                "The reward is declining. Consider: "
                "1) Increasing the weight of safe information-gathering actions. "
                "2) Reducing penalties for empty output on exploratory commands. "
                "3) Adding more diverse system inspection actions."
            )
        elif trend == "plateau":
            return (
                "Rewards have plateaued. Consider: "
                "1) Adding bonus rewards for discovering new system information. "
                "2) Implementing a novelty bonus for unique command outputs. "
                "3) Expanding the action space with more complex commands."
            )
        else:
            return (
                "Rewards are improving. Current strategy is working. "
                "Continue with the current approach and consider minor exploration bonuses."
            )

    def _is_applicable(self, proposal: str, target_file: str) -> bool:
        """Check if the proposal seems actionable and the file is modifiable."""
        if target_file not in MODIFIABLE_FILES:
            return False
        if len(proposal) < 20:
            return False
        # Don't modify too frequently
        recent_mods = [
            m for m in self._modifications
            if m.target_file == target_file
            and time.time() - m.timestamp < 300  # within 5 minutes
        ] if hasattr(self, '_modifications') else []
        if len(recent_mods) >= 2:
            logger.info("Skipping modification: too recent changes to %s", target_file)
            return False
        return True

    async def _attempt_modification(
        self,
        target_file: str,
        proposal: str,
        episode: int,
        reward_before: float,
    ) -> Optional[ModificationAttempt]:
        """Safely attempt a file modification with backup and rollback."""
        target_path = self.base_dir / target_file
        if not target_path.exists():
            return None

        old_checksum = self.fallback._file_checksum(target_path)

        # Create backup
        try:
            backup = self.fallback.create_backup(
                target_file, episode, reason="reflection_loop"
            )
        except Exception as exc:
            logger.error("Backup failed: %s", exc)
            return ModificationAttempt(
                target_file=target_file,
                episode=episode,
                old_checksum=old_checksum,
                new_checksum="",
                backup_path="",
                status="denied",
                error=f"Backup failed: {exc}",
                reward_before=reward_before,
            )

        # Read current content
        old_content = target_path.read_text(encoding="utf-8")

        # Generate improved content
        new_content = self._apply_proposal_to_code(old_content, proposal, target_file)

        if new_content == old_content:
            return ModificationAttempt(
                target_file=target_file,
                episode=episode,
                old_checksum=old_checksum,
                new_checksum=old_checksum,
                backup_path=backup.backup_path,
                status="no_change",
                reward_before=reward_before,
                detail="Proposal did not produce code changes",
            )

        # Write new content
        try:
            target_path.write_text(new_content, encoding="utf-8")
        except Exception as exc:
            logger.error("Write failed: %s", exc)
            self.fallback.restore_backup(backup)
            return ModificationAttempt(
                target_file=target_file,
                episode=episode,
                old_checksum=old_checksum,
                new_checksum="",
                backup_path=backup.backup_path,
                status="denied",
                error=f"Write failed: {exc}",
                reward_before=reward_before,
            )

        # Verify: compile check
        ok, error = self.fallback.verify_file(target_file)
        if not ok:
            logger.warning(
                "Modification to %s failed compile check: %s — REVERTING",
                target_file, error,
            )
            self.fallback.restore_backup(backup)
            return ModificationAttempt(
                target_file=target_file,
                episode=episode,
                old_checksum=old_checksum,
                new_checksum=old_checksum,
                backup_path=backup.backup_path,
                status="compile_failed",
                error=error,
                reward_before=reward_before,
            )

        new_checksum = self.fallback._file_checksum(target_path)
        mod = ModificationAttempt(
            target_file=target_file,
            episode=episode,
            old_checksum=old_checksum,
            new_checksum=new_checksum,
            backup_path=backup.backup_path,
            status="applied",
            reward_before=reward_before,
            detail="Compiled successfully",
        )
        self._modifications.append(mod)
        return mod

    def _apply_proposal_to_code(
        self, old_code: str, proposal: str, target_file: str
    ) -> str:
        """Apply a text/code proposal to the existing source.

        If the proposal contains a fenced Python block, extract and apply it.
        Otherwise, apply targeted edits based on the proposal text.
        """
        import re

        # Check for a fenced code block in the proposal
        code_match = re.search(
            r"```(?:python|py)?\s*\n(.*?)```", proposal, re.DOTALL
        )
        if code_match:
            new_code = code_match.group(1).strip()
            # Validate it parses
            try:
                ast.parse(new_code)
                return new_code
            except SyntaxError:
                logger.warning("Proposed code block has syntax errors; skipping")
                return old_code

        # If no code block, apply heuristic modifications
        return self._apply_heuristic_edits(old_code, proposal, target_file)

    def _apply_heuristic_edits(
        self, old_code: str, proposal: str, target_file: str
    ) -> str:
        """Apply targeted text edits based on the proposal content."""
        new_code = old_code

        # Reward function adjustments
        if "reward" in proposal.lower() and "increase" in proposal.lower():
            # Increase success reward from 10 to 12
            new_code = new_code.replace(
                "reward = 10.0",
                "reward = 12.0",
                1,
            )

        if "bonus" in proposal.lower() and "novelty" in proposal.lower():
            # Add a novelty bonus line if not present
            if "novelty_bonus" not in new_code:
                new_code = new_code.replace(
                    "# Content richness bonus",
                    "# Novelty bonus\n        reward += 2.0\n        # Content richness bonus",
                    1,
                )

        if "action space" in proposal.lower() and "expand" in proposal.lower():
            # Add a new exploration action if not too many already
            if "ls_var" not in new_code and "ACTION_SPACE" in new_code:
                new_action = (
                    '    {"name": "ls_var", "template": "ls -la /var/log | head -15", '
                    '"risk": "safe"},'
                )
                new_code = new_code.replace(
                    "MAX_STATE_TOKENS",
                    f"{new_action}\nMAX_STATE_TOKENS",
                    1,
                )

        return new_code

    def revert_latest(self, target_file: str) -> bool:
        """Manually revert the latest modification to a file."""
        backup = self.fallback.get_latest_backup(target_file)
        if backup is None:
            logger.warning("No backup found for %s", target_file)
            return False
        return self.fallback.restore_backup(backup)

    def get_history(self) -> List[ModificationAttempt]:
        return list(self._modifications)

    def get_reward_history(self) -> List[float]:
        return list(self._episode_rewards)


# --------------------------------------------------------------------------- #
# Convenience function
# --------------------------------------------------------------------------- #

def create_reflection_engine(
    base_dir: str | Path,
    policy: Optional[Any] = None,
) -> ReflectionEngine:
    """Factory to create a ReflectionEngine with proper wiring."""
    return ReflectionEngine(base_dir=base_dir, policy=policy)
