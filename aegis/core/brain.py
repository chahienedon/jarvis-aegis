"""The Aegis "brain": local-LLM reasoning, tool synthesis, and self-healing.

This module is the orchestration core of Aegis. It talks to a **local Ollama**
server (default model ``qwen2.5-coder:7b``) to:

* synthesize a small, self-contained Python helper that solves a natural-language
  system-administration task,
* execute that helper in a sandboxed subprocess via :mod:`core.executor`,
* feed any traceback back to the model and retry — the **self-healing loop** —
  up to ``config.executor.max_correction_attempts`` times, and
* on success, persist the working helper as a reusable tool (via
  :class:`core.tools_mgr.ToolsManager`) and register it in
  :class:`core.memory.Memory` so future, similar requests can reuse it instead
  of regenerating.

All network calls to Ollama are asynchronous (``aiohttp``). The heavy import is
guarded so this module imports cleanly even when ``aiohttp`` is not installed;
the network-dependent methods raise :class:`BrainError` with clear guidance in
that case.

Example:
    >>> from core.config import Config
    >>> from core.tools_mgr import ToolsManager
    >>> from core.memory import Memory
    >>> cfg = Config.load()                                   # doctest: +SKIP
    >>> brain = Brain(cfg, ToolsManager(cfg.tools_path()),    # doctest: +SKIP
    ...               Memory(cfg.memory_path()))
    >>> import asyncio                                        # doctest: +SKIP
    >>> asyncio.run(brain.handle_request("report free disk space"))  # doctest: +SKIP
"""

from __future__ import annotations

import ast
import asyncio
import keyword
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import Config
from core.executor import ExecutionResult, execute_code
from core.memory import (
    Memory,
    ToolRecord,
    SessionLog,
    SessionEntry,
    VersionStore,
    DailyDigest,
    ExperienceStore,
    Experience,
    _now_iso,
)
from core.tools_mgr import ToolsManager

try:  # aiohttp is required for live operation but optional at import time.
    import aiohttp

    AIOHTTP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without the dependency.
    aiohttp = None  # type: ignore[assignment]
    AIOHTTP_AVAILABLE = False


__all__ = [
    "Brain",
    "BrainError",
    "GeneratedTool",
    "RequestResult",
    "AIOHTTP_AVAILABLE",
]

_logger = logging.getLogger("aegis.brain")

# --------------------------------------------------------------------------- #
# Tunables (module-level so they are easy to find and adjust).
# --------------------------------------------------------------------------- #

#: Minimum memory-search score (token overlap) required to reuse a cached tool
#: instead of synthesizing a new one. Reuse is additionally validated by
#: actually running the cached tool, so a false positive degrades gracefully.
_REUSE_SCORE_THRESHOLD: float = 0.6

#: Words ignored when deriving tags / slugs from a request.
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "your", "you",
        "please", "into", "onto", "over", "under", "about", "using", "use",
        "get", "show", "list", "make", "find", "give", "want", "need", "have",
        "all", "any", "current", "system", "please",
    }
)

#: First fenced ```python … ``` block (language tag and newline optional).
_CODE_BLOCK_RE = re.compile(
    r"```[ \t]*(?:python|py)?[ \t]*\r?\n?(.*?)```",
    re.DOTALL | re.IGNORECASE,
)

#: The immutable part of the system prompt describing Aegis's role.
_SYSTEM_ROLE = (
    "You are Aegis, an offline-first AI agent and system-administration engine.\n\n"
    "**Execution Model:**\n"
    "Write small, self-contained Python 3 scripts. Use pathlib, shutil, platform, "
    "subprocess, os, psutil. Never require interactive input. Print human-readable results.\n\n"
    "**Return Format:**\n"
    "Return exactly one fenced ```python code block and nothing else."
)


# --------------------------------------------------------------------------- #
# Exceptions & data transfer objects.
# --------------------------------------------------------------------------- #
class BrainError(Exception):
    """Raised when the local model cannot be reached or returns unusable output.

    The message is written to be actionable for an operator (for example, it
    tells them to start ``ollama serve`` and pull the model when the server is
    unreachable).
    """


@dataclass
class GeneratedTool:
    """A freshly synthesized helper produced by the model.

    Attributes:
        module_name: Identifier-safe module stem (imported as
            ``tools.<module_name>``), typically derived from the function name.
        function_name: Name of the single top-level function the module exposes
            (may be empty if the model failed to define one).
        code: Full module source — the function plus any imports and a
            ``__main__`` block that prints the result to stdout.
        description: One-line human description (first docstring line if any).
    """

    module_name: str
    function_name: str
    code: str
    description: str


@dataclass
class RequestResult:
    """Outcome of a single :meth:`Brain.handle_request` invocation.

    Attributes:
        task: The original natural-language request.
        success: True iff the task was solved (either by reuse or synthesis).
        output: Final stdout from the successful run, or an explanation string.
        tool_module: Module name of the tool that solved it, if any.
        tool_function: Function name of the tool that solved it, if any.
        attempts: Number of execution attempts made (``1 + corrections``); ``0``
            if the model could not even be reached to synthesize code.
        saved_tool_path: Absolute path to the persisted tool file, if saved.
        error: Human-readable failure reason when ``success`` is False.
    """

    task: str
    success: bool
    output: str
    tool_module: Optional[str]
    tool_function: Optional[str]
    attempts: int
    saved_tool_path: Optional[str]
    error: Optional[str]


