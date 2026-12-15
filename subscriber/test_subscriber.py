import json
import unittest
from types import SimpleNamespace
from receiver import UNITS, Location, Dashboard, decode
from transport import Subscriber

def wire(station='station_01',metric='temperature',ts='2014-02-13T06:00:00',value=2.0,**overrides):
    msg={'station_id':station,'location':{'name':'嘉定校区安楼','lat':31.2856,'lng':121.2149},'timestamp':ts,'metric':metric,'value':value,'unit':UNITS.get(metric)}
    if metric=='bundle':
        for k in ('metric','value','unit'): msg.pop(k)
        msg.update(values={'temperature':2.0,'humidity':91.0,'pressure':990.0},units=UNITS)
    msg.update(overrides)
    return f'iot/env/{station}/{metric}',json.dumps(msg,ensure_ascii=False).encode('utf-8')

class ActualContractTests(unittest.TestCase):
    def setUp(self): self.d=Dashboard()
    def test_exact_publisher_example(self):
        f=decode(*wire())
        self.assertEqual((f.station,f.location,f.readings),('station_01',Location('嘉定校区安楼',31.2856,121.2149),(('temperature',2.0),)))
        self.assertTrue(self.d.accept(*wire()))
        self.assertEqual(self.d.label('temperature'),'2 ℃')
    def test_zero_vs_null(self):
        self.assertTrue(self.d.accept(*wire(value=0)))
        self.assertEqual(self.d.label('temperature'),'0 ℃')
        self.assertTrue(self.d.accept(*wire(ts='2014-02-13T06:00:01',value=None)))
        self.assertEqual(self.d.label('temperature'),'--')
        self.assertFalse(self.d.above('temperature',-1))
    def test_bundle_fills_other_metrics(self):
        self.assertTrue(self.d.accept(*wire()))
        self.assertTrue(self.d.accept(*wire(metric='bundle')))
        self.assertFalse(self.d.accept(*wire(metric='bundle')))
        self.assertEqual(self.d.label('humidity'),'91 RH')
        self.assertEqual(self.d.label('pressure'),'990 hPa')
    def test_old_bundle_no_rollback(self):
        self.d.accept(*wire(ts='2014-02-13T06:00:01',value=4))
        self.assertTrue(self.d.accept(*wire(metric='bundle')))
        self.assertEqual(self.d.label('temperature'),'4 ℃')
        self.assertEqual(self.d.label('humidity'),'91 RH')
        self.assertTrue(self.d.above('temperature',3))
    def test_naive_midnight_retains_clock_time(self):
        for metric in ('temperature', 'bundle'):
            with self.subTest(metric=metric):
                ts = '2014-02-15T00:00:00'
                f = decode(*wire(metric=metric, ts=ts))
                self.assertEqual(f.timestamp.isoformat(), '2014-02-15T00:00:00+00:00')
                self.assertEqual(f.timestamp, decode(*wire(metric=metric, ts=ts + 'Z')).timestamp)
                self.assertEqual(f.timestamp, decode(*wire(metric=metric, ts='2014-02-15T08:00:00+08:00')).timestamp)
    def test_offset_time_order(self):
        self.d.accept(*wire(ts='2014-02-13T06:00:01',value=4))
        self.assertFalse(self.d.accept(*wire(ts='2014-02-13T00:00:00+02:00',value=9)))
        self.assertTrue(self.d.accept(*wire(ts='2014-02-13T06:00:02Z',value=6)))
        self.assertEqual(self.d.label('temperature'),'6 ℃')
    def test_selection_stable(self):
        self.d.accept(*wire())
        self.d.accept(*wire(station='station_02',value=4))
        self.assertEqual(self.d.selected,'station_01')
        self.assertTrue(self.d.select('station_02'))
        self.assertFalse(self.d.select('unknown'))
        self.assertEqual(self.d.label('temperature'),'4 ℃')
    def test_older_metric_does_not_replace_location(self):
        self.d.accept(*wire())
        self.assertTrue(self.d.accept(*wire(metric='humidity',ts='2014-02-13T05:59:00',location={'name':'old','lat':30,'lng':120})))
        self.assertEqual(self.d.stations['station_01'].location.name,'嘉定校区安楼')
    def test_invalid_frames(self):
        cases=[wire(unit='C'),wire(station_id='other'),wire(value=True),wire(value=float('inf')),wire(location={'name':'x','lat':100,'lng':120}),wire(ts='2014-02-30T00:00:00'),(wire()[0],b'{no'),(wire()[0],b'\xff'),('iot/env/station_01',wire()[1]),wire(metric='bundle',values={'temperature':0}),(wire()[0],b'x'*65537)]
        for topic,msg in cases: self.assertFalse(self.d.accept(topic,msg))
        self.assertEqual(self.d.invalid_frames,len(cases))
        self.assertEqual(self.d.stations,{})
    def test_disconnect_keeps_last_values(self):
        self.d.accept(*wire(ts='2014-02-13T06:00:01',value=4.0))
        self.assertFalse(self.d.accept(*wire()))
        self.assertEqual(self.d.selected,'station_01')
        self.assertEqual(self.d.label('temperature'),'4 ℃')

