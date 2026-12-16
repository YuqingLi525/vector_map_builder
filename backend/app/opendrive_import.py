"""Read the OpenDRIVE 1.7 geometry and semantics supported by the editor."""
from __future__ import annotations

import math
import shlex
import xml.etree.ElementTree as ET
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import count, pairwise


EPS = 1e-6
MAX_PLAN_ERROR = 0.10
MAX_VERTICES = 250_000


def number(node, attr, default=None):
    value = node.get(attr, default)
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise ValueError(f'{node.tag}.{attr} 缺失或无效') from None
    if not math.isfinite(result):
        raise ValueError(f'{node.tag}.{attr} 须为有限数值')
    return result


def required(node, attr):
    value = node.get(attr)
    if value is None or not value.strip():
        raise ValueError(f'{node.tag}.{attr} 缺失')
    return value


def projection(text):
    params = {}
    for token in shlex.split(text):
        if not token.startswith('+'):
            raise ValueError('仅支持米制 WGS84 UTM 或同基准横轴墨卡托投影')
        key, _, value = token[1:].partition('=')
        if key in params:
            raise ValueError(f'geoReference 重复参数 {key}')
        params[key] = value
    allowed = {'proj', 'lat_0', 'lon_0', 'zone', 'k', 'k_0', 'x_0', 'y_0', 'ellps', 'datum', 'units',
               'no_defs', 'south', 'type'}
    if (set(params) - allowed or params.get('units', 'm') != 'm'
            or params.get('ellps', 'WGS84') != 'WGS84' or params.get('datum', 'WGS84') != 'WGS84'):
        raise ValueError('仅支持米制 WGS84 UTM 或同基准横轴墨卡托投影')
    if params.get('proj') == 'utm':
        if set(params) & {'lon_0', 'lat_0', 'k', 'k_0', 'x_0', 'y_0'}:
            raise ValueError('UTM 投影包含自定义投影参数')
        zone = int(params.get('zone', '0'))
        offsets = 500000.0, 10000000.0 if 'south' in params else 0.0
    elif params.get('proj') == 'tmerc' and float(params.get('lat_0', '0')) == 0:
        longitude = float(params.get('lon_0', 'nan'))
        zone_exact = (longitude + 183) / 6
        if not math.isfinite(zone_exact) or not zone_exact.is_integer() or 'south' in params or 'zone' in params:
            raise ValueError('横轴墨卡托中央经线须与 UTM 分带一致')
        if float(params.get('k_0', params.get('k', '1'))) != 0.9996:
            raise ValueError('横轴墨卡托比例因子须为 0.9996')
        zone = int(zone_exact)
        offsets = float(params.get('x_0', '0')), float(params.get('y_0', '0'))
    else:
        raise ValueError('仅支持米制 WGS84 UTM 或同基准横轴墨卡托投影')
    if not 1 <= zone <= 60 or not all(map(math.isfinite, offsets)):
        raise ValueError('geoReference 分带或平移量无效')
    return zone, offsets


@dataclass
class Transform:
    x: float
    y: float
    z: float
    heading: float

    def __call__(self, x, y, z):
        c, s = math.cos(self.heading), math.sin(self.heading)
        return (self.x + x*c - y*s, self.y + x*s + y*c, self.z + z)


@dataclass
class Cubic:
    start: float
    coefficients: tuple[float, float, float, float]

    def at(self, station):
        x = station - self.start
        a, b, c, d = self.coefficients
        return a + x * (b + x * (c + x*d))

    def bounds(self, end):
        x = end - self.start
        a, b, c, d = map(abs, self.coefficients)
        return (a + x*(b + x*(c + x*d)), b + x*(2*c + 3*x*d), 2*c + 6*x*d)

    def minimum(self, start, end):
        _, b, c, d = self.coefficients
        values = [self.at(start), self.at(end)]
        discriminant = c*c - 3*d*b
        if d and discriminant >= 0:
            roots = [(-c + sign*math.sqrt(discriminant))/(3*d) for sign in (-1, 1)]
        else:
            roots = [-b/(2*c)] if not d and c else []
        values.extend(self.at(self.start + root) for root in roots if start < self.start + root < end)
        return min(values)


