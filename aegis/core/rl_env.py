"""Gymnasium RL environment for WSL2 system administration.

Wraps a WSL2 terminal as an interactive environment where:
  - **State**  = recent terminal output + key system file contents
  - **Action** = execute a CLI command or modify a file
  - **Reward** = +10 success, -5 error, -20 crash, +5 bonus (server launch, etc.)

The environment integrates with AEGIS's existing executor for sandboxed command
runs and with the BIGPICKLE policy network for real-time decision-making.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import gymnasium as gym
import numpy as np

logger = logging.getLogger("aegis.rl_env")

# --------------------------------------------------------------------------- #
# Action space definitions
# --------------------------------------------------------------------------- #

#: Predefined action templates.  The policy network picks an index; the env
#: interpolates concrete commands.
ACTION_SPACE: List[Dict[str, Any]] = [
    {"name": "noop",            "template": "",                                    "risk": "safe"},
    {"name": "ls_home",         "template": "ls -la ~",                           "risk": "safe"},
    {"name": "ls_project",      "template": "ls -la /mnt/d/Jarvis/aegis",         "risk": "safe"},
    {"name": "cat_config",      "template": "cat /etc/os-release",                "risk": "safe"},
    {"name": "df_disk",         "template": "df -h",                              "risk": "safe"},
    {"name": "free_memory",     "template": "free -h",                            "risk": "safe"},
    {"name": "top_cpu",         "template": "top -bn1 | head -20",                "risk": "safe"},
    {"name": "ps_list",         "template": "ps aux | head -20",                  "risk": "safe"},
    {"name": "net_listening",   "template": "ss -tlnp | head -20",               "risk": "safe"},
    {"name": "whoami",          "template": "whoami",                             "risk": "safe"},
    {"name": "uname",           "template": "uname -a",                           "risk": "safe"},
    {"name": "uptime",          "template": "uptime",                             "risk": "safe"},
    {"name": "touch_file",      "template": "touch /tmp/aegis_rl_marker_{ts}",    "risk": "elevated"},
    {"name": "mkdir_tmp",       "template": "mkdir -p /tmp/aegis_rl_work",        "risk": "elevated"},
    {"name": "write_marker",    "template": "echo 'rl_epoch_{ts}' > /tmp/aegis_rl_state", "risk": "elevated"},
    {"name": "cat_file",        "template": "cat {filepath}",                     "risk": "safe"},
    {"name": "wc_lines",        "template": "wc -l {filepath}",                   "risk": "safe"},
    {"name": "python_eval",     "template": 'python3 -c "print(42)"',             "risk": "elevated"},
    {"name": "pip_check",       "template": "pip3 list 2>/dev/null | head -15",   "risk": "safe"},
    {"name": "server_test",     "template": "python3 -c 'import http.server; print(\"http_ok\")'", "risk": "elevated"},
    {"name": "env_vars",        "template": "env | grep -i aegis | head -10",     "risk": "safe"},
    {"name": "find_python",     "template": "find /usr -name python3 2>/dev/null | head -5", "risk": "safe"},
    {"name": "git_status",      "template": "git -C /mnt/d/Jarvis/aegis status --short 2>/dev/null | head -10", "risk": "safe"},
    {"name": "syntax_check",    "template": "python3 -m py_compile {filepath}",   "risk": "safe"},
    {"name": "file_edit",       "template": "__EDIT__",                            "risk": "elevated"},
]

MAX_STATE_TOKENS = 512          # truncate observation to this many tokens
MAX_HISTORY = 20                # rolling history window
CRASH_PATTERNS = [
    r"segmentation fault",
    r"killed",
    r"out of memory",
    r"cannot allocate",
    r"traceback.*systemexit",
]
BONUS_PATTERNS = [
    r"serving at",
    r"listening on",
    r"started successfully",
    r"server running",
    r"ok",
]


@dataclass
class StepRecord:
    """One step in the episode for logging / reflection."""
    timestep: int
    action_idx: int
    action_name: str
    command: str
    stdout: str
    stderr: str
    reward: float
    done: bool
    wall_time: float


class AegisRLEnv(gym.Env):
    """Custom Gymnasium environment interfacing with WSL2 via Aegis executor.

    Observation space: Box (flattened numeric encoding of terminal output)
    Action space:      Discrete(N)  where N = len(ACTION_SPACE)
    """

    metadata = {"render_modes": ["human"]}

    def __init__(
        self,
        wsl_distro: str = "Ubuntu",
        max_steps: int = 100,
        render_mode: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.wsl_distro = wsl_distro
        self.max_steps = max_steps
        self.render_mode = render_mode

        self.action_space = gym.spaces.Discrete(len(ACTION_SPACE))
        # Fixed-size numeric observation (encode text as token counts)
        self.observation_space = gym.spaces.Box(
            low=0.0, high=1.0, shape=(MAX_STATE_TOKENS,), dtype=np.float32
        )

        self._step_count = 0
        self._episode_history: List[StepRecord] = []
        self._terminal_buffer: str = ""
        self._cumulative_reward = 0.0
        self._episode_rewards: List[float] = []

    # ------------------------------------------------------------------ #
    # WSL2 interaction
    # ------------------------------------------------------------------ #
    def _run_in_wsl(self, command: str, timeout: int = 15) -> Tuple[str, str, int]:
        """Execute *command* inside WSL2 and return (stdout, stderr, rc)."""
        try:
            proc = subprocess.run(
                ["wsl.exe", "-d", self.wsl_distro, "-e", "bash", "-lc", command],
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            return proc.stdout or "", proc.stderr or "", proc.returncode
        except subprocess.TimeoutExpired:
            return "", "TIMEOUT: command exceeded limit", -1
        except FileNotFoundError:
            return "", "WSL not available", -1
        except Exception as exc:
            return "", f"WSL exec error: {exc}", -1

    def _get_system_state(self) -> str:
        """Gather current system state for the observation."""
        parts: List[str] = []

        # Core system info
        _, uname_out, _ = self._run_in_wsl("uname -snr")
        parts.append(f"UNAME: {uname_out.strip()[:100]}")

        # Disk usage
        _, df_out, _ = self._run_in_wsl("df -h / 2>/dev/null | tail -1")
        parts.append(f"DISK: {df_out.strip()[:100]}")

        # Memory
        _, free_out, _ = self._run_in_wsl("free -h 2>/dev/null | grep Mem")
        parts.append(f"MEM: {free_out.strip()[:100]}")

        # Uptime
        _, up_out, _ = self._run_in_wsl("uptime -p 2>/dev/null")
        parts.append(f"UP: {up_out.strip()[:60]}")

        return " | ".join(parts)

    # ------------------------------------------------------------------ #
    # Text -> numeric encoding for observation space
    # ------------------------------------------------------------------ #
    @staticmethod
    def _encode_text(text: str) -> np.ndarray:
        """Encode arbitrary text into a fixed-size float vector.

        Uses character-frequency hashing: each of MAX_STATE_TOKENS bins counts
        a different hash bucket of character bigrams, normalized to [0, 1].
        """
        vec = np.zeros(MAX_STATE_TOKENS, dtype=np.float32)
        text = text.lower()[:4096]
        for i in range(len(text) - 1):
            bigram = text[i] + text[i + 1]
            h = hash(bigram) % MAX_STATE_TOKENS
            vec[h] += 1.0
        # Normalize
        max_val = vec.max()
        if max_val > 0:
            vec /= max_val
        return vec

    # ------------------------------------------------------------------ #
    # Reward function
    # ------------------------------------------------------------------ #
    def _compute_reward(
        self, stdout: str, stderr: str, rc: int, action_idx: int
    ) -> float:
        """Compute scalar reward for a single step."""
        action = ACTION_SPACE[action_idx]
        combined = (stdout + stderr).lower()

        # Crash detection
        for pattern in CRASH_PATTERNS:
            if re.search(pattern, combined):
                return -20.0

        # Error / failure
        if rc != 0 and rc != -1:
            return -5.0

        # Empty output on a non-noop action is mildly negative
        if not stdout.strip() and action["name"] != "noop":
            return -1.0

        # Success baseline
        reward = 10.0

        # Bonus patterns
        for pattern in BONUS_PATTERNS:
            if re.search(pattern, combined):
                reward += 5.0
                break

        # Content richness bonus (longer valid output = more info)
        lines = stdout.strip().count("\n")
        if lines > 5:
            reward += min(lines * 0.5, 5.0)

        return reward

    # ------------------------------------------------------------------ #
    # Gymnasium API
    # ------------------------------------------------------------------ #
    def reset(
        self,
        seed: Optional[int] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, Dict[str, Any]]:
        super().reset(seed=seed)
        self._step_count = 0
        self._episode_history = []
        self._cumulative_reward = 0.0
        self._terminal_buffer = ""

        # Bootstrap system state
        state_text = self._get_system_state()
        self._terminal_buffer = state_text

        info = {
            "system_state": state_text,
            "step": 0,
            "cumulative_reward": 0.0,
        }
        return self._encode_text(state_text), info

    def step(
        self, action: int
    ) -> Tuple[np.ndarray, float, bool, bool, Dict[str, Any]]:
        t0 = time.monotonic()
        self._step_count += 1
        action_def = ACTION_SPACE[action]

        # Build concrete command
        ts = str(int(time.time()))
        command = action_def["template"]
        if "{ts}" in command:
            command = command.replace("{ts}", ts)
        if "{filepath}" in command:
            command = command.replace(
                "{filepath}", "/mnt/d/Jarvis/aegis/config.yaml"
            )
        if command == "__EDIT__":
            # Simulated file edit: append a line to a temp file
            command = (
                "echo '# rl_edit_'$(date +%s) >> /tmp/aegis_rl_edits.log && echo edit_ok"
            )

        # Execute
        stdout, stderr, rc = self._run_in_wsl(command) if command else ("", "", 0)
        wall_time = time.monotonic() - t0

        # Reward
        reward = self._compute_reward(stdout, stderr, rc, action)
        self._cumulative_reward += reward
        self._episode_rewards.append(reward)

        # Update terminal buffer
        if stdout.strip():
            self._terminal_buffer = (
                f"{self._terminal_buffer[-1000:]}\n{stdout.strip()[-1000:]}"
            )

        # Record step
        record = StepRecord(
            timestep=self._step_count,
            action_idx=action,
            action_name=action_def["name"],
            command=command,
            stdout=stdout[:500],
            stderr=stderr[:500],
            reward=reward,
            done=False,
            wall_time=wall_time,
        )
        self._episode_history.append(record)

        # Done?
        done = self._step_count >= self.max_steps
        truncated = done

        # Build observation (combine terminal buffer + system state)
        sys_state = self._get_system_state() if self._step_count % 5 == 0 else ""
        obs_text = f"{self._terminal_buffer[-1500:]} {sys_state}"
        obs = self._encode_text(obs_text)

        info = {
            "action_name": action_def["name"],
            "command": command,
            "stdout": stdout[:300],
            "stderr": stderr[:300],
            "return_code": rc,
            "wall_time": wall_time,
            "cumulative_reward": self._cumulative_reward,
            "step": self._step_count,
        }

        if done:
            info["episode_rewards"] = self._episode_rewards
            info["episode_mean_reward"] = (
                sum(self._episode_rewards) / len(self._episode_rewards)
                if self._episode_rewards
                else 0.0
            )

        if self.render_mode == "human":
            self._render_step(record)

        return obs, reward, False, truncated, info

    def _render_step(self, record: StepRecord) -> None:
        """Pretty-print step to console."""
        arrow = "+" if record.reward > 0 else "-" if record.reward < 0 else "="
        print(
            f"  [{record.timestep:>3}] {arrow} {record.action_name:<16} "
            f"reward={record.reward:>+6.1f}  rc={record.command[:50]}"
        )

    def get_episode_history(self) -> List[StepRecord]:
        return list(self._episode_history)

    def get_cumulative_reward(self) -> float:
        return self._cumulative_reward
