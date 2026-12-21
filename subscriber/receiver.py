from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import re

UNITS = {'temperature':'℃','humidity':'RH','pressure':'hPa'}
STAMP_PATTERN = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})?')

def number(x):
    return type(x) in (int,float) and math.isfinite(x)

@dataclass(frozen=True)
class Location:
    name: str
    lat: float
    lng: float

@dataclass(frozen=True)
class Frame:
    station: str
    location: Location
    timestamp: datetime
    readings: tuple

def decode(topic: str, payload: bytes) -> Frame:
    if len(payload)>65536: raise ValueError('payload too large')
    parts=topic.split('/')
    if len(parts)!=4 or parts[:2]!=['iot','env'] or not parts[2] or parts[3] not in (*UNITS,'bundle'):
        raise ValueError('unexpected topic')
    station,kind=parts[2:]
    msg=json.loads(payload.decode('utf-8'))
    if not isinstance(msg,dict) or msg.get('station_id')!=station: raise ValueError('station must match topic')
    loc=msg.get('location')
    if (not isinstance(loc,dict) or not isinstance(loc.get('name'),str) or not loc['name'].strip()
            or not number(loc.get('lat')) or not number(loc.get('lng'))
            or not -90<=loc['lat']<=90 or not -180<=loc['lng']<=180):
        raise ValueError('invalid station location')
    stamp=msg.get('timestamp')
    if not isinstance(stamp,str) or not STAMP_PATTERN.fullmatch(stamp): raise ValueError('invalid ISO-8601 timestamp')
    time=datetime.fromisoformat(stamp.replace('Z','+00:00'))
    # Team convention: keep the clock time of offset-free payloads and label it UTC.
    if time.tzinfo is None: time=time.replace(tzinfo=timezone.utc)
    if kind=='bundle':
        values,units=msg.get('values'),msg.get('units')
        if not isinstance(values,dict) or not isinstance(units,dict): raise ValueError('invalid bundle structure')
        metrics=tuple(UNITS)
    else:
        if msg.get('metric')!=kind: raise ValueError('metric must match topic')
        values={kind:msg['value']}; units={kind:msg.get('unit')}; metrics=(kind,)
    for metric in metrics:
        if metric not in values or units.get(metric)!=UNITS[metric]: raise ValueError('missing value or unexpected unit')
        if values[metric] is not None and not number(values[metric]): raise ValueError('value must be a finite number or null')
    return Frame(station,Location(loc['name'],loc['lat'],loc['lng']),time.astimezone(timezone.utc),tuple((m,values[m]) for m in metrics))

@dataclass(frozen=True)
class Reading:
    timestamp: datetime
    value: float | None

@dataclass
class Station:
    location: Location
    newest: datetime
    readings: dict[str,Reading]=field(default_factory=dict)

class Dashboard:
    def __init__(self):
        self.stations: dict[str,Station]={}
        self.selected: str | None=None
        self.invalid_frames=0
    def accept(self,topic,payload) -> bool:
        try: frame=decode(topic,payload)
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
            self.invalid_frames+=1
            return False
        return self.apply(frame)
    def apply(self,frame) -> bool:
        station=self.stations.get(frame.station)
        if station is None:
            station=self.stations[frame.station]=Station(frame.location,frame.timestamp)
            if self.selected is None: self.selected=frame.station
        changed=False
        for metric,value in frame.readings:
            old=station.readings.get(metric)
            if old is None or frame.timestamp>old.timestamp:
                station.readings[metric]=Reading(frame.timestamp,value)
                changed=True
        if frame.timestamp>station.newest:
            station.newest=frame.timestamp
            station.location=frame.location
        return changed
    def select(self,station_id) -> bool:
        if station_id not in self.stations: return False
        self.selected=station_id
        return True
    def label(self,metric) -> str:
        station=self.stations.get(self.selected)
        reading=station.readings.get(metric) if station else None
        return '--' if reading is None or reading.value is None else f'{reading.value:g} {UNITS[metric]}'
    def above(self,metric,limit) -> bool:
        station=self.stations.get(self.selected)
        reading=station.readings.get(metric) if station else None
        return reading is not None and reading.value is not None and reading.value>limit