class Profile:
    def __init__(self, nodes, start_key='s', base=0.0, required_zero=False):
        self.parts = [Cubic(base + number(node, start_key), tuple(number(node, key) for key in 'abcd')) for node in nodes]
        self.starts = [part.start for part in self.parts]
        if (any(left >= right for left, right in pairwise(self.starts)) or
                (self.starts and self.starts[0] < base) or
                (required_zero and (not self.starts or self.starts[0] != base))):
            raise ValueError(f'{start_key} 多项式记录缺失、乱序或重复')

    def part(self, station):
        index = bisect_right(self.starts, station) - 1
        return self.parts[index] if index >= 0 else Cubic(station, (0, 0, 0, 0))

    def at(self, station):
        return self.part(station).at(station)


@dataclass
class Segment:
    start: float
    length: float
    x: float
    y: float
    heading: float
    curvature: float

    def at(self, station):
        length = station - self.start
        heading = self.heading + self.curvature*length
        if self.curvature == 0:
            return self.x + length*math.cos(heading), self.y + length*math.sin(heading), heading
        return (self.x + (math.sin(heading) - math.sin(self.heading))/self.curvature,
                self.y + (math.cos(self.heading) - math.cos(heading))/self.curvature, heading)


@dataclass
class Lane:
    number: int
    node: ET.Element
    widths: Profile
    heights: list[tuple[float, float, float]]
    forward: bool
    editor_id: int
    left: list = field(default_factory=list)
    right: list = field(default_factory=list)
    predecessors: set[int] = field(default_factory=set)
    successors: set[int] = field(default_factory=set)
    stations: list[float] = field(default_factory=list)
    distances: list[float] = field(default_factory=list)

    def height(self, station):
        if not self.heights or station < self.heights[0][0]:
            return 0, 0
        index = bisect_right(self.heights, (station, math.inf, math.inf)) - 1
        s, inner, outer = self.heights[index]
        if index + 1 == len(self.heights):
            return inner, outer
        end, next_in, next_out = self.heights[index + 1]
        fraction = (station - s)/(end - s)
        return inner + fraction*(next_in-inner), outer + fraction*(next_out-outer)


@dataclass
class Section:
    start: float
    end: float
    lanes: dict[int, Lane]
    editor_id: int


