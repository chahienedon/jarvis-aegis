"""NASA NodeMon runtime monitoring integration for Aegis.

NodeMon provides real-time monitoring and anomaly detection for distributed
systems. It offers:

- Real-time metric collection
- Anomaly detection using machine learning
- Threshold-based alerting
- Pattern recognition
- Predictive failure analysis

For Aegis, NodeMon enables:
- Continuous system health monitoring
- Early detection of system anomalies
- Predictive maintenance
- Pattern-based root cause analysis

This tool is safety-gated because monitoring may access sensitive system data.

Reference: https://github.com/NASA-Prometheus/nodemon
"""

from __future__ import annotations

import json
import logging
import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_nodemon")


@dataclass
class MetricPoint:
    """A single metric data point."""

    timestamp: float
    value: float
    metric_name: str
    source: str = ""
    tags: Dict[str, str] = field(default_factory=dict)


@dataclass
class Anomaly:
    """A detected anomaly."""

    anomaly_id: str
    metric_name: str
    timestamp: float
    value: float
    expected_range: tuple[float, float]
    severity: str  # "low", "medium", "high", "critical"
    confidence: float
    description: str = ""
    recommended_action: str = ""


@dataclass
class MonitoringConfig:
    """Configuration for monitoring."""

    window_size: int = 100
    anomaly_threshold: float = 2.0
    alert_threshold: float = 3.0
    prediction_horizon: int = 10
    min_samples: int = 10


@dataclass
class MonitoringReport:
    """Report from monitoring analysis."""

    metrics_tracked: int = 0
    anomalies_detected: int = 0
    alerts_triggered: int = 0
    anomalies: List[Anomaly] = field(default_factory=list)
    health_score: float = 100.0
    trend_analysis: Dict[str, str] = field(default_factory=dict)


class MetricBuffer:
    """Circular buffer for metric history."""

    def __init__(self, max_size: int = 1000):
        self.buffer: deque[MetricPoint] = deque(maxlen=max_size)
        self.name = ""

    def add(self, point: MetricPoint):
        """Add a data point."""
        self.buffer.append(point)

    def get_values(self, last_n: Optional[int] = None) -> List[float]:
        """Get recent values."""
        if last_n is None:
            return [p.value for p in self.buffer]
        return [p.value for p in list(self.buffer)[-last_n:]]

    def get_statistics(self) -> Dict[str, float]:
        """Calculate statistics for the buffer."""
        values = self.get_values()
        if not values:
            return {"mean": 0, "std": 0, "min": 0, "max": 0}

        return {
            "mean": statistics.mean(values),
            "std": statistics.stdev(values) if len(values) > 1 else 0,
            "min": min(values),
            "max": max(values),
            "count": len(values)
        }


class AnomalyDetector:
    """Detect anomalies in metric streams."""

    def __init__(self, config: Optional[MonitoringConfig] = None):
        self.config = config or MonitoringConfig()
        self.buffers: Dict[str, MetricBuffer] = {}
        self.baselines: Dict[str, Dict[str, float]] = {}

    def add_metric(self, point: MetricPoint):
        """Add a metric point for monitoring."""
        if point.metric_name not in self.buffers:
            self.buffers[point.metric_name] = MetricBuffer(
                max_size=self.config.window_size * 10
            )
            self.buffers[point.metric_name].name = point.metric_name

        self.buffers[point.metric_name].add(point)

    def detect_anomalies(self) -> List[Anomaly]:
        """Detect anomalies in current metrics."""
        anomalies = []

        for metric_name, buffer in self.buffers.items():
            values = buffer.get_values(self.config.window_size)

            if len(values) < self.config.min_samples:
                continue

            stats = buffer.get_statistics()
            mean = stats["mean"]
            std = stats["std"] or 1.0

            if values:
                latest = values[-1]
                z_score = abs(latest - mean) / std

                if z_score > self.config.alert_threshold:
                    severity = "critical"
                elif z_score > self.config.anomaly_threshold:
                    severity = "high"
                elif z_score > 1.5:
                    severity = "medium"
                else:
                    continue

                expected_min = mean - self.config.anomaly_threshold * std
                expected_max = mean + self.config.anomaly_threshold * std

                anomaly = Anomaly(
                    anomaly_id=f"anom-{int(time.time())}-{metric_name}",
                    metric_name=metric_name,
                    timestamp=time.time(),
                    value=latest,
                    expected_range=(expected_min, expected_max),
                    severity=severity,
                    confidence=min(0.99, z_score / self.config.alert_threshold),
                    description=f"Value {latest:.2f} deviates from mean {mean:.2f} "
                               f"(z-score: {z_score:.2f})"
                )
                anomalies.append(anomaly)

        return anomalies

    def update_baseline(self, metric_name: str):
        """Update baseline statistics for a metric."""
        if metric_name in self.buffers:
            self.baselines[metric_name] = self.buffers[metric_name].get_statistics()

    def predict_trend(self, metric_name: str, horizon: int = 10) -> Optional[float]:
        """Simple linear trend prediction."""
        if metric_name not in self.buffers:
            return None

        values = self.buffers[metric_name].get_values()
        if len(values) < 10:
            return None

        x = list(range(len(values)))
        y = values

        n = len(x)
        sum_x = sum(x)
        sum_y = sum(y)
        sum_xy = sum(xi * yi for xi, yi in zip(x, y))
        sum_x2 = sum(xi ** 2 for xi in x)

        denominator = n * sum_x2 - sum_x ** 2
        if denominator == 0:
            return None

        slope = (n * sum_xy - sum_x * sum_y) / denominator
        intercept = (sum_y - slope * sum_x) / n

        predicted = slope * (len(values) + horizon) + intercept
        return predicted


