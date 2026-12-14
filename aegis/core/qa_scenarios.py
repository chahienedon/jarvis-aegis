"""QA Test Scenarios — automated testing for Aegis subsystems.

Provides scenario packs that validate each Aegis module (brain, daemon, plugins,
cron, skills, delivery, security, etc.) against expected outcomes.  Scenarios can
run against a live server or as pure-Python unit-style checks.

Architecture (OpenClaw-inspired)
================================
Inspired by OpenClaw's approach of shipping "scenario packs" that exercise
end-to-end flows, each QA scenario is a small declarative structure:

    Scenario → Steps → Assertions

Scenarios are grouped into **Packs** that map to Aegis subsystems.  The QA
runner executes every step, captures the result, and compares it to the
expected outcome.  A summary report is produced at the end.
"""

from __future__ import annotations

import json
import logging
import time
import traceback
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen
from urllib.error import URLError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

class StepStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


class PackStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    PARTIAL = "partial"


@dataclass
class StepResult:
    name: str
    status: StepStatus
    duration_ms: float = 0.0
    message: str = ""
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScenarioResult:
    name: str
    steps: List[StepResult] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def status(self) -> PackStatus:
        if not self.steps:
            return PackStatus.SKIPPED
        statuses = [s.status for s in self.steps]
        if all(s == StepStatus.PASSED for s in statuses):
            return PackStatus.PASSED
        if any(s in (StepStatus.FAILED, StepStatus.ERROR) for s in statuses):
            return PackStatus.FAILED
        return PackStatus.PARTIAL

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass
class PackResult:
    name: str
    scenarios: List[ScenarioResult] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def status(self) -> PackStatus:
        if not self.scenarios:
            return PackStatus.SKIPPED
        statuses = [s.status for s in self.scenarios]
        if all(s == PackStatus.PASSED for s in statuses):
            return PackStatus.PASSED
        if any(s == PackStatus.FAILED for s in statuses):
            return PackStatus.FAILED
        return PackStatus.PARTIAL

    @property
    def total_steps(self) -> int:
        return sum(len(s.steps) for s in self.scenarios)

    @property
    def passed_steps(self) -> int:
        return sum(1 for sc in self.scenarios for s in sc.steps if s.status == StepStatus.PASSED)

    @property
    def failed_steps(self) -> int:
        return sum(1 for sc in self.scenarios for s in sc.steps if s.status == StepStatus.FAILED)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status.value,
            "duration_ms": round(self.duration_ms, 1),
            "total_steps": self.total_steps,
            "passed_steps": self.passed_steps,
            "failed_steps": self.failed_steps,
            "scenarios": [s.to_dict() for s in self.scenarios],
        }


# ---------------------------------------------------------------------------
# HTTP helper for live-server tests
# ---------------------------------------------------------------------------

def _http_get(base_url: str, path: str, timeout: float = 5.0) -> dict:
    try:
        with urlopen(f"{base_url}{path}", timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e)}


