"""Aegis CLI Interactive Mode — a standalone REPL for the terminal.

Run with:  python -m cli_interactive

Commands:
  /help       Show available commands
  /model      Switch model (shows current if no args)
  /memory     Show memory stats
  /compact    Compress session history
  /undo       Undo last file modification
  /new        Start a new session
  /history    Show session history
  /status     Show system status
  /clear      Clear screen
  /quit       Exit
"""

from __future__ import annotations

import asyncio
import os
import sys
import signal
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.config import Config
from core.tools_mgr import ToolsManager
from core.memory import Memory

_BANNER = r"""
        ___       ___  ___  ___  ___  ___
       /   \     /   |/   |/   |/   |/   |
      /  A  \   /    /    /    /    /    |
     /  E G \  /  __/  __/  __/  __/  __|
    /  _____\/  /  /  /  /  /  /  /  /
   /  /       /  /  /  /  /  /  /  /
  /__/       /__/ /__/ /__/ /__/ /__/
             Interactive CLI  v1.0
"""

# ── approval callback ─────────────────────────────────────────────────────
def _cli_approval(code: str) -> str:
    """Show code and ask for user approval before execution."""
    lines = code.strip().splitlines()
    preview = "\n".join(lines[:12])
    if len(lines) > 12:
        preview += f"\n  ... ({len(lines)-12} more lines)"
    print(f"\n{'─'*60}")
    print("  CODE TO EXECUTE:")
    print(f"{'─'*60}")
    print(preview)
    print(f"{'─'*60}")
    answer = input("  Approve? [y/N] ").strip().lower()
    return code if answer in ("y", "yes") else ""


