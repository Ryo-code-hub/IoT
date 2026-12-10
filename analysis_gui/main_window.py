"""Member 4: analysis-end visualisation GUI (PySide6 + Matplotlib).

Four views, all fed by member 3's :class:`SensorStore` through :class:`AnalysisGateway`:

1. 历史趋势   —— cleaned observations and their hourly/daily mean
2. 预测对比   —— prediction curve vs real curve, metrics (R²/RMSE/MAE) and residuals
3. 相关性     —— Pearson heat map plus regression scatter for one metric pair
4. 统计报表   —— summary table and hourly/daily aggregate table, CSV export
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .charts import CorrelationChart, ForecastChart, TrendChart
from .data_source import (
    METRIC_LABELS,
    METRICS,
    AnalysisGateway,
    CorrelationData,
    ForecastData,
    StatisticsData,
    Task,
    TrendData,
)

FREQ_CHOICES = [("原始采样", None), ("小时均值", "h"), ("日均值", "D")]


def _to_timestamp(value: QDateTime) -> pd.Timestamp:
    """Interpret the widget's wall-clock time exactly as stored (UTC-marked, original clock)."""
    return pd.Timestamp(value.toPython()).tz_localize("UTC")


def _fill_table(table: QTableWidget, columns: list[str], rows: list[list[str]]) -> None:
    table.clear()
    table.setColumnCount(len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if c > 0:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(r, c, item)
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.Stretch)