class Road:
    def __init__(self, node, ids):
        self.node = node
        self.key = required(node, 'id')
        self.length = number(node, 'length')
        self.rule = node.get('rule', 'RHT')
        if self.length <= 0 or self.rule not in {'RHT', 'LHT'}:
            raise ValueError('道路长度或行驶侧无效')
        if node.findall('lateralProfile/*'):
            raise ValueError('当前不支持超高、横坡或横向形状')
        self.segments = []
        for geometry in node.findall('planView/geometry'):
            types = list(geometry)
            if len(types) != 1 or types[0].tag not in {'line', 'arc'}:
                raise ValueError(f'站点 {geometry.get("s")} 含不支持的参考线曲线')
            k = number(types[0], 'curvature') if types[0].tag == 'arc' else 0
            self.segments.append(Segment(*(number(geometry, attr) for attr in ('s','length','x','y','hdg')), k))
        self.starts = [segment.start for segment in self.segments]
        if (not self.segments or abs(self.starts[0]) > EPS or any(segment.length <= 0 for segment in self.segments)
                or abs(self.segments[-1].start + self.segments[-1].length - self.length) > EPS):
            raise ValueError('参考线缺失或长度不完整')
        for a, b in pairwise(self.segments):
            if abs(a.start + a.length - b.start) > EPS or math.dist(a.at(b.start)[:2], (b.x,b.y)) > 1e-3:
                raise ValueError(f'参考线在站点 {b.start:g} 不连续')
        self.elevation = Profile(node.findall('elevationProfile/elevation'))
        self.offset = Profile(node.findall('lanes/laneOffset'))
        sections = node.findall('lanes/laneSection')
        stations = [number(section, 's') for section in sections] + [self.length]
        if not sections or stations[0] != 0 or any(a >= b for a,b in pairwise(stations)):
            raise ValueError('车道断面缺失或站点无效')
        self.sections = []
        for section, (start,end) in zip(sections, pairwise(stations), strict=True):
            lanes = {}
            if section.get('singleSide') in {'true','1'}:
                raise ValueError('暂不支持 singleSide 车道断面')
            for side, sign in [('left',1), ('right',-1)]:
                for lane in section.findall(f'{side}/lane'):
                    lane_no = int(required(lane,'id'))
                    if lane_no * sign <= 0 or lane_no in lanes:
                        raise ValueError(f'车道 {lane_no} 的编号、左右侧或重复引用无效')
                    if lane.get('type') not in {'driving','entry','exit','onRamp','offRamp','connectingRamp','merge','diverge'}:
                        raise ValueError(f'车道 {lane_no} 类型 {lane.get("type")} 无法可靠转换')
                    if lane.get('direction') not in {None, 'standard'} or lane.findall('border') or lane.findall('access'):
                        raise ValueError(f'车道 {lane_no} 含不支持的方向、边界或通行约束')
                    widths = Profile(lane.findall('width'), 'sOffset', start, True)
                    heights = [(start+number(value,'sOffset'), number(value,'inner'), number(value,'outer'))
                               for value in lane.findall('height')]
                    if (any(a[0]>=b[0] for a,b in pairwise(heights)) or
                            any(not start <= item < end for item in [*widths.starts, *(row[0] for row in heights)])):
                        raise ValueError(f'车道 {lane_no} 的宽度或高程站点超出断面')
                    lanes[lane_no] = Lane(lane_no, lane, widths, heights, sign == (-1 if self.rule=='RHT' else 1), next(ids))
            if not lanes:
                raise ValueError('断面没有可通行车道')
            if any(sorted(abs(i) for i in lanes if i*sign>0) != list(range(1, 1+sum(i*sign>0 for i in lanes))) for sign in (1,-1)):
                raise ValueError('车道横向编号不连续')
            self.sections.append(Section(start,end,lanes,next(ids)))

    def segment(self, station):
        return self.segments[max(0,bisect_right(self.starts,station)-1)]

    def position(self, station, lateral=0, height=0):
        if station < -EPS or station > self.length + EPS:
            raise ValueError(f'站点 {station:g} 超出道路范围')
        station = min(self.length,max(0,station))
        x,y,heading = self.segment(station).at(station)
        return x - lateral*math.sin(heading), y + lateral*math.cos(heading), self.elevation.at(station)+height

    def section(self, station):
        return self.sections[max(0,bisect_right([section.start for section in self.sections],station)-1)]


def sample_stations(road, section, limit):
    profiles = [road.offset, *(lane.widths for lane in section.lanes.values())]
    breaks = sorted({section.start, section.end, *(
        station for station in [*road.starts, *road.elevation.starts, *(v for profile in profiles for v in profile.starts),
                                *(h[0] for lane in section.lanes.values() for h in lane.heights)]
        if section.start < station < section.end)})
    result = [section.start]
    maximum = 0.0
    for a,b in pairwise(breaks):
        # Boundary P=R+t*N. On an arc, |P''| <= 2 |k t'| + |k| (1+|k t|) + |t''|.
        # The maximum chord error is bounded by |P''| * step**2 / 8.
        segment = road.segment(a)
        k = abs(segment.curvature)
        parts = [profile.part(a) for profile in profiles]
        if any(part.minimum(a, b) < -EPS for part in parts[1:]):
            raise ValueError(f'站点 {a:g}–{b:g} 内出现负车道宽度')
        width_bounds = [part.bounds(b) for part in parts]
        t, derivative, second = map(sum,zip(*width_bounds))
        bound = 2*k*derivative+k*(1+k*t)+second
        first, second_position = segment.at(b), road.segment(b).at(b)
        jump = math.dist(first[:2], second_position[:2]) + 2*t*abs(math.sin((first[2]-second_position[2])/2))
        jump += sum(abs(part.at(b) - profile.at(b)) for part, profile in zip(parts, profiles, strict=True))
        if jump >= MAX_PLAN_ERROR:
            raise ValueError(f'站点 {b:g} 的边界不连续，无法满足 0.10 m 偏差')
        intervals = max(1, math.ceil((b-a)/2), math.ceil((b-a)*math.sqrt(bound/(8*(MAX_PLAN_ERROR-jump)))))
        if len(result)+intervals > limit:
            raise ValueError('道路采样超过可安全导入的顶点数')
        step = (b-a)/intervals
        maximum = max(maximum,jump+bound*step*step/8)
        result.extend(a+step*i for i in range(1,intervals))
        result.append(b)
    return result, maximum