# ── commands ──────────────────────────────────────────────────────────────
class CLI:
    def __init__(self):
        self.config = Config.load()
        self.tools_manager = ToolsManager(self.config.tools_path())
        self.memory = Memory(self.config.memory_path())
        self.brain = None  # lazy init
        self.session_id = None
        self._running = True

    def _init_brain(self):
        if self.brain is None:
            from core.brain import Brain
            self.brain = Brain(self.config, self.tools_manager, self.memory)

    # ── commands ──────────────────────────────────────────────────────────
    def cmd_help(self, _args: str):
        print("""
  COMMANDS:
    <text>           Send a task to Aegis
    /help            Show this help
    /model           Show current model
    /model <name>    Switch model
    /memory          Show memory/tool stats
    /compact         Compress session history
    /undo            Undo last file modification
    /new             Start a fresh session
    /history         Show session history
    /status          System status (CPU/RAM/disk)
    /providers       List available providers
    /clear           Clear screen
    /quit            Exit
        """)

    def cmd_model(self, args: str):
        model_path = self.config.base_dir / "memory" / "model.json"
        if not args.strip():
            if model_path.exists():
                import json
                data = json.loads(model_path.read_text(encoding="utf-8"))
                print(f"  Model: {data.get('model', 'qwen2.5-coder:7b')}")
                print(f"  Provider: {data.get('provider', 'ollama')}")
            else:
                print("  Model: qwen2.5-coder:7b (default)")
            return
        import json
        parts = args.strip().split(maxsplit=1)
        model_name = parts[0]
        provider = parts[1] if len(parts) > 1 else "auto"
        model_path.parent.mkdir(parents=True, exist_ok=True)
        json.dump({"model": model_name, "provider": provider},
                  model_path.open("w", encoding="utf-8"), indent=2)
        print(f"  Model set to: {model_name} ({provider})")

    def cmd_memory(self, _args: str):
        idx = self.config.base_dir / "memory" / "tools_index.json"
        if idx.exists():
            import json
            tools = json.loads(idx.read_text(encoding="utf-8"))
            print(f"  Tools indexed: {len(tools)}")
            for t in list(tools.keys())[:8]:
                print(f"    - {t}")
            if len(tools) > 8:
                print(f"    ... and {len(tools)-8} more")
        else:
            print("  No tools indexed")
        sessions = self.config.base_dir / "memory" / "sessions.jsonl"
        if sessions.exists():
            count = sum(1 for _ in sessions.open(encoding="utf-8"))
            print(f"  Sessions logged: {count}")
        # RAG stats
        try:
            from core.rag_memory import RAGMemory
            rag = RAGMemory(self.config.base_dir)
            stats = rag.get_stats()
            if stats.get("available"):
                print(f"  RAG collections: tools={stats.get('tools',0)}, "
                      f"conv={stats.get('conversations',0)}, "
                      f"knowledge={stats.get('knowledge',0)}")
        except Exception:
            pass

    def cmd_compact(self, _args: str):
        if not self.session_id:
            print("  No active session to compact")
            return
        result = self.brain.session_log.compress_chain(self.session_id)
        if result.get("success"):
            print(f"  Compressed: {result.get('messages_removed',0)} messages removed")
        else:
            print(f"  {result.get('error', 'Nothing to compress')}")

    def cmd_undo(self, _args: str):
        try:
            from core.undo import UndoManager
            um = UndoManager(self.config.base_dir / "memory" / "undo")
            snaps = um.list_snapshots()
            if not snaps:
                print("  No snapshots to undo")
                return
            last = snaps[-1]
            print(f"  Last snapshot: {last.get('snapshot_id','')} ({last.get('file_path','')})")
            answer = input("  Undo? [y/N] ").strip().lower()
            if answer in ("y", "yes"):
                result = um.undo_last()
                if result.get("success"):
                    print(f"  Restored: {result.get('restored', '')}")
                else:
                    print(f"  {result.get('error', 'Failed')}")
        except Exception as e:
            print(f"  Undo not available: {e}")

    def cmd_new(self, _args: str):
        self.session_id = None
        print("  New session started")

    def cmd_history(self, _args: str):
        sessions = self.config.base_dir / "memory" / "sessions.jsonl"
        if not sessions.exists():
            print("  No sessions logged")
            return
        lines = sessions.read_text(encoding="utf-8").strip().splitlines()
        print(f"  Sessions: {len(lines)}")
        for line in lines[-5:]:
            try:
                import json
                s = json.loads(line)
                task = s.get("task", "")[:50]
                model = s.get("model", "?")
                t = s.get("timestamp", "?")[:19]
                print(f"    [{t}] {model}: {task}")
            except Exception:
                pass

    def cmd_status(self, _args: str):
        import json
        data_path = self.config.base_dir / "memory" / "vitals.json"
        if data_path.exists():
            data = json.loads(data_path.read_text(encoding="utf-8"))
            print(f"  CPU:    {data.get('cpu_percent', '?')}%")
            print(f"  RAM:    {data.get('memory_used_gb','?')}/{data.get('memory_total_gb','?')} GB")
            print(f"  Disk:   {data.get('disk_used_gb','?')}/{data.get('disk_total_gb','?')} GB")
            print(f"  Uptime: {data.get('uptime_hours', '?')}h")
        else:
            print("  No vitals data")

    def cmd_providers(self, _args: str):
        from core.providers import list_providers
        for p in list_providers():
            print(f"  - {p}")

    def cmd_clear(self, _args: str):
        os.system("cls" if os.name == "nt" else "clear")

    def cmd_quit(self, _args: str):
        self._running = False

    # ── main loop ─────────────────────────────────────────────────────────
    def run(self):
        print(_BANNER)
        print("  Type /help for commands, or describe a task.\n")

        commands = {
            "/help": self.cmd_help, "/model": self.cmd_model,
            "/memory": self.cmd_memory, "/compact": self.cmd_compact,
            "/undo": self.cmd_undo, "/new": self.cmd_new,
            "/history": self.cmd_history, "/status": self.cmd_status,
            "/providers": self.cmd_providers, "/clear": self.cmd_clear,
            "/quit": self.cmd_quit, "/exit": self.cmd_quit,
        }

        while self._running:
            try:
                line = input("aegis> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n  Goodbye.")
                break

            if not line:
                continue

            # commands
            cmd = line.split()[0].lower()
            if cmd in commands:
                commands[cmd](line[len(cmd):])
                continue

            # treat as a task
            self._handle_task(line)

    def _handle_task(self, task: str):
        self._init_brain()
        try:
            print(f"\n  ⏳ Thinking...")
            result = asyncio.run(
                self.brain.handle_request(
                    task,
                    approval_fn=_cli_approval,
                    parent_session_id=self.session_id,
                )
            )
            self.session_id = getattr(result, "session_id", self.session_id)

            # display result
            if getattr(result, "success", False):
                output = getattr(result, "output", "")
                if output:
                    print(f"\n  ✓ {output[:200]}")
                tool_name = getattr(result, "tool_name", None)
                if tool_name:
                    print(f"  Tool: {tool_name}")
            else:
                err = getattr(result, "error", "Unknown error")
                print(f"\n  ✗ Error: {err}")
        except Exception as e:
            print(f"\n  ✗ {e}")


def main():
    cli = CLI()
    try:
        cli.run()
    except KeyboardInterrupt:
        print("\n  Interrupted.")


if __name__ == "__main__":
    main()
