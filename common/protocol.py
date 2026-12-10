"""MQTT topic, JSON payload, and station metadata specifications."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_BROKER_HOST = "127.0.0.1"
DEFAULT_BROKER_PORT = 1883
DEFAULT_QOS = 1

METRICS: tuple[str, ...] = ("temperature", "humidity", "pressure")

UNITS: dict[str, str] = {
    "temperature": "℃",
    "humidity": "RH",
    "pressure": "hPa",
}

METRIC_LABELS: dict[str, str] = {
    "temperature": "温度",
    "humidity": "湿度",
    "pressure": "气压",
}


@dataclass(frozen=True)
class StationInfo:
    """Sensor monitoring station metadata and simulated regional offsets."""

    station_id: str
    name: str
    lat: float
    lng: float
    temp_offset: float = 0.0
    humidity_offset: float = 0.0
    pressure_offset: float = 0.0

    def to_location_dict(self) -> dict[str, Any]:
        """Return the protocol-compliant location dictionary."""
        return {
            "name": self.name,
            "lat": self.lat,
            "lng": self.lng,
        }

    def offset_for(self, metric: str) -> float:
        """Return the configured simulated offset for a metric."""
        if metric == "temperature":
            return self.temp_offset
        if metric == "humidity":
            return self.humidity_offset
        if metric == "pressure":
            return self.pressure_offset
        raise ValueError(f"Unsupported metric: {metric}")


DEFAULT_STATIONS: tuple[StationInfo, ...] = (
    StationInfo(
        station_id="station_01",
        name="嘉定校区安楼",
        lat=31.2856,
        lng=121.2149,
        temp_offset=0.0,
        humidity_offset=0.0,
        pressure_offset=0.0,
    ),
    StationInfo(
        station_id="station_02",
        name="嘉定校区图书馆",
        lat=31.2872,
        lng=121.2118,
        temp_offset=0.4,
        humidity_offset=-1.5,
        pressure_offset=-0.2,
    ),
    StationInfo(
        station_id="station_03",
        name="嘉定校区济事楼",
        lat=31.2841,
        lng=121.2175,
        temp_offset=-0.3,
        humidity_offset=1.8,
        pressure_offset=0.3,
    ),
)

STATION_MAP: dict[str, StationInfo] = {s.station_id: s for s in DEFAULT_STATIONS}


def get_station(station_id: str) -> StationInfo:
    """Look up a station by ID, raising KeyError if unknown."""
    if station_id not in STATION_MAP:
        raise KeyError(f"Unknown station_id: {station_id}")
    return STATION_MAP[station_id]


def metric_topic(station_id: str, metric: str) -> str:
    """Build the single-metric MQTT topic path."""
    if metric not in METRICS:
        raise ValueError(f"Unsupported metric: {metric}")
    return f"iot/env/{station_id}/{metric}"


def bundle_topic(station_id: str) -> str:
    """Build the bundled multi-metric MQTT topic path."""
    return f"iot/env/{station_id}/bundle"


def build_metric_payload(
    station: StationInfo,
    timestamp: str,
    metric: str,
    value: float | None,
) -> dict[str, Any]:
    """Build a single-metric JSON payload matching Docs/MQTT通信协议规范.md."""
    if metric not in METRICS:
        raise ValueError(f"Unsupported metric: {metric}")
    return {
        "station_id": station.station_id,
        "location": station.to_location_dict(),
        "timestamp": timestamp,
        "metric": metric,
        "value": value,
        "unit": UNITS[metric],
    }


def build_bundle_payload(
    station: StationInfo,
    timestamp: str,
    values: dict[str, float | None],
) -> dict[str, Any]:
    """Build a bundled JSON payload matching Docs/MQTT通信协议规范.md."""
    return {
        "station_id": station.station_id,
        "location": station.to_location_dict(),
        "timestamp": timestamp,
        "values": {metric: values.get(metric) for metric in METRICS},
        "units": dict(UNITS),
    }
