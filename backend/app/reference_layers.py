"""Project-configured reference layers projected into the editor's local frame."""

from __future__ import annotations

import json
import math
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


DEFAULT_LAYERS = {
    "roads": ("map", "地图底图"),
    "satellite": ("satellite", "卫星影像"),
    "pos": ("pos", "POS 轨迹点"),
    "grid": ("grid", "瓦片网格"),
    "tags": ("tags", "标注标签"),
}
MAX_LATITUDE = 85.05112878
MAX_VISIBLE_TILES = 256


class LayerSource(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    kind: Literal["map", "satellite", "reflectivity", "pos", "grid", "tags"]
    name: str
    attribution: str = ""
    crs: Literal["EPSG:4326", "EPSG:3857"]
    elevation: float = 0
    zoom: int | None = Field(default=None, ge=0, le=24)
    template: str | None = None
    bounds: tuple[float, float, float, float] | None = None
    data: str | None = None
    tile_index: str | None = None
    index_level: int = Field(default=0, ge=0)


def catalog(service, data_root: Path) -> list[dict]:
    config = data_root / "reference-layers.json"
    unavailable = "项目尚未配置该数据源"
    entries = {key: {"id": key, "kind": kind, "name": label, "state": "unavailable", "reason": unavailable}
               for key, (kind, label) in DEFAULT_LAYERS.items()}
    entries["reflectivity"] = {"id": "reflectivity", "kind": "reflectivity", "name": "反射率", "state": "unavailable", "reason": unavailable}
    if not config.is_file():
        return list(entries.values())
    try:
        config_data = json.loads(config.read_text(encoding="utf-8"))
        definitions = config_data["layers"]
        frame = config_data.get("frame", {})
        origin = service.get_origin()
        if (frame.get("confirmed") is not True or service.get_projector_type() != "utm"
            or frame.get("projector") != "utm"
            or any(frame.get(key) != origin.get(key) for key in ("lat", "lon", "alt"))):
            unavailable = "参考层坐标基准尚未确认，或与地图 UTM 原点不一致"
        else:
            unavailable = ""
    except (ValueError, OSError, TypeError, KeyError):
        for entry in entries.values():
            entry["reason"] = "参考图层配置无法读取"
        return list(entries.values())

    seen = set()
    for definition in definitions:
        if not isinstance(definition, dict):
            continue
        key = definition.get("id")
        if not isinstance(key, str) or key in seen:
            continue
        seen.add(key)
        kind = definition.get("kind")
        if kind in {"map", "satellite", "pos", "grid", "tags", "reflectivity"}:
            for default_id in [item_id for item_id, item in entries.items()
                               if item["kind"] == kind and item_id not in seen]:
                entries.pop(default_id)
        layer = {"id": key, "kind": kind, "name": definition.get("name", key)}
        try:
            source = LayerSource.model_validate(definition)
            _validate_source(source, data_root)
            if unavailable:
                raise ValueError(unavailable)
            layer.update(state="ready", attribution=source.attribution)
            if source.kind == "grid":
                layer.update(zoom=source.zoom, adjustableZoom=not bool(source.tile_index))
        except (ValueError, OSError) as exc:
            reason = str(exc).splitlines()[0]
            layer.update(state="unavailable", reason=reason)
        entries[key] = layer
    return list(entries.values())


def _safe_file(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("参考图层数据文件不存在")
    return path


def _validate_source(source: LayerSource, data_root: Path) -> None:
    if source.kind in {"pos", "tags"}:
        if source.crs != "EPSG:4326" or not source.data:
            raise ValueError("POS 和标签需使用 WGS84 数据文件")
        _safe_file(data_root / "reference", source.data)
        return
    if source.crs != "EPSG:3857" or source.bounds is None or source.zoom is None:
        raise ValueError("瓦片源需声明 EPSG:3857、覆盖范围和层级")
    west, south, east, north = source.bounds
    if not (-180 <= west < east <= 180 and -MAX_LATITUDE <= south < north <= MAX_LATITUDE):
        raise ValueError("瓦片覆盖范围无效")
    if source.kind != "grid":
        if not source.template or not all(place in source.template for place in ("{x}", "{y}", "{z}")):
            raise ValueError("瓦片源缺少有效 XYZ 模板")
        parsed = urlsplit(source.template)
        local = source.template.startswith("/api/reference-files/")
        remote = (parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username
                  and not parsed.password and not parsed.query)
        if not (local or remote):
            raise ValueError("瓦片 URL 必须是 HTTPS 或项目内文件")
        if not source.attribution.strip():
            raise ValueError("瓦片源缺少署名")


def _source(service, root, layer_id) -> LayerSource:
    item = next((item for item in catalog(service, root) if item["id"] == layer_id), None)
    if not item or item["state"] != "ready":
        raise ValueError(item.get("reason", "未知参考层") if item else "未知参考层")
    config = json.loads((root / "reference-layers.json").read_text(encoding="utf-8"))
    definition = next(item for item in config["layers"] if item.get("id") == layer_id)
    return LayerSource.model_validate(definition)


def _tile_x(longitude, extent):
    return (longitude + 180.0) / 360 * extent


def _tile_y(latitude, extent):
    radians = math.radians(min(MAX_LATITUDE, max(-MAX_LATITUDE, latitude)))
    return (1 - math.asinh(math.tan(radians)) / math.pi) / 2 * extent


def _tile_corner(x, y, extent):
    return x / extent * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / extent))))


