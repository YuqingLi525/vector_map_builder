"""Advanced geometry commands for a private Lanelet2Service candidate."""

from __future__ import annotations

import math
from itertools import pairwise
from typing import TYPE_CHECKING

from . import hd_features as hd
from .directional_markings import OUTLINE_TYPE
from .lanelet2_service import LANELET2_AVAILABLE, _on_segment, _seg_intersect_2d

if LANELET2_AVAILABLE:
    from lanelet2.core import (
        BasicPoint2d, BoundingBox2d, ConstLanelet, ConstLineString3d, ConstPoint3d, Lanelet, LineString3d, Point3d, getId,
    )
    from lanelet2.geometry import inside

if TYPE_CHECKING:
    from .lanelet2_service import Lanelet2Service


EPSILON = 1e-6
TOPOLOGY = {"predecessor", "successor"}
IGNORED_LINE_TYPES = {OUTLINE_TYPE, hd.OUTLINE_TYPE, "stop_line"}


def _xyz(point):
    return point.x, point.y, point.z


def _xy(points):
    return [(point.x, point.y) for point in points]


def _mix(first, second, fraction):
    return tuple(a + fraction * (b - a) for a, b in zip(first, second, strict=True))


def _across(start, end, position):
    dx, dy = end[0] - start[0], end[1] - start[1]
    squared_width = dx * dx + dy * dy
    if squared_width < EPSILON ** 2:
        return 0.0, math.inf
    fraction = ((position[0] - start[0]) * dx + (position[1] - start[1]) * dy) / squared_width
    return fraction, math.dist(_mix(start[:2], end[:2], fraction), position[:2])


def _length(points):
    return math.fsum(math.dist(a, b) for a, b in pairwise(_xy(points)))


def _metric(options, key, label):
    value = options.get(key)
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value > 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{label}须为有限正数（米）")
    return value


def _travel(lane):
    return lane.invert() if dict(lane.attributes).get("direction") == "backward" else lane


def _bounds(lane):
    return lane.leftBound, lane.rightBound


def _native_center_orientation(lane, travel_center):
    return travel_center.invert() if _travel(lane).inverted() else travel_center


def _seam(lane, end):
    return tuple(line[-1 if end else 0] for line in _bounds(_travel(lane)))


def _connected(first, second):
    return all(a.id == b.id for a, b in zip(_seam(first, True), _seam(second, False), strict=True))


def _same_seam(first, second):
    return all(math.dist(_xyz(a), _xyz(b)) < EPSILON
               for a, b in zip(_seam(first, True), _seam(second, False), strict=True))


def _validate_lane(editor, lane):
    bounds = _bounds(lane)
    paths = [_xy(line) for line in bounds]
    if bounds[0].id == bounds[1].id or any(
        len(path) < 2 or any(math.dist(a, b) < EPSILON for a, b in pairwise(path)) or
        editor._has_self_intersection(path) or any(
            editor._boundary_segments_cross(a, b, b, c) for a, b, c in zip(path, path[1:], path[2:])
        ) for path in paths
    ):
        raise ValueError(f"Lanelet #{lane.id} 的边界退化或自交")
    if any(not math.isfinite(value) for line in bounds for point in line for value in _xyz(point)):
        raise ValueError(f"Lanelet #{lane.id} 的边界坐标无效")
    left, right = paths
    ring = [*left, *reversed(right), left[0]]
    x0, y0 = ring[0]
    area = math.fsum((x - x0) * (v - y0) - (u - x0) * (y - y0) for (x, y), (u, v) in pairwise(ring))
    if area >= -EPSILON or editor._has_self_intersection(ring):
        raise ValueError(f"Lanelet #{lane.id} 的边界交叉或方向不一致")
    attrs = dict(lane.attributes)
    minimum = float(attrs.get("minimum_width", EPSILON))
    maximum = float(attrs.get("maximum_width", math.inf))
    if minimum < 0 or not math.isfinite(minimum) or math.isnan(maximum) or maximum < minimum:
        raise ValueError(f"Lanelet #{lane.id} 的宽度约束无效")
    if editor._linestrings_min_distance(left, right) < max(EPSILON, minimum - EPSILON):
        raise ValueError(f"Lanelet #{lane.id} 小于最小宽度")
    if math.isfinite(maximum) and max(editor._widest(left, right), editor._widest(right, left)) > maximum + EPSILON:
        raise ValueError(f"Lanelet #{lane.id} 超过最大宽度")


def _validate_new_segments(editor, segments):
    center_ids = editor._centerline_ids()
    for a, b in segments:
        start, end = _xy((a, b))
        x0, y0, x1, y1 = editor._bbox([start, end])
        box = BoundingBox2d(BasicPoint2d(x0, y0), BasicPoint2d(x1, y1))
        for line in editor.map.lineStringLayer.search(box):
            if line.id in center_ids or dict(line.attributes).get("type") in IGNORED_LINE_TYPES:
                continue
            for c, d in pairwise(line):
                other_start, other_end = _xy((c, d))
                shared_node = bool({a.id, b.id} & {c.id, d.id})
                crossing = editor._boundary_segments_cross if shared_node else _seg_intersect_2d
                crosses = crossing(start, end, other_start, other_end)
                if crosses:
                    raise ValueError(f"新增线段与边界 #{line.id} 交叉")


def _geometry(lane, point_paths, *, lane_id=None, boundary_ids=None, attrs=None):
    """Build a Lanelet from travel-ordered paths, preserving each stored orientation."""
    travel = _travel(lane)
    lines = [_replace_line(previous, points, line_id)
             for previous, points, line_id in zip(_bounds(travel), point_paths, boundary_ids or [None, None], strict=True)]
    native = [line.invert() for line in reversed(lines)] if travel.inverted() else lines
    return Lanelet(lane_id or lane.id, *native, dict(lane.attributes) if attrs is None else attrs)


