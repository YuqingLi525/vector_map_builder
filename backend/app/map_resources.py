"""Project-local exchange resources and portable configuration."""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode


MAX_RESOURCE_BYTES = 8 * 1024 * 1024
MAX_TRAJECTORY_POINTS = 100_000
TRAJECTORY_ID = re.compile(r'trajectory-[0-9a-f]{32}')


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.resource-', dir=path.parent) as folder:
        staged = Path(folder) / path.name
        staged.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        os.replace(staged, path)


def trajectory(data: bytes, filename: str) -> dict:
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    keys = reader.fieldnames or []
    if len(set(keys)) != len(keys) or not {'x', 'y', 'z'}.issubset(keys):
        raise ValueError('轨迹 CSV 须提供唯一的 x、y、z 表头')
    points = []
    timestamps = [] if 'timestamp' in keys else None
    for row in reader:
        try:
            point = [float(row[axis]) for axis in ('x', 'y', 'z')]
            if None in row or any(value is None for value in row.values()) or not all(map(math.isfinite, point)):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError(f'轨迹 CSV 第 {reader.line_num} 行坐标或列数无效') from None
        if len(points) == MAX_TRAJECTORY_POINTS:
            raise ValueError(f'轨迹最多支持 {MAX_TRAJECTORY_POINTS} 个点')
        points.append(point)
        if timestamps is not None:
            timestamps.append(row['timestamp'])
    if len(points) < 2:
        raise ValueError('轨迹至少需要两个记录点')
    return {'id': f'trajectory-{uuid4().hex}', 'name': Path(filename).stem[:100],
            'coordinates': points, 'timestamps': timestamps}


def read_trajectory(root: Path, layer_id: str) -> dict:
    if not TRAJECTORY_ID.fullmatch(layer_id):
        raise ValueError('轨迹编号无效')
    return json.loads((root / 'trajectories' / f'{layer_id}.json').read_text(encoding='utf-8'))


def trajectory_layers(root: Path) -> list[dict]:
    result = []
    for file in sorted((root / 'trajectories').glob('trajectory-*.json')):
        try:
            stored = read_trajectory(root, file.stem)
            result.append({'id': file.stem, 'name': stored['name'], 'kind': 'trajectory', 'state': 'ready'})
        except (ValueError, KeyError, OSError):
            continue
    return result


def pcd_index(data: bytes, dataset: str, available: set[str]) -> dict:
    root = yaml.compose(data, Loader=yaml.SafeLoader)
    if not isinstance(root, MappingNode):
        raise ValueError('PCD Map Meta 须使用 YAML 键值映射')
    resolutions = {}
    rows = []
    names: dict[str, list[dict]] = {}
    indexes: dict[tuple[int, int], list[dict]] = {}
    for key, node in root.value:
        if not isinstance(key, ScalarNode) or key.tag != 'tag:yaml.org,2002:str':
            raise ValueError('PCD Map Meta 包含无效文件名或字段')
        name = key.value
        if name in {'x_resolution', 'y_resolution'}:
            if name in resolutions or not isinstance(node, ScalarNode):
                raise ValueError(f'{name} 重复或无效')
            try:
                number = float(node.value)
            except ValueError:
                number = 0
            if not math.isfinite(number) or number <= 0:
                raise ValueError(f'{name} 须为正数')
            resolutions[name] = number
            continue
        if not re.fullmatch(r'[\w.-]+\.pcd', name, re.IGNORECASE) or name.startswith('.') or '..' in name:
            raise ValueError(f'分块文件名无效：{name[:80]}')
        if (not isinstance(node, SequenceNode) or len(node.value) != 2 or
                any(not isinstance(item, ScalarNode) or not re.fullmatch(r'[+-]?[0-9]{1,12}', item.value) for item in node.value)):
            raise ValueError(f'{name} 须包含两个整数索引')
        index = tuple(int(item.value) for item in node.value)
        result = {'filename': name, 'index': index, 'status': 'matched' if name in available else 'missing'}
        rows.append(result)
        names.setdefault(name, []).append(result)
        indexes.setdefault(index, []).append(result)
        if len(rows) > 20_000:
            raise ValueError('PCD 分块索引最多支持 20000 条')
    if len(resolutions) != 2 or not rows:
        raise ValueError('PCD Map Meta 需含 X/Y 分辨率和至少一个分块')
    for group in (*names.values(), *indexes.values()):
        if len(group) > 1:
            for entry in group:
                entry['status'] = 'conflict'
    return {'dataset': dataset, **resolutions, 'tiles': rows,
            'counts': {key: sum(row['status'] == key for row in rows) for key in ('matched', 'missing', 'conflict')}}


def portable_config(service, layers: list[dict], enabled: dict[str, bool], grid_zoom: int | None,
                    mesh_ids: bool) -> dict:
    if not service.origin_confirmed:
        raise ValueError('请先在 Setting → 项目坐标与原点确认坐标基准')
    portable = []
    for layer in layers:
        identifier = layer['id']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', identifier):
            continue
        if layer.get('kind') not in {'map', 'satellite', 'reflectivity', 'pos', 'grid', 'tags', 'trajectory'}:
            continue
        entry = {'id': identifier, 'kind': layer['kind'], 'name': public_label(layer.get('name'), identifier),
                 'visible': enabled.get(identifier, False)}
        attribution = public_label(layer.get('attribution'), '')
        if attribution:
            entry['attribution'] = attribution
        if layer.get('kind') == 'grid' and layer.get('state') == 'ready':
            entry['zoom'] = grid_zoom if layer.get('adjustableZoom') and grid_zoom is not None else layer.get('zoom')
            entry['mesh_ids'] = mesh_ids
        portable.append(entry)
    return {'version': 1, 'coordinate_system': {'unit': 'm', 'axes': 'project_local_xyz', 'datum': 'WGS84',
            'origin': service.get_origin(), 'projector': service.get_projector_type()}, 'layers': portable}


def public_label(value: str | None, fallback: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[\w\s©®.,()（）·–-]{1,120}', value):
        return fallback
    return value.strip() or fallback
