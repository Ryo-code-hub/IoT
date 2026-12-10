"""PySide6 main window for the IoT MQTT data publisher."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, QObject, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from common.protocol import (
    DEFAULT_BROKER_HOST,
    DEFAULT_BROKER_PORT,
    DEFAULT_STATIONS,
    METRIC_LABELS,
    METRICS,
    StationInfo,
    UNITS,
)
from publisher.data_loader import (
    DataRecord,
    DatasetSummary,
    filter_records_by_date,
    find_default_data_dir,
    load_sensor_dataset,
)
from publisher.mqtt_publisher import MqttPublisherEngine, PublishConfig

STATE_LABELS: dict[str, str] = {
    "idle": "待机",
    "running": "发送中",
    "paused": "已暂停",
    "stopped": "已停止",
    "finished": "已完成",
}

LIGHT_QSS = """
QMainWindow, QWidget#RootWidget {
    background-color: #f4f6f9;
    color: #1e293b;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QLabel {
    color: #1e293b;
    background-color: transparent;
}
QLabel#HeaderTitle {
    font-size: 18px;
    font-weight: 700;
    color: #0f172a;
}
QLabel#ConnBadge {
    padding: 4px 12px;
    border-radius: 12px;
    font-weight: 600;
    font-size: 12px;
}
QLabel#ConnBadge[connected="false"] {
    background-color: #e2e8f0;
    color: #475569;
}
QLabel#ConnBadge[connected="true"] {
    background-color: #dcfce7;
    color: #15803d;
    border: 1px solid #86efac;
}
QGroupBox {
    background-color: #ffffff;
    border: 1px solid #dbe2ea;
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 12px 10px 12px;
    font-weight: 600;
    color: #1e293b;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    background-color: #ffffff;
    color: #0f172a;
}
QLineEdit {
    background-color: #ffffff;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 3px 8px;
    min-height: 24px;
}
QLineEdit:focus {
    border-color: #2563eb;
}
QLineEdit:disabled {
    background-color: #f1f5f9;
    color: #64748b;
    border-color: #e2e8f0;
}
QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit {
    min-height: 26px;
    padding: 2px 6px;
}
QPushButton {
    background-color: #ffffff;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 5px 14px;
    font-weight: 600;
    min-height: 26px;
}
QPushButton:hover {
    background-color: #f8fafc;
    border-color: #94a3b8;
}
QPushButton:disabled {
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}
QPushButton#PrimaryBtn {
    background-color: #2563eb;
    color: #ffffff;
    border-color: #1d4ed8;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #dbeafe;
    color: #64748b;
    border-color: #bfdbfe;
}
QPushButton#DangerBtn {
    background-color: #dc2626;
    color: #ffffff;
    border-color: #b91c1c;
}
QPushButton#DangerBtn:hover {
    background-color: #b91c1c;
}
QPushButton#DangerBtn:disabled {
    background-color: #fee2e2;
    color: #9ca3af;
    border-color: #fecaca;
}
QProgressBar {
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    background-color: #f1f5f9;
    color: #0f172a;
    text-align: center;
    height: 22px;
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: #93c5fd;
    border-radius: 5px;
}
QPlainTextEdit#LogView {
    background-color: #0f172a;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px;
}
"""


class EngineSignals(QObject):
    """Qt signal bridge marshaling background engine callbacks onto the UI thread."""

    connection_changed = Signal(bool, str)
    progress_updated = Signal(int, int, int, str)
    state_changed = Signal(str)
    log_appended = Signal(str)


class PublisherMainWindow(QMainWindow):
    """Main PySide6 window for configuring and running MQTT sensor data replay."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Publisher")
        self.resize(1080, 800)

        self._records: list[DataRecord] = []
        self._filtered_records: list[DataRecord] = []
        self._summary: DatasetSummary | None = None

        self._signals = EngineSignals()
        self._engine = MqttPublisherEngine()
        self._bind_engine_signals()

        self._init_ui()
        self.setStyleSheet(LIGHT_QSS)
        self._load_initial_dataset()
        self._update_controls_state()

    def _bind_engine_signals(self) -> None:
        self._engine.on_connection_changed = self._signals.connection_changed.emit
        self._engine.on_progress = self._signals.progress_updated.emit
        self._engine.on_state_changed = self._signals.state_changed.emit
        self._engine.on_log = self._signals.log_appended.emit

        self._signals.connection_changed.connect(self._on_connection_changed)
        self._signals.progress_updated.connect(self._on_progress_updated)
        self._signals.state_changed.connect(self._on_state_changed)
        self._signals.log_appended.connect(self._append_log)

    def _init_ui(self) -> None:
        root = QWidget()
        root.setObjectName("RootWidget")
        self.setCentralWidget(root)

        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(16, 14, 16, 14)
        main_layout.setSpacing(10)

        # Header
        header_row = QHBoxLayout()
        title_lbl = QLabel("温度/湿度/气压数据 MQTT 发布端")
        title_lbl.setObjectName("HeaderTitle")
        header_row.addWidget(title_lbl, stretch=1, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.conn_badge = QLabel("未连接")
        self.conn_badge.setObjectName("ConnBadge")
        self.conn_badge.setProperty("connected", "false")
        header_row.addWidget(self.conn_badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        main_layout.addLayout(header_row)

        # Connection bar
        main_layout.addWidget(self._build_connection_group())

        # Middle split: left strategy/dataset, right playback + manual test
        mid_row = QHBoxLayout()
        mid_row.setSpacing(12)
        mid_row.addWidget(self._build_dataset_strategy_group(), stretch=6)

        right_col = QVBoxLayout()
        right_col.setSpacing(10)
        right_col.addWidget(self._build_playback_group(), stretch=1)
        right_col.addWidget(self._build_manual_group(), stretch=1)
        mid_row.addLayout(right_col, stretch=5)
        main_layout.addLayout(mid_row)

        # Log panel
        main_layout.addWidget(self._build_log_group(), stretch=1)

    def _build_connection_group(self) -> QGroupBox:
        group = QGroupBox("MQTT Broker 连接配置")
        row = QHBoxLayout(group)
        row.setSpacing(10)

        row.addWidget(QLabel("Broker IP:"))
        self.host_edit = QLineEdit(DEFAULT_BROKER_HOST)
        self.host_edit.setMinimumWidth(140)
        row.addWidget(self.host_edit, stretch=2)

        row.addWidget(QLabel("端口:"))
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(DEFAULT_BROKER_PORT)
        self.port_spin.setFixedWidth(85)
        row.addWidget(self.port_spin)

        row.addWidget(QLabel("Client ID:"))
        self.client_id_edit = QLineEdit("iot-publisher-01")
        self.client_id_edit.setMinimumWidth(140)
        row.addWidget(self.client_id_edit, stretch=2)

        row.addWidget(QLabel("QoS:"))
        self.qos_combo = QComboBox()
        self.qos_combo.addItem("QoS 0", 0)
        self.qos_combo.addItem("QoS 1", 1)
        self.qos_combo.addItem("QoS 2", 2)
        self.qos_combo.setCurrentIndex(1)
        row.addWidget(self.qos_combo)

        self.connect_btn = QPushButton("连接 Broker")
        self.connect_btn.setObjectName("PrimaryBtn")
        self.connect_btn.setMinimumWidth(115)
        self.connect_btn.clicked.connect(self._toggle_connection)
        row.addWidget(self.connect_btn)

        return group

    def _build_dataset_strategy_group(self) -> QGroupBox:
        group = QGroupBox("数据配置")
        form = QFormLayout(group)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Date range
        date_row = QHBoxLayout()
        self.start_date_edit = QDateEdit()
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_date_edit = QDateEdit()
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.filtered_count_lbl = QLabel("待发送: 0 条")
        self.filtered_count_lbl.setStyleSheet("color: #2563eb; font-weight: 600;")

        self.start_date_edit.dateChanged.connect(self._apply_date_filter)
        self.end_date_edit.dateChanged.connect(self._apply_date_filter)

        date_row.addWidget(self.start_date_edit)
        date_row.addWidget(QLabel("至"))
        date_row.addWidget(self.end_date_edit)
        date_row.addSpacing(10)
        date_row.addWidget(self.filtered_count_lbl)
        date_row.addStretch(1)
        form.addRow("时间范围:", date_row)

        # Stations
        station_col = QVBoxLayout()
        station_col.setSpacing(4)
        self.station_checks: dict[str, QCheckBox] = {}
        for idx, station in enumerate(DEFAULT_STATIONS):
            cb = QCheckBox(station.name)
            cb.setChecked(idx == 0)
            self.station_checks[station.station_id] = cb
            station_col.addWidget(cb)
        form.addRow("传感器位置:", station_col)

        # Metrics + bundle
        metric_col = QVBoxLayout()
        metric_row = QHBoxLayout()
        self.metric_checks: dict[str, QCheckBox] = {}
        for metric in METRICS:
            cb = QCheckBox(f"{METRIC_LABELS[metric]} ({UNITS[metric]})")
            cb.setChecked(True)
            self.metric_checks[metric] = cb
            metric_row.addWidget(cb)
        metric_row.addStretch(1)
        metric_col.addLayout(metric_row)

        self.bundle_check = QCheckBox("三合一对齐主题")
        self.bundle_check.setChecked(True)
        metric_col.addWidget(self.bundle_check)
        form.addRow("发布主题:", metric_col)

        # Missing value policy
        missing_row = QHBoxLayout()
        self.missing_skip_radio = QRadioButton("跳过空值")
        self.missing_null_radio = QRadioButton("发送 null")
        self.missing_skip_radio.setChecked(True)
        missing_row.addWidget(self.missing_skip_radio)
        missing_row.addWidget(self.missing_null_radio)
        missing_row.addStretch(1)
        form.addRow("缺失值策略:", missing_row)

        # Interval slider + spinbox
        speed_row = QHBoxLayout()
        self.interval_slider = QSlider(Qt.Orientation.Horizontal)
        self.interval_slider.setRange(10, 2000)
        self.interval_slider.setValue(200)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(10, 2000)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setValue(200)
        self.interval_spin.setFixedWidth(95)

        self.interval_slider.valueChanged.connect(self.interval_spin.setValue)
        self.interval_spin.valueChanged.connect(self.interval_slider.setValue)
        self.interval_spin.valueChanged.connect(self._engine.set_interval_ms)

        speed_row.addWidget(self.interval_slider, stretch=1)
        speed_row.addWidget(self.interval_spin)
        form.addRow("发送间隔:", speed_row)

        return group

    def _build_playback_group(self) -> QGroupBox:
        group = QGroupBox("批量发送")
        layout = QVBoxLayout(group)
        layout.setSpacing(10)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("开始发布")
        self.start_btn.setObjectName("PrimaryBtn")
        self.pause_btn = QPushButton("暂停")
        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("DangerBtn")
        self.reset_btn = QPushButton("重置")

        self.start_btn.clicked.connect(self._start_replay)
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.stop_btn.clicked.connect(self._stop_replay)
        self.reset_btn.clicked.connect(self._reset_progress)

        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.pause_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(self.reset_btn)
        layout.addLayout(btn_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        stats = QFormLayout()
        stats.setSpacing(6)
        self.state_lbl = QLabel("待机")
        self.record_progress_lbl = QLabel("0 / 0")
        self.sent_msg_lbl = QLabel("0 条")
        self.current_ts_lbl = QLabel("--")
        stats.addRow("运行状态:", self.state_lbl)
        stats.addRow("记录进度:", self.record_progress_lbl)
        stats.addRow("已发消息:", self.sent_msg_lbl)
        stats.addRow("当前时间戳:", self.current_ts_lbl)
        layout.addLayout(stats)

        return group

    def _build_manual_group(self) -> QGroupBox:
        group = QGroupBox("手动发送")
        form = QFormLayout(group)
        form.setSpacing(8)

        self.manual_station_combo = QComboBox()
        for station in DEFAULT_STATIONS:
            self.manual_station_combo.addItem(station.name, station)
        form.addRow("目标站点:", self.manual_station_combo)

        self.manual_metric_combo = QComboBox()
        for metric in METRICS:
            self.manual_metric_combo.addItem(
                f"{METRIC_LABELS[metric]} ({UNITS[metric]})", metric
            )
        form.addRow("指标类型:", self.manual_metric_combo)

        val_row = QHBoxLayout()
        self.manual_value_spin = QDoubleSpinBox()
        self.manual_value_spin.setRange(-100.0, 2000.0)
        self.manual_value_spin.setDecimals(2)
        self.manual_value_spin.setValue(38.50)
        self.manual_null_check = QCheckBox("发送 null")
        self.manual_null_check.toggled.connect(
            lambda checked: self.manual_value_spin.setEnabled(not checked)
        )
        val_row.addWidget(self.manual_value_spin, stretch=1)
        val_row.addWidget(self.manual_null_check)
        form.addRow("测试数值:", val_row)

        self.manual_send_btn = QPushButton("发送单条消息")
        self.manual_send_btn.setObjectName("PrimaryBtn")
        self.manual_send_btn.clicked.connect(self._send_manual_message)
        form.addRow("", self.manual_send_btn)

        return group

    def _build_log_group(self) -> QGroupBox:
        group = QGroupBox("日志")
        layout = QVBoxLayout(group)
        layout.setSpacing(6)

        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("最近最多保留 500 条发送日志"))
        top_bar.addStretch(1)
        clear_btn = QPushButton("清空日志")
        clear_btn.clicked.connect(self._clear_logs)
        top_bar.addWidget(clear_btn)
        layout.addLayout(top_bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(130)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setFont(QFont("Consolas", 10))
        layout.addWidget(self.log_view)

        return group

    def _load_initial_dataset(self) -> None:
        default_dir = find_default_data_dir()
        if default_dir is not None:
            self._load_dataset(default_dir)
            return

        err_msg = (
            "未找到内置数据集文件（temperature.txt / humidity.txt / pressure.txt）。\n"
            "请确认仓库 data/ 目录或打包内置资源完整无缺。"
        )
        self._append_log(f"[ERROR] {err_msg.replace(chr(10), ' ')}")
        QMessageBox.critical(self, "内置数据集缺失", err_msg)

    def _load_dataset(self, data_dir: Path) -> None:
        try:
            records, summary = load_sensor_dataset(data_dir)
        except Exception as exc:
            QMessageBox.critical(self, "加载内置数据集失败", str(exc))
            self._append_log(f"[ERROR] 加载内置数据集失败: {exc}")
            return

        self._records = records
        self._summary = summary

        min_date = QDate.fromString(summary.start_timestamp[:10], "yyyy-MM-dd")
        max_date = QDate.fromString(summary.end_timestamp[:10], "yyyy-MM-dd")

        self.start_date_edit.blockSignals(True)
        self.end_date_edit.blockSignals(True)
        self.start_date_edit.setDateRange(min_date, max_date)
        self.end_date_edit.setDateRange(min_date, max_date)
        self.start_date_edit.setDate(min_date)
        self.end_date_edit.setDate(max_date)
        self.start_date_edit.blockSignals(False)
        self.end_date_edit.blockSignals(False)

        self._apply_date_filter()
        self._append_log(
            f"[INFO] 内置数据集加载成功：{data_dir}（共 {summary.total_records} 条，已按时间正序重排）"
        )

    def _apply_date_filter(self) -> None:
        if not self._records:
            self._filtered_records = []
            self.filtered_count_lbl.setText("待发送: 0 条")
            return

        start_str = self.start_date_edit.date().toString("yyyy-MM-dd")
        end_str = self.end_date_edit.date().toString("yyyy-MM-dd")
        if start_str > end_str:
            self._filtered_records = []
            self.filtered_count_lbl.setText("待发送: 0 条（起始日期晚于结束日期）")
            return

        self._filtered_records = filter_records_by_date(
            self._records, start_str, end_str
        )
        self.filtered_count_lbl.setText(f"待发送: {len(self._filtered_records)} 条")
        self._reset_progress()

    def _toggle_connection(self) -> None:
        if self._engine.is_connected:
            self._engine.disconnect()
            return

        host = self.host_edit.text().strip()
        client_id = self.client_id_edit.text().strip() or "iot-publisher-01"
        if not host:
            QMessageBox.warning(self, "提示", "请输入 Broker IP 地址。")
            return

        self.connect_btn.setEnabled(False)
        self.connect_btn.setText("连接中...")
        ok = self._engine.connect(host, self.port_spin.value(), client_id)
        if not ok:
            self._on_connection_changed(False, "连接失败")

    def _selected_stations(self) -> tuple[StationInfo, ...]:
        return tuple(
            station
            for station in DEFAULT_STATIONS
            if self.station_checks[station.station_id].isChecked()
        )

    def _selected_metrics(self) -> tuple[str, ...]:
        return tuple(
            metric for metric in METRICS if self.metric_checks[metric].isChecked()
        )

    def _start_replay(self) -> None:
        if not self._engine.is_connected:
            QMessageBox.warning(self, "提示", "请先连接 MQTT Broker。")
            return
        if not self._filtered_records:
            QMessageBox.warning(self, "提示", "当前时间范围内没有可发布的数据。")
            return

        stations = self._selected_stations()
        if not stations:
            QMessageBox.warning(self, "提示", "请至少选择一个传感器位置。")
            return

        metrics = self._selected_metrics()
        publish_bundle = self.bundle_check.isChecked()
        if not metrics and not publish_bundle:
            QMessageBox.warning(self, "提示", "请至少勾选一个指标或启用 bundle 模式。")
            return

        config = PublishConfig(
            host=self.host_edit.text().strip(),
            port=self.port_spin.value(),
            client_id=self.client_id_edit.text().strip() or "iot-publisher-01",
            qos=int(self.qos_combo.currentData()),
            interval_ms=self.interval_spin.value(),
            metrics=metrics,
            publish_bundle=publish_bundle,
            missing_policy="send_null" if self.missing_null_radio.isChecked() else "skip",
            stations=stations,
        )

        self.progress_bar.setValue(0)
        self.record_progress_lbl.setText(f"0 / {len(self._filtered_records)}")
        self.sent_msg_lbl.setText("0 条")
        self.current_ts_lbl.setText("--")
        self._engine.start(self._filtered_records, config)

    def _toggle_pause(self) -> None:
        if self._engine.state == "running":
            self._engine.pause()
        elif self._engine.state == "paused":
            self._engine.resume()

    def _stop_replay(self) -> None:
        self._engine.stop(wait=False)

    def _reset_progress(self) -> None:
        total = len(self._filtered_records)
        self.progress_bar.setValue(0)
        self.record_progress_lbl.setText(f"0 / {total}")
        self.sent_msg_lbl.setText("0 条")
        self.current_ts_lbl.setText("--")
        if self._engine.state in ("stopped", "finished"):
            self.state_lbl.setText(STATE_LABELS["idle"])

    def _send_manual_message(self) -> None:
        if not self._engine.is_connected:
            QMessageBox.warning(self, "提示", "请先连接 MQTT Broker。")
            return

        station: StationInfo = self.manual_station_combo.currentData()
        metric: str = self.manual_metric_combo.currentData()
        qos = int(self.qos_combo.currentData())
        value = None if self.manual_null_check.isChecked() else round(self.manual_value_spin.value(), 2)
        self._engine.publish_manual(station, metric, value, qos=qos)

    def _clear_logs(self) -> None:
        self.log_view.clear()

    def _on_connection_changed(self, connected: bool, detail: str) -> None:
        self.conn_badge.setText(detail)
        self.conn_badge.setProperty("connected", "true" if connected else "false")
        self.conn_badge.style().unpolish(self.conn_badge)
        self.conn_badge.style().polish(self.conn_badge)

        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("断开连接" if connected else "连接 Broker")
        self._update_controls_state()

    def _on_progress_updated(
        self,
        current: int,
        total: int,
        sent_messages: int,
        timestamp: str,
    ) -> None:
        pct = int((current / total) * 100) if total > 0 else 0
        self.progress_bar.setValue(pct)
        self.record_progress_lbl.setText(f"{current} / {total}")
        self.sent_msg_lbl.setText(f"{sent_messages} 条")
        self.current_ts_lbl.setText(timestamp)

    def _on_state_changed(self, state: str) -> None:
        self.state_lbl.setText(STATE_LABELS.get(state, state))
        self._update_controls_state()

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _update_controls_state(self) -> None:
        connected = self._engine.is_connected
        state = self._engine.state
        active = state in ("running", "paused")

        self.host_edit.setEnabled(not connected)
        self.port_spin.setEnabled(not connected)
        self.client_id_edit.setEnabled(not connected)

        # Strategy and dataset controls lock during active replay
        strategy_enabled = not active
        self.start_date_edit.setEnabled(strategy_enabled)
        self.end_date_edit.setEnabled(strategy_enabled)
        for cb in self.station_checks.values():
            cb.setEnabled(strategy_enabled)
        for cb in self.metric_checks.values():
            cb.setEnabled(strategy_enabled)
        self.bundle_check.setEnabled(strategy_enabled)
        self.missing_skip_radio.setEnabled(strategy_enabled)
        self.missing_null_radio.setEnabled(strategy_enabled)
        self.qos_combo.setEnabled(strategy_enabled)

        self.start_btn.setEnabled(connected and not active and bool(self._records))
        self.pause_btn.setEnabled(connected and active)
        self.pause_btn.setText("继续" if state == "paused" else "暂停")
        self.stop_btn.setEnabled(active)
        self.reset_btn.setEnabled(not active)
        self.manual_send_btn.setEnabled(connected)

    def closeEvent(self, event) -> None:
        self._engine.disconnect()
        super().closeEvent(event)