def _replace_line(previous, points, line_id=None):
    flipped = previous.inverted()
    line = LineString3d(line_id or previous.id, list(reversed(points)) if flipped else points,
                        dict(previous.attributes))
    return line.invert() if flipped else line


def _rule_reference(editor, kind, ids):
    if not ids:
        return
    for rule in editor.map.regulatoryElementLayer:
        if any(isinstance(parameter, kind) and parameter.id in ids
               for _, members in rule.parameters.items() for parameter in members):
            raise ValueError(f"所选几何被原生交通规则 #{rule.id} 引用")


def _guard_line_replacement(editor, lines, lane_ids):
    if not lines:
        return
    ids = {line.id for line in lines}
    _rule_reference(editor, (ConstLineString3d, LineString3d), ids)
    for line in lines:
        if any(lane.id not in lane_ids for lane in editor._lanes_using_boundary(line)):
            raise ValueError(f"边界 #{line.id} 被其他车道共享")
        if any(editor.map.areaLayer.findUsages(ref) for ref in (line, line.invert())):
            raise ValueError(f"边界 #{line.id} 被原生区域引用")
        if any(record["linestring_id"] == line.id for record in editor._stop_lines.values()):
            raise ValueError(f"边界 #{line.id} 被停止线引用")
    for lane in editor.map.laneletLayer:
        if lane.centerline.id in ids and lane.id not in lane_ids:
            raise ValueError(f"线段 #{lane.centerline.id} 被其他车道用作中心线")


def _manual_center(editor, lane):
    center = lane.centerline
    if not center.id or center.id in editor._generated_centerline_ids:
        return None
    if not editor.map.lineStringLayer.exists(center.id):
        raise ValueError(f"导入中心线 #{center.id} 未登记到地图")
    stored = editor.map.lineStringLayer[center.id]
    return stored.invert() if stored.inverted() != center.inverted() else stored


def _validate_manual_center(editor, lane, center):
    coords = _xy(center)
    left, right = [_xy(line) for line in _bounds(lane)]
    ring = [*left, *reversed(right), left[0]]
    error = f"导入中心线 #{center.id} 在编辑后的 Lanelet #{lane.id} 中无效"
    if len(coords) < 2 or any(math.dist(a, b) < EPSILON for a, b in pairwise(coords)) or (
        any(not math.isfinite(value) for point in center for value in _xyz(point)) or
        editor._has_self_intersection(coords) or any(not inside(lane, BasicPoint2d(*point)) for point in coords)
    ):
        raise ValueError(error)
    for index, (a, b) in enumerate(pairwise(coords)):
        for c, d in pairwise(ring):
            if not _seg_intersect_2d(a, b, c, d):
                continue
            a_on_edge = _on_segment(*c, *d, *a)
            b_on_edge = _on_segment(*c, *d, *b)
            if (index == 0 and a_on_edge and not b_on_edge or
                index == len(coords) - 2 and b_on_edge and not a_on_edge):
                continue
            raise ValueError(error)


def _replace_lanes(editor, previous, replacements, drop_lines, center_ids, rules, *, manual_centers=None, drop_points=()):
    # Rebuilding refreshes Lanelet2's spatial and inverse-reference indexes together.
    lane_ids = {lane.id for lane in previous}
    _rule_reference(editor, (ConstLanelet, Lanelet), lane_ids)
    manual_centers = manual_centers or {}
    retained_manual_ids = {line.id for line in manual_centers.values()}
    for lane in previous:
        center = _manual_center(editor, lane)
        if center is not None and center.id not in retained_manual_ids and center.id not in drop_lines:
            raise ValueError(f"Lanelet #{lane.id} 的导入中心线无法随此操作保留")
    centers = {lane.centerline.id: lane.centerline for lane in previous
               if lane.centerline.id in editor._generated_centerline_ids}
    _guard_line_replacement(editor, list(centers.values()), lane_ids)
    point_ids = {point.id for center in centers.values() for point in center
                 if all(line.id in centers for line in editor.map.lineStringLayer.findUsages(point))
                 and not editor.map.polygonLayer.findUsages(point) and not dict(point.attributes)}
    for lane in replacements:
        _validate_lane(editor, lane)
        if center_id := center_ids.get(lane.id):
            lane.centerline = editor._calculate_centerline(lane, center_id)
        if manual := manual_centers.get(lane.id):
            _validate_manual_center(editor, lane, manual)
            lane.centerline = manual
        for rule in rules.get(lane.id, ()):
            lane.addRegulatoryElement(rule)
    editor.map = editor._copy_map(exclude_lanelets=lane_ids, exclude_lines=set(drop_lines) | centers.keys(),
                                  exclude_points=point_ids.union(drop_points))
    if any(editor.map.laneletLayer.exists(lane_id) for lane_id in lane_ids):
        raise ValueError("车道仍被其他原生地图要素引用")
    if any(editor.map.lineStringLayer.exists(line_id) for line_id in set(drop_lines) | centers.keys()):
        raise ValueError("边界或中心线仍被其他原生地图要素引用")
    if any(editor.map.pointLayer.exists(point_id) for point_id in drop_points):
        raise ValueError("原接缝节点仍被其他地图要素引用")
    editor._generated_centerline_ids.difference_update(centers)
    for lane in replacements:
        editor.map.add(lane)
    editor._generated_centerline_ids.update(center_ids.values())


