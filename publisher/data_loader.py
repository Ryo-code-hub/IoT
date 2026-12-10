"""Dataset loader, chronological sorter, and station simulator."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from common.protocol import METRICS, StationInfo


DATA_FILENAMES: dict[str, str] = {
    "temperature": "temperature.txt",
    "humidity": "humidity.txt",
    "pressure": "pressure.txt",
}


@dataclass(frozen=True)
class DataRecord:
    """Aligned environmental sensor reading at a single timestamp."""

    timestamp: str
    temperature: float | None
    humidity: float | None
    pressure: float | None

    def get_metric(self, metric: str) -> float | None:
        """Return the value for a named metric."""
        if metric == "temperature":
            return self.temperature
        if metric == "humidity":
            return self.humidity
        if metric == "pressure":
            return self.pressure
        raise ValueError(f"Unsupported metric: {metric}")


@dataclass(frozen=True)
class DatasetSummary:
    """Summary statistics produced when loading raw sensor text files."""

    total_records: int
    start_timestamp: str
    end_timestamp: str
    missing_counts: dict[str, int]


def _has_all_data_files(directory: Path) -> bool:
    return directory.is_dir() and all(
        (directory / filename).is_file() for filename in DATA_FILENAMES.values()
    )


def find_default_data_dir() -> Path | None:
    """Locate the built-in sensor dataset directory (source and PyInstaller compatible)."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "data")
        candidates.append(Path(sys.executable).resolve().parent / "data")

    repo_root = Path(__file__).resolve().parent.parent
    candidates.append(repo_root / "data")
    candidates.append(repo_root.parent / "Temperature_Pressure_Humidity_IoTData")

    for candidate in candidates:
        if _has_all_data_files(candidate):
            return candidate
    return None


def _parse_metric_file(file_path: Path) -> tuple[dict[str, float | None], int]:
    """Parse one JSON-lines sensor file into a timestamp-to-value map."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Missing sensor data file: {file_path}")

    values: dict[str, float | None] = {}
    missing_count = 0

    with file_path.open("r", encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                day_map = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON in {file_path.name} line {line_no}: {exc}"
                ) from exc

            if not isinstance(day_map, dict):
                raise ValueError(
                    f"Expected JSON object in {file_path.name} line {line_no}"
                )

            for ts, raw_val in day_map.items():
                if raw_val == "" or raw_val is None:
                    values[ts] = None
                    missing_count += 1
                else:
                    values[ts] = float(raw_val)

    return values, missing_count


def load_sensor_dataset(
    data_dir: str | Path,
) -> tuple[list[DataRecord], DatasetSummary]:
    """Load, align, and chronologically sort temperature/humidity/pressure files."""
    base_path = Path(data_dir)
    if not base_path.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {base_path}")

    parsed_by_metric: dict[str, dict[str, float | None]] = {}
    missing_counts: dict[str, int] = {}
    all_timestamps: set[str] = set()

    for metric in METRICS:
        file_path = base_path / DATA_FILENAMES[metric]
        metric_map, missing = _parse_metric_file(file_path)
        parsed_by_metric[metric] = metric_map
        missing_counts[metric] = missing
        all_timestamps.update(metric_map.keys())

    if not all_timestamps:
        raise ValueError(f"No sensor records found in {base_path}")

    # Raw JSON objects in each daily line are unordered; sort chronologically.
    sorted_timestamps = sorted(all_timestamps, key=datetime.fromisoformat)

    temp_map = parsed_by_metric["temperature"]
    hum_map = parsed_by_metric["humidity"]
    pres_map = parsed_by_metric["pressure"]

    records = [
        DataRecord(
            timestamp=ts,
            temperature=temp_map.get(ts),
            humidity=hum_map.get(ts),
            pressure=pres_map.get(ts),
        )
        for ts in sorted_timestamps
    ]

    summary = DatasetSummary(
        total_records=len(records),
        start_timestamp=records[0].timestamp,
        end_timestamp=records[-1].timestamp,
        missing_counts=missing_counts,
    )
    return records, summary


def filter_records_by_date(
    records: list[DataRecord],
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[DataRecord]:
    """Filter chronologically ordered records by inclusive YYYY-MM-DD bounds."""
    if not start_date and not end_date:
        return list(records)

    filtered: list[DataRecord] = []
    for rec in records:
        day = rec.timestamp[:10]
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        filtered.append(rec)
    return filtered


def apply_station_offsets(
    record: DataRecord,
    station: StationInfo,
) -> dict[str, float | None]:
    """Apply simulated spatial offsets while preserving missing values."""
    adjusted: dict[str, float | None] = {}
    for metric in METRICS:
        raw_val = record.get_metric(metric)
        if raw_val is None:
            adjusted[metric] = None
            continue
        val = round(raw_val + station.offset_for(metric), 2)
        if metric == "humidity":
            val = max(0.0, min(100.0, val))
        adjusted[metric] = val
    return adjusted
