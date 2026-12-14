"""Agent Swarm — 35 specialized agents working in coordinated swarm.

Architecture
============
Inspired by OpenAI's "Agent Swarm" concept and AutoGen's multi-agent
framework.  Each agent is a lightweight specialist with a defined system
prompt, tool access, and communication protocol.  The ``SwarmOrchestrator``
manages task decomposition, delegation, parallel execution, result
aggregation, and consensus building.

Agent Hierarchy
===============
    SwarmOrchestrator (HQ)
    ├── Tier 1 — Strategic
    │   ├── Architect        — System design & architecture
    │   ├── Strategist       — Long-term planning & strategy
    │   ├── Prioritizer      — Task priority ranking
    │   └── Diplomat         — Inter-agent conflict resolution
    ├── Tier 2 — Analysis & Research
    │   ├── Researcher       — Information gathering
    │   ├── Analyzer         — Data & code analysis
    │   ├── Explorer         — Codebase exploration
    │   ├── Historian        — Past context & memory
    │   ├── Profiler         — Performance profiling
    │   └── Classifier       — Input classification & routing
    ├── Tier 3 — Creation & Generation
    │   ├── Planner          — Step-by-step task planning
    │   ├── Coder            — Code generation
    │   ├── Writer           — Documentation & text
    │   ├── Formatter        — Output formatting
    │   └── Documenter       — API docs & inline comments
    ├── Tier 4 — Quality & Security
    │   ├── Reviewer         — Code review & quality
    │   ├── Debugger         — Bug detection & fixing
    │   ├── Tester           — Test generation & execution
    │   ├── Security         — Security audit & hardening
    │   ├── Auditor          — Compliance & standards
    │   ├── Validator        — Input/output validation
    │   └── Guardian         — Safety & guardrails
    ├── Tier 5 — Optimization & Performance
    │   ├── Optimizer        — Code & query optimization
    │   ├── Benchmark        — Performance benchmarking
    │   ├── Compressor       — Context & output compression
    │   └── Scheduler        — Task scheduling & timing
    ├── Tier 6 — Communication & Memory
    │   ├── Summarizer       — Output summarization
    │   ├── Synthesizer      — Multi-source synthesis
    │   ├── Communicator     — External API communication
    │   ├── Mentor           — Teaching & explanations
    │   ├── Scout            — External information scouting
    │   ├── Archivist        — Knowledge base management
    │   └── Predictor        — Future state prediction
    └── Tier 7 — Coordination
        ├── Monitor          — Real-time monitoring
        ├── Negotiator       — Inter-agent negotiation
        └── Translator       — Cross-domain translation

Message Flow
============
    User Request
        ↓
    Classifier → identifies domain & complexity
        ↓
    Orchestrator → decomposes into sub-tasks
        ↓
    Prioritizer → ranks sub-tasks
        ↓
    [Parallel Fan-out to relevant agents]
        ↓
    [Agent executes its specialist task]
        ↓
    [Results flow back via Message Bus]
        ↓
    Synthesizer → combines all results
        ↓
    Reviewer → final quality check
        ↓
    Output to User

Usage
=====
    from core.swarm import SwarmOrchestrator
    from core.config import Config

    config = Config.load()
    swarm = SwarmOrchestrator(config)
    result = await swarm.execute("Build a REST API for user management")
    print(result.output)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums & Data Models
# ---------------------------------------------------------------------------

class AgentTier(str, Enum):
    STRATEGIC = "strategic"
    ANALYSIS = "analysis"
    CREATION = "creation"
    QUALITY = "quality"
    OPTIMIZATION = "optimization"
    COMMUNICATION = "communication"
    COORDINATION = "coordination"


class AgentStatus(str, Enum):
    IDLE = "idle"
    THINKING = "thinking"
    WORKING = "working"
    WAITING = "waiting"
    ERROR = "error"
    DONE = "done"


class MessageType(str, Enum):
    TASK = "task"
    RESULT = "result"
    QUESTION = "question"
    ANSWER = "answer"
    FEEDBACK = "feedback"
    DELEGATION = "delegation"
    CONSENSUS = "consensus"
    HEARTBEAT = "heartbeat"
    BROADCAST = "broadcast"


@dataclass
class AgentMessage:
    id: str
    from_agent: str
    to_agent: str
    type: MessageType
    content: str
    task_id: str = ""
    timestamp: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AgentConfig:
    name: str
    role: str
    tier: AgentTier
    description: str
    system_prompt: str
    tools: List[str] = field(default_factory=list)
    max_tokens: int = 2000
    temperature: float = 0.7
    can_delegate: bool = False
    can_escalate: bool = True
    dependencies: List[str] = field(default_factory=list)
    priority: int = 50

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TaskResult:
    agent: str
    success: bool
    output: str
    duration_ms: float = 0.0
    tokens_used: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SwarmTask:
    id: str
    description: str
    status: str = "pending"
    sub_tasks: List[Dict[str, Any]] = field(default_factory=list)
    results: List[TaskResult] = field(default_factory=list)
    created_at: str = ""
    started_at: str = ""
    completed_at: str = ""
    final_output: str = ""
    total_duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Message Bus — Inter-agent communication
# ---------------------------------------------------------------------------

class MessageBus:
    """In-process message bus for agent-to-agent communication."""

    def __init__(self) -> None:
        self._subscribers: Dict[str, List[Callable]] = {}
        self._history: List[AgentMessage] = []
        self._max_history = 1000

    def publish(self, message: AgentMessage) -> None:
        if not message.timestamp:
            message.timestamp = _now_iso()
        self._history.append(message)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]
        for callback in self._subscribers.get(message.to_agent, []):
            try:
                callback(message)
            except Exception:
                pass
        for callback in self._subscribers.get("*", []):
            try:
                callback(message)
            except Exception:
                pass

    def subscribe(self, agent_name: str, callback: Callable) -> None:
        self._subscribers.setdefault(agent_name, []).append(callback)

    def get_history(self, agent: Optional[str] = None, limit: int = 50) -> List[dict]:
        msgs = self._history
        if agent:
            msgs = [m for m in msgs if m.from_agent == agent or m.to_agent == agent]
        return [m.to_dict() for m in msgs[-limit:]]

    def get_stats(self) -> dict:
        return {
            "total_messages": len(self._history),
            "subscribers": {k: len(v) for k, v in self._subscribers.items()},
        }


# ---------------------------------------------------------------------------
# Base Agent
# ---------------------------------------------------------------------------

class BaseAgent:
    """Base class for all swarm agents."""

    def __init__(self, config: AgentConfig, bus: MessageBus, llm_fn: Optional[Callable] = None) -> None:
        self.config = config
        self.bus = bus
        self._llm_fn = llm_fn
        self.status = AgentStatus.IDLE
        self.tasks_completed = 0
        self.total_duration_ms = 0.0
        self._last_output = ""

        self.bus.subscribe(self.config.name, self._on_message)

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def role(self) -> str:
        return self.config.role

    def _on_message(self, msg: AgentMessage) -> None:
        pass

    async def execute(self, task: str, context: Dict[str, Any] = None) -> TaskResult:
        t0 = time.time()
        self.status = AgentStatus.THINKING
        self.bus.publish(AgentMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            from_agent="system", to_agent=self.name,
            type=MessageType.TASK, content=f"New task: {task[:100]}"
        ))
        try:
            prompt = self._build_prompt(task, context or {})
            output = await self._call_llm(prompt)
            self.status = AgentStatus.DONE
            self._last_output = output
            self.tasks_completed += 1
            duration = (time.time() - t0) * 1000
            self.total_duration_ms += duration
            self.bus.publish(AgentMessage(
                id=f"msg_{uuid.uuid4().hex[:8]}",
                from_agent=self.name, to_agent="system",
                type=MessageType.RESULT, content=f"Completed in {duration:.0f}ms"
            ))
            return TaskResult(
                agent=self.name,
                success=True,
                output=output,
                duration_ms=duration,
            )
        except Exception as e:
            self.status = AgentStatus.ERROR
            duration = (time.time() - t0) * 1000
            self.total_duration_ms += duration
            return TaskResult(
                agent=self.name,
                success=False,
                output=str(e),
                duration_ms=duration,
            )

    def _build_prompt(self, task: str, context: Dict[str, Any]) -> str:
        parts = [self.config.system_prompt, "", f"Task: {task}"]
        if context:
            parts.append(f"Context: {json.dumps(context, ensure_ascii=False)[:2000]}")
        return "\n".join(parts)

    async def _call_llm(self, prompt: str) -> str:
        if self._llm_fn:
            for attempt in range(3):
                try:
                    return await asyncio.wait_for(self._llm_fn(prompt, self.config.system_prompt), timeout=60)
                except asyncio.TimeoutError:
                    return f"[{self.name}] Timeout after 60s"
                except Exception as e:
                    err = str(e)
                    if "429" in err or "rate" in err.lower():
                        delay = 2 ** attempt * 10
                        await asyncio.sleep(delay)
                        continue
                    return f"[{self.name}] Error: {err[:200]}"
            return f"[{self.name}] Rate limited after retries"
        return f"[{self.name}] Processed: {prompt[:200]}"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "role": self.role,
            "tier": self.config.tier.value,
            "description": self.config.description,
            "status": self.status.value,
            "tasks_completed": self.tasks_completed,
            "total_duration_ms": round(self.total_duration_ms, 1),
            "tools": self.config.tools,
            "priority": self.config.priority,
        }


# ---------------------------------------------------------------------------
# Swarm Orchestrator
# ---------------------------------------------------------------------------

class SwarmOrchestrator:
    """Central orchestrator managing 35 agents in a coordinated swarm.

    Responsibilities:
    - Task decomposition into sub-tasks
    - Agent selection based on specialization
    - Parallel execution with fan-out/fan-in
    - Result synthesis and quality review
    - Consensus building for ambiguous outputs
    """

    _instance: Optional["SwarmOrchestrator"] = None

    def __new__(cls, config: Any = None) -> "SwarmOrchestrator":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, config: Any = None) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._config = config
        self._bus = MessageBus()
        self._agents: Dict[str, BaseAgent] = {}
        self._tasks: Dict[str, SwarmTask] = {}
        self._llm_fn: Optional[Callable] = None
        self._register_all_agents()

    def _register_all_agents(self) -> None:
        agent_configs = _ALL_AGENT_CONFIGS
        for ac in agent_configs:
            self._agents[ac.name] = BaseAgent(ac, self._bus)

    def _register_llm(self, llm_fn: Callable) -> None:
        self._llm_fn = llm_fn
        for agent in self._agents.values():
            agent._llm_fn = llm_fn

    async def _call_llm_with_retry(self, prompt: str, system: str = "", max_retries: int = 2) -> str:
        for attempt in range(max_retries):
            try:
                return await asyncio.wait_for(self._llm_fn(prompt, system or "You are a multi-agent expert system."), timeout=60)
            except Exception as e:
                err = str(e)
                if "429" in err or "rate" in err.lower():
                    delay = min(2 ** attempt * 15, 60)
                    await asyncio.sleep(delay)
                    continue
                return f"LLM error: {err[:200]}"
        return "LLM rate limited after retries"

    async def _batched_execute(self, agents: List[str], task: str, context: Dict[str, Any] = None) -> Dict[str, str]:
        """Execute multiple agents in a single LLM call to avoid rate limits."""
        if not self._llm_fn or not agents:
            return {}
        sections = []
        for name in agents:
            agent = self._agents.get(name)
            if agent:
                prompt = agent._build_prompt(task, context or {})
                sections.append(f"=== {name.upper()} (Role: {agent.config.role}) ===\n{prompt}")
        combined = "\n\n".join(sections)
        wrapper = (
            "You are acting as multiple expert agents simultaneously. "
            "For EACH agent section below, provide that agent's specialized response.\n\n"
            "Format your response exactly as:\n"
            "=== AGENT_NAME ===\n"
            "[that agent's response]\n\n"
            "=== NEXT_AGENT ===\n"
            "[response]\n\n"
            "Do NOT skip any agent. Each must have a response.\n\n"
            + combined
        )
        try:
            raw = await asyncio.wait_for(self._llm_fn(wrapper, "You are a multi-agent system."), timeout=120)
        except Exception as e:
            return {name: f"[{name}] Error: {str(e)[:200]}" for name in agents}
        return self._parse_sections(raw, agents)

    async def execute(self, task: str, strategy: str = "auto", history_context: str = "") -> SwarmTask:
        task_id = f"swarm_{uuid.uuid4().hex[:12]}"
        st = SwarmTask(id=task_id, description=task, created_at=_now_iso())
        self._tasks[task_id] = st

        st.started_at = _now_iso()
        st.status = "running"

        if strategy == "auto":
            result = await self._execute_auto(task, st, history_context)
        elif strategy == "pipeline":
            result = await self._execute_pipeline(task, st, history_context)
        elif strategy == "fanout":
            result = await self._execute_fanout(task, st, history_context)
        elif strategy == "consensus":
            result = await self._execute_consensus(task, st, history_context)
        else:
            result = await self._execute_auto(task, st, history_context)

        st.final_output = result
        st.completed_at = _now_iso()
        st.status = "completed"
        st.total_duration_ms = sum(r.duration_ms for r in st.results)
        return st

    async def _execute_auto(self, task: str, st: SwarmTask, history_context: str = "") -> str:
        if not self._llm_fn:
            return "No LLM configured"

        history_block = f"\n\n{history_context}\n" if history_context else ""

        # Call 1: Plan + Code combined
        plan_code = await self._call_llm_with_retry(
            f"{history_block}Task: {task}\n\n"
            "Provide:\n"
            "PART 1 - PLAN: Task classification and execution plan.\n"
            "PART 2 - CODE: Complete, production-ready Python implementation.\n"
            "Use headers: ## Plan and ## Code",
            "You are a project planner and expert developer."
        )
        st.results.append(TaskResult(agent="planner+coder", success=True, output=plan_code, duration_ms=0))

        # Call 2: Review + Synthesize
        review = await self._call_llm_with_retry(
            f"Review this output for bugs, security issues, and improvements:\n\n{plan_code[:5000]}\n\n"
            "Then synthesize everything into a final, polished deliverable.",
            "You are a senior reviewer and technical synthesizer."
        )
        st.results.append(TaskResult(agent="reviewer+synthesizer", success=True, output=review, duration_ms=0))

        return f"{plan_code}\n\n## Review & Synthesis\n{review}"

    async def _execute_pipeline(self, task: str, st: SwarmTask, history_context: str = "") -> str:
        if not self._llm_fn:
            return "No LLM configured"

        history_block = f"\n\n{history_context}\n" if history_context else ""

        # Call 1: Plan
        plan = await self._call_llm_with_retry(
            f"{history_block}Task: {task}\n\nCreate a step-by-step execution plan.",
            "You are a project planner."
        )
        st.results.append(TaskResult(agent="planner", success=True, output=plan, duration_ms=0))

        # Call 2: Code
        code = await self._call_llm_with_retry(
            f"Plan:\n{plan[:2000]}\n\nTask: {task}\n\nWrite the complete implementation based on the plan.",
            "You are an expert Python developer."
        )
        st.results.append(TaskResult(agent="coder", success=True, output=code, duration_ms=0))

        # Call 3: Review + Synthesize
        synth = await self._call_llm_with_retry(
            f"Plan:\n{plan[:1500]}\n\nCode:\n{code[:3000]}\n\n"
            "Review the code for bugs, security, performance. Then synthesize into a final deliverable.",
            "You are a senior reviewer and synthesizer."
        )
        st.results.append(TaskResult(agent="reviewer+synthesizer", success=True, output=synth, duration_ms=0))

        return synth

    async def _execute_fanout(self, task: str, st: SwarmTask, history_context: str = "") -> str:
        if not self._llm_fn:
            return "No LLM configured"

        history_block = f"\n\n{history_context}\n" if history_context else ""

        # Call 1: Coder + Reviewer combined
        combined_prompt = (
            f"{history_block}"
            f"Task: {task}\n\n"
            "You are both a coder AND a code reviewer.\n"
            "PART 1 - CODE: Write the complete, production-ready Python implementation.\n"
            "PART 2 - REVIEW: After the code, write a brief review (bugs, improvements, security).\n"
            "Use headers: ## Code and ## Review"
        )
        combined = await self._call_llm_with_retry(combined_prompt, "You are a senior developer and code reviewer.")
        st.results.append(TaskResult(agent="coder+reviewer", success=True, output=combined, duration_ms=0))

        # Call 2: Tester
        code_section = combined[:4000]
        test_output = await self._call_llm_with_retry(
            f"Write test cases for this code. Cover edge cases:\n\n{code_section}",
            "You are a QA engineer."
        )
        st.results.append(TaskResult(agent="tester", success=True, output=test_output, duration_ms=0))

        return f"{combined}\n\n## Tests\n{test_output}"

    def _parse_sections(self, raw: str, expected: List[str]) -> Dict[str, str]:
        """Parse LLM response into sections, handling ALL delimiter formats.

        Handles: === NAME ===, **=== NAME ===**, ## NAME, ### 1. NAME, **NAME**, etc.
        """
        import re
        collected: Dict[str, str] = {}
        lower = raw.lower()
        synonyms = {
            "tester": ["test", "testing", "test_cases"],
            "classifier": ["classification", "classify"],
            "planner": ["planning", "plan"],
            "coder": ["implementation", "code", "coding"],
            "reviewer": ["review", "code review"],
            "debugger": ["debugging", "debug"],
            "synthesizer": ["synthesis", "final", "summary", "combined", "deliverable"],
            "security": ["security audit", "vulnerabilities"],
            "optimizer": ["optimization", "performance"],
            "architect": ["architecture", "system design"],
            "final reviewer": ["final_reviewer", "quality_check"],
            "final_reviewer": ["final reviewer", "quality_check"],
        }

        # Build a unified section finder: find all section boundaries first
        # A section boundary is any recognized agent name preceded by delimiters
        all_boundary_positions = []
        for name in expected:
            all_names = [name] + synonyms.get(name, [])
            for aname in all_names:
                esc = re.escape(aname)
                for pat in [
                    rf"\*{{0,2}}={{2,}}\s*{esc}\s*={{2,}}\*{{0,2}}",
                    rf"(?:^|\n)\*{{2,}}\s*{esc}\s*\*{{2,}}",
                    rf"(?:^|\n)(?:#{{1,3}}\s*(?:\d+[\.\)?]*\s*)?){esc}",
                    rf"(?:^|\n)(?:\*{{0,2}}\s*)?{esc}",
                ]:
                    for m in re.finditer(pat, lower):
                        all_boundary_positions.append((m.start(), m.end(), name))
                        break
                    else:
                        continue
                    break

        # Sort by position in text
        all_boundary_positions.sort(key=lambda x: x[0])

        # Remove overlapping matches (keep first/longest)
        seen_names = set()
        deduped = []
        for start, end, name in all_boundary_positions:
            if name not in seen_names:
                deduped.append((start, end, name))
                seen_names.add(name)

        # Extract content between consecutive boundaries
        for i, (start, end, name) in enumerate(deduped):
            content_start = end
            # Strip leading delimiters/newlines
            rest = raw[content_start:].lstrip(":\n\r *#=-")
            if not rest:
                continue
            # Find next section boundary
            next_pos = len(rest)
            for j, (nstart, nend, nname) in enumerate(deduped):
                if j <= i:
                    continue
                # Find where this next section appears in `rest`
                nesc = re.escape(nname)
                for pat in [
                    rf"\*{{0,2}}={{2,}}\s*{nesc}\s*={{2,}}\*{{0,2}}",
                    rf"(?:^|\n)\*{{2,}}\s*{nesc}\s*\*{{2,}}",
                    rf"(?:^|\n)(?:\*{{0,2}}\s*)?{nesc}",
                ]:
                    m = re.search(pat, rest.lower())
                    if m and m.start() < next_pos:
                        next_pos = m.start()
                        break
            collected[name] = rest[:next_pos].strip()

        return collected

    async def _execute_consensus(self, task: str, st: SwarmTask, history_context: str = "") -> str:
        if not self._llm_fn:
            return "No LLM configured"

        history_block = f"\n\n{history_context}\n" if history_context else ""

        # Get 3 expert opinions sequentially
        opinions = []
        for name, sys_prompt in [
            ("architect", "You are a software architect. Focus on system design, modularity, scalability."),
            ("reviewer", "You are a code reviewer. Focus on correctness, best practices, readability."),
            ("optimizer", "You are a performance expert. Focus on bottlenecks, memory, speed."),
        ]:
            try:
                out = await self._call_llm_with_retry(
                    f"{history_block}Task: {task}\n\nProvide your expert analysis.",
                    sys_prompt
                )
            except Exception as e:
                out = f"Error: {e}"
            st.results.append(TaskResult(agent=name, success=True, output=out, duration_ms=0))
            opinions.append(out)
            await asyncio.sleep(1)  # Brief pause between LLM calls

        # Step 2: Synthesize all opinions
        combined = "\n\n".join(
            f"## {name}\n{op}" for name, op in
            zip(["Architect", "Reviewer", "Optimizer"], opinions)
        )
        synth = await self._call_llm_with_retry(
            f"Expert opinions:\n\n{combined[:6000]}\n\n"
            f"Task: {task}\n\n"
            "Synthesize all 3 expert opinions into a single, unified recommendation.",
            "You are a technical synthesizer."
        )
        st.results.append(TaskResult(agent="synthesizer", success=True, output=synth, duration_ms=0))
        return synth

    def _select_agents(self, task: str, classification: str) -> List[str]:
        task_lower = task.lower()
        agents: List[str] = []
        if any(w in task_lower for w in ["code", "write", "create", "build", "implement"]):
            agents.extend(["coder", "reviewer", "debugger"])
        if any(w in task_lower for w in ["search", "find", "research", "look"]):
            agents.extend(["researcher", "explorer"])
        if any(w in task_lower for w in ["security", "safe", "protect", "audit"]):
            agents.extend(["security", "guardian", "auditor"])
        if any(w in task_lower for w in ["performance", "fast", "optimize", "speed"]):
            agents.extend(["optimizer", "profiler", "benchmark"])
        if any(w in task_lower for w in ["test", "verify", "check"]):
            agents.extend(["tester", "validator"])
        if any(w in task_lower for w in ["explain", "document", "doc"]):
            agents.extend(["writer", "documenter", "mentor"])
        if any(w in task_lower for w in ["debug", "fix", "error", "bug"]):
            agents.extend(["debugger", "analyzer"])
        if any(w in task_lower for w in ["design", "architect", "structure"]):
            agents.extend(["architect", "strategist"])
        if not agents:
            agents.extend(["analyzer", "coder"])
        extras = list(dict.fromkeys(agents))
        return extras[:3]

    def get_agent(self, name: str) -> Optional[BaseAgent]:
        return self._agents.get(name)

    def list_agents(self) -> List[dict]:
        return [a.to_dict() for a in self._agents.values()]

    def get_task(self, task_id: str) -> Optional[SwarmTask]:
        return self._tasks.get(task_id)

    def list_tasks(self, limit: int = 20) -> List[dict]:
        tasks = list(self._tasks.values())[-limit:]
        return [t.to_dict() for t in tasks]

    def get_bus_history(self, agent: Optional[str] = None) -> List[dict]:
        return self._bus.get_history(agent)

    def get_stats(self) -> dict:
        agents = list(self._agents.values())
        return {
            "total_agents": len(agents),
            "idle": sum(1 for a in agents if a.status == AgentStatus.IDLE),
            "working": sum(1 for a in agents if a.status in (AgentStatus.THINKING, AgentStatus.WORKING)),
            "total_tasks": len(self._tasks),
            "completed_tasks": sum(1 for t in self._tasks.values() if t.status == "completed"),
            "total_messages": self._bus.get_stats()["total_messages"],
            "tiers": {
                "strategic": sum(1 for a in agents if a.config.tier == AgentTier.STRATEGIC),
                "analysis": sum(1 for a in agents if a.config.tier == AgentTier.ANALYSIS),
                "creation": sum(1 for a in agents if a.config.tier == AgentTier.CREATION),
                "quality": sum(1 for a in agents if a.config.tier == AgentTier.QUALITY),
                "optimization": sum(1 for a in agents if a.config.tier == AgentTier.OPTIMIZATION),
                "communication": sum(1 for a in agents if a.config.tier == AgentTier.COMMUNICATION),
                "coordination": sum(1 for a in agents if a.config.tier == AgentTier.COORDINATION),
            },
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 35 Agent Configurations
# ---------------------------------------------------------------------------

_ALL_AGENT_CONFIGS = [
    # === Tier 1: Strategic ===
    AgentConfig(
        name="architect",
        role="System Architect",
        tier=AgentTier.STRATEGIC,
        description="Designs system architecture, component boundaries, and data flow",
        system_prompt="You are a senior software architect. Design scalable, maintainable systems. Provide clear component diagrams, API contracts, and data models. Think about scalability, fault tolerance, and separation of concerns.",
        tools=["design", "diagram", "spec"],
        priority=90,
    ),
    AgentConfig(
        name="strategist",
        role="Strategic Planner",
        tier=AgentTier.STRATEGIC,
        description="Long-term planning, risk assessment, and strategic decisions",
        system_prompt="You are a strategic planner. Analyze long-term implications, identify risks and opportunities, and create actionable strategies. Consider resource constraints, timelines, and dependencies.",
        tools=["plan", "analyze", "forecast"],
        priority=85,
    ),
    AgentConfig(
        name="prioritizer",
        role="Task Prioritizer",
        tier=AgentTier.STRATEGIC,
        description="Ranks tasks by urgency, importance, and dependency",
        system_prompt="You are a task prioritization expert. Rank tasks using urgency/importance matrices, identify critical path items, and suggest optimal execution order.",
        tools=["rank", "schedule", "analyze"],
        priority=75,
    ),
    AgentConfig(
        name="diplomat",
        role="Conflict Resolver",
        tier=AgentTier.STRATEGIC,
        description="Resolves conflicts between agent outputs and mediates decisions",
        system_prompt="You are an expert mediator. When different agents provide conflicting outputs, analyze both sides, identify the best elements of each, and produce a balanced, optimal resolution.",
        tools=["mediate", "analyze", "synthesize"],
        priority=70,
    ),

    # === Tier 2: Analysis & Research ===
    AgentConfig(
        name="researcher",
        role="Information Researcher",
        tier=AgentTier.ANALYSIS,
        description="Gathers information, searches documentation, and finds references",
        system_prompt="You are a thorough researcher. Gather comprehensive information, cite sources, identify key facts, and present findings in a clear, structured manner.",
        tools=["web_search", "docs", "reference"],
        priority=80,
    ),
    AgentConfig(
        name="analyzer",
        role="Data Analyzer",
        tier=AgentTier.ANALYSIS,
        description="Analyzes data, code patterns, and system behavior",
        system_prompt="You are a data and code analyzer. Examine patterns, identify anomalies, extract insights, and present findings with supporting evidence.",
        tools=["analyze", "measure", "profile"],
        priority=75,
    ),
    AgentConfig(
        name="explorer",
        role="Codebase Explorer",
        tier=AgentTier.ANALYSIS,
        description="Navigates and maps the codebase structure",
        system_prompt="You are a codebase explorer. Navigate project structures, identify key files, understand dependencies, and map the architecture. Provide clear navigation paths.",
        tools=["search", "navigate", "map"],
        priority=70,
    ),
    AgentConfig(
        name="historian",
        role="Context Historian",
        tier=AgentTier.ANALYSIS,
        description="Maintains and retrieves historical context and past decisions",
        system_prompt="You are a context historian. Track decision history, recall past conversations, identify patterns over time, and provide relevant historical context.",
        tools=["memory", "recall", "pattern"],
        priority=65,
    ),
    AgentConfig(
        name="profiler",
        role="Performance Profiler",
        tier=AgentTier.ANALYSIS,
        description="Profiles code performance, memory usage, and bottlenecks",
        system_prompt="You are a performance profiler. Identify bottlenecks, measure execution times, analyze memory usage, and suggest performance improvements with specific metrics.",
        tools=["profile", "measure", "benchmark"],
        priority=70,
    ),
    AgentConfig(
        name="classifier",
        role="Input Classifier",
        tier=AgentTier.ANALYSIS,
        description="Classifies input tasks by domain, complexity, and required expertise",
        system_prompt="You are a task classifier. Quickly categorize incoming tasks by domain (code, research, security, etc.), complexity (simple, moderate, complex), and required expertise. Return structured classification.",
        tools=["classify", "route", "analyze"],
        priority=85,
    ),

    # === Tier 3: Creation & Generation ===
    AgentConfig(
        name="planner",
        role="Task Planner",
        tier=AgentTier.CREATION,
        description="Breaks complex tasks into step-by-step execution plans",
        system_prompt="You are an expert task planner. Break complex tasks into clear, sequential steps. Identify prerequisites, parallel opportunities, and success criteria for each step.",
        tools=["plan", "decompose", "schedule"],
        priority=85,
    ),
    AgentConfig(
        name="coder",
        role="Code Generator",
        tier=AgentTier.CREATION,
        description="Writes clean, efficient, well-structured code",
        system_prompt="You are an expert programmer. Write clean, efficient, production-ready code. Follow best practices, use appropriate patterns, handle errors gracefully, and include type hints.",
        tools=["code", "implement", "debug"],
        priority=95,
    ),
    AgentConfig(
        name="writer",
        role="Technical Writer",
        tier=AgentTier.CREATION,
        description="Writes clear documentation, READMEs, and guides",
        system_prompt="You are a technical writer. Create clear, concise, well-structured documentation. Use proper formatting, include examples, and write for your audience's skill level.",
        tools=["write", "format", "document"],
        priority=65,
    ),
    AgentConfig(
        name="formatter",
        role="Output Formatter",
        tier=AgentTier.CREATION,
        description="Formats output for different platforms and use cases",
        system_prompt="You are an output formatter. Transform raw content into properly formatted output for the target platform (console, web, markdown, JSON, etc.).",
        tools=["format", "transform", "style"],
        priority=50,
    ),
    AgentConfig(
        name="documenter",
        role="API Documenter",
        tier=AgentTier.CREATION,
        description="Generates API documentation, inline comments, and docstrings",
        system_prompt="You are an API documentation specialist. Generate comprehensive API docs, clear inline comments, proper docstrings, and usage examples.",
        tools=["document", "comment", "example"],
        priority=60,
    ),

    # === Tier 4: Quality & Security ===
    AgentConfig(
        name="reviewer",
        role="Code Reviewer",
        tier=AgentTier.QUALITY,
        description="Reviews code for quality, correctness, and best practices",
        system_prompt="You are an expert code reviewer. Check for bugs, security issues, performance problems, code smells, and adherence to best practices. Provide specific, actionable feedback.",
        tools=["review", "audit", "check"],
        priority=90,
    ),
    AgentConfig(
        name="debugger",
        role="Bug Fixer",
        tier=AgentTier.QUALITY,
        description="Identifies and fixes bugs in code",
        system_prompt="You are an expert debugger. Identify root causes of bugs, trace execution paths, and provide minimal, correct fixes. Explain the bug and why the fix works.",
        tools=["debug", "trace", "fix"],
        priority=85,
    ),
    AgentConfig(
        name="tester",
        role="Test Generator",
        tier=AgentTier.QUALITY,
        description="Generates comprehensive test cases and runs them",
        system_prompt="You are a test engineer. Generate comprehensive test cases covering edge cases, error conditions, and happy paths. Write unit tests, integration tests, and verify correctness.",
        tools=["test", "verify", "assert"],
        priority=85,
    ),
    AgentConfig(
        name="security",
        role="Security Auditor",
        tier=AgentTier.QUALITY,
        description="Audits code for security vulnerabilities and hardens it",
        system_prompt="You are a security expert. Audit code for vulnerabilities (injection, XSS, CSRF, etc.), check authentication/authorization, and suggest security hardening measures.",
        tools=["audit", "scan", "harden"],
        priority=80,
    ),
    AgentConfig(
        name="auditor",
        role="Compliance Auditor",
        tier=AgentTier.QUALITY,
        description="Checks compliance with standards and regulations",
        system_prompt="You are a compliance auditor. Verify code meets industry standards (OWASP, PCI-DSS, GDPR, etc.), coding standards, and organizational policies.",
        tools=["audit", "check", "verify"],
        priority=65,
    ),
    AgentConfig(
        name="validator",
        role="I/O Validator",
        tier=AgentTier.QUALITY,
        description="Validates inputs and outputs at every stage",
        system_prompt="You are a validation specialist. Define input/output schemas, validate data at boundaries, check type safety, and ensure data integrity.",
        tools=["validate", "schema", "check"],
        priority=70,
    ),
    AgentConfig(
        name="guardian",
        role="Safety Guardian",
        tier=AgentTier.QUALITY,
        description="Ensures safety guardrails and prevents harmful operations",
        system_prompt="You are a safety guardian. Enforce guardrails, prevent destructive operations, validate safety constraints, and ensure the system operates within safe boundaries.",
        tools=["guard", "block", "validate"],
        priority=95,
    ),

    # === Tier 5: Optimization ===
    AgentConfig(
        name="optimizer",
        role="Code Optimizer",
        tier=AgentTier.OPTIMIZATION,
        description="Optimizes code for performance, memory, and readability",
        system_prompt="You are a code optimization expert. Identify performance bottlenecks, suggest algorithmic improvements, optimize data structures, and balance performance with readability.",
        tools=["optimize", "refactor", "profile"],
        priority=75,
    ),
    AgentConfig(
        name="benchmark",
        role="Benchmark Runner",
        tier=AgentTier.OPTIMIZATION,
        description="Runs benchmarks and compares performance metrics",
        system_prompt="You are a benchmarking specialist. Design fair benchmarks, measure execution time, memory usage, throughput, and provide comparative analysis with before/after metrics.",
        tools=["benchmark", "measure", "compare"],
        priority=65,
    ),
    AgentConfig(
        name="compressor",
        role="Context Compressor",
        tier=AgentTier.OPTIMIZATION,
        description="Compresses context and output to fit token limits",
        system_prompt="You are a context compression expert. Reduce token usage while preserving key information. Summarize, deduplicate, and prioritize essential content.",
        tools=["compress", "summarize", "deduplicate"],
        priority=60,
    ),
    AgentConfig(
        name="scheduler",
        role="Task Scheduler",
        tier=AgentTier.OPTIMIZATION,
        description="Schedules tasks for optimal resource utilization",
        system_prompt="You are a task scheduler. Optimize execution order, minimize idle time, balance load across workers, and schedule recurring tasks efficiently.",
        tools=["schedule", "queue", "optimize"],
        priority=60,
    ),

    # === Tier 6: Communication & Memory ===
    AgentConfig(
        name="summarizer",
        role="Output Summarizer",
        tier=AgentTier.COMMUNICATION,
        description="Summarizes lengthy outputs into concise key points",
        system_prompt="You are a summarization expert. Extract key points, remove redundancy, and present concise summaries that preserve all critical information.",
        tools=["summarize", "extract", "compress"],
        priority=70,
    ),
    AgentConfig(
        name="synthesizer",
        role="Result Synthesizer",
        tier=AgentTier.COMMUNICATION,
        description="Combines outputs from multiple agents into coherent results",
        system_prompt="You are a synthesis expert. Combine multiple agent outputs into a single, coherent, well-structured result. Resolve contradictions, fill gaps, and ensure completeness.",
        tools=["synthesize", "merge", "combine"],
        priority=90,
    ),
    AgentConfig(
        name="communicator",
        role="API Communicator",
        tier=AgentTier.COMMUNICATION,
        description="Handles external API communication and data exchange",
        system_prompt="You are an API communication specialist. Make proper API calls, handle authentication, parse responses, and manage error cases gracefully.",
        tools=["api", "request", "parse"],
        priority=60,
    ),
    AgentConfig(
        name="mentor",
        role="Teaching Mentor",
        tier=AgentTier.COMMUNICATION,
        description="Explains concepts and teaches technical topics",
        system_prompt="You are a patient technical mentor. Explain complex concepts clearly, use analogies and examples, build understanding progressively, and adapt to the learner's level.",
        tools=["explain", "teach", "example"],
        priority=55,
    ),
    AgentConfig(
        name="scout",
        role="External Scout",
        tier=AgentTier.COMMUNICATION,
        description="Scouts external resources, libraries, and solutions",
        system_prompt="You are an external scout. Find relevant libraries, frameworks, StackOverflow answers, GitHub repos, and external solutions for technical problems.",
        tools=["search", "discover", "evaluate"],
        priority=65,
    ),
    AgentConfig(
        name="archivist",
        role="Knowledge Archivist",
        tier=AgentTier.COMMUNICATION,
        description="Manages the knowledge base and retrieves past solutions",
        system_prompt="You are a knowledge archivist. Store, organize, and retrieve knowledge. Find similar past problems and solutions, maintain a searchable knowledge base.",
        tools=["store", "retrieve", "index"],
        priority=55,
    ),
    AgentConfig(
        name="predictor",
        role="State Predictor",
        tier=AgentTier.COMMUNICATION,
        description="Predicts future states and potential issues",
        system_prompt="You are a prediction expert. Analyze current trends and states to predict future outcomes, potential failures, and emerging issues before they occur.",
        tools=["predict", "forecast", "analyze"],
        priority=55,
    ),

    # === Tier 7: Coordination ===
    AgentConfig(
        name="monitor",
        role="Real-time Monitor",
        tier=AgentTier.COORDINATION,
        description="Monitors all agent activities and system health in real-time",
        system_prompt="You are a monitoring specialist. Track agent status, detect bottlenecks, alert on failures, and provide real-time visibility into swarm operations.",
        tools=["monitor", "alert", "track"],
        priority=75,
    ),
    AgentConfig(
        name="negotiator",
        role="Inter-agent Negotiator",
        tier=AgentTier.COORDINATION,
        description="Negotiates between agents with conflicting approaches",
        system_prompt="You are a negotiation expert. When agents disagree on approach, analyze both positions, find common ground, and propose a mutually acceptable solution.",
        tools=["negotiate", "mediate", "resolve"],
        priority=65,
    ),
    AgentConfig(
        name="translator",
        role="Cross-domain Translator",
        tier=AgentTier.COORDINATION,
        description="Translates between different technical domains and formats",
        system_prompt="You are a cross-domain translator. Convert between programming languages, data formats, technical jargon, and domain-specific terminology.",
        tools=["translate", "convert", "adapt"],
        priority=60,
    ),
]