def _linked(editor, lane, key):
    opposite = "predecessor" if key == "successor" else "successor"
    explicit = editor.get_lanelet_relations(lane.id)[key]
    reciprocal = [other.id for other in editor.map.laneletLayer if other.id != lane.id and
                  lane.id in editor.get_lanelet_relations(other.id)[opposite]]
    return list(dict.fromkeys([*explicit, *reciprocal]))


def _set_links(editor, lane_id, key, ids):
    editor.set_lanelet_relations(lane_id, ids if key == "predecessor" else None,
                                 ids if key == "successor" else None)


def _change_link(editor, lane_id, key, old_id, new_id):
    if not editor.map.laneletLayer.exists(lane_id):
        raise ValueError(f"拓扑引用的 Lanelet #{lane_id} 不存在")
    current = [item for item in editor.get_lanelet_relations(lane_id)[key] if item != old_id]
    _set_links(editor, lane_id, key, list(dict.fromkeys([*current, new_id])))


def _attach_between(editor, first, second, middle=None):
    _change_link(editor, first.id, "successor", second.id, second.id if middle is None else middle.id)
    _change_link(editor, second.id, "predecessor", first.id, first.id if middle is None else middle.id)
    if middle is not None:
        editor.set_lanelet_relations(middle.id, [first.id], [second.id])


def _join(editor, lanes, _, options):
    first, second = lanes
    if _connected(first, second):
        raise ValueError("两条车道的行驶端点已衔接")
    if any(item != second.id for item in _linked(editor, first, "successor")) or any(
        lane.id not in (first.id, second.id) and _connected(first, lane) for lane in editor.map.laneletLayer
    ):
        raise ValueError("第一条车道的原终点仍连接其他后继")
    if _same_seam(second, first):
        raise ValueError("所选车道的行驶顺序相反")
    original = _bounds(_travel(first))
    _guard_line_replacement(editor, original, {first.id})
    line_ids = {line.id for line in original}
    points = [list(line) for line in original]
    new_segments = []
    drop_points = set()
    for path, target in zip(points, _seam(second, False), strict=True):
        source = path[-1]
        if source.id == target.id:
            continue
        if math.dist(_xyz(source), _xyz(target)) < EPSILON:
            if (dict(source.attributes) or editor.map.polygonLayer.findUsages(source) or
                any(line.id not in line_ids for line in editor.map.lineStringLayer.findUsages(source)) or
                source.id in editor._features or
                any(record.get("point_id") == source.id for record in editor._traffic_lights.values())):
                raise ValueError(f"原接缝节点 #{source.id} 被其他地图要素使用")
            drop_points.add(source.id)
            path[-1] = target
        else:
            new_segments.append((source, target))
            path.append(target)
    _rule_reference(editor, (ConstPoint3d, Point3d), drop_points)
    if new_segments:
        _guard_group_speed(editor, {first.id}, line_ids)
    _validate_new_segments(editor, new_segments)
    joined = _geometry(first, points)
    centers = {first.id: first.centerline.id} if first.centerline.id in editor._generated_centerline_ids else {}
    manual = {}
    if old_center := _manual_center(editor, _travel(first)):
        extended = old_center
        if new_segments:
            _guard_line_replacement(editor, [old_center], {first.id})
            _guard_group_speed(editor, set(), {old_center.id})
            line_ids.add(old_center.id)
            left, right = map(_xyz, _seam(first, True))
            fraction, gap = _across(left, right, _xyz(old_center[-1]))
            if not 0 < fraction < 1 or gap > 0.25:
                raise ValueError(f"导入中心线 #{old_center.id} 未抵达原车道的接缝")
            left, right = map(_xyz, _seam(second, False))
            finish = Point3d(getId(), *_mix(left, right, fraction))
            extended = _replace_line(old_center, [*old_center, finish])
        manual[first.id] = _native_center_orientation(first, extended)
    _replace_lanes(editor, [first], [joined], line_ids, centers, {first.id: first.regulatoryElements},
                   manual_centers=manual, drop_points=drop_points)
    if new_segments:
        _keep_extended_speed_scope(editor, first, joined)
    _attach_between(editor, first, second)
    return "已连接两条车道", joined.id


def _joint_controls(source, target, straight):
    start, finish = _xyz(source[-1]), _xyz(target[0])
    if straight:
        return start, _mix(start, finish, 1 / 3), _mix(start, finish, 2 / 3), finish
    distance = math.dist(start[:2], finish[:2]) / 3
    previous, following = _xyz(source[-2]), _xyz(target[1])
    tangent_a = math.dist(previous[:2], start[:2])
    tangent_b = math.dist(following[:2], finish[:2])
    if min(tangent_a, tangent_b) < EPSILON:
        raise ValueError("连接端点的边界方向无效")
    return start, _mix(start, previous, -distance / tangent_a), _mix(finish, following, -distance / tangent_b), finish


def _bezier(controls, t):
    intermediate = [_mix(a, b, t) for a, b in pairwise(controls)]
    return _mix(_mix(*intermediate[:2], t), _mix(*intermediate[1:], t), t)


