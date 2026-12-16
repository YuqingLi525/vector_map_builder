"""Operate on the private map staged for an editor command."""
from __future__ import annotations

import math
from itertools import pairwise
from sys import float_info

from . import hd_features as hd
from .directional_markings import OUTLINE_TYPE
from .lanelet2_service import LANELET2_AVAILABLE, Lanelet2Service

if LANELET2_AVAILABLE:
    from lanelet2.core import Area, ConstLineString3d, LineString3d, Polygon3d, getId


def _result(message, kind, primitive):
    return {"message": message, "target": {"kind": kind, "id": primitive.id}}


def _position(point):
    return point.x, point.y, point.z


def _hidden_outline(line):
    attrs = dict(line.attributes)
    return attrs.get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE} or attrs.get("lanelet_editor_area_outline") == "yes"


def _area_usages(editor, line):
    return {area.id: area for bound in (line, line.invert()) for area in editor.map.areaLayer.findUsages(bound)}


def _require_standalone_line(editor, line):
    editor._require_unreferenced("linestring", line.id)
    if (editor._lanes_using_boundary(line) or line.id in editor._centerline_ids() or _area_usages(editor, line)
            or any(record["linestring_id"] == line.id for record in editor._stop_lines.values())
            or any(isinstance(member, ConstLineString3d) and member.id == line.id
                   for rule in editor.map.regulatoryElementLayer for members in rule.parameters.values()
                   for member in members)):
        raise ValueError(f"线段 #{line.id} 被其他要素引用")


def _validate_path(coords, *, closed):
    if any(not math.isfinite(value) for point in coords for value in point):
        raise ValueError("线形包含无效坐标")
    xy = [point[:2] for point in coords]
    if len(xy) < (3 if closed else 2) or len(set(xy)) != len(xy):
        raise ValueError("线形顶点不足或重复")
    path = [*xy, xy[0]] if closed else xy
    if any(math.dist(a, b) < 1e-6 for a, b in pairwise(path)):
        raise ValueError("线形包含退化线段")
    joints = [*path, xy[1]] if closed else path
    if Lanelet2Service._has_self_intersection(path) or any(
        Lanelet2Service._boundary_segments_cross(a, b, b, c)
        for a, b, c in zip(joints, joints[1:], joints[2:])
    ):
        raise ValueError("线形自交或折返")
    return path


def _open_ring(points):
    if len(points) > 1 and _position(points[0]) == _position(points[-1]):
        return points[:-1]
    return points


def _ring_area(coords):
    ring = _validate_path(coords, closed=True)
    x0, y0 = ring[0]
    area = math.fsum((x - x0) * (v - y0) - (u - x0) * (y - y0) for (x, y), (u, v) in pairwise(ring))
    if not math.isfinite(area) or abs(area) < 1e-8:
        raise ValueError("轮廓无法形成有效面积")
    return area


def _enable_lane_change(_editor, lines, _options):
    for line in lines:
        line.attributes["lane_change"] = "yes"
    return _result(f"已允许从 {len(lines)} 条线段处变道", "line", lines[0])


def _line_to_polygon(editor, lines, _options):
    line, = lines
    _require_standalone_line(editor, line)
    points = _open_ring(list(line))
    _ring_area([_position(point) for point in points])
    replacement = editor._copy_map(exclude_lines={line.id})
    if replacement.lineStringLayer.exists(line.id):
        raise ValueError(f"线段 #{line.id} 被其他要素引用")
    polygon = Polygon3d(line.id, points, dict(line.attributes))
    replacement.add(polygon)
    editor.map = replacement
    return _result("已将线段转换为多边形", "polygon", polygon)


def _polygon_to_line(editor, polygons, _options):
    polygon, = polygons
    points = _open_ring(list(polygon))
    _ring_area([_position(point) for point in points])
    replacement = editor._copy_map(exclude_polygons={polygon.id})
    if replacement.polygonLayer.exists(polygon.id):
        raise ValueError(f"多边形 #{polygon.id} 被其他要素引用")
    attrs = dict(polygon.attributes)
    attrs.pop("area", None)
    line = LineString3d(polygon.id, [*points, points[0]], attrs)
    replacement.add(line)
    editor.map = replacement
    return _result("已将多边形转换为闭合线段", "line", line)


