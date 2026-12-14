"""Aegis — command-line entry point and daemon runner.

Aegis is a local, offline-first system-administration and diagnostic engine. It
talks to a local Ollama server, self-corrects failing scripts, and saves working
solutions as reusable tools. This module is the single executable entry point; it
wires together the four core subsystems (:mod:`core.executor`,
:mod:`core.tools_mgr`, :mod:`core.memory`, :mod:`core.brain`) and exposes them
through a small ``argparse`` CLI.

Subcommands::

    aegis run "<task>"     Solve one task via the self-healing brain loop.
    aegis daemon           Service tasks read line-by-line from stdin.
    aegis list-tools       Show the catalogue of built-in / synthesized tools.
    aegis sysinfo          Print system metrics (CPU / memory / disk) as JSON.
    aegis health           Check whether the local Ollama server is reachable.
    aegis version          Print the Aegis version string.

Global options (accepted before or after the subcommand)::

    --config PATH          Explicit path to config.yaml.
    --approve-all          DANGEROUS. Auto-approve every destructive command.

The ``daemon`` subcommand is what the Windows service / systemd unit invoke; it
reads one task per line and exits cleanly on EOF, Ctrl-C, or SIGTERM.

This file inserts its own directory onto ``sys.path`` so that ``core.*`` and
``tools.*`` imports resolve regardless of the current working directory.
"""

from __future__ import annotations

# --------------------------------------------------------------------------- #
# Make intra-project imports work no matter where Aegis is launched from.
# This MUST run before importing any ``core.*`` / ``tools.*`` module.
# --------------------------------------------------------------------------- #
import sys
from pathlib import Path

import importlib.util

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# Standard library (after the path fix so the intent stays obvious).
import argparse
import asyncio
import json
import logging
import os
import shlex
import signal
import threading
from typing import Callable, List, Optional, Sequence

# Project imports (resolved thanks to the sys.path insertion above).
from core.config import Config
from core.brain import Brain, BrainError, RequestResult
from core.memory import Memory
from core.tools_mgr import ToolsManager


def _load_module(module_name: str, filename: str):
    """Load a sibling module by filename without clashing with the existing memory directory."""
    module_path = _SCRIPT_DIR / filename
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module {filename}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


# The top-level `memory.py`, `voice.py`, and `action.py` modules are an
# alternative voice-driven "Jarvis" agent that lives alongside the main
# Aegis engine. Their bodies import heavy or optional packages (chromadb,
# numpy, faster-whisper, piper, sounddevice). To keep the core Aegis CLI
# usable on a stock Python install, we defer actually executing those
# module bodies until the `voice-loop` subcommand is invoked, at which
# point missing dependencies surface as a clear runtime error instead of
# a hard startup crash.
_LOADED_SIDECAR_MODULES: dict = {}


def _load_sidecar(name: str, filename: str):
    if name not in _LOADED_SIDECAR_MODULES:
        _LOADED_SIDECAR_MODULES[name] = _load_module(name, filename)
    return _LOADED_SIDECAR_MODULES[name]


def _action_mod():
    return _load_sidecar("aegis_action", "action.py")


def _memory_mod():
    return _load_sidecar("aegis_memory", "memory.py")


def _voice_mod():
    return _load_sidecar("aegis_voice", "voice.py")

__version__ = "0.1.0"

# Approval callbacks take a prompt string and return the user's typed reply.
ApprovalFn = Callable[[str], str]

# Sentinel pushed by the stdin-reader thread to signal end-of-input / shutdown.
_EOF = object()

_LOG = logging.getLogger("aegis.main")


def _call_ollama(prompt: str, model: Optional[str] = None) -> Optional[str]:
    """Contact the local Ollama server if it is reachable."""
    try:
        import requests
    except ImportError:
        return None

    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    payload = {
        "model": model or os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b"),
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1},
    }
    try:
        response = requests.post(f"{base_url}/api/generate", json=payload, timeout=20)
        response.raise_for_status()
        data = response.json()
        return (data.get("response") or "").strip()
    except Exception as exc:  # noqa: BLE001
        _LOG.debug("Ollama request failed: %s", exc)
        return None


def _sanitize_shell_command(command: str) -> str:
    """Normalize a model-generated shell command by stripping code fences and wrappers."""
    if not command:
        return ""
    command = command.strip()
    if command.startswith("```") and command.endswith("```"):
        command = command[3:-3].strip()
        if command.startswith("cmd\n") or command.startswith("bash\n"):
            command = command.split("\n", 1)[1].strip()
    command = command.strip("`\n \r")
    if "\n" in command:
        lines = [line.strip() for line in command.splitlines() if line.strip() and not line.strip().startswith("```")]
        if lines:
            command = lines[0]
    return command


def _infer_simple_command(task: str) -> str:
    """Provide a fallback shell command for common prompts when Ollama is unavailable."""
    task_lower = task.lower()
    if any(token in task_lower for token in ("working directory", "current directory", "pwd", "present directory")):
        return "echo %CD%" if os.name == "nt" else "pwd"
    if any(token in task_lower for token in ("list files", "show files", "directory listing", "contents of")):
        return "dir" if os.name == "nt" else "ls"
    if "date" in task_lower:
        return "date /t" if os.name == "nt" else "date"
    if "hostname" in task_lower:
        return "hostname"
    if "process" in task_lower or "tasklist" in task_lower:
        return "tasklist" if os.name == "nt" else "ps"
    return f"echo {shlex.quote(task)}"


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def configure_logging(config: Config) -> logging.Logger:
    """Configure Aegis logging once, to both the console and the log file.

    Log records flow to stderr (so command output on stdout stays clean) and to
    ``config.log_path()``. The effective level comes from ``config.log_level``.
    Calling this more than once is a no-op after the first successful call.

    Args:
        config: The resolved Aegis configuration.

    Returns:
        The configured ``"aegis"`` logger.
    """
    level = getattr(logging, str(config.log_level).upper(), logging.INFO)
    root = logging.getLogger("aegis")
    root.setLevel(level)

    # Do not stack duplicate handlers if this is somehow called twice.
    if root.handlers:
        return root

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler(stream=sys.stderr)
    console.setLevel(level)
    console.setFormatter(formatter)
    root.addHandler(console)

    try:
        log_file = config.log_path()
        file_handler = logging.FileHandler(str(log_file), encoding="utf-8")
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as exc:  # pragma: no cover - depends on filesystem state.
        root.warning("Could not open log file for writing: %s", exc)

    # Handlers live on the "aegis" logger; stop double-emission via the root.
    root.propagate = False
    return root


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def load_configuration(path: Optional[str]) -> Config:
    """Load the Aegis configuration, surfacing a clear error if it is missing.

    Args:
        path: Explicit path to ``config.yaml``; ``None`` triggers auto-discovery.

    Returns:
        A fully-resolved :class:`~core.config.Config`.

    Raises:
        FileNotFoundError: If no configuration file can be located.
    """
    return Config.load(path)