def _joint(editor, lanes, _, options):
    first, second = lanes
    if _same_seam(first, second):
        raise ValueError("两条车道的行驶端点已衔接")
    if _same_seam(second, first):
        raise ValueError("所选车道的行驶顺序相反")
    turn = options.get("turn_direction")
    if turn not in ("left", "right", "straight"):
        raise ValueError("请选择直行、左转或右转")
    interval = _metric(options, "interval", "插点间距")
    sources, targets = _bounds(_travel(first)), _bounds(_travel(second))
    controls = [_joint_controls(source, target, turn == "straight")
                for source, target in zip(sources, targets, strict=True)]
    samples = max(math.dist(a[:2], b[:2]) for curve in controls for a, b in pairwise(curve)) * 3 / interval
    if not math.isfinite(samples) or samples > 4096:
        raise ValueError("插点间距过小，连接车道需要过多节点")
    count = max(1, math.ceil(samples))
    paths = [[source[-1], *(Point3d(getId(), *_bezier(curve, index / count)) for index in range(1, count)), target[0]]
             for source, target, curve in zip(sources, targets, controls, strict=True)]
    _validate_new_segments(editor, [segment for path in paths for segment in pairwise(path)])
    bounds = [LineString3d(getId(), points, {"type": "virtual"}) for points in paths]
    joint = Lanelet(getId(), *bounds, {"subtype": "road", "turn_direction": turn})
    _validate_lane(editor, joint)
    editor.map.add(joint)
    _attach_between(editor, first, second, joint)
    return "已创建连接车道", joint.id


def _set_point(proposals, point, xyz):
    if not all(map(math.isfinite, xyz)):
        raise ValueError(f"节点 #{point.id} 的候选坐标无效")
    previous = proposals.setdefault(point.id, (point, xyz))[1]
    if math.dist(previous, xyz) > EPSILON:
        raise ValueError(f"共享节点 #{point.id} 收到了不一致的移动坐标")


def _guard_topology_gaps(editor, touched_ids, point_changes):
    relations = editor.get_all_relations()
    edges = {(entry["id"], target) for entry in relations for target in entry["successor"]}
    edges.update((source, entry["id"]) for entry in relations for source in entry["predecessor"])
    layer = editor.map.laneletLayer
    for source, target in edges:
        if not {source, target}.intersection(touched_ids) or not all(layer.exists(i) for i in (source, target)):
            continue
        for a, b in zip(_seam(layer[source], True), _seam(layer[target], False), strict=True):
            before = math.dist(_xyz(a), _xyz(b))
            after = math.dist(point_changes.get(a.id, (a, _xyz(a)))[1], point_changes.get(b.id, (b, _xyz(b)))[1])
            if after > max(before, 0.25) + EPSILON:
                raise ValueError(f"操作会拉开 Lanelet #{source} 与 #{target} 的拓扑接缝")


def _move_points(editor, proposals):
    changed = {point_id: (point, xyz) for point_id, (point, xyz) in proposals.items()
               if math.dist(_xyz(point), xyz) > EPSILON}
    if not changed:
        raise ValueError("车道边界坐标未变化")
    _rule_reference(editor, (ConstPoint3d, Point3d), changed.keys())
    lines = {line.id: line for point, _ in changed.values() for line in editor.map.lineStringLayer.findUsages(point)}
    lanes = {lane.id: lane for line in lines.values() for lane in editor._lanes_using_boundary(line)}
    _rule_reference(editor, (ConstLineString3d, LineString3d), lines.keys())
    centers_in_map = editor._centerline_ids()
    for point, _ in changed.values():
        if dict(point.attributes).get("anchor") == "yes" or editor.map.polygonLayer.findUsages(point):
            raise ValueError(f"节点 #{point.id} 是地图要素的固定锚点")
        if any(record.get("point_id") == point.id for record in editor._traffic_lights.values()):
            raise ValueError(f"节点 #{point.id} 用作信号灯位置")
    for line in lines.values():
        if line.id in centers_in_map or dict(line.attributes).get("type") in IGNORED_LINE_TYPES:
            raise ValueError(f"节点被独立中心线或地图要素 #{line.id} 引用")
        if any(editor.map.areaLayer.findUsages(ref) for ref in (line, line.invert())):
            raise ValueError(f"节点被原生区域边界 #{line.id} 引用")
    _guard_topology_gaps(editor, lanes.keys(), changed)
    changes = {line_id: (_xy(line), [changed[point.id][1][:2] if point.id in changed else (point.x, point.y)
                                    for point in line]) for line_id, line in lines.items()}
    editor._validate_boundary_changes({key: change for key, change in changes.items() if change[0] != change[1]},
                                      lanes.values())
    for point, (x, y, z) in changed.values():
        point.x, point.y, point.z = x, y, z
    replacements = [Lanelet(lane.id, *_bounds(lane), dict(lane.attributes)) for lane in lanes.values()]
    centers = {lane.id: lane.centerline.id for lane in lanes.values()
               if lane.centerline.id in editor._generated_centerline_ids}
    manual = {lane.id: center for lane in lanes.values() if (center := _manual_center(editor, lane)) is not None}
    rules = {lane.id: lane.regulatoryElements for lane in lanes.values()}
    _replace_lanes(editor, list(lanes.values()), replacements, set(), centers, rules, manual_centers=manual)


def _straighten(editor, lanes, _, options):
    lane, = lanes
    proposals = {}
    for line in _bounds(lane):
        points = list(line)
        length = _length(points)
        if length < EPSILON:
            raise ValueError("边界长度不足")
        station = 0.0
        _set_point(proposals, points[0], _xyz(points[0]))
        for previous, point in pairwise(points):
            station += math.dist(_xyz(previous)[:2], _xyz(point)[:2])
            xyz = _xyz(point) if point.id == points[-1].id else _mix(_xyz(points[0]), _xyz(points[-1]), station / length)
            _set_point(proposals, point, xyz)
    _move_points(editor, proposals)
    return "已拉直车道", lane.id


