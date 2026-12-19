from uuid import uuid4
TOPIC_FILTER='iot/env/+/+'

def new_paho_client():
    import paho.mqtt.client as mqtt
    return mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                       clean_session=True,client_id=f'iot-sub-{uuid4().hex[:12]}',protocol=mqtt.MQTTv311)

def code(reason): return getattr(reason,'value',reason)

class Subscriber:
    def __init__(self,packet_sink,state_sink,client_factory=new_paho_client):
        self.packet_sink=packet_sink
        self.state_sink=state_sink
        self.client_factory=client_factory
        self._client=None
    def start(self,host='127.0.0.1',port=1883,qos=1):
        if not isinstance(host,str) or not host.strip(): raise ValueError('empty broker host')
        if type(port) is not int or not 1<=port<=65535 or type(qos) is not int or qos not in (0,1,2):
            raise ValueError('invalid port or QoS')
        self.stop()
        client=self.client_factory()
        self._client=client
        sub_mid=None
        def on_connect(cli,_userdata,_flags,reason,_props):
            nonlocal sub_mid
            if cli is not self._client: return
            if code(reason)!=0:
                self.state_sink('connection_rejected'); return
            self.state_sink('subscribing')
            result,mid=cli.subscribe(TOPIC_FILTER,qos=qos)
            sub_mid=mid if code(result)==0 else None
            if sub_mid is None: self.state_sink('subscription_failed')
        def on_subscribe(cli,_userdata,mid,reasons,_props):
            if cli is self._client and sub_mid is not None and mid==sub_mid:
                accepted=len(reasons)==1 and code(reasons[0]) in (0,1,2)
                self.state_sink('subscribed' if accepted else 'subscription_failed')
        def on_disconnect(cli,_userdata,_flags,_reason,_props):
            nonlocal sub_mid
            if cli is self._client:
                sub_mid=None
                self.state_sink('reconnecting')
        def on_connect_fail(cli,_userdata):
            if cli is self._client: self.state_sink('reconnecting')
        def on_message(cli,_userdata,msg):
            if cli is self._client: self.packet_sink(msg.topic,msg.payload)
        client.on_connect=on_connect
        client.on_subscribe=on_subscribe
        client.on_disconnect=on_disconnect
        client.on_connect_fail=on_connect_fail
        client.on_message=on_message
        try:
            self.state_sink('connecting')
            client.reconnect_delay_set(1,15)
            client.connect_async(host.strip(),port,keepalive=60)
            if code(client.loop_start())!=0: raise RuntimeError('could not start MQTT loop')
        except Exception:
            self.stop(); raise
    def stop(self):
        client,self._client=self._client,None
        if client is not None:
            try: client.disconnect()
            finally:
                try: client.loop_stop()
                finally: self.state_sink('offline')