def lane_speed_events(road, section, lane):
    road_events = [(number(item, 's'), item.find('speed')) for item in road.node.findall('type')]
    lane_events = [(section.start+number(item,'sOffset'),item) for item in lane.node.findall('speed')]
    for events in (road_events,lane_events):
        if any(a[0]>=b[0] for a,b in pairwise(events)):
            raise ValueError(f'车道 {lane.number} 的速度记录乱序或重复')
    if any(not section.start <= s < section.end for s,_ in lane_events):
        raise ValueError(f'车道 {lane.number} 的限速站点超出断面')
    return road_events,lane_events


def speed_value(node):
    if node is None or node.get('max') in {'no limit','undefined'}:
        return None
    value = number(node,'max')
    unit = node.get('unit','m/s')
    unit = 'km/h' if unit == 'kmh' else unit
    if value <= 0 or unit not in {'km/h','m/s','mph'}:
        raise ValueError('限速值或单位不受支持')
    return value,unit


def lane_distance(lane, station):
    i = min(len(lane.stations)-2,max(0,bisect_right(lane.stations,station)-1))
    a,b = lane.stations[i:i+2]
    x,y = lane.distances[i:i+2]
    distance = x+(y-x)*(station-a)/(b-a)
    return distance if lane.forward else lane.distances[-1]-distance


def append_speed_features(road, section, lane, ids, destination):
    road_events,lane_events = lane_speed_events(road,section,lane)
    road_starts = [station for station, _ in road_events]
    lane_starts = [station for station, _ in lane_events]
    breaks = sorted({section.start,section.end,*(s for s,_ in [*road_events,*lane_events] if section.start<s<section.end)})
    intervals = []
    for start,end in pairwise(breaks):
        lane_index = bisect_right(lane_starts, start) - 1
        road_index = bisect_right(road_starts, start) - 1
        if lane_index >= 0:
            speed = speed_value(lane_events[lane_index][1])
        elif road_index >= 0:
            speed = speed_value(road_events[road_index][1])
        else:
            speed = None
        if speed is None:
            continue
        left,right = sorted((lane_distance(lane,start),lane_distance(lane,end)))
        intervals.append((left,right,speed))
    for start,end,(value,unit) in sorted(intervals):
        destination.append({'id':next(ids),'kind':'speed_limit','scope':'lanelet','target_id':lane.editor_id,
                            'value':value,'unit':unit,'start':start,
                            'end':None if math.isclose(end,lane.distances[-1],abs_tol=1e-8) else end})


def connect(a, at_end, b, target_end):
    if at_end == a.forward and target_end != b.forward:
        source,target = a,b
    elif target_end == b.forward and at_end != a.forward:
        source,target = b,a
    else:
        raise ValueError(f'车道 {a.number} → {b.number} 的相接端与通行方向不一致')
    if source.editor_id == target.editor_id:
        raise ValueError(f'车道 {a.number} 不能连接自身')
    source.successors.add(target.editor_id)
    target.predecessors.add(source.editor_id)