def _width(editor, lanes, _, options):
    lane, = lanes
    width = _metric(options, "width", "车道宽度")
    baseline = options.get("baseline")
    anchors = {"left": 0.0, "centerline": 0.5, "right": 1.0}
    if not isinstance(baseline, str) or baseline not in anchors:
        raise ValueError("请选择左边界、中心线或右边界为基准")
    left, right = _bounds(_travel(lane))
    if len(left) != len(right):
        raise ValueError("左右边界须有相同数量的节点")
    proposals = {}
    anchor = anchors[baseline]
    # A center sampled at different stations cannot be paired with individual side vertices.
    manual = _manual_center(editor, _travel(lane)) if baseline == "centerline" else None
    aligned = manual is not None and len(manual) == len(left) and all(
        0 < fraction < 1 and gap < EPSILON for fraction, gap in (
            _across(_xyz(a), _xyz(b), _xyz(c)) for a, b, c in zip(left, right, manual, strict=True)
        )
    )
    for index, (a, b) in enumerate(zip(left, right, strict=True)):
        start, end = _xyz(a), _xyz(b)
        old_width = math.dist(start[:2], end[:2])
        if old_width < EPSILON:
            raise ValueError("边界对应节点重合，无法确定宽度方向")
        scale = width / old_width
        if aligned:
            origin = _xyz(manual[index])
            offsets = [(q - p) * scale / 2 for p, q in zip(start, end, strict=True)]
            moved_left = tuple(value - offset for value, offset in zip(origin, offsets, strict=True))
            moved_right = tuple(value + offset for value, offset in zip(origin, offsets, strict=True))
        else:
            moved_left = _mix(start, end, anchor * (1 - scale))
            moved_right = _mix(start, end, anchor + (1 - anchor) * scale)
        _set_point(proposals, a, moved_left)
        _set_point(proposals, b, moved_right)
    _move_points(editor, proposals)
    return "已调整车道宽度", lane.id


def _merged_attributes(first, second, description, *, exclude=()):
    result = {key: value for key, value in dict(first.attributes).items() if key not in exclude}
    for key, value in dict(second.attributes).items():
        if key in exclude:
            continue
        if key in result and result[key] != value:
            raise ValueError(f"{description}的属性 {key} 不一致")
        result[key] = value
    return result


def _mapped(ids, replacements):
    return list(dict.fromkeys(new_id for old_id in ids for new_id in replacements.get(old_id, (old_id,))))


def _align_road_group(group, lane_map, bound_map):
    lane_ids = _mapped(group.lanelet_ids, lane_map)
    boundary_ids = _mapped(group.boundary_ids, bound_map)
    reference = group.reference_boundary_id
    reference_ids = _mapped([reference], bound_map)
    if len(reference_ids) != 1:
        raise ValueError("分割边界是道路组的里程基准")
    return group.model_copy(update={"lanelet_ids": lane_ids, "boundary_ids": boundary_ids,
                                    "reference_boundary_id": reference_ids[0]})


def _guard_group_speed(editor, affected_lanes, affected_lines):
    for feature in editor._features.values():
        if not isinstance(feature, hd.SpeedLimit) or feature.scope != "road_group":
            continue
        group = editor._features[feature.target_id]
        if (group.reference_boundary_id in affected_lines or
            group.reference_boundary_id is None and group.lanelet_ids[0] in affected_lanes):
            raise ValueError(f"操作会更改道路组 #{feature.target_id} 的限速里程基准")


def _rule_positions(rule):
    return [_xyz(point) for role, members in rule.parameters.items() if role == "ref_line"
            for line in members if isinstance(line, (LineString3d, ConstLineString3d)) for point in line]


def _unique_rules(lanes):
    return {rule.id: rule for lane in lanes for rule in lane.regulatoryElements}


def _remap_legacy(editor, lane_map):
    for records in (editor._traffic_lights, editor._stop_lines):
        for record in records.values():
            if record["lanelet_id"] in lane_map:
                record["lanelet_id"] = lane_map[record["lanelet_id"]][0]
    for record in editor._regulatory_elements.values():
        record["lanelet_ids"] = _mapped(record["lanelet_ids"], lane_map)


def _keep_extended_speed_scope(editor, original, extended):
    for feature_id, feature in editor._features.items():
        if not isinstance(feature, hd.SpeedLimit) or feature.scope != "lanelet" or feature.target_id != original.id:
            continue
        old_length = _length(original.centerline)
        old_ends = [_xyz(original.centerline[index]) for index in (0, -1)]
        (start_gap, offset), (end_gap, end) = (_arc_projection(extended.centerline, xyz) for xyz in old_ends)
        if max(start_gap, end_gap, abs(end - offset - old_length)) > 0.01:
            raise ValueError(f"延长后的中心线里程与限速 #{feature_id} 无法对齐")
        stop = end if feature.end is None else min(end, offset + feature.end)
        editor._features[feature_id] = feature.model_copy(update={"start": offset + feature.start, "end": stop})


def _merge_features(editor, first, second, merged, bound_map):
    lane_map = {second.id: (first.id,)}
    features = {}
    station_lanes = [first, second] if not _travel(first).inverted() else [second, first]
    lengths = {lane.id: _length(lane.centerline) for lane in station_lanes}
    for feature_id, feature in editor._features.items():
        if isinstance(feature, hd.RoadGroup):
            if (first.id in feature.lanelet_ids) != (second.id in feature.lanelet_ids):
                raise ValueError(f"两条车道在道路组 #{feature_id} 中的归属不同")
            features[feature_id] = _align_road_group(feature, lane_map, bound_map)
            continue
        if isinstance(feature, hd.SpeedLimit):
            if feature.scope == "lanelet" and feature.target_id in (first.id, second.id):
                if abs(_length(merged.centerline) - sum(lengths.values())) > 0.01:
                    raise ValueError(f"合并后的中心线里程与限速 #{feature_id} 无法对齐")
                offset = 0 if feature.target_id == station_lanes[0].id else lengths[station_lanes[0].id]
                end = feature.end if feature.end is not None else lengths[feature.target_id]
                feature = feature.model_copy(update={"target_id": first.id, "start": offset + feature.start,
                                                     "end": min(offset + end, _length(merged.centerline))})
        else:
            updates = {"lanelet_ids": _mapped(feature.lanelet_ids, lane_map)}
            if isinstance(feature, hd.AreaFeature):
                updates["connections"] = [item.model_copy(update={
                    key: first.id for key in ("incoming_id", "connecting_id", "outgoing_id")
                    if getattr(item, key) == second.id
                }) for item in feature.connections]
            feature = feature.model_copy(update=updates)
        features[feature_id] = feature
    editor._features = features


