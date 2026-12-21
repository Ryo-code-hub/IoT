"""Opt-in integration test against a real local MQTT 3.1.1 broker."""
import argparse
import json
import tempfile
import threading
import uuid
from pathlib import Path

import pandas as pd
import paho.mqtt.client as mqtt

from .analysis_engine import SensorStore, UNITS
from .mqtt_ingest import create_client


def verify(host, port, qos, db):
    station = f'test_{uuid.uuid4().hex[:8]}'
    prefix = f'iot/env/{station}'
    store = SensorStore(db)
    subscribed, received, connected = (threading.Event() for _ in range(3))
    subscriber = create_client(store, f'{prefix}/#', qos, f'analysis-{station}')
    grants, delivered = [], []
    original_callback = subscriber.on_message

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        grants.extend(code.value for code in reason_codes)
        subscribed.set()

    base = {'station_id': station, 'location': {'name': 'MQTT test', 'lat': 31.2, 'lng': 121.2}}

    def one(hour, field, value):
        return f'{prefix}/{field}', {**base, 'timestamp': f'2014-02-13T{hour:02}:00:00',
                                      'metric': field, 'value': value, 'unit': UNITS[field]}

    messages = [one(2, 'temperature', 24), one(0, 'temperature', 20), one(1, 'temperature', None),
                (f'{prefix}/bundle', {**base, 'timestamp': '2014-02-13T01:00:00',
                 'values': {'temperature': None, 'humidity': 60, 'pressure': 1010}, 'units': UNITS}),
                one(0, 'temperature', 99), one(2, 'humidity', 61)]

    def on_message(client, userdata, msg):
        original_callback(client, userdata, msg)
        delivered.append(msg.qos)
        if len(delivered) >= len(messages):
            received.set()

    subscriber.on_subscribe = on_subscribe
    subscriber.on_message = on_message
    publisher = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'publisher-{station}', protocol=mqtt.MQTTv311)
    publisher.on_connect = lambda client, userdata, flags, reason, props: connected.set() if reason == 0 else None
    try:
        subscriber.connect(host, port, 30)
        subscriber.loop_start()
        assert subscribed.wait(10) and grants == [qos], f'Subscription failed: {grants}'
        publisher.connect(host, port, 30)
        publisher.loop_start()
        assert connected.wait(10), 'Publisher did not connect'
        for topic, payload in messages:
            info = publisher.publish(topic, json.dumps(payload, ensure_ascii=False).encode('utf-8'), qos=qos)
            info.wait_for_publish(timeout=10)
            assert info.is_published(), f'Publish timed out: {topic}'
        assert received.wait(10), f'Only {len(delivered)} of {len(messages)} messages received'
        assert delivered == [qos] * len(messages), delivered
        reopened = SensorStore(db)
        rows = reopened.query(station)
        assert len(rows) == 3 and rows.timestamp.is_monotonic_increasing
        assert rows.temperature.iloc[0] == 20 and pd.isna(rows.temperature.iloc[1])
        assert rows.humidity.iloc[1] == 60 and rows.pressure.iloc[1] == 1010
        assert reopened.clean(station).temperature.tolist() == [20, 22, 24]
        assert reopened.stations().query('station_id == @station').iloc[0]['name'] == 'MQTT test'
        print(f'[PASS] QoS {qos}: {len(delivered)} MQTT messages -> 3 stored rows; order, dedup, null, bundle, interpolation verified')
    finally:
        publisher.disconnect()
        publisher.loop_stop()
        subscriber.disconnect()
        subscriber.loop_stop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=1883)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for qos in (0, 1, 2):
            verify(args.host, args.port, qos, Path(tmp) / 'mqtt_test.sqlite3')
