"""Real-time subscriber. Run with python -m subscriber.app from the repository root."""
import csv
import sys
import tempfile
from collections import deque
from datetime import datetime, timezone

from PySide6.QtCore import Qt, QTimer, Signal, Slot, QSaveFile, QIODevice
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from common.protocol import DEFAULT_STATIONS, METRIC_LABELS, METRICS, UNITS
from .receiver import Dashboard, decode
from .transport import Subscriber, TOPIC_FILTER

STATES = dict(offline='未连接', connecting='正在连接', reconnecting='连接中断 · 自动重连中',
              connection_rejected='连接被拒绝', subscribed='已订阅', subscribing='等待订阅确认',
              subscription_failed='订阅操作失败，请重试', unsubscribing='正在退订', unsubscribed='已连接 · 已退订')
HEADERS = ['接收时间 UTC', '采样时间 UTC', '站点', '主题', '温度 ℃', '湿度 %RH', '气压 hPa', '状态']
COLORS = ['#D9480F', '#1C7ED6', '#2B8A3E']


class StationMap(QWidget):
    selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(340, 195)
        self.buttons = {}
        self.locations = {s.station_id: s for s in DEFAULT_STATIONS}
        self.refresh(None, set(), set())

    def refresh(self, active, seen, alarms):
        for key, loc in self.locations.items():
            if key not in self.buttons:
                button = self.buttons[key] = QPushButton(self)
                button.clicked.connect(lambda checked=False, k=key: self.selected.emit(k))
                button.show()
            button = self.buttons[key]
            color = '#C92A2A' if key in alarms else '#147247' if key in seen else '#66788A'
            button.setText('●  ' + loc.name)
            button.setToolTip(f'{key}  ·  {loc.lat:.5f}, {loc.lng:.5f}')
            border = '2px solid #1F6FEB' if key == active else '1px solid #D5DDE6'
            button.setStyleSheet(f'color:{color}; background:white; border:{border}; border-radius:12px; padding:5px;')
            button.adjustSize()
        self.place()

    def place(self):
        lats = [p.lat for p in self.locations.values()]
        lngs = [p.lng for p in self.locations.values()]
        for key, p in self.locations.items():
            b = self.buttons[key]
            x = (p.lng - min(lngs)) / (max(lngs) - min(lngs) or 1)
            y = (max(lats) - p.lat) / (max(lats) - min(lats) or 1)
            b.move(10 + int(x * max(0, self.width() - b.width() - 20)),
                   24 + int(y * max(0, self.height() - b.height() - 36)))

    def resizeEvent(self, event):
        self.place()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#EEF5F8'))
        painter.setPen(QPen(QColor('#DDE9ED')))
        for x in range(0, self.width(), 24):
            painter.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 24):
            painter.drawLine(0, y, self.width(), y)
        painter.setPen(QColor('#526B7B'))
        painter.drawText(10, 17, '↑ 北   ·   相对位置示意')


