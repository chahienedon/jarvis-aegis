# AEGIS Documentation

## Overview

AEGIS (Autonomous Executive Governance & Integrity System) is a local, offline-first system administration and diagnostic engine. It uses local AI (Ollama with qwen2.5-coder:7b) to understand tasks, synthesize solutions, and execute them with safety controls.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         AEGIS System                           │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────┐         │
│  │   Brain     │◄──►│  Executor   │◄──►│   Safety    │         │
│  │  (AI Core)  │    │ (Sandbox)   │    │  (Guards)   │         │
│  └──────┬──────┘    └──────┬──────┘    └─────────────┘         │
│         │                   │                                   │
│         ▼                   ▼                                   │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────┐         │
│  │  Memory     │    │  Tools Mgr  │    │   Policy    │         │
│  │ (Store)     │    │ (Catalog)   │    │ (Rules)     │         │
│  └─────────────┘    └─────────────┘    └─────────────┘         │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                    Tools Directory                      │   │
│  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐       │   │
│  │  │  sys    │ │  web    │ │  nasa   │ │ custom  │       │   │
│  │  │  info   │ │ search  │ │  tools  │ │  tools  │       │   │
│  │  └─────────┘ └─────────┘ └─────────┘ └─────────┘       │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

## Core Components

### 1. Brain (`core/brain.py`)

The Brain is the AI orchestration core. It:

- Receives user requests
- Queries the local Ollama model for understanding
- Decomposes tasks into tool calls
- Handles self-healing (retries with corrections)
- Returns structured results

**Flow:**
```
User Request → Brain → Ollama Query → Tool Selection → Execution → Result
```

### 2. Executor (`core/executor.py`)

The Executor runs tool code in a sandboxed environment:

- Validates code before execution
- Applies safety checks
- Enforces timeouts
- Captures output and errors
- Supports operator approval for risky actions

### 3. Safety (`core/safety.py`)

The Safety module gates dangerous operations:

```python
class RiskLevel(Enum):
    LOW = "low"        # Read-only operations
    MEDIUM = "medium"  # System queries
    HIGH = "high"      # Destructive actions
```

- LOW: Auto-approved
- MEDIUM: Logged, auto-approved
- HIGH: Requires operator confirmation (unless `--approve-all`)

### 4. Memory (`core/memory.py`)

Stores synthesized tools for reuse:

- Token-overlap search (no embeddings needed)
- Atomic writes (crash-safe)
- Records: name, description, file path, tags

### 5. Policy (`core/policy.py`)

Three types of governance:

| Type | Purpose | Enforcement |
|------|---------|-------------|
| Knowledge | Taught lessons | Injected into prompt |
| Rules | Soft guidance | Advisory |
| Constraints | Hard limits | Enforced (cannot bypass) |

### 6. Tools Manager (`core/tools_mgr.py`)

Discovers and manages tools:

- **Scan**: Static AST parsing (no imports)
- **Save**: Write new tools to `tools/`
- **Load**: Import modules on demand

## NASA Tools Integration

### Tool Categories

The 24 NASA tools are organized by function:

#### Verification Tools
| Tool | Purpose |
|------|---------|
| Java Pathfinder | Model checker for Java bytecode |
| IKOS | Static analyzer for C/C++ |

#### Planning Tools
| Tool | Purpose |
|------|---------|
| EUROPA 2.1 | Constraint-based planning |
| OpenSPIFe | Spacecraft operations planning |

#### Monitoring Tools
| Tool | Purpose |
|------|---------|
| NodeMon | Runtime anomaly detection |
| SensSoft | Sensor data management |
| NESS | Event tracking |
| nu-Anomica | Time series anomaly detection |

#### Execution Tools
| Tool | Purpose |
|------|---------|
| PLEXIL5 | Plan execution engine |
| FPrime | Flight software patterns |
| cFE | Flight executive services |

#### Safety Tools
| Tool | Purpose |
|------|---------|
| CertWare | Assurance cases |
| ROBUS-2 | Byzantine fault tolerance |

#### Data Management Tools
| Tool | Purpose |
|------|---------|
| OODT | File cataloging |
| CMR | Metadata management |
| MDS | Mission data handling |
| LAADS | Atmospheric data archive |

#### Optimization Tools
| Tool | Purpose |
|------|---------|
| OpenMDAO | Multidisciplinary optimization |
| Dymos | Trajectory optimization |