def build_topology(root, roads, ids, document, source_ids):
    junction_nodes = root.findall('junction')
    junction_ids = {required(node,'id') for node in junction_nodes}
    if len(junction_ids) != len(junction_nodes):
        raise ValueError('路口编号重复')
    for road in roads.values():
        if road.node.get('junction', '-1') not in {'-1',*junction_ids}:
            raise ValueError(f'道路 {road.key} 引用不存在的路口')
        for tag in ('predecessor','successor'):
            for link in road.node.findall('link/'+tag):
                kind,key=link.get('elementType'),link.get('elementId')
                if kind == 'road' and (key not in roads or link.get('contactPoint') not in {'start','end'}):
                    raise ValueError(f'道路 {road.key} 的 {tag} 道路引用缺失或接触端未声明')
                if kind == 'junction' and key not in junction_ids:
                    raise ValueError(f'道路 {road.key} 的 {tag} 路口引用缺失')
                if kind not in {'road','junction'}:
                    raise ValueError(f'道路 {road.key} 的 {tag} 链接类型不受支持')
        for index, section in enumerate(road.sections):
            for lane in section.lanes.values():
                for tag,delta in [('predecessor',-1),('successor',1)]:
                    links = lane.node.findall('link/'+tag)
                    if len(links)>1:
                        raise ValueError(f'道路 {road.key} 车道 {lane.number} 存在多个 {tag} 链接')
                    if not links:
                        continue
                    target_id = int(required(links[0],'id'))
                    adjacent = index + delta
                    if 0 <= adjacent < len(road.sections):
                        target=road.sections[adjacent].lanes.get(target_id)
                        target_end = delta < 0
                    else:
                        link=road.node.find('link/'+tag)
                        if link is not None and link.get('elementType') == 'junction':
                            continue  # explicit junction laneLink is applied below
                        target_end = link is not None and link.get('contactPoint') == 'end'
                        other=roads.get(link.get('elementId')) if link is not None else None
                        target=other.sections[-1 if target_end else 0].lanes.get(target_id) if other else None
                    if target is None:
                        raise ValueError(f'道路 {road.key} 车道 {lane.number} 的 {tag} {target_id} 引用缺失')
                    connect(lane,delta>0,target,target_end)
    for junction in junction_nodes:
        source = required(junction,'id')
        triples = []
        connecting_lanes = []
        for entry in junction.findall('connection'):
            a,b=roads.get(entry.get('incomingRoad')),roads.get(entry.get('connectingRoad'))
            contact=entry.get('contactPoint')
            if a is None or b is None or contact not in {'start','end'} or b.node.get('junction') != source:
                raise ValueError(f'路口 {source} 含缺失或不一致的道路引用')
            links = entry.findall('laneLink')
            if not links:
                raise ValueError(f'路口 {source} 的 connection 缺少 laneLink')
            b_at_end = contact=='end'
            for link in links:
                first,second=(int(required(link,key)) for key in ('from','to'))
                possible = []
                for a_end in (False,True):
                    ref = a.node.find('link/'+('successor' if a_end else 'predecessor'))
                    candidate = a.sections[-1 if a_end else 0].lanes.get(first)
                    if (ref is not None and ref.get('elementType') == 'junction' and ref.get('elementId') == source
                            and candidate is not None and candidate.forward == a_end):
                        possible.append((candidate,a_end))
                target=b.sections[-1 if b_at_end else 0].lanes.get(second)
                if len(possible)!=1 or target is None or target.forward == b_at_end:
                    raise ValueError(f'路口 {source} 无法确定车道 {first} → {second} 的接触端')
                incoming,a_end=possible[0]
                connect(incoming,a_end,target,b_at_end)
                connecting_lanes.append(target)
                internal = {lane.editor_id for section in b.sections for lane in section.lanes.values()}
                if target.successors & internal:
                    raise ValueError(f'路口 {source} 的接续车道跨多个断面，无法表达为一个路口连接')
                triples.extend((incoming.editor_id,target.editor_id,successor) for successor in sorted(target.successors))
                if not target.successors:
                    raise ValueError(f'路口 {source} 连接车道 {second} 缺少明确的驶出链接')
        if not connecting_lanes:
            raise ValueError(f'路口 {source} 缺少接续车道')
        coords = [point for lane in connecting_lanes for point in [*lane.left,*lane.right]]
        west,south = min(p[0] for p in coords), min(p[1] for p in coords)
        east,north = max(p[0] for p in coords), max(p[1] for p in coords)
        z = min(p[2] for p in coords)
        ring=[(west,south,z),(west,north,z),(east,north,z),(east,south,z),(west,south,z)]
        feature_id = next(ids)
        document['features'].append({'id':feature_id,'kind':'junction','name':source,'ring':ring,
          'lanelet_ids':sorted({lane.editor_id for lane in connecting_lanes}),
          'connections':[dict(incoming_id=a,connecting_id=b,outgoing_id=c,allowed=True) for a,b,c in sorted(set(triples))]})
        source_ids['junctions'].append({'source_id':source,'editor_id':feature_id})


