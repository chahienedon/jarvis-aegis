"""Headless Mode — non-interactive JSON output for CI/CD and automation.

Inspired by Claude Code's `-p --output-format json` and Codex's `codex exec --json`.
Provides structured JSON output for scripted/automated usage.

Usage:
    from core.headless import HeadlessRunner
    runner = HeadlessRunner(base_dir)
    result = await runner.run("Fix the login bug", output_format="json")
    print(result)  # {"status": "success", "output": "...", "session_id": "...", "cost_usd": 0.0}
"""

from __future__ import annotations

import json
import logging
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.headless")


@dataclass
class HeadlessResult:
    status: str = "success"
    output: str = ""
    error: str = ""
    session_id: str = ""
    model: str = ""
    provider: str = ""
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    turns: int = 0
    duration_seconds: float = 0.0
    tools_used: List[str] = None
    plan: Optional[Dict[str, Any]] = None

    def __post_init__(self):
        if self.tools_used is None:
            self.tools_used = []

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), default=str)

    def to_text(self) -> str:
        if self.status == "success":
            return self.output
        return f"Error: {self.error}"


class HeadlessRunner:
    """Runs tasks in non-interactive headless mode with JSON output."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)

    async def run(self, task: str, output_format: str = "json",
                  max_turns: int = 50, permission_mode: str = "default",
                  model: Optional[str] = None, system: Optional[str] = None,
                  on_token: Any = None) -> HeadlessResult:
        start = time.time()
        try:
            from core.brain import AegisBrain
            from core.config import load_config
            config = load_config(str(self.base_dir))
            brain = AegisBrain(config)
            result_output = ""
            tools_used = []
            turns = 0
            for turn in range(max_turns):
                turns = turn + 1
                response = await brain.handle_request(task, system=system)
                result_output = response.output if hasattr(response, "output") else str(response)
                if hasattr(response, "tool_module") and response.tool_module:
                    tools_used.append(response.tool_module)
                if hasattr(response, "success") and not response.success:
                    return HeadlessResult(
                        status="error",
                        error=result_output,
                        turns=turns,
                        duration_seconds=time.time() - start,
                        tools_used=tools_used,
                    )
                break
            elapsed = time.time() - start
            result = HeadlessResult(
                status="success",
                output=result_output,
                session_id=getattr(brain, "session_id", ""),
                model=getattr(brain, "model", "unknown"),
                provider=getattr(brain, "provider", "unknown"),
                turns=turns,
                duration_seconds=round(elapsed, 2),
                tools_used=tools_used,
            )
            if output_format == "json":
                print(result.to_json())
            elif output_format == "jsonl":
                print(result.to_jsonl())
            else:
                print(result.to_text())
            return result
        except Exception as exc:
            elapsed = time.time() - start
            result = HeadlessResult(
                status="error",
                error=str(exc),
                duration_seconds=round(elapsed, 2),
            )
            if output_format == "json":
                print(result.to_json())
            else:
                print(f"Error: {exc}", file=sys.stderr)
            return result