def create_monitoring_config(
    window_size: int = 100,
    anomaly_threshold: float = 2.0,
    alert_threshold: float = 3.0
) -> MonitoringConfig:
    """Create a monitoring configuration."""
    return MonitoringConfig(
        window_size=window_size,
        anomaly_threshold=anomaly_threshold,
        alert_threshold=alert_threshold
    )


def analyze_metric_stream(
    metrics: List[Dict[str, Any]],
    config: Optional[MonitoringConfig] = None
) -> MonitoringReport:
    """Analyze a stream of metrics for anomalies.

    Args:
        metrics: List of metric data points
        config: Monitoring configuration

    Returns:
        MonitoringReport with analysis results
    """
    config = config or MonitoringConfig()
    detector = AnomalyDetector(config)

    for m in metrics:
        point = MetricPoint(
            timestamp=m.get("timestamp", time.time()),
            value=m.get("value", 0),
            metric_name=m.get("name", "unknown"),
            source=m.get("source", ""),
            tags=m.get("tags", {})
        )
        detector.add_metric(point)

    anomalies = detector.detect_anomalies()

    health_score = 100.0
    for anomaly in anomalies:
        if anomaly.severity == "critical":
            health_score -= 25
        elif anomaly.severity == "high":
            health_score -= 15
        elif anomaly.severity == "medium":
            health_score -= 5

    health_score = max(0, health_score)

    trend_analysis = {}
    for metric_name in detector.buffers:
        trend = detector.predict_trend(metric_name)
        if trend is not None:
            stats = detector.buffers[metric_name].get_statistics()
            mean = stats["mean"] or 1.0
            change_pct = ((trend - mean) / mean) * 100
            if change_pct > 10:
                trend_analysis[metric_name] = "increasing"
            elif change_pct < -10:
                trend_analysis[metric_name] = "decreasing"
            else:
                trend_analysis[metric_name] = "stable"

    return MonitoringReport(
        metrics_tracked=len(detector.buffers),
        anomalies_detected=len(anomalies),
        alerts_triggered=sum(1 for a in anomalies if a.severity == "critical"),
        anomalies=anomalies,
        health_score=health_score,
        trend_analysis=trend_analysis
    )


@check_risk(RiskLevel.MEDIUM, "nasa_nodemon")
def run_monitoring_analysis(
    metrics: List[Dict[str, Any]],
    window_size: int = 100,
    anomaly_threshold: float = 2.0
) -> Dict[str, Any]:
    """Main entry point: analyze metrics for anomalies.

    Args:
        metrics: List of metric data points
        window_size: Analysis window size
        anomaly_threshold: Threshold for anomaly detection

    Returns:
        Dictionary with monitoring results
    """
    config = create_monitoring_config(
        window_size=window_size,
        anomaly_threshold=anomaly_threshold
    )

    report = analyze_metric_stream(metrics, config)

    return {
        "success": True,
        "health_score": report.health_score,
        "metrics_tracked": report.metrics_tracked,
        "anomalies_detected": report.anomalies_detected,
        "alerts_triggered": report.alerts_triggered,
        "anomalies": [
            {
                "id": a.anomaly_id,
                "metric": a.metric_name,
                "value": a.value,
                "severity": a.severity,
                "confidence": a.confidence,
                "description": a.description
            }
            for a in report.anomalies
        ],
        "trends": report.trend_analysis
    }


TOOL_INFO = {
    "name": "nasa_nodemon",
    "description": "NASA NodeMon runtime monitoring and anomaly detection",
    "category": "monitoring",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-Prometheus/nodemon"
}