#### Other Tools
| Tool | Purpose |
|------|---------|
| GMSEC | Messaging middleware |
| WorldWind | Geographic visualization |
| OpenStack | Cloud infrastructure |
| Mariana | Biogeochemical simulation |
| AppEEARS | Data sampling |

### How NASA Tools Work

Each NASA tool follows this pattern:

```python
# 1. Guarded imports
from core.safety import RiskLevel, check_risk

# 2. Risk-gated entry point
@check_risk(RiskLevel.HIGH, "tool_name")
def run_operation(params):
    # 3. Check dependencies
    if not check_dependency():
        return {"success": False, "error": "Not available"}
    
    # 4. Execute operation
    result = perform_operation(params)
    
    # 5. Return structured result
    return {"success": True, "data": result}

# 6. Tool metadata
TOOL_INFO = {
    "name": "tool_name",
    "description": "...",
    "category": "...",
    "risk_level": "high",
    "nasa_origin": True
}
```

### Tool Discovery

Tools are discovered automatically:

1. `ToolsManager.scan()` reads `tools/*.py`
2. Static AST parsing extracts functions
3. Functions are cataloged with signatures
4. Catalog is injected into Brain's prompt
5. Brain selects tools based on user request

### Safety Levels

| Level | Examples | Approval Required |
|-------|----------|-------------------|
| LOW | sys_info, web_search | No |
| MEDIUM | monitoring, planning | Logged |
| HIGH | execute, verify, provision | Yes |

## Usage Examples

### System Information
```python
# Automatically uses tools/sys_info.py
result = brain.handle_request("Show system info")
```

### NASA Tool Usage
```python
# Brain selects appropriate NASA tool
result = brain.handle_request("Analyze this Java code for bugs")
# → Uses nasa_java_pathfinder.py

result = brain.handle_request("Detect anomalies in this data")
# → Uses nasa_nodemon.py or nasa_nuanomica.py
```

### Custom Tool Synthesis
```python
# If no tool exists, Brain creates one
result = brain.handle_request("Create a tool to backup databases")
# → Brain generates tools/backup_database.py
# → Saves to memory for future reuse
```

## Configuration

Key settings in `config.yaml`:

```yaml
ollama:
  base_url: "http://localhost:11434"
  model: "qwen2.5-coder:7b"

executor:
  timeout: 60
  sandbox: true

security:
  require_approval: true
  approve_all: false
```

## Running AEGIS

```bash
# Interactive mode
python main.py

# With auto-approval (dangerous!)
python main.py --approve-all

# Check available tools
python main.py --list-tools
```

## Adding New Tools

1. Create `tools/my_tool.py`
2. Define functions with docstrings
3. Add `TOOL_INFO` metadata
4. Tools are auto-discovered on next scan

```python
"""My custom tool."""

from core.safety import RiskLevel, check_risk

@check_risk(RiskLevel.MEDIUM, "my_tool")
def do_something(param: str) -> dict:
    """Do something useful."""
    return {"success": True, "result": param}

TOOL_INFO = {
    "name": "my_tool",
    "description": "Does something useful",
    "category": "custom",
    "risk_level": "medium"
}
```

## Safety Considerations

1. **Constraints are absolute** - Cannot be bypassed even with `--approve-all`
2. **Destructive operations** require explicit approval
3. **All execution is logged** for audit trails
4. **Offline-first** - No external API calls by default
5. **Local AI only** - Uses Ollama, not cloud services

## NASA Tool References

| Tool | NASA Project | Link |
|------|--------------|------|
| Java Pathfinder | JPF | https://github.com/NASA-Prometheus/jpf-core |
| IKOS | Static Analysis | https://github.com/NASA-SW-Systems/ikos |
| EUROPA | Planning | https://github.com/NASA-Prometheus/europa |
| FPrime | Flight Software | https://github.com/nasa/fprime |
| cFE | Flight Executive | https://github.com/nasa/cFE |
| OpenMDAO | Optimization | https://github.com/OpenMDAO/OpenMDAO |
| Dymos | Trajectories | https://github.com/OpenMDAO/dymos |
| WorldWind | GIS | https://worldwind.arc.nasa.gov |
| CertWare | Assurance | https://github.com/NASA-SW-Systems/certware |