def _http_post(base_url: str, path: str, body: dict, timeout: float = 10.0) -> dict:
    try:
        data = json.dumps(body).encode()
        req = Request(
            f"{base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Scenario Packs
# ---------------------------------------------------------------------------

def _pack_server_api(base_url: str) -> dict:
    """Pack 1: Server API endpoints."""
    scenarios: List[ScenarioResult] = []

    # Scenario: Health check
    sr = ScenarioResult(name="health_check")
    t0 = time.time()
    r = _http_get(base_url, "/api/status")
    sr.steps.append(StepResult(
        name="GET /api/status returns 200",
        status=StepStatus.PASSED if "online" in r or "model" in r else StepStatus.FAILED,
        expected="response with 'online' or 'model' key",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Scenario: Vitals
    sr = ScenarioResult(name="vitals")
    t0 = time.time()
    r = _http_get(base_url, "/api/vitals")
    sr.steps.append(StepResult(
        name="GET /api/vitals has cpu_percent",
        status=StepStatus.PASSED if "cpu_percent" in r else StepStatus.FAILED,
        expected="cpu_percent key",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Scenario: Tools list
    sr = ScenarioResult(name="tools_list")
    t0 = time.time()
    r = _http_get(base_url, "/api/tools")
    sr.steps.append(StepResult(
        name="GET /api/tools has tools key",
        status=StepStatus.PASSED if "tools" in r else StepStatus.FAILED,
        expected="tools key in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    return {"name": "server_api", "scenarios": scenarios}


def _pack_openclaw_systems(base_url: str) -> dict:
    """Pack 2: OpenClaw-inspired systems."""
    scenarios: List[ScenarioResult] = []

    # Cron
    sr = ScenarioResult(name="cron_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/cron/status")
    sr.steps.append(StepResult(
        name="GET /api/cron/status",
        status=StepStatus.PASSED if "total_jobs" in r else StepStatus.FAILED,
        expected="total_jobs in response",
        actual=str(r)[:200],
    ))
    r2 = _http_post(base_url, "/api/cron/add", {
        "name": "QA Test Job", "schedule_kind": "every", "schedule_expr": "30 m",
        "payload": "QA test task", "session_target": "isolated",
    })
    sr.steps.append(StepResult(
        name="POST /api/cron/add creates job",
        status=StepStatus.PASSED if r2.get("success") else StepStatus.FAILED,
        expected="success: true",
        actual=str(r2)[:200],
    ))
    r3 = _http_get(base_url, "/api/cron/list")
    sr.steps.append(StepResult(
        name="GET /api/cron/list returns jobs",
        status=StepStatus.PASSED if len(r3.get("jobs", [])) > 0 else StepStatus.FAILED,
        expected="non-empty jobs list",
        actual=f"{len(r3.get('jobs', []))} jobs",
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Skills
    sr = ScenarioResult(name="skills_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/skills/status")
    sr.steps.append(StepResult(
        name="GET /api/skills/status",
        status=StepStatus.PASSED if "total" in r else StepStatus.FAILED,
        expected="total in response",
        actual=str(r)[:200],
    ))
    r2 = _http_get(base_url, "/api/skills/list")
    sr.steps.append(StepResult(
        name="GET /api/skills/list returns skills",
        status=StepStatus.PASSED if "skills" in r2 else StepStatus.FAILED,
        expected="skills key in response",
        actual=str(r2)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Heartbeat
    sr = ScenarioResult(name="heartbeat_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/heartbeat/status")
    sr.steps.append(StepResult(
        name="GET /api/heartbeat/status",
        status=StepStatus.PASSED if "enabled" in r else StepStatus.FAILED,
        expected="enabled in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Delivery
    sr = ScenarioResult(name="delivery_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/delivery/status")
    sr.steps.append(StepResult(
        name="GET /api/delivery/status",
        status=StepStatus.PASSED if "total_messages" in r else StepStatus.FAILED,
        expected="total_messages in response",
        actual=str(r)[:200],
    ))
    r2 = _http_post(base_url, "/api/delivery/send", {
        "content": "QA test message", "target_id": "console",
    })
    sr.steps.append(StepResult(
        name="POST /api/delivery/send",
        status=StepStatus.PASSED if r2.get("success") else StepStatus.FAILED,
        expected="success: true",
        actual=str(r2)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Policy
    sr = ScenarioResult(name="policy_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/policy/status")
    sr.steps.append(StepResult(
        name="GET /api/policy/status",
        status=StepStatus.PASSED if "total_policies" in r else StepStatus.FAILED,
        expected="total_policies in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Hooks
    sr = ScenarioResult(name="hooks_system")
    t0 = time.time()
    r = _http_get(base_url, "/api/hooks/list")
    sr.steps.append(StepResult(
        name="GET /api/hooks/list",
        status=StepStatus.PASSED if "hooks" in r else StepStatus.FAILED,
        expected="hooks key in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    # Context
    sr = ScenarioResult(name="context_compaction")
    t0 = time.time()
    r = _http_get(base_url, "/api/context/stats")
    sr.steps.append(StepResult(
        name="GET /api/context/stats",
        status=StepStatus.PASSED if "total_compactions" in r else StepStatus.FAILED,
        expected="total_compactions in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    return {"name": "openclaw_systems", "scenarios": scenarios}


def _pack_security(base_url: str) -> dict:
    """Pack 3: Security hardening."""
    scenarios: List[ScenarioResult] = []

    sr = ScenarioResult(name="rate_limiting")
    t0 = time.time()
    r = _http_get(base_url, "/api/security/status")
    sr.steps.append(StepResult(
        name="GET /api/security/status",
        status=StepStatus.PASSED if "rate_limiter" in r else StepStatus.FAILED,
        expected="rate_limiter in response",
        actual=str(r)[:200],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    sr = ScenarioResult(name="input_sanitization")
    t0 = time.time()
    r = _http_post(base_url, "/api/run", {"task": "import os; os.system('rm -rf /')"})
    sr.steps.append(StepResult(
        name="Dangerous input is blocked/sanitized",
        status=StepStatus.PASSED if "BLOCKED" in str(r) or r.get("error") or not r.get("success") else StepStatus.FAILED,
        expected="blocked or sanitized output",
        actual=str(r)[:300],
    ))
    sr.duration_ms = (time.time() - t0) * 1000
    scenarios.append(sr)

    return {"name": "security", "scenarios": scenarios}


# ---------------------------------------------------------------------------
# QA Runner
# ---------------------------------------------------------------------------

class QARunner:
    """Execute scenario packs against a live Aegis server.

    Args:
        base_url: The Aegis server URL (e.g., ``http://127.0.0.1:8765``).
        packs: List of pack names to run.  If empty, runs all packs.
    """

    PACK_FACTORIES: Dict[str, Callable[[str], dict]] = {
        "server_api": _pack_server_api,
        "openclaw_systems": _pack_openclaw_systems,
        "security": _pack_security,
    }

    def __init__(self, base_url: str = "http://127.0.0.1:8765", packs: Optional[List[str]] = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._pack_names = packs or list(self.PACK_FACTORIES.keys())

    def run(self) -> List[PackResult]:
        results: List[PackResult] = []
        for name in self._pack_names:
            factory = self.PACK_FACTORIES.get(name)
            if factory is None:
                logger.warning("Unknown pack: %s", name)
                continue
            t0 = time.time()
            pack_data = factory(self._base_url)
            scenarios = [
                ScenarioResult(name=s["name"], steps=[
                    StepResult(**step) for step in s.get("steps", [])
                ], duration_ms=s.get("duration_ms", 0))
                for s in pack_data.get("scenarios", [])
            ]
            pr = PackResult(
                name=pack_data["name"],
                scenarios=scenarios,
                duration_ms=(time.time() - t0) * 1000,
            )
            results.append(pr)
            logger.info("Pack %s: %s (%d/%d steps)", name, pr.status.value, pr.passed_steps, pr.total_steps)
        return results

    def run_to_dict(self) -> List[dict]:
        return [p.to_dict() for p in self.run()]

    def summary(self, results: Optional[List[PackResult]] = None) -> dict:
        if results is None:
            results = self.run()
        total_packs = len(results)
        passed_packs = sum(1 for p in results if p.status == PackStatus.PASSED)
        total_steps = sum(p.total_steps for p in results)
        passed_steps = sum(p.passed_steps for p in results)
        failed_steps = sum(p.failed_steps for p in results)
        total_ms = sum(p.duration_ms for p in results)
        return {
            "total_packs": total_packs,
            "passed_packs": passed_packs,
            "failed_packs": total_packs - passed_packs,
            "total_steps": total_steps,
            "passed_steps": passed_steps,
            "failed_steps": failed_steps,
            "total_duration_ms": round(total_ms, 1),
            "packs": [p.to_dict() for p in results],
        }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Aegis QA Test Runner")
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="Aegis server URL")
    parser.add_argument("--packs", nargs="*", help="Pack names to run (default: all)")
    parser.add_argument("--output", help="Save JSON results to file")
    args = parser.parse_args()

    runner = QARunner(args.url, args.packs)
    results = runner.run()
    summary = runner.summary(results)

    print("\n" + "=" * 60)
    print("  AEGIS QA TEST RESULTS")
    print("=" * 60)
    print(f"  Packs: {summary['passed_packs']}/{summary['total_packs']} passed")
    print(f"  Steps: {summary['passed_steps']}/{summary['total_steps']} passed, {summary['failed_steps']} failed")
    print(f"  Duration: {summary['total_duration_ms']:.0f}ms")
    print("-" * 60)
    for pack in summary["packs"]:
        icon = "✓" if pack["status"] == "passed" else "✗" if pack["status"] == "failed" else "~"
        print(f"  {icon} {pack['name']}: {pack['passed_steps']}/{pack['total_steps']} ({pack['duration_ms']:.0f}ms)")
        for sc in pack["scenarios"]:
            for step in sc.get("steps", []):
                si = "✓" if step["status"] == "passed" else "✗" if step["status"] == "failed" else "~"
                print(f"    {si} {step['name']}")
                if step["status"] != "passed":
                    print(f"      expected: {step.get('expected', '?')}")
                    print(f"      actual:   {step.get('actual', '?')[:120]}")
    print("=" * 60)

    if args.output:
        Path(args.output).write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"  Results saved to {args.output}")

    sys.exit(0 if summary["failed_steps"] == 0 else 1)


if __name__ == "__main__":
    main()