class FakePaho:
    def __init__(self): self.calls=[]; self.mid=0; self.subscribe_rc=0
    def reconnect_delay_set(self,*args): self.calls.append(('backoff',args))
    def connect_async(self,host,port,keepalive): self.calls.append(('connect',host,port,keepalive))
    def loop_start(self): self.calls.append(('start',)); return 0
    def subscribe(self,topic,qos):
        self.calls.append(('subscribe',topic,qos)); self.mid+=1; return self.subscribe_rc,self.mid
    def unsubscribe(self,topic):
        self.calls.append(('unsubscribe',topic)); self.mid+=1; return 0,self.mid
    def disconnect(self): self.calls.append(('disconnect',))
    def loop_stop(self): self.calls.append(('stop',))
    def connack(self,rc=0): self.on_connect(self,None,None,SimpleNamespace(value=rc),None)
    def suback(self,rc=1): self.on_subscribe(self,None,self.mid,[SimpleNamespace(value=rc)],None)

class TransportTests(unittest.TestCase):
    def setUp(self):
        self.clients,self.states,self.messages=[],[],[]
        def make():
            c=FakePaho(); self.clients.append(c); return c
        self.sub=Subscriber(lambda *p:self.messages.append(p),self.states.append,make)
    def test_subscribe_ack_and_reconnect(self):
        self.sub.start(qos=2); c=self.clients[-1]
        self.assertIn(('connect','127.0.0.1',1883,60),c.calls)
        c.connack(); self.assertEqual(self.states[-1],'subscribing'); c.suback(2)
        self.assertEqual(self.states[-1],'subscribed')
        c.on_disconnect(c,None,None,None,None); self.assertEqual(self.states[-1],'reconnecting')
        c.connack(); c.suback(2); self.assertEqual(self.states[-1],'subscribed')
        self.assertEqual(c.calls.count(('subscribe','iot/env/+/+',2)),2)
    def test_suback_and_enqueue_failure(self):
        self.sub.start(); c=self.clients[-1]; c.connack(); c.suback(128)
        self.assertEqual(self.states[-1],'subscription_failed')
        c.subscribe_rc=4; c.connack(); self.assertEqual(self.states[-1],'subscription_failed')
    def test_rejected_connack(self):
        self.sub.start(); c=self.clients[-1]; c.connack(128)
        self.assertEqual(self.states[-1],'connection_rejected')
        self.assertFalse(any(a[0]=='subscribe' for a in c.calls))
    def test_stale_client_cannot_deliver(self):
        self.sub.start(); c=self.clients[-1]; self.sub.start(); nxt=self.clients[-1]
        m=SimpleNamespace(topic='station',payload=b'packet')
        c.on_message(c,None,m); c.connack()
        self.assertEqual(self.messages,[]); self.assertEqual(self.states[-1],'connecting')
        nxt.on_message(nxt,None,m); self.assertEqual(self.messages,[('station',b'packet')])
        self.sub.stop(); self.assertEqual(self.states[-1],'offline'); self.assertIn(('stop',),nxt.calls)
    def test_invalid_qos(self):
        with self.assertRaises(ValueError): self.sub.start(qos=3)
        self.assertEqual(self.clients,[])
    def test_change_filter_reconnect_and_unsubscribe(self):
        self.sub.start()
        c=self.clients[-1]
        c.connack()
        c.suback()
        self.sub.change('iot/env/+/temperature',2)
        self.assertEqual(c.calls[-1],('unsubscribe','iot/env/+/+'))
        c.on_unsubscribe(c,None,c.mid,[],None)
        self.assertEqual(c.calls[-1],('subscribe','iot/env/+/temperature',2))
        c.suback(2)
        c.on_disconnect(c,None,None,None,None)
        c.connack()
        self.assertEqual(c.calls[-1],('subscribe','iot/env/+/temperature',2))
        c.suback(2)
        self.sub.change(None)
        c.on_unsubscribe(c,None,c.mid,[],None)
        self.assertEqual(self.states[-1],'unsubscribed')
        count=len(c.calls)
        c.on_disconnect(c,None,None,None,None)
        c.connack()
        self.assertEqual(len(c.calls),count)
        self.assertEqual(self.states[-1],'unsubscribed')

    def test_invalid_filters_do_not_replace_client(self):
        self.sub.start()
        for bad in ('iot/env/#/temperature','iot/env/A+/+', 'iot/env//bundle','other/#','iot/env/a/b/c'):
            with self.assertRaises(ValueError):
                self.sub.start(topic=bad)
        self.assertEqual(len(self.clients),1)
