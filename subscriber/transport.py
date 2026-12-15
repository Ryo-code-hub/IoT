from threading import RLock
from uuid import uuid4

TOPIC_FILTER = 'iot/env/+/+'


def validate_filter(topic):
    parts = topic.split('/')
    if (parts[:2] != ['iot', 'env'] or len(parts) not in (3, 4)
            or (len(parts) == 3 and parts[-1] != '#')
            or any(not p or '\x00' in p or ('+' in p and p != '+')
                   or ('#' in p and (p != '#' or i != len(parts)-1))
                   for i, p in enumerate(parts))
            or len(topic.encode()) > 65535):
        raise ValueError('请输入有效主题，例如 iot/env/# 或 iot/env/+/temperature')


def new_paho_client():
    import paho.mqtt.client as mqtt
    return mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                       clean_session=True, client_id=f'iot-sub-{uuid4().hex[:12]}', protocol=mqtt.MQTTv311)


def code(reason):
    return getattr(reason, 'value', reason)


class Subscriber:
    def __init__(self, packet_sink, state_sink, client_factory=new_paho_client):
        self.packet_sink = packet_sink
        self.state_sink = state_sink
        self.client_factory = client_factory
        self._client = None
        self._lock = RLock()
        self._connected = False
        self._pending = None
        self._active = None

    def change(self, topic, qos=1):
        """Replace the active subscription, or unsubscribe with None."""
        if topic is not None:
            validate_filter(topic)
        if type(qos) is not int or qos not in (0, 1, 2):
            raise ValueError('无效的 QoS')
        with self._lock:
            if not self._connected or self._pending:
                raise ValueError('请等待连接或订阅确认')
            self._wanted = (topic, qos) if topic else None
            self._sync()

    def _sync(self):
        if self._active and self._active != self._wanted:
            action = 'unsubscribing'
            result, mid = self._client.unsubscribe(self._active[0])
        elif self._wanted:
            action = 'subscribing'
            result, mid = self._client.subscribe(self._wanted[0], qos=self._wanted[1])
        else:
            self.state_sink('unsubscribed')
            return
        if code(result) != 0:
            self.state_sink('subscription_failed')
            return
        self._pending = (action, mid)
        self.state_sink(action)

    def start(self, host='127.0.0.1', port=1883, qos=1, topic=TOPIC_FILTER):
        if not isinstance(host, str) or not host.strip():
            raise ValueError('请输入 Broker 地址')
        if type(port) is not int or not 1 <= port <= 65535 or type(qos) is not int or qos not in (0, 1, 2):
            raise ValueError('invalid port or QoS')
        validate_filter(topic)
        self.stop()
        client = self.client_factory()
        self._client = client
        self._wanted = (topic, qos)

        def on_connect(cli, _userdata, _flags, reason, _props):
            with self._lock:
                if cli is not self._client:
                    return
                if code(reason) != 0:
                    self.state_sink('connection_rejected')
                    return
                self._connected = True
                self._sync()

        def on_subscribe(cli, _userdata, mid, reasons, _props):
            with self._lock:
                if cli is self._client and self._pending == ('subscribing', mid):
                    self._pending = None
                    if len(reasons) == 1 and code(reasons[0]) in (0, 1, 2):
                        self._active = self._wanted
                        self.state_sink('subscribed')
                    else:
                        self.state_sink('subscription_failed')

        def on_unsubscribe(cli, _userdata, mid, reasons, _props):
            with self._lock:
                if cli is self._client and self._pending == ('unsubscribing', mid):
                    self._pending = self._active = None
                    self._sync()

        def on_disconnect(cli, _userdata, _flags, _reason, _props):
            with self._lock:
                if cli is self._client:
                    self._connected = False
                    self._pending = self._active = None
                    self.state_sink('reconnecting')

        def on_connect_fail(cli, _userdata):
            if cli is self._client:
                self.state_sink('reconnecting')

        def on_message(cli, _userdata, msg):
            if cli is self._client:
                self.packet_sink(msg.topic, msg.payload)

        client.on_connect = on_connect
        client.on_subscribe = on_subscribe
        client.on_unsubscribe = on_unsubscribe
        client.on_disconnect = on_disconnect
        client.on_connect_fail = on_connect_fail
        client.on_message = on_message
        try:
            self.state_sink('connecting')
            client.reconnect_delay_set(1, 15)
            client.connect_async(host.strip(), port, keepalive=60)
            if code(client.loop_start()) != 0:
                raise RuntimeError('could not start MQTT loop')
        except Exception:
            self.stop()
            raise

    def stop(self):
        with self._lock:
            client, self._client = self._client, None
            self._connected = False
            self._pending = self._active = None
        if client is not None:
            try:
                client.disconnect()
            finally:
                try:
                    client.loop_stop()
                finally:
                    self.state_sink('offline')