class Window(QMainWindow):
    packet = Signal(str, bytes)
    state = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle('环境监测  ·  MQTT 实时订阅端')
        self.resize(1150, 760)
        self.dashboard = Dashboard()
        self.pending = deque(maxlen=500)
        self.log = tempfile.TemporaryFile(mode='w+', encoding='utf-8-sig', newline='')
        self.writer = csv.writer(self.log)
        self.writer.writerow(HEADERS)
        self.total = 0
        self.client = Subscriber(self.packet.emit, self.state.emit)
        self.packet.connect(self.receive, Qt.QueuedConnection)
        self.state.connect(self.set_state, Qt.QueuedConnection)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)

        def row():
            line = QHBoxLayout()
            layout.addLayout(line)
            return line

        title = row()
        heading = QLabel('环境监测  /  实时订阅')
        heading.setStyleSheet('font-size:21px; font-weight:700;')
        title.addWidget(heading)
        title.addStretch()
        self.status = QLabel()
        title.addWidget(self.status)
        connection = row()
        self.host = QLineEdit('127.0.0.1')
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(1883)
        self.qos = QComboBox()
        self.qos.addItems(['0', '1', '2'])
        self.qos.setCurrentIndex(1)
        self.topic = QComboBox()
        self.topic.setEditable(True)
        self.topic.addItems([TOPIC_FILTER, 'iot/env/#', *[f'iot/env/+/{m}' for m in (*METRICS, 'bundle')],
                             *[f'iot/env/{s.station_id}/+' for s in DEFAULT_STATIONS]])
        self.topic.setMinimumWidth(210)
        for name, widget in [('Broker', self.host), ('端口', self.port), ('QoS', self.qos), ('主题', self.topic)]:
            connection.addWidget(QLabel(name))
            connection.addWidget(widget)
        self.connect_btn = QPushButton('连接并订阅')
        self.apply_btn = QPushButton('应用订阅')
        self.cancel_btn = QPushButton('退订')
        for btn, action in [(self.connect_btn, self.toggle), (self.apply_btn, self.subscribe),
                            (self.cancel_btn, lambda: self.subscribe(True))]:
            connection.addWidget(btn)
            btn.clicked.connect(action)
        self.current = QLabel('当前订阅  —')
        layout.addWidget(self.current)
        overview = row()
        area = QGroupBox('站点分布   ·   灰色待接收 / 绿色已接收 / 红色告警')
        area_layout = QVBoxLayout(area)
        self.map = StationMap()
        area_layout.addWidget(self.map)
        self.map.selected.connect(self.select)
        overview.addWidget(area, 4)
        panel = QGroupBox('站点最新值   ·   时间均为 UTC')
        details = QVBoxLayout(panel)
        picker = QHBoxLayout()
        self.station = QComboBox()
        self.station.addItems(list(self.map.locations))
        self.station.currentTextChanged.connect(self.select)
        picker.addWidget(self.station)
        self.location = QLabel()
        self.location.setTextFormat(Qt.PlainText)
        picker.addWidget(self.location, 1)
        details.addLayout(picker)
        cards = QHBoxLayout()
        details.addLayout(cards)
        self.values, self.times, self.limits = {}, {}, {}
        for metric, limit in zip(METRICS, (30, 90, 1030)):
            card = QGroupBox(METRIC_LABELS[metric])
            col = QVBoxLayout(card)
            value = self.values[metric] = QLabel('--')
            col.addWidget(value)
            stamp = self.times[metric] = QLabel('等待数据')
            stamp.setStyleSheet('color:#5C6B7A; font-size:12px')
            col.addWidget(stamp)
            spin = self.limits[metric] = QDoubleSpinBox()
            spin.setRange(-1000, 5000)
            spin.setDecimals(1)
            spin.setValue(limit)
            spin.setPrefix('上限  ')
            spin.setSuffix(' ' + UNITS[metric])
            spin.valueChanged.connect(self.refresh)
            col.addWidget(spin)
            cards.addWidget(card)
        self.alarm = QLabel()
        self.alarm.setTextFormat(Qt.PlainText)
        self.alarm.setWordWrap(True)
        details.addWidget(self.alarm)
        overview.addWidget(panel, 6)
        tools = row()
        self.counts = QLabel()
        tools.addWidget(self.counts)
        tools.addStretch()
        self.reset_btn = QPushButton('新一轮回放')
        self.reset_btn.clicked.connect(self.reset)
        tools.addWidget(self.reset_btn)
        self.export_btn = QPushButton('导出接收日志')
        self.export_btn.clicked.connect(self.export)
        tools.addWidget(self.export_btn)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        for i, width in enumerate((155, 155, 100, 230, 74, 86, 85, 120)):
            self.table.setColumnWidth(i, width)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(65)
        layout.addWidget(self.table, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.flush)
        self.timer.start(150)
        self.set_state('offline')
        self.refresh()

    @Slot()
    def toggle(self):
        if self.mode != 'offline':
            self.client.stop()
            self.set_state('offline')
            return
        try:
            self.request = (self.topic.currentText().strip(), self.qos.currentIndex())
            self.client.start(self.host.text(), self.port.value(), self.request[1], self.request[0])
            self.set_state('connecting')
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, '连接失败', str(exc))

    @Slot()
    def subscribe(self, cancel=False):
        try:
            topic = None if cancel else self.topic.currentText().strip()
            qos = self.qos.currentIndex()
            self.client.change(topic, qos)
            self.request = (topic, qos)
            self.apply_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
        except ValueError as exc:
            QMessageBox.warning(self, '订阅失败', str(exc))

    @Slot(str)
    def set_state(self, state):
        self.mode = state
        self.status.setText(STATES[state])
        self.status.setStyleSheet('color:#147247;font-weight:bold' if state == 'subscribed' else 'color:#84510A')
        self.connect_btn.setText('连接并订阅' if state == 'offline' else '断开连接')
        self.host.setEnabled(state == 'offline')
        self.port.setEnabled(state == 'offline')
        self.apply_btn.setEnabled(state in ('subscribed', 'unsubscribed', 'subscription_failed'))
        self.cancel_btn.setEnabled(state in ('subscribed', 'subscription_failed'))
        self.reset_btn.setEnabled(state in ('offline', 'unsubscribed'))
        if state == 'subscribed':
            self.current.setText(f'当前订阅  {self.request[0]}    ·    请求 QoS {self.request[1]}')
        else:
            self.current.setText('当前订阅  —    ·    保留上次接收的读数')

    def select(self, station):
        self.station.setCurrentText(station)
        self.refresh()

    def refresh(self):
        key = self.station.currentText()
        self.dashboard.select(key)
        loc = self.map.locations[key]
        self.location.setText(f'{loc.name}   {loc.lat:.4f}, {loc.lng:.4f}')
        stations = self.dashboard.stations
        alarms = {}
        for sid, data in stations.items():
            high = [METRIC_LABELS[m] for m, r in data.readings.items()
                    if r.value is not None and r.value > self.limits[m].value()]
            if high:
                alarms[sid] = '、'.join(high)
        for m, color in zip(METRICS, COLORS):
            reading = stations[key].readings.get(m) if key in stations else None
            high = reading and self.dashboard.above(m, self.limits[m].value())
            self.values[m].setText(self.dashboard.label(m) if reading else '--')
            shade = '#C92A2A' if high else color
            self.values[m].setStyleSheet(f'color:{shade}; font-size:23px; font-weight:700;')
            self.times[m].setText(reading.timestamp.strftime('%m-%d %H:%M:%S') if reading else '等待数据')
        self.alarm.setText('超限  ' + '   /   '.join(f'{k} {v}' for k, v in alarms.items()) if alarms else '暂无超限告警')
        self.alarm.setStyleSheet('color:#C92A2A;font-weight:bold' if alarms else 'color:#526B7B')
        self.map.refresh(key, set(stations), alarms)
        self.counts.setText(f'接收记录  {self.total} 条    ·    无效 {self.dashboard.invalid_frames} 条    ·    显示最近 500 条')

    @Slot(str, bytes)
    def receive(self, topic, payload):
        now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        try:
            frame = decode(topic, payload)
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            self.dashboard.invalid_frames += 1
            row = [now, '', '', topic, '', '', '', '无效消息']
        else:
            changed = self.dashboard.apply(frame)
            key = frame.station
            self.map.locations[key] = self.dashboard.stations[key].location
            if self.station.findText(key) < 0:
                self.station.addItem(key)
            if len(self.dashboard.stations) == 1 and changed and self.total == self.dashboard.invalid_frames:
                self.station.setCurrentText(key)
            values = dict(frame.readings)
            high = [METRIC_LABELS[m] for m,v in values.items() if v is not None and v > self.limits[m].value()]
            status = '旧帧或重复' if not changed else ('超限 ' + '、'.join(high) if high else '已接收')
            row = [now, frame.timestamp.strftime('%Y-%m-%d %H:%M:%S'), key, topic,
                   *['' if m not in values else '--' if values[m] is None else str(values[m]) for m in METRICS], status]
        self.total += 1
        self.pending.append(row)
        # Neutralize spreadsheet formulas in untrusted station IDs and topics.
        self.writer.writerow([("'" + v if i in (2, 3) and v.lstrip().startswith(('=', '+', '-', '@')) else v)
                              for i, v in enumerate(row)])

    def flush(self):
        if not self.pending:
            return
        self.table.setUpdatesEnabled(False)
        while self.pending:
            if self.table.rowCount() >= 500:
                self.table.removeRow(0)
            index = self.table.rowCount()
            self.table.insertRow(index)
            for col, value in enumerate(self.pending.popleft()):
                item = QTableWidgetItem(value)
                if col == 7 and value.startswith(('超限', '无效')):
                    item.setForeground(QColor('#C92A2A'))
                self.table.setItem(index, col, item)
        self.table.scrollToBottom()
        self.table.setUpdatesEnabled(True)
        self.refresh()

    def reset(self):
        if self.total and QMessageBox.question(self, '新一轮回放', '将清空本轮读数和未导出的日志，确认继续？') != QMessageBox.Yes:
            return
        self.dashboard = Dashboard()
        self.pending.clear()
        self.table.setRowCount(0)
        self.total = 0
        self.log.seek(0)
        self.log.truncate()
        self.writer.writerow(HEADERS)
        self.refresh()

    def save_log(self, path):
        target = QSaveFile(str(path))
        if not target.open(QIODevice.WriteOnly):
            raise OSError(target.errorString())
        self.log.seek(0)
        try:
            first = True
            while chunk := self.log.read(65536):
                data = chunk.encode('utf-8-sig' if first else 'utf-8')
                if target.write(data) != len(data):
                    raise OSError(target.errorString())
                first = False
            if not target.commit():
                raise OSError(target.errorString())
        finally:
            self.log.seek(0, 2)

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存本轮全部接收记录', '接收日志.csv', 'CSV (*.csv)')
        if path:
            try:
                self.save_log(path)
                self.statusBar().showMessage('日志已导出', 4000)
            except OSError as exc:
                QMessageBox.warning(self, '导出失败', str(exc))

    def closeEvent(self, event):
        self.client.stop()
        self.log.close()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    try:
        from common.theme import apply_theme
    except ModuleNotFoundError:
        app.setStyleSheet("""
            QWidget {font:10pt 'Microsoft YaHei UI';color:#1B2733}
            QMainWindow {background:#F4F6F9}
            QGroupBox {background:white;border:1px solid #D5DDE6;border-radius:8px;margin-top:12px;padding-top:14px}
            QGroupBox::title {subcontrol-origin:margin;left:10px;font-weight:bold}
            QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox,QPushButton {padding:5px;border:1px solid #CCD7E4;border-radius:5px;background:white}
            QPushButton:hover {background:#E7F0FF}
            QPushButton:disabled {color:#91A0AF;background:#EDF1F6}
            QTableWidget {background:white;alternate-background-color:#F4F8FC;gridline-color:#E6EBF1}
            QHeaderView::section {padding:5px;background:#E7EEF6;border:none}
        """)
    else:
        apply_theme(app)
    window = Window()
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
