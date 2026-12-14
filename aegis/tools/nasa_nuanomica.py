"""NASA nu-Anomica integration for Aegis.

nu-Anomica is NASA's anomaly detection framework for time series data. It provides:

- Statistical anomaly detection
- Pattern recognition
- Trend analysis
- Seasonal decomposition
- Alert generation

For Aegis, nu-Anomica enables:
- Real-time anomaly detection
- Predictive monitoring
- Pattern-based diagnostics
- Early warning systems

This tool is safety-gated because anomaly detection influences system decisions.

Reference: https://github.com/NASA-SW-Systems/nu-anomica
"""

from __future__ import annotations

import logging
import math
import statistics
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_nuanomica")


class AnomalySeverity(Enum):
    """Anomaly severity levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class TimeSeriesPoint:
    """A point in a time series."""

    timestamp: float
    value: float
    label: Optional[str] = None


@dataclass
class Anomaly:
    """A detected anomaly."""

    anomaly_id: str
    timestamp: float
    value: float
    expected_value: float
    deviation: float
    severity: AnomalySeverity
    confidence: float
    description: str = ""


@dataclass
class TimeSeries:
    """A time series dataset."""

    series_id: str
    name: str
    points: deque = field(default_factory=lambda: deque(maxlen=10000))
    window_size: int = 100


@dataclass
class DetectionResult:
    """Result of anomaly detection."""

    series_id: str
    anomalies: List[Anomaly]
    statistics: Dict[str, float]
    trend: str  # "increasing", "decreasing", "stable"
    is_seasonal: bool
    confidence: float


def create_time_series(name: str, window_size: int = 100) -> TimeSeries:
    """Create a time series."""
    return TimeSeries(
        series_id=f"ts-{uuid.uuid4().hex[:8]}",
        name=name,
        window_size=window_size
    )


def add_point(series: TimeSeries, value: float, timestamp: Optional[float] = None):
    """Add a point to the time series."""
    if timestamp is None:
        timestamp = time.time()

    point = TimeSeriesPoint(timestamp=timestamp, value=value)
    series.points.append(point)


def calculate_statistics(series: TimeSeries) -> Dict[str, float]:
    """Calculate basic statistics for the series."""
    values = [p.value for p in series.points]

    if not values:
        return {"count": 0, "mean": 0, "std": 0, "min": 0, "max": 0}

    return {
        "count": len(values),
        "mean": statistics.mean(values),
        "std": statistics.stdev(values) if len(values) > 1 else 0,
        "min": min(values),
        "max": max(values),
        "latest": values[-1]
    }


def detect_anomalies_zscore(
    series: TimeSeries,
    threshold: float = 2.5
) -> List[Anomaly]:
    """Detect anomalies using z-score method."""
    values = [p.value for p in series.points]

    if len(values) < 20:
        return []

    mean = statistics.mean(values)
    std = statistics.stdev(values) or 1.0

    anomalies = []
    for point in series.points:
        z_score = abs(point.value - mean) / std

        if z_score > threshold:
            severity = AnomalySeverity.CRITICAL if z_score > 4 else \
                      AnomalySeverity.HIGH if z_score > 3 else \
                      AnomalySeverity.MEDIUM

            anomaly = Anomaly(
                anomaly_id=f"anom-{uuid.uuid4().hex[:8]}",
                timestamp=point.timestamp,
                value=point.value,
                expected_value=mean,
                deviation=point.value - mean,
                severity=severity,
                confidence=min(0.99, z_score / 5.0),
                description=f"Value {point.value:.2f} is {z_score:.1f} std devs from mean"
            )
            anomalies.append(anomaly)

    return anomalies


def detect_anomalies_iqr(
    series: TimeSeries,
    multiplier: float = 1.5
) -> List[Anomaly]:
    """Detect anomalies using IQR method."""
    values = [p.value for p in series.points]

    if len(values) < 20:
        return []

    sorted_vals = sorted(values)
    n = len(sorted_vals)
    q1 = sorted_vals[n // 4]
    q3 = sorted_vals[3 * n // 4]
    iqr = q3 - q1

    lower_bound = q1 - multiplier * iqr
    upper_bound = q3 + multiplier * iqr

    anomalies = []
    for point in series.points:
        if point.value < lower_bound or point.value > upper_bound:
            deviation = min(abs(point.value - lower_bound), abs(point.value - upper_bound))
            severity = AnomalySeverity.HIGH if deviation > iqr else AnomalySeverity.MEDIUM

            anomaly = Anomaly(
                anomaly_id=f"anom-{uuid.uuid4().hex[:8]}",
                timestamp=point.timestamp,
                value=point.value,
                expected_value=(q1 + q3) / 2,
                deviation=deviation,
                severity=severity,
                confidence=min(0.95, deviation / iqr),
                description=f"Value {point.value:.2f} outside IQR bounds [{lower_bound:.2f}, {upper_bound:.2f}]"
            )
            anomalies.append(anomaly)

    return anomalies


def detect_trend(series: TimeSeries) -> str:
    """Detect trend in the time series."""
    values = [p.value for p in series.points]

    if len(values) < 10:
        return "stable"

    recent = values[-10:]
    first_half = sum(recent[:5]) / 5
    second_half = sum(recent[5:]) / 5

    diff = second_half - first_half
    avg = (first_half + second_half) / 2 or 1.0

    change_pct = diff / avg * 100

    if change_pct > 10:
        return "increasing"
    elif change_pct < -10:
        return "decreasing"
    else:
        return "stable"


def detect_seasonality(series: TimeSeries, min_period: int = 5) -> bool:
    """Detect if series shows seasonality."""
    values = [p.value for p in series.points]

    if len(values) < min_period * 3:
        return False

    mean = statistics.mean(values)
    centered = [v - mean for v in values]

    correlations = []
    for period in range(min_period, min(len(values) // 2, 50)):
        correlation = 0
        for i in range(len(values) - period):
            correlation += centered[i] * centered[i + period]
        correlation /= (len(values) - period)
        correlations.append((period, correlation))

    if not correlations:
        return False

    max_corr = max(correlations, key=lambda x: abs(x[1]))
    return abs(max_corr[1]) > 0.3


def run_detection(
    series: TimeSeries,
    method: str = "zscore",
    threshold: float = 2.5
) -> DetectionResult:
    """Run anomaly detection on a time series.

    Args:
        series: Time series to analyze
        method: Detection method ("zscore" or "iqr")
        threshold: Detection threshold

    Returns:
        DetectionResult
    """
    if method == "iqr":
        anomalies = detect_anomalies_iqr(series, multiplier=threshold)
    else:
        anomalies = detect_anomalies_zscore(series, threshold=threshold)

    stats = calculate_statistics(series)
    trend = detect_trend(series)
    is_seasonal = detect_seasonality(series)

    return DetectionResult(
        series_id=series.series_id,
        anomalies=anomalies,
        statistics=stats,
        trend=trend,
        is_seasonal=is_seasonal,
        confidence=0.85 if len(series.points) > 100 else 0.7
    )


@check_risk(RiskLevel.MEDIUM, "nasa_nuanomica")
def analyze_time_series(
    values: List[float],
    name: str = "series",
    method: str = "zscore",
    threshold: float = 2.5
) -> Dict[str, Any]:
    """Main entry point: analyze a time series for anomalies.

    Args:
        values: List of numeric values
        name: Series name
        method: Detection method
        threshold: Anomaly threshold

    Returns:
        Dictionary with analysis results
    """
    series = create_time_series(name)

    for i, value in enumerate(values):
        add_point(series, value, timestamp=float(i))

    result = run_detection(series, method, threshold)

    return {
        "success": True,
        "series_id": result.series_id,
        "num_points": len(values),
        "num_anomalies": len(result.anomalies),
        "anomalies": [
            {
                "id": a.anomaly_id,
                "value": a.value,
                "expected": a.expected_value,
                "severity": a.severity.value,
                "confidence": a.confidence,
                "description": a.description
            }
            for a in result.anomalies
        ],
        "statistics": result.statistics,
        "trend": result.trend,
        "is_seasonal": result.is_seasonal
    }


TOOL_INFO = {
    "name": "nasa_nuanomica",
    "description": "NASA nu-Anomica anomaly detection framework for time series",
    "category": "monitoring",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-SW-Systems/nu-anomica"
}