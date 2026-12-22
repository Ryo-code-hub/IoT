"""Adapter between member 3's analysis engine and the member 4 visualisation GUI.

The GUI never touches SQLite or pandas directly: every call goes through
:class:`AnalysisGateway`, which returns plain dataclasses of ready-to-plot arrays.
When member 3 changes the engine, only this file needs updating.

Engine entry point (see ``analysis/README.md``)::

    from analysis.analysis_engine import SensorStore
    store = SensorStore('sensor.sqlite3')
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
from PySide6.QtCore import QObject, QThread, Signal

try:  # the engine lives on member 3's branch; keep the GUI importable without it
    from analysis.analysis_engine import SensorStore
except Exception:  # pragma: no cover - only hit before the engine is merged
    SensorStore = None  # type: ignore[assignment]

METRICS = ("temperature", "humidity", "pressure")
METRIC_LABELS = {"temperature": "温度", "humidity": "湿度", "pressure": "气压"}
UNITS = {"temperature": "℃", "humidity": "RH", "pressure": "hPa"}


class EngineMissing(RuntimeError):
    """Raised when member 3's analysis package is not importable."""


@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    lat: float
    lng: float

    @property
    def label(self) -> str:
        return f"{self.station_id} · {self.name}"


@dataclass
class TrendData:
    metric: str
    times: list[datetime] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    mean_times: list[datetime] = field(default_factory=list)
    mean_values: list[float] = field(default_factory=list)
    observed: int = 0
    imputed: int = 0
    freq_label: str = "原始"

    @property
    def unit(self) -> str:
        return UNITS[self.metric]


@dataclass
class ForecastData:
    metric: str
    model: str
    horizon_note: str = ""
    train_times: list[datetime] = field(default_factory=list)
    train_actual: list[float] = field(default_factory=list)
    train_fitted: list[float] = field(default_factory=list)
    test_times: list[datetime] = field(default_factory=list)
    test_actual: list[float] = field(default_factory=list)
    test_predicted: list[float] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    validation_mae: dict[str, float] = field(default_factory=dict)
    cutoff: datetime | None = None

    @property
    def unit(self) -> str:
        return UNITS[self.metric]


@dataclass
class CorrelationData:
    labels: list[str] = field(default_factory=list)
    matrix: list[list[float]] = field(default_factory=list)
    scatter_x: list[float] = field(default_factory=list)
    scatter_y: list[float] = field(default_factory=list)
    x_field: str = "temperature"
    y_field: str = "humidity"
    regression: dict[str, Any] = field(default_factory=dict)


@dataclass
class StatisticsData:
    summary_columns: list[str] = field(default_factory=list)
    summary_rows: list[list[str]] = field(default_factory=list)
    aggregate: pd.DataFrame | None = None
    observed: dict[str, int] = field(default_factory=dict)
    imputed: dict[str, int] = field(default_factory=dict)


def _to_datetimes(index) -> list[datetime]:
    return [ts.to_pydatetime() for ts in index]


def _clean_floats(series) -> list[float]:
    return [float(v) if v is not None and np.isfinite(v) else float("nan") for v in series]


