"""Replay the course dataset through MQTT and verify stored records (not a production publisher)."""
import argparse
import json
import threading
import uuid
from pathlib import Path

import pandas as pd
import paho.mqtt.client as mqtt

from .analysis_engine import FIELDS, UNITS, SensorStore, number
from .mqtt_ingest import create_client


def replay(data_dir, db, host, port):
    expected = {}
    for field in FIELDS:
        with (Path(data_dir) / f'{field}.txt').open(encoding='utf-8-sig') as stream:
            for line in stream:
                if not line.strip():
                    continue
                for stamp, value in json.loads(line).items():
                    expected.setdefault(stamp, {})[field] = number(value)
    if not expected:
        raise ValueError('empty dataset')
    if Path(db).exists():
        raise FileExistsError('choose a new validation database')
    store = SensorStore(db)
    station = 'station_01'
    topic = f'iot/env/{station}/bundle'
    key = uuid.uuid4().hex[:10]
    subscriber = create_client(store, topic, 1, f'analysis-data-{key}')
    publisher = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'publisher-data-{key}', protocol=mqtt.MQTTv311)
    subscribed, connected = threading.Event(), threading.Event()
    condition = threading.Condition()
    received = 0
    original = subscriber.on_message

    def on_message(client, userdata, message):
        nonlocal received
        original(client, userdata, message)
        with condition:
            received += 1
            condition.notify_all()

    subscriber.on_message = on_message
    subscriber.on_subscribe = lambda c, u, mid, r, p: subscribed.set() if [x.value for x in r] == [1] else None
    publisher.on_connect = lambda c, u, f, r, p: connected.set() if r == 0 else None
    try:
        subscriber.connect(host, port, 30)
        subscriber.loop_start()
        if not subscribed.wait(10):
            raise TimeoutError('subscriber did not subscribe')
        publisher.connect(host, port, 30)
        publisher.loop_start()
        if not connected.wait(10):
            raise TimeoutError('publisher did not connect')
        for index, (stamp, values) in enumerate(expected.items(), 1):
            payload = {'station_id': station, 'timestamp': stamp,
                       'location': {'name': '课程数据模拟站点', 'lat': 31.2856, 'lng': 121.2149},
                       'values': {f: values.get(f) for f in FIELDS}, 'units': UNITS}
            info = publisher.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)
            if index % 64 == 0 or index == len(expected):
                info.wait_for_publish(timeout=15)
                if not info.is_published():
                    raise TimeoutError(f'publish did not finish at {index}')
                with condition:
                    if not condition.wait_for(lambda: received >= index, timeout=30):
                        raise TimeoutError(f'only {received}/{index} delivered')
                if index % 1024 == 0 or index == len(expected):
                    print(f'Received {received}/{len(expected)}', flush=True)
    finally:
        publisher.disconnect()
        publisher.loop_stop()
        subscriber.disconnect()
        subscriber.loop_stop()
    observed = SensorStore(db).query(station).set_index('timestamp')[list(FIELDS)]
    reference = pd.DataFrame.from_dict(expected, orient='index').reindex(columns=FIELDS)
    reference.index = pd.to_datetime(reference.index, utc=True)
    reference.index.name = 'timestamp'
    pd.testing.assert_frame_equal(observed, reference.sort_index().astype(float), check_freq=False)
    print(f'PASS: {received} MQTT messages, {len(observed)} SQLite rows, all fields match source.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--db', required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=1883)
    args = parser.parse_args()
    replay(args.data_dir, args.db, args.host, args.port)
