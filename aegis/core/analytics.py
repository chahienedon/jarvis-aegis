"""Advanced Analytics — metrics, performance tracking, and cost estimation.

Tracks task execution, token usage, cost estimates, and system performance.
Generates reports for the analytics dashboard.
"""
import json
import time
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, asdict
from collections import defaultdict

logger = logging.getLogger(__name__)

# Approximate cost per 1K tokens by provider/model
MODEL_COSTS = {
    "openai/gpt-oss-120b": 0.0006,
    "openai/gpt-oss-20b": 0.0001,
    "qwen/qwen3.6-27b": 0.0003,
    "llama-3.1-8b-instant": 0.0001,
    "gpt-4o": 0.005,
    "gpt-4o-mini": 0.00015,
    "claude-sonnet-4-20250514": 0.003,
    "claude-3-5-haiku-20241022": 0.0008,
    "deepseek-chat": 0.0002,
    "deepseek-reasoner": 0.0008,
}


@dataclass
class TaskMetric:
    task_id: str = ""
    task_type: str = "normal"
    success: bool = False
    duration: float = 0.0
    attempts: int = 0
    tokens_used: int = 0
    model: str = ""
    provider: str = ""
    timestamp: float = 0.0
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DailyMetrics:
    date: str = ""
    total_tasks: int = 0
    successful: int = 0
    failed: int = 0
    total_duration: float = 0.0
    total_tokens: int = 0
    estimated_cost: float = 0.0
    models_used: Dict[str, int] = None

    def __post_init__(self):
        if self.models_used is None:
            self.models_used = {}

    def to_dict(self) -> dict:
        return asdict(self)


class Analytics:
    """Collects and reports analytics metrics."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.analytics_dir = self.base_dir / "memory" / "analytics"
        self.analytics_dir.mkdir(parents=True, exist_ok=True)
        self._metrics_file = self.analytics_dir / "metrics.jsonl"
        self._daily_file = self.analytics_dir / "daily.json"

    def record_task(self, metric: TaskMetric):
        """Append a task metric to the log."""
        with open(self._metrics_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(metric.to_dict(), default=str) + "\n")
        # Update daily aggregation
        self._update_daily(metric)

    def _update_daily(self, metric: TaskMetric):
        from datetime import datetime
        date = datetime.fromtimestamp(metric.timestamp).strftime("%Y-%m-%d") if metric.timestamp else datetime.now().strftime("%Y-%m-%d")
        daily = self._load_daily()
        if date not in daily:
            daily[date] = DailyMetrics(date=date).to_dict()
        d = daily[date]
        d["total_tasks"] += 1
        if metric.success:
            d["successful"] += 1
        else:
            d["failed"] += 1
        d["total_duration"] += metric.duration
        d["total_tokens"] += metric.tokens_used
        cost_per_1k = MODEL_COSTS.get(metric.model, 0.0003)
        d["estimated_cost"] += (metric.tokens_used / 1000) * cost_per_1k
        d["models_used"][metric.model] = d["models_used"].get(metric.model, 0) + 1
        self._save_daily(daily)

    def _load_daily(self) -> Dict[str, dict]:
        if self._daily_file.exists():
            try:
                return json.loads(self._daily_file.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_daily(self, daily: Dict[str, dict]):
        self._daily_file.write_text(json.dumps(daily, indent=2, default=str), encoding="utf-8")

    def get_summary(self, days: int = 30) -> Dict[str, Any]:
        """Get analytics summary for the last N days."""
        daily = self._load_daily()
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        recent = {k: v for k, v in daily.items() if k >= cutoff}

        total_tasks = sum(d.get("total_tasks", 0) for d in recent.values())
        total_success = sum(d.get("successful", 0) for d in recent.values())
        total_failed = sum(d.get("failed", 0) for d in recent.values())
        total_duration = sum(d.get("total_duration", 0) for d in recent.values())
        total_tokens = sum(d.get("total_tokens", 0) for d in recent.values())
        total_cost = sum(d.get("estimated_cost", 0) for d in recent.values())

        # Aggregate model usage
        all_models: Dict[str, int] = defaultdict(int)
        for d in recent.values():
            for m, c in d.get("models_used", {}).items():
                all_models[m] += c

        return {
            "period_days": days,
            "total_tasks": total_tasks,
            "successful": total_success,
            "failed": total_failed,
            "success_rate": round(total_success / max(total_tasks, 1) * 100, 1),
            "total_duration_hours": round(total_duration / 3600, 2),
            "avg_duration_sec": round(total_duration / max(total_tasks, 1), 1),
            "total_tokens": total_tokens,
            "estimated_cost_usd": round(total_cost, 4),
            "models_used": dict(all_models),
            "daily_breakdown": recent,
        }

    def get_recent_metrics(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Get recent task metrics."""
        if not self._metrics_file.exists():
            return []
        lines = self._metrics_file.read_text(encoding="utf-8").strip().split("\n")
        metrics = []
        for line in lines[-limit:]:
            if line.strip():
                try:
                    metrics.append(json.loads(line))
                except Exception:
                    continue
        return list(reversed(metrics))

    def get_cost_estimate(self, model: str, tokens: int) -> float:
        cost_per_1k = MODEL_COSTS.get(model, 0.0003)
        return round((tokens / 1000) * cost_per_1k, 6)