# --------------------------------------------------------------------------- #
# Approval handling
# --------------------------------------------------------------------------- #
def make_approval_fn(approve_all: bool) -> ApprovalFn:
    """Build the approval callback handed to the executor.

    Args:
        approve_all: When ``True`` return an auto-yes callback that approves every
            destructive command WITHOUT prompting. This is dangerous and is only
            wired up when the operator passes ``--approve-all`` explicitly.

    Returns:
        Either the builtin :func:`input` (interactive prompt) or an auto-yes
        callback.
    """
    if not approve_all:
        return input

    _LOG.warning(
        "--approve-all is enabled: destructive commands will be auto-approved "
        "with NO prompt. This is dangerous; use only in trusted/sandboxed hosts."
    )

    def _auto_yes(prompt: str) -> str:
        """Log and unconditionally approve a destructive-command prompt."""
        _LOG.warning("Auto-approving destructive command (--approve-all).")
        return "y"

    return _auto_yes


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #
def build_brain(config: Config) -> Brain:
    """Construct a :class:`~core.brain.Brain` with its tools manager and memory.

    Args:
        config: The resolved Aegis configuration.

    Returns:
        A ready-to-use :class:`~core.brain.Brain`.
    """
    tools_manager = ToolsManager(config.tools_path())
    memory = Memory(config.memory_path())
    return Brain(config, tools_manager, memory)


# --------------------------------------------------------------------------- #
# Result rendering
# --------------------------------------------------------------------------- #
def format_result(result: RequestResult) -> str:
    """Render a :class:`~core.brain.RequestResult` as a readable block.

    Args:
        result: The outcome of a single ``handle_request`` call.

    Returns:
        A multi-line, human-friendly summary string.
    """
    status = "SUCCESS" if result.success else "FAILED"
    lines: List[str] = []
    lines.append("=" * 64)
    lines.append(f"Task     : {result.task}")
    lines.append(f"Status   : {status}")
    lines.append(f"Attempts : {result.attempts}")
    if result.tool_module:
        func = result.tool_function or "?"
        lines.append(f"Tool     : {result.tool_module}.{func}")
    if result.saved_tool_path:
        lines.append(f"Saved to : {result.saved_tool_path}")
    lines.append("-" * 64)
    if result.output:
        lines.append("Output:")
        lines.append(result.output.rstrip())
    if result.error:
        lines.append("Error:")
        lines.append(result.error.rstrip())
    lines.append("=" * 64)
    return "\n".join(lines)


def safe_print(*args, sep: str = " ", end: str = "\n", file=sys.stdout, flush: bool = False) -> None:
    """Print text to a stream while gracefully replacing unencodable characters."""
    text = sep.join(str(arg) for arg in args) + end
    try:
        file.write(text)
    except UnicodeEncodeError:
        encoding = getattr(file, "encoding", "utf-8") or "utf-8"
        file.write(text.encode(encoding, errors="replace").decode(encoding, errors="replace"))
    if flush:
        file.flush()


def print_result(result: RequestResult) -> None:
    """Print a :class:`~core.brain.RequestResult` to stdout."""
    safe_print(format_result(result), flush=True)


# --------------------------------------------------------------------------- #
# Subcommand: run
# --------------------------------------------------------------------------- #
def cmd_run(config: Config, task: str, approve_all: bool) -> int:
    """Solve a single task via the self-healing brain loop.

    Args:
        config: Resolved configuration.
        task: The natural-language task to solve.
        approve_all: Whether destructive commands are auto-approved.

    Returns:
        Process exit code (0 on success, 1 otherwise).
    """
    brain = build_brain(config)
    approval_fn = make_approval_fn(approve_all)
    try:
        result = asyncio.run(brain.handle_request(task, approval_fn=approval_fn))
    except BrainError as exc:
        print(
            "Aegis could not reach the local language model:\n"
            f"  {exc}\n"
            "Start Ollama and pull the model, then retry:\n"
            "  ollama serve\n"
            f"  ollama pull {config.ollama.model}",
            file=sys.stderr,
        )
        return 1
    print_result(result)
    return 0 if result.success else 1


# --------------------------------------------------------------------------- #
# Subcommand: daemon
# --------------------------------------------------------------------------- #
def _stdin_reader(
    loop: asyncio.AbstractEventLoop,
    queue: "asyncio.Queue[object]",
    stop_event: threading.Event,
) -> None:
    """Read stdin line-by-line on a background thread, feeding an async queue.

    Runs in a daemon thread so a blocked ``readline`` never prevents interpreter
    shutdown. Pushes each raw line onto *queue* via the loop's thread-safe API and
    finishes by pushing the :data:`_EOF` sentinel.

    Args:
        loop: The running event loop (for thread-safe queue puts).
        queue: The queue consumed by :func:`_daemon_loop`.
        stop_event: Set by the consumer to ask the reader to stop.
    """
    try:
        while not stop_event.is_set():
            line = sys.stdin.readline()
            if line == "":  # EOF.
                break
            loop.call_soon_threadsafe(queue.put_nowait, line)
    except (ValueError, OSError):  # stdin closed underneath us.
        pass
    finally:
        loop.call_soon_threadsafe(queue.put_nowait, _EOF)


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop, callback: Callable[[], None]
) -> None:
    """Install SIGINT/SIGTERM handlers that invoke *callback* on the loop thread.

    Uses ``loop.add_signal_handler`` where supported (POSIX) and falls back to
    :func:`signal.signal` on platforms (e.g. Windows) where the former raises
    ``NotImplementedError``.

    Args:
        loop: The running event loop.
        callback: A zero-argument shutdown callback.
    """
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, callback)
        except (NotImplementedError, RuntimeError, ValueError):
            try:
                signal.signal(
                    sig, lambda *_a: loop.call_soon_threadsafe(callback)
                )
            except (ValueError, OSError, RuntimeError):  # pragma: no cover
                pass


async def _daemon_loop(brain: Brain, approval_fn: ApprovalFn) -> None:
    """Service tasks read from stdin until EOF, Ctrl-C, or SIGTERM.

    Args:
        brain: The brain used to service each task.
        approval_fn: Approval callback forwarded to the executor.
    """
    logger = logging.getLogger("aegis.daemon")
    loop = asyncio.get_running_loop()
    queue: "asyncio.Queue[object]" = asyncio.Queue()
    stop_event = threading.Event()
    shutdown = asyncio.Event()

    def _request_shutdown() -> None:
        """Idempotently request daemon shutdown from any thread/signal."""
        if not shutdown.is_set():
            shutdown.set()
            stop_event.set()
            queue.put_nowait(_EOF)

    _install_signal_handlers(loop, _request_shutdown)

    reader = threading.Thread(
        target=_stdin_reader,
        args=(loop, queue, stop_event),
        name="aegis-stdin",
        daemon=True,
    )
    reader.start()

    print(
        "Aegis daemon ready. Enter one task per line "
        "(EOF or Ctrl-C to stop).",
        flush=True,
    )
    logger.info("Daemon started (pid=%s).", os.getpid())

    try:
        while not shutdown.is_set():
            item = await queue.get()
            if item is _EOF:
                break
            task = str(item).strip()
            if not task:
                continue
            if task.lower() in {"exit", "quit"}:
                break
            logger.info("Servicing task: %s", task)
            try:
                result = await brain.handle_request(task, approval_fn=approval_fn)
                print_result(result)
            except BrainError as exc:
                logger.error("Brain error while servicing task: %s", exc)
                print(f"[error] {exc}", flush=True)
            except Exception:  # noqa: BLE001 - daemon must survive task errors.
                logger.exception("Unexpected error while servicing task")
                print("[error] internal error (see log for details)", flush=True)
    finally:
        stop_event.set()
        logger.info("Daemon stopped.")


