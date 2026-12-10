"""CLI tool for replaying sensor datasets to the MQTT broker."""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from common.protocol import (  # noqa: E402
    DEFAULT_BROKER_HOST,
    DEFAULT_BROKER_PORT,
    DEFAULT_STATIONS,
    METRICS,
    get_station,
)
from publisher.data_loader import (  # noqa: E402
    filter_records_by_date,
    find_default_data_dir,
    load_sensor_dataset,
)
from publisher.mqtt_publisher import MqttPublisherEngine, PublishConfig  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay IoT temperature/humidity/pressure data via MQTT."
    )
    parser.add_argument("--host", default=DEFAULT_BROKER_HOST, help="Broker IP/host")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_BROKER_PORT, help="Broker port"
    )
    parser.add_argument(
        "--client-id", default="iot-publisher-cli", help="MQTT client ID"
    )
    parser.add_argument("--data-dir", help="Path containing temperature/humidity/pressure.txt")
    parser.add_argument("--start-date", help="Inclusive start date (YYYY-MM-DD)")
    parser.add_argument("--end-date", help="Inclusive end date (YYYY-MM-DD)")
    parser.add_argument(
        "--station",
        nargs="+",
        default=["station_01"],
        help="Station IDs to publish (or 'all')",
    )
    parser.add_argument(
        "--metrics",
        nargs="+",
        choices=list(METRICS),
        default=list(METRICS),
        help="Metrics to publish individually",
    )
    parser.add_argument(
        "--bundle",
        action="store_true",
        help="Also publish aligned bundle messages to iot/env/{station_id}/bundle",
    )
    parser.add_argument(
        "--missing-policy",
        choices=("skip", "send_null"),
        default="skip",
        help="How to handle empty values in raw files",
    )
    parser.add_argument(
        "--qos", type=int, choices=(0, 1, 2), default=1, help="MQTT QoS level"
    )
    parser.add_argument(
        "--interval-ms",
        type=int,
        default=100,
        help="Delay in milliseconds between timestamps",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Optional max number of records to publish (0 = unlimited)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    data_dir = Path(args.data_dir) if args.data_dir else find_default_data_dir()
    if data_dir is None:
        print("[ERROR] 未找到默认数据目录，请通过 --data-dir 指定。", file=sys.stderr)
        return 1

    records, summary = load_sensor_dataset(data_dir)
    print(
        f"[INFO] 已加载 {summary.total_records} 条记录 "
        f"({summary.start_timestamp} ~ {summary.end_timestamp}), "
        f"缺失统计: {summary.missing_counts}"
    )

    records = filter_records_by_date(records, args.start_date, args.end_date)
    if args.limit > 0:
        records = records[: args.limit]
    if not records:
        print("[ERROR] 筛选后无数据可发送。", file=sys.stderr)
        return 1

    if "all" in args.station:
        stations = DEFAULT_STATIONS
    else:
        stations = tuple(get_station(sid) for sid in args.station)

    done_event = threading.Event()
    final_state = {"state": "idle"}

    engine = MqttPublisherEngine()
    engine.on_log = print

    def on_state(state: str) -> None:
        final_state["state"] = state
        if state in ("finished", "stopped"):
            done_event.set()

    engine.on_state_changed = on_state

    if not engine.connect(args.host, args.port, args.client_id):
        return 1

    try:
        config = PublishConfig(
            host=args.host,
            port=args.port,
            client_id=args.client_id,
            qos=args.qos,
            interval_ms=args.interval_ms,
            metrics=tuple(args.metrics),
            publish_bundle=args.bundle,
            missing_policy=args.missing_policy,
            stations=stations,
        )
        if not engine.start(records, config):
            return 1

        while not done_event.is_set():
            done_event.wait(timeout=0.5)

        return 0 if final_state["state"] == "finished" else 1
    except KeyboardInterrupt:
        print("\n[INFO] 收到中断信号，正在停止发布...")
        engine.stop(wait=True)
        return 130
    finally:
        engine.disconnect()


if __name__ == "__main__":
    sys.exit(main())
