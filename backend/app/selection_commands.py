"""Selection commands share a project revision and commit a staged Lanelet2 map."""

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import json
import tempfile
from uuid import uuid4
from weakref import WeakKeyDictionary
import zlib

from .lanelet2_service import Lanelet2Service
from .selection_geometry import selection_geometry

_PRIMITIVE_COMMANDS = {
    "enable_lane_change", "line_to_polygon", "polygon_to_line", "polygon_from_lines",
    "create_area", "point_distance", "add_linestring", "extend_linestring",
}
_LANE_COMMANDS = {
    "join_lanelets", "add_joint_lanelet", "unify_lanelets", "split_lanelet",
    "straighten_lanelet", "change_lanelet_width",
}


@dataclass(frozen=True)
class Edit:
    before: bytes
    after: bytes
    target: dict | None


_histories = WeakKeyDictionary()


def _capture(editor):
    snapshot = editor.export_snapshot()
    data = snapshot["document"]
    if "existing_native_osm" in snapshot:
        data["native_osm"] = snapshot["existing_native_osm"]
    # Native layer enumeration is independent of the saved ordering.
    for key, records in data.items():
        if isinstance(records, list) and all(isinstance(record, dict) and "id" in record for record in records):
            data[key] = sorted(records, key=lambda record: record["id"])
    return zlib.compress(json.dumps(data, sort_keys=True, allow_nan=False).encode())


def _stage(editor, snapshot):
    candidate = Lanelet2Service(editor.origin_lat, editor.origin_lon, editor.origin_alt)
    candidate.origin_confirmed = editor.origin_confirmed
    candidate.projector_type = editor.projector_type
    candidate.origin = editor.origin
    candidate.projector = editor.projector
    with tempfile.TemporaryDirectory(prefix="lanelet-command-") as root:
        path = Path(root) / "map.json"
        path.write_bytes(zlib.decompress(snapshot))
        candidate.load_from_file(path)
    return candidate


def _commit(editor, candidate):
    editor.map = candidate.map
    editor._traffic_lights = candidate._traffic_lights
    editor._stop_lines = candidate._stop_lines
    editor._regulatory_elements = candidate._regulatory_elements
    editor._features = candidate._features
    editor._generated_centerline_ids = candidate._generated_centerline_ids
    editor.geometry_revision += 1


def selected_objects(editor, selection):
    if editor.map is None:
        raise RuntimeError("Lanelet2 地图不可用")
    layers = {
        "point": editor.map.pointLayer, "line": editor.map.lineStringLayer,
        "polygon": editor.map.polygonLayer, "area": editor.map.areaLayer,
        "lanelet": editor.map.laneletLayer,
    }
    seen = set()
    logical_layers = {
        "traffic-light": editor._traffic_lights, "regulatory": editor._regulatory_elements,
        "hd-feature": editor._features,
        "directional-marking": {record["id"]: record for record in editor.list_directional_markings()},
    }
    objects = []
    for item in selection:
        key = item["kind"], item["id"]
        if key in seen:
            raise ValueError("选择项重复")
        seen.add(key)
        logical = logical_layers.get(item["kind"])
        if logical is not None:
            if item["id"] not in logical:
                raise KeyError(f"要素 #{item['id']} 已不存在，请重新选择")
            objects.append(logical[item["id"]])
            continue
        layer = layers.get(item["kind"])
        if layer is None:
            raise ValueError("此类要素不支持该操作")
        if not layer.exists(item["id"]):
            raise KeyError(f"要素 #{item['id']} 已不存在，请重新选择")
        objects.append(layer[item["id"]])
    return objects


def _same_position(a, b):
    return (a.x, a.y, a.z) == (b.x, b.y, b.z)


def _closed_ring(lines):
    endpoints = [(line[0], line[-1]) for line in lines if len(line) >= 2]
    if len(endpoints) != len(lines):
        return False
    previous, closing = endpoints.pop()
    while endpoints:
        for index, (head, tail) in enumerate(endpoints):
            if _same_position(previous, head) or _same_position(previous, tail):
                previous = tail if _same_position(previous, head) else head
                endpoints.pop(index)
                break
        else:
            return False
    return _same_position(previous, closing)


