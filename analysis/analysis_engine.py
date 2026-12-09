"""Member 3: persistent sensor storage, statistics, correlation and prediction."""
import json
import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

FIELDS = ('temperature', 'humidity', 'pressure')
UNITS = {'temperature': '℃', 'humidity': 'RH', 'pressure': 'hPa'}


def timestamp(value):
    if value is None or isinstance(value, (bool, list, dict)):
        raise ValueError('invalid timestamp')
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        t = pd.to_datetime(value, unit='ms' if abs(value) >= 1e11 else 's', utc=True)
    else:
        t = pd.to_datetime(value, utc=True)
    if pd.isna(t):
        raise ValueError('missing timestamp')
    return t.isoformat(timespec='nanoseconds')


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError, OverflowError):
        return None


class SensorStore:
    def __init__(self, path='sensor.sqlite3'):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS readings (
                sensor_id TEXT NOT NULL, timestamp TEXT NOT NULL, temperature REAL,
                humidity REAL, pressure REAL, PRIMARY KEY(sensor_id, timestamp))''')
            db.execute('CREATE INDEX IF NOT EXISTS readings_timestamp ON readings(timestamp)')
            db.execute('''CREATE TABLE IF NOT EXISTS stations (
                station_id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL)''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def ingest(self, topic, payload):
        """Validate and persist the team's official iot/env MQTT payload."""
        data = json.loads(payload) if isinstance(payload, (str, bytes)) else payload
        if not isinstance(data, dict):
            raise ValueError('MQTT payload must be a JSON object')
        parts = topic.split('/')
        station = data.get('station_id')
        if (len(parts) != 4 or parts[:2] != ['iot', 'env'] or not isinstance(station, str)
                or not station.strip() or station != parts[2]):
            raise ValueError('station_id does not match MQTT topic')
        param = parts[3]
        ts = timestamp(data.get('timestamp'))
        location = data.get('location')
        if not isinstance(location, dict) or not isinstance(location.get('name'), str):
            raise ValueError('missing station location')
        lat, lng = number(location.get('lat')), number(location.get('lng'))
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError('invalid station coordinates')
        if param == 'bundle':
            payload, units = data.get('values'), data.get('units')
            if not isinstance(payload, dict) or not isinstance(units, dict) or any(
                    f not in payload or units.get(f) != UNITS[f] for f in FIELDS):
                raise ValueError('invalid bundle values or units')
            values = {f: number(payload[f]) for f in FIELDS}
        elif param in FIELDS and data.get('metric') == param and data.get('unit') == UNITS[param] and 'value' in data:
            values = {param: number(data['value'])}
        else:
            raise ValueError('metric or unit does not match MQTT topic')
        # Merge parameter-wise retransmissions; never replace a valid reading with a missing value.
        with self.connect() as db:
            db.execute('''INSERT INTO stations VALUES (?, ?, ?, ?) ON CONFLICT(station_id)
                DO UPDATE SET name=excluded.name, lat=excluded.lat, lng=excluded.lng''',
                (station, location['name'], lat, lng))
            db.execute('''INSERT INTO readings VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(sensor_id, timestamp) DO UPDATE SET
                temperature=COALESCE(readings.temperature, excluded.temperature),
                humidity=COALESCE(readings.humidity, excluded.humidity),
                pressure=COALESCE(readings.pressure, excluded.pressure)''',
                (station, ts, *(values.get(f) for f in FIELDS)))

    def sensors(self):
        with self.connect() as db:
            return [row[0] for row in db.execute('SELECT DISTINCT sensor_id FROM readings ORDER BY sensor_id')]

    def stations(self):
        """Station IDs and location metadata for the analysis GUI."""
        with self.connect() as db:
            return pd.read_sql_query('SELECT * FROM stations ORDER BY station_id', db)

    def query(self, sensor_id=None, start=None, end=None):
        """Query stored records, UTC interval [start, end), sorted by sensor and time."""
        conditions, args = [], []
        for col, op, value in [('sensor_id', '=', sensor_id), ('timestamp', '>=', start), ('timestamp', '<', end)]:
            if value is not None:
                conditions.append(f'{col} {op} ?')
                args.append(str(value) if col == 'sensor_id' else timestamp(value))
        sql = 'SELECT * FROM readings' + (' WHERE ' + ' AND '.join(conditions) if conditions else '')
        with self.connect() as db:
            df = pd.read_sql_query(sql + ' ORDER BY sensor_id, timestamp', db, params=args)
        df['timestamp'] = pd.to_datetime(df['timestamp'], utc=True, format='ISO8601')
        return df

    def _observations(self, sensor_id, start, end):
        if sensor_id is None:
            raise ValueError('analysis requires a single sensor ID')
        return self.query(sensor_id, start, end).set_index('timestamp')[list(FIELDS)].astype(float)

    def clean(self, sensor_id, start=None, end=None, freq=None):
        """Interpolate interior gaps; optionally align each parameter to regular hourly/daily means."""
        df = self._observations(sensor_id, start, end)
        if freq is not None:
            if freq not in ('h', 'D'):
                raise ValueError('frequency must be h (hourly) or D (daily)')
            df = df.resample(freq).mean()
        return df.interpolate(method='time', limit_area='inside')

    def statistics(self, sensor_id, start=None, end=None, freq='h'):
        if freq not in ('h', 'D'):
            raise ValueError('frequency must be h (hourly) or D (daily)')
        raw = self._observations(sensor_id, start, end)
        df = raw.interpolate(method='time', limit_area='inside')
        observed = raw.count()
        return {'summary': df.agg(['count', 'mean', 'min', 'max', 'std']),
                'aggregate': df.resample(freq).agg(['count', 'mean', 'min', 'max']),
                'observed_count': observed, 'imputed_count': df.count() - observed}

    def correlation(self, sensor_id, start=None, end=None, freq=None):
        df = self.clean(sensor_id, start, end, freq)
        regressions = {}
        for x in FIELDS:
            for y in FIELDS:
                if x == y:
                    continue
                pair = df[[x, y]].dropna()
                if len(pair) < 2 or pair[x].nunique() < 2:
                    continue
                slope, intercept = np.polyfit(pair[x], pair[y], 1)
                metrics = evaluate(pair[y], slope * pair[x] + intercept)
                regressions[(x, y)] = {'slope': float(slope), 'intercept': float(intercept),
                                       'n': len(pair), **metrics}
        return {'pearson': df.corr(), 'regressions': regressions, 'points': df}

    def forecast(self, sensor_id, field, train_start, train_end, test_end, freq='h'):
        """Train strictly before train_end, forecast [train_end,test_end)."""
        if sensor_id is None or field not in FIELDS or freq not in ('h', 'D'):
            raise ValueError('invalid field or frequency')
        start, cutoff, end = (pd.Timestamp(timestamp(t)) for t in (train_start, train_end, test_end))
        if not start < cutoff < end or any(t != t.floor(freq) for t in (start, cutoff, end)):
            raise ValueError('interval boundaries must be aligned to frequency and ordered')
        train_index = pd.date_range(start, cutoff, freq=freq, inclusive='left')
        test_index = pd.date_range(cutoff, end, freq=freq, inclusive='left')
        raw = self.query(sensor_id, start, end).set_index('timestamp')[field].astype(float)
        train = raw[raw.index < cutoff].resample(freq).mean().reindex(train_index)
        actual = raw[raw.index >= cutoff].resample(freq).mean().reindex(test_index)
        if train.notna().sum() < 8:
            raise ValueError('at least eight observed training intervals are required')
        seasonal_period = 24 if freq == 'h' else 7
        # Hold back the last part of training for automatic model selection; no test data is used.
        observed_positions = np.flatnonzero(train.notna().to_numpy())
        cut = observed_positions[max(4, len(observed_positions) * 4 // 5)]
        models = ('persistence', 'linear', 'quadratic', 'seasonal_naive', 'seasonal', 'trend+seasonal')
        validation = {}
        for model in models:
            try:
                _, pred = fit_model(train.iloc[:cut], train.index[cut:], model, seasonal_period)
                validation[model] = evaluate(train.iloc[cut:], pred)['mae']
            except ValueError:
                continue
        eligible = {m: v for m, v in validation.items() if v is not None and math.isfinite(v)}
        if not eligible:
            raise ValueError('not enough observed validation records for model selection')
        model = min(eligible, key=eligible.get)
        fitted, predicted = fit_model(train, test_index, model, seasonal_period)
        return {'model': model, 'validation_mae': eligible, 'metrics': evaluate(actual, predicted),
                'training': pd.DataFrame({'actual': train, 'fitted': fitted}),
                'prediction': pd.DataFrame({'actual': actual, 'predicted': predicted})}

    def forecast_rolling(self, sensor_id, field, train_start, train_end, test_end, horizon=1):
        """Hourly rolling forecasts; each block only sees observations before its origin."""
        if sensor_id is None or field not in FIELDS or not isinstance(horizon, int) or horizon < 1:
            raise ValueError('invalid station, field or horizon')
        start, cutoff, end = (pd.Timestamp(timestamp(t)) for t in (train_start, train_end, test_end))
        if not start < cutoff < end or any(t != t.floor('h') for t in (start, cutoff, end)):
            raise ValueError('interval boundaries must align to hours and be ordered')
        index = pd.date_range(start, end, freq='h', inclusive='left')
        series = self._observations(sensor_id, start, end)[field].resample('h').mean().reindex(index)
        train = series.loc[series.index < cutoff]
        actual = series.loc[series.index >= cutoff]
        split = int(len(train) * .8)
        if len(train) < 72 or not train.iloc[:split].notna().any() or not train.iloc[split:].notna().any():
            raise ValueError('rolling forecasts need at least 72 training hours and validation observations')
        models = ('persistence', 'seasonal_naive', 'ar', 'ar+seasonal')
        validation = {}
        for model in models:
            try:
                pred = rolling_model(train.iloc[:split], train.iloc[split:], horizon, model)
                mae = evaluate(train.iloc[split:], pred)['mae']
                if mae is not None and np.isfinite(pred).all():
                    validation[model] = mae
            except ValueError:
                continue
        if not validation:
            raise ValueError('no valid rolling model')
        model = min(validation, key=validation.get)
        predicted = rolling_model(train, actual, horizon, model)
        if not np.isfinite(predicted).all():
            raise ValueError('selected model could not produce finite predictions')
        return {'model': model, 'horizon': horizon, 'validation_mae': validation,
                'metrics': evaluate(actual, predicted),
                'prediction': pd.DataFrame({'actual': actual, 'predicted': predicted})}


def evaluate(actual, predicted):
    a, p = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    mask = np.isfinite(a) & np.isfinite(p)
    a, p = a[mask], p[mask]
    if not len(a):
        return {'r2': None, 'rmse': None, 'mae': None, 'n_observed': 0}
    residual = a - p
    sst = np.sum((a - a.mean()) ** 2)
    return {'r2': float(1 - np.sum(residual ** 2) / sst) if sst > 0 and len(a) > 1 else None,
            'rmse': float(np.sqrt(np.mean(residual ** 2))), 'mae': float(np.mean(np.abs(residual))),
            'n_observed': len(a)}


def rolling_model(train, actual, horizon, model):
    lags = (1, 2, 3, 6, 12, 24, 48)
    history = train.ffill().to_numpy(dtype=float)
    y = train.to_numpy(dtype=float)

    def features(values, t):
        phase = 2 * np.pi * t / 24
        return [1, *(values[t - lag] for lag in lags), *(
            [np.sin(phase), np.cos(phase)] if model == 'ar+seasonal' else [])]

    if model.startswith('ar'):
        positions = [t for t in range(max(lags), len(y)) if np.isfinite(y[t]) and
                     all(np.isfinite(history[t - lag]) for lag in lags)]
        if len(positions) < 24:
            raise ValueError('insufficient lagged training observations')
        x = np.array([features(history, t) for t in positions])
        coef = np.linalg.lstsq(x, y[positions], rcond=None)[0]
    history = history.tolist()
    prediction = []
    observations = actual.to_numpy(dtype=float)
    for offset in range(0, len(observations), horizon):
        block = history.copy()
        for _ in range(min(horizon, len(observations) - offset)):
            t = len(block)
            if model == 'persistence':
                value = block[-1]
            elif model == 'seasonal_naive':
                value = block[-24]
            else:
                value = float(np.dot(coef, features(block, t)))
            prediction.append(value)
            block.append(value)
        for value in observations[offset:offset + horizon]:
            history.append(value if np.isfinite(value) else history[-1])
    return np.array(prediction)


def fit_model(train, future_index, model, period):
    observed = train.notna().to_numpy()
    if observed.sum() < 4:
        raise ValueError('insufficient observed training records')
    y = train.to_numpy(dtype=float)
    n = len(train)
    if model == 'persistence':
        last = y[observed][-1]
        return pd.Series(y, index=train.index).ffill().shift().to_numpy(), np.full(len(future_index), last)
    if 'seasonal' in model and n < 2 * period:
        raise ValueError('insufficient history for seasonality')
    if model == 'seasonal_naive':
        latest = {i % period: y[i] for i in np.flatnonzero(observed)}
        if len(latest) != period:
            raise ValueError('seasonal history does not cover every phase')
        fitted = train.shift(period).to_numpy()
        predicted = np.array([latest[i % period] for i in range(n, n + len(future_index))])
        return fitted, predicted
    def design(t):
        cols = [np.ones(len(t))]
        if model in ('linear', 'quadratic', 'trend+seasonal'):
            cols.append(t / max(n - 1, 1))
        if model == 'quadratic':
            cols.append(cols[1] ** 2)
        if 'seasonal' in model:
            cols.extend([np.sin(2 * np.pi * t / period), np.cos(2 * np.pi * t / period)])
        return np.column_stack(cols)
    x = design(np.arange(n))
    if np.linalg.matrix_rank(x[observed]) < x.shape[1]:
        raise ValueError('training records cannot identify this model')
    coef = np.linalg.lstsq(x[observed], y[observed], rcond=None)[0]
    return x @ coef, design(np.arange(n, n + len(future_index))) @ coef