class AnalysisWindow(QMainWindow):
    def __init__(self, db_path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("物联网环境数据分析端 —— 可视化平台")
        self.resize(1360, 820)
        self.gateway = AnalysisGateway()
        self._task: Task | None = None
        self._stations: list = []
        self._current_chart = None

        self._build_ui()
        if db_path:
            self._load_database(db_path)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)
        root.addWidget(self._build_sidebar(), 0)
        root.addWidget(self._build_tabs(), 1)
        self.setCentralWidget(central)

        self.status = self.statusBar()
        self.status.showMessage("请选择数据库文件（sensor.sqlite3）后开始分析")

        refresh = QAction("刷新", self)
        refresh.setShortcut("F5")
        refresh.triggered.connect(self.refresh_all)
        self.addAction(refresh)

    def _build_sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setFixedWidth(312)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        source = QGroupBox("数据源")
        source_layout = QVBoxLayout(source)
        row = QHBoxLayout()
        self.db_edit = QLineEdit()
        self.db_edit.setPlaceholderText("sensor.sqlite3")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse_db)
        row.addWidget(self.db_edit, 1)
        row.addWidget(browse)
        source_layout.addLayout(row)
        open_button = QPushButton("打开数据库")
        open_button.setObjectName("primary")
        open_button.clicked.connect(lambda: self._load_database(self.db_edit.text().strip()))
        source_layout.addWidget(open_button)
        layout.addWidget(source)

        params = QGroupBox("分析参数")
        form = QFormLayout(params)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setSpacing(8)

        self.station_combo = QComboBox()
        self.metric_combo = QComboBox()
        for metric in METRICS:
            self.metric_combo.addItem(f"{METRIC_LABELS[metric]}", metric)
        self.start_edit = QDateTimeEdit()
        self.end_edit = QDateTimeEdit()
        for edit in (self.start_edit, self.end_edit):
            edit.setDisplayFormat("yyyy-MM-dd HH:mm")
            edit.setCalendarPopup(True)
        self.freq_combo = QComboBox()
        for label, value in FREQ_CHOICES:
            self.freq_combo.addItem(label, value)
        self.freq_combo.setCurrentIndex(1)
        self.window_spin = QSpinBox()
        self.window_spin.setRange(1, 60)
        self.window_spin.setValue(7)
        self.window_spin.setSuffix(" 天")
        self.rolling_check = QComboBox()
        self.rolling_check.addItem("滚动预测（推荐）", True)
        self.rolling_check.addItem("固定起点外推", False)

        form.addRow("监测站点", self.station_combo)
        form.addRow("分析指标", self.metric_combo)
        form.addRow("起始时间", self.start_edit)
        form.addRow("结束时间", self.end_edit)
        form.addRow("统计聚合", self.freq_combo)
        form.addRow("预测窗口", self.window_spin)
        form.addRow("预测方式", self.rolling_check)
        layout.addWidget(params)

        run = QPushButton("刷新全部分析")
        run.setObjectName("primary")
        run.setMinimumHeight(34)
        run.clicked.connect(self.refresh_all)
        layout.addWidget(run)
        self.run_button = run

        export = QGroupBox("导出")
        export_layout = QVBoxLayout(export)
        self.export_png = QPushButton("导出当前图表 PNG")
        self.export_png.clicked.connect(lambda: self._export_chart())
        self.export_csv = QPushButton("导出统计报表 CSV")
        self.export_csv.clicked.connect(lambda: self._export_statistics())
        export_layout.addWidget(self.export_png)
        export_layout.addWidget(self.export_csv)
        layout.addWidget(export)

        layout.addStretch(1)
        self.hint = QLabel("F5 刷新 · 图表右上角为评价指标")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#5C6B7A; font-size:9pt;")
        layout.addWidget(self.hint)
        return panel

    def _build_tabs(self) -> QWidget:
        self.tabs = QTabWidget()

        self.trend_chart = TrendChart()
        self.forecast_chart = ForecastChart(height=4.8)
        self.correlation_chart = CorrelationChart(height=4.4)

        trend_page = QWidget()
        trend_layout = QVBoxLayout(trend_page)
        trend_layout.setContentsMargins(6, 6, 6, 6)
        trend_layout.addWidget(self.trend_chart)
        self.tabs.addTab(trend_page, "历史趋势")

        forecast_page = QWidget()
        forecast_layout = QVBoxLayout(forecast_page)
        forecast_layout.setContentsMargins(6, 6, 6, 6)
        forecast_layout.addWidget(self.forecast_chart)
        self.tabs.addTab(forecast_page, "预测对比")

        correlation_page = QWidget()
        correlation_layout = QVBoxLayout(correlation_page)
        correlation_layout.setContentsMargins(6, 6, 6, 6)
        pair_row = QHBoxLayout()
        pair_row.addWidget(QLabel("回归配对"))
        self.x_combo = QComboBox()
        self.y_combo = QComboBox()
        for metric in METRICS:
            self.x_combo.addItem(METRIC_LABELS[metric], metric)
            self.y_combo.addItem(METRIC_LABELS[metric], metric)
        self.x_combo.setCurrentIndex(0)
        self.y_combo.setCurrentIndex(1)
        recompute = QPushButton("重算相关")
        recompute.clicked.connect(self.refresh_correlation)
        pair_row.addWidget(self.x_combo)
        pair_row.addWidget(QLabel("↔"))
        pair_row.addWidget(self.y_combo)
        pair_row.addStretch(1)
        pair_row.addWidget(recompute)
        correlation_layout.addLayout(pair_row)
        correlation_layout.addWidget(self.correlation_chart)
        self.tabs.addTab(correlation_page, "相关性分析")

        stats_page = QWidget()
        stats_layout = QVBoxLayout(stats_page)
        stats_layout.setContentsMargins(6, 6, 6, 6)
        stats_layout.addWidget(QLabel("总体统计（插补后）"))
        self.summary_table = QTableWidget()
        self.summary_table.setMinimumHeight(210)
        stats_layout.addWidget(self.summary_table, 2)
        self.aggregate_label = QLabel("分时段聚合")
        stats_layout.addWidget(self.aggregate_label)
        self.aggregate_table = QTableWidget()
        stats_layout.addWidget(self.aggregate_table, 3)
        self.tabs.addTab(stats_page, "统计报表")

        self.tabs.currentChanged.connect(self._sync_export_state)
        return self.tabs

    # ------------------------------------------------------------- actions
    def _browse_db(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择数据库", "", "SQLite 数据库 (*.sqlite3 *.db);;所有文件 (*)")
        if path:
            self.db_edit.setText(path)
            self._load_database(path)

    def _load_database(self, path: str) -> None:
        if not path:
            QMessageBox.warning(self, "提示", "请先选择数据库文件")
            return
        try:
            self.gateway.open(path)
            self._stations = self.gateway.stations()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        self.station_combo.clear()
        for station in self._stations:
            self.station_combo.addItem(station.label, station.station_id)
        if not self._stations:
            QMessageBox.warning(self, "提示", "数据库中没有站点记录，请先运行订阅入库端")
            return
        self._apply_default_range()
        self.refresh_all()

    def _apply_default_range(self) -> None:
        station_id = self.station_combo.currentData()
        if not station_id:
            return
        bounds = self.gateway.bounds(station_id)
        if not bounds:
            return
        start, end = bounds
        self.start_edit.setDateTime(QDateTime(start.replace(tzinfo=None)))
        self.end_edit.setDateTime(QDateTime(end.replace(tzinfo=None)))
        # Long spans read better as a daily mean; short spans keep the hourly detail.
        span_days = (end - start).total_seconds() / 86400
        self.freq_combo.setCurrentIndex(2 if span_days > 45 else 1)

    def _station_id(self) -> str:
        return self.station_combo.currentData() or ""

    def _metric(self) -> str:
        return self.metric_combo.currentData() or METRICS[0]

    def _freq(self) -> str | None:
        return self.freq_combo.currentData()

    def _range(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        start = _to_timestamp(self.start_edit.dateTime())
        end = _to_timestamp(self.end_edit.dateTime())
        if end <= start:
            raise ValueError("结束时间必须晚于起始时间")
        return start, end

    # ------------------------------------------------------------- refresh
    def refresh_all(self) -> None:
        if not self.gateway.is_open:
            self.status.showMessage("尚未打开数据库")
            return
        try:
            station_id = self._station_id()
            start, end = self._range()
            metric = self._metric()
            freq = self._freq()
            window = self.window_spin.value()
            rolling = bool(self.rolling_check.currentData())
        except ValueError as exc:
            QMessageBox.warning(self, "参数有误", str(exc))
            return

        cutoff = (end - pd.Timedelta(days=window)).floor("h")
        start_aligned = start.floor("h")
        end_aligned = end.floor("h")

        def collect() -> dict:
            results: dict = {}
            errors: dict = {}
            try:
                results["trend"] = self.gateway.trend(station_id, start, end, metric, freq)
            except Exception as exc:  # noqa: BLE001
                errors["trend"] = str(exc)
            try:
                if cutoff <= start_aligned:
                    raise ValueError("时间范围太短，无法划分训练期与预测期")
                results["forecast"] = self.gateway.forecast(
                    station_id, metric, start_aligned, cutoff, end_aligned,
                    freq="h", rolling=rolling,
                )
            except Exception as exc:  # noqa: BLE001
                errors["forecast"] = str(exc)
            try:
                results["correlation"] = self.gateway.correlation(
                    station_id, start, end, freq,
                    self.x_combo.currentData(), self.y_combo.currentData(),
                )
            except Exception as exc:  # noqa: BLE001
                errors["correlation"] = str(exc)
            try:
                results["statistics"] = self.gateway.statistics(
                    station_id, start, end, freq or "h",
                )
            except Exception as exc:  # noqa: BLE001
                errors["statistics"] = str(exc)
            return {"results": results, "errors": errors,
                    "station_id": station_id, "start": start, "end": end}

        self._start_task(collect, self._apply_results, "分析中…")

    def refresh_correlation(self) -> None:
        if not self.gateway.is_open:
            return
        try:
            station_id = self._station_id()
            start, end = self._range()
            freq = self._freq()
            x_field = self.x_combo.currentData()
            y_field = self.y_combo.currentData()
        except ValueError as exc:
            QMessageBox.warning(self, "参数有误", str(exc))
            return
        if x_field == y_field:
            QMessageBox.information(self, "提示", "请选择两个不同的指标做相关分析")
            return
        self._start_task(
            lambda: self.gateway.correlation(station_id, start, end, freq, x_field, y_field),
            lambda data: self.correlation_chart.render(data),
            "计算相关系数…",
        )

    def _start_task(self, fn, on_done, message: str) -> None:
        if self._task is not None and self._task.isRunning():
            return
        self.run_button.setEnabled(False)
        self.status.showMessage(message)
        self._task = Task(fn, self)
        self._task.done.connect(on_done)
        self._task.failed.connect(self._on_failed)
        self._task.finished.connect(lambda: self.run_button.setEnabled(True))
        self._task.start()

    def _on_failed(self, message: str) -> None:
        self.status.showMessage("分析失败：" + message)
        QMessageBox.warning(self, "分析失败", message)

    def _apply_results(self, payload: dict) -> None:
        results = payload["results"]
        errors = payload["errors"]

        trend = results.get("trend")
        if trend:
            self.trend_chart.render(trend)
        else:
            self.trend_chart.draw_message("历史趋势无法生成：" + errors.get("trend", ""))

        forecast = results.get("forecast")
        if forecast:
            self.forecast_chart.render(forecast)
        else:
            self.forecast_chart.draw_message("预测无法生成：" + errors.get("forecast", ""))

        correlation = results.get("correlation")
        if correlation:
            self.correlation_chart.render(correlation)
        else:
            self.correlation_chart.draw_message("相关分析无法生成：" + errors.get("correlation", ""))

        statistics = results.get("statistics")
        if statistics:
            self._fill_statistics(statistics)
        else:
            self.summary_table.clear()
            self.aggregate_table.clear()

        parts = [f"{payload['station_id']}"]
        parts.append(f"{payload['start']:%Y-%m-%d %H:%M} → {payload['end']:%Y-%m-%d %H:%M}")
        if trend:
            parts.append(f"有效观测 {trend.observed} · 插补 {trend.imputed}")
        if errors:
            parts.append("部分分析失败：" + "；".join(f"{k}={v}" for k, v in errors.items()))
        self.status.showMessage("  |  ".join(parts))

    def _fill_statistics(self, data: StatisticsData) -> None:
        _fill_table(self.summary_table, data.summary_columns, data.summary_rows)
        aggregate = data.aggregate
        if aggregate is None or aggregate.empty:
            _fill_table(self.aggregate_table, ["时间"], [])
            return
        metric = self._metric()
        rows: list[list[str]] = []
        for stamp, row in aggregate.iterrows():
            values = row[metric]
            rows.append([
                stamp.strftime("%Y-%m-%d %H:%M"),
                f"{int(values['count'])}",
                f"{values['mean']:.2f}" if pd.notna(values["mean"]) else "—",
                f"{values['min']:.2f}" if pd.notna(values["min"]) else "—",
                f"{values['max']:.2f}" if pd.notna(values["max"]) else "—",
            ])
        _fill_table(self.aggregate_table,
                    ["时间", "观测数", "均值", "最小值", "最大值"], rows)
        self.aggregate_label.setText(f"分时段聚合 —— {METRIC_LABELS[metric]}")

    # -------------------------------------------------------------- export
    def _sync_export_state(self) -> None:
        self.export_png.setEnabled(self.tabs.currentIndex() != 3)
        self.export_csv.setEnabled(True)

    def _export_chart(self, path: str | None = None) -> None:
        chart = [self.trend_chart, self.forecast_chart, self.correlation_chart][
            min(self.tabs.currentIndex(), 2)]
        name = ["历史趋势", "预测对比", "相关性分析"][min(self.tabs.currentIndex(), 2)]
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "导出图表", f"{name}.png", "PNG 图片 (*.png)")
        if not path:
            return
        try:
            chart.export(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        self.status.showMessage(f"图表已导出：{path}")

    def _export_statistics(self, path: str | None = None) -> None:
        if not self.gateway.is_open:
            return
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "导出统计报表", "统计报表.csv", "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            station_id = self._station_id()
            start, end = self._range()
            data = self.gateway.statistics(station_id, start, end, self._freq() or "h")
            summary = pd.DataFrame(data.summary_rows, columns=data.summary_columns)
            target = Path(path)
            summary.to_csv(target, index=False, encoding="utf-8-sig")
            if data.aggregate is not None:
                aggregate = data.aggregate.copy()
                aggregate.columns = [f"{a}_{b}" for a, b in aggregate.columns]
                aggregate.to_csv(target.with_name(target.stem + "_分时段.csv"), encoding="utf-8-sig")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        self.status.showMessage(f"统计报表已导出：{path}")

    # ----------------------------------------------------------- lifecycle
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self._task is not None and self._task.isRunning():
            self._task.wait(3000)
        super().closeEvent(event)


def run(db_path: str | None = None) -> int:
    import sys

    from PySide6.QtWidgets import QApplication

    from common.theme import apply_matplotlib_theme, apply_theme

    apply_matplotlib_theme()
    app = QApplication(sys.argv)
    apply_theme(app)
    window = AnalysisWindow(db_path)
    window.show()
    return app.exec()