def available_commands(editor, selection):
    with editor._map_lock:
        objects = selected_objects(editor, selection)
        kinds = [item["kind"] for item in selection]
        available = []
        if kinds and set(kinds) == {"line"}:
            lines = objects
            available.append("enable_lane_change")
            if len(lines) >= 2:
                available.append("polygon_from_lines")
            if len(lines) == 1 and not editor._lanes_using_boundary(lines[0]):
                available.extend(("line_to_polygon", "create_area"))
            elif len(lines) >= 2 and _closed_ring(lines):
                available.append("create_area")
        if kinds == ["polygon"]:
            available.append("polygon_to_line")
        if len(kinds) >= 2 and set(kinds) == {"point"}:
            available.append("point_distance")
            if len(kinds) == 2:
                available.append("add_linestring")
        if len(kinds) == 2 and set(kinds) == {"point", "line"}:
            available.append("extend_linestring")
        if kinds and set(kinds) == {"lanelet"}:
            available.append("create_centerline")
            if len(kinds) == 1:
                available.append("straighten_lanelet")
                lane = objects[0]
                if len(lane.leftBound) == len(lane.rightBound):
                    available.append("change_lanelet_width")
            if len(kinds) == 2:
                from .lanelet_commands import _connected, _same_seam, _travel

                first, second = objects
                direct = _connected(first, second)
                reverse = _same_seam(second, first)
                if (direct or _connected(second, first)) and _travel(first).inverted() == _travel(second).inverted():
                    available.append("unify_lanelets")
                if not direct and not reverse:
                    available.append("join_lanelets")
                    if not _same_seam(first, second):
                        available.append("add_joint_lanelet")
        if kinds == ["point", "point", "lanelet"]:
            first, second, lane = objects
            chosen = {first.id, second.id}
            left = {point.id for point in list(lane.leftBound)[1:-1]}
            right = {point.id for point in list(lane.rightBound)[1:-1]}
            if len(chosen & left) == len(chosen & right) == 1:
                available.append("split_lanelet")
        return {"revision": editor.geometry_revision, "commands": available}


def execute_selection_command(editor, command, selection, options, revision):
    with editor._map_lock:
        editor._check_geometry_revision(revision)
        if command == "delete_selection":
            selected_objects(editor, selection)
        elif command not in available_commands(editor, selection)["commands"]:
            raise ValueError("所选要素或几何不符合此操作的条件")
        before = _capture(editor)
        candidate = _stage(editor, before)
        if command == "delete_selection":
            from .delete_selection import delete_selection
            result = delete_selection(candidate, selection)
        elif command in _PRIMITIVE_COMMANDS:
            from .primitive_commands import apply_primitive_command
            result = apply_primitive_command(candidate, command, selection, options)
        elif command in _LANE_COMMANDS:
            from .lanelet_commands import apply_lanelet_command
            result = apply_lanelet_command(candidate, command, selection, options)
        else:
            report = candidate.generate_centerlines(candidate.geometry_revision,
                                                    lanelet_ids=[item["id"] for item in selection])
            result = {"message": f"生成 {report['generated']}，更新 {report['updated']}，跳过 {report['skipped']}",
                      "report": report}
        candidate._check_feature_links(candidate._features)
        after = _capture(candidate)
        token = None
        if after != before:
            _commit(editor, candidate)
            token = uuid4().hex
            entries = _histories.setdefault(editor, OrderedDict())
            entries[token] = Edit(before, after, result.get("target"))
            if len(entries) > 40:
                entries.popitem(last=False)
        current = editor.geometry_revision
        if report := result.get("report"):
            report["revision"] = current
            for lane in report["lanes"]:
                lane["revision"] = current
        return {**result, "revision": current, "history": token}


def restore_selection_command(editor, token, direction, revision):
    with editor._map_lock:
        editor._check_geometry_revision(revision)
        entry = _histories.get(editor, {}).get(token)
        if entry is None:
            raise KeyError("此编辑历史已过期")
        expected, target = (entry.after, entry.before) if direction == "undo" else (entry.before, entry.after)
        if _capture(editor) != expected:
            raise RuntimeError("地图已发生其他编辑，请按操作顺序撤销或重做")
        _commit(editor, _stage(editor, target))
        return {"revision": editor.geometry_revision, "target": entry.target if direction == "redo" else None}