def object_geometry(road,node,transform):
    station=number(node,'s')
    point=road.position(station,number(node,'t',0),number(node,'zOffset',0))
    h=road.segment(station).at(station)[2] + number(node,'hdg',0)
    c,s=math.cos(h),math.sin(h)
    outlines=node.findall('outlines/outline') or node.findall('outline')
    if len(outlines)>1:
        raise ValueError('对象有多个外环')
    vertices=[]
    if outlines:
        for corner in outlines[0]:
            if corner.tag=='cornerLocal':
                u,v,z = (number(corner,key) for key in ('u','v','z'))
                vertices.append(transform(point[0]+c*u-s*v,point[1]+s*u+c*v,point[2]+z))
            elif corner.tag=='cornerRoad':
                vertices.append(transform(*road.position(*(number(corner,key) for key in ('s','t','dz')))))
            else:
                raise ValueError(f'不支持对象顶点 {corner.tag}')
    return transform(*point),vertices


def add_controls(roads, transform, ids, document, source_ids, warnings):
    objects={}
    signals=set()
    for road in roads.values():
        for node in road.node.findall('objects/object'):
            source=required(node,'id')
            if source in objects:
                raise ValueError(f'道路 {road.key} 的对象 {source} 重复')
            kind=node.get('subtype') or {'crosswalk':'crosswalk','parkingSpace':'parking','pole':'pole',
                                       'obstacle':'obstacle'}.get(node.get('type'))
            if kind not in {'stop_line','crosswalk','parking','no_parking','pole','obstacle'}:
                warnings.append(f'道路 {road.key} 的附属对象 {source}（{kind or node.get("type")}）未转换')
                continue
            try:
                point,outline=object_geometry(road,node,transform)
                editor_id=next(ids)
                if kind=='stop_line':
                    if len(outline)<2:
                        raise ValueError('停止线至少需要两个点')
                    line_id=next(ids)
                    document['linestrings'].append({'id':line_id,'coords':[v for p in outline for v in p],
                                                    'attrs':{'type':'stop_line'}})
                    document['stop_lines'].append({'id':editor_id,'linestring_id':line_id,'lanelet_id':None})
                elif kind in {'crosswalk','parking','no_parking'}:
                    if len(outline)<3:
                        raise ValueError('区域对象须声明有效外环')
                    if outline[0]!=outline[-1]:
                        outline.append(outline[0])
                    document['features'].append({'id':editor_id,'kind':kind,'name':node.get('name',''),'ring':outline})
                else:
                    document['features'].append({'id':editor_id,'kind':kind,'name':node.get('name',''),'position':point})
                objects[source]=(kind,editor_id)
                source_ids['objects'].append({'source_id':source,'editor_id':editor_id})
            except ValueError as error:
                if kind in {'stop_line','crosswalk'}:
                    raise ValueError(f'道路 {road.key} 对象 {source}：{error}') from error
                warnings.append(f'道路 {road.key} 的附属对象 {source} 未转换：{error}')
    for road in roads.values():
        if road.node.findall('signals/signalReference'):
            raise ValueError(f'道路 {road.key} 含未解析的 signalReference')
        for node in road.node.findall('signals/signal'):
            source=required(node,'id')
            if source in signals:
                raise ValueError(f'道路 {road.key} 的信号 {source} 重复')
            signals.add(source)
            try:
                station=number(node,'s')
                point=transform(*road.position(station,number(node,'t'),number(node,'zOffset',0)))
                section=road.section(station)
                validity=node.findall('validity')
                orientation=node.get('orientation','none')
                dynamic=node.get('dynamic')
                if orientation not in {'+','-','none'} or dynamic not in {'yes','no'}:
                    raise ValueError('信号方向或动态类型无效')
                selected=set()
                if validity:
                    for entry in validity:
                        begin,end=(int(required(entry,key)) for key in ('fromLane','toLane'))
                        if begin>end or end-begin>len(section.lanes) or not all(j in section.lanes or j==0 for j in range(begin,end+1)):
                            raise ValueError('信号引用不存在的适用车道')
                        selected.update(j for j in range(begin,end+1) if j)
                references = {}
                for entry in node.findall('reference'):
                    kind=entry.get('type')
                    if entry.get('elementType')!='object' or kind not in {'stop_line','crosswalk'}:
                        raise ValueError('不支持所声明的信号引用')
                    target=objects.get(entry.get('elementId'))
                    if kind in references or target is None or target[0]!=kind:
                        raise ValueError('信号对象引用缺失、重复或类型不符')
                    references[kind]=target[1]
                if not validity and 'crosswalk' not in references:
                    selected={num for num,lane in section.lanes.items() if orientation=='none' or lane.forward==(orientation=='+')}
                if any(orientation!='none' and section.lanes[num].forward!=(orientation=='+') for num in selected):
                    raise ValueError('信号方向与适用车道冲突')
                lane_ids=sorted(section.lanes[num].editor_id for num in selected)
                attrs={'signal_type':node.get('type','none'),'signal_subtype':node.get('subtype','none')}
                if node.get('country'):
                    attrs['country']=node.get('country')
                editor_id=next(ids)
                if dynamic=='yes':
                    pedestrian='crosswalk' in references
                    if (pedestrian and (lane_ids or 'stop_line' in references) or
                            not pedestrian and (not lane_ids or 'stop_line' not in references)):
                        raise ValueError('机动车信号需有效车道和停止线，行人信号需人行横道')
                    heading=road.segment(station).at(station)[2]+transform.heading+number(node,'hOffset',0)
                    signal={'id':editor_id,'position':point,'orientation':[heading,0,0],
                            'lanelet_id':lane_ids[0] if lane_ids else None,'attrs':attrs}
                    document['traffic_lights'].append(signal)
                    control={'id':next(ids),'kind':'signal_control','signal_id':editor_id,'lanelet_ids':lane_ids}
                    control.update({f'{kind}_id':value for kind,value in references.items()})
                    document['features'].append(control)
                else:
                    if references:
                        raise ValueError('静态标识含无法可靠保存的控制引用')
                    document['features'].append({'id':editor_id,'kind':'traffic_sign','position':point,'lanelet_ids':lane_ids,'attrs':attrs})
                source_ids['signals'].append({'source_id':source,'editor_id':editor_id})
            except ValueError as error:
                raise ValueError(f'道路 {road.key} 信号 {source}：{error}') from error


