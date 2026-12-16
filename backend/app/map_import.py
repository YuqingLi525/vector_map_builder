"""Isolate format parsing from the active map and track one-shot import candidates."""
from __future__ import annotations

import json
import math
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from uuid import uuid4

from . import opendrive_import
from .lanelet2_service import Lanelet2Service

MAX_MAP_BYTES = 48 * 1024 * 1024
CANDIDATE_TTL_S = 15 * 60
MAX_CANDIDATES = 6


def parse_xml(data: bytes) -> ET.Element:
    source = data.decode('utf-8-sig')
    if '\0' in source or '<!doctype' in source.lower() or '<!entity' in source.lower():
        raise ValueError('地图 XML 不能包含 DTD 或实体声明')
    return ET.fromstring(source)


def summary(service: Lanelet2Service) -> dict:
    return {
        'linestrings': len(service.list_linestrings()),
        'lanelets': len(service.list_lanelets()),
        'regulatory_elements': len(service.map.regulatoryElementLayer) if service.map is not None else 0,
        'signals': len(service.list_traffic_lights()),
        'directional_markings': len(service.list_directional_markings()),
        'features': len(service.list_hd_features()),
    }


def prepare(data: bytes, kind: str, frame: dict) -> tuple[Lanelet2Service, dict]:
    root = parse_xml(data)
    lat, lon, alt = (frame[key] for key in ('lat', 'lon', 'alt'))
    if not (all(map(math.isfinite, (lat, lon, alt))) and -80 <= lat <= 84 and -180 <= lon < 180):
        raise ValueError('投影原点的纬度、经度或高程无效')
    service = Lanelet2Service()
    service.set_origin(lat, lon, alt, frame['projector'])
    if (kind == 'opendrive' and service.projector_type != 'utm') or service.projector_type != frame['projector']:
        raise ValueError('所选投影器在当前格式或运行环境中不可用')
    details: dict = {'geo_reference': None, 'max_plan_error_m': None, 'source_ids': {}, 'differences': []}
    with tempfile.TemporaryDirectory(prefix='map-import-') as scratch:
        path = Path(scratch)
        if kind == 'lanelet2':
            if root.tag != 'osm':
                raise ValueError('文件不是 Lanelet2 OSM XML')
            source = path / 'source.osm'
            source.write_bytes(data)
            service.import_osm(source)
            details['geo_reference'] = 'WGS84'
        else:
            projection = service.export_snapshot().get('geo_reference')
            document, details = opendrive_import.convert(root, projection, frame)
            source = path / 'source.json'
            source.write_text(json.dumps(document, allow_nan=False), encoding='utf-8')
            service.load_from_file(source)
        if service.map is None or not (len(service.map.laneletLayer) or len(service.map.lineStringLayer)):
            raise ValueError('文件没有可编辑的道路或线段')
    return service, {**details, 'counts': summary(service)}


@dataclass(frozen=True)
class Candidate:
    project: str
    revision: int
    expires: float
    service: Lanelet2Service


class Candidates:
    def __init__(self):
        self._lock = RLock()
        self._items: dict[str, Candidate] = {}

    def _prune(self) -> None:
        now = time.time()
        self._items = {key: value for key, value in self._items.items() if value.expires > now}

    def put(self, project: str, revision: int, service: Lanelet2Service) -> tuple[str, float]:
        with self._lock:
            self._prune()
            if len(self._items) >= MAX_CANDIDATES:
                raise ValueError('已有过多待确认的导入，请取消旧预检或稍后重试')
            key = uuid4().hex
            expires = time.time() + CANDIDATE_TTL_S
            self._items[key] = Candidate(project, revision, expires, service)
            return key, expires

    def get(self, project: str, key: str) -> Candidate:
        with self._lock:
            self._prune()
            found = self._items.get(key)
            if found is None or found.project != project:
                raise KeyError(key)
            return found

    def cancel(self, project: str, key: str) -> None:
        with self._lock:
            self.get(project, key)
            del self._items[key]

    def accept(self, project: str, key: str, current: Lanelet2Service, path: Path, decision: str,
               backup: Path | None = None) -> None:
        with self._lock:
            candidate = self.get(project, key)
            current.accept_import(candidate.service, candidate.revision, path, discard=decision=='discard', backup=backup)
            del self._items[key]