def _unify(editor, lanes, _, options):
    first, second = lanes
    if not _connected(first, second):
        if not _connected(second, first):
            raise ValueError("两条车道须共享行驶接缝的左右端点")
        first, second = second, first
        lanes = (first, second)
    if _travel(first).inverted() != _travel(second).inverted():
        raise ValueError("两条车道的方向属性不一致")
    lane_ids = {first.id, second.id}
    if set(_linked(editor, first, "successor")) - {second.id} or set(_linked(editor, second, "predecessor")) - {first.id}:
        raise ValueError("两条车道的连接处有其他前驱或后继")
    predecessors = _linked(editor, first, "predecessor")
    successors = _linked(editor, second, "successor")
    if lane_ids.intersection([*predecessors, *successors]) or any(
        other.id not in lane_ids and (_connected(first, other) or _connected(other, second))
        for other in editor.map.laneletLayer
    ):
        raise ValueError("合并会改变连接处的其他行驶关系")
    first_bounds, second_bounds = (_bounds(_travel(lane)) for lane in lanes)
    if len({line.id for line in (*first_bounds, *second_bounds)}) != 4:
        raise ValueError("待合并的车道须使用不同边界")
    _guard_line_replacement(editor, (*first_bounds, *second_bounds), lane_ids)
    drop_lines = {line.id for line in (*first_bounds, *second_bounds)}
    _guard_group_speed(editor, lane_ids, drop_lines)
    attrs = _merged_attributes(first, second, "两条车道", exclude=TOPOLOGY | {"direction"})
    if direction := dict(first.attributes).get("direction"):
        attrs["direction"] = direction
    paths = [[*a, *list(b)[1:]] for a, b in zip(first_bounds, second_bounds, strict=True)]
    merged = _geometry(first, paths, attrs=attrs)
    for output, a, b in zip(_bounds(_travel(merged)), first_bounds, second_bounds, strict=True):
        output.attributes = _merged_attributes(a, b, "对应边界")
    rules = _unique_rules(lanes)
    common = {rule.id for rule in first.regulatoryElements} & {rule.id for rule in second.regulatoryElements}
    if any(rule_id not in common and not _rule_positions(rule) for rule_id, rule in rules.items()):
        raise ValueError("两条车道含不同适用范围的原生交通规则")
    bound_map = {b.id: (a.id,) for a, b in zip(first_bounds, second_bounds, strict=True)}
    manuals = [_manual_center(editor, _travel(lane)) for lane in lanes]
    generated = next((lane.centerline.id for lane in lanes if lane.centerline.id in editor._generated_centerline_ids), None)
    manual_centers = {}
    if any(center is not None for center in manuals):
        first_center, second_center = manuals
        if (first_center is None or second_center is None or first_center.id == second_center.id or
            first_center[-1].id != second_center[0].id):
            raise ValueError("两条车道的导入中心线须共享连续接缝，才能保留原始几何")
        _guard_line_replacement(editor, [first_center, second_center], lane_ids)
        _guard_group_speed(editor, set(), {first_center.id, second_center.id})
        drop_lines.update((first_center.id, second_center.id))
        merged_center = _replace_line(first_center, [*first_center, *list(second_center)[1:]])
        merged_center.attributes = _merged_attributes(first_center, second_center, "两条导入中心线")
        manual_centers[merged.id] = _native_center_orientation(first, merged_center)
        bound_map[second_center.id] = (first_center.id,)
    _replace_lanes(editor, lanes, [merged], drop_lines, {merged.id: generated} if generated else {},
                   {merged.id: list(rules.values())}, manual_centers=manual_centers)
    editor.set_lanelet_relations(merged.id, predecessors, successors)
    for lane_id in predecessors:
        _change_link(editor, lane_id, "successor", first.id, merged.id)
    for lane_id in successors:
        _change_link(editor, lane_id, "predecessor", second.id, merged.id)
    _remap_legacy(editor, {second.id: (first.id,)})
    _merge_features(editor, first, second, merged, bound_map)
    return "已合并两条车道", merged.id


def _arc_projection(line, position):
    station = 0.0
    best = math.inf, 0.0
    px, py, _ = position
    for a, b in pairwise(line):
        dx, dy = b.x - a.x, b.y - a.y
        segment_length = math.hypot(dx, dy)
        if segment_length < EPSILON:
            continue
        fraction = min(1, max(0, ((px - a.x) * dx + (py - a.y) * dy) / segment_length ** 2))
        distance = math.hypot(px - a.x - fraction * dx, py - a.y - fraction * dy)
        best = min(best, (distance, station + segment_length * fraction))
        station += segment_length
    return best


def _split_location(sections, coordinates, label):
    assigned = set()
    for position in coordinates:
        before, after = (_arc_projection(lane.centerline, position)[0] for lane in sections)
        if abs(before - after) > EPSILON:
            assigned.add(sections[0].id if before < after else sections[1].id)
    if len(assigned) != 1:
        raise ValueError(f"无法确定{label}归属分割后的哪段车道")
    return assigned.pop()


