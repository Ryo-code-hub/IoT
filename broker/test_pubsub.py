"""MQTT Broker 连通性与协议契约自检脚本。"""

import argparse
import json
import sys
import threading
import time

import paho.mqtt.client as mqtt


TOPIC = "iot/env/station_01/temperature"
EXPECTED_PAYLOAD = {
    "station_id": "station_01",
    "location": {"name": "嘉定校区安楼", "lat": 31.2856, "lng": 121.2149},
    "timestamp": "2014-02-13T06:00:00",
    "metric": "temperature",
    "value": 2.0,
    "unit": "℃",
}


def run_test(host: str, port: int, timeout: float = 5.0) -> int:
    connected_event = threading.Event()
    subscribed_event = threading.Event()
    received_event = threading.Event()
    state = {"connect_rc": None, "received": None, "error": None}

    def on_connect(client, userdata, flags, reason_code, properties=None):
        rc_val = getattr(reason_code, "value", reason_code)
        state["connect_rc"] = rc_val
        if rc_val == 0:
            connected_event.set()
            client.subscribe(TOPIC, qos=1)
        else:
            state["error"] = f"Connect failed with code {reason_code}"
            connected_event.set()

    def on_subscribe(client, userdata, mid, reason_code_list, properties=None):
        subscribed_event.set()

    def on_message(client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            state["received"] = (msg.topic, data)
        except Exception as exc:
            state["error"] = f"Decode failed: {exc}"
        finally:
            received_event.set()

    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"iot-selftest-{int(time.time() * 1000)}",
        )
    else:
        client = mqtt.Client(client_id=f"iot-selftest-{int(time.time() * 1000)}")

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message

    try:
        client.connect(host, port, keepalive=30)
    except Exception as exc:
        print(f"[FAIL] Cannot connect to {host}:{port}: {exc}")
        return 1

    client.loop_start()
    try:
        if not connected_event.wait(timeout=timeout):
            print(f"[FAIL] Connect timeout to {host}:{port}")
            return 1
        if state["error"] or state["connect_rc"] != 0:
            print(f"[FAIL] {state['error']}")
            return 1
        if not subscribed_event.wait(timeout=timeout):
            print(f"[FAIL] Subscribe timeout on topic {TOPIC}")
            return 1

        payload_bytes = json.dumps(EXPECTED_PAYLOAD, ensure_ascii=False).encode("utf-8")
        pub_info = client.publish(TOPIC, payload_bytes, qos=1)
        pub_info.wait_for_publish(timeout=timeout)

        if not received_event.wait(timeout=timeout):
            print(f"[FAIL] Message receive timeout on {host}:{port}")
            return 1
        if state["error"]:
            print(f"[FAIL] {state['error']}")
            return 1

        topic, data = state["received"]
        required_keys = ("station_id", "metric", "value", "unit")
        if topic != TOPIC or any(data.get(k) != EXPECTED_PAYLOAD[k] for k in required_keys):
            print(f"[FAIL] Payload mismatch: got topic={topic}, data={data}")
            return 1

        print(
            f"[PASS] {host}:{port} pub/sub verified "
            f"(topic={topic}, station_id={data['station_id']}, "
            f"metric={data['metric']}, value={data['value']}, unit={data['unit']})"
        )
        return 0
    finally:
        client.loop_stop()
        client.disconnect()


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify MQTT Broker pub/sub connectivity.")
    parser.add_argument("--host", default="127.0.0.1", help="Broker host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=1883, help="Broker port (default: 1883)")
    args = parser.parse_args()
    return run_test(args.host, args.port)


if __name__ == "__main__":
    sys.exit(main())