def _orient_polygon_paths(paths):
    # Keep selection order and minimize all connector lengths, including the closing one.
    endpoints = [(_position(path[0]), _position(path[-1])) for path in paths]
    best = None
    for first in (0, 1):
        costs = {first: 0.0}
        predecessors = []
        for previous, current in pairwise(endpoints):
            best_steps = {
                direction: min((cost + math.dist(previous[1 - prior], current[direction]), prior)
                               for prior, cost in costs.items())
                for direction in (0, 1)
            }
            predecessors.append({direction: prior for direction, (_, prior) in best_steps.items()})
            costs = {direction: cost for direction, (cost, _) in best_steps.items()}
        cost, end = min((cost + math.dist(endpoints[-1][1 - direction], endpoints[0][first]), direction)
                        for direction, cost in costs.items())
        directions = [end]
        for previous in reversed(predecessors):
            directions.append(previous[directions[-1]])
        candidate = cost, list(reversed(directions))
        if best is None or candidate < best:
            best = candidate
    return [path[::-1] if direction else path for path, direction in zip(paths, best[1], strict=True)]


def _polygon_from_lines(editor, lines, _options):
    paths = [list(line) for line in lines]
    for path in paths:
        _validate_path([_position(point) for point in path], closed=False)
    points = []
    for path in _orient_polygon_paths(paths):
        points.extend(path[1:] if points and _position(points[-1]) == _position(path[0]) else path)
    points = _open_ring(points)
    _ring_area([_position(point) for point in points])
    polygon = Polygon3d(getId(), points)
    editor.map.add(polygon)
    return _result("已由所选线段创建多边形", "polygon", polygon)


def _connect_area_bounds(lines):
    endpoints = {}
    positions = {line.id: (_position(line[0]), _position(line[-1])) for line in lines}
    for line in lines:
        for position in positions[line.id]:
            endpoints.setdefault(position, []).append(line)
    if any(len(incident) != 2 for incident in endpoints.values()):
        raise ValueError("所选线段的端点无法组成闭合轮廓")
    bounds = [lines[0]]
    seen = {lines[0].id}
    while len(bounds) < len(lines):
        position = _position(bounds[-1][-1])
        line = next((item for item in endpoints[position] if item.id not in seen), None)
        if line is None:
            raise ValueError("所选线段必须组成同一个闭合轮廓")
        bounds.append(line if positions[line.id][0] == position else line.invert())
        seen.add(line.id)
    return bounds


def _area_outline(points):
    return LineString3d(getId(), points, {"type": "virtual", "lanelet_editor_area_outline": "yes"})


def _create_area(editor, lines, _options):
    for line in lines:
        if len(line) < 2:
            raise ValueError("区域边界至少需要两个顶点")
    if len(lines) == 1:
        line, = lines
        _require_standalone_line(editor, line)
        bounds = list(lines)
        if _position(line[0]) != _position(line[-1]):
            bounds.append(_area_outline([line[-1], line[0]]))
    else:
        for line in lines:
            _validate_path([_position(point) for point in line], closed=False)
        bounds = _connect_area_bounds(lines)
    points = [point for bound in bounds for point in list(bound)[:-1]]
    if _ring_area([_position(point) for point in points]) > 0:
        bounds = [bound.invert() for bound in reversed(bounds)]

    # OSM multipolygon seams need a shared node ID. Keep the source line when it already shares the node.
    ends = [bound[0] for bound in bounds[1:]] + [bounds[0][0]]
    joined = [bound if bound[-1].id == end.id else _area_outline([*list(bound)[:-1], end])
              for bound, end in zip(bounds, ends, strict=True)]
    area = Area(getId(), joined, [], {"lanelet_editor_area": "yes"})
    editor.map.add(area)
    return _result("已创建区域", "area", area)


