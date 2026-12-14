"""NASA AppEEARS (Application for Extracting and Exploring Analysis Ready Samples) integration.

AppEEARS provides analysis-ready data access and exploration. It provides:

- Sample extraction
- Area statistics
- Time series analysis
- Data aggregation
- Layer management

For Aegis, AppEEARS enables:
- Data sampling and aggregation
- Statistical analysis
- Pattern extraction
- Multi-source data fusion

This tool is safety-gated because data operations may affect analysis integrity.

Reference: https://appeears.earthdatacloud.nasa.gov
"""

from __future__ import annotations

import logging
import statistics
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_appeears")


@dataclass
class SamplePoint:
    """A sampled data point."""

    point_id: str
    latitude: float
    longitude: float
    value: float
    timestamp: str = ""
    layer: str = ""


@dataclass
class AreaStatistics:
    """Statistics for an area."""

    stats_id: str
    area_name: str
    mean: float = 0.0
    median: float = 0.0
    std: float = 0.0
    min_value: float = 0.0
    max_value: float = 0.0
    count: int = 0


@dataclass
class TimeSeriesResult:
    """Time series analysis result."""

    series_id: str
    location_name: str
    values: List[float] = field(default_factory=list)
    timestamps: List[str] = field(default_factory=list)
    statistics: Dict[str, float] = field(default_factory=dict)


@dataclass
class DataLayer:
    """A data layer for analysis."""

    layer_id: str
    name: str
    source: str
    resolution: float = 1.0
    unit: str = ""


def create_layer(name: str, source: str, resolution: float = 1.0) -> DataLayer:
    """Create a data layer."""
    return DataLayer(
        layer_id=f"layer-{uuid.uuid4().hex[:8]}",
        name=name,
        source=source,
        resolution=resolution
    )


def create_sample_point(
    latitude: float,
    longitude: float,
    value: float,
    layer: str = ""
) -> SamplePoint:
    """Create a sample point."""
    return SamplePoint(
        point_id=f"point-{uuid.uuid4().hex[:8]}",
        latitude=latitude,
        longitude=longitude,
        value=value,
        layer=layer
    )


def extract_samples(
    points: List[Dict[str, float]],
    layer: DataLayer
) -> List[SamplePoint]:
    """Extract samples from points."""
    samples = []
    for point in points:
        sample = create_sample_point(
            latitude=point.get("latitude", 0),
            longitude=point.get("longitude", 0),
            value=point.get("value", 0),
            layer=layer.name
        )
        samples.append(sample)
    return samples


def calculate_area_statistics(
    samples: List[SamplePoint],
    area_name: str = ""
) -> AreaStatistics:
    """Calculate statistics for sampled area."""
    values = [s.value for s in samples]

    if not values:
        return AreaStatistics(
            stats_id=f"stats-{uuid.uuid4().hex[:8]}",
            area_name=area_name
        )

    return AreaStatistics(
        stats_id=f"stats-{uuid.uuid4().hex[:8]}",
        area_name=area_name,
        mean=statistics.mean(values),
        median=statistics.median(values),
        std=statistics.stdev(values) if len(values) > 1 else 0,
        min_value=min(values),
        max_value=max(values),
        count=len(values)
    )


def aggregate_by_layer(
    samples: List[SamplePoint]
) -> Dict[str, AreaStatistics]:
    """Aggregate samples by layer."""
    layer_samples: Dict[str, List[SamplePoint]] = {}

    for sample in samples:
        layer = sample.layer or "default"
        if layer not in layer_samples:
            layer_samples[layer] = []
        layer_samples[layer].append(sample)

    results = {}
    for layer_name, layer_samps in layer_samples.items():
        results[layer_name] = calculate_area_statistics(layer_samps, layer_name)

    return results


def filter_samples(
    samples: List[SamplePoint],
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
    layer: Optional[str] = None
) -> List[SamplePoint]:
    """Filter samples by criteria."""
    result = samples

    if min_value is not None:
        result = [s for s in result if s.value >= min_value]
    if max_value is not None:
        result = [s for s in result if s.value <= max_value]
    if layer is not None:
        result = [s for s in result if s.layer == layer]

    return result


@check_risk(RiskLevel.LOW, "nasa_appeears")
def analyze_data(
    data_points: List[Dict[str, Any]],
    layer_name: str = "default",
    aggregation: str = "statistics"
) -> Dict[str, Any]:
    """Main entry point: analyze data samples.

    Args:
        data_points: List of data points with latitude, longitude, value
        layer_name: Layer name for grouping
        aggregation: Aggregation method ("statistics", "by_layer")

    Returns:
        Dictionary with analysis results
    """
    layer = create_layer(layer_name, "analysis")
    samples = extract_samples(data_points, layer)

    if aggregation == "by_layer":
        stats = aggregate_by_layer(samples)
        stats_dict = {
            name: {
                "mean": s.mean,
                "median": s.median,
                "std": s.std,
                "min": s.min_value,
                "max": s.max_value,
                "count": s.count
            }
            for name, s in stats.items()
        }
    else:
        area_stats = calculate_area_statistics(samples, layer_name)
        stats_dict = {
            "mean": area_stats.mean,
            "median": area_stats.median,
            "std": area_stats.std,
            "min": area_stats.min_value,
            "max": area_stats.max_value,
            "count": area_stats.count
        }

    return {
        "success": True,
        "samples_count": len(samples),
        "statistics": stats_dict
    }


TOOL_INFO = {
    "name": "nasa_appeears",
    "description": "NASA AppEEARS analysis-ready data extraction and exploration",
    "category": "analysis",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://appeears.earthdatacloud.nasa.gov"
}