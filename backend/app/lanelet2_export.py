"""Build a separate Lanelet2 map with native speed and signal rules."""

from __future__ import annotations

from itertools import count
import math

from .opendrive_export import ExportGeometryError, Path, xyz

EPSILON = 1e-7


def build_lanelet2(snapshot):
    from lanelet2 import traffic_rules, routing
    from lanelet2.core import Lanelet, LaneletMap, LineString3d, Point3d, SpeedLimit, TrafficLight, TrafficSignsWithType
    from .lanelet2_service import Lanelet2Service

    document = snapshot["document"]
    frame = document["project_frame"]
    editor = Lanelet2Service(frame["lat"], frame["lon"], frame["alt"])
    editor.set_origin(frame["lat"], frame["lon"], frame["alt"], frame["projector"])
    editor._load_document(document)

    max_id = max((primitive.id for layer in (editor.map.pointLayer, editor.map.lineStringLayer, editor.map.areaLayer,
                                             editor.map.laneletLayer, editor.map.polygonLayer) for primitive in layer), default=0)
    max_id = max([max_id, *(record["id"] for layer in ("features", "traffic_lights", "stop_lines")
                           for record in document.get(layer, []))])
    ids = count(max_id + 1)
    native = LaneletMap()
    source_lanes = {lane.id: lane for lane in editor.map.laneletLayer}
    features = document.get("features", [])
    groups = {item["id"]: item for item in features if item["kind"] == "road_group"}
    lane_group = {lane: group_id for group_id, group in groups.items() for lane in group["lanelet_ids"]}
    speed_rules = [item for item in features if item["kind"] == "speed_limit"]
    bounds = {}
    lengths = {}
    for lane_id, lane in source_lanes.items():
        bounds[lane_id] = (lane.leftBound, lane.rightBound)
        lengths[lane_id] = Path([(p.x, p.y, p.z) for p in lane.centerline]).length
    cuts = {lane_id: {0.0, 1.0} for lane_id in source_lanes}
    speed_intervals = {lane_id: [] for lane_id in source_lanes}
    for rule in speed_rules:
        if rule["scope"] == "lanelet":
            affected = [rule["target_id"]]
            length = lengths[affected[0]]
        else:
            group = groups[rule["target_id"]]
            affected = group["lanelet_ids"]
            reference_id = group.get("reference_boundary_id")
            if reference_id is None:
                length = lengths[affected[0]]
            else:
                line = editor.map.lineStringLayer[reference_id]
                length = Path([(p.x, p.y, p.z) for p in line]).length
        for lane_id in affected:
            direction = dict(source_lanes[lane_id].attributes).get("direction", "forward")
            if rule["direction"] not in {direction, "both"}:
                continue
            start = min(1.0, rule["start"] / length)
            stop = min(1.0, rule["end"] / length) if rule["end"] is not None else 1.0
            speed_intervals[lane_id].append((start, stop, rule))
            cuts[lane_id].update((start, stop))
    for group in groups.values():
        stations = set.union(*(cuts[lane_id] for lane_id in group["lanelet_ids"]))
        for lane_id in group["lanelet_ids"]:
            cuts[lane_id] = stations

    parent = {}
    required = set()
    forbidden = set()

    def representative(node):
        if node not in parent:
            return node
        parent[node] = representative(parent[node])
        return parent[node]

    def endpoints(lane_id, at_end):
        lane = source_lanes[lane_id]
        if dict(lane.attributes).get("direction") == "backward":
            lane = lane.invert()
        index = -1 if at_end else 0
        return lane.leftBound[index], lane.rightBound[index]

    explicit = set()
    for record in features:
        if record["kind"] == "junction":
            for movement in record["connections"]:
                pair_a = movement["incoming_id"], movement["connecting_id"]
                pair_b = movement["connecting_id"], movement["outgoing_id"]
                explicit.update((pair_a[0], pair_b[0]))
                if movement["allowed"]:
                    required.update((pair_a, pair_b))
                else:
                    forbidden.add(pair_b)
    for lane_id, lane in source_lanes.items():
        if lane_id in explicit:
            continue
        for value in dict(lane.attributes).get("successor", "").split(","):
            if value.strip():
                required.add((lane_id, int(value)))
    forbidden -= required
    for source, target in sorted(required):
        if target not in source_lanes:
            raise ExportGeometryError(f"Lanelet #{source} 的后继 #{target} 不存在")
        for before, after in zip(endpoints(source, True), endpoints(target, False), strict=True):
            if math.dist((before.x, before.y, before.z), (after.x, after.y, after.z)) > 0.25:
                raise ExportGeometryError(f"Lanelet #{source} 与 #{target} 的端点超出 0.25 m 接缝容差")
            key_a, key_b = representative(before.id), representative(after.id)
            if key_a != key_b:
                parent[key_b] = key_a

    cached_points = {}
    cached_lines = {}

    def point_at(line, path, fraction):
        station = fraction * path.length
        for index, value in enumerate(path.stations):
            if abs(value - station) <= EPSILON:
                origin = line[index]
                key = representative(origin.id)
                if key not in cached_points:
                    original = editor.map.pointLayer[key]
                    cached_points[key] = Point3d(key, original.x, original.y, original.z, dict(original.attributes))
                return cached_points[key]
        signature = line.id, round(fraction, 12)
        if signature not in cached_points:
            cached_points[signature] = Point3d(next(ids), *path.interpolate(station))
        return cached_points[signature]

    def cut(line, start, end):
        inverted = line.inverted()
        if inverted:
            start, end = 1 - end, 1 - start
            line = line.invert()
        signature = line.id, round(start, 12), round(end, 12)
        if signature not in cached_lines:
            path = Path([(p.x, p.y, p.z) for p in line])
            fractions = [start, *(s / path.length for s in path.stations
                                   if start + EPSILON < s / path.length < end - EPSILON), end]
            points = [point_at(line, path, fraction) for fraction in fractions]
            attributes = dict(line.attributes)
            if next((name for name in ("road", "lane") if name in attributes.get("boundary_roles", "").split(",")), None):
                attributes["lanelet_editor_source_id"] = str(line.id)
            cached_lines[signature] = LineString3d(line.id if start == 0 and end == 1 else next(ids), points, attributes)
        result = cached_lines[signature]
        return result.invert() if inverted else result

    converted = {}
    expected_speeds = {}
    for lane_id, lane in source_lanes.items():
        stations = []
        for station in sorted(cuts[lane_id]):
            if not stations or station - stations[-1] > EPSILON:
                stations.append(station)
        stations[-1] = 1.0
        source_attrs = dict(lane.attributes)
        direction = source_attrs.get("direction", "forward")
        source_attrs.pop("predecessor", None)
        source_attrs.pop("successor", None)
        source_attrs["one_way"] = "yes"
        if lane_id in lane_group:
            source_attrs["lanelet_editor_road_group"] = str(lane_group[lane_id])
        pieces = []
        for index, (start, end) in enumerate(zip(stations, stations[1:])):
            segment_id = lane_id if index == 0 else next(ids)
            left, right = (cut(line, start, end) for line in bounds[lane_id])
            attrs = {**source_attrs, "lanelet_editor_source_id": str(lane_id)}
            # Make direction native so downstream routing follows the editor.
            if direction == "backward":
                left, right = right.invert(), left.invert()
            segment = Lanelet(segment_id, left, right, attrs)
            if lane.centerline.id:
                center = cut(lane.centerline, start, end)
                if direction == "backward":
                    center = center.invert()
                # OSM stores a way's point order once, without an orientation on the relation member.
                if center.inverted():
                    center = LineString3d(next(ids), list(center), dict(center.attributes))
                segment.centerline = center
            middle = (start + end) / 2
            candidates = [rule for a, b, rule in speed_intervals[lane_id] if a <= middle < b]
            if candidates:
                chosen = min(candidates, key=lambda rule: (rule["scope"] != "lanelet", rule["id"]))
                speed = SpeedLimit(next(ids), {"sign_type": f"{chosen['value']} {chosen['unit']}"},
                                   TrafficSignsWithType([], ""))
                speed.attributes["subtype"] = "speed_limit"
                segment.addRegulatoryElement(speed)
                expected_speeds[segment_id] = chosen["value"] * {"km/h": 1.0, "m/s": 3.6, "mph": 1.609344}[chosen["unit"]]
            native.add(segment)
            pieces.append(segment)
        converted[lane_id] = list(reversed(pieces)) if direction == "backward" else pieces

    lane_bound_ids = {line.id for pair in bounds.values() for line in pair}
    lane_bound_ids.update(lane.centerline.id for lane in source_lanes.values() if lane.centerline.id)
    for line in editor.map.lineStringLayer:
        if line.id not in lane_bound_ids:
            native.add(line)
    for area in editor.map.areaLayer:
        native.add(area)
    for polygon in editor.map.polygonLayer:
        native.add(polygon)
    for point in editor.map.pointLayer:
        if not native.pointLayer.exists(point.id):
            native.add(point)

    original_signals = {item["id"]: item for item in document["traffic_lights"]}
    stop_lines = {item["id"]: item for item in document["stop_lines"]}
    signal_rules = {}
    for record in features:
        if record["kind"] != "signal_control":
            continue
        light = original_signals[record["signal_id"]]
        x, y, z = light["position"]
        yaw = light["orientation"][0]
        dx, dy = 0.15 * math.sin(yaw), 0.15 * math.cos(yaw)
        lamp = LineString3d(next(ids), [Point3d(next(ids), x - dx, y + dy, z), Point3d(next(ids), x + dx, y - dy, z)],
                           {"type": "traffic_light", "lanelet_editor_source_id": str(light["id"])})
        if record["stop_line_id"] is not None:
            line_id = stop_lines[record["stop_line_id"]]["linestring_id"]
            stop_line = native.lineStringLayer[line_id]
        else:
            stop_line = None
        rule = (TrafficLight(next(ids), {}, [lamp], stop_line) if stop_line is not None
                else TrafficLight(next(ids), {}, [lamp]))
        native.add(lamp)
        native.add(rule)
        if record["crosswalk_id"] is not None:
            area = native.areaLayer[record["crosswalk_id"]]
            area.addRegulatoryElement(rule)
            native.add(area)
        for lane_id in record["lanelet_ids"]:
            # The governed section is the one nearest the stop line.
            midpoint = list(stop_line)
            position = tuple(sum(getattr(point, axis) for point in midpoint) / len(midpoint) for axis in "xyz")
            section = min(converted[lane_id], key=lambda lane: min(math.dist(position, (p.x, p.y, p.z)) for p in lane.centerline))
            section.addRegulatoryElement(rule)
            native.add(section)
        signal_rules[record["id"]] = rule.id

    rules = traffic_rules.create("de", "vehicle")
    graph = routing.RoutingGraph(native, rules)
    for source, target in required | forbidden:
        adjacent = {lane.id for lane in graph.following(converted[source][-1])}
        present = converted[target][0].id in adjacent
        if present != ((source, target) in required):
            raise ExportGeometryError(f"Lanelet2 路由无法表达 #{source} 到 #{target} 的显式通行定义")
    details = {
        "lanelets": {str(source): [lane.id for lane in segments] for source, segments in converted.items()},
        "signal_rules": signal_rules,
        "speed_kmh": expected_speeds,
        "reachable": [(converted[source][-1].id, converted[target][0].id) for source, target in sorted(required)],
        "blocked_routes": [(converted[source][-1].id, converted[target][0].id) for source, target in sorted(forbidden)],
    }
    return native, editor.projector, details