def _point_distance(editor, points, options):
    value = options.get("distance")
    if type(value) not in (int, float) or not 0 < value <= float_info.max:
        raise ValueError("请输入大于零的有效距离")
    first, *moved = points
    anchor = _position(first)
    originals = [_position(point) for point in moved]
    length = math.dist(anchor, originals[0])
    if length == 0 or not math.isfinite(length):
        raise ValueError("前两个点须具有不同的有效坐标")
    shift = tuple((value - length) * ((end - start) / length) for start, end in zip(anchor, originals[0], strict=True))
    targets = [tuple(coord + delta for coord, delta in zip(point, shift, strict=True)) for point in originals]
    if any(not math.isfinite(coord) for point in targets for coord in point):
        raise ValueError("目标坐标无效")
    if targets == originals:
        raise ValueError("点距未变化")

    positions = {point.id: coords for point, coords in zip(moved, targets, strict=True)}
    if any(record.get("point_id") in positions for record in editor._traffic_lights.values()):
        raise ValueError("请通过信号灯属性编辑信号灯位置")
    lines = {line.id: line for point in moved for line in editor.map.lineStringLayer.findUsages(point)}
    lanes = {lane.id: lane for line in lines.values() for lane in editor._lanes_using_boundary(line)}
    areas = {area.id: area for line in lines.values() for area in _area_usages(editor, line).values()}
    changes = {}
    for line in lines.values():
        if dict(line.attributes).get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE}:
            raise ValueError("请通过区域或标线编辑它的轮廓")
        if line.id in editor._generated_centerline_ids:
            raise ValueError("请通过车道边界调整生成的中心线")
        before = [_position(point) for point in line]
        after = [positions.get(point.id, _position(point)) for point in line]
        if after[0] == after[-1]:
            _ring_area(after[:-1])
        else:
            _validate_path(after, closed=False)
        if any(a[:2] != b[:2] for a, b in zip(before, after, strict=True)):
            changes[line.id] = ([point[:2] for point in before], [point[:2] for point in after])
    for area in areas.values():
        for ring in (area.outerBound, *area.innerBounds):
            if any(bound.id in lines for bound in ring):
                _ring_area([positions.get(point.id, _position(point)) for bound in ring for point in list(bound)[:-1]])
    polygons = {polygon.id: polygon for point in moved for polygon in editor.map.polygonLayer.findUsages(point)}
    for polygon in polygons.values():
        _ring_area([positions.get(point.id, _position(point)) for point in _open_ring(list(polygon))])

    editor._validate_boundary_changes(changes, list(lanes.values()))
    editor._set_boundary_geometry(moved, originals, targets, list(lanes.values()))
    return _result("已调整点距", "point", moved[0])


def _add_linestring(editor, points, _options):
    _validate_path([_position(point) for point in points], closed=False)
    line = LineString3d(getId(), points, {"type": "line_thin", "subtype": "dashed"})
    editor.map.add(line)
    return _result("已由两点创建线段", "line", line)


def _validate_lane_extension(editor, line, candidate, lanes, prepend):
    before = [(item.x, item.y) for item in line]
    after = [position[:2] for position in candidate]
    added = after[:2] if prepend else after[-2:]
    for lane in lanes:
        left = lane.leftBound
        right = lane.rightBound
        opposite = right if left.id == line.id else left
        opposite_xy = [(item.x, item.y) for item in opposite]
        old_width = editor._linestrings_min_distance(before, opposite_xy)
        new_width = editor._linestrings_min_distance(after, opposite_xy)
        attrs = dict(lane.attributes)
        if new_width < 1e-6 or new_width + 1e-6 < min(float(attrs.get("minimum_width", 0.5)), old_width):
            raise ValueError(f"延长后 Lanelet #{lane.id} 的边界相交或宽度不足")
        if "maximum_width" in attrs:
            maximum = max(float(attrs["maximum_width"]), editor._widest(before, opposite_xy))
            if editor._widest(after, opposite_xy) > maximum + 1e-6:
                raise ValueError(f"延长后 Lanelet #{lane.id} 的最大宽度超过约束")
        bound = left if left.id == line.id else right
        oriented = after[::-1] if bound.inverted() != line.inverted() else after
        # Close across the two lane ends to catch an added segment folding over the lane interior.
        _ring_area([(*xy, 0) for xy in [*oriented, *opposite_xy[::-1]]])
    centers = editor._centerline_ids()
    for neighbor in editor.map.lineStringLayer:
        if (neighbor.id == line.id or neighbor.id in centers or _hidden_outline(neighbor)
                or dict(neighbor.attributes).get("type") == "stop_line"):
            continue
        if any(editor._boundary_segments_cross(*added, a, b)
               for a, b in pairwise((item.x, item.y) for item in neighbor)):
            raise ValueError(f"延长段与相邻线段 #{neighbor.id} 交叉")


