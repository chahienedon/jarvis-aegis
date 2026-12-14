"""NASA WorldWind integration for Aegis.

NASA WorldWind is a 3D virtual globe API. It provides:

- 3D globe rendering
- Geographic data visualization
- Coordinate transformations
- Terrain rendering
- Layer management

For Aegis, WorldWind enables:
- Geographic system visualization
- Location-based operations
- Coordinate system conversions
- Spatial data analysis

This tool is safety-gated because geographic operations may access location data.

Reference: https://worldwind.arc.nasa.gov
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_worldwind")

EARTH_RADIUS_KM = 6371.0


@dataclass
class Position:
    """A geographic position."""

    latitude: float
    longitude: float
    altitude: float = 0.0

    def to_dict(self) -> Dict[str, float]:
        return {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "altitude": self.altitude
        }


@dataclass
class BoundingBox:
    """A geographic bounding box."""

    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float


@dataclass
class Layer:
    """A visualization layer."""

    layer_id: str
    name: str
    layer_type: str
    visible: bool = True
    opacity: float = 1.0
    data: Any = None


@dataclass
class GlobeState:
    """The state of a virtual globe."""

    globe_id: str
    center: Position
    zoom_level: float = 1.0
    layers: List[Layer] = field(default_factory=list)
    annotations: List[Dict[str, Any]] = field(default_factory=list)


def create_position(lat: float, lon: float, alt: float = 0.0) -> Position:
    """Create a geographic position."""
    return Position(
        latitude=max(-90, min(90, lat)),
        longitude=max(-180, min(180, lon)),
        altitude=alt
    )


def create_globe(center_lat: float = 0.0, center_lon: float = 0.0) -> GlobeState:
    """Create a virtual globe."""
    return GlobeState(
        globe_id=f"globe-{uuid.uuid4().hex[:8]}",
        center=create_position(center_lat, center_lon)
    )


def add_layer(
    globe: GlobeState,
    name: str,
    layer_type: str = "wms"
) -> Layer:
    """Add a layer to the globe."""
    layer = Layer(
        layer_id=f"layer-{uuid.uuid4().hex[:8]}",
        name=name,
        layer_type=layer_type
    )
    globe.layers.append(layer)
    return layer


def add_annotation(
    globe: GlobeState,
    position: Position,
    text: str,
    icon: Optional[str] = None
):
    """Add an annotation to the globe."""
    globe.annotations.append({
        "position": position.to_dict(),
        "text": text,
        "icon": icon
    })


def calculate_distance(pos1: Position, pos2: Position) -> float:
    """Calculate great-circle distance between two positions (Haversine)."""
    lat1 = math.radians(pos1.latitude)
    lat2 = math.radians(pos2.latitude)
    dlat = math.radians(pos2.latitude - pos1.latitude)
    dlon = math.radians(pos2.longitude - pos1.longitude)

    a = (math.sin(dlat / 2) ** 2 +
         math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    distance_km = EARTH_RADIUS_KM * c
    return distance_km


def calculate_bearing(pos1: Position, pos2: Position) -> float:
    """Calculate initial bearing from pos1 to pos2 (degrees)."""
    lat1 = math.radians(pos1.latitude)
    lat2 = math.radians(pos2.latitude)
    dlon = math.radians(pos2.longitude - pos1.longitude)

    x = math.sin(dlon) * math.cos(lat2)
    y = (math.cos(lat1) * math.sin(lat2) -
         math.sin(lat1) * math.cos(lat2) * math.cos(dlon))

    bearing = math.degrees(math.atan2(x, y))
    return (bearing + 360) % 360


def project_to_cartesian(pos: Position) -> tuple:
    """Project geographic position to Cartesian coordinates."""
    lat = math.radians(pos.latitude)
    lon = math.radians(pos.longitude)
    r = EARTH_RADIUS_KM + pos.altitude / 1000.0

    x = r * math.cos(lat) * math.cos(lon)
    y = r * math.cos(lat) * math.sin(lon)
    z = r * math.sin(lat)

    return (x, y, z)


def contains_point(box: BoundingBox, pos: Position) -> bool:
    """Check if a position is within a bounding box."""
    return (box.min_lat <= pos.latitude <= box.max_lat and
            box.min_lon <= pos.longitude <= box.max_lon)


def calculate_bbox_area(box: BoundingBox) -> float:
    """Calculate approximate area of bounding box in square km."""
    lat_range = box.max_lat - box.min_lat
    avg_lat = (box.min_lat + box.max_lat) / 2
    lon_range = box.max_lon - box.min_lon

    km_per_deg_lat = 111.0
    km_per_deg_lon = 111.0 * math.cos(math.radians(avg_lat))

    area = lat_range * km_per_deg_lat * lon_range * km_per_deg_lon
    return area


@check_risk(RiskLevel.LOW, "nasa_worldwind")
def visualize_location(
    latitude: float,
    longitude: float,
    label: str = "",
    zoom: float = 1.0
) -> Dict[str, Any]:
    """Main entry point: set up location visualization.

    Args:
        latitude: Latitude in degrees
        longitude: Longitude in degrees
        label: Location label
        zoom: Zoom level

    Returns:
        Dictionary with visualization setup
    """
    position = create_position(latitude, longitude)
    globe = create_globe(latitude, longitude)
    globe.zoom_level = zoom

    add_annotation(globe, position, label or f"({latitude:.4f}, {longitude:.4f})")

    cartesian = project_to_cartesian(position)

    return {
        "success": True,
        "globe_id": globe.globe_id,
        "position": position.to_dict(),
        "cartesian": {"x": cartesian[0], "y": cartesian[1], "z": cartesian[2]},
        "layers": len(globe.layers)
    }


@check_risk(RiskLevel.LOW, "nasa_worldwind")
def calculate_route(
    start: Dict[str, float],
    end: Dict[str, float]
) -> Dict[str, Any]:
    """Main entry point: calculate route between two points.

    Args:
        start: Start position {latitude, longitude}
        end: End position {latitude, longitude}

    Returns:
        Dictionary with route calculations
    """
    pos1 = create_position(start["latitude"], start["longitude"])
    pos2 = create_position(end["latitude"], end["longitude"])

    distance = calculate_distance(pos1, pos2)
    bearing = calculate_bearing(pos1, pos2)

    return {
        "success": True,
        "distance_km": distance,
        "distance_miles": distance * 0.621371,
        "bearing_degrees": bearing,
        "start": pos1.to_dict(),
        "end": pos2.to_dict()
    }


TOOL_INFO = {
    "name": "nasa_worldwind",
    "description": "NASA WorldWind 3D virtual globe and geographic visualization",
    "category": "geographic",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://worldwind.arc.nasa.gov"
}