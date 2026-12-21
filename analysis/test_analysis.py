import tempfile
import unittest
import sqlite3
import json
from types import SimpleNamespace
from pathlib import Path
import numpy as np
import pandas as pd
from .analysis_engine import SensorStore, UNITS, rolling_model
from .mqtt_ingest import configure_client


class DummyClient:
    def subscribe(self, topic, qos):
        self.subscription = (topic, qos)

    def reconnect_delay_set(self, **kwargs):
        pass

    def ack(self, mid, qos):
        self.acked = (mid, qos)

    def disconnect(self):
        self.disconnected = True


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SensorStore(Path(self.tmp.name) / 'test.db')

    def tearDown(self):
        self.tmp.cleanup()

    def message(self, station, stamp, field, value):
        return f'iot/env/{station}/{field}', {'station_id': station, 'timestamp': stamp,
            'location': {'name': '测试点', 'lat': 31.2, 'lng': 121.2},
            'metric': field, 'value': value, 'unit': UNITS[field]}

    def send(self, hour, **kwargs):
        stamp = (pd.Timestamp('2024-01-01', tz='UTC') + pd.Timedelta(hours=hour)).isoformat()
        for field, value in kwargs.items():
            self.store.ingest(*self.message('S01', stamp, field, value))

    def test_persistence_and_cleaning(self):
        self.send(2, temperature=24, humidity=60, pressure=1020)
        self.send(0, temperature=20, humidity=50, pressure=1000)
        self.send(1, temperature=None, humidity=55, pressure=1010)
        self.send(0, temperature=99, humidity=None)
        self.store.ingest(*self.message('S01', '2024-01-01T01:00:00Z', 'pressure', 1010))
        store = SensorStore(self.store.path)
        self.assertEqual(store.sensors(), ['S01'])
        self.assertEqual(len(store.query('S01')), 3)
        self.assertEqual(len(store.query('S01', '2024-01-01T01:00:00Z', '2024-01-01T02:00:00Z')), 1)
        self.assertTrue(pd.isna(store.query('S01')['temperature'].iloc[1]))
        self.assertEqual(store.clean('S01')['temperature'].tolist(), [20.0, 22.0, 24.0])
        self.assertEqual(store.statistics('S01')['summary'].loc['mean', 'temperature'], 22.0)
        self.assertEqual(len(store.statistics('S01', freq='D')['aggregate']), 1)
        corr = store.correlation('S01')
        self.assertAlmostEqual(corr['pearson'].loc['temperature','humidity'], 1)
        self.assertAlmostEqual(corr['regressions'][('temperature','humidity')]['slope'], 2.5)
        self.assertTrue(store.clean('missing').empty)

    def test_fractional_time_order(self):
        for t in ('2024-01-01T00:00:00.3Z', '2024-01-01T00:00:00Z', '2024-01-01T00:00:00.1Z'):
            self.store.ingest(*self.message('S01', t, 'temperature', 1))
        df = self.store.query('S01', '2024-01-01T00:00:00Z', '2024-01-01T00:00:00.2Z')
        self.assertEqual(len(df), 2)
        self.assertTrue(df.timestamp.is_monotonic_increasing)

    def test_missing_intervals_and_sensor_isolation(self):
        self.send(0, temperature=20, humidity=None)
        self.send(2, temperature=24, humidity=50)
        self.send(3, temperature='bad', humidity=55)
        self.store.ingest(*self.message('S02', '2024-01-01T01:00Z', 'temperature', 99))
        df = self.store.clean('S01', freq='h')
        self.assertEqual(df.temperature.iloc[1], 22)
        self.assertTrue(pd.isna(df.temperature.iloc[3]))
        self.assertTrue(pd.isna(df.humidity.iloc[0]))
        self.assertEqual(self.store.sensors(), ['S01', 'S02'])
        self.assertEqual(len(self.store.query('S01')), 3)
        with self.assertRaises(ValueError):
            self.store.clean(None)
        self.send(1, temperature=None)
        stat = self.store.statistics('S01')
        self.assertEqual(stat['observed_count']['temperature'], 2)
        self.assertEqual(stat['imputed_count']['temperature'], 1)

    def test_mqtt_callback_and_ack_after_write(self):
        c = configure_client(DummyClient(), self.store, 'iot/env/#', 2)
        c.on_connect(c, None, None, 0, None)
        self.assertEqual(c.subscription, ('iot/env/#', 2))
        topic, payload = self.message('S01', '2024-01-01T00:00:00', 'temperature', 21)
        msg = SimpleNamespace(topic=topic, payload=json.dumps(payload).encode(), qos=2, mid=7)
        c.on_message(c, None, msg)
        self.assertEqual(c.acked, (7,2))
        self.assertEqual(self.store.query('S01').temperature.iloc[0], 21)

    def test_malformed_mqtt_and_failed_write(self):
        c = configure_client(DummyClient(), self.store, 'sensor/#', 1)
        for payload in [b'not JSON', b'[]', b'{"sensor_id":"S01","timestamp":[],"temperature":1}',
                        b'{"sensor_id":{},"timestamp":"2024-01-01","temperature":1}']:
            msg = SimpleNamespace(topic='sensor/S01', payload=payload, qos=1, mid=2)
            with self.assertLogs(level='ERROR'):
                c.on_message(c, None, msg)
            self.assertEqual(c.acked, (2, 1))
        self.assertTrue(self.store.query().empty)

        class BrokenStore:
            def ingest(self, topic, payload):
                raise sqlite3.OperationalError('simulated disk failure')

        c = configure_client(DummyClient(), BrokenStore(), 'sensor/#', 1)
        with self.assertLogs(level='ERROR'):
            c.on_message(c, None, msg)
        self.assertTrue(c.disconnected)
        self.assertFalse(hasattr(c, 'acked'))

    def test_official_bundle_and_validation(self):
        topic, single = self.message('station_01', '2014-02-13T06:00:00', 'temperature', 2.0)
        self.store.ingest(topic, single)
        bundle = {'station_id': single['station_id'], 'location': single['location'],
                  'timestamp': single['timestamp'], 'values': {'temperature': None, 'humidity': 91, 'pressure': 990},
                  'units': UNITS}
        self.store.ingest('iot/env/station_01/bundle', bundle)
        self.store.ingest('iot/env/station_01/bundle', bundle)
        df = self.store.query('station_01')
        self.assertEqual(len(df), 1)
        self.assertEqual(df[['temperature','humidity','pressure']].iloc[0].tolist(), [2,91,990])
        self.assertEqual(self.store.stations().iloc[0]['station_id'], 'station_01')
        for bad_topic, payload in [(topic, {**single,'unit':'F'}), (topic, {**single,'station_id':'wrong'}),
                                   (topic, {**single,'metric':'humidity'}), (topic, {**single,'location':{}})]:
            with self.assertRaises(ValueError):
                self.store.ingest(bad_topic, payload)

    def test_forecast_and_no_test_leakage(self):
        for hour in range(24*10):
            if hour in (5, 20, 213):
                continue
            self.send(hour, temperature=20 + .03*hour + 2*np.sin(2*np.pi*hour/24))
        r = self.store.forecast('S01','temperature','2024-01-01','2024-01-09','2024-01-11')
        self.assertEqual(r['model'], 'trend+seasonal')
        self.assertEqual(r['metrics']['n_observed'], 47)
        self.assertGreater(r['metrics']['r2'], .99)
        self.assertLess(r['metrics']['rmse'], 1e-8)
        self.assertLess(r['metrics']['mae'], 1e-8)
        self.send(213, temperature=9999)
        r2 = self.store.forecast('S01','temperature','2024-01-01','2024-01-09','2024-01-11')
        np.testing.assert_array_equal(r['prediction'].predicted, r2['prediction'].predicted)
        self.assertNotEqual(r['metrics']['rmse'], r2['metrics']['rmse'])
        print('Synthetic holdout:', r['model'], r['metrics'])

    def test_daily_and_future_prediction_without_actual(self):
        for day in range(28):
            self.send(day * 24, humidity=60 + 2*np.sin(2*np.pi*day/7), pressure=1000+day)
        daily = self.store.forecast('S01', 'humidity', '2024-01-01', '2024-01-22', '2024-01-29', 'D')
        self.assertGreater(daily['metrics']['r2'], .99)
        self.assertEqual(daily['metrics']['n_observed'], 7)
        future = self.store.forecast('S01', 'pressure', '2024-01-01', '2024-01-29', '2024-02-01', 'D')
        self.assertEqual(future['metrics']['n_observed'], 0)
        self.assertIsNone(future['metrics']['rmse'])
        np.testing.assert_allclose(future['prediction'].predicted, [1028, 1029, 1030])

    def test_sparse_training_validation(self):
        for hour in range(8):
            self.send(hour, temperature=10 + hour)
        r = self.store.forecast('S01', 'temperature', '2024-01-01', '2024-01-05', '2024-01-06')
        self.assertTrue(r['prediction'].predicted.notna().all())

    def test_rolling_block_no_future_leakage(self):
        train_index = pd.date_range('2024-01-01', periods=240, freq='h')
        test_index = pd.date_range(train_index[-1] + pd.Timedelta(hours=1), periods=48, freq='h')
        train = pd.Series(20 + np.sin(np.arange(240) * 2 * np.pi / 24), index=train_index)
        actual = pd.Series(20 + np.sin(np.arange(240, 288) * 2 * np.pi / 24), index=test_index)
        altered = actual.copy()
        altered.iloc[:6] += 100
        pred = rolling_model(train, actual, 6, 'ar+seasonal')
        changed = rolling_model(train, altered, 6, 'ar+seasonal')
        np.testing.assert_allclose(pred[:6], changed[:6])
        self.assertFalse(np.allclose(pred[6:12], changed[6:12]))
        np.testing.assert_allclose(pred, actual, atol=1e-8)


if __name__ == '__main__':
    unittest.main()