class AnalysisGateway(QObject):
    """Thin, GUI-friendly facade over :class:`SensorStore`."""

    def __init__(self, db_path: str | Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._store = None
        if db_path:
            self.open(db_path)

    # -- lifecycle ---------------------------------------------------------
    def open(self, db_path: str | Path) -> None:
        if SensorStore is None:
            raise EngineMissing(
                "未找到 analysis 分析引擎（3 号模块）。请先合并 member3/analysis-engine 分支，"
                "或确认仓库根目录下存在 analysis/analysis_engine.py。"
            )
        path = Path(db_path)
        if not path.exists():
            raise FileNotFoundError(f"数据库不存在：{path}")
        self._store = SensorStore(path)

    @property
    def store(self):
        if self._store is None:
            raise RuntimeError("尚未打开数据库")
        return self._store

    @property
    def is_open(self) -> bool:
        return self._store is not None

    # -- metadata ----------------------------------------------------------
    def stations(self) -> list[Station]:
        frame = self.store.stations()
        return [
            Station(str(row.station_id), str(row.name), float(row.lat), float(row.lng))
            for row in frame.itertuples(index=False)
        ]

    def bounds(self, station_id: str) -> tuple[datetime, datetime] | None:
        frame = self.store.query(station_id)
        if frame.empty:
            return None
        stamps = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
        return stamps.min().to_pydatetime(), stamps.max().to_pydatetime()

    # -- analyses ----------------------------------------------------------
    def trend(self, station_id: str, start: datetime, end: datetime,
              metric: str, freq: str | None) -> TrendData:
        raw = self.store.clean(station_id, start, end)
        if raw.empty:
            raise ValueError("所选时段内没有数据")
        # ``raw`` is already interpolated, so count observations before cleaning:
        # imputed = rows that gained a value through interior interpolation.
        before = self.store.query(station_id, start, end).set_index("timestamp")[metric]
        observed = int(before.notna().sum())
        imputed = int(raw[metric].notna().sum()) - observed
        data = TrendData(metric=metric, observed=observed, imputed=imputed)
        if freq:
            mean = raw[metric].resample(freq).mean().dropna()
            data.mean_times = _to_datetimes(mean.index)
            data.mean_values = _clean_floats(mean.to_numpy())
            data.freq_label = "小时均值" if freq == "h" else "日均值"
        # Raw observations keep their gaps; the mean line below uses the cleaned series.
        data.times = _to_datetimes(before.index)
        data.values = _clean_floats(before.to_numpy())
        return data

    def forecast(self, station_id: str, metric: str, start: datetime,
                 cutoff: datetime, end: datetime, freq: str = "h",
                 rolling: bool = False) -> ForecastData:
        if rolling:
            result = self.store.forecast_rolling(station_id, metric, start, cutoff, end)
            data = ForecastData(metric=metric, model=str(result["model"]),
                                horizon_note=f"滚动预测 horizon={result.get('horizon', 1)}h")
        else:
            result = self.store.forecast(station_id, metric, start, cutoff, end, freq=freq)
            data = ForecastData(metric=metric, model=str(result["model"]),
                                horizon_note=f"固定起点外推（{freq}）")
        data.metrics = dict(result.get("metrics") or {})
        data.validation_mae = dict(result.get("validation_mae") or {})
        data.cutoff = cutoff
        training = result.get("training")
        if training is not None and not training.empty:
            data.train_times = _to_datetimes(training.index)
            data.train_actual = _clean_floats(training["actual"].to_numpy())
            data.train_fitted = _clean_floats(training["fitted"].to_numpy())
        prediction = result.get("prediction")
        if prediction is not None and not prediction.empty:
            data.test_times = _to_datetimes(prediction.index)
            data.test_actual = _clean_floats(prediction["actual"].to_numpy())
            data.test_predicted = _clean_floats(prediction["predicted"].to_numpy())
        return data

    def correlation(self, station_id: str, start: datetime, end: datetime,
                    freq: str | None, x_field: str, y_field: str) -> CorrelationData:
        result = self.store.correlation(station_id, start, end, freq)
        pearson = result["pearson"]
        points = result["points"]
        data = CorrelationData(
            labels=[METRIC_LABELS[f] for f in METRICS],
            matrix=[[float(pearson.loc[a, b]) for b in METRICS] for a in METRICS],
            x_field=x_field,
            y_field=y_field,
        )
        pair = points[[x_field, y_field]].dropna()
        data.scatter_x = _clean_floats(pair[x_field].to_numpy())
        data.scatter_y = _clean_floats(pair[y_field].to_numpy())
        data.regression = dict((result.get("regressions") or {}).get((x_field, y_field), {}))
        return data

    def statistics(self, station_id: str, start: datetime, end: datetime,
                   freq: str = "h") -> StatisticsData:
        result = self.store.statistics(station_id, start, end, freq)
        summary = result["summary"]
        observed = {METRIC_LABELS[f]: int(result["observed_count"][f]) for f in METRICS}
        imputed = {METRIC_LABELS[f]: int(result["imputed_count"][f]) for f in METRICS}

        def fmt(stat: str, value) -> str:
            if stat == "count":
                return str(int(value))
            if isinstance(value, (int, np.integer)):
                return str(int(value))
            if isinstance(value, (float, np.floating)):
                return "—" if not np.isfinite(value) else f"{value:.2f}"
            return str(value)

        labels = ["样本数（插补后）", "均值", "最小值", "最大值", "标准差"]
        rows: list[list[str]] = []
        for stat, label in zip(("count", "mean", "min", "max", "std"), labels):
            rows.append([label] + [fmt(stat, summary.loc[stat, f]) for f in METRICS])
        rows.append(["插补数"] + [str(imputed[METRIC_LABELS[f]]) for f in METRICS])
        rows.append(["有效观测"] + [str(observed[METRIC_LABELS[f]]) for f in METRICS])
        return StatisticsData(
            summary_columns=["统计量"] + [METRIC_LABELS[f] for f in METRICS],
            summary_rows=rows,
            aggregate=result["aggregate"],
            observed=observed,
            imputed=imputed,
        )


class Task(QThread):
    """Run one gateway call off the GUI thread and report success or failure."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # noqa: BLE001 - surfaced in the GUI status bar
            detail = f"{exc}"
            if not detail:
                detail = traceback.format_exc(limit=1)
            self.failed.emit(detail)