def _geo_point(service, lon, lat, altitude, elevation=None):
    point = service.gps_to_local(float(lat), float(lon), float(altitude))
    return [point["x"], point["y"], point["z"] if elevation is None else elevation]


def tiles(service, root: Path, layer_id: str, viewport: tuple[float, float, float, float],
          zoom: int | None = None) -> dict:
    source = _source(service, root, layer_id)
    if source.bounds is None or source.zoom is None:
        raise ValueError("该参考层不使用瓦片")
    if zoom is not None and (source.kind != "grid" or source.tile_index or not 0 <= zoom <= 24):
        raise ValueError("该瓦片等级不可用")
    level = source.zoom if zoom is None else zoom
    min_x, min_y, max_x, max_y = viewport
    if not all(map(math.isfinite, viewport)) or min_x >= max_x or min_y >= max_y:
        raise ValueError("视图范围无效")
    corners = [service.local_to_gps(x, y, source.elevation)
               for x, y in ((min_x, min_y), (min_x, max_y), (max_x, min_y), (max_x, max_y))]
    west, south, east, north = source.bounds
    west, east = max(west, min(point["lon"] for point in corners)), min(east, max(point["lon"] for point in corners))
    south, north = max(south, min(point["lat"] for point in corners)), min(north, max(point["lat"] for point in corners))
    if west >= east or south >= north:
        return {"tiles": [], "reason": "当前视图超出该图层覆盖范围"}
    extent = 1 << level
    x0, x1 = max(0, math.floor(_tile_x(west, extent))), min(extent - 1, math.floor(_tile_x(east, extent)))
    y0, y1 = max(0, math.floor(_tile_y(north, extent))), min(extent - 1, math.floor(_tile_y(south, extent)))
    if (x1 - x0 + 1) * (y1 - y0 + 1) > MAX_VISIBLE_TILES:
        return {"tiles": [], "reason": "放大视图以加载当前图层"}
    allowed = None
    if source.tile_index:
        index = json.loads(_safe_file(root / "reference", source.tile_index).read_text(encoding="utf-8"))
        if isinstance(index, list) and index and isinstance(index[0], list):
            index = index[source.index_level] if source.index_level < len(index) else []
        if not isinstance(index, list) or not all(isinstance(item, str) for item in index):
            raise ValueError("瓦片索引必须是由 x_y 字符串组成的数组")
        allowed = set(index)
    results = []
    origin_alt = service.get_origin()["alt"]
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            key = f"{x}_{y}"
            if allowed is not None and key not in allowed:
                continue
            coords = [_geo_point(service, *_tile_corner(a, b, extent), origin_alt, source.elevation)
                      for a, b in ((x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1))]
            url = source.template.replace("{x}", str(x)).replace("{y}", str(y)).replace("{z}", str(level)) if source.template else None
            results.append({"id": key, "coords": coords, "url": url})
    return {"tiles": results, "reason": "" if results else "当前视图没有可用瓦片"}


def vectors(service, root: Path, layer_id: str) -> dict:
    source = _source(service, root, layer_id)
    if not source.data:
        raise ValueError("该参考层不使用矢量数据")
    records = json.loads(_safe_file(root / "reference", source.data).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError("参考图层数据必须是对象数组")
    points = []
    paths = []
    if source.kind == "pos":
        for row in sorted(records, key=lambda item: int(item["id"])):
            position = _geo_point(service, row["lon"], row["lat"], row.get("alt", 0))
            points.append({"id": str(row["id"]), "position": position})
        if len(points) > 1:
            paths.append([item["position"] for item in points])
    elif source.kind == "tags":
        for row in records:
            geometry = json.loads(row["geom"]) if isinstance(row["geom"], str) else row["geom"]
            kind, coords = geometry["type"], geometry["coordinates"]
            if kind not in {"Point", "LineString", "Polygon"}:
                continue
            line = [coords] if kind == "Point" else coords if kind == "LineString" else coords[0]
            positions = [_geo_point(service, coordinate[0], coordinate[1], coordinate[2] if len(coordinate) > 2 else service.get_origin()["alt"], source.elevation)
                         for coordinate in line]
            if positions:
                points.append({"id": str(row["featureFlagId"]), "text": str(row.get("describe") or ""),
                               "position": positions[0]})
                if len(positions) > 1:
                    paths.append(positions)
    return {"points": points, "paths": paths}
