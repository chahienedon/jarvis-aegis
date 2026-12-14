# Jarvis / AEGIS

**AEGIS** is a local, **offline-first** system-administration and diagnostic
engine. It turns natural-language requests into working administration scripts
by talking to a **local [Ollama](https://ollama.com) server** — no code, no
prompts and no telemetry ever leave the machine.

**Jarvis** is the operator layer around it: a web console, a Claude CLI bridge,
and an agent integration layer (ECC).

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Ollama](https://img.shields.io/badge/LLM-Ollama%20local-black)](https://ollama.com)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

---

## Why it is different

- **Self-healing execution.** When a generated script fails, the traceback is
  sent back to the local model, which is asked for a correction. AEGIS retries —
  up to a configurable budget — until the task succeeds or the attempts run out.
- **Dynamic tool synthesis.** Every solved task is saved as a reusable Python
  helper under `tools/` and indexed in local memory, so AEGIS grows a personal
  library of proven solutions and reuses them before asking the model again.
- **Fail-closed safety.** A sandboxed executor, a destructive-keyword approval
  gate, a `RiskLevel` confirmation guard and a policy engine all run before
  anything touches the host.

It runs entirely against a local model (`qwen2.5-coder:7b` by default) reachable
at `http://localhost:11434/api/generate`, so it works air-gapped once the model
is pulled.

## Capabilities

| Area | Modules |
| --- | --- |
| **Core engine** | `brain.py` (synthesize → run → correct), `executor.py`, `tools_mgr.py`, `memory.py`, `providers.py` |
| **Autonomy** | `autonomy.py` plans a goal into tools; `self_dev.py` analyses and improves AEGIS's own source (gated, protected files); `plan_mode.py`, `mission.py` |
| **Multi-agent** | `swarm.py` (35-agent orchestrator), `multi_agent.py`, `agents.py`, `collaboration.py` |
| **Memory & RAG** | `cognitive_memory.py` (ChromaDB), `rag_memory.py`, `memory_consolidation.py`, `context_compaction.py` |
| **Operations** | `daemon.py`, `heartbeat.py`, `cron_engine.py`, `watcher.py`, `session_manager.py`, `undo.py` |
| **Interfaces** | `server.py` + `console/` (J.A.R.V.I.S web UI, port **8765**), `ws_server.py`, `telegram_bot.py`, `voice.py`, `slash_commands.py` |
| **Integrations** | ECC bridge (`ecc_*.py`: rules, hooks, memory, plan canvas, skill→tool, agent shield), `git_integration.py`, `github_integration.py`, `cicd.py`, `marketplace.py`, `plugin_hooks.py` |
| **Safety & audit** | `safety.py`, `sandbox.py`, `security.py`, `policy.py`, `tool_policy.py`, `audit.py`, `auto_review.py` |
| **Learning** | `rl_env.py`, `rl_policy.py`, `rl_self_mod.py`, `analytics.py` |

## Repository layout

```
Jarvis/
├── aegis/                  # the engine (this is the main package)
│   ├── main.py             # CLI entry point: run / daemon / console
│   ├── server.py           # loopback JSON API + web console host
│   ├── config.yaml         # user-editable configuration
│   ├── core/               # engine modules (see table above)
│   ├── tools/              # built-in tools + synthesized helpers
│   ├── console/            # J.A.R.V.I.S front-end
│   ├── platforms/          # OS-specific integrations and installers
│   └── memory/             # JSON-backed tool index and runtime state (not versioned)
├── ECC/                    # agent integration workspace (rules, memory, hooks)
├── claude_cli.py           # small CLI bridge to call Claude and get responses
├── claude_service.py       # service wrapper around it
└── claude-team-research-2026.md
```

## Requirements

- Python **3.11+**
- [Ollama](https://ollama.com) running locally with a code model:
  ```bash
  ollama pull qwen2.5-coder:7b
  ```
- Optional extras: ChromaDB (semantic memory), faster-whisper + Piper (voice),
  PyAutoGUI / pywinauto (Windows GUI automation)

## Installation

```bash
git clone https://github.com/chahienedon/jarvis-aegis.git
cd jarvis-aegis

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r aegis/requirements.txt
```

## Usage

```bash
python aegis/main.py run "free disk space on C: without touching user data"
python aegis/main.py daemon
python aegis/main.py console          # web operator console on http://127.0.0.1:8765
```

Configuration lives in `aegis/config.yaml`: model endpoint, executor timeouts,
approval policy, storage paths and logging.

## Security model

- The API binds to **loopback only** by default.
- Every privileged or destructive action passes through an approval gate that
  can only fail **closed**.
- Synthesized tools are scanned with AST before being imported — importing a
  tool never executes it.
- Secrets (`.env`, `memory/api_keys.json`, `memory/telegram.json`,
  `memory/providers.json`, `memory/session_log.json`) are git-ignored.

See `aegis/README.md` for the full engineering documentation, including the
Debian Live ISO builder, the WiFi-sensing (RuView) module and the NASA tool
integrations.

## License

Distributed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE).