def _split_legacy(editor, old_id, sections, native_assignments):
    for record in editor._traffic_lights.values():
        if record["lanelet_id"] == old_id:
            # A controlled vehicle lane is identified by the stop line, not the offset pole.
            stops = {feature.stop_line_id for feature in editor._features.values()
                     if isinstance(feature, hd.SignalControl) and feature.signal_id == record["id"]
                     and old_id in feature.lanelet_ids and feature.stop_line_id is not None}
            positions = [_xyz(p) for stop_id in stops
                         for p in editor.map.lineStringLayer[editor._stop_lines[stop_id]["linestring_id"]]]
            record["lanelet_id"] = _split_location(sections, positions or [record["position"]], f"信号灯 #{record['id']}")
    for record in editor._stop_lines.values():
        if record["lanelet_id"] == old_id:
            positions = [_xyz(p) for p in editor.map.lineStringLayer[record["linestring_id"]]]
            record["lanelet_id"] = _split_location(sections, positions, f"停止线 #{record['id']}")
    for rule_id, record in editor._regulatory_elements.items():
        if old_id in record["lanelet_ids"]:
            if rule_id not in native_assignments:
                raise ValueError(f"交通规则 #{rule_id} 未指定分割后的适用车道")
            record["lanelet_ids"] = _mapped(record["lanelet_ids"], {old_id: (native_assignments[rule_id],)})


def _split_speed(feature_id, feature, original, sections, cut, referenced):
    ordered = sections[::-1] if _travel(original).inverted() else sections
    first, second = ordered
    length = _length(original.centerline)
    _, seam = _arc_projection(original.centerline, cut)
    new_lengths = [_length(piece.centerline) for piece in ordered]
    if max(abs(new_lengths[0] - seam), abs(new_lengths[1] - (length - seam))) > 0.01:
        raise ValueError(f"分割后的中心线里程与限速 #{feature_id} 无法对齐")
    end = feature.end if feature.end is not None else length
    if end <= seam + EPSILON:
        return {feature_id: feature.model_copy(update={"target_id": first.id, "end": min(end, new_lengths[0])})}
    trailing = feature.model_copy(update={"target_id": second.id, "start": max(0, feature.start - seam),
                                         "end": min(end - seam, new_lengths[1]) if feature.end is not None else None})
    if feature.start >= seam - EPSILON:
        return {feature_id: trailing}
    if referenced:
        raise ValueError(f"跨过切分点的限速 #{feature_id} 仍被交通标志引用")
    return {feature_id: feature.model_copy(update={"target_id": first.id, "end": min(seam, new_lengths[0])}),
            getId(): trailing}


def _split_features(editor, original, sections, cut, bound_map):
    old_id = original.id
    section_ids = tuple(lane.id for lane in sections)
    lane_map = {old_id: section_ids}
    features = {}
    referenced_rules = {item.rule_id for item in editor._features.values() if isinstance(item, hd.PointFeature)}
    for feature_id, feature in editor._features.items():
        if isinstance(feature, hd.SpeedLimit) and feature.scope == "lanelet" and feature.target_id == old_id:
            features.update(_split_speed(feature_id, feature, original, sections, cut, feature_id in referenced_rules))
            continue
        if isinstance(feature, hd.RoadGroup):
            feature = _align_road_group(feature, lane_map, bound_map)
        elif isinstance(feature, hd.AreaFeature) and hd.references(feature, "lanelet", old_id):
            connections = []
            for item in feature.connections:
                if item.connecting_id == old_id:
                    raise ValueError(f"车道是路口 #{feature_id} 的连接段，分割后无法保留原连接")
                connections.append(item.model_copy(update={
                    "incoming_id": section_ids[1] if item.incoming_id == old_id else item.incoming_id,
                    "outgoing_id": section_ids[0] if item.outgoing_id == old_id else item.outgoing_id,
                }))
            feature = feature.model_copy(update={"lanelet_ids": _mapped(feature.lanelet_ids, lane_map),
                                                 "connections": connections})
        elif isinstance(feature, (hd.PointFeature, hd.SignalControl)) and old_id in feature.lanelet_ids:
            if isinstance(feature, hd.SignalControl):
                stop = editor._stop_lines[feature.stop_line_id]
                coordinates = [_xyz(p) for p in editor.map.lineStringLayer[stop["linestring_id"]]]
            else:
                coordinates = [feature.position]
            assigned = _split_location(sections, coordinates, f"要素 #{feature_id}")
            feature = feature.model_copy(update={"lanelet_ids": _mapped(feature.lanelet_ids, {old_id: (assigned,)})})
        features[feature_id] = feature
    editor._features = features


def _partition_manual_center(center, seam_edges):
    c, d = seam_edges
    sx, sy = d[0] - c[0], d[1] - c[1]
    points = list(center)
    sites = set()
    for index, (a, b) in enumerate(pairwise(_xy(points))):
        if not _seg_intersect_2d(a, b, c, d):
            continue
        rx, ry = b[0] - a[0], b[1] - a[1]
        divisor = rx * sy - ry * sx
        if abs(divisor) <= EPSILON ** 2:
            raise ValueError(f"导入中心线 #{center.id} 与切分线重合")
        fraction = ((c[0] - a[0]) * sy - (c[1] - a[1]) * sx) / divisor
        if abs(fraction) < EPSILON:
            sites.add(float(index))
        elif abs(fraction - 1) < EPSILON:
            sites.add(float(index + 1))
        else:
            sites.add(index + fraction)
    if len(sites) != 1:
        raise ValueError(f"切分线须与导入中心线 #{center.id} 相交一次")
    position = sites.pop()
    if not 0 < position < len(points) - 1:
        raise ValueError(f"切分线不能落在导入中心线 #{center.id} 的端点")
    index = int(position)
    if position != index:
        index += 1
        point = Point3d(getId(), *_mix(_xyz(points[index - 1]), _xyz(points[index]), position - int(position)))
        points.insert(index, point)
    return points[:index + 1], points[index:]