# --------------------------------------------------------------------------- #
# Brain.
# --------------------------------------------------------------------------- #
class Brain:
    """Coordinates the local LLM, the executor, tool storage, and memory.

    The brain owns no global state beyond the objects handed to it, so it is
    safe to construct one per process (as ``main.py`` does) or one per request.
    """

    def __init__(
        self,
        config: Config,
        tools_manager: ToolsManager,
        memory: Memory,
    ) -> None:
        """Initialize the brain with its collaborators.

        Args:
            config: Fully-resolved Aegis configuration.
            tools_manager: Manager used to render the tool catalogue and to
                persist newly-synthesized tools.
            memory: Local JSON-backed index of synthesized tools, used for reuse
                lookups and registration.
        """
        self.config = config
        self.tools_manager = tools_manager
        self.memory = memory
        self._logger = _logger

        # Initialize persistence subsystems.
        self.session_log = SessionLog(config.session_log_path())
        self.version_store = VersionStore(config.tool_versions_path())
        self.daily_digest = DailyDigest(config.digest_dir_path())
        self.experience_store = ExperienceStore(config.experience_path())

        # The active local model backend (Ollama or an OpenAI-compatible server),
        # chosen at runtime via `aegis model ...`. Built once per Brain.
        try:
            from core.providers import build_provider

            self.provider = build_provider(config)
            self._provider_error: Optional[str] = None
        except Exception as exc:  # ProviderError or import failure
            self.provider = None
            self._provider_error = str(exc)
            self._logger.warning("LLM provider unavailable: %s", exc)

        # Provider failover manager (auto-starts Ollama, switches on failure).
        try:
            from core.provider_manager import ProviderManager
            self.provider_manager = ProviderManager(config)
        except Exception as exc:
            self.provider_manager = None
            self._logger.debug("ProviderManager unavailable: %s", exc)

    # ------------------------------------------------------------------ #
    # Local model transport (delegated to core.providers).
    # ------------------------------------------------------------------ #
    async def health_check(self) -> bool:
        """Check whether the active local model backend is reachable.

        Delegates to the configured provider (Ollama or an OpenAI-compatible
        local server). Never raises: any error yields ``False``.

        Returns:
            True if the backend responded, otherwise False.
        """
        if self.provider is None and self.provider_manager is None:
            self._logger.warning("No LLM provider available: %s", self._provider_error)
            return False
        if self.provider is not None:
            return await self.provider.health()
        if self.provider_manager is not None:
            return await self.provider_manager.health()
        return False

    async def auto_start_ollama(self) -> bool:
        """Try to start Ollama server if it's not running."""
        if self.provider_manager is not None:
            return await self.provider_manager.auto_start_ollama()
        return False

    def list_providers(self) -> List[Dict[str, Any]]:
        """List all configured providers with health status."""
        if self.provider_manager is not None:
            return self.provider_manager.list_providers()
        return []

    def set_active_provider(self, name: str) -> bool:
        """Manually switch to a specific provider by name."""
        if self.provider_manager is not None:
            ok = self.provider_manager.set_active(name)
            if ok:
                # Also sync model.json so /api/status picks up the change
                try:
                    from core.providers import ModelSelection
                    pc = self.provider_manager._providers.get(name)
                    selection = ModelSelection(
                        provider=name or None,
                        model=pc.model if pc else None,
                    )
                    selection.save(self.config.base_dir)
                except Exception:
                    pass
            return ok
        return False

    def get_active_provider_name(self) -> str:
        """Get the name of the currently active provider."""
        if self.provider_manager is not None:
            return self.provider_manager.get_active_name()
        if self.provider is not None:
            from core.providers import ModelSelection
            sel = ModelSelection.load(self.config.base_dir)
            return sel.provider if sel else "ollama"
        return "none"

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        """Send a single prompt to the active local model and return its text.

        The concrete backend (Ollama or an OpenAI-compatible local server) is
        chosen at runtime via ``aegis model ...``; see :mod:`core.providers`.

        If all providers fail, tries to auto-start Ollama as a last resort.

        Args:
            prompt: The user/task prompt.
            system: Optional system prompt establishing the model's role.

        Returns:
            The model's completion text.

        Raises:
            BrainError: If no provider is available, or the backend cannot be
                reached / returns an error / a malformed payload.
        """
        if self.provider is None and self.provider_manager is None:
            raise BrainError(self._provider_error or "No LLM provider is configured.")

        from core.providers import ProviderError

        # Try the primary provider first.
        if self.provider is not None:
            try:
                return await self.provider.generate(prompt, system)
            except ProviderError as exc:
                self._logger.warning("Primary provider failed: %s", exc)
                # Fall through to failover manager.
                if self.provider_manager is not None:
                    self._logger.info("Attempting failover...")
                    try:
                        return await self.provider_manager.generate(prompt, system)
                    except Exception as exc2:
                        self._logger.warning("Failover also failed: %s", exc2)
                        # Last resort: try auto-starting Ollama
                        await self.auto_start_ollama()
                        raise BrainError(
                            f"All providers failed. Last error: {exc2}\n"
                            f"Tried auto-starting Ollama — please check your provider settings."
                        ) from exc2
                raise BrainError(str(exc)) from exc

        # No primary provider — use failover manager directly.
        if self.provider_manager is not None:
            try:
                return await self.provider_manager.generate(prompt, system)
            except Exception as exc:
                self._logger.warning("Provider manager failed: %s", exc)
                await self.auto_start_ollama()
                raise BrainError(
                    f"All providers failed: {exc}"
                ) from exc

        raise BrainError(self._provider_error or "No LLM provider is configured.")

    async def generate_stream(self, prompt: str, system: Optional[str] = None):
        """Stream tokens from the active provider.
        
        Yields (event_type, content) tuples from the provider's streaming API.
        Falls back to provider_manager if the primary provider lacks streaming.
        """
        if self.provider is None and self.provider_manager is None:
            raise BrainError(self._provider_error or "No LLM provider is configured.")

        # Check if the active provider supports streaming
        provider = self.provider
        if provider is not None and hasattr(provider, "generate_stream"):
            async for item in provider.generate_stream(prompt, system):
                yield item
            return

        # Fallback: use provider_manager's streaming if available
        if self.provider_manager is not None and hasattr(self.provider_manager, "generate_stream"):
            async for item in self.provider_manager.generate_stream(prompt, system):
                yield item
            return

        # Last resort: call generate() once and yield the whole text as one token
        text = await self.generate(prompt, system)
        yield ("token", text)

    # ------------------------------------------------------------------ #
    # Prompt construction.
    # ------------------------------------------------------------------ #
    def build_system_prompt(self) -> str:
        """Compose the system prompt from Aegis's role plus the tool catalogue.

        Returns:
            A system prompt string that includes a rendered catalogue of the
            currently-available synthesized tools (or a placeholder when none
            exist yet).
        """
        try:
            catalogue = self.tools_manager.render_available_functions()
        except Exception as exc:  # pragma: no cover - defensive.
            self._logger.warning("Could not render tool catalogue: %s", exc)
            catalogue = ""
        catalogue = (catalogue or "").strip() or "(no tools synthesized yet)"
        governance = self._governance_block()
        return (
            f"{_SYSTEM_ROLE}\n\n"
            + (f"{governance}\n\n" if governance else "")
            + "Reusable helper tools already available to you — import them with "
            "`from tools.<module> import <function>` rather than re-implementing "
            "what they already do:\n"
            f"{catalogue}"
        )

    def _governance_block(self) -> str:
        """Knowledge + rules + constraints to inject into the system prompt."""
        try:
            from core.policy import GovernanceStore

            return GovernanceStore.for_base(self.config.base_dir).prompt_block()
        except Exception as exc:  # pragma: no cover - governance is optional
            self._logger.debug("Governance block unavailable: %s", exc)
            return ""

    def _synthesis_prompt(self, task: str) -> str:
        """Build the user prompt that asks the model to synthesize a tool."""
        task_lower = task.lower()
        is_programming = any(w in task_lower for w in [
            "program", "app", "gui", " tkinter", "pygame", "web app", "website",
            "calculator", "editor", "game", "chat", "dashboard", "interface",
            "create a", "build a", "make a", "اكتب", "ابرمج", "أنشئ"
        ])
        
        base_rules = (
            "Rules:\n"
            "1. Define exactly ONE top-level function with a descriptive name "
            "and a Google-style docstring.\n"
            "2. Keep it cross-platform; prefer the standard library, and use "
            "`psutil` only when it is genuinely needed.\n"
            "3. Import every module you use at the top of the script. The script "
            "runs entirely on its own, so do NOT reference helpers you have not "
            "imported or defined in this same script.\n"
            "4. PREFER reusing the helper tools listed in the system prompt over "
            "re-implementing them: import them with "
            "`from tools.<module> import <function>` when one clearly fits.\n"
            "5. Do NOT read command-line arguments or prompt for input.\n"
            '6. Under `if __name__ == "__main__":`, call the function and print '
            "its result(s) to stdout in a human-readable form.\n"
            "7. Do NOT wrap the body in a broad try/except that hides failures. "
            "If the task cannot be completed, let the exception propagate (or "
            "raise a clear one) so it surfaces as a traceback — never catch an "
            "error, print a message, and exit successfully. Validate only "
            "genuinely expected, benign conditions.\n"
            "8. Return ONLY a single fenced ```python code block, with no prose "
            "before or after it.\n"
            "9. For browser automation: use selenium or pyautogui. Import them at "
            "the top. Handle timeouts gracefully.\n"
            "10. For web search: use duckduckgo_search. Import it at the top.\n"
            "11. For system monitoring: use psutil. Import it at the top.\n"
            "12. For file analysis: use pathlib. Import it at the top.\n"
            "13. For data processing: use built-in json, csv, or statistics modules.\n"
            "14. For window management: use tools.window_control (list_windows, "
            "close_window, minimize_window, maximize_window, resize_window, etc.).\n"
            "15. For image analysis/OCR: use tools.image_vision (describe_image, "
            "extract_text, analyze_image). Works with Ollama llava or Groq vision.\n"
            "16. When chaining multiple steps, use sequential function calls within "
            "the script. Print results from each step clearly labeled.\n"
            "17. Only generate tools with REAL logic worth reusing. Trivial one-liners "
            "or simple Q&A will NOT be saved. Include imports, functions, error handling, "
            "and meaningful processing to create reusable tools."
        )
        
        if is_programming:
            programming_rules = (
                "\n\n18. For PROGRAMMING TASKS (apps, GUIs, games, tools, calculators, etc.): "
                "Generate a COMPLETE, RUNNABLE program. Include the full implementation "
                "with all classes, methods, and UI code. Use `if __name__ == '__main__':` "
                "to launch the app. For GUI apps (tkinter, pygame), include the mainloop(). "
                "Save the file to the tools/ directory. The program should be self-contained "
                "and ready to run with `python tools/<filename>.py`."
            )
            return (
                f"Task to solve:\n{task}\n\n"
                f"Write a COMPLETE, self-contained Python 3 program that performs this task.\n"
                f"{base_rules}{programming_rules}"
            )
        
        return (
            f"Task to solve:\n{task}\n\n"
            "Write ONE self-contained Python 3 script that performs this task.\n"
            f"{base_rules}"
        )

    def _correction_prompt(self, code: str, error: str, task: str) -> str:
        """Build the user prompt that asks the model to fix failing code."""
        return (
            "A Python script you generated failed when executed. Fix it so it "
            "runs cleanly and completes the task.\n\n"
            f"Original task:\n{task}\n\n"
            "Failing script:\n```python\n"
            f"{code}\n```\n\n"
            "Error output / traceback:\n```\n"
            f"{error.strip()}\n```\n\n"
            "Return the COMPLETE corrected script as a single fenced ```python "
            "code block. Keep the single top-level function design and keep "
            'printing results to stdout under `if __name__ == "__main__":`. '
            "Import every module you use, and do NOT hide errors behind a broad "
            "try/except — let genuine failures raise. Return no prose."
        )

    # ------------------------------------------------------------------ #
    # Synthesis & correction.
    # ------------------------------------------------------------------ #
    async def synthesize_tool(self, task: str, context: Optional[str] = None) -> GeneratedTool:
        """Ask the model to synthesize a self-contained helper for ``task``.

        Args:
            task: Natural-language description of the work to perform.
            context: Optional previous conversation context for resuming sessions.

        Returns:
            A :class:`GeneratedTool` with the parsed code, a derived module
            name, the top-level function name, and a one-line description.

        Raises:
            BrainError: If the model cannot be reached or returns no usable
                code block.
        """
        system = self.build_system_prompt()
        prompt = self._synthesis_prompt(task)
        if context:
            prompt = f"{context}\n\n{prompt}"
        raw = await self.generate(prompt, system=system)
        code = self._extract_code_block(raw)
        if not code.strip():
            raise BrainError(
                "The model returned an empty response with no Python code block."
            )

        func_name, docstring = self._extract_function_meta(code)
        if func_name:
            module_name = self._sanitize_module_name(func_name)
        else:
            self._logger.warning(
                "Synthesized code exposed no top-level function; "
                "deriving a name from the task."
            )
            module_name = self._sanitize_module_name(self._slug_from_task(task))

        description = self._first_line(docstring) or (
            f"Auto-generated Aegis tool for: {task}".strip()
        )
        return GeneratedTool(
            module_name=module_name,
            function_name=func_name or module_name,
            code=code,
            description=description,
        )

    async def correct_code(self, code: str, error: str, task: str) -> str:
        """Send failing code plus its traceback back to the model for repair.

        Args:
            code: The full module source that failed.
            error: The captured stderr / traceback text.
            task: The original task (kept in-context for the model).

        Returns:
            The corrected full module source (fenced block parsed out).

        Raises:
            BrainError: If the model cannot be reached or returns no code block.
        """
        system = self.build_system_prompt()
        raw = await self.generate(
            self._correction_prompt(code, error, task), system=system
        )
        corrected = self._extract_code_block(raw)
        if not corrected.strip():
            raise BrainError(
                "The model returned no corrected Python code block."
            )
        return corrected

    @staticmethod
    def _same_code(a: str, b: str) -> bool:
        """Return ``True`` if two code strings are equal ignoring trailing
        whitespace and surrounding blank lines.

        Used by the self-healing loop to detect a *stalled* repair — when a
        correction attempt hands back the previous code unchanged.
        """

        def _norm(text: str) -> str:
            return "\n".join(
                line.rstrip() for line in text.strip().splitlines()
            )

        return _norm(a) == _norm(b)

    @staticmethod
    def _should_save_tool(task: str, code: str, generated: "GeneratedTool") -> bool:
        """Decide whether a generated tool is worth persisting.

        Filters out trivial Q&A, simple calculations, greetings, and
        one-off scripts that are unlikely to be reused.

        Returns True if the tool has real logic worth reusing.
        """
        lines = code.strip().splitlines()

        # Filter out very short scripts.
        meaningful_lines = [
            l for l in lines
            if l.strip() and not l.strip().startswith("#") and not l.strip().startswith('"""')
        ]
        if len(meaningful_lines) < 6:
            return False

        # Filter out trivial questions / Q&A style tasks.
        trivial_patterns = [
            r"^what\s+is\s+\d",
            r"^what\s+is\s+\d+\s*[\+\-\*\/]",
            r"^calculate\s+\d",
            r"^compute\s+\d",
            r"^how\s+many\s+(characters|words|letters)",
            r"^convert\s+\d+",
            r"^what\s+(day|month|year|time|date)",
            r"^tell\s+me\s+(a\s+joke|about)",
            r"^who\s+(is|was|are|were)\s+",
            r"^define\s+",
            r"^translate\s+",
            r"^summarize\s+",
            r"^explain\s+",
            r"^hello",
            r"^hi\b",
            r"^thanks",
            r"^thank\s+you",
            r"^what\s+is\s+\d+\s*[x\*\+\-\/]\s*\d+",
            r"^what\s+is\s+\d+\s+plus\s+\d+",
            r"^what\s+is\s+\d+\s+times\s+\d+",
            r"^what\s+is\s+\d+\s+minus\s+\d+",
            r"^what\s+is\s+\d+\s+divided\s+by\s+\d+",
            r"^multiply\s+\d+",
            r"^add\s+\d+",
            r"^subtract\s+\d+",
            r"^divide\s+\d+",
            r"^sum\s+of\s+\d+",
        ]
        task_lower = task.lower().strip()
        import re
        for pattern in trivial_patterns:
            if re.match(pattern, task_lower):
                return False

        # Filter out scripts that are just print statements.
        non_print_lines = [
            l for l in meaningful_lines
            if not l.strip().startswith("print(")
        ]
        if len(non_print_lines) < 3:
            return False

        # Filter out scripts with no imports or function definitions.
        has_import = any(
            l.strip().startswith("import ") or l.strip().startswith("from ")
            for l in lines
        )
        has_func = any(
            l.strip().startswith("def ") or l.strip().startswith("async def ")
            for l in lines
        )
        if not has_import and not has_func:
            return False

        # Filter out scripts that are just subprocess calls with no logic.
        if len(meaningful_lines) < 8:
            has_control = any(
                kw in code
                for kw in ["if ", "for ", "while ", "try:", "with ", "def ", "class "]
            )
            if not has_control:
                return False

        # Filter out scripts that are just simple math/print (e.g. compute_sum).
        # If the script only prints a single number or result, it's trivial.
        if has_func and not has_import:
            # Has functions but no imports — likely trivial.
            return False

        return True

    # ------------------------------------------------------------------ #
    # The self-healing orchestration loop.
    # ------------------------------------------------------------------ #
    async def handle_request(
        self,
        request: str,
        approval_fn: Callable[[str], str] = input,
        parent_session_id: Optional[str] = None,
        on_step: Optional[Callable[[str, str], None]] = None,
        plan_mode: bool = False,
    ) -> RequestResult:
        """Solve ``request`` end-to-end, self-correcting failing code.

        The pipeline is:

        1. Search memory for a strong match and, if found, reuse the cached tool
           (validated by actually running it) before synthesizing anew.
        2. Otherwise synthesize a fresh tool with :meth:`synthesize_tool`.
        3. Execute it via :func:`core.executor.execute_code`. On failure with a
           traceback, call :meth:`correct_code` and retry, up to
           ``config.executor.max_correction_attempts`` corrections.
        4. On success, persist the working code with
           :meth:`ToolsManager.save_tool` and register a
           :class:`~core.memory.ToolRecord`.
        5. Return a fully-populated :class:`RequestResult`.

        Args:
            request: The natural-language task to solve.
            approval_fn: Callable used by the executor to gate destructive code;
                passed straight through. Defaults to :func:`input`.
            on_step: Optional callback ``on_step(name, detail)`` called at each
                pipeline stage for real-time UI feedback.  Known step names:
                ``searching_memory``, ``reused_memory``, ``synthesizing``,
                ``executing``, ``correcting``, ``persisting``, ``completed``,
                ``failed``.

        Returns:
            A :class:`RequestResult` describing success or the last error. This
            method does not raise for expected failures (unreachable model,
            repeated execution errors); those are reported via the result.
        """
        import time

        def _step(name: str, detail: str = "") -> None:
            if on_step:
                try:
                    on_step(name, detail)
                except Exception:
                    pass

        self._logger.info("Handling request: %s", request)
        start_time = time.monotonic()
        reused_from_memory = False
        memory_score: Optional[float] = None

        # Plan mode: generate a read-only plan and return without execution.
        if plan_mode:
            _step("plan_mode", "Entering plan mode — analyzing task...")
            try:
                from core.plan_mode import PlanMode
                pm = PlanMode(self.config.base_dir)
                plan = await pm.create_plan(request, self)
                elapsed_ms = int((time.monotonic() - start_time) * 1000)
                summary = f"Plan created: {plan.summary}\n\nSteps:\n"
                for s in plan.steps:
                    summary += f"  {s.id}. [{s.risk}] {s.description}\n"
                summary += f"\nFiles to modify: {', '.join(plan.files_to_modify)}"
                summary += f"\nEstimated time: {plan.estimated_total_seconds}s"
                summary += f"\nConfidence: {plan.confidence:.0%}"
                result = RequestResult(
                    success=True,
                    output=summary,
                    tool_module=None,
                    elapsed_ms=elapsed_ms,
                )
                _step("plan_complete", f"Plan generated in {elapsed_ms}ms")
                return result
            except Exception as exc:
                self._logger.warning("Plan mode failed: %s", exc)
                _step("plan_failed", str(exc))

        # 1. Attempt reuse of a previously-synthesized tool.
        _step("searching_memory", "Searching memory for similar tasks...")
        try:
            reused = await self._try_reuse_from_memory(request, approval_fn)
        except Exception as exc:  # reuse must never break the pipeline.
            self._logger.warning("Tool reuse attempt failed: %s", exc)
            reused = None
        if reused is not None:
            reused_from_memory = True
            _step("reused_memory", f"Reused cached tool: {reused.tool_module or 'unknown'}")
            # Try to get the memory score for logging.
            try:
                matches = self.memory.search(request, top_k=1)
                if matches:
                    memory_score = matches[0][1]
            except Exception:
                pass
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            self._log_session(
                request, reused, elapsed_ms, reused_from_memory, memory_score,
                parent_session_id=parent_session_id,
            )
            _step("completed", f"Reused cached tool in {elapsed_ms}ms")
            return reused

        # 2. Synthesize a new tool.
        _step("synthesizing", "Generating code with LLM...")
        try:
            generated = await self.synthesize_tool(request)
        except BrainError as exc:
            self._logger.error("Synthesis failed: %s", exc)
            _step("failed", f"Synthesis failed: {str(exc)[:120]}")
            result = RequestResult(
                task=request,
                success=False,
                output="",
                tool_module=None,
                tool_function=None,
                attempts=0,
                saved_tool_path=None,
                error=str(exc),
            )
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            self._log_session(request, result, elapsed_ms, False, None,
                              parent_session_id=parent_session_id)
            return result

        # 3. Self-healing execution loop.
        # Detect GUI programs (tkinter, pygame, etc.) — skip execution, just save.
        code_lower = generated.code.lower()
        is_gui = any(kw in code_lower for kw in [
            "import tkinter", "from tkinter", "import pygame", "from pygame",
            "import wx", "from wx", "import pyqt", "from pyqt", "from PyQt",
            "import gi", "mainloop()", "app.mainloop", "root.mainloop",
        ])
        
        if is_gui:
            self._logger.info("GUI program detected — skipping execution, saving directly.")
            _step("persisting", "GUI program detected — saving to tools/")
            if self._should_save_tool(request, generated.code, generated):
                final = self._persist_success(
                    request, generated, generated.code,
                    type('R', (), {'success': True, 'stdout': '[GUI program — saved to tools/ directory. Run with: python tools/' + generated.module_name + '.py]', 'error_text': None})(),
                    1
                )
            else:
                final = RequestResult(
                    task=request,
                    success=True,
                    output="[GUI program saved]",
                    tool_module=generated.module_name,
                    tool_function=generated.function_name,
                    attempts=1,
                    saved_tool_path=None,
                    error=None,
                )
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            self._log_session(request, final, elapsed_ms, False, None,
                              parent_session_id=parent_session_id)
            return final

        max_attempts = 1 + max(0, self.config.executor.max_correction_attempts)
        current_code = generated.code
        attempts = 0
        last_error: Optional[str] = None
        result: Optional[ExecutionResult] = None

        while attempts < max_attempts:
            attempts += 1
            _step("executing", f"Execution attempt {attempts}/{max_attempts}")
            result = await self._run_code(current_code, approval_fn)

            if result.success:
                self._logger.info(
                    "Task solved on attempt %d/%d.", attempts, max_attempts
                )
                break

            if not result.approved:
                last_error = (
                    "Execution was blocked: the operator did not approve a "
                    "potentially destructive command "
                    f"({', '.join(result.matched_keywords) or 'unknown'})."
                )
                self._logger.warning(last_error)
                break

            last_error = result.error_text
            self._logger.warning(
                "Attempt %d/%d failed: %s",
                attempts,
                max_attempts,
                (last_error or "").strip()[:200],
            )

            if attempts < max_attempts:
                previous_code = current_code
                _step("correcting", f"Self-correcting after error on attempt {attempts}")
                try:
                    current_code = await self.correct_code(
                        current_code, last_error, request
                    )
                except BrainError as exc:
                    last_error = f"Self-correction failed: {exc}"
                    self._logger.error(last_error)
                    break

                # Stop early if the model handed back the same code unchanged:
                # re-running it would only reproduce the identical error and
                # waste the remaining attempts.
                if self._same_code(previous_code, current_code):
                    last_error = (
                        "Self-correction stalled: the model returned the same "
                        "code without changes after the error above. Stopping "
                        f"after {attempts} attempt(s) to avoid a futile retry "
                        "loop; a more capable model may be needed for this task."
                    )
                    self._logger.warning(last_error)
                    break

        # 4. Persist on success — but only if the tool is worth saving.
        if result is not None and result.success:
            if self._should_save_tool(request, current_code, generated):
                _step("persisting", f"Saving tool: {generated.module_name}")
                final = self._persist_success(
                    request, generated, current_code, result, attempts
                )
            else:
                self._logger.info(
                    "Tool for '%s' not saved (too trivial or not reusable).",
                    request[:60],
                )
                final = RequestResult(
                    task=request,
                    success=True,
                    output=result.stdout,
                    tool_module=None,
                    tool_function=None,
                    attempts=attempts,
                    saved_tool_path=None,
                    error=None,
                )
        else:
            final = RequestResult(
                task=request,
                success=False,
                output=result.stdout if result is not None else "",
                tool_module=None,
                tool_function=None,
                attempts=attempts,
                saved_tool_path=None,
                error=last_error or "Unknown execution failure.",
            )

        elapsed_ms = int((time.monotonic() - start_time) * 1000)
        self._log_session(request, final, elapsed_ms, False, None,
                          parent_session_id=parent_session_id)
        if final.success:
            _step("completed", f"Done in {elapsed_ms}ms, {attempts} attempt(s)")
        else:
            _step("failed", final.error or "Unknown failure")
        return final

    def _log_session(
        self,
        request: str,
        result: RequestResult,
        elapsed_ms: int,
        reused: bool,
        memory_score: Optional[float],
        parent_session_id: Optional[str] = None,
    ) -> None:
        """Log a completed request to the session log and daily digest."""
        try:
            import uuid

            # Build conversation history for context preservation.
            conversation_history = []
            if parent_session_id:
                # Load previous conversation chain to build history.
                chain = self.session_log.get_conversation_chain(parent_session_id)
                for e in chain:
                    conversation_history.append({"role": "user", "content": e.task})
                    if e.output_preview:
                        conversation_history.append({"role": "assistant", "content": e.output_preview})
            # Add current exchange.
            conversation_history.append({"role": "user", "content": request})
            if result.output:
                conversation_history.append({"role": "assistant", "content": result.output[:500]})

            entry = SessionEntry(
                id=f"s_{uuid.uuid4().hex[:12]}",
                timestamp=_now_iso(),
                task=request,
                success=result.success,
                tool_module=result.tool_module,
                tool_function=result.tool_function,
                attempts=result.attempts,
                execution_time_ms=elapsed_ms,
                output_preview=(result.output or "")[:200],
                error=result.error,
                reused_from_memory=reused,
                memory_score=memory_score,
                conversation_history=conversation_history if conversation_history else None,
                parent_session_id=parent_session_id,
            )
            self.session_log.add(entry)
            self.daily_digest.update_from_session(entry)
        except Exception as exc:  # noqa: BLE001 - logging must never break the pipeline.
            self._logger.debug("Failed to log session: %s", exc)

    # ------------------------------------------------------------------ #
    # Internal helpers.
    # ------------------------------------------------------------------ #
    async def _run_code(
        self,
        code: str,
        approval_fn: Callable[[str], str],
    ) -> ExecutionResult:
        """Run ``code`` in a worker thread so the event loop stays responsive.

        :func:`core.executor.execute_code` is blocking (subprocess I/O and,
        potentially, an interactive approval prompt), so it is offloaded via
        :func:`asyncio.to_thread`.

        Args:
            code: Full Python module source to execute.
            approval_fn: Approval callback forwarded to the executor.

        Returns:
            The :class:`~core.executor.ExecutionResult` from the run.
        """
        return await asyncio.to_thread(
            execute_code,
            code,
            config=self.config,
            language="python",
            approval_fn=approval_fn,
        )

    async def _try_reuse_from_memory(
        self,
        request: str,
        approval_fn: Callable[[str], str],
    ) -> Optional[RequestResult]:
        """Reuse a strongly-matching cached tool if it still runs successfully.

        Also searches the experience store for similar past tasks.

        Args:
            request: The task being handled.
            approval_fn: Approval callback forwarded to the executor.

        Returns:
            A successful :class:`RequestResult` if a cached tool matched and ran
            cleanly, otherwise ``None`` (signalling "fall through to synthesis").
        """
        try:
            matches = self.memory.search(request, top_k=3)
        except Exception as exc:  # pragma: no cover - defensive.
            self._logger.warning("Memory search failed: %s", exc)
            return None
        if not matches:
            return None

        record, score = matches[0]
        if score < _REUSE_SCORE_THRESHOLD:
            self._logger.debug(
                "Best cached match '%s' scored %.2f (< %.2f); synthesizing.",
                record.name,
                score,
                _REUSE_SCORE_THRESHOLD,
            )
            return None

        path = Path(record.file_path)
        if not path.is_file():
            self._logger.info(
                "Cached tool file is missing (%s); will re-synthesize.", path
            )
            return None
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            self._logger.warning("Could not read cached tool %s: %s", path, exc)
            return None

        self._logger.info(
            "Reusing cached tool '%s' (score=%.2f).", record.name, score
        )
        result = await self._run_code(source, approval_fn)
        if not result.success:
            self._logger.info(
                "Cached tool '%s' failed; falling back to synthesis.", record.name
            )
            return None

        try:
            self.memory.record_usage(record.name, record.module_name)
        except Exception as exc:  # pragma: no cover - non-fatal bookkeeping.
            self._logger.debug("Could not record usage for %s: %s", record.name, exc)

        return RequestResult(
            task=request,
            success=True,
            output=result.stdout,
            tool_module=record.module_name,
            tool_function=record.name,
            attempts=1,
            saved_tool_path=record.file_path,
            error=None,
        )

    def _persist_success(
        self,
        request: str,
        generated: GeneratedTool,
        working_code: str,
        result: ExecutionResult,
        attempts: int,
    ) -> RequestResult:
        """Save a working tool to disk and register it in memory.

        Persistence failures are logged but never turn a solved task into a
        failure — the run already succeeded.

        Args:
            request: The original task.
            generated: The tool as first synthesized (source of module name).
            working_code: The code that actually ran successfully (may be a
                self-corrected revision of ``generated.code``).
            result: The successful execution result.
            attempts: Number of execution attempts made.

        Returns:
            A successful :class:`RequestResult`, with ``saved_tool_path``
            populated when persistence succeeded.
        """
        func_name, docstring = self._extract_function_meta(working_code)
        func_name = func_name or generated.function_name or generated.module_name
        description = self._first_line(docstring) or generated.description

        saved_path: Optional[str] = None
        try:
            # Backup existing tool version before overwriting.
            existing = self.memory.get(generated.module_name)
            if existing and Path(existing.file_path).is_file():
                try:
                    old_code = Path(existing.file_path).read_text(encoding="utf-8")
                    self.version_store.backup_tool(
                        generated.module_name,
                        old_code,
                        description=existing.description,
                        task=existing.task,
                    )
                except Exception as exc:
                    self._logger.debug("Version backup failed: %s", exc)

            path = self.tools_manager.save_tool(generated.module_name, working_code)
            saved_path = str(path)
            record = ToolRecord(
                name=func_name,
                description=description,
                module_name=generated.module_name,
                file_path=saved_path,
                task=request,
                tags=self._derive_tags(request),
            )
            self.memory.add_tool(record)
            self._logger.info(
                "Saved tool '%s' to %s and registered it in memory.",
                generated.module_name,
                saved_path,
            )

            # Save experience for future semantic reuse.
            try:
                import hashlib

                exp_id = hashlib.sha256(request.encode()).hexdigest()[:16]
                experience = Experience(
                    id=exp_id,
                    task=request,
                    solution=working_code[:500],  # truncate for storage
                    tool_module=generated.module_name,
                    success=True,
                    tags=self._derive_tags(request),
                )
                self.experience_store.add(experience)
            except Exception as exc:
                self._logger.debug("Experience save failed: %s", exc)

        except Exception as exc:  # pragma: no cover - persistence is best-effort.
            self._logger.warning(
                "Task succeeded but persisting the tool failed: %s", exc
            )

        return RequestResult(
            task=request,
            success=True,
            output=result.stdout,
            tool_module=generated.module_name,
            tool_function=func_name,
            attempts=attempts,
            saved_tool_path=saved_path,
            error=None,
        )

    # ---- static parsing / naming utilities ---------------------------- #
    @staticmethod
    def _extract_code_block(text: str) -> str:
        """Return the first fenced ```python block, or the whole text.

        Args:
            text: Raw model output.

        Returns:
            The code inside the first fenced block if present, otherwise the
            stripped original text (with any stray surrounding fences removed).
        """
        match = _CODE_BLOCK_RE.search(text)
        if match:
            return match.group(1).strip()
        stripped = text.strip()
        if stripped.startswith("```"):
            stripped = stripped.lstrip("`")
            # Drop a leading language tag left over from an unbalanced fence.
            first_newline = stripped.find("\n")
            if first_newline != -1:
                stripped = stripped[first_newline + 1 :]
            stripped = stripped.rstrip("`").strip()
        return stripped

    @staticmethod
    def _extract_function_meta(code: str) -> Tuple[str, str]:
        """Extract the first top-level function's name and docstring via ``ast``.

        Args:
            code: Python module source.

        Returns:
            A ``(function_name, docstring)`` tuple. Both are empty strings when
            the source has a syntax error or defines no top-level function.
        """
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return ("", "")
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return (node.name, ast.get_docstring(node) or "")
        return ("", "")

    @staticmethod
    def _sanitize_module_name(raw: str) -> str:
        """Coerce ``raw`` into a lowercase, import-safe module identifier.

        Args:
            raw: Candidate name (typically a function name or task slug).

        Returns:
            A valid, non-keyword Python identifier suitable as a module stem.
        """
        candidate = re.sub(r"[^0-9A-Za-z_]", "_", raw or "").strip("_").lower()
        if not candidate:
            candidate = "aegis_tool"
        if candidate[0].isdigit():
            candidate = f"tool_{candidate}"
        if keyword.iskeyword(candidate):
            candidate = f"{candidate}_tool"
        return candidate

    @staticmethod
    def _slug_from_task(task: str) -> str:
        """Derive a short module slug from a task description.

        Args:
            task: The natural-language task.

        Returns:
            An underscore-joined slug of a few significant words, or a generic
            fallback when the task yields none.
        """
        words = [
            w
            for w in re.findall(r"[A-Za-z0-9]+", (task or "").lower())
            if len(w) > 2 and w not in _STOPWORDS
        ]
        return "_".join(words[:4]) if words else "aegis_tool"

    @staticmethod
    def _derive_tags(request: str) -> list[str]:
        """Derive a small, de-duplicated list of tags from ``request``.

        Args:
            request: The natural-language task.

        Returns:
            Up to eight lowercase keyword tags, order-preserving and unique.
        """
        seen: set[str] = set()
        tags: list[str] = []
        for word in re.findall(r"[A-Za-z0-9]+", (request or "").lower()):
            if len(word) <= 3 or word in _STOPWORDS or word in seen:
                continue
            seen.add(word)
            tags.append(word)
            if len(tags) >= 8:
                break
        return tags

    @staticmethod
    def _first_line(text: str) -> str:
        """Return the first non-empty line of ``text`` (stripped), else ``""``."""
        for line in (text or "").splitlines():
            stripped = line.strip()
            if stripped:
                return stripped
        return ""


# --------------------------------------------------------------------------- #
# Smoke test: report Ollama reachability and preview the system prompt.
# --------------------------------------------------------------------------- #
if __name__ == "__main__":  # pragma: no cover - manual smoke test.
    logging.basicConfig(level=logging.INFO)
    try:
        _cfg = Config.load()
        _brain = Brain(
            _cfg,
            ToolsManager(_cfg.tools_path()),
            Memory(_cfg.memory_path()),
        )
        _reachable = asyncio.run(_brain.health_check())
        print(f"Ollama reachable: {_reachable}")
        print("--- system prompt preview ---")
        print(_brain.build_system_prompt()[:600])
    except Exception as _exc:  # noqa: BLE001 - smoke test must not explode.
        print(f"Aegis brain smoke test could not run: {_exc}")
