"""Format-specific preflight and publication for a single editor revision."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Literal

from .lanelet2_export import build_lanelet2
from .opendrive_export import build_opendrive, ExportGeometryError

ExportFormat = Literal["lanelet2", "opendrive"]
SUFFIX = {"lanelet2": ".osm", "opendrive": ".xodr"}


@dataclass
class PreparedExport:
    report: dict
    payload: object | None = None

    def write(self, path: Path) -> None:
        if self.payload is None or self.report["blocked"]:
            raise ExportGeometryError("预检包含阻断项")
        if self.report["format"] == "lanelet2":
            from lanelet2.io import load, write
            if isinstance(self.payload, str):
                from .lanelet2_service import Lanelet2Service
                frame = self.report["project_frame"]
                service = Lanelet2Service(frame["lat"], frame["lon"], frame["alt"])
                service.set_origin(frame["lat"], frame["lon"], frame["alt"], frame["projector"])
                path.write_text(self.payload, encoding="utf-8")
                load(str(path), service.projector)
                return
            compiled, projector = self.payload
            write(str(path), compiled, projector)
            actual = load(str(path), projector)
            if isinstance(actual, tuple):
                actual = actual[0]
            _verify_lanelet2(actual, self.report["mapping"])
        else:
            from xml.etree.ElementTree import parse
            self.payload.write(path, encoding="UTF-8", xml_declaration=True)
            root = parse(path).getroot()
            if root.tag != "OpenDRIVE" or root.find("header").attrib.get("revMinor") != "7" or not root.findall("road"):
                raise ExportGeometryError("生成的 OpenDRIVE 文件缺少道路或版本信息")


def _verify_lanelet2(lane_map, mapping) -> None:
    import math
    from lanelet2 import routing, traffic_rules
    rules = traffic_rules.create("de", "vehicle")
    graph = routing.RoutingGraph(lane_map, rules)
    for lane_id, expected in mapping["speed_kmh"].items():
        actual = rules.speedLimit(lane_map.laneletLayer[lane_id]).speedLimit
        if not math.isclose(actual, expected, abs_tol=1e-5):
            raise ExportGeometryError(f"Lanelet2 回读限速与源数据不一致，车道 #{lane_id}")
    for start, end in mapping["reachable"]:
        if end not in {item.id for item in graph.following(lane_map.laneletLayer[start])}:
            raise ExportGeometryError(f"Lanelet2 回读无法从 #{start} 通行至 #{end}")
    for start, end in mapping["blocked_routes"]:
        if end in {item.id for item in graph.following(lane_map.laneletLayer[start])}:
            raise ExportGeometryError(f"Lanelet2 回读允许了禁止连接 #{start} 至 #{end}")
    for rule in mapping["signal_rules"].values():
        if not lane_map.regulatoryElementLayer.exists(rule):
            raise ExportGeometryError(f"Lanelet2 回读缺少灯控规则 #{rule}")


def prepare_export(snapshot: dict, format: ExportFormat) -> PreparedExport:
    document = snapshot["document"]
    records = document.get("features", [])
    report = {"format": format, "revision": snapshot["revision"], "blocked": False,
              "confirmation_required": False, "items": [], "mapping": {}}
    prepared = PreparedExport(report)

    def diagnostic(status, message, object_id=None):
        item = {"status": status, "message": message}
        if object_id is not None:
            item["object_id"] = object_id
        report["items"].append(item)
        if status == "blocked":
            report["blocked"] = True
        elif status in {"approximation", "extension", "sidecar"}:
            report["confirmation_required"] = True

    frame = document.get("project_frame", {})
    if not frame.get("confirmed") or ("geo_reference" not in snapshot and format == "opendrive"):
        diagnostic("blocked", "缺少已确认的项目原点或目标格式可用的 CRS")
    report["project_frame"] = frame
    passthrough = snapshot.get("existing_native_osm")
    if not document["lanelets"]:
        if format == "opendrive":
            diagnostic("blocked", "没有可导出的车道")
        elif not passthrough and not any(document.get(key) for key in (
            "linestrings", "features", "directional_markings", "selection_points",
            "selection_polygons", "selection_areas",
        )):
            diagnostic("blocked", "没有可导出的地图要素")
    if passthrough and (format == "opendrive" or any(record["kind"] in {"speed_limit", "signal_control"} for record in records)):
        diagnostic("blocked", "地图含旧 OSM 原生规则或区域，无法安全转换为此导出的目标语义")
    known_controls = {record["signal_id"] for record in records if record["kind"] == "signal_control"}
    for light in document["traffic_lights"]:
        if light["id"] not in known_controls:
            diagnostic("blocked", "信号灯缺少明确的控制对象", light["id"])
    for record in records:
        kind, object_id = record["kind"], record["id"]
        if kind == "no_parking":
            diagnostic("extension", "禁停范围几何保留，禁停规则随报告附带", object_id)
        elif kind == "road_group" and format == "lanelet2":
            diagnostic("extension", "道路组以所属标记和报告保留", object_id)
        elif kind == "junction" and format == "lanelet2":
            diagnostic("extension", "路口区域与显式连接记录随报告保留，允许通行写入 Lanelet2 路由几何", object_id)
        elif kind == "signal_control" and format == "opendrive":
            diagnostic("extension", "信号适用车道写入 validity，停止线或人行横道通过参照与报告保留", object_id)
        elif kind == "traffic_sign":
            diagnostic("extension", "标志与限速规则的关联随报告保留", object_id)
        elif kind in {"crosswalk", "parking", "obstacle", "pole"}:
            diagnostic("native", "保留几何及要素类别", object_id)
    if format == "opendrive":
        diagnostic("approximation", "参考线采用折线分段，车道宽度按横断面线性插值")
        used_boundaries = {lane[key] for lane in document["lanelets"] for key in ("left_id", "right_id")}
        used_boundaries.update(lane["centerline"]["id"] for lane in document["lanelets"] if lane.get("centerline"))
        used_boundaries.update(stop["linestring_id"] for stop in document["stop_lines"])
        standalone = [line for line in document["linestrings"] if line["id"] not in used_boundaries]
        for line in standalone:
            diagnostic("sidecar", "未被车道使用的边界或线段随报告保留", line["id"])
        report["standalone_boundaries"] = standalone
        for key, label in (("selection_polygons", "Polygon"), ("selection_areas", "Area")):
            shapes = document.get(key, [])
            if shapes:
                for record in shapes:
                    diagnostic("sidecar", f"通用 {label} 几何随报告保留", record["id"])
                report[key] = shapes
    else:
        diagnostic("native", "车道、共享节点与支持的交通规则使用 Lanelet2 原生对象")
    if report["blocked"]:
        return prepared
    try:
        if format == "opendrive":
            prepared.payload, report["mapping"] = build_opendrive(snapshot)
        elif passthrough:
            diagnostic("native", "保留旧 OSM 的原生关系并重新读回验证")
            prepared.payload = passthrough
        else:
            native, projector, report["mapping"] = build_lanelet2(snapshot)
            prepared.payload = (native, projector)
    except (ExportGeometryError, KeyError, ValueError, RuntimeError) as exc:
        diagnostic("blocked", str(exc).splitlines()[0])
        return prepared
    report["features"] = records
    report["directional_markings"] = document.get("directional_markings", [])
    report["traffic_lights"] = document["traffic_lights"]
    coordinates = {line["id"]: line["coords"] for line in document["linestrings"]}
    report["stop_lines"] = [{**stop, "coords": coordinates.get(stop["linestring_id"], [])} for stop in document["stop_lines"]]
    return prepared


def save_report(report: dict, path: Path) -> None:
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
