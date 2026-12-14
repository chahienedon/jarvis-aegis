# Aegis

**Aegis** is a local, **offline-first** system-administration and diagnostic
engine. It turns natural-language requests into working administration scripts
by talking to a **local [Ollama](https://ollama.com) server** — no code or
telemetry ever leaves your machine. Two behaviors make Aegis distinctive:

- **Self-healing execution.** When a generated script errors, Aegis sends the
  traceback back to the local model, asks for a correction, and retries — up to a
  configurable number of attempts — until the task succeeds or the budget runs
  out.
- **Dynamic tool synthesis.** Every solved task is saved as a reusable Python
  helper under `tools/` and indexed in a local memory store, so Aegis grows a
  personal library of proven solutions and reuses them before asking the model
  again.

Aegis runs entirely against a local model (`qwen2.5-coder:7b`) reachable at
`http://localhost:11434/api/generate`, so it works air-gapped once the model is
pulled.

---

## Table of contents

- [Architecture](#architecture)
- [Core principles](#core-principles)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Usage](#usage) — including `auto`, `control`, `self`, `learn`, `policy`, and `model` (choose a local model)
- [WiFi Sensing (RuView)](#wifi-sensing-ruview) — presence, vital signs, fall detection via WiFi
- [NASA Tools](#nasa-tools) — 24 NASA open-source integrations
- [SWARM Agent](#swarm-agent) — 35-agent swarm orchestration
- [Configuration](#configuration)
- [Security](#security)
- [Debian Live ISO builder](#debian-live-iso-builder)

---

## Architecture

Aegis is organized as a small set of cooperating modules under a single import
root (`aegis/`). The `core/` package holds the engine; `tools/` holds built-in
and synthesized helpers; `platforms/` holds OS-specific integrations and
installers.

| Path                              | Description                                                                                      |
| --------------------------------- | ------------------------------------------------------------------------------------------------ |
| `main.py`                         | CLI entry point and daemon runner; wires config, logging, and the `run`/`daemon`/… subcommands.  |
| `server.py` · `console/`          | Local **web operator console** — loopback JSON API + the J.A.R.V.I.S front-end (`aegis console`). |
| `config.yaml`                     | User-editable configuration (Ollama, executor, security, paths, logging).                        |
| `requirements.txt`                | Runtime dependencies (core required; web-search and Windows GUI extras optional).                |
| `core/config.py`                  | Typed, frozen config dataclasses and the `Config.load()` loader.                                  |
| `core/executor.py`                | Sandboxed subprocess runner with the destructive-keyword **approval gate** and timeouts.         |
| `core/tools_mgr.py`               | Scans, saves, and imports tool modules (AST-based scanning, no import side effects).              |
| `core/memory.py`                  | Local JSON-backed index of synthesized tools with token-overlap search.                          |
| `core/brain.py`                   | Drives the **self-healing** synthesize → run → correct loop over a pluggable local model.         |
| `core/providers.py`               | **Local model backends** — Ollama and OpenAI-compatible servers; runtime model selection.        |
| `core/safety.py`                  | Confirmation guard for privileged system actions (fail-closed); shared with the executor.        |
| `core/autonomy.py`                | **Autonomous tool development** — plans a goal into tools, reuses/self-builds them.               |
| `core/self_dev.py`                | **Self-analysis / correction / improvement** of Aegis's own source (gated; protected files).     |
| `core/policy.py`                  | **Governance** — taught knowledge, soft rules, and hard constraints (enforced everywhere).       |
| `tools/web_search.py`             | Built-in DuckDuckGo search tool (library path, with a dependency-free fallback).                 |
| `tools/sys_info.py`               | Built-in OS/CPU/memory/disk metrics collector (`collect_metrics()`).                             |
| `tools/sys_control.py`            | Guarded process/program/service/command control (read-only free, destructive gated).             |
| `tools/file_analyzer.py`          | Read/analyze text/code/PDF/image/video/audio; suggests a self-built reader when one is missing.  |
| `tools/input_control.py`          | Guarded mouse & keyboard control (gated).                                                        |
| `tools/browser_control.py`        | Guarded browser automation via Selenium (gated).                                                 |
| `tools/wifi_sensing.py`           | **WiFi sensing** via RuView — presence, vital signs, fall detection, activity recognition.       |
| `tools/nasa_*.py`                 | **24 NASA open-source tools** — verification, planning, monitoring, data management.             |
| `tools/<name>.py`                 | Dynamically synthesized tools, imported as `tools.<name>`.                                        |
| `platforms/linux/sys_monitor.py` | Linux performance monitor (psutil, with `/proc` + `/sys` fallbacks).                              |
| `platforms/linux/install.sh`     | Linux dependency + optional systemd-service installer.                                            |
| `platforms/linux/iso_builder.sh` | Builds a Debian Live ISO with Aegis + Ollama preinstalled.                                        |
| `platforms/windows/win_gui.py`   | Safe wrapper over `pyautogui`/`pywinauto`/`pygetwindow` for GUI automation.                       |
| `platforms/windows/installer.ps1`| Windows setup script + `Aegis` Windows Service registration.                                      |

> Import convention: `aegis/` itself is the import root (there is **no**
> `aegis/__init__.py`). `main.py` inserts its own directory onto `sys.path`, so
> all intra-project imports are top-level, e.g. `from core.brain import Brain`.

---

## Core principles

### Offline-first

Aegis targets a **local** Ollama server only. The configured `base_url`
(`http://localhost:11434`) should always point at a local instance — never a
remote endpoint. Once `qwen2.5-coder:7b` is pulled, the engine operates with no
outbound network dependency. (The optional `web_search` tool is the one place
Aegis reaches the internet, and only when you explicitly invoke it.)

### Self-healing

When a synthesized script fails (nonzero exit / traceback on stderr), Aegis
feeds the failing code and its error back to the model, requests a corrected
module, and re-runs it. This repeats up to `executor.max_correction_attempts`
times. If every attempt fails, Aegis reports the last error instead of leaving
you with a broken script.

```
request ──► search memory ──► (hit? reuse) ──► execute
                 │                                 │
                 └── miss ─► synthesize ─► execute ─┤
                                                    ▼
                                        success? ──► save tool + index
                                            │no
                                            ▼
                                   correct_code(traceback) ──┐
                                            ▲                │
                                            └──── retry ◄─────┘
                                     (up to max_correction_attempts)
```

### Dynamic tool synthesis

A successful solution is written to `tools/<module_name>.py` and registered in
the memory index with its task description and tags. On future requests, Aegis
searches memory first and prefers reusing a strong match over generating new
code — so it gets faster and more reliable the more you use it.

---

## Prerequisites

- **Python 3.10+**
- **[Ollama](https://ollama.com/download)** running locally, with the target
  model pulled:

  ```bash
  # Start the local server (if not already running as a service)
  ollama serve

  # Pull the code-capable model Aegis uses
  ollama pull qwen2.5-coder:7b
  ```

- Python dependencies from `requirements.txt`. Core deps (`PyYAML`, `requests`,
  `aiohttp`, `psutil`) are required; `duckduckgo-search` (web search) and the
  Windows GUI packages (`pyautogui`, `pywinauto`, `pygetwindow`) are optional and
  guarded — Aegis imports and runs without them.

---

## Installation

The platform installers create a virtual environment, install
`requirements.txt`, optionally pull the Ollama model, and optionally register
Aegis as a background service.

### Windows

Run the PowerShell installer from an **elevated (Administrator)** session:

```powershell
# From the repository root
powershell -ExecutionPolicy Bypass -File .\platforms\windows\installer.ps1
```

This creates `aegis\.venv`, installs dependencies, checks for Ollama (and pulls
`qwen2.5-coder:7b` if Ollama is present), and registers a Windows Service named
**Aegis** that runs `main.py daemon`.

Manage the service with:

```powershell
Start-Service Aegis
Stop-Service  Aegis
Get-Service   Aegis
```

Uninstall (stops and removes the service):

```powershell
powershell -ExecutionPolicy Bypass -File .\platforms\windows\installer.ps1 -Uninstall
```

### Linux

Run the installer from the repository root:

```bash
# Base install: venv + dependencies
./platforms/linux/install.sh

# Also install Ollama via the official script (if missing)
./platforms/linux/install.sh --with-ollama

# Also register a systemd service that runs `main.py daemon`
./platforms/linux/install.sh --with-service

# See all options
./platforms/linux/install.sh --help
```

The script detects your package manager (`apt`/`dnf`/`pacman`), installs
`python3`, `python3-venv`, `python3-pip`, and `curl`, then creates `aegis/.venv`
and installs the Python requirements.

### Manual install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

---

## Usage

All functionality is exposed through `main.py` subcommands. A global
`--config PATH` option selects an alternate `config.yaml`.

```bash
python main.py [--config PATH] <command> [args]
```

### `run` — solve one task

Builds the engine and runs a single request through the self-healing loop,
printing the result.

```bash
python main.py run "list the top 5 processes by memory usage"
```

### `daemon` — service loop

Reads tasks line-by-line from **stdin** and services each one, exiting cleanly on
EOF, `Ctrl-C`, or `SIGTERM`. This is the mode the Windows Service and systemd
unit run.

```bash
python main.py daemon
# then type tasks, one per line; Ctrl-D (Linux) / Ctrl-Z⏎ (Windows) to end
```

### `list-tools` — show the tool catalogue

Scans `tools/` and prints every available function with its module, signature,
and docstring (the same catalogue the model sees in its system prompt).

```bash
python main.py list-tools
```

### `sysinfo` — system metrics

Pretty-prints aggregated OS, CPU, memory, and disk metrics via
`tools.sys_info.collect_metrics()`.

```bash
python main.py sysinfo
```

### `health` — check Ollama reachability

Reports whether the local Ollama server responds (a quick way to verify your
offline model backend before running tasks).

```bash
python main.py health
```

### `version` — print the Aegis version

```bash
python main.py version
```

### `auto` — autonomous tool development

Give Aegis a high-level goal. It asks the local model to decompose the goal into
the discrete tools required, **reuses** any that already exist, and
**synthesizes + self-heals + saves** the missing ones — growing its own toolset.

```bash
python main.py auto "Produce a health report of this machine: CPU load, memory, disk, and top processes"
```

Each built tool lands in `tools/` (and the memory index) and is reusable
afterwards, both through Aegis and standalone. Building never performs
destructive actions on its own: synthesized code still runs through the executor
approval gate, and any control functions it calls fail closed without
confirmation.

### `control` — guarded system & program control

Directly control processes, programs, and services. **Read-only** actions run
freely; **state-changing** actions are gated by the confirmation guard (see
[Security](#security)).

```bash
python main.py control ps 10                 # top 10 processes by memory (read-only)
python main.py control find chrome           # find processes by name (read-only)
python main.py control services ssh          # list services matching "ssh" (read-only)
python main.py control service Spooler status# service status (read-only)

python main.py control kill 12345            # terminate PID 12345      (gated)
python main.py control kill notepad --force  # force-kill by name       (gated)
python main.py control run "ipconfig /all"   # run a system command     (gated)
python main.py control start notepad.exe     # launch a program         (gated)
python main.py control service Spooler stop  # stop a service           (gated)
```

Gated actions prompt for `[Y/N]` confirmation. In a non-interactive shell they
**fail closed** (deny) rather than hang. Add `--approve-all` only in a
disposable sandbox to auto-confirm.

### `self` — self-analysis, correction & improvement

Aegis can inspect and improve **its own source code**.

```bash
python main.py self analyze                    # read-only health report of the codebase
python main.py self check                      # compile-check every source file
python main.py self correct                    # fix its own compile errors (gated, model)
python main.py self improve core/memory.py "add a clear() method"   # improve a file (gated)
```

`analyze` and `check` are read-only. `correct` and `improve` ask the local model
for changes and **write to Aegis's own source only after confirmation** — every
edit is backed up, re-compiled, and **auto-rolled-back if it no longer compiles**.
Safety-critical files are protected and cannot be auto-edited (see
[Security](#security)).

### `learn` — teach Aegis knowledge

Give Aegis facts or instructions it should know and apply; they are injected into
the model's system prompt.

```bash
python main.py learn add "Backups live on drive E:; never delete them." --tags backup
python main.py learn list
python main.py learn remove k1
```

### `policy` — rules & hard constraints

Manage the **rules** Aegis follows (soft, prompt-level guidance) and the
**constraints** it can never cross (hard limits enforced by the executor and the
control layer — **not even `--approve-all` bypasses a constraint**).

```bash
python main.py policy add-rule "Always report disk sizes in GB."
python main.py policy add-constraint forbid_keyword  "secret_wipe" "no wiping commands"
python main.py policy add-constraint forbid_path     "C:\Windows\System32" "never touch System32"
python main.py policy add-constraint forbid_process  "sqlservr" "never kill the database"
python main.py policy add-constraint forbid_regex    "rm\s+-rf\s+/" "no root wipes"
python main.py policy list
python main.py policy remove-constraint c1
```

Constraint kinds: `forbid_keyword` (substring), `forbid_path` (substring path),
`forbid_regex` (regular expression), `forbid_process` (process name, for
`control kill`). Any generated code, command, or kill target that matches a
constraint is **blocked outright** — see [Security](#security).

### `model` — choose a local model / backend

Aegis is offline-first but model-agnostic: use any model you have installed
locally, in Ollama or in an OpenAI-compatible local server (LM Studio, llama.cpp
`server`, vLLM, LocalAI).

```bash
python main.py model list                 # list locally-installed models
python main.py model current              # show the active backend + model
python main.py model use llama3.1:8b      # switch model (must be installed locally)

# point Aegis at another local backend:
python main.py model provider openai --base-url http://localhost:1234/v1 --model my-model
python main.py model provider ollama      # switch back to Ollama
python main.py model reset                # revert to the config.yaml default
```

`model use` refuses a model that isn't installed locally, and a non-local
endpoint is rejected (offline-first). The choice is stored in `memory/model.json`
and applies to every command — it never modifies `config.yaml`.

To use the **duri** engine (a pure-C, disk-streaming Llama-3-8B) as the brain,
after building it (WSL2 + duri's `setup.sh`):

```bash
python main.py model provider duri --dir D:\duri
```

duri only becomes the brain once its health check confirms it actually runs;
otherwise your current backend is left unchanged.

### `console` — J.A.R.V.I.S web operator console

Serve a local web console (the "Operator Console" design): a three-pane UI with
live system vitals, the model/health status, the synthesized-tool catalogue, and
a prompt that runs tasks through the self-healing loop and renders the result.

```bash
python main.py console            # opens http://127.0.0.1:8765 in your browser
python main.py console --port 9000 --no-open
```

Stdlib-only and **loopback-only** (offline-first). Destructive commands are
denied from the browser (fail-closed) — use the CLI for those.

### `read` — analyze a file (text / code / PDF / image / video / audio)

```bash
python main.py read report.pdf
python main.py read screenshot.png --json
```

Reads text/code/JSON/CSV natively; PDF/image/video/audio via optional libraries.
When a reader is missing, it prints the exact tool Aegis can **build for itself**
(`aegis auto "…"`).

### Approvals

By default, generated commands that match a destructive keyword pause for
interactive `[Y/N]` approval (see [Security](#security)). For fully sandboxed,
unattended runs you may pass:

```bash
python main.py --approve-all run "…"
```

> **`--approve-all` is dangerous.** It auto-accepts every destructive-command
> prompt. Only use it inside a disposable, sandboxed environment.

---

## Configuration

Settings live in `config.yaml` (or a file passed via `--config`). Paths are
resolved relative to the config file's directory unless given as absolute paths.

Key sections:

- **`ollama`** — `base_url`, `generate_endpoint`, `model`, `timeout_seconds`,
  `temperature`, `max_tokens`. Keep `base_url` pointed at a local server.
- **`executor`** — `timeout_seconds` (per-script wall clock),
  `max_correction_attempts` (self-healing retries), and optional
  `temp_dir` / `python_executable` / `bash_executable` overrides.
- **`security`** — `require_approval`, `auto_approve`, and the
  `destructive_keywords` list that drives the approval gate.
- **`paths`** — `tools_dir`, `memory_file`, `log_file`.
- **`logging`** — `level` (`DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`).

---

## Security

Aegis **generates and executes code locally**. Treat every generated script as
untrusted until you have reviewed it, and run Aegis only in a **trusted or
sandboxed environment** — a VM, container, or disposable machine — never on a
system where accidental damage would be costly.

### Destructive-keyword approval gate

Before running any script, the executor scans the code (case-insensitively) for
the substrings listed in `security.destructive_keywords` (e.g. `rm -rf`,
`format `, `mkfs`, `diskpart`, `shutdown`, `remove-item -recurse`, the classic
fork bomb, and more). The gate behaves as follows:

1. If `security.require_approval` is **false**, code runs without a prompt.
2. If `security.auto_approve` is **true**, matching code runs after logging a
   warning (intended only for sandboxes).
3. Otherwise, when a keyword matches, execution **halts** and asks for explicit
   `[Y/N]` approval, listing the matched keywords and the code. The script runs
   **only** if you answer yes.

When `require_approval` is true and `auto_approve` is false, this gate cannot be
bypassed for code that matches a destructive keyword. Every approval decision is
logged.

Extend `destructive_keywords` to match your environment's risk profile. Because
the scan is a substring match, keep the interactive gate enabled for real
administrative work, and reserve `auto_approve` / `--approve-all` for throwaway
sandboxes.

### System & program control guard

The `control` subcommand and `tools/sys_control.py` perform real administrative
actions (killing processes, running commands, controlling services). These route
through `core/safety.py`, which mirrors the executor's approval model so the
safety posture is identical everywhere:

- **Read-only** actions (`ps`, `find`, `services`, `service … status`) run
  without a prompt.
- **Elevated / destructive** actions (`kill`, `run`, `start`, `service`
  start/stop/restart/enable/disable) require confirmation. Running a command is
  additionally escalated to *destructive* when it matches a
  `destructive_keywords` entry.
- The guard **fails closed**: EOF, a non-interactive terminal, a declined
  prompt, or any callback error all **deny** the action. This makes it safe for
  an unattended synthesized tool to *call* a control function — the call is
  denied, never silently executed.
- `kill_process` refuses to target protected PIDs (0, 1/4, and Aegis's own
  process).

Policy is shared with the executor: `require_approval=False` disables gating and
`auto_approve=True` (or `--approve-all`) auto-confirms — both intended only for
sandboxes. Every decision is logged.

### Self-modification guard

The `self` subcommand can rewrite Aegis's own code, so it is fenced in:

- **Protected files are never auto-edited**: `core/safety.py`,
  `core/executor.py`, `core/self_dev.py`, and `config.yaml`. A model-driven
  change can therefore never disable or weaken Aegis's own guard rails — edit
  those by hand.
- Every write to Aegis's source is a **destructive action** through the same
  guard: it requires confirmation and **fails closed inside the execution
  sandbox**, so a synthesized/autonomous tool cannot rewrite Aegis.
- Each change is **backed up** (`<file>.bak`), **re-verified** with
  `py_compile`, and **automatically rolled back** if it breaks compilation.

Fully-unattended self-modification is intentionally not offered: a program that
can silently rewrite itself can silently remove its own safeguards.

### Rules & hard constraints (governance)

`aegis policy` lets you shape Aegis's behaviour with two levels of control:

- **Rules** are soft guidance injected into the model's system prompt (advisory).
- **Constraints** are **hard limits** the code enforces. Before any script runs,
  the executor scans it against every constraint; `control run` scans the
  command; `control kill` checks the target's process name. A match is **blocked
  outright** and reported — a constraint takes precedence over *every* approval
  path, including `auto_approve` and `--approve-all`. This is how you give Aegis
  limits it cannot cross even when acting autonomously.

Like the sandbox marker, constraints are a pattern-matching guard rail against
accidental or model-driven harm, not a defence against deliberately obfuscated
code; for that, run Aegis inside a VM/container.

---

## WiFi Sensing (RuView)

Aegis integrates **[RuView](https://github.com/ruvnet/RuView)** (86k+ stars,
MIT license) — a WiFi sensing platform that turns ordinary WiFi signals into
real-time spatial intelligence without cameras or wearables.

### What it senses

| Capability | Method | Range |
|---|---|---|
| **Presence detection** | Phase variance / trained model | Through walls, <1 ms |
| **Breathing rate** | Bandpass 0.1–0.5 Hz, circular variance | 6–30 BPM |
| **Heart rate** | Bandpass 0.8–2.0 Hz, zero-crossing | 40–120 BPM |
| **Fall detection** | Phase-acceleration + 3-frame debounce | <200 ms |
| **Activity recognition** | Motion-band power + phase acceleration | Real-time |
| **Multi-person count** | Adaptive P95 normalisation | Self-calibrating |
| **17-keypoint pose** | MM-Fi SOTA (82.69% PCK@20) | Through walls |

### Hardware options

| Option | Cost | Full CSI | Capabilities |
|---|---|---|---|
| ESP32-S3 + Cognitum Seed | ~$140 | Yes | Full: presence, vitals, pose, 105 edge modules |
| ESP32 Mesh (3–6 nodes) | ~$54 | Yes | Full without persistent memory |
| ESP32-C6 Research Node | ~$10 | Yes | WiFi 6 sensing |
| Intel 5300 / Atheros | ~$50–100 | Yes | Full CSI with 3x3 MIMO |
| Any WiFi Laptop | $0 | No | RSSI-only coarse presence |

### Quick start

```bash
# Option 1: Docker (simulated data, no hardware)
docker run -p 3000:3000 ruvnet/wifi-densepose:latest

# Option 2: Python package
pip install ruview
# or: pip install wifi-densepose

# Option 3: Full system with ESP32
pip install "ruview[client]"
```

### Using from Aegis

The `wifi_sensing` tool provides these functions:

```python
from tools.wifi_sensing import (
    check_status,           # backend status & version
    detect_presence,        # presence detection by zone
    get_breathing_rate,     # breathing rate extraction
    get_heart_rate,         # heart rate extraction
    detect_fall,            # fall detection status
    get_activity,           # activity classification
    count_people,           # people counting by zone
    start_sensing_session,  # start a sensing session
    stop_sensing_session,   # stop a session
    list_sessions,          # list active sessions
    get_docker_status,      # Docker availability check
    get_hardware_info,      # compatible hardware list
    get_edge_modules,       # 105 available edge modules
    get_model_info,         # pretrained model details
)
```

### Edge modules (105 cogs)

RuView ships 105 pre-built edge modules for:
- **Health** (14): fall-detect, sleep-apnea, breathing-sync, cardiac-arrhythmia, seizure-detect, vital-trend…
- **Security** (14): intrusion, gunshot-detect, glass-break, behavioral-profiler, tailgating…
- **Building** (11): occupancy-zones, hvac-presence, lighting-zones, energy-audit, smoke-fire…
- **Retail** (7): customer-flow, dwell-heatmap, queue-length, parking-occupancy…
- **Industrial** (7): clean-room, forklift-proximity, structural-vibration, ppe-compliance…

### Pretrained models

| Model | Accuracy | Size | Download |
|---|---|---|---|
| `wifi-densepose-pretrained` | 82.3% temporal-triplet | 8 KB (4-bit) | `huggingface-cli download ruvnet/wifi-densepose-pretrained` |
| `wifi-densepose-mmfi-pose` | 82.69% torso-PCK@20 | 75K params | `huggingface-cli download ruvnet/wifi-densepose-mmfi-pose` |

---

## NASA Tools

Aegis includes **24 NASA open-source tool integrations** for software
verification, mission planning, system monitoring, and data management.

### Tool categories

| Category | Tools | Purpose |
|---|---|---|
| **Verification** | `nasa_java_pathfinder`, `nasa_ikos`, `nasa_europa`, `nasa_robus2` | Static analysis, model checking, fault tolerance |
| **Planning** | `nasa_plexil5`, `nasa_openspife` | Autonomous planning, execution |
| **Monitoring** | `nasa_nodemon`, `nasa_gmsec`, `nasa_fprime` | Runtime monitoring, telemetry, flight software |
| **Data** | `nasa_cmr`, `nasa_appeears`, `nasa_laads` | Earth science data, climate metrics |
| **Optimization** | `nasa_openmdao`, `nasa_dymos` | Multidisciplinary design, trajectory optimization |
| **AI/ML** | `nasa_nuanomica`, `nasa_mariana` | Neural networks, deep learning |
| **GIS** | `nasa_worldwind`, `nasa_openstack` | 3D globe, geospatial visualization |
| **Systems** | `nasa_certware`, `nasa_oodt`, `nasa_senssoft`, `nasa_cfe`, `nasa_mds`, `nasa_ness` | Certification, data management, flight engineering |

### Usage

All NASA tools follow the Aegis pattern:
- Located in `tools/nasa_*.py`
- Auto-discovered by `ToolsManager.scan()`
- Include `TOOL_INFO` metadata for the Programs view
- Run via the console or CLI

---

## SWARM Agent

Aegis includes a **35-agent swarm orchestration system** with 7 tiers:

| Tier | Agents | Purpose |
|---|---|---|
| **Core** | Strategist, Tactician, Synthesizer, Executor, Reflector | Orchestration and decision-making |
| **Analysis** | Coder, Researcher, Analyst, Reviewer, Optimizer | Code and data analysis |
| **Creative** | Writer, Designer, Inventor, Critic, Adapter | Content and innovation |
| **Support** | Memory, Monitor, Reporter, Coordinator, Validator | Infrastructure and monitoring |
| **Security** | Sentinel, Auditor, Guardian, Forensic, encrypt | Security and compliance |
| **Domain** | DevOps, DataEngineer, ML Engineer, DB Admin, CloudArch | Specialized operations |
| **Social** | Negotiator, Empath, Translator, Mediator, Diplomat | Communication and coordination |

### Usage

Enable swarm mode in the console via the 🐝 Swarm toggle button, or use the
CLI to run multi-agent tasks through the SWARM orchestrator.

---

## Debian Live ISO builder

`platforms/linux/iso_builder.sh` automates customizing a **Debian Live ISO** so
that Aegis — and a local Ollama with `qwen2.5-coder:7b` — ships preinstalled and
starts as a systemd service on boot. This lets you deploy a fully offline Aegis
appliance from bootable media.

At a high level the script:

1. Checks for `xorriso`, `squashfs-tools`, `rsync`, and root privileges.
2. Extracts the source ISO into a writable tree.
3. Unpacks `live/filesystem.squashfs` into a chroot.
4. Enters the chroot to install prerequisites, install Ollama, pull the model,
   copy the Aegis workspace to `/opt/aegis`, build a venv, and enable
   `aegis.service`.
5. Repacks the squashfs, refreshes checksums, and rebuilds a bootable
   `aegis-live.iso` (preserving El Torito / EFI boot).

It must run on a Debian host with the listed tools installed, and the
squashfs/mount/repack phases require root. See the heavily-commented script for
exact prerequisites and usage; pass `--help` for options.

```bash
sudo ./platforms/linux/iso_builder.sh --help
```

> The pulled model is large; the builder notes where that step can be deferred if
> you prefer to pull the model on first boot instead of baking it into the image.
