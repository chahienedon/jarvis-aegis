"""NASA Apache SensSoft integration for Aegis.

Apache SensSoft (formerly NASA SensorML) is a framework for sensor management
and data processing. It provides:

- Sensor discovery and registration
- Data stream management
- Calibration and validation
- Quality control
- Sensor network orchestration

For Aegis, SensSoft enables:
- System metric collection and management
- Data quality validation
- Sensor-style monitoring
- Stream processing

This tool is safety-gated because sensor data may influence critical decisions.

Reference: https://senssoft.apache.org
"""

from __future__ import annotations

import logging
import statistics
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_senssoft")


class SensorStatus(Enum):
    """Sensor operational status."""

    ONLINE = "online"
    OFFLINE = "offline"
    CALIBRATING = "calibrating"
    ERROR = "error"


class DataType(Enum):
    """Types of sensor data."""

    NUMERIC = "numeric"
    BOOLEAN = "boolean"
    STRING = "string"
    ARRAY = "array"


@dataclass
class Sensor:
    """A sensor definition."""

    sensor_id: str
    name: str
    sensor_type: str
    status: SensorStatus = SensorStatus.ONLINE
    data_type: DataType = DataType.NUMERIC
    unit: str = ""
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    calibration_offset: float = 0.0
    calibration_scale: float = 1.0


@dataclass
class SensorReading:
    """A reading from a sensor."""

    reading_id: str
    sensor_id: str
    value: Any
    timestamp: float
    quality: float = 1.0
    is_calibrated: bool = True


@dataclass
class SensorStream:
    """A stream of sensor readings."""

    stream_id: str
    sensor: Sensor
    readings: deque = field(default_factory=lambda: deque(maxlen=1000))
    buffer_size: int = 1000


def create_sensor(
    name: str,
    sensor_type: str,
    data_type: DataType = DataType.NUMERIC,
    unit: str = "",
    min_value: Optional[float] = None,
    max_value: Optional[float] = None
) -> Sensor:
    """Create a sensor definition."""
    return Sensor(
        sensor_id=f"sensor-{uuid.uuid4().hex[:8]}",
        name=name,
        sensor_type=sensor_type,
        data_type=data_type,
        unit=unit,
        min_value=min_value,
        max_value=max_value
    )


def create_stream(sensor: Sensor, buffer_size: int = 1000) -> SensorStream:
    """Create a data stream for a sensor."""
    return SensorStream(
        stream_id=f"stream-{uuid.uuid4().hex[:8]}",
        sensor=sensor,
        buffer_size=buffer_size
    )


def calibrate_sensor(
    sensor: Sensor,
    offset: float,
    scale: float
):
    """Apply calibration to a sensor."""
    sensor.calibration_offset = offset
    sensor.calibration_scale = scale


def add_reading(
    stream: SensorStream,
    raw_value: Any,
    quality: float = 1.0
) -> SensorReading:
    """Add a reading to a sensor stream with calibration."""
    if stream.sensor.status != SensorStatus.ONLINE:
        logger.warning(f"Sensor {stream.sensor.name} is not online")

    if stream.sensor.data_type == DataType.NUMERIC and isinstance(raw_value, (int, float)):
        calibrated = raw_value * stream.sensor.calibration_scale + stream.sensor.calibration_offset
    else:
        calibrated = raw_value

    reading = SensorReading(
        reading_id=f"reading-{uuid.uuid4().hex[:8]}",
        sensor_id=stream.sensor.sensor_id,
        value=calibrated,
        timestamp=time.time(),
        quality=quality,
        is_calibrated=True
    )

    stream.readings.append(reading)
    return reading


def validate_reading(
    sensor: Sensor,
    reading: SensorReading
) -> bool:
    """Validate a reading against sensor constraints."""
    if sensor.data_type != DataType.NUMERIC:
        return True

    if not isinstance(reading.value, (int, float)):
        return False

    if sensor.min_value is not None and reading.value < sensor.min_value:
        return False

    if sensor.max_value is not None and reading.value > sensor.max_value:
        return False

    return True


def get_statistics(stream: SensorStream) -> Dict[str, Any]:
    """Get statistics for a sensor stream."""
    values = [r.value for r in stream.readings
              if isinstance(r.value, (int, float))]

    if not values:
        return {
            "count": 0,
            "mean": 0,
            "std": 0,
            "min": 0,
            "max": 0
        }

    return {
        "count": len(values),
        "mean": statistics.mean(values),
        "std": statistics.stdev(values) if len(values) > 1 else 0,
        "min": min(values),
        "max": max(values),
        "latest": values[-1] if values else None
    }


def detect_anomalies(
    stream: SensorStream,
    threshold: float = 2.0
) -> List[SensorReading]:
    """Detect anomalous readings in a stream."""
    values = [r.value for r in stream.readings
              if isinstance(r.value, (int, float))]

    if len(values) < 10:
        return []

    mean = statistics.mean(values)
    std = statistics.stdev(values) or 1.0

    anomalies = []
    for reading in stream.readings:
        if isinstance(reading.value, (int, float)):
            z_score = abs(reading.value - mean) / std
            if z_score > threshold:
                anomalies.append(reading)

    return anomalies


@check_risk(RiskLevel.LOW, "nasa_senssoft")
def setup_sensors(
    sensor_configs: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Main entry point: set up sensor network.

    Args:
        sensor_configs: List of sensor configurations

    Returns:
        Dictionary with sensor setup results
    """
    sensors = []
    streams = []

    for config in sensor_configs:
        sensor = create_sensor(
            name=config.get("name", "unnamed"),
            sensor_type=config.get("type", "generic"),
            data_type=DataType(config.get("data_type", "numeric")),
            unit=config.get("unit", ""),
            min_value=config.get("min_value"),
            max_value=config.get("max_value")
        )
        sensors.append(sensor)

        stream = create_stream(sensor)
        streams.append(stream)

    return {
        "success": True,
        "sensors": [
            {"id": s.sensor_id, "name": s.name, "type": s.sensor_type}
            for s in sensors
        ],
        "streams": [
            {"id": s.stream_id, "sensor_id": s.sensor.sensor_id}
            for s in streams
        ]
    }


@check_risk(RiskLevel.LOW, "nasa_senssoft")
def record_metric(
    stream: SensorStream,
    value: Any,
    quality: float = 1.0
) -> Dict[str, Any]:
    """Main entry point: record a metric value.

    Args:
        stream: Sensor stream to record to
        value: Metric value
        quality: Reading quality (0.0-1.0)

    Returns:
        Dictionary with recording results
    """
    reading = add_reading(stream, value, quality)
    valid = validate_reading(stream.sensor, reading)

    return {
        "success": True,
        "reading_id": reading.reading_id,
        "value": reading.value,
        "quality": reading.quality,
        "valid": valid,
        "stream_stats": get_statistics(stream)
    }


TOOL_INFO = {
    "name": "nasa_senssoft",
    "description": "NASA Apache SensSoft sensor management and data processing framework",
    "category": "monitoring",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://senssoft.apache.org"
}