"""Background MQTT publishing engine using paho-mqtt."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import paho.mqtt.client as mqtt

from common.protocol import (
    DEFAULT_BROKER_HOST,
    DEFAULT_BROKER_PORT,
    DEFAULT_QOS,
    DEFAULT_STATIONS,
    METRICS,
    StationInfo,
    UNITS,
    build_bundle_payload,
    build_metric_payload,
    bundle_topic,
    metric_topic,
)
from publisher.data_loader import DataRecord, apply_station_offsets


@dataclass
class PublishConfig:
    """Configuration controlling an MQTT dataset replay session."""

    host: str = DEFAULT_BROKER_HOST
    port: int = DEFAULT_BROKER_PORT
    client_id: str = "iot-publisher-01"
    qos: int = DEFAULT_QOS
    interval_ms: int = 200
    metrics: tuple[str, ...] = METRICS
    publish_bundle: bool = False
    missing_policy: str = "skip"  # "skip" or "send_null"
    stations: tuple[StationInfo, ...] = (DEFAULT_STATIONS[0],)


class MqttPublisherEngine:
    """Thread-safe MQTT publisher supporting background replay and manual testing."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._client: mqtt.Client | None = None
        self._connected = False
        self._connect_event = threading.Event()
        self._connect_error: str | None = None

        self._worker_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._paused = False
        self._state = "idle"
        self._interval_ms = 200

        self.on_connection_changed: Callable[[bool, str], None] | None = None
        self.on_progress: Callable[[int, int, int, str], None] | None = None
        self.on_state_changed: Callable[[str], None] | None = None
        self.on_log: Callable[[str], None] | None = None

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def set_interval_ms(self, interval_ms: int) -> None:
        """Dynamically adjust delay between records while replaying."""
        with self._lock:
            self._interval_ms = max(0, int(interval_ms))

    def _emit_log(self, message: str) -> None:
        cb = self.on_log
        if cb:
            stamp = datetime.now().strftime("%H:%M:%S")
            cb(f"[{stamp}] {message}")

    def _emit_connection(self, connected: bool, detail: str) -> None:
        cb = self.on_connection_changed
        if cb:
            cb(connected, detail)

    def _emit_state(self, state: str) -> None:
        with self._lock:
            self._state = state
        cb = self.on_state_changed
        if cb:
            cb(state)

    def _emit_progress(
        self,
        current: int,
        total: int,
        sent_messages: int,
        timestamp: str,
    ) -> None:
        cb = self.on_progress
        if cb:
            cb(current, total, sent_messages, timestamp)

    def _create_client(self, client_id: str) -> mqtt.Client:
        if hasattr(mqtt, "CallbackAPIVersion"):
            return mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
            )
        return mqtt.Client(client_id=client_id)

    def connect(
        self,
        host: str,
        port: int,
        client_id: str,
        timeout: float = 5.0,
    ) -> bool:
        """Connect to the MQTT broker and start the paho network loop."""
        self.disconnect()

        client = self._create_client(client_id)
        self._connect_error = None
        self._connect_event.clear()

        def handle_connect(cli, userdata, flags, reason_code, properties=None):
            rc_val = getattr(reason_code, "value", reason_code)
            if rc_val == 0:
                with self._lock:
                    self._connected = True
                self._connect_event.set()
                self._emit_log(f"已连接 Broker: {host}:{port} (client_id={client_id})")
                self._emit_connection(True, f"已连接 {host}:{port}")
            else:
                self._connect_error = f"连接被拒绝，返回码: {reason_code}"
                with self._lock:
                    self._connected = False
                self._connect_event.set()
                self._emit_log(self._connect_error)
                self._emit_connection(False, self._connect_error)

        def handle_disconnect(
            cli,
            userdata,
            disconnect_flags=None,
            reason_code=None,
            properties=None,
        ):
            with self._lock:
                was_connected = self._connected
                self._connected = False
            if was_connected:
                self._emit_log(f"与 Broker 断开连接 (reason={reason_code})")
                self._emit_connection(False, "已断开连接")

        client.on_connect = handle_connect
        client.on_disconnect = handle_disconnect

        try:
            client.connect(host, int(port), keepalive=60)
        except Exception as exc:
            err = f"连接失败: {exc}"
            self._emit_log(err)
            self._emit_connection(False, err)
            return False

        with self._lock:
            self._client = client

        client.loop_start()
        if not self._connect_event.wait(timeout=timeout):
            err = f"连接 {host}:{port} 超时（{timeout:.0f}s）"
            self._emit_log(err)
            self._emit_connection(False, err)
            self.disconnect()
            return False

        if not self.is_connected:
            self.disconnect()
            return False

        return True

    def disconnect(self) -> None:
        """Stop any running replay and cleanly close the MQTT connection."""
        self.stop(wait=True)

        with self._lock:
            client = self._client
            was_connected = self._connected
            self._client = None
            self._connected = False

        if client is not None:
            try:
                if was_connected:
                    client.disconnect()
            except Exception:
                pass
            try:
                client.loop_stop()
            except Exception:
                pass

        if was_connected:
            self._emit_log("已主动断开 Broker 连接")
            self._emit_connection(False, "未连接")

    def start(self, records: list[DataRecord], config: PublishConfig) -> bool:
        """Start replaying records in a background daemon thread."""
        if not self.is_connected:
            self._emit_log("请先连接 MQTT Broker 再开始发送")
            return False
        if not records:
            self._emit_log("当前筛选条件下没有可发送的数据记录")
            return False
        if not config.stations:
            self._emit_log("请至少选择一个传感器站点")
            return False
        if not config.metrics and not config.publish_bundle:
            self._emit_log("请至少勾选一个发布指标或开启 bundle 模式")
            return False

        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive():
                self._emit_log("发布任务已在运行中")
                return False

            self._stop_event.clear()
            self._paused = False
            self._interval_ms = max(0, int(config.interval_ms))
            self._worker_thread = threading.Thread(
                target=self._replay_loop,
                args=(list(records), config),
                name="MqttReplayWorker",
                daemon=True,
            )
            self._worker_thread.start()

        return True

    def pause(self) -> None:
        with self._lock:
            if self._state == "running":
                self._paused = True
                self._emit_state("paused")
                self._emit_log("发布已暂停")

    def resume(self) -> None:
        with self._lock:
            if self._state == "paused":
                self._paused = False
                self._emit_state("running")
                self._emit_log("发布已继续")

    def stop(self, wait: bool = False) -> None:
        self._stop_event.set()
        with self._lock:
            self._paused = False
            worker = self._worker_thread
        if wait and worker and worker.is_alive() and threading.current_thread() != worker:
            worker.join(timeout=2.0)

    def _wait_if_paused(self) -> bool:
        """Block while paused; return False if stop was requested."""
        while not self._stop_event.is_set():
            with self._lock:
                paused = self._paused
            if not paused:
                return True
            time.sleep(0.05)
        return False

    def _sleep_responsive(self) -> bool:
        """Sleep for current interval_ms in small increments so stop/speed stay responsive."""
        elapsed = 0.0
        while not self._stop_event.is_set():
            if not self._wait_if_paused():
                return False
            with self._lock:
                target_sec = self._interval_ms / 1000.0
            if elapsed >= target_sec:
                return True
            step = min(0.05, target_sec - elapsed)
            time.sleep(step)
            elapsed += step
        return False

    def _publish_json(self, topic: str, payload: dict, qos: int) -> bool:
        with self._lock:
            client = self._client
            connected = self._connected
        if client is None or not connected:
            return False

        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        info = client.publish(topic, raw, qos=qos)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            self._emit_log(f"发布失败 ({topic}): rc={info.rc}")
            return False
        if qos > 0:
            try:
                info.wait_for_publish(timeout=3.0)
            except Exception as exc:
                self._emit_log(f"等待 PUBACK 超时 ({topic}): {exc}")
                return False
        return True

    def _replay_loop(self, records: list[DataRecord], config: PublishConfig) -> None:
        total = len(records)
        sent_messages = 0
        self._emit_state("running")
        self._emit_log(
            f"开始发布 {total} 条记录 | 站点={len(config.stations)} | "
            f"QoS={config.qos} | 缺失策略={config.missing_policy}"
        )

        stopped_early = False
        for idx, rec in enumerate(records, start=1):
            if not self._wait_if_paused() or not self.is_connected:
                stopped_early = True
                break

            for station in config.stations:
                if self._stop_event.is_set():
                    stopped_early = True
                    break

                adjusted = apply_station_offsets(rec, station)

                for metric in config.metrics:
                    val = adjusted[metric]
                    if val is None and config.missing_policy == "skip":
                        continue

                    topic = metric_topic(station.station_id, metric)
                    payload = build_metric_payload(station, rec.timestamp, metric, val)
                    if self._publish_json(topic, payload, config.qos):
                        sent_messages += 1
                        val_str = "null" if val is None else f"{val}{UNITS[metric]}"
                        self._emit_log(f"PUB {topic} | {rec.timestamp} | {val_str}")

                if config.publish_bundle:
                    has_missing = any(adjusted[m] is None for m in METRICS)
                    if has_missing and config.missing_policy == "skip":
                        self._emit_log(
                            f"SKIP bundle {station.station_id} | {rec.timestamp} | 含缺失值"
                        )
                    else:
                        b_topic = bundle_topic(station.station_id)
                        b_payload = build_bundle_payload(station, rec.timestamp, adjusted)
                        if self._publish_json(b_topic, b_payload, config.qos):
                            sent_messages += 1
                            self._emit_log(
                                f"PUB {b_topic} | {rec.timestamp} | "
                                f"T={adjusted['temperature']}, H={adjusted['humidity']}, P={adjusted['pressure']}"
                            )

            self._emit_progress(idx, total, sent_messages, rec.timestamp)

            if stopped_early:
                break
            if idx < total and not self._sleep_responsive():
                stopped_early = True
                break

        final_state = "stopped" if (stopped_early or self._stop_event.is_set()) else "finished"
        self._emit_state(final_state)
        self._emit_log(
            f"发布{'已停止' if final_state == 'stopped' else '已完成'}，累计发送 {sent_messages} 条 MQTT 消息"
        )

    def publish_manual(
        self,
        station: StationInfo,
        metric: str,
        value: float | None,
        timestamp: str | None = None,
        qos: int = DEFAULT_QOS,
    ) -> bool:
        """Publish a single manual/test reading (e.g. anomaly trigger during demo)."""
        if not self.is_connected:
            self._emit_log("手动发送失败：未连接 Broker")
            return False

        ts = timestamp or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        topic = metric_topic(station.station_id, metric)
        payload = build_metric_payload(station, ts, metric, value)
        ok = self._publish_json(topic, payload, qos)
        if ok:
            val_str = "null" if value is None else f"{value}{UNITS[metric]}"
            self._emit_log(f"[手动发送] {topic} | {ts} | {val_str}")
        return ok
