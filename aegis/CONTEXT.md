# AEGIS — Project Context

**Last updated:** 2026-07-26

## What is Aegis?

Aegis is a local, **offline-first** system-administration and diagnostic engine
that turns natural-language requests into working administration scripts via a
local Ollama server. It features self-healing execution, dynamic tool synthesis,
and a full web operator console (J.A.R.V.I.S).

**Location:** `D:\Jarvis\aegis`
**Model:** `qwen2.5-coder:7b` (local Ollama)
**Port:** 8765 (web console)

---

## Architecture

```
aegis/
├── main.py                    # CLI entry point
├── server.py                  # HTTP server + JSON API
├── config.yaml                # Configuration
├── requirements.txt           # Dependencies
├── console/
│   └── index.html             # J.A.R.V.I.S web console
├── core/
│   ├── brain.py               # Self-healing orchestration
│   ├── executor.py            # Sandboxed code execution
│   ├── tools_mgr.py           # AST-based tool scanning
│   ├── memory.py              # Local memory index
│   ├── safety.py              # RiskLevel + confirmation guard
│   ├── providers.py           # Ollama / OpenAI backends
│   ├── autonomy.py            # Autonomous tool development
│   ├── self_dev.py            # Self-analysis & improvement
│   ├── policy.py              # Rules & hard constraints
│   ├── swarm.py               # 35-agent SWARM orchestrator
│   ├── multi_agent.py         # Multi-agent execution
│   ├── ws_server.py           # WebSocket server
│   ├── delivery.py            # Email/SMTP delivery
│   ├── database.py            # SQLite/PostgreSQL storage
│   ├── tool_exchange.py       # Tool import/export
│   └── cron.py                # Scheduled tasks
├── tools/
│   ├── sys_info.py            # OS/CPU/memory/disk metrics
│   ├── sys_control.py         # Process/service control
│   ├── file_analyzer.py       # Multimodal file analysis
│   ├── web_search.py          # DuckDuckGo search
│   ├── input_control.py       # Mouse/keyboard control
│   ├── browser_control.py     # Selenium automation
│   ├── wifi_sensing.py        # RuView WiFi sensing ← NEW
│   ├── nasa_*.py              # 24 NASA tools
│   └── <synthesized>.py       # Auto-generated tools
├── memory/
│   ├── tools_index.json       # Tool index
│   ├── experiences.json       # Learned solutions
│   └── model.json             # Active model config
├── platforms/
│   ├── linux/
│   │   ├── install.sh
│   │   ├── iso_builder.sh
│   │   └── sys_monitor.py
│   └── windows/
│       ├── installer.ps1
│       └── win_gui.py
└── docs/
    └── AEGIS_NASA_TOOLS.md    # NASA tools documentation
```

---

## Core Systems

### 1. Self-Healing Execution
- Generates Python scripts from natural language
- Executes in sandboxed subprocess
- On failure: feeds traceback → model → retry (up to N attempts)
- Successful scripts saved to `tools/` for reuse

### 2. Dynamic Tool Synthesis
- `core/tools_mgr.py` scans `tools/*.py` via AST (no imports)
- Extracts function signatures and docstrings
- Models see available tools in system prompt
- New tools indexed in `memory/tools_index.json`

### 3. Safety System
- `core/safety.py`: `RiskLevel` enum (SAFE, ELEVATED, DESTRUCTIVE)
- Destructive keyword approval gate
- System & program control guard
- Self-modification guard (protected files)
- Policy constraints (hard limits, cannot be bypassed)

### 4. SWARM Agent (35 agents, 7 tiers)
- `core/swarm.py`: `SwarmOrchestrator` class
- Tiers: Core, Analysis, Creative, Support, Security, Domain, Social
- Integrated into console via swarm mode toggle
- `/api/run` endpoint supports `swarm` mode

### 5. Multi-Agent Execution
- `core/multi_agent.py`: parallel agent execution
- Console toolbar toggle for multi-agent mode

### 6. Provider System
- `core/providers.py`: Ollama + OpenAI-compatible backends
- Runtime model selection via `main.py model`
- Stored in `memory/model.json`

---

## Integrations

### NASA Tools (24 tools)
All in `tools/nasa_*.py`, auto-discovered by ToolsManager:

| Category | Tools |
|---|---|
| Verification | `nasa_java_pathfinder`, `nasa_ikos`, `nasa_europa`, `nasa_robus2` |
| Planning | `nasa_plexil5`, `nasa_openspife` |
| Monitoring | `nasa_nodemon`, `nasa_gmsec`, `nasa_fprime` |
| Data | `nasa_cmr`, `nasa_appeears`, `nasa_laads` |
| Optimization | `nasa_openmdao`, `nasa_dymos` |
| AI/ML | `nasa_nuanomica`, `nasa_mariana` |
| GIS | `nasa_worldwind`, `nasa_openstack` |
| Systems | `nasa_certware`, `nasa_oodt`, `nasa_senssoft`, `nasa_cfe`, `nasa_mds`, `nasa_ness` |

