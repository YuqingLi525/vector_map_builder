"""Remove an ordered map selection from a staged project."""

from itertools import pairwise

from . import hd_features as hd
from .directional_markings import OUTLINE_TYPE
from .lanelet_commands import _validate_lane
from .primitive_commands import _area_usages, _position, _validate_path

_PROTECTED_OUTLINES = {OUTLINE_TYPE, hd.OUTLINE_TYPE}


def _remove_points(editor, ids):
    native = editor.map
    points = [native.pointLayer[point_id] for point_id in ids]
    signals = {record.get("point_id") for record in editor._traffic_lights.values()}
    lines = {}
    for point in points:
        if (point.id in signals or point.id in editor._features or dict(point.attributes).get("anchor") == "yes"
                or native.polygonLayer.findUsages(point)):
            raise ValueError(f"顶点 #{point.id} 被地图要素引用")
        for line in native.lineStringLayer.findUsages(point):
            lines[line.id] = native.lineStringLayer[line.id]

    centerlines = editor._centerline_ids()
    affected_lanes = {}
    paths = {}
    for line_id, line in lines.items():
        attrs = dict(line.attributes)
        lanes = editor._lanes_using_boundary(line)
        if (attrs.get("type") in _PROTECTED_OUTLINES or _area_usages(editor, line)
                or line_id in centerlines or (lanes and (line[0].id in ids or line[-1].id in ids))):
            raise ValueError(f"线段 #{line_id} 的所选顶点不能移除")
        before = list(line)
        after = [point for point in before if point.id not in ids]
        closed = before[0].id == before[-1].id
        already_closed = len(after) > 1 and after[0].id == after[-1].id
        _validate_path([_position(point) for point in (after[:-1] if closed and already_closed else after)], closed=closed)
        if closed and not already_closed:
            after.append(after[0])
        paths[line_id] = (before, after)
        affected_lanes.update((lane.id, lane) for lane in lanes)

    for line_id, (before, after) in paths.items():
        previous_edges = {(a.id, b.id) for a, b in pairwise(before)}
        new_edges = [(a, b) for a, b in pairwise(after) if (a.id, b.id) not in previous_edges]
        for other in native.lineStringLayer:
            if other.id == line_id or dict(other.attributes).get("type") in _PROTECTED_OUTLINES | {"stop_line"}:
                continue
            if other.id in editor._generated_centerline_ids:
                continue
            neighbor = paths[other.id][1] if other.id in paths else list(other)
            if any(editor._boundary_segments_cross(_position(a)[:2], _position(b)[:2], _position(c)[:2], _position(d)[:2])
                   for a, b in new_edges for c, d in pairwise(neighbor)):
                raise ValueError(f"移除顶点会与线段 #{other.id} 产生交叉")

        line = lines[line_id]
        for index, point in enumerate(after):
            line[index] = point
        for index in range(len(line) - 1, len(after) - 1, -1):
            del line[index]

    for lane in affected_lanes.values():
        lane.resetCache()
        _validate_lane(editor, lane)
    editor.map = editor._copy_map(exclude_points=ids)
    if any(editor.map.pointLayer.exists(point_id) for point_id in ids):
        raise ValueError("所选点仍被其他地图要素引用")
    if affected_lanes:
        editor._refresh_generated_centerlines(affected_lanes.values())


def _remove_shape(editor, kind, primitive_id):
    if kind == "polygon":
        replacement = editor._copy_map(exclude_polygons={primitive_id})
        exists = replacement.polygonLayer.exists(primitive_id)
    else:
        area = editor.map.areaLayer[primitive_id]
        generated = {line.id for group in (area.outerBound, *area.innerBounds) for line in group
                     if dict(line.attributes).get("lanelet_editor_area_outline") == "yes"
                     and set(_area_usages(editor, line)) == {primitive_id}}
        replacement = editor._copy_map(exclude_areas={primitive_id}, exclude_lines=generated)
        exists = replacement.areaLayer.exists(primitive_id)
    if exists:
        raise ValueError(f"{kind} #{primitive_id} 被其他要素引用")
    editor.map = replacement


def delete_selection(editor, selection):
    if not selection:
        raise ValueError("请先选择要删除的要素")

    kinds = {}
    for item in selection:
        kinds.setdefault(item["kind"], set()).add(item["id"])

    feature_ids = kinds.get("hd-feature", set())
    if feature_ids:
        retained = {key: feature for key, feature in editor._features.items() if key not in feature_ids}
        editor._check_feature_links(retained)
        for key in sorted(feature_ids):
            editor.map = editor._without_native_feature(key, editor._features[key])
        editor._features = retained

    for kind, remove in (
        ("regulatory", editor.delete_regulatory_element),
        ("traffic-light", editor.delete_traffic_light),
        ("directional-marking", editor.delete_directional_marking),
        ("polygon", lambda key: _remove_shape(editor, "polygon", key)),
        ("area", lambda key: _remove_shape(editor, "area", key)),
        ("lanelet", editor.delete_lanelet),
        ("line", editor.delete_linestring),
    ):
        for key in sorted(kinds.get(kind, ())):
            remove(key)

    if ids := kinds.get("lanelet"):
        for lane in editor.map.laneletLayer:
            attrs = dict(lane.attributes)
            for key in ("predecessor", "successor"):
                if key not in attrs:
                    continue
                values = editor._parse_id_list(attrs[key])
                if ids.intersection(values):
                    remaining = [str(value) for value in values if value not in ids]
                    if remaining:
                        lane.attributes[key] = ",".join(remaining)
                    else:
                        del lane.attributes[key]

    if ids := kinds.get("point"):
        _remove_points(editor, ids)
    return {"message": f"已删除 {len(selection)} 个选中要素"}