def cmd_daemon(config: Config, approve_all: bool) -> int:
    """Run the stdin-driven daemon loop.

    Args:
        config: Resolved configuration.
        approve_all: Whether destructive commands are auto-approved.

    Returns:
        Process exit code (always 0 on a clean exit).
    """
    brain = build_brain(config)
    approval_fn = make_approval_fn(approve_all)
    try:
        asyncio.run(_daemon_loop(brain, approval_fn))
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl-C.
        print("\nAegis daemon interrupted; shutting down.", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: list-tools
# --------------------------------------------------------------------------- #
def cmd_list_tools(config: Config) -> int:
    """Print the catalogue of built-in and synthesized tools.

    Args:
        config: Resolved configuration.

    Returns:
        Process exit code (0).
    """
    tools_manager = ToolsManager(config.tools_path())
    catalogue = tools_manager.render_available_functions()
    if catalogue and catalogue.strip():
        safe_print(catalogue)
    else:
        safe_print(f"No tools found in {config.tools_path()}.")
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: enable-tool / disable-tool / tools-status
# --------------------------------------------------------------------------- #
def cmd_toggle_tool(config: Config, module_name: str, enable: bool) -> int:
    """Enable or disable a specific tool module by name.

    Args:
        config: Resolved configuration.
        module_name: Tool module name (e.g. ``web_search``, ``browser_control``).
        enable: When ``True`` enables the tool; ``False`` disables it.

    Returns:
        Process exit code (0 on success, 1 on error).
    """
    tools_manager = ToolsManager(config.tools_path())
    # Check the tool file exists
    tool_file = tools_manager.tools_dir / f"{module_name}.py"
    if not tool_file.exists():
        # Try partial match
        candidates = [p.stem for p in tools_manager.tools_dir.glob(f"*{module_name}*.py")]
        if len(candidates) == 1:
            module_name = candidates[0]
            safe_print(f"  Resolved to: {module_name}")
        elif candidates:
            safe_print(f"Ambiguous name '{module_name}'. Did you mean one of: {', '.join(candidates)}?",
                       file=sys.stderr)
            return 1
        else:
            safe_print(f"Tool module '{module_name}' not found in {tools_manager.tools_dir}.",
                       file=sys.stderr)
            return 1

    result = tools_manager.set_tool_enabled(module_name, enable)
    status = "ENABLED" if result else "DISABLED"
    icon = "✓" if result else "✗"
    safe_print(f"  {icon} Tool [{module_name}] is now {status}.")
    return 0


def cmd_tools_status(config: Config) -> int:
    """Print the enable/disable status of every tool module.

    Returns:
        Process exit code (0).
    """
    tools_manager = ToolsManager(config.tools_path())
    all_tools = tools_manager.scan(include_disabled=True)
    seen = set()
    modules = []
    for f in all_tools:
        if f.module_name not in seen:
            seen.add(f.module_name)
            modules.append(f)

    enabled = [m for m in modules if m.enabled]
    disabled_list = [m for m in modules if not m.enabled]

    safe_print(f"\n  Tools Status ({len(modules)} modules total):\n")
    safe_print(f"  {'Module':<40} {'Status'}")
    safe_print(f"  {'-'*40} {'-'*8}")
    for m in sorted(modules, key=lambda x: (not x.enabled, x.module_name)):
        icon = "ON " if m.enabled else "OFF"
        color = "" if m.enabled else ""
        safe_print(f"  {m.module_name:<40} [{icon}]")

    safe_print(f"\n  Enabled: {len(enabled)} | Disabled: {len(disabled_list)}\n")
    if disabled_list:
        safe_print(f"  Re-enable a tool with:  python main.py enable-tool <module_name>")
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: sysinfo
# --------------------------------------------------------------------------- #
def cmd_sysinfo() -> int:
    """Import the built-in ``sys_info`` tool and pretty-print its metrics.

    Returns:
        Process exit code (0 on success, 1 if the tool is unavailable).
    """
    try:
        from tools import sys_info  # Local import: available via sys.path insert.
    except ImportError as exc:
        print(f"sys_info tool is unavailable: {exc}", file=sys.stderr)
        return 1
    try:
        metrics = sys_info.collect_metrics()
    except Exception as exc:  # noqa: BLE001 - never crash a diagnostic command.
        print(f"Failed to collect system metrics: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(metrics, indent=2, default=str))
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: health
# --------------------------------------------------------------------------- #
def cmd_health(config: Config) -> int:
    """Report whether the local Ollama server is reachable.

    Args:
        config: Resolved configuration.

    Returns:
        Process exit code (0 if reachable, 1 otherwise).
    """
    brain = build_brain(config)
    try:
        reachable = asyncio.run(brain.health_check())
    except BrainError as exc:
        _LOG.debug("health_check raised BrainError: %s", exc)
        reachable = False
    except Exception as exc:  # noqa: BLE001 - degrade to "unreachable".
        _LOG.debug("health_check raised: %s", exc)
        reachable = False

    if reachable:
        print(
            f"OK: Ollama is reachable at {config.ollama.base_url} "
            f"(model '{config.ollama.model}')."
        )
        return 0

    print(
        f"UNREACHABLE: no Ollama server responded at {config.ollama.base_url}.\n"
        "Start it and pull the model:\n"
        "  ollama serve\n"
        f"  ollama pull {config.ollama.model}",
        file=sys.stderr,
    )
    return 1


# --------------------------------------------------------------------------- #
# Subcommand: version
# --------------------------------------------------------------------------- #
def cmd_version() -> int:
    """Print the Aegis version string.

    Returns:
        Process exit code (0).
    """
    print(f"Aegis {__version__}")
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: voice-loop
# --------------------------------------------------------------------------- #
def cmd_voice_loop(config: Config, prompt: Optional[str] = None, speak: bool = False) -> int:
    """Listen for speech or accept a prompt, plan an action, execute it, and speak the result."""
    del config

    if prompt:
        task_text = prompt.strip()
    else:
        try:
            voice_mod = _voice_mod()
            audio_path = voice_mod.listen_once(duration=3.0)
            task_text = voice_mod.transcribe_audio(audio_path)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("Voice input failed: %s", exc)
            task_text = input("Enter a task: ").strip()

    if not task_text:
        print("No task received.", file=sys.stderr)
        return 2

    safe_print(f"Task: {task_text}", flush=True)

    memory_mod = _memory_mod()
    action_mod = _action_mod()
    memory_items = memory_mod.query_experience(task_text, top_k=3)
    context = ""
    if memory_items:
        context = "\n".join(
            f"- {item['task']}: {item['solution']}" for item in memory_items[:3]
        )

    shell_type = "Windows CMD" if os.name == "nt" else "bash"
    plan_prompt = (
        f"You are AEGIS, an offline helper. Given the user task, return a single {shell_type} command. "
        f"Task: {task_text}\n"
        f"Relevant past experiences:\n{context if context else 'None'}\n"
        "Reply with exactly one shell command and nothing else."
    )
    raw_command = _call_ollama(plan_prompt)
    command = _sanitize_shell_command(raw_command or "")
    if not command:
        command = _infer_simple_command(task_text)

    result = action_mod.observe_and_correct(command, timeout=30, max_retries=2)
    if result.success:
        response_text = (
            f"Completed. Output: {result.stdout or result.observation}"
        )
    else:
        response_text = f"Action failed. Observation: {result.observation}"

    memory_mod.save_experience(
        task_text,
        response_text,
        metadata={"command": command, "success": result.success},
    )

    safe_print(response_text, flush=True)
    if speak:
        try:
            voice_mod = _voice_mod()
            voice_mod.speak_text(response_text, play_audio=False)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("Speech synthesis failed: %s", exc)
    return 0 if result.success else 1


# --------------------------------------------------------------------------- #
# Subcommand: auto (autonomous tool development)
# --------------------------------------------------------------------------- #
def cmd_auto(config: Config, goal: str, approve_all: bool) -> int:
    """Autonomously plan and build the tools required for *goal*.

    Args:
        config: Resolved configuration.
        goal: High-level objective to accomplish.
        approve_all: Whether destructive commands are auto-approved.

    Returns:
        Process exit code (0 unless every planned step failed).
    """
    from core.autonomy import AutonomousAgent, format_autonomy_result

    tools_manager = ToolsManager(config.tools_path())
    memory = Memory(config.memory_path())
    brain = Brain(config, tools_manager, memory)
    agent = AutonomousAgent(brain, tools_manager, memory)
    approval_fn = make_approval_fn(approve_all)
    try:
        result = asyncio.run(agent.develop(goal, approval_fn=approval_fn))
    except BrainError as exc:
        print(
            "Aegis could not reach the local language model:\n"
            f"  {exc}\n"
            "Start Ollama and pull the model, then retry:\n"
            "  ollama serve\n"
            f"  ollama pull {config.ollama.model}",
            file=sys.stderr,
        )
        return 1
    print(format_autonomy_result(result), flush=True)
    all_failed = bool(result.built) and result.failed == len(result.built)
    return 1 if all_failed else 0


# --------------------------------------------------------------------------- #
# Subcommand: control (guarded system & program control)
# --------------------------------------------------------------------------- #
def cmd_control(
    config: Config, action: str, params: List[str], approve_all: bool
) -> int:
    """Control system processes, programs and services (destructive ops gated).

    Args:
        config: Resolved configuration.
        action: One of ps/find/kill/run/start/services/service.
        params: Remaining positional arguments for the action.
        approve_all: Whether destructive actions are auto-approved.

    Returns:
        Process exit code (0 on success, 1 on failure/denial, 2 on usage error).
    """
    import json

    import tools.sys_control as sc

    params = list(params or [])
    # argparse REMAINDER swallows flags placed after the action. Recover a
    # trailing --approve-all, and strip a stray --config PATH so it is not
    # misread as an action argument (global options should precede the command).
    if "--approve-all" in params:
        approve_all = True
        params = [p for p in params if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]  # drop the flag and its value
        _LOG.warning(
            "Ignoring '--config' after the subcommand; place global options "
            "before the command (e.g. `aegis --config PATH control ...`)."
        )
    approval_fn = make_approval_fn(approve_all)
    security = config.security

    def _dump(obj: object) -> None:
        print(json.dumps(obj, indent=2, default=str), flush=True)

    if action == "ps":
        limit = int(params[0]) if params and params[0].isdigit() else 15
        _dump(sc.list_processes(limit=limit))
        return 0
    if action == "find":
        if not params:
            print("usage: control find <name>", file=sys.stderr)
            return 2
        _dump(sc.find_processes(params[0]))
        return 0
    if action == "kill":
        if not params:
            print("usage: control kill <pid|name> [--force]", file=sys.stderr)
            return 2
        force = "--force" in params
        target = next((p for p in params if p != "--force"), "")
        res = sc.kill_process(
            target, force=force, security=security, approval_fn=approval_fn
        )
        _dump(res)
        return 0 if res.get("killed") and not res.get("denied") else 1
    if action == "run":
        if not params:
            print('usage: control run "<command>"', file=sys.stderr)
            return 2
        res = sc.run_command(
            " ".join(params), security=security, approval_fn=approval_fn
        )
        _dump(res)
        return 0 if res.get("returncode") == 0 else 1
    if action == "start":
        if not params:
            print("usage: control start <program> [args...]", file=sys.stderr)
            return 2
        res = sc.start_program(
            params[0], params[1:], security=security, approval_fn=approval_fn
        )
        _dump(res)
        return 0 if res.get("pid") else 1
    if action == "services":
        _dump(sc.list_services(params[0] if params else ""))
        return 0
    if action == "service":
        if len(params) < 2:
            print(
                "usage: control service <name> "
                "<status|start|stop|restart|enable|disable>",
                file=sys.stderr,
            )
            return 2
        res = sc.control_service(
            params[0], params[1], security=security, approval_fn=approval_fn
        )
        _dump(res)
        if res.get("denied"):
            return 1
        if str(res.get("stderr", "")).lower().startswith("invalid action"):
            return 2
        return 0 if res.get("returncode") in (0, None) else 1

    print(f"Unknown control action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: self (self-analysis / self-correction / self-improvement)
# --------------------------------------------------------------------------- #
def cmd_self(
    config: Config, action: str, params: List[str], approve_all: bool
) -> int:
    """Analyze, correct, or improve Aegis's own source code (writes are gated).

    Args:
        config: Resolved configuration.
        action: One of analyze/check/correct/improve.
        params: Remaining positional args (for 'improve': <path> <goal words...>).
        approve_all: Whether source edits are auto-approved.

    Returns:
        Process exit code (0 success, 1 failure, 2 usage error).
    """
    from core.self_dev import (
        SelfDeveloper,
        format_change_results,
        format_codebase_report,
    )

    params = list(params or [])
    if "--approve-all" in params:
        approve_all = True
        params = [p for p in params if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]
    approval_fn = make_approval_fn(approve_all)

    # Read-only actions: no model required.
    if action == "analyze":
        print(format_codebase_report(SelfDeveloper(config).analyze()))
        return 0
    if action == "check":
        report = SelfDeveloper(config).analyze()
        errors = report.compile_errors
        if not errors:
            print(f"All {len(report.files)} source files compile cleanly.")
            return 0
        for fr in errors:
            head = (fr.error or "compile error").strip().splitlines()
            print(f"[ERROR] {fr.path}: {head[0] if head else 'compile error'}",
                  file=sys.stderr)
        return 1

    # Model-backed actions.
    developer = SelfDeveloper(config, build_brain(config))
    try:
        if action == "correct":
            results = asyncio.run(developer.self_correct(approval_fn=approval_fn))
            print(format_change_results(results))
            bad = [r for r in results if r.status in ("failed", "reverted", "denied")]
            return 1 if bad else 0
        if action == "improve":
            if len(params) < 2:
                print('usage: self improve <relative/path.py> "<goal>"',
                      file=sys.stderr)
                return 2
            rel, goal = params[0], " ".join(params[1:])
            results = asyncio.run(
                developer.self_improve(rel, goal, approval_fn=approval_fn)
            )
            print(format_change_results(results))
            return 0 if results and results[0].status in ("applied", "no_change") else 1
    except BrainError as exc:
        print(
            "Aegis could not reach the local language model:\n"
            f"  {exc}\n  ollama serve\n  ollama pull {config.ollama.model}",
            file=sys.stderr,
        )
        return 1

    print(f"Unknown self action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: learn (teach Aegis knowledge)
# --------------------------------------------------------------------------- #
def cmd_learn(config: Config, action: str, params: List[str]) -> int:
    """Teach, list, or forget knowledge that guides Aegis's behaviour.

    Args:
        config: Resolved configuration.
        action: One of add/list/remove/forget.
        params: Remaining positional args.

    Returns:
        Process exit code.
    """
    from core.policy import GovernanceStore, format_governance

    store = GovernanceStore.for_base(config.base_dir)
    params = [p for p in (params or []) if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]

    if action == "list":
        print(format_governance(store))
        return 0
    if action == "add":
        tags: List[str] = []
        if "--tags" in params:
            i = params.index("--tags")
            if i + 1 < len(params):
                tags = [t for t in params[i + 1].split(",") if t.strip()]
            del params[i : i + 2]
        text = " ".join(params).strip()
        if not text:
            print('usage: learn add "<lesson>" [--tags a,b]', file=sys.stderr)
            return 2
        lesson = store.add_lesson(text, tags)
        print(f"Learned [{lesson.id}]: {lesson.text}")
        return 0
    if action in ("remove", "forget"):
        if not params:
            print("usage: learn remove <id>", file=sys.stderr)
            return 2
        ok = store.remove_lesson(params[0])
        print("Forgotten." if ok else f"No lesson with id {params[0]!r}.")
        return 0 if ok else 1

    print(f"Unknown learn action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: policy (rules + hard constraints)
# --------------------------------------------------------------------------- #
def cmd_policy(config: Config, action: str, params: List[str]) -> int:
    """Add/remove soft rules and hard constraints that Aegis operates under.

    Args:
        config: Resolved configuration.
        action: list/add-rule/remove-rule/add-constraint/remove-constraint.
        params: Remaining positional args.

    Returns:
        Process exit code.
    """
    from core.policy import CONSTRAINT_KINDS, GovernanceStore, format_governance

    store = GovernanceStore.for_base(config.base_dir)
    params = [p for p in (params or []) if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]

    if action == "list":
        print(format_governance(store))
        return 0
    if action == "add-rule":
        text = " ".join(params).strip()
        if not text:
            print('usage: policy add-rule "<text>"', file=sys.stderr)
            return 2
        rule = store.add_rule(text)
        print(f"Added rule [{rule.id}]: {rule.text}")
        return 0
    if action == "remove-rule":
        if not params:
            print("usage: policy remove-rule <id>", file=sys.stderr)
            return 2
        ok = store.remove_rule(params[0])
        print("Removed." if ok else f"No rule with id {params[0]!r}.")
        return 0 if ok else 1
    if action == "add-constraint":
        if len(params) < 2:
            print(
                "usage: policy add-constraint "
                f"<{'|'.join(CONSTRAINT_KINDS)}> \"<pattern>\" [\"<description>\"]",
                file=sys.stderr,
            )
            return 2
        kind, pattern, desc = params[0], params[1], " ".join(params[2:])
        try:
            constraint = store.add_constraint(kind, pattern, desc)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Added constraint [{constraint.id}]: [{constraint.kind}] {constraint.pattern}")
        return 0
    if action == "remove-constraint":
        if not params:
            print("usage: policy remove-constraint <id>", file=sys.stderr)
            return 2
        ok = store.remove_constraint(params[0])
        print("Removed." if ok else f"No constraint with id {params[0]!r}.")
        return 0 if ok else 1

    print(f"Unknown policy action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: model (choose a locally-installed model / backend)
# --------------------------------------------------------------------------- #
def cmd_model(config: Config, action: str, params: List[str]) -> int:
    """List, select, or switch the local model/backend Aegis uses.

    Args:
        config: Resolved configuration (supplies defaults).
        action: list/current/use/provider/reset.
        params: Remaining positional args and flags.

    Returns:
        Process exit code.
    """
    from core.providers import (
        PROVIDERS,
        ModelSelection,
        ProviderError,
        build_provider,
        is_local_host,
    )

    params = [p for p in (params or []) if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]

    def _parse_kv(items: List[str]) -> dict:
        out: dict = {}
        i = 0
        while i < len(items):
            if items[i].startswith("--") and i + 1 < len(items):
                out[items[i][2:]] = items[i + 1]
                i += 2
            else:
                i += 1
        return out

    base_dir = config.base_dir
    selection = ModelSelection.load(base_dir)
    default_model = config.ollama.model

    if action == "current":
        prov_name = selection.provider if selection else "ollama"
        model = (selection.model if selection and selection.model else default_model)
        endpoint = (
            selection.base_url if selection and selection.base_url else config.ollama.base_url
        )
        print(f"Active backend : {prov_name}")
        print(f"Model          : {model}")
        print(f"Endpoint       : {endpoint}")
        try:
            print(f"Resolved       : {build_provider(config, selection).describe()}")
        except ProviderError as exc:
            print(f"Resolved       : (invalid: {exc})")
        return 0

    if action == "list":
        try:
            models = asyncio.run(build_provider(config, selection).list_models())
        except ProviderError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not models:
            print("No locally-installed models found. Is the local server running?")
            return 1
        current = (selection.model if selection and selection.model else default_model)
        print("Locally-installed models:")
        for name in models:
            print(("  * " if name == current else "    ") + name)
        return 0

    if action == "use":
        if not params:
            print("usage: model use <model-name>", file=sys.stderr)
            return 2
        name = params[0]
        try:
            installed = asyncio.run(build_provider(config, selection).list_models())
        except ProviderError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if name not in installed:
            print(
                f"Model {name!r} is not installed locally.\n"
                f"Available: {', '.join(installed) or '(none)'}",
                file=sys.stderr,
            )
            if (selection.provider if selection else "ollama") == "ollama":
                print(f"Install it first with:  ollama pull {name}", file=sys.stderr)
            return 1
        sel = selection or ModelSelection(provider="ollama")
        sel.model = name
        sel.save(base_dir)
        print(f"Now using model: {name}  (backend: {sel.provider})")
        return 0

    if action == "provider":
        if not params:
            print(
                f"usage: model provider <{'|'.join(PROVIDERS)}> "
                "[--base-url URL] [--model NAME] [--api-key KEY]",
                file=sys.stderr,
            )
            return 2
        name = params[0].lower()
        if name not in PROVIDERS:
            print(f"unknown provider {name!r}; expected {PROVIDERS}", file=sys.stderr)
            return 2
        opts = _parse_kv(params[1:])
        base_url = opts.get("base-url")
        if name == "openai":
            if not base_url:
                print(
                    "openai provider requires --base-url "
                    "(e.g. http://localhost:1234/v1)",
                    file=sys.stderr,
                )
                return 2
            if not is_local_host(base_url):
                print(
                    f"refusing non-local endpoint {base_url!r}; Aegis is "
                    "offline-first (use a loopback/LAN address).",
                    file=sys.stderr,
                )
                return 2
        if name == "duri":
            base_url = opts.get("dir") or opts.get("base-url")
            if not base_url:
                print(
                    "duri provider requires --dir <path to the duri project> "
                    "(e.g. D:\\duri)",
                    file=sys.stderr,
                )
                return 2
        sel = ModelSelection(
            provider=name,
            model=opts.get("model"),
            base_url=base_url,
            api_key=opts.get("api-key"),
            project_id=opts.get("project-id"),
        )
        try:
            provider = build_provider(config, sel)
        except ProviderError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        reachable = asyncio.run(provider.health())
        # duri only becomes the brain if it is FULLY working (operator's condition).
        if name == "duri" and not reachable:
            print(
                f"duri is NOT ready yet ({provider.describe()}); it was NOT activated.\n"
                "To make it fully working:\n"
                "  1. Install WSL2:  wsl --install   (admin PowerShell, then reboot)\n"
                "  2. In WSL:  cd /mnt/d/duri && bash setup.sh   "
                "(builds engine + downloads 8B + converts int4)\n"
                "  3. Re-run:  aegis model provider duri --dir D:\\duri\n"
                "Your current brain is left unchanged.",
                file=sys.stderr,
            )
            return 1
        sel.save(base_dir)
        print(
            f"Backend set to {name} ({provider.describe()}) — "
            f"{'reachable' if reachable else 'NOT reachable yet'}."
        )
        if not reachable:
            print("  Start the local server, then run `aegis model list` to confirm.")
        return 0

    if action == "providers":
        from core.provider_manager import ProviderManager
        pm = ProviderManager(config)
        providers = pm.list_providers()
        if not providers:
            print("No providers configured.")
            return 1
        active = pm.get_active_name()
        print(f"{'PROVIDER':<20} {'TYPE':<15} {'STATUS':<10} {'MODEL':<25} {'PRIORITY':<8} {'ACTIVE'}")
        print("-" * 85)
        for p in providers:
            status = "✓" if p.get("healthy") else "✗"
            is_active = "◄" if p.get("is_active") else ""
            print(
                f"{p['name']:<20} {p['provider_type']:<15} {status:<10} "
                f"{(p.get('model') or '-'):<25} {p.get('priority', '-'):<8} {is_active}"
            )
        if pm.get_active_config() and pm.get_active_config().is_fallback:
            print(f"\n⚠  Active provider ({active}) is a FALLBACK — primary providers unavailable.")
        return 0

    if action == "switch":
        if not params:
            print("Usage: aegis model switch <provider-name>", file=sys.stderr)
            print("Run 'aegis model providers' to see available providers.", file=sys.stderr)
            return 2
        name = params[0]
        from core.provider_manager import ProviderManager
        pm = ProviderManager(config)
        ok = pm.set_active(name)
        if ok:
            print(f"Switched active provider to: {name}")
            return 0
        print(f"Provider {name!r} not found. Run 'aegis model providers' to see available providers.", file=sys.stderr)
        return 1

    if action == "reset":
        cleared = ModelSelection.clear(base_dir)
        if cleared:
            print(f"Reverted to config default: ollama / {default_model}.")
        else:
            print("Already using the config default.")
        return 0

    print(f"Unknown model action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: console (local web operator console)
# --------------------------------------------------------------------------- #
def cmd_console(config: Config, port: int, no_open: bool) -> int:
    """Serve the J.A.R.V.I.S / Aegis web operator console on loopback.

    Args:
        config: Resolved configuration.
        port: TCP port to bind on 127.0.0.1.
        no_open: When True, do not auto-open a browser.

    Returns:
        Process exit code (0 after the server stops).
    """
    from server import serve

    serve(config, port=port, open_browser=not no_open)
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: read (multimodal file analysis)
# --------------------------------------------------------------------------- #
def cmd_read(config: Config, params: List[str]) -> int:
    """Read/analyze a file of any type (text, code, PDF, image, video, audio).

    Args:
        config: Resolved configuration.
        params: ``<path>`` plus optional ``--json``.

    Returns:
        Process exit code.
    """
    import json as _json

    from tools.file_analyzer import analyze_file, read_file, suggest_tool_task

    params = [p for p in (params or []) if p != "--approve-all"]
    if "--config" in params:
        idx = params.index("--config")
        del params[idx:idx + 2]
    as_json = "--json" in params
    path = next((p for p in params if not p.startswith("--")), None)
    if not path:
        print("usage: read <path> [--json]", file=sys.stderr)
        return 2
    info = analyze_file(path)
    if as_json:
        print(_json.dumps(info, indent=2, default=str))
    else:
        print(read_file(path))
    missing = info.get("missing_tool")
    if missing:
        print(
            f"\n[!] No built-in reader for this type (needs: {missing}).",
            file=sys.stderr,
        )
        task = suggest_tool_task(path)
        if task:
            print(f'    Aegis can build one:  aegis auto "{task}"', file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: log (session history)
# --------------------------------------------------------------------------- #
def cmd_log(config: Config, action: str, params: List[str]) -> int:
    """Show session log history and statistics.

    Args:
        config: Resolved configuration.
        action: One of recent/stats.
        params: Remaining positional args.

    Returns:
        Process exit code.
    """
    from core.memory import SessionLog

    session_log = SessionLog(config.session_log_path())

    if action == "recent":
        n = int(params[0]) if params and params[0].isdigit() else 20
        entries = session_log.recent(n)
        if not entries:
            print("No session entries found.")
            return 0
        for entry in reversed(entries):
            status = "OK" if entry.success else "FAIL"
            tool = entry.tool_module or "-"
            reused = " [REUSED]" if entry.reused_from_memory else ""
            print(
                f"[{entry.timestamp[:19]}] {status} ({entry.attempts} attempts, "
                f"{entry.execution_time_ms}ms) tool={tool}{reused}"
            )
            print(f"  Task: {entry.task}")
            if entry.error:
                print(f"  Error: {entry.error[:100]}")
            print()
        return 0

    if action == "stats":
        stats = session_log.stats()
        print("Session Statistics:")
        for key, value in stats.items():
            print(f"  {key}: {value}")
        return 0

    print(f"Unknown log action: {action}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# Subcommand: digest (daily summaries)
# --------------------------------------------------------------------------- #
def cmd_digest(config: Config, params: List[str]) -> int:
    """Show daily digest summaries.

    Args:
        config: Resolved configuration.
        params: Optional date string (YYYY-MM-DD) or 'recent [n]'.

    Returns:
        Process exit code.
    """
    from core.memory import DailyDigest
    from datetime import datetime, timezone

    digest = DailyDigest(config.digest_dir_path())

    if not params or params[0] == "today":
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    elif params[0] == "recent":
        n = int(params[1]) if len(params) > 1 and params[1].isdigit() else 7
        digests = digest.recent(n)
        if not digests:
            print("No digests found.")
            return 0
        for d in digests:
            s = d.summary if hasattr(d, 'summary') else d
            print(f"[{s.date}] requests={s.total_requests} ok={s.successful} "
                  f"fail={s.failed} new_tools={s.new_tools_created} "
                  f"reused={s.tools_reused}")
        return 0
    else:
        date_str = params[0]

    d = digest.get(date_str)
    if not d:
        print(f"No digest for {date_str}.")
        return 0

    print(f"=== Daily Digest: {d.date} ===")
    print(f"  Total requests:    {d.total_requests}")
    print(f"  Successful:        {d.successful}")
    print(f"  Failed:            {d.failed}")
    print(f"  New tools created: {d.new_tools_created}")
    print(f"  Tools reused:      {d.tools_reused}")
    print(f"  Avg attempts:      {d.avg_attempts}")
    if d.tools_created:
        print(f"  Tools created:     {', '.join(d.tools_created)}")
    if d.top_tasks:
        print(f"  Top tasks:         {', '.join(d.top_tasks[:5])}")
    if d.errors:
        print(f"  Errors ({len(d.errors)}):")
        for err in d.errors[:3]:
            print(f"    - {err.get('task', '?')[:50]}: {err.get('error', '?')[:80]}")
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: tool-versions (version history)
# --------------------------------------------------------------------------- #
def cmd_tool_versions(config: Config, params: List[str]) -> int:
    """Show version history for synthesized tools.

    Args:
        config: Resolved configuration.
        params: Optional tool module name.

    Returns:
        Process exit code.
    """
    from core.memory import VersionStore

    version_store = VersionStore(config.tool_versions_path())

    if not params:
        # List all tools with versions.
        if not version_store.versions_dir.exists():
            print("No tool versions found.")
            return 0
        for tool_dir in sorted(version_store.versions_dir.iterdir()):
            if tool_dir.is_dir():
                n = version_store.current_version(tool_dir.name)
                if n > 0:
                    print(f"  {tool_dir.name}: {n} version(s)")
        return 0

    module_name = params[0]
    versions = version_store.list_versions(module_name)
    if not versions:
        print(f"No versions found for '{module_name}'.")
        return 0

    print(f"Versions of '{module_name}':")
    for v in versions:
        print(f"  v{v.version} [{v.timestamp[:19]}] {v.description[:60]}")
        print(f"    File: {v.file_path}")
        if v.task:
            print(f"    Task: {v.task[:80]}")
    return 0


# --------------------------------------------------------------------------- #
# Subcommand: experiences (task/solution pairs)
# --------------------------------------------------------------------------- #
def cmd_experiences(config: Config, params: List[str]) -> int:
    """Show stored task/solution experiences.

    Args:
        config: Resolved configuration.
        params: Optional search query or 'list [n]'.

    Returns:
        Process exit code.
    """
    from core.memory import ExperienceStore

    store = ExperienceStore(config.experience_path())

    if not params or params[0] == "list":
        n = int(params[1]) if len(params) > 1 and params[1].isdigit() else 20
        experiences = store.all()[-n:]
        if not experiences:
            print("No experiences stored.")
            return 0
        print(f"Experiences (showing last {len(experiences)}):")
        for exp in experiences:
            status = "OK" if exp.success else "FAIL"
            print(f"  [{exp.created_at[:19]}] {status} (used {exp.usage_count}x)")
            print(f"    Task: {exp.task[:80]}")
            if exp.tool_module:
                print(f"    Tool: {exp.tool_module}")
            print()
        return 0

    # Search by query.
    query = " ".join(params)
    results = store.search(query, top_k=5)
    if not results:
        print(f"No experiences matching '{query}'.")
        return 0

    print(f"Experiences matching '{query}':")
    for exp, score in results:
        print(f"  [{score:.2f}] {exp.task[:60]}")
        if exp.tool_module:
            print(f"    Tool: {exp.tool_module}")
    return 0


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``argparse`` parser with subcommands.

    Global options (``--config`` / ``--approve-all``) are accepted both before and
    after the subcommand. When supplied at the subcommand level they use
    ``SUPPRESS`` defaults so they never clobber a value given at the top level.

    Returns:
        The configured :class:`argparse.ArgumentParser`.
    """
    config_help = "Path to config.yaml (default: auto-discover)."
    approve_help = (
        "DANGEROUS: auto-approve every destructive command without prompting."
    )

    # Shared options attached to each subparser (SUPPRESS => no clobber).
    sub_common = argparse.ArgumentParser(add_help=False)
    sub_common.add_argument(
        "--config", metavar="PATH", default=argparse.SUPPRESS, help=config_help
    )
    sub_common.add_argument(
        "--approve-all",
        dest="approve_all",
        action="store_true",
        default=argparse.SUPPRESS,
        help=approve_help,
    )

    parser = argparse.ArgumentParser(
        prog="aegis",
        description=(
            "Aegis — local, offline-first system-administration & diagnostic "
            "engine (self-healing scripts, dynamic tool synthesis)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--config", metavar="PATH", default=None, help=config_help
    )
    parser.add_argument(
        "--approve-all",
        dest="approve_all",
        action="store_true",
        default=False,
        help=approve_help,
    )

    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_run = sub.add_parser(
        "run",
        parents=[sub_common],
        help="Solve a single task and print the result.",
    )
    p_run.add_argument(
        "task",
        help='Natural-language task, e.g. "list the largest files under C:/temp".',
    )

    sub.add_parser(
        "daemon",
        parents=[sub_common],
        help="Service tasks read line-by-line from stdin (EOF/Ctrl-C to stop).",
    )
    sub.add_parser(
        "list-tools",
        parents=[sub_common],
        help="List built-in and synthesized tools.",
    )
    sub.add_parser(
        "sysinfo",
        parents=[sub_common],
        help="Print system metrics (CPU/memory/disk) as JSON.",
    )
    sub.add_parser(
        "health",
        parents=[sub_common],
        help="Check whether the local Ollama server is reachable.",
    )
    sub.add_parser(
        "version",
        parents=[sub_common],
        help="Print the Aegis version.",
    )

    p_auto = sub.add_parser(
        "auto",
        parents=[sub_common],
        help="Autonomously plan and build the tools a goal needs, then use them.",
    )
    p_auto.add_argument(
        "goal",
        help='High-level goal, e.g. "audit this machine\'s health and disk usage".',
    )

    p_ctl = sub.add_parser(
        "control",
        parents=[sub_common],
        help="Control processes/programs/services (destructive actions are gated).",
    )
    p_ctl.add_argument(
        "action",
        choices=["ps", "find", "kill", "run", "start", "services", "service"],
        help="Control action to perform.",
    )
    p_ctl.add_argument(
        "params",
        nargs=argparse.REMAINDER,
        help="Arguments for the action (a PID/name, a command, a service, ...).",
    )

    p_self = sub.add_parser(
        "self",
        parents=[sub_common],
        help="Analyze/correct/improve Aegis's own source (edits are gated).",
    )
    p_self.add_argument(
        "action",
        choices=["analyze", "check", "correct", "improve"],
        help="Self-maintenance action.",
    )
    p_self.add_argument(
        "params",
        nargs=argparse.REMAINDER,
        help='For improve: <relative/path.py> "<goal>".',
    )

    p_learn = sub.add_parser(
        "learn",
        parents=[sub_common],
        help="Teach Aegis knowledge it should know and apply.",
    )
    p_learn.add_argument(
        "action", choices=["add", "list", "remove", "forget"], help="Knowledge action."
    )
    p_learn.add_argument(
        "params",
        nargs=argparse.REMAINDER,
        help='e.g. add "<lesson>" [--tags a,b]  |  list  |  remove <id>',
    )

    p_policy = sub.add_parser(
        "policy",
        parents=[sub_common],
        help="Manage soft rules and hard constraints Aegis operates under.",
    )
    p_policy.add_argument(
        "action",
        choices=[
            "list",
            "add-rule",
            "remove-rule",
            "add-constraint",
            "remove-constraint",
        ],
        help="Policy action.",
    )
    p_policy.add_argument(
        "params",
        nargs=argparse.REMAINDER,
        help='e.g. add-constraint forbid_path "D:\\" "never touch D drive"',
    )

    p_model = sub.add_parser(
        "model",
        parents=[sub_common],
        help="Choose which locally-installed model/backend Aegis uses.",
    )
    p_model.add_argument(
        "action",
        choices=["list", "current", "use", "provider", "reset"],
        help="Model action.",
    )
    p_model.add_argument(
        "params",
        nargs=argparse.REMAINDER,
        help="e.g. use <name> | provider openai --base-url URL --model NAME",
    )

    p_console = sub.add_parser(
        "console",
        parents=[sub_common],
        help="Serve the J.A.R.V.I.S web operator console (loopback only).",
    )
    p_console.add_argument("--port", type=int, default=8765, help="Port (default 8765).")
    p_console.add_argument(
        "--no-open", dest="no_open", action="store_true",
        help="Do not auto-open a browser.",
    )

    p_read = sub.add_parser(
        "read",
        parents=[sub_common],
        help="Read/analyze a file (text, code, PDF, image, video, audio).",
    )
    p_read.add_argument(
        "params", nargs=argparse.REMAINDER, help="<path> [--json]"
    )

    p_voice = sub.add_parser(
        "voice-loop",
        parents=[sub_common],
        help="Listen for speech, plan an action, execute it, and speak the result.",
    )
    p_voice.add_argument("--prompt", default=None, help="Optional text prompt instead of listening.")
    p_voice.add_argument("--speak", action="store_true", help="Speak the final response aloud.")

    p_log = sub.add_parser(
        "log",
        parents=[sub_common],
        help="Show session log history and statistics.",
    )
    p_log.add_argument(
        "action", choices=["recent", "stats"],
        help="Log action: recent [n] or stats.",
    )
    p_log.add_argument(
        "params", nargs=argparse.REMAINDER,
        help="Optional arguments for the action.",
    )

    p_digest = sub.add_parser(
        "digest",
        parents=[sub_common],
        help="Show daily digest summaries.",
    )
    p_digest.add_argument(
        "params", nargs=argparse.REMAINDER,
        help="Optional: YYYY-MM-DD, 'today', or 'recent [n]'.",
    )

    p_versions = sub.add_parser(
        "tool-versions",
        parents=[sub_common],
        help="Show version history for synthesized tools.",
    )
    p_versions.add_argument(
        "params", nargs=argparse.REMAINDER,
        help="Optional tool module name.",
    )

    p_experiences = sub.add_parser(
        "experiences",
        parents=[sub_common],
        help="Show stored task/solution experiences.",
    )
    p_experiences.add_argument(
        "params", nargs=argparse.REMAINDER,
        help="Optional: 'list [n]' or a search query.",
    )

    p_enable = sub.add_parser(
        "enable-tool",
        parents=[sub_common],
        help="Enable a tool module so AEGIS can use it.",
    )
    p_enable.add_argument("module", help="Tool module name, e.g. web_search")

    p_disable = sub.add_parser(
        "disable-tool",
        parents=[sub_common],
        help="Disable a tool module to prevent AEGIS from executing it.",
    )
    p_disable.add_argument("module", help="Tool module name, e.g. browser_control")

    sub.add_parser(
        "tools-status",
        parents=[sub_common],
        help="Show the enable/disable status of all tool modules.",
    )

    return parser


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point.

    Parses arguments, configures logging, and dispatches to the requested
    subcommand.

    Args:
        argv: Optional argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        A process exit code suitable for :func:`sys.exit`.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    command: Optional[str] = getattr(args, "command", None)
    if command is None:
        parser.print_help()
        return 1

    # Self-contained diagnostics that must work even without a config file.
    if command == "version":
        return cmd_version()
    if command == "sysinfo":
        return cmd_sysinfo()

    # Everything else needs a resolved configuration + logging.
    try:
        config = load_configuration(getattr(args, "config", None))
    except FileNotFoundError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - surface any load failure clearly.
        print(f"Failed to load configuration: {exc}", file=sys.stderr)
        return 2

    configure_logging(config)
    approve_all: bool = bool(getattr(args, "approve_all", False))

    try:
        if command == "run":
            return cmd_run(config, args.task, approve_all)
        if command == "daemon":
            return cmd_daemon(config, approve_all)
        if command == "list-tools":
            return cmd_list_tools(config)
        if command == "health":
            return cmd_health(config)
        if command == "auto":
            return cmd_auto(config, args.goal, approve_all)
        if command == "control":
            try:
                return cmd_control(config, args.action, args.params, approve_all)
            except RuntimeError as exc:
                print(f"control error: {exc}", file=sys.stderr)
                return 1
        if command == "self":
            try:
                return cmd_self(config, args.action, args.params, approve_all)
            except RuntimeError as exc:
                print(f"self error: {exc}", file=sys.stderr)
                return 1
        if command == "learn":
            return cmd_learn(config, args.action, args.params)
        if command == "policy":
            return cmd_policy(config, args.action, args.params)
        if command == "model":
            return cmd_model(config, args.action, args.params)
        if command == "console":
            return cmd_console(
                config, getattr(args, "port", 8765), getattr(args, "no_open", False)
            )
        if command == "read":
            return cmd_read(config, args.params)
        if command == "voice-loop":
            return cmd_voice_loop(config, getattr(args, "prompt", None), bool(getattr(args, "speak", False)))
        if command == "log":
            return cmd_log(config, args.action, args.params)
        if command == "digest":
            return cmd_digest(config, args.params)
        if command == "tool-versions":
            return cmd_tool_versions(config, args.params)
        if command == "experiences":
            return cmd_experiences(config, args.params)
        if command == "enable-tool":
            return cmd_toggle_tool(config, args.module, enable=True)
        if command == "disable-tool":
            return cmd_toggle_tool(config, args.module, enable=False)
        if command == "tools-status":
            return cmd_tools_status(config)
    except KeyboardInterrupt:  # pragma: no cover - interactive interrupt.
        print("\nInterrupted.", file=sys.stderr)
        return 130

    # Should be unreachable: argparse restricts `command` to the set above.
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