def convert(root, target_projection, frame):
    header=root.find('header')
    if root.tag!='OpenDRIVE' or header is None or header.get('revMajor')!='1' or header.get('revMinor')!='7':
        raise ValueError('仅支持 OpenDRIVE 1.7')
    source_projection=(header.findtext('geoReference') or '').strip()
    translation=(0.,0.)
    warnings=[]
    if source_projection:
        a,source=projection(source_projection)
        b,target=projection(target_projection or '')
        if a!=b:
            raise ValueError('源投影与已确认项目原点不在同一 UTM 分带')
        translation=target[0]-source[0],target[1]-source[1]
    else:
        warnings.append('文件没有 geoReference，按确认的项目局部米制坐标解释')
    offset=header.find('offset')
    x,y,z,h=(number(offset,key,0) for key in ('x','y','z','hdg')) if offset is not None else (0.,0.,0.,0.)
    transform=Transform(x+translation[0],y+translation[1],z,h)
    ids=count(1)
    roads={}
    for node in root.findall('road'):
        key=required(node,'id')
        try:
            if key in roads:
                raise ValueError('道路编号重复')
            roads[key]=Road(node,ids)
        except (ValueError,OverflowError) as error:
            raise ValueError(f'道路 {key}：{error}') from error
    if not roads:
        raise ValueError('OpenDRIVE 文件没有道路')
    document={key:[] for key in ('linestrings','lanelets','traffic_lights','stop_lines','regulatory_elements','features')}
    document['project_frame']=frame
    source_ids = {key:[] for key in ('road_sections','lanes','objects','signals','junctions')}
    lanes={}
    remaining=MAX_VERTICES
    maximum=0.0
    for road in roads.values():
        try:
            for section in road.sections:
                stations,error=sample_stations(road,section,remaining//(len(section.lanes)+1))
                remaining-=len(stations)*(len(section.lanes)+1)
                maximum=max(maximum,error)
                boundaries=defaultdict(list)
                for station in stations:
                    # Evaluate widths at the section end with this section's width profile.
                    middle=road.offset.at(station)
                    for sign in (1,-1):
                        lateral=middle
                        previous_height=None
                        for number_ in sorted((i for i in section.lanes if i*sign>0),key=abs):
                            lane=section.lanes[number_]
                            inner,outer=lane.height(station)
                            column=number_-sign
                            if previous_height is not None and abs(inner-previous_height)>1e-3:
                                raise ValueError(f'车道 {number_} 的共享边界高程不一致')
                            if previous_height is None:
                                point=transform(*road.position(station,lateral,inner))
                                if sign>0 or not section.lanes.get(1):
                                    boundaries[column].append(point)
                                elif math.dist(point,boundaries[0][-1])>1e-3:
                                    raise ValueError('中心共享边界高程不一致')
                            width=lane.widths.at(station)
                            if width < 0 or not math.isfinite(width):
                                raise ValueError(f'车道 {number_} 的宽度无效')
                            lateral+=sign*width
                            boundaries[number_].append(transform(*road.position(station,lateral,outer)))
                            previous_height=outer
                line_ids={}
                for key, coords in boundaries.items():
                    editor_id=next(ids)
                    line_ids[key]=editor_id
                    document['linestrings'].append({'id':editor_id,'coords':[v for point in coords for v in point],
                                                    'attrs':{'type':'line_thin','boundary_roles':'lane'}})
                for key,lane in section.lanes.items():
                    lower,higher=(key-1,key) if key>0 else (key,key+1)
                    left,right=(higher,lower) if lane.forward else (lower,higher)
                    lane.left = list(boundaries[left])
                    lane.right = list(boundaries[right])
                    centers=[((x[0]+y[0])/2,(x[1]+y[1])/2) for x,y in zip(lane.left,lane.right,strict=True)]
                    lane.stations=stations
                    lane.distances=[0.0]
                    for a,b in pairwise(centers):
                        distance=math.dist(a,b)
                        if distance <= EPS:
                            raise ValueError(f'车道 {key} 存在退化中心线')
                        lane.distances.append(lane.distances[-1]+distance)
                    if all(math.dist(a[:2],b[:2]) <= EPS for a,b in zip(lane.left,lane.right,strict=True)):
                        raise ValueError(f'车道 {key} 宽度为零')
                    if not lane.forward:
                        lane.left.reverse()
                        lane.right.reverse()
                    attributes={'subtype':'road','direction':'forward','source_road':road.key,'source_lane':str(key)}
                    document['lanelets'].append({'id':lane.editor_id,'left_id':line_ids[left],'right_id':line_ids[right],
                        'left_inverted':not lane.forward,'right_inverted':not lane.forward,'attrs':attributes})
                    lanes[lane.editor_id]=lane
                    source_ids['lanes'].append({'road':road.key,'section':section.start,'lane':key,'editor_id':lane.editor_id})
                    append_speed_features(road,section,lane,ids,document['features'])
                document['features'].append({'id':section.editor_id,'kind':'road_group','name':road.node.get('name') or road.key,
                    'lanelet_ids':[lane.editor_id for lane in section.lanes.values()],'boundary_ids':list(line_ids.values()),
                    'reference_boundary_id':line_ids[0],'driving_side':'right' if road.rule=='RHT' else 'left'})
                source_ids['road_sections'].append({'road':road.key,'section':section.start,'editor_id':section.editor_id})
        except (ValueError,OverflowError) as error:
            raise ValueError(f'道路 {road.key}：{error}') from error
    build_topology(root,roads,ids,document,source_ids)
    for record in document['lanelets']:
        lane=lanes[record['id']]
        for kind in ('predecessor','successor'):
            if (links:=getattr(lane,kind+'s')):
                record['attrs'][kind]=','.join(map(str,sorted(links)))
    add_controls(roads,transform,ids,document,source_ids,warnings)
    if source_ids['junctions']:
        warnings.append('路口范围由连接车道生成，附属对象的材质与样式可能简化')
    return document, {'geo_reference':source_projection or None,'source_ids':source_ids,
                      'max_plan_error_m':round(maximum,8),'differences':warnings}
