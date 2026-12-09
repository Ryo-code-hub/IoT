"""Reproducible, offline demonstration; only synthetic readings, never project data."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .analysis_engine import FIELDS, UNITS, SensorStore


def run_demo(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    db = output / 'demo.sqlite3'
    if db.exists():
        raise FileExistsError(f'{db} already exists; choose a new output directory')
    store = SensorStore(db)
    rng = np.random.default_rng(2026)
    messages = []
    expected_rows = 0
    for offset, sensor in enumerate(('S01', 'S02')):
        for hour in range(21 * 24):
            if hour % 47 == 3:  # Missing entire reading intervals.
                continue
            day = 2 * np.pi * hour / 24
            weather = np.sin(2 * np.pi * hour / (24 * 7))
            temp = 22 + offset + 4 * np.sin(day) + .004 * hour + .4 * weather + rng.normal(0, .35)
            humidity = 65 - 1.7 * (temp - 22) + rng.normal(0, 1.3)
            pressure = 1012 - .01 * hour + 2 * np.cos(day) + .5 * weather + rng.normal(0, .2)
            stamp = (pd.Timestamp('2024-01-01', tz='UTC') + pd.Timedelta(hours=hour)).isoformat()
            key = {'station_id': sensor, 'timestamp': stamp,
                   'location': {'name': f'模拟站点{offset + 1}', 'lat': 31.2 + offset / 10, 'lng': 121.2}}
            values = {'temperature': round(temp, 3) if hour % 19 else None,
                      'humidity': round(humidity, 3) if hour % 23 else 'bad',
                      'pressure': round(pressure, 3) if hour % 29 else None}
            if hour % 8 == 0:
                for field, value in values.items():
                    messages.append((f'iot/env/{sensor}/{field}', {**key, 'metric': field, 'value': value, 'unit': UNITS[field]}))
            else:
                messages.append((f'iot/env/{sensor}/bundle', {**key, 'values': values, 'units': UNITS}))
            expected_rows += 1
    messages.extend(messages[:30])  # Simulate repeated publication/retransmission.
    rng.shuffle(messages)
    for topic, payload in messages:
        store.ingest(topic, json.dumps(payload).encode('utf-8'))

    store = SensorStore(db)  # Read previously committed data, not the synthetic generator.
    raw = store.query()
    assert len(raw) == expected_rows and store.sensors() == ['S01', 'S02']
    raw.to_csv(output / 'raw.csv', index=False, encoding='utf-8-sig')
    summary = {'source': 'synthetic demo only', 'message_count': len(messages),
               'unique_rows': len(raw), 'sensors': store.sensors(), 'prediction_metrics': {}}
    for sensor in store.sensors():
        store.clean(sensor, freq='h').to_csv(output / f'{sensor}_clean_hourly.csv', encoding='utf-8-sig')
        stats = store.statistics(sensor)
        stats['summary'].to_csv(output / f'{sensor}_statistics.csv', encoding='utf-8-sig')
        for freq, name in [('h', 'hourly'), ('D', 'daily')]:
            agg = store.statistics(sensor, freq=freq)['aggregate']
            agg.columns = ['_'.join(col) for col in agg.columns]
            agg.to_csv(output / f'{sensor}_{name}_statistics.csv', encoding='utf-8-sig')
        corr = store.correlation(sensor, freq='h')
        corr['pearson'].to_csv(output / f'{sensor}_correlation.csv', encoding='utf-8-sig')
        pd.DataFrame([{'x': x, 'y': y, **v} for (x, y), v in corr['regressions'].items()]).to_csv(
            output / f'{sensor}_regressions.csv', index=False, encoding='utf-8-sig')
        summary['prediction_metrics'][sensor] = {}
        for field in FIELDS:
            result = store.forecast(sensor, field, '2024-01-01', '2024-01-15', '2024-01-22')
            for name in ('training', 'prediction'):
                result[name].to_csv(output / f'{sensor}_{field}_{name}.csv', encoding='utf-8-sig')
            assert len(result['prediction']) == 7 * 24 and result['metrics']['n_observed'] > 0
            summary['prediction_metrics'][sensor][field] = {
                'model': result['model'], **result['metrics'], 'validation_mae': result['validation_mae']}
        summary.setdefault('cleaning', {})[sensor] = {
            'observed': stats['observed_count'].to_dict(), 'imputed': stats['imputed_count'].to_dict()}
    (output / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False), encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default='demo_run')
    args = parser.parse_args()
    print(json.dumps(run_demo(args.out), indent=2, allow_nan=False))
