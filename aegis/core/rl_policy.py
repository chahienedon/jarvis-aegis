"""BIGPICKLE model integration as the RL policy network.

Binds the free BIGPICKLE model (opencode/big-pickle) as the decision-making
policy for the Aegis RL environment.  Supports both streaming and non-streaming
inference through an OpenAI-compatible endpoint.

Architecture:
    1. The agent observes system state (terminal output).
    2. A prompt is assembled asking BIGPICKLE to pick the best action.
    3. The model's text response is parsed into an action index.
    4. The action is executed in the WSL2 environment.
    5. Rewards are accumulated; the reflection loop uses these to propose
       self-modifications.

Streaming:
    Uses ``aiohttp`` SSE streaming so the RL system can read the model's
    output token-by-token and make real-time decisions before the full
    response is complete.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.rl_policy")

try:
    import aiohttp

    AIOHTTP_AVAILABLE = True
except ImportError:
    aiohttp = None  # type: ignore
    AIOHTTP_AVAILABLE = False


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

@dataclass
class BigPickleConfig:
    """Connection parameters for the BIGPICKLE model endpoint."""

    base_url: str = "http://localhost:11434"
    model: str = "bigpickle"
    api_key: str = ""
    timeout: int = 60
    temperature: float = 0.3
    max_tokens: int = 512

    @classmethod
    def from_env(cls) -> "BigPickleConfig":
        """Load config from environment variables with sane defaults."""
        return cls(
            base_url=os.environ.get("BIGPICKLE_BASE_URL", cls.base_url),
            model=os.environ.get("BIGPICKLE_MODEL", cls.model),
            api_key=os.environ.get("BIGPICKLE_API_KEY", cls.api_key),
            timeout=int(os.environ.get("BIGPICKLE_TIMEOUT", str(cls.timeout))),
            temperature=float(os.environ.get("BIGPICKLE_TEMPERATURE", str(cls.temperature))),
            max_tokens=int(os.environ.get("BIGPICKLE_MAX_TOKENS", str(cls.max_tokens))),
        )


# --------------------------------------------------------------------------- #
# Action prompt templates
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = (
    "You are the AEGIS RL agent policy network. You observe a WSL2 Linux "
    "terminal and choose the best CLI action to gather information or make "
    "progress. You must respond with ONLY a JSON object:\n"
    '{"action": <int>, "reasoning": "<short explanation>"}\n\n'
    "Available actions:\n"
    "{action_list}\n\n"
    "Rules:\n"
    "- Choose actions that maximize information gain.\n"
    "- Avoid repeating the same action twice in a row.\n"
    "- Prefer safe (read-only) actions unless a write is clearly needed.\n"
    "- If the system seems healthy, explore different subsystems.\n"
    "- Always respond with valid JSON only. No prose."
)

ACTION_LIST_TEMPLATE = "{idx}: {name} ({risk}) — {template}"


# --------------------------------------------------------------------------- #
# BIGPICKLE Policy Network
# --------------------------------------------------------------------------- #

class BigPicklePolicy:
    """RL policy network backed by the BIGPICKLE model.

    This class wraps the BIGPICKLE model's OpenAI-compatible API to provide
    ``select_action()`` for the RL environment.
    """

    def __init__(
        self,
        config: Optional[BigPickleConfig] = None,
        action_space_size: int = 25,
    ) -> None:
        self.config = config or BigPickleConfig.from_env()
        self.action_space_size = action_space_size
        self._session: Optional["aiohttp.ClientSession"] = None
        self._last_response: str = ""
        self._streaming_tokens: List[str] = []
        self._headers = self._build_headers()

    def _build_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    @property
    def _api_url(self) -> str:
        base = self.config.base_url.rstrip("/")
        return f"{base}/chat/completions"

    # ------------------------------------------------------------------ #
    # Synchronous interface (for non-async training loops)
    # ------------------------------------------------------------------ #
    def select_action(
        self,
        observation: str,
        available_actions: List[Dict[str, Any]],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> int:
        """Pick the best action given current observation.

        Falls back to random selection on any connection failure.
        """
        import random

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # We're inside an async context; use sync wrapper
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                future = pool.submit(
                    asyncio.run,
                    self._async_select_action(observation, available_actions, history),
                )
                result = future.result(timeout=self.config.timeout + 5)
                return result
        else:
            return asyncio.run(
                self._async_select_action(observation, available_actions, history)
            )

    async def _async_select_action(
        self,
        observation: str,
        available_actions: List[Dict[str, Any]],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> int:
        """Async implementation of action selection with streaming support."""
        import random

        # Build action list
        action_lines = []
        for i, a in enumerate(available_actions):
            action_lines.append(
                ACTION_LIST_TEMPLATE.format(
                    idx=i,
                    name=a["name"],
                    risk=a["risk"],
                    template=a.get("template", "")[:60],
                )
            )
        action_list_str = "\n".join(action_lines)

        system = SYSTEM_PROMPT.format(action_list=action_list_str)

        # Build user message with history context
        user_msg = f"Current terminal state:\n```\n{observation[-2000:]}\n```"
        if history:
            recent = history[-5:]
            history_block = "\n".join(
                f"Step {h.get('step', '?')}: {h.get('action_name', '?')} -> "
                f"reward={h.get('reward', 0):+.1f}"
                for h in recent
            )
            user_msg = f"Recent history:\n{history_block}\n\n{user_msg}"

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ]

        # Attempt streaming first, fallback to non-streaming
        if AIOHTTP_AVAILABLE:
            try:
                result = await self._streaming_generate(messages)
                return result
            except Exception as exc:
                logger.warning("Streaming failed, falling back to non-streaming: %s", exc)
                try:
                    return await self._nonstreaming_generate(messages)
                except Exception as exc2:
                    logger.error("Both inference modes failed: %s", exc2)
                    return random.randint(0, self.action_space_size - 1)
        else:
            logger.warning("aiohttp not available; returning random action")
            return random.randint(0, self.action_space_size - 1)

    async def _streaming_generate(self, messages: List[Dict[str, str]]) -> int:
        """Stream tokens from BIGPICKLE and parse action from partial output."""
        import random

        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": True,
        }

        self._streaming_tokens = []
        full_response = ""

        timeout = aiohttp.ClientTimeout(total=self.config.timeout)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                self._api_url, json=payload, headers=self._headers
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(f"BIGPICKLE API error {resp.status}: {body[:300]}")

                async for line in resp.content:
                    line_str = line.decode("utf-8", errors="replace").strip()
                    if not line_str or not line_str.startswith("data: "):
                        continue
                    data_str = line_str[6:]
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        token = delta.get("content", "")
                        if token:
                            full_response += token
                            self._streaming_tokens.append(token)
                    except json.JSONDecodeError:
                        continue

        self._last_response = full_response
        return self._parse_action(full_response)

    async def _nonstreaming_generate(self, messages: List[Dict[str, str]]) -> int:
        """Non-streaming fallback for BIGPICKLE inference."""
        import random

        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": False,
        }

        timeout = aiohttp.ClientTimeout(total=self.config.timeout)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                self._api_url, json=payload, headers=self._headers
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(f"BIGPICKLE API error {resp.status}: {body[:300]}")
                data = await resp.json()

        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        self._last_response = content
        return self._parse_action(content)

    @staticmethod
    def _parse_action(response: str) -> int:
        """Extract the action index from BIGPICKLE's JSON response."""
        import random

        # Try to find JSON object in response
        json_match = re.search(r"\{[^{}]*\"action\"\s*:\s*(\d+)[^{}]*\}", response)
        if json_match:
            try:
                return int(json_match.group(1))
            except ValueError:
                pass

        # Try full JSON parse
        try:
            data = json.loads(response.strip())
            if "action" in data:
                return int(data["action"])
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

        # Fallback: find any integer in the response
        numbers = re.findall(r"\d+", response)
        if numbers:
            return int(numbers[0]) % 25

        logger.warning("Could not parse action from response: %s", response[:200])
        return random.randint(0, 24)

    # ------------------------------------------------------------------ #
    # Streaming data access
    # ------------------------------------------------------------------ #
    def get_streaming_tokens(self) -> List[str]:
        """Return the list of tokens received from the last streaming call."""
        return list(self._streaming_tokens)

    def get_last_response(self) -> str:
        return self._last_response

    async def generate_improvement_prompt(
        self, reward_history: List[float], episode_count: int
    ) -> str:
        """Ask BIGPICKLE to analyze reward history and suggest code improvements.

        This is used by the reflection loop in rl_self_mod.py.
        """
        avg_reward = sum(reward_history) / len(reward_history) if reward_history else 0
        recent_5 = reward_history[-5:] if reward_history else []
        recent_avg = sum(recent_5) / len(recent_5) if recent_5 else 0

        prompt = (
            f"RL Training Analysis (episode {episode_count}):\n"
            f"Average reward: {avg_reward:.2f}\n"
            f"Recent 5 episodes avg: {recent_avg:.2f}\n"
            f"Reward trend: {'improving' if recent_avg > avg_reward else 'declining or flat'}\n\n"
            "Analyze the reward history and propose ONE specific improvement to the "
            "Aegis RL environment code (rl_env.py) or the reward function. "
            "Return ONLY a fenced ```python code block with the improved code, "
            "or a brief explanation of what to change if a full rewrite is not needed."
        )
        messages = [
            {"role": "system", "content": "You are an RL optimization expert."},
            {"role": "user", "content": prompt},
        ]

        if AIOHTTP_AVAILABLE:
            payload = {
                "model": self.config.model,
                "messages": messages,
                "temperature": 0.5,
                "max_tokens": 1024,
                "stream": False,
            }
            try:
                timeout = aiohttp.ClientTimeout(total=self.config.timeout)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(
                        self._api_url, json=payload, headers=self._headers
                    ) as resp:
                        data = await resp.json()
                        return data.get("choices", [{}])[0].get("message", {}).get("content", "")
            except Exception as exc:
                logger.error("Improvement prompt failed: %s", exc)

        return f"Average reward is {avg_reward:.2f}. Consider expanding the action space or adjusting reward weights."
