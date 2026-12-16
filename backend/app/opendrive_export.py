"""ASAM OpenDRIVE 1.7 export from a validated Lanelet Editor snapshot."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from itertools import pairwise
import math
from xml.etree import ElementTree as ET

XY_TOLERANCE = 0.10
EPSILON = 1e-7


def xyz(flat):
    return [tuple(flat[index:index + 3]) for index in range(0, len(flat), 3)]


def number(value):
    return f"{value:.9f}".rstrip("0").rstrip(".") or "0"


def add(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {key: number(value) if isinstance(value, float) else str(value)
                                     for key, value in attributes.items()})


class ExportGeometryError(ValueError):
    pass


@dataclass
class Path:
    coords: list[tuple]
    stations: list[float] = field(init=False)

    def __post_init__(self):
        if len(self.coords) < 2:
            raise ExportGeometryError("几何至少需要两个有效顶点")
        self.stations = [0.0]
        for a, b in pairwise(self.coords):
            length = math.dist(a[:2], b[:2])
            if length <= EPSILON:
                raise ExportGeometryError("几何包含重复顶点")
            self.stations.append(self.stations[-1] + length)

    @property
    def length(self):
        return self.stations[-1]

    def direction(self, station):
        segment = self.segment(station)
        a, b = self.coords[segment:segment + 2]
        heading = math.atan2(b[1] - a[1], b[0] - a[0])
        return math.cos(heading), math.sin(heading)

    def segment(self, station):
        return max(0, min(len(self.coords) - 2, bisect_right(self.stations, station) - 1))

    def interpolate(self, station):
        index = self.segment(station)
        a, b = self.coords[index:index + 2]
        start, stop = self.stations[index:index + 2]
        fraction = min(1, max(0, (station - start) / (stop - start)))
        return tuple(a[k] + fraction * (b[k] - a[k]) for k in range(3))

    def to_road(self, point):
        options = []
        for index, (a, b) in enumerate(pairwise(self.coords)):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = self.stations[index + 1] - self.stations[index]
            delta = point[0] - a[0], point[1] - a[1]
            along = min(length, max(0, (delta[0] * dx + delta[1] * dy) / length))
            fraction = along / length
            x, y, z = (a[k] + fraction * (b[k] - a[k]) for k in range(3))
            dist = math.hypot(point[0] - x, point[1] - y)
            lateral = (-dy * (point[0] - x) + dx * (point[1] - y)) / length
            options.append((dist, self.stations[index] + along, lateral, point[2] - z))
        _, station, lateral, height = min(options)
        return station, lateral, height

    def oriented_to(self, reference):
        start, end = reference.coords[0], reference.coords[-1]
        forward = math.dist(self.coords[0][:2], start[:2]) + math.dist(self.coords[-1][:2], end[:2])
        backward = math.dist(self.coords[-1][:2], start[:2]) + math.dist(self.coords[0][:2], end[:2])
        return self if forward <= backward else Path(list(reversed(self.coords)))


@dataclass
class Lane:
    source_id: int
    direction: str
    left: Path
    right: Path
    columns: list[tuple] = field(default_factory=list)
    number: int = 0
    predecessor: int | None = None
    successor: int | None = None


@dataclass
class Road:
    source_id: int
    rule: str
    reference: Path
    lanes: list[Lane]
    stations: list[float] = field(default_factory=list)
    error: float = 0
    junction: int = -1
    predecessor: tuple | None = None
    successor: tuple | None = None


def _path_for(lines, lanelet, side):
    coords = xyz(lines[lanelet[f"{side}_id"]]["coords"])
    return Path(list(reversed(coords)) if lanelet.get(f"{side}_inverted") else coords)


def _at_station(reference, line, station):
    ref = reference.interpolate(station)
    forward = reference.direction(station)
    projections = [(p[0] - ref[0]) * forward[0] + (p[1] - ref[1]) * forward[1] for p in line.coords]
    expected = line.length * station / reference.length
    hits = []
    for index, (a, b) in enumerate(pairwise(projections)):
        if a * b <= 0 and abs(a - b) > EPSILON:
            fraction = a / (a - b)
            start, stop = line.stations[index:index + 2]
            sampled = start + fraction * (stop - start)
            hits.append((abs(sampled - expected), sampled))
    if hits:
        point = line.interpolate(min(hits)[1])
    else:
        nearest = min(range(len(projections)), key=lambda i: abs(projections[i]))
        point = line.coords[nearest]
    x, y, z = (point[k] - ref[k] for k in range(3))
    return -x * forward[1] + y * forward[0], z, abs(x * forward[0] + y * forward[1])


def build_roads(document):
    lines = {line["id"]: line for line in document["linestrings"]}
    lanelets = {lane["id"]: lane for lane in document["lanelets"]}
    groups = [item for item in document.get("features", []) if item["kind"] == "road_group"]
    assigned = {lane_id for group in groups for lane_id in group["lanelet_ids"]}
    if missing := lanelets.keys() - assigned:
        raise ExportGeometryError(f"未纳入道路组的车道：{', '.join(map(str, sorted(missing)))}")
    if not groups:
        raise ExportGeometryError("没有可导出的道路组")
    roads = []
    for group in groups:
        road_id = group["id"]
        reference_id = group.get("reference_boundary_id")
        if reference_id not in lines:
            raise ExportGeometryError(f"道路组 #{road_id} 缺少参考边界")
        reference = Path(xyz(lines[reference_id]["coords"]))
        road = Road(road_id, "RHT" if group["driving_side"] == "right" else "LHT", reference, [])
        stations = set(reference.stations)
        for lane_id in group["lanelet_ids"]:
            lanelet = lanelets[lane_id]
            left = _path_for(lines, lanelet, "left")
            right = _path_for(lines, lanelet, "right")
            orientation = "forward" if left.oriented_to(reference) is left else "backward"
            if lanelet["attrs"].get("direction") == "backward":
                orientation = "backward" if orientation == "forward" else "forward"
            lane = Lane(lane_id, orientation, left.oriented_to(reference), right.oriented_to(reference))
            road.lanes.append(lane)
            for boundary in (lane.left, lane.right):
                stations.update(reference.to_road(point)[0] for point in boundary.coords[1:-1])
        last = -1.0
        for station in sorted(stations):
            if station - last > EPSILON:
                road.stations.append(station)
                last = station
        if road.stations[-1] < reference.length:
            road.stations[-1] = reference.length
        for lane in road.lanes:
            for s in road.stations:
                a, b = sorted((_at_station(reference, line, s) for line in (lane.left, lane.right)))
                road.error = max(road.error, a[2], b[2])
                if b[0] - a[0] <= EPSILON:
                    raise ExportGeometryError(f"车道 #{lane.source_id} 在 {s:.3f} m 处无有效宽度")
                lane.columns.append((a[0], b[0], a[1], b[1]))
        for side in (-1, 1):
            lanes = [lane for lane in road.lanes if (sum(lane.columns[0][:2]) > 0) == (side > 0)]
            lanes.sort(key=lambda lane: abs(sum(lane.columns[0][:2])))
            for index, lane in enumerate(lanes, start=1):
                expected = "forward" if (side < 0) == (road.rule == "RHT") else "backward"
                if lane.direction != expected:
                    raise ExportGeometryError(f"道路组 #{road_id} 的车道 #{lane.source_id} 方向与参考边界和通行侧不一致")
                lane.number = side * index
            for column in range(len(road.stations)):
                edge = 0.0
                for lane in lanes:
                    low, high, _, _ = lane.columns[column]
                    inner, outer = (low, high) if side > 0 else (high, low)
                    gap = abs(edge - inner)
                    road.error = max(road.error, gap)
                    edge = outer
        if road.error > XY_TOLERANCE:
            raise ExportGeometryError(f"道路组 #{road_id} 的参考线横断面误差 {road.error:.3f} m 超过 {XY_TOLERANCE:.2f} m")
        roads.append(road)
    return roads


def _road_links(roads, document):
    by_lane = {lane.source_id: (road, lane) for road in roads for lane in road.lanes}
    junctions = {}
    declared = [feature for feature in document.get("features", []) if feature["kind"] == "junction"]

    def link(road, slot, value):
        previous = getattr(road, slot)
        if previous is not None and previous != value:
            raise ExportGeometryError(f"道路 #{road.source_id} 的 {slot} 存在不兼容连接")
        setattr(road, slot, value)

    explicit_sources = set()
    for item in declared:
        values = []
        for movement in item["connections"]:
            inc_road, inc = by_lane[movement["incoming_id"]]
            conn_road, conn = by_lane[movement["connecting_id"]]
            out_road, out = by_lane[movement["outgoing_id"]]
            explicit_sources.update((inc.source_id, conn.source_id))
            if not movement["allowed"]:
                continue
            if len({inc_road.source_id, conn_road.source_id, out_road.source_id}) != 3:
                raise ExportGeometryError(f"路口 #{item['id']} 的入口、连接和出口车道需要分别归属道路组")
            if conn_road.junction not in {-1, item["id"]}:
                raise ExportGeometryError(f"连接道路 #{conn_road.source_id} 同时属于多个路口")
            conn_road.junction = item["id"]
            inc_end = "end" if inc.direction == "forward" else "start"
            conn_begin = "start" if conn.direction == "forward" else "end"
            out_begin = "start" if out.direction == "forward" else "end"
            link(inc_road, "successor" if inc_end == "end" else "predecessor", ("junction", item["id"], None))
            link(conn_road, "predecessor" if conn_begin == "start" else "successor", ("road", inc_road.source_id, inc_end))
            link(conn_road, "successor" if conn_begin == "start" else "predecessor", ("road", out_road.source_id, out_begin))
            link(out_road, "predecessor" if out_begin == "start" else "successor", ("junction", item["id"], None))
            if conn_begin == "start":
                conn.predecessor, conn.successor = inc.number, out.number
            else:
                conn.predecessor, conn.successor = out.number, inc.number
            values.append((inc_road.source_id, conn_road.source_id, conn_begin, inc.number, conn.number))
        if values:
            junctions[item["id"]] = values
    for source in document["lanelets"]:
        if source["id"] in explicit_sources:
            continue
        for value in source["attrs"].get("successor", "").split(","):
            if not value.strip():
                continue
            target_id = int(value)
            if target_id not in by_lane:
                raise ExportGeometryError(f"Lanelet #{source['id']} 的后继 #{target_id} 不存在")
            road, lane = by_lane[source["id"]]
            next_road, successor = by_lane[target_id]
            if road.source_id == next_road.source_id:
                raise ExportGeometryError(f"同一道路组中的车道 #{source['id']} 和 #{target_id} 需要拆分纵向道路")
            a = "end" if lane.direction == "forward" else "start"
            b = "start" if successor.direction == "forward" else "end"
            link(road, "successor" if a == "end" else "predecessor", ("road", next_road.source_id, b))
            link(next_road, "predecessor" if b == "start" else "successor", ("road", road.source_id, a))
            setattr(lane, "successor" if a == "end" else "predecessor", successor.number)
            setattr(successor, "predecessor" if b == "start" else "successor", lane.number)
    return junctions


def _speeds(road, lane, rules):
    scope_matches = [rule for rule in rules if (rule["scope"], rule["target_id"]) in
                     {("lanelet", lane.source_id), ("road_group", road.source_id)}]
    relevant = []
    for rule in scope_matches:
        if rule["direction"] not in {lane.direction, "both"}:
            continue
        if rule["scope"] == "lanelet":
            center_length = (lane.left.length + lane.right.length) / 2
            ratio = road.reference.length / center_length
        else:
            ratio = 1.0
        start = rule["start"] * ratio
        end = rule["end"] * ratio if rule["end"] is not None else road.reference.length
        relevant.append((max(0.0, start), min(road.reference.length, end), rule))
    events = sorted({point for start, end, _ in relevant for point in (start, end) if point < road.reference.length})
    current = None
    for station in events:
        applicable = [item for start, end, item in relevant if start <= station < end]
        choice = min(applicable, key=lambda rule: (rule["scope"] != "lanelet", rule["id"])) if applicable else None
        if choice is None and current is not None:
            # OpenDRIVE has no lane-speed record that cancels a speed without a fallback.
            raise ExportGeometryError(f"车道 #{lane.source_id} 区间限速结束后缺少明确的回退规则")
        if choice is not None and choice != current:
            yield station, choice
        current = choice


def _write_road(root, road, rules):
    out = add(root, "road", id=road.source_id, junction=road.junction, length=road.reference.length, rule=road.rule)
    if road.predecessor or road.successor:
        link = add(out, "link")
        for key in ("predecessor", "successor"):
            value = getattr(road, key)
            if value:
                kind, target, contact = value
                kwargs = {"contactPoint": contact} if contact is not None else {}
                add(link, key, elementType=kind, elementId=target, **kwargs)
    plan = add(out, "planView")
    profile = add(out, "elevationProfile")
    for index, (a, b) in enumerate(pairwise(road.reference.coords)):
        station, next_s = road.reference.stations[index:index + 2]
        length = next_s - station
        segment = add(plan, "geometry", s=station, x=a[0], y=a[1],
                      hdg=math.atan2(b[1] - a[1], b[0] - a[0]), length=length)
        add(segment, "line")
        add(profile, "elevation", s=station, a=a[2], b=(b[2] - a[2]) / length, c=0, d=0)
    section = add(add(out, "lanes"), "laneSection", s=0)
    for side, name in ((1, "left"), (0, "center"), (-1, "right")):
        if side == 0:
            add(add(section, name), "lane", id=0, type="none")
            continue
        side_lanes = sorted((lane for lane in road.lanes if lane.number * side > 0), key=lambda lane: abs(lane.number))
        if not side_lanes:
            continue
        side_node = add(section, name)
        for lane in side_lanes:
            node = add(side_node, "lane", id=lane.number, type="driving")
            if lane.predecessor is not None or lane.successor is not None:
                link = add(node, "link")
                for key in ("predecessor", "successor"):
                    if (other := getattr(lane, key)) is not None:
                        add(link, key, id=other)
            for index, (start, end) in enumerate(pairwise(road.stations)):
                a0, a1, _, _ = lane.columns[index]
                b0, b1, _, _ = lane.columns[index + 1]
                add(node, "width", sOffset=start, a=a1-a0, b=((b1-b0)-(a1-a0))/(end-start), c=0, d=0)
            for station, speed in _speeds(road, lane, rules):
                add(node, "speed", sOffset=station, max=speed["value"], unit=speed["unit"])
            for s, (_, _, low, high) in zip(road.stations[:-1], lane.columns, strict=False):
                inner, outer = (low, high) if side > 0 else (high, low)
                if abs(inner) > EPSILON or abs(outer) > EPSILON:
                    add(node, "height", sOffset=s, inner=inner, outer=outer)
    return out


def _features(root_by_id, roads, document):
    records = document.get("features", [])
    by_lane = {lane.source_id: (road, lane) for road in roads for lane in road.lanes}
    by_road = {road.source_id: road for road in roads}
    by_feature = {item["id"]: item for item in records}
    signals = {light["id"]: light for light in document["traffic_lights"]}
    objects = {}
    road_signals = {}
    line_index = {line["id"]: line for line in document["linestrings"]}
    output_references = {}

    def locate(point, record):
        group = by_road.get(record.get("road_group_id"))
        if not group and record.get("lanelet_ids"):
            group = by_lane[record["lanelet_ids"][0]][0]
        if group:
            return group
        return min(roads, key=lambda road: math.dist(road.reference.interpolate(road.reference.to_road(point)[0])[:2], point[:2]))

    def object_for(record, point):
        road = locate(point, record)
        if road.source_id not in objects:
            objects[road.source_id] = add(root_by_id[road.source_id], "objects")
        station, lateral, height = road.reference.to_road(point)
        kind = {"parking": "parkingSpace", "obstacle": "obstacle", "pole": "pole", "crosswalk": "crosswalk",
                "directional_marking": "roadMark", "stop_line": "roadMark"}.get(record["kind"], "none")
        obj = add(objects[road.source_id], "object", id=record["id"], name=record["name"] or record["kind"],
                  type=kind, subtype=record["kind"], s=station, t=lateral, zOffset=height, orientation="none")
        output_references[record["id"]] = record["id"]
        if record.get("ring"):
            closed = record["ring"][0] == record["ring"][-1]
            outline = add(add(obj, "outlines"), "outline", id=record["id"],
                          closed="true" if closed else "false", outer="true")
            ring = record["ring"][:-1] if closed else record["ring"]
            rx, ry, rz = road.reference.interpolate(station)
            dx, dy = road.reference.direction(station)
            origin = rx - lateral * dy, ry + lateral * dx, rz + height
            for x, y, z in reversed(ring):
                east, north = x - origin[0], y - origin[1]
                add(outline, "cornerLocal", u=east * dx + north * dy, v=-east * dy + north * dx, z=z-origin[2], height=0)
        if kind == "parkingSpace":
            add(obj, "parkingSpace", access="all")
        add(obj, "userData", code="lanelet-editor:kind", value=record["kind"])

    for record in records:
        if record["kind"] in {"parking", "no_parking", "crosswalk", "obstacle", "pole"}:
            point = record.get("position") or record["ring"][0]
            object_for(record, point)
    for item in document["stop_lines"]:
        points = xyz(line_index[item["linestring_id"]]["coords"])
        lanes = [] if item["lanelet_id"] is None else [item["lanelet_id"]]
        object_for({"id": item["id"], "kind": "stop_line", "name": "", "lanelet_ids": lanes, "ring": points}, points[0])
    for item in document.get("directional_markings", []):
        points = item["corners"]
        object_for({"id": item["id"], "kind": "directional_marking", "name": item["direction"],
                    "ring": [*points, points[0]]}, points[0])

    def signal_for(road, lanes, record, point, dynamic, original_signal_id):
        if road.source_id not in road_signals:
            road_signals[road.source_id] = add(root_by_id[road.source_id], "signals")
        station, lateral, height = road.reference.to_road(point)
        directions = {lane.direction for lane in lanes}
        orientation = "+" if directions == {"forward"} else "-" if directions == {"backward"} else "none"
        attrs = record.get("attrs", {})
        optional = {"country": attrs["country"]} if "country" in attrs else {}
        item = add(road_signals[road.source_id], "signal", id=f"{original_signal_id}-{road.source_id}", s=station, t=lateral,
                   zOffset=height, dynamic="yes" if dynamic else "no", orientation=orientation,
                   type=attrs.get("signal_type", "none"), subtype=attrs.get("signal_subtype", "none"), **optional)
        for lane in sorted(lanes, key=lambda value: value.number):
            add(item, "validity", fromLane=lane.number, toLane=lane.number)
        for key in ("stop_line", "crosswalk"):
            referenced = record.get(f"{key}_id")
            if referenced in output_references:
                add(item, "reference", elementType="object", elementId=output_references[referenced], type=key)

    for record in records:
        if record["kind"] == "traffic_sign":
            road = locate(record["position"], record)
            lanes = [by_lane[lane_id][1] for lane_id in record["lanelet_ids"] if by_lane[lane_id][0] is road]
            signal_for(road, lanes, record, record["position"], False, record["id"])
        if record["kind"] == "signal_control":
            signal = signals[record["signal_id"]]
            if record["lanelet_ids"]:
                for road in roads:
                    lanes = [by_lane[lane_id][1] for lane_id in record["lanelet_ids"] if by_lane[lane_id][0] is road]
                    if lanes:
                        signal_for(road, lanes, {**record, "attrs": signal["attrs"]}, signal["position"], True, signal["id"])
            else:
                crosswalk = by_feature[record["crosswalk_id"]]
                road = locate(crosswalk["ring"][0], crosswalk)
                signal_for(road, [], {**record, "attrs": signal["attrs"]}, signal["position"], True, signal["id"])


def build_opendrive(snapshot):
    document = snapshot["document"]
    roads = build_roads(document)
    junctions = _road_links(roads, document)
    tree = ET.Element("OpenDRIVE")
    header = add(tree, "header", revMajor=1, revMinor=7, name="Lanelet Editor", version="1.0")
    add(header, "geoReference").text = snapshot["geo_reference"]
    rules = [item for item in document.get("features", []) if item["kind"] == "speed_limit"]
    road_nodes = {road.source_id: _write_road(tree, road, rules) for road in roads}
    _features(road_nodes, roads, document)
    for junction_id, links in junctions.items():
        node = add(tree, "junction", id=junction_id, type="default")
        grouped = {}
        for incoming, connected, contact, from_lane, to_lane in links:
            grouped.setdefault((incoming, connected, contact), []).append((from_lane, to_lane))
        for identifier, ((incoming, connected, contact), mapping) in enumerate(grouped.items(), start=1):
            connection = add(node, "connection", id=identifier, incomingRoad=incoming, connectingRoad=connected, contactPoint=contact)
            for source, target in mapping:
                add(connection, "laneLink", **{"from": source, "to": target})
    ET.indent(tree)
    return ET.ElementTree(tree), {
        "geometry_error_m": max(road.error for road in roads),
        "roads": {str(road.source_id): {str(lane.source_id): lane.number for lane in road.lanes} for road in roads},
    }