def _extend_linestring(editor, selected, _options):
    line, point = selected
    if _area_usages(editor, line) or line.id in editor._centerline_ids():
        raise ValueError(f"线段 #{line.id} 是区域轮廓或车道中心线")
    before = [_position(item) for item in line]
    if len(before) < 2:
        raise ValueError("线段至少需要两个有效顶点")
    endpoint = _position(point)
    lanes = editor._lanes_using_boundary(line)
    ordered_ends = sorted((False, True), key=lambda prepend: math.dist(endpoint, before[0 if prepend else -1]))
    for prepend in ordered_ends:
        candidate = [endpoint, *before] if prepend else [*before, endpoint]
        try:
            if candidate[0] == candidate[-1] and not lanes:
                _ring_area(candidate[:-1])
            else:
                _validate_path(candidate, closed=False)
            if lanes:
                _validate_lane_extension(editor, line, candidate, lanes, prepend)
        except ValueError as error:
            reason = str(error)
        else:
            (line.invert() if prepend else line).append(point)
            for lane in lanes:
                lane.resetCache()
            editor._refresh_generated_centerlines(lanes)
            return _result("已延长线段", "line", line)
    raise ValueError(f"线段两端均无法延长（{reason}）")


_COMMANDS = {
    "enable_lane_change": (_enable_lane_change, "line", 1, None),
    "line_to_polygon": (_line_to_polygon, "line", 1, 1),
    "polygon_to_line": (_polygon_to_line, "polygon", 1, 1),
    "polygon_from_lines": (_polygon_from_lines, "line", 2, None),
    "create_area": (_create_area, "line", 1, None),
    "point_distance": (_point_distance, "point", 2, None),
    "add_linestring": (_add_linestring, "point", 2, 2),
    "extend_linestring": (_extend_linestring, None, 2, 2),
}


def apply_primitive_command(editor: Lanelet2Service, command: str, selection: list[dict], options: dict) -> dict:
    if editor.map is None:
        raise RuntimeError("Lanelet2 库未安装")
    if command not in _COMMANDS:
        raise ValueError(f"不支持几何命令 {command}")
    execute, required_kind, minimum, maximum = _COMMANDS[command]
    if len(selection) < minimum or (maximum is not None and len(selection) > maximum):
        raise ValueError("所选要素数量不符合操作要求")
    kinds = [item["kind"] for item in selection]
    if required_kind is None:
        if set(kinds) != {"line", "point"}:
            raise ValueError("请选择一条线段和一个点")
        selection = sorted(selection, key=lambda item: item["kind"])
    elif set(kinds) != {required_kind}:
        raise ValueError("所选要素类型不符合操作要求")
    layers = {"line": editor.map.lineStringLayer, "point": editor.map.pointLayer, "polygon": editor.map.polygonLayer}
    selected = []
    seen = set()
    for item in selection:
        kind, element_id = item["kind"], item["id"]
        if (kind, element_id) in seen:
            raise ValueError("请选择不同的要素")
        seen.add((kind, element_id))
        layer = layers[kind]
        if not layer.exists(element_id):
            raise KeyError(f"所选要素 #{element_id} 不存在")
        element = layer[element_id]
        if kind == "line" and _hidden_outline(element):
            raise ValueError("请通过区域或标线编辑它的轮廓")
        selected.append(element)
    return execute(editor, selected, options)