def _split(editor, lanes, node_ids, options):
    lane, = lanes
    bounds = _bounds(_travel(lane))
    paths = [list(line) for line in bounds]
    cuts = [[index for index, point in enumerate(path[1:-1], start=1) if point.id in node_ids] for path in paths]
    if any(len(indices) != 1 for indices in cuts) or len({path[i[0]].id for path, i in zip(paths, cuts, strict=True)}) != 2:
        raise ValueError("须在左右边界各选择一个不同的内部节点")
    left_cut, right_cut = (indices[0] for indices in cuts)
    left, right = paths
    _guard_line_replacement(editor, bounds, {lane.id})
    _guard_group_speed(editor, {lane.id}, {line.id for line in bounds})
    attrs = {key: value for key, value in dict(lane.attributes).items() if key not in TOPOLOGY}
    first = _geometry(lane, [left[:left_cut + 1], right[:right_cut + 1]], attrs=attrs)
    new_bounds = [getId(), getId()]
    second = _geometry(lane, [left[left_cut:], right[right_cut:]], lane_id=getId(), boundary_ids=new_bounds, attrs=attrs)
    predecessors = _linked(editor, lane, "predecessor")
    successors = _linked(editor, lane, "successor")
    if lane.id in [*predecessors, *successors]:
        raise ValueError("须先修正车道的自引用拓扑")
    sections = first, second
    section_ends = _xyz(left[left_cut]), _xyz(right[right_cut])
    cut = _mix(*section_ends, 0.5)
    generated = lane.centerline.id in editor._generated_centerline_ids
    centers = {first.id: lane.centerline.id, second.id: getId()} if generated else {}
    drop_lines = {line.id for line in bounds}
    bound_map = {line.id: (line.id, new_id) for line, new_id in zip(bounds, new_bounds, strict=True)}
    manuals = {}
    if center := _manual_center(editor, _travel(lane)):
        _guard_line_replacement(editor, [center], {lane.id})
        _guard_group_speed(editor, set(), {center.id})
        drop_lines.add(center.id)
        front, rear = _partition_manual_center(center, [position[:2] for position in section_ends])
        cut = _xyz(front[-1])
        new_center_id = getId()
        bound_map[center.id] = (center.id, new_center_id)
        for piece, points, line_id in zip(sections, (front, rear), (center.id, new_center_id), strict=True):
            line_ref = _native_center_orientation(lane, _replace_line(center, points, line_id))
            piece.centerline = manuals[piece.id] = line_ref
    rule_assignments = {rule.id: _split_location(sections, _rule_positions(rule), f"原生交通规则 #{rule.id}")
                        for rule in lane.regulatoryElements}
    rules = {piece.id: [rule for rule in lane.regulatoryElements if rule_assignments[rule.id] == piece.id]
             for piece in sections}
    _replace_lanes(editor, [lane], sections, drop_lines, centers, rules, manual_centers=manuals)
    editor.set_lanelet_relations(first.id, predecessors, [second.id])
    editor.set_lanelet_relations(second.id, [first.id], successors)
    for lane_id in predecessors:
        _change_link(editor, lane_id, "successor", lane.id, first.id)
    for lane_id in successors:
        _change_link(editor, lane_id, "predecessor", lane.id, second.id)
    _split_legacy(editor, lane.id, sections, rule_assignments)
    _split_features(editor, lane, sections, cut, bound_map)
    return "已分割车道", second.id


_COMMANDS = {
    "join_lanelets": (_join, ("lanelet", "lanelet")),
    "add_joint_lanelet": (_joint, ("lanelet", "lanelet")),
    "unify_lanelets": (_unify, ("lanelet", "lanelet")),
    "split_lanelet": (_split, ("point", "point", "lanelet")),
    "straighten_lanelet": (_straighten, ("lanelet",)),
    "change_lanelet_width": (_width, ("lanelet",)),
}


def apply_lanelet_command(editor: Lanelet2Service, command: str, selection: list[dict], options: dict) -> dict:
    """Apply a command to a disposable candidate. The caller commits it only on success."""
    if editor.map is None:
        raise ValueError("Lanelet2 地图不可用")
    if command not in _COMMANDS:
        raise ValueError("不支持的车道命令")
    operation, expected_selection = _COMMANDS[command]
    if tuple(item.get("kind") for item in selection) != expected_selection or any(
        type(item.get("id")) is not int for item in selection
    ):
        raise ValueError("所选对象的类型、数量或顺序不符合车道命令")
    if len(set((item["kind"], item["id"]) for item in selection)) != len(selection):
        raise ValueError("请依次选择不同的地图对象")
    lanes, point_ids = [], []
    for item in selection:
        item_id = item["id"]
        if item["kind"] == "lanelet":
            if not editor.map.laneletLayer.exists(item_id):
                raise KeyError(f"Lanelet #{item_id} 不存在")
            lane = editor.map.laneletLayer[item_id]
            _validate_lane(editor, lane)
            lanes.append(lane)
        else:
            if not editor.map.pointLayer.exists(item_id):
                raise KeyError(f"节点 #{item_id} 不存在")
            point_ids.append(item_id)
    message, target_id = operation(editor, lanes, point_ids, options)
    editor._check_feature_links(editor._features)
    return {"message": message, "target": {"kind": "lanelet", "id": target_id}}