Each tool includes:
- `TOOL_INFO` dict with metadata
- Guarded imports
- Offline-capable design
- Reference links

### RuView WiFi Sensing (NEW)
`tools/wifi_sensing.py` wraps the RuView / WiFi-DensePose library:
- Presence detection (through walls)
- Breathing rate (6-30 BPM)
- Heart rate (40-120 BPM)
- Fall detection (<200 ms)
- Activity recognition
- Multi-person counting
- 105 edge modules
- Hardware: ESP32-S3 ($9) to full mesh ($140)

---

## Web Console (J.A.R.V.I.S)

### Views
| View | Description |
|---|---|
| Console | Main chat interface with self-healing execution |
| Agent | Agent capabilities and configuration |
| Projects | Project folder management |
| Tools | Detailed tool management (51+ tools) |
| Programs | All programs with NASA metadata and filtering |
| Monitor | Real-time system telemetry |
| Daemon | Background service management |
| Advanced | Audit, undo, watch, plugins |
| Swarm | 35-agent swarm orchestration |
| Files | File browser |
| Settings | Providers, MCP servers, configuration |

### API Endpoints
- `/api/run` — Execute tasks (supports multi_agent, swarm modes)
- `/api/tools/list` — List all tools
- `/api/tools/create` — Create new tools
- `/api/programs/list` — List all programs with metadata
- `/api/heartbeat/*` — Heartbeat monitoring
- `/api/cron/*` — Scheduled tasks
- `/api/swarm/*` — Swarm orchestration
- `/api/mcp/*` — MCP server management
- `/api/session/*` — Session management

---

## Tool Patterns

### Standard Tool Structure
```python
"""Tool description."""
from __future__ import annotations
import logging
from typing import Any, Dict

logger = logging.getLogger("aegis.tools.<name>")

TOOL_INFO: Dict[str, Any] = {
    "name": "<name>",
    "description": "...",
    "category": "monitoring|verification|planning|...",
    "risk_level": "low|medium|high",
    "offline_capable": True,
    "nasa_origin": False,
    "reference": "https://...",
    "requires": [],
}

def run() -> Dict[str, Any]:
    """Main entry point."""
    return {"status": "ok"}
```

### NASA Tool Pattern
```python
from core.safety import RiskLevel, check_risk

@check_risk(RiskLevel.LOW, "nasa_<name>")
def analyze(...) -> Dict[str, Any]:
    ...
```

### Guarded Import Pattern
```python
try:
    import optional_dep
    DEP_AVAILABLE = True
except ImportError:
    DEP_AVAILABLE = False
```

---

## Configuration

### config.yaml Key Sections
- `ollama` — base_url, model, timeout, temperature
- `executor` — timeout, max_correction_attempts
- `security` — require_approval, auto_approve, destructive_keywords
- `paths` — tools_dir, memory_file, log_file
- `logging` — level (DEBUG/INFO/WARNING/ERROR)

### Memory Files
- `memory/tools_index.json` — Tool catalog with signatures
- `memory/experiences.json` — Learned solutions
- `memory/model.json` — Active model configuration
- `memory/knowledge.json` — Taught knowledge

---

## Running

```bash
# CLI
python main.py run "task description"
python main.py daemon
python main.py console

# Web Console
python main.py console          # http://127.0.0.1:8765
python main.py console --port 9000

# Windows Service
Start-Service Aegis
Stop-Service Aegis
```

---

## Development Notes

### Tool Discovery
- `ToolsManager.scan()` reads `tools/*.py` via AST
- Skips `__init__.py`, `_`-prefixed files
- Extracts top-level function signatures
- No imports executed (safe scanning)

### NASA Tools — Fixed
- 20+ NASA tools import `check_risk` from `core.safety` ✅
- `check_risk` decorator exists in `safety.py` ✅
- `RiskLevel.LOW/MEDIUM/HIGH` aliases defined ✅
- NASA tools also have `@check_risk` decorator + direct-call guard

### Console Features
- Swarm mode toggle button
- Multi-agent mode toggle
- Programs view with NASA metadata
- Real-time vitals polling (3s intervals)
- Session history sidebar
- Model selector dropdown

---

## External References

- **RuView:** https://github.com/ruvnet/RuView
- **Ollama:** https://ollama.com
- **qwen2.5-coder:** https://ollama.com/library/qwen2.5-coder
- **NASA Code:** https://code.nasa.gov
- **WiFi DensePose:** https://pypi.org/project/wifi-densepose/
