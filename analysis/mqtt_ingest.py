"""Separate analysis-side subscriber: messages go into SQLite before any analysis."""
import argparse
import logging
import sqlite3
from .analysis_engine import SensorStore


def configure_client(client, store, topic, qos):
    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe(topic, qos=qos)
        else:
            logging.error('Connection failed: %s', reason_code)

    def on_message(client, userdata, msg):
        try:
            store.ingest(msg.topic, msg.payload)
        except (ValueError, TypeError, OverflowError, UnicodeError):
            logging.exception('Invalid message on %s', msg.topic)
        except sqlite3.Error:
            # Do not acknowledge a database failure; broker can redeliver QoS 1 to a persistent session.
            logging.exception('Database write failed on %s', msg.topic)
            if msg.qos:
                client.disconnect()
            return
        if msg.qos:
            client.ack(msg.mid, msg.qos)

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client


def create_client(store, topic='iot/env/#', qos=1, client_id='lot-analysis-member3'):
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                         protocol=mqtt.MQTTv311, clean_session=False, manual_ack=True)
    return configure_client(client, store, topic, qos)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='localhost')
    p.add_argument('--port', type=int, default=1883)
    p.add_argument('--topic', default='iot/env/#')
    p.add_argument('--qos', choices=(0, 1, 2), type=int, default=1)
    p.add_argument('--db', default='sensor.sqlite3')
    p.add_argument('--client-id', default='lot-analysis-member3')
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    store = SensorStore(args.db)
    client = create_client(store, args.topic, args.qos, args.client_id)
    client.connect(args.host, args.port, keepalive=60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        client.disconnect()


if __name__ == '__main__':
    main()
