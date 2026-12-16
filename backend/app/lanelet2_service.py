"""Lanelet2 核心服务

封装 lanelet2 Python 库,提供 Point/LineString/Lanelet 的创建与 OSM 导入导出。
注意: lanelet2 的 API 在不同版本间略有差异,本代码基于 1.2.x。
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from functools import wraps
from itertools import pairwise
from pathlib import Path
from threading import RLock
from time import time_ns
from typing import Any

from .directional_markings import DIRECTIONS, MARKING_SUBTYPE, OUTLINE_TYPE, Position, marking_geometry, marking_properties
from .boundary_smoothing import max_displacement, smooth_boundary
from . import hd_features as hd
from .selection_geometry import AREA_TAG, load_selection_points, load_selection_shapes, save_selection_primitives
from pydantic import TypeAdapter

try:
    import lanelet2
    from lanelet2.core import Area, Lanelet, LineString3d, Point3d, getId, registerId, LaneletMap
    from lanelet2.io import Origin, write, load
    from lanelet2.projection import UtmProjector
    LANELET2_AVAILABLE = True
except ImportError:
    # 首次部署时 lanelet2 可能未装好,允许以降级模式启动
    LANELET2_AVAILABLE = False

# MGRSProjector 仅在部分 lanelet2 版本中可用,单独做守卫导入
if LANELET2_AVAILABLE:
    try:
        from lanelet2.projection import MGRSProjector  # type: ignore
        MGRS_AVAILABLE = True
    except ImportError:
        MGRSProjector = None  # type: ignore
        MGRS_AVAILABLE = False
else:
    MGRSProjector = None  # type: ignore
    MGRS_AVAILABLE = False

# GPSPoint / BasicPoint3d 在不同 lanelet2 版本中位置不同,防御性导入
if LANELET2_AVAILABLE:
    try:
        from lanelet2.io import GPSPoint  # type: ignore
    except ImportError:
        try:
            from lanelet2.core import GPSPoint  # type: ignore
        except ImportError:
            GPSPoint = None
    try:
        from lanelet2.core import BasicPoint3d  # type: ignore
    except ImportError:
        BasicPoint3d = None
else:
    GPSPoint = None
    BasicPoint3d = None

# RegulatoryElement 的原生 API 在不同 lanelet2 版本间差异较大,
# 单独做一层守卫导入: 不可用时降级为「纯 Python 侧存储」(仍可 JSON 持久化与列表/查询)。
try:
    from lanelet2.core import RegulatoryElementFactory as _RegulatoryElementFactory  # type: ignore
    _RE_NATIVE_AVAILABLE = True
except ImportError:
    _RegulatoryElementFactory = None  # type: ignore
    _RE_NATIVE_AVAILABLE = False

from .config import settings


def map_read(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        with self._map_lock:
            return method(self, *args, **kwargs)
    return run


def map_edit(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        with self._map_lock:
            result = method(self, *args, **kwargs)
            if result is not False and result is not None:
                self.geometry_revision += 1
            return result
    return run


class Lanelet2Service:
    """Lanelet2 地图管理服务(每个项目一个实例)"""

    def __init__(self, origin_lat: float | None = None, origin_lon: float | None = None,
                 origin_alt: float | None = None):
        self._map_lock = RLock()
        self.geometry_revision = time_ns() // 1000
        self._saved_revision = self.geometry_revision
        self._saved_path: Path | None = None
        self._line_requests: dict[str, dict[str, int]] = {}
        self._generated_centerline_ids: set[int] = set()
        self.origin_lat = origin_lat if origin_lat is not None else settings.origin_lat
        self.origin_lon = origin_lon if origin_lon is not None else settings.origin_lon
        self.origin_alt = origin_alt if origin_alt is not None else settings.origin_alt
        self.origin_confirmed = settings.origin_confirmed or (origin_lat is not None and origin_lon is not None)
        # 投影器类型: 'utm' 或 'mgrs',来自配置,可在运行时切换
        self.projector_type = settings.projector_type.lower()
        if self.projector_type not in ("utm", "mgrs"):
            print(f"[Lanelet2Service] 未知的 projector_type={self.projector_type},回退到 utm")
            self.projector_type = "utm"
        if self.projector_type == "mgrs" and not MGRS_AVAILABLE:
            print("[Lanelet2Service] MGRS projector 不可用,回退到 UTM")
            self.projector_type = "utm"
        # lanelet2 未安装时降级为 None,避免 NameError
        self.origin = self._make_origin(self.origin_lat, self.origin_lon, self.origin_alt)
        # 局部坐标 -> WGS84 投影器
        self.projector = self._build_projector() if LANELET2_AVAILABLE else None
        self.map = LaneletMap() if LANELET2_AVAILABLE else None

        # 第 5 轮: 红绿灯 / 停止线 / RegulatoryElement 的逻辑存储
        # lanelet2 原生 RegulatoryElement API 跨版本差异较大,这里以 Python 侧字典为
        # 权威存储(用于列表/查询/更新/删除/JSON 持久化),并尽可能在 lanelet2 map 中
        # 创建对应的 Point3d(红绿灯位置)/标记 LineString(停止线)/原生 RegulatoryElement,
        # 以便 OSM 导出与 Autoware 对接。原生创建失败不影响逻辑存储。
        self._traffic_lights: dict[int, dict[str, Any]] = {}
        self._stop_lines: dict[int, dict[str, Any]] = {}
        self._regulatory_elements: dict[int, dict[str, Any]] = {}
        self._features: dict[int, hd.MapFeature] = {}

    @staticmethod
    def _make_origin(lat: float, lon: float, alt: float):
        """构造 lanelet2 Origin,兼容不同版本对 altitude 参数的支持"""
        if not LANELET2_AVAILABLE:
            return None
        try:
            return Origin(lat, lon, alt)
        except TypeError:
            # 旧版本 Origin 仅接受 (lat, lon)
            return Origin(lat, lon)

    def _build_projector(self):
        """根据 self.projector_type 构造投影器实例

        - utm: 使用 UtmProjector(始终可用)
        - mgrs: 使用 MGRSProjector(仅当 lanelet2 版本支持时可用,否则回退到 UTM)
        """
        if self.projector_type == "mgrs" and MGRS_AVAILABLE and MGRSProjector is not None:
            return MGRSProjector(self.origin)
        # 默认 / 回退使用 UTM
        return UtmProjector(self.origin)

    def get_projector_type(self) -> str:
        """获取当前投影器类型('utm' 或 'mgrs')"""
        return self.projector_type

    def is_mgrs_available(self) -> bool:
        """查询当前 lanelet2 版本是否支持 MGRSProjector(供前端禁用选项)"""
        return MGRS_AVAILABLE

    # ---------- 基础元素创建 ----------

    @map_edit
    def add_point(self, x: float, y: float, z: float, attributes: dict[str, str] | None = None) -> int:
        """创建一个 3D 点"""
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        p = Point3d(getId(), x, y, z, attributes or {})
        self.map.add(p)
        return p.id

    @map_edit
    def add_linestring(self, coords_xyz: list[float], attrs: dict[str, str] | None = None) -> int:
        """创建 LineString
        coords_xyz: 扁平数组 [x0,y0,z0, x1,y1,z1, ...]
        attrs: type/subtype 等属性
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        if len(coords_xyz) % 3 != 0 or len(coords_xyz) < 6:
            raise ValueError("coords_xyz 必须是 3 的倍数且至少 2 个点")

        points = []
        for i in range(0, len(coords_xyz), 3):
            x, y, z = coords_xyz[i:i + 3]
            points.append(Point3d(getId(), x, y, z, {}))

        final_attrs = {"type": "line_thin", "subtype": "dashed"}
        if attrs:
            final_attrs.update(attrs)
        ls = LineString3d(getId(), points, final_attrs)
        self.map.add(ls)
        return ls.id

    def add_editor_linestring(self, coords: list[float], attrs: dict[str, str] | None,
                              lanelet_id: int | None = None, request_id: str | None = None) -> dict:
        with self._map_lock:
            if request_id and request_id in self._line_requests:
                result = self._line_requests[request_id]
                if not self.map.lineStringLayer.exists(result["id"]):
                    raise ValueError("这笔线段保存请求已处理，线段已删除")
                return dict(result)
            is_stop = (attrs or {}).get("type") == "stop_line"
            if is_stop and lanelet_id is not None:
                self._check_lanelet_ids([lanelet_id], lanelet_id)
            line_id = self.add_linestring(coords, attrs)
            result = {"id": line_id}
            if is_stop:
                result["stop_line_id"] = self.add_stop_line(line_id, lanelet_id)
            if request_id:
                self._line_requests[request_id] = dict(result)
                if len(self._line_requests) > 512:
                    self._line_requests.pop(next(iter(self._line_requests)))
            return result

    def _lanes_using_boundary(self, line) -> list:
        # Lanelet2 indexes forward and inverted LineString references separately.
        layer = self.map.laneletLayer
        return list({lane.id: lane for bound in (line, line.invert()) for lane in layer.findUsages(bound)}.values())

    def _preview_lanelet_bounds(self, left_id: int, right_id: int):
        if not LANELET2_AVAILABLE:
            raise RuntimeError("Lanelet2 库未安装")
        if left_id == right_id:
            raise ValueError("请选择两条不同的边界")
        bounds = self.map.lineStringLayer
        if not bounds.exists(left_id) or not bounds.exists(right_id):
            raise KeyError("所选边界已不存在")
        ids = {left_id, right_id}
        left, right = bounds[left_id], bounds[right_id]
        if any({lane.leftBound.id, lane.rightBound.id} == ids for lane in self._lanes_using_boundary(left)):
            raise ValueError("所选两条边界已组成 Lanelet")
        paths = []
        for line in (left, right):
            if dict(line.attributes).get("type") in {"stop_line", OUTLINE_TYPE, hd.OUTLINE_TYPE}:
                raise ValueError(f"线段 #{line.id} 的类型不可用作车道边界")
            points = [(p.x, p.y, p.z) for p in line]
            if len(points) < 2 or any(not math.isfinite(value) for point in points for value in point):
                raise ValueError(f"线段 #{line.id} 的坐标无效")
            xy = [point[:2] for point in points]
            if xy[0] == xy[-1] or any(math.dist(a, b) < 1e-6 for a, b in pairwise(xy)):
                raise ValueError(f"线段 #{line.id} 闭合或含退化线段")
            paths.append(xy)
        a, b = paths
        if math.dist(a[0], b[-1]) + math.dist(a[-1], b[0]) < math.dist(a[0], b[0]) + math.dist(a[-1], b[-1]):
            right = right.invert()
            b = b[::-1]
        ring = list(a)
        for point in reversed(b):
            if point != ring[-1]:
                ring.append(point)
        if ring[-1] != ring[0]:
            ring.append(ring[0])
        x0, y0 = ring[0]
        area = math.fsum((x - x0) * (v - y0) - (u - x0) * (y - y0)
                         for (x, y), (u, v) in pairwise(ring))
        if abs(area) < 1e-8 or self._has_self_intersection(ring):
            raise ValueError("所选边界交叉或不能形成有效车道面")
        # 沿正向行驶时左边界位于左侧，外环应为顺时针。
        if area > 0:
            left, right = left.invert(), right.invert()
        return left, right

    @map_read
    def preview_lanelet(self, left_id: int, right_id: int) -> dict:
        left, right = self._preview_lanelet_bounds(left_id, right_id)
        return {
            "revision": self.geometry_revision,
            "left_id": left_id,
            "right_id": right_id,
            "left_coords": [value for p in left for value in (p.x, p.y, p.z)],
            "right_coords": [value for p in right for value in (p.x, p.y, p.z)],
        }

    @map_edit
    def add_lanelet(self, left_ls_id: int, right_ls_id: int, attrs: dict[str, str] | None = None,
                    *, revision: int | None = None) -> int:
        """由左右边界 LineString 组装 Lanelet"""
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        if revision is None:
            left = self.map.lineStringLayer[left_ls_id]
            right = self.map.lineStringLayer[right_ls_id]
        else:
            self._check_geometry_revision(revision)
            left, right = self._preview_lanelet_bounds(left_ls_id, right_ls_id)
        final_attrs = {"subtype": "road"}
        if attrs:
            final_attrs.update(attrs)
        ll = Lanelet(getId(), left, right, final_attrs)
        self.map.add(ll)
        return ll.id

    # ---------- 导入/导出 ----------

    @map_read
    def export_osm(self, out_path: str | Path) -> str:
        """导出为 Lanelet2 .osm 文件

        使用 lanelet2 的 write(message, filepath) API,包含当前 map 中的
        所有 LineString、Lanelet、RegulatoryElement。projector 内部已包含 origin,
        因此导出的 OSM 节点为 WGS84 经纬度。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path = str(out_path)
        # lanelet2 的 write 签名: write(path, map, projector)
        # projector 内部已包含 origin,不需要额外传 origin 参数
        write(out_path, self.map, self.projector)
        return out_path

    @map_edit
    def import_osm(self, in_path: str | Path) -> dict[str, int]:
        """导入 .osm 文件,重建内存中的所有对象

        使用 lanelet2 的 load(filepath) API。导入前会清空当前 map,
        导入后返回统计信息。
        返回: {linestring_count, lanelet_count, regulatory_count}
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")

        in_path = str(in_path)
        if not Path(in_path).exists():
            raise FileNotFoundError(f"OSM 文件不存在: {in_path}")

        imported = load(in_path, self.projector)
        self.clear()
        self.map = imported[0] if isinstance(imported, tuple) else imported

        # 统计导入结果
        linestring_count = len(self.list_linestrings())
        lanelet_count = len(list(self.map.laneletLayer))
        regulatory_count = 0
        reg_layer = getattr(self.map, "regulatoryElementLayer", None)
        if reg_layer is not None:
            try:
                regulatory_count = len(list(reg_layer))
            except Exception:
                regulatory_count = 0

        return {
            "linestring_count": linestring_count,
            "lanelet_count": lanelet_count,
            "regulatory_count": regulatory_count,
            "directional_marking_count": len(self.list_directional_markings()),
        }

    # ---------- 坐标系对齐(原点 / 局部坐标 <-> GPS) ----------

    @map_edit
    def set_origin(self, lat: float, lon: float, alt: float = 0.0,
                   projector_type: str | None = None) -> dict[str, float]:
        """设置投影原点(WGS84 经纬度 + 高程),可选切换 projector 类型

        注意: 修改原点不会对已有 map 中的局部坐标做反向平移,已有几何数据仍停留在
        旧原点对应的局部坐标系中。建议在导入/新建地图前先设置好原点。

        若同时切换 projector_type,由于坐标投影发生变化,已有几何数据会与新投影
        不匹配,建议切换后重新加载地图。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        self.origin_lat = float(lat)
        self.origin_lon = float(lon)
        self.origin_alt = float(alt)

        # 可选切换 projector 类型
        if projector_type is not None:
            new_type = projector_type.lower()
            if new_type not in ("utm", "mgrs"):
                print(f"[Lanelet2Service] 未知的 projector_type={new_type},忽略")
            elif new_type == "mgrs" and not MGRS_AVAILABLE:
                print("[Lanelet2Service] MGRS projector 不可用,回退到 UTM")
                self.projector_type = "utm"
            else:
                self.projector_type = new_type

        self.origin = self._make_origin(self.origin_lat, self.origin_lon, self.origin_alt)
        self.projector = self._build_projector()
        self.origin_confirmed = True
        return self.get_origin()

    def get_origin(self) -> dict[str, float]:
        """获取当前原点 {lat, lon, alt}"""
        return {
            "lat": float(self.origin_lat),
            "lon": float(self.origin_lon),
            "alt": float(self.origin_alt),
        }

    def local_to_gps(self, x: float, y: float, z: float = 0.0) -> dict[str, float]:
        """局部坐标 -> GPS(UTM 反投影)

        利用 UtmProjector.reverse 将局部度量坐标反投影为 WGS84 经纬度。
        返回 {lat, lon, alt}
        """
        if not LANELET2_AVAILABLE or self.projector is None:
            raise RuntimeError("lanelet2 库未安装")
        gps = self._reverse_project(x, y, z)
        lat = float(getattr(gps, "lat", 0.0))
        lon = float(getattr(gps, "lon", 0.0))
        alt = float(getattr(gps, "alt", getattr(gps, "ele", z)))
        return {"lat": lat, "lon": lon, "alt": alt}

    def gps_to_local(self, lat: float, lon: float, alt: float = 0.0) -> dict[str, float]:
        """GPS -> 局部坐标(UTM 正投影)

        利用 UtmProjector.forward 将 WGS84 经纬度投影为局部度量坐标。
        返回 {x, y, z}
        """
        if not LANELET2_AVAILABLE or self.projector is None:
            raise RuntimeError("lanelet2 库未安装")
        pt = self._forward_project(lat, lon, alt)
        return {
            "x": float(pt.x),
            "y": float(pt.y),
            "z": float(getattr(pt, "z", alt)),
        }

    def _reverse_project(self, x: float, y: float, z: float):
        """局部坐标 -> GPSPoint,兼容不同 lanelet2 版本的 reverse 签名"""
        # 优先用 Point3d(需要 id)
        try:
            pt = Point3d(getId(), x, y, z)
            return self.projector.reverse(pt)
        except Exception:
            pass
        # 回退到 BasicPoint3d(无 id 的纯坐标点)
        if BasicPoint3d is not None:
            try:
                return self.projector.reverse(BasicPoint3d(x, y, z))
            except Exception:
                pass
        raise RuntimeError("projector.reverse 调用失败,无法完成局部坐标到 GPS 的反投影")

    def _forward_project(self, lat: float, lon: float, alt: float):
        """GPSPoint -> 局部坐标点,兼容不同 lanelet2 版本的 forward 签名"""
        gps = None
        if GPSPoint is not None:
            try:
                gps = GPSPoint(lat, lon, alt)
            except TypeError:
                try:
                    gps = GPSPoint(lat, lon)
                except Exception as e:
                    raise RuntimeError(f"无法构造 GPSPoint: {e}") from e
        if gps is None:
            raise RuntimeError("GPSPoint 不可用,无法完成 GPS 到局部坐标的投影")
        try:
            return self.projector.forward(gps)
        except Exception as e:
            raise RuntimeError(f"projector.forward 调用失败: {e}") from e

    # ---------- 查询 ----------

    @map_read
    def list_linestrings(self) -> list[dict[str, Any]]:
        """列出所有 LineString(给前端回显)"""
        if not LANELET2_AVAILABLE:
            return []
        result = []
        centerline_ids = self._centerline_ids()
        for ls in self.map.lineStringLayer:
            if ls.id in centerline_ids and not self._lanes_using_boundary(ls):
                continue
            attributes = dict(ls.attributes)
            if (attributes.get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE}
                    or attributes.get("lanelet_editor_area_outline") == "yes"):
                continue
            coords = []
            for p in ls:
                coords.extend([p.x, p.y, p.z])
            result.append({
                "id": ls.id,
                "attributes": attributes,
                "coords": coords,
            })
        return result

    @map_read
    def list_lanelets(self) -> list[dict[str, Any]]:
        """列出所有 Lanelet"""
        if not LANELET2_AVAILABLE:
            return []
        result = []
        for ll in self.map.laneletLayer:
            result.append({
                "id": ll.id,
                "left_id": ll.leftBound.id,
                "right_id": ll.rightBound.id,
                "attributes": dict(ll.attributes),
            })
        return result

    # ---------- 单元素查询 / 修改 / 删除 ----------

    @map_read
    def get_linestring(self, ls_id: int) -> dict[str, Any] | None:
        """获取单个 LineString,不存在返回 None"""
        if not LANELET2_AVAILABLE:
            return None
        try:
            ls = self.map.lineStringLayer[ls_id]
        except (KeyError, IndexError, RuntimeError):
            return None
        return {
            **self._line_record(ls),
            "attributes": dict(ls.attributes),
            "revision": self.geometry_revision,
            "lanelet_ids": sorted(lane.id for lane in self._lanes_using_boundary(ls)),
        }

    @map_edit
    def update_linestring(
        self, ls_id: int, coords_xyz: list[float] | None, attrs: dict[str, str] | None = None
    ) -> int:
        """Keep the native LineString identity and every dependent reference."""
        if self.map is None or not self.map.lineStringLayer.exists(ls_id):
            raise KeyError(f"LineString #{ls_id} 不存在")
        line = self.map.lineStringLayer[ls_id]
        old_attrs = dict(line.attributes)
        if old_attrs.get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE}:
            raise ValueError("请通过区域或标线编辑它的轮廓")
        new_attrs = {**old_attrs, **(attrs or {})}
        if coords_xyz is None:
            line.attributes = new_attrs
            return ls_id
        if len(coords_xyz) % 3 or len(coords_xyz) < 6 or not all(map(math.isfinite, coords_xyz)):
            raise ValueError("线段须包含至少两个有效三维点")
        original = list(line)
        stored = {(point.x, point.y, point.z): point for point in original}
        positions = [tuple(coords_xyz[index:index + 3]) for index in range(0, len(coords_xyz), 3)]
        preserved = set(positions)
        for position, point in stored.items():
            if position not in preserved and (len(self.map.lineStringLayer.findUsages(point)) > 1
                                               or dict(point.attributes).get("anchor") == "yes"):
                raise ValueError(f"不能移除共享或固定节点 #{point.id}")
        updated = [stored[coords] if coords in stored else Point3d(getId(), *coords) for coords in positions]
        lanes = self._lanes_using_boundary(line)

        def replace_vertices(points):
            for index, point in enumerate(points):
                if index < len(line):
                    line[index] = point
                else:
                    line.append(point)
            while len(line) > len(points):
                del line[len(line) - 1]
            for lane in lanes:
                lane.resetCache()

        try:
            replace_vertices(updated)
            line.attributes = new_attrs
            self._refresh_generated_centerlines(lanes)
        except Exception:
            replace_vertices(original)
            line.attributes = old_attrs
            raise
        return ls_id

    @map_edit
    def delete_linestring(self, ls_id: int) -> bool:
        """删除 LineString

        如果有 Lanelet 引用了该 LineString,抛出 ValueError 提示先删除 Lanelet。
        """
        if not LANELET2_AVAILABLE:
            return False
        try:
            ls = self.map.lineStringLayer[ls_id]
        except (KeyError, IndexError, RuntimeError):
            return False
        self._require_unreferenced("linestring", ls_id)
        stops = [record["id"] for record in self._stop_lines.values() if record["linestring_id"] == ls_id]
        for stop_id in stops:
            self._require_unreferenced("stop_line", stop_id)

        # 检查是否有 Lanelet 引用了该 LineString
        for ll in self.map.laneletLayer:
            if ll.leftBound.id == ls_id or ll.rightBound.id == ls_id:
                raise ValueError(
                    f"LineString {ls_id} 被 Lanelet {ll.id} 引用,请先删除该 Lanelet"
                )

        if self.map.areaLayer.findUsages(ls):
            raise ValueError(f"LineString {ls_id} 被 Area 引用,请先删除该区域")
        replacement = self._copy_map(exclude_lines={ls_id})
        if replacement.lineStringLayer.exists(ls_id):
            raise ValueError(f"LineString {ls_id} 被其他要素引用")
        self.map = replacement
        for stop_id in stops:
            del self._stop_lines[stop_id]
        return True

    def _copy_map(self, *, exclude_lines=frozenset(), exclude_areas=frozenset(),
                  exclude_points=frozenset(), exclude_lanelets=frozenset(), exclude_polygons=frozenset()):
        """Rebuild the map for removals unavailable in the Python layer API."""
        replacement = LaneletMap()
        for layer, excluded in (
            (self.map.pointLayer, exclude_points),
            (self.map.lineStringLayer, exclude_lines),
            (self.map.polygonLayer, exclude_polygons),
            (self.map.laneletLayer, exclude_lanelets),
            (self.map.areaLayer, exclude_areas),
            (self.map.regulatoryElementLayer, ()),
        ):
            for primitive in layer:
                if primitive.id not in excluded:
                    replacement.add(primitive)
        return replacement

    @staticmethod
    def _make_marking(corners: list[Position], heading: float, direction: str,
                      existing=None, marking_id: int | None = None):
        attrs = dict(existing.attributes) if existing else {}
        attrs.update({"subtype": MARKING_SUBTYPE, "directional_arrow": direction, "heading_deg": str(heading)})
        # Preserve imported corner elevations when editing the planar envelope.
        if existing:
            ring = existing.outerBound[0]
            old_points = list(ring)[:-1]
            shift_z = corners[0][2] - sum(point.z for point in old_points) / 4
            points = [
                Point3d(point.id, x, y, point.z + shift_z, dict(point.attributes))
                for (x, y, _), point in zip(corners, old_points, strict=True)
            ]
            outline = LineString3d(ring.id, [*points, points[0]], dict(ring.attributes))
            return Area(existing.id, [outline], [], attrs)
        points = [Point3d(getId(), *corner) for corner in corners]
        outline = LineString3d(getId(), [*points, points[0]], {"type": OUTLINE_TYPE})
        return Area(marking_id or getId(), [outline], [], attrs)

    @staticmethod
    def _read_marking(area) -> dict | None:
        attrs = dict(area.attributes)
        direction = attrs.get("directional_arrow")
        ring = list(area.outerBound)
        if attrs.get("subtype") != MARKING_SUBTYPE or direction not in DIRECTIONS or len(ring) != 1:
            return None
        points = list(ring[0])
        if len(points) != 5 or points[0].id != points[-1].id or area.innerBounds:
            return None
        try:
            heading = float(attrs["heading_deg"])
        except (KeyError, ValueError):
            return None
        corners = [(point.x, point.y, point.z) for point in points[:-1]]
        if not math.isfinite(heading):
            return None
        return {"id": area.id, "direction": direction, "heading_deg": heading, "corners": corners,
                **marking_properties(corners, heading)}

    @map_read
    def list_directional_markings(self) -> list[dict]:
        if self.map is None:
            return []
        return [record for area in self.map.areaLayer if (record := self._read_marking(area)) is not None]

    @map_read
    def get_directional_marking(self, marking_id: int) -> dict | None:
        if self.map is None or not self.map.areaLayer.exists(marking_id):
            return None
        return self._read_marking(self.map.areaLayer[marking_id])

    @map_edit
    def add_directional_marking(self, center: Position, heading: float, length: float,
                                width: float, direction: str, corners: list[Position] | None = None) -> dict:
        heading, expected = marking_geometry(center, heading, length, width, direction)
        if corners is not None:
            if len(corners) != 4 or not all(math.isfinite(coord) for point in corners for coord in point):
                raise ValueError("标线包络必须有四个有效角点")
            if any(math.dist(point[:2], target[:2]) > 0.025
                   for point, target in zip(corners, expected, strict=True)):
                raise ValueError("包络角点与所填朝向或尺寸不一致")
        area = self._make_marking(corners if corners is not None else expected, heading, direction)
        self.map.add(area)
        return self._read_marking(area)

    def _without_marking(self, area):
        ring = area.outerBound[0]
        points = {point.id for point in ring}
        replacement = self._copy_map(exclude_lines={ring.id}, exclude_points=points, exclude_areas={area.id})
        if replacement.areaLayer.exists(area.id) or replacement.lineStringLayer.exists(ring.id):
            raise ValueError(f"导向标线 #{area.id} 被其他要素引用")
        if any(replacement.pointLayer.exists(point_id) for point_id in points):
            raise ValueError(f"导向标线 #{area.id} 的角点被其他要素引用")
        return replacement

    @map_edit
    def update_directional_marking(self, marking_id: int, center: Position, heading: float,
                                   length: float, width: float, direction: str) -> dict | None:
        if self.get_directional_marking(marking_id) is None:
            return None
        heading, corners = marking_geometry(center, heading, length, width, direction)
        previous = self.map.areaLayer[marking_id]
        updated = self._make_marking(corners, heading, direction, previous)
        replacement = self._without_marking(previous)
        replacement.add(updated)
        self.map = replacement
        return self._read_marking(updated)

    @map_edit
    def delete_directional_marking(self, marking_id: int) -> bool:
        if self.get_directional_marking(marking_id) is None:
            return False
        self.map = self._without_marking(self.map.areaLayer[marking_id])
        return True

    @staticmethod
    def _line_record(line) -> dict:
        return {"id": line.id, "point_ids": [p.id for p in line],
                "coords": [coord for p in line for coord in (p.x, p.y, p.z)]}

    def _centerline_record(self, lane) -> dict | None:
        center = lane.centerline
        if center.id == 0:
            return None
        source = "generated" if center.id in self._generated_centerline_ids else "existing"
        if dict(lane.attributes).get("direction") == "backward":
            center = center.invert()
        return {**self._line_record(center), "source": source}

    def _centerline_ids(self) -> set[int]:
        return {center.id for lane in self.map.laneletLayer if (center := lane.centerline).id != 0}

    def _calculate_centerline(self, lane, center_id: int):
        left, right = ([(p.x, p.y) for p in bound] for bound in (lane.leftBound, lane.rightBound))
        if lane.leftBound.id == lane.rightBound.id or any(
            len(bound) < 2 or any(math.dist(a, b) < 1e-6 for a, b in pairwise(bound)) or
            self._has_self_intersection(bound) for bound in (left, right)
        ):
            raise ValueError("车道边界退化或自交")
        if not all(math.isfinite(v) for bound in (lane.leftBound, lane.rightBound)
                   for point in bound for v in (point.x, point.y, point.z)):
            raise ValueError("车道边界坐标无效")
        if self._linestrings_min_distance(left, right) < 1e-6:
            raise ValueError("车道左右边界相交")
        if math.dist(left[0], right[-1]) + math.dist(left[-1], right[0]) < (
            math.dist(left[0], right[0]) + math.dist(left[-1], right[-1]) - 1e-6
        ):
            raise ValueError("车道左右边界方向不一致")
        temporary = Lanelet(lane.id, lane.leftBound, lane.rightBound)
        coords = [(p.x, p.y, p.z) for p in temporary.centerline]
        if len(coords) < 2 or not all(math.isfinite(v) for point in coords for v in point) or any(
            math.dist(a[:2], b[:2]) < 1e-6 for a, b in pairwise(coords)
        ):
            raise ValueError("无法计算有效的中心线")
        return LineString3d(center_id, [Point3d(getId(), *point) for point in coords])

    def _install_centerlines(self, candidates):
        previous = []
        for lane, _ in candidates:
            center = lane.centerline
            stored = self.map.lineStringLayer[center.id] if center.id else LineString3d(0, [])
            if center.inverted() != stored.inverted():
                stored = stored.invert()
            previous.append((lane, stored))
        try:
            for lane, center in candidates:
                lane.centerline = center
            self._check_feature_links(self._features)
            self.map = self._copy_map(
                exclude_lines={center.id for _, center in previous if center.id},
                exclude_points={point.id for _, center in previous if center.id for point in center},
            )
        except Exception:
            for lane, center in previous:
                lane.centerline = center
                lane.resetCache()
            raise
        self._generated_centerline_ids.update(center.id for _, center in candidates)

    @map_read
    def generate_centerlines(self, revision: int, lanelet_id: int | None = None,
                             *, lanelet_ids: list[int] | None = None) -> dict:
        self._check_geometry_revision(revision)
        if lanelet_id is not None:
            if not self.map.laneletLayer.exists(lanelet_id):
                raise KeyError(f"Lanelet #{lanelet_id} 不存在")
            lanelet_ids = [lanelet_id]
        if lanelet_ids is None:
            lanes = sorted(self.map.laneletLayer, key=lambda lane: lane.id)
        else:
            self._check_lanelet_ids(lanelet_ids, 0)
            lanes = [self.map.laneletLayer[lane_id] for lane_id in lanelet_ids]
        candidates = []
        report = {"generated": 0, "updated": 0, "skipped": 0, "errors": [], "lanes": [],
                  "valid": 0, "revision": revision}
        for lane in lanes:
            try:
                center = lane.centerline
                if center.id and center.id not in self._generated_centerline_ids:
                    report["valid"] += 1
                    report["skipped"] += 1
                    continue
                generated = self._calculate_centerline(lane, center.id or getId())
                candidates.append((lane, generated))
                report["valid"] += 1
                report["updated" if center.id else "generated"] += 1
            except (ValueError, RuntimeError) as error:
                report["errors"].append({"id": lane.id, "reason": str(error)})
        if candidates:
            self._install_centerlines(candidates)
            self.geometry_revision += 1
            report["revision"] = self.geometry_revision
            report["lanes"] = [self.get_lanelet(lane.id) for lane, _ in candidates]
        return report

    def _editable_boundary(self, ls_id: int):
        if self.map is None or not self.map.lineStringLayer.exists(ls_id):
            raise KeyError(f"边界 #{ls_id} 不存在")
        line = self.map.lineStringLayer[ls_id]
        attrs = dict(line.attributes)
        lanes = self._lanes_using_boundary(line)
        if not lanes and not attrs.get("boundary_roles") and attrs.get("type") not in {
            "road_border", "curbstone", "line_thin", "line_thick"
        }:
            raise ValueError(f"线段 #{ls_id} 不属于道路或车道边界")
        return line, lanes

    def _vertex_references(self, boundary_id: int, point_id: int):
        line, _ = self._editable_boundary(boundary_id)
        point = next((point for point in line if point.id == point_id), None)
        if point is None:
            raise KeyError(f"边界 #{boundary_id} 不包含节点 #{point_id}")
        lines = sorted(self.map.lineStringLayer.findUsages(point), key=lambda line: line.id)
        lanes = {lane.id: lane for line in lines for lane in self._lanes_using_boundary(line)}
        return point, lines, [lanes[lane_id] for lane_id in sorted(lanes)]

    @map_read
    def boundary_vertex(self, boundary_id: int, point_id: int) -> dict:
        point, lines, lanes = self._vertex_references(boundary_id, point_id)
        return {"id": point.id, "coords": [point.x, point.y, point.z],
                "line_ids": [line.id for line in lines], "lanelet_ids": [lane.id for lane in lanes],
                "revision": self.geometry_revision}

    @map_edit
    def move_boundary_vertex(self, boundary_id: int, point_id: int, revision: int, coords: Position) -> dict:
        self._check_geometry_revision(revision)
        if len(coords) != 3 or not all(math.isfinite(value) for value in coords):
            raise ValueError("需要三个有效的坐标值")
        point, lines, lanes = self._vertex_references(boundary_id, point_id)
        original = (point.x, point.y, point.z)
        if tuple(coords) == original:
            raise ValueError("顶点坐标未变化")
        changes = {}
        for line in lines:
            before = [(item.x, item.y) for item in line]
            after = [tuple(coords[:2]) if item.id == point_id else (item.x, item.y) for item in line]
            if before != after:
                changes[line.id] = (before, after)
        self._validate_boundary_changes(changes, lanes)
        self._set_boundary_geometry([point], [original], [coords], lanes)
        return {**self.boundary_vertex(boundary_id, point_id), "revision": revision + 1,
                "original": original, "lines": [self.get_linestring(line.id) for line in lines],
                "lanes": [self.get_lanelet(lane.id) for lane in lanes]}

    def _boundary_context(self, ls_id: int):
        line, lanes = self._editable_boundary(ls_id)
        points = list(line)
        if len(points) < 3:
            raise ValueError("边界至少需要三个有效顶点")
        pinned = {0, len(points) - 1}
        for index, point in enumerate(points[1:-1], start=1):
            if dict(point.attributes).get("anchor") == "yes" or len(self.map.lineStringLayer.findUsages(point)) > 1:
                pinned.add(index)
        return points, pinned, lanes

    @map_read
    def preview_boundary_smoothing(self, ls_id: int, strength: float, max_offset: float) -> dict:
        points, pinned, lanes = self._boundary_context(ls_id)
        original = [(p.x, p.y, p.z) for p in points]
        candidate = smooth_boundary(original, pinned, strength)
        displacement = self._validate_boundary_geometry(ls_id, original, candidate, pinned, lanes, max_offset)
        if displacement < 1e-9:
            raise ValueError("在锁定锚点后没有可平滑的线形变化")
        return {"id": ls_id, "revision": self.geometry_revision,
                "original": [v for p in original for v in p], "candidate": [v for p in candidate for v in p],
                "max_displacement": displacement, "anchor_indices": sorted(pinned), "lanelet_ids": [lane.id for lane in lanes]}

    def _validate_boundary_geometry(self, ls_id, original, candidate, pinned, lanes, max_offset):
        if not math.isfinite(max_offset) or max_offset <= 0:
            raise ValueError("最大偏移须为正数")
        if len(original) != len(candidate) or any(not all(map(math.isfinite, point)) for point in candidate):
            raise ValueError("候选顶点数量或坐标无效")
        if any(candidate[index] != original[index] for index in pinned):
            raise ValueError("端点或共享锚点发生变化")
        if [p[2] for p in candidate] != [p[2] for p in original]:
            raise ValueError("候选高程发生变化")
        displacement = max_displacement(original, candidate)
        if displacement > max_offset:
            raise ValueError(f"候选偏移 {displacement:.3f} m 超过允许值 {max_offset:.3f} m")
        before, after = ([p[:2] for p in points] for points in (original, candidate))
        self._validate_boundary_changes({ls_id: (before, after)}, lanes)
        return displacement

    def _validate_boundary_changes(self, changes, lanes):
        if not changes:
            return
        centerline_ids = self._centerline_ids()
        ignored = {OUTLINE_TYPE, hd.OUTLINE_TYPE, "stop_line"}
        for ls_id, (before, after) in changes.items():
            ring = self.map.lineStringLayer[ls_id]
            if dict(ring.attributes).get("type") in ignored and not self._lanes_using_boundary(ring):
                continue
            for (a, b), (c, d) in zip(pairwise(before), pairwise(after), strict=True):
                dx, dy = d[0] - c[0], d[1] - c[1]
                alignment = (b[0] - a[0]) * dx + (b[1] - a[1]) * dy
                if (a, b) != (c, d) and (math.hypot(dx, dy) < 1e-6 or alignment <= 0):
                    raise ValueError(f"边界 #{ls_id} 出现退化或反向线段")
            if self._has_self_intersection(after):
                raise ValueError(f"边界 #{ls_id} 自交")
            bounds = self._bbox(after)
            for other in self.map.lineStringLayer:
                if other.id == ls_id or other.id in centerline_ids or dict(other.attributes).get("type") in ignored:
                    continue
                old_neighbor, new_neighbor = self._boundary_xy(other, changes)
                if len(new_neighbor) < 2 or not self._bbox_overlap(bounds, self._bbox(new_neighbor), 0):
                    continue
                segments = list(zip(pairwise(old_neighbor), pairwise(new_neighbor), strict=True))
                if any(self._boundary_segments_cross(c, d, w, x) and not self._boundary_segments_cross(a, b, u, v)
                       for (a, b), (c, d) in zip(pairwise(before), pairwise(after), strict=True)
                       for (u, v), (w, x) in segments):
                    raise ValueError(f"候选与相邻边界 #{other.id} 新增交叉")
        for lane in lanes:
            before_left, after_left = self._boundary_xy(lane.leftBound, changes)
            before_right, after_right = self._boundary_xy(lane.rightBound, changes)
            attrs = dict(lane.attributes)
            minimum = float(attrs.get("minimum_width", 0.5))
            old_width = self._linestrings_min_distance(before_left, before_right)
            new_width = self._linestrings_min_distance(after_left, after_right)
            if new_width + 1e-6 < min(minimum, old_width):
                raise ValueError(f"Lanelet #{lane.id} 最小宽度 {new_width:.3f} m 不满足约束")
            if "maximum_width" in attrs:
                maximum = float(attrs["maximum_width"])
                for before, after, old_opposite, new_opposite in (
                    (before_left, after_left, before_right, after_right),
                    (before_right, after_right, before_left, after_left),
                ):
                    if self._widest(after, new_opposite) > max(maximum, self._widest(before, old_opposite)) + 1e-6:
                        raise ValueError(f"Lanelet #{lane.id} 最大宽度超过约束")

    @staticmethod
    def _boundary_segments_cross(a, b, c, d):
        # A common endpoint is a legal seam. Collinear overlap beyond it still crosses.
        shared = set((a, b)).intersection((c, d))
        if len(shared) == 1:
            point, = shared
            first = b if a == point else a
            other = d if c == point else c
            return (_orient(*point, *first, *other) == 0 and
                    sum((x - origin) * (y - origin) for x, y, origin in zip(first, other, point, strict=True)) > 0)
        return _seg_intersect_2d(a, b, c, d)

    @staticmethod
    def _boundary_xy(line, changes):
        if line.id not in changes:
            points = [(point.x, point.y) for point in line]
            return points, points
        before, after = changes[line.id]
        return (before[::-1], after[::-1]) if line.inverted() else (before, after)

    @staticmethod
    def _widest(line, opposite):
        return max(min(_point_seg_dist_2d(*point, *a, *b) for a, b in pairwise(opposite)) for point in line)

    def _check_geometry_revision(self, revision: int) -> None:
        if revision != self.geometry_revision:
            raise RuntimeError("地图版本已变化，请重新预览")

    def _set_boundary_geometry(self, points, original, candidate, lanes):
        try:
            for point, (x, y, z) in zip(points, candidate, strict=True):
                if (point.x, point.y, point.z) != (x, y, z):
                    point.x, point.y, point.z = x, y, z
            for lane in lanes:
                lane.resetCache()
            self._refresh_generated_centerlines(lanes)
        except Exception:
            for point, (x, y, z) in zip(points, original, strict=True):
                point.x, point.y, point.z = x, y, z
            for lane in lanes:
                lane.resetCache()
            raise

    def _refresh_generated_centerlines(self, lanes):
        generated = [(lane, self._calculate_centerline(lane, lane.centerline.id)) for lane in lanes
                     if lane.centerline.id in self._generated_centerline_ids]
        self._install_centerlines(generated)

    @map_edit
    def commit_boundary_smoothing(self, ls_id: int, revision: int, strength: float, max_offset: float) -> dict:
        self._check_geometry_revision(revision)
        preview = self.preview_boundary_smoothing(ls_id, strength, max_offset)
        points, _, lanes = self._boundary_context(ls_id)
        original = [(point.x, point.y, point.z) for point in points]
        values = preview["candidate"]
        candidate = [tuple(values[i:i + 3]) for i in range(0, len(values), 3)]
        self._set_boundary_geometry(points, original, candidate, lanes)
        return {**preview, "revision": revision + 1, "coords": values,
                "lanes": [self.get_lanelet(lane.id) for lane in lanes]}

    @map_edit
    def restore_boundary_geometry(self, ls_id: int, revision: int, coords: list[float], max_offset: float) -> dict:
        self._check_geometry_revision(revision)
        if len(coords) % 3:
            raise ValueError("候选须包含完整三维坐标")
        points, pinned, lanes = self._boundary_context(ls_id)
        original = [(p.x, p.y, p.z) for p in points]
        candidate = [tuple(coords[i:i + 3]) for i in range(0, len(coords), 3)]
        self._validate_boundary_geometry(ls_id, original, candidate, pinned, lanes, max_offset)
        self._set_boundary_geometry(points, original, candidate, lanes)
        return {"id": ls_id, "revision": revision + 1, "coords": coords,
                "lanes": [self.get_lanelet(lane.id) for lane in lanes]}

    # ---------- Lanelet 单元素查询 / 修改 / 删除 ----------

    @map_read
    def get_lanelet(self, ll_id: int) -> dict[str, Any] | None:
        """获取单个 Lanelet(含左右边界坐标)

        返回 {id, left_id, right_id, attrs, left_coords, right_coords}
        不存在返回 None。
        """
        if not LANELET2_AVAILABLE:
            return None
        try:
            ll = self.map.laneletLayer[ll_id]
        except (KeyError, IndexError, RuntimeError):
            return None

        left = self._line_record(ll.leftBound)
        right = self._line_record(ll.rightBound)
        return {
            "id": ll.id, "attrs": dict(ll.attributes), "revision": self.geometry_revision,
            "left_id": left["id"], "right_id": right["id"],
            "left_coords": left["coords"], "right_coords": right["coords"],
            "left_point_ids": left["point_ids"], "right_point_ids": right["point_ids"],
            "centerline": self._centerline_record(ll),
        }

    @map_edit
    def update_lanelet(
        self,
        ll_id: int,
        left_id: int | None = None,
        right_id: int | None = None,
        attrs: dict[str, str] | None = None,
    ) -> int:
        """更新 Lanelet 的左右边界或属性

        由于 lanelet2 的 Lanelet 创建后绑定关系固定,需先删除旧 Lanelet 再创建新的。
        - left_id / right_id 为 None 时保留原值
        - attrs 为 None 时保留原属性,否则整体替换为新属性
        返回新的 Lanelet ID。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")

        try:
            old_ll = self.map.laneletLayer[ll_id]
        except (KeyError, IndexError, RuntimeError) as e:
            raise ValueError(f"Lanelet {ll_id} 不存在") from e

        # 未提供的字段保留原值
        new_left_id = left_id if left_id is not None else old_ll.leftBound.id
        new_right_id = right_id if right_id is not None else old_ll.rightBound.id
        final_attrs = dict(old_ll.attributes) if attrs is None else dict(attrs)

        # 校验左右边界 LineString 存在(在删除旧 Lanelet 之前校验,避免半成品状态)
        try:
            new_left = self.map.lineStringLayer[new_left_id]
            new_right = self.map.lineStringLayer[new_right_id]
        except (KeyError, IndexError, RuntimeError) as e:
            raise ValueError(
                f"左右边界 LineString 不存在: left={new_left_id}, right={new_right_id}"
            ) from e

        geometry_changed = new_left_id != old_ll.leftBound.id or new_right_id != old_ll.rightBound.id
        if not geometry_changed:
            old_ll.attributes = final_attrs
            return old_ll.id
        original_left, original_right = old_ll.leftBound, old_ll.rightBound
        original_attrs = dict(old_ll.attributes)
        try:
            if new_left_id != original_left.id:
                old_ll.leftBound = new_left
            if new_right_id != original_right.id:
                old_ll.rightBound = new_right
            old_ll.attributes = final_attrs
            old_ll.resetCache()
            self._refresh_generated_centerlines([old_ll])
        except Exception:
            old_ll.leftBound, old_ll.rightBound = original_left, original_right
            old_ll.attributes = original_attrs
            old_ll.resetCache()
            raise
        return old_ll.id

    @map_edit
    def delete_lanelet(self, ll_id: int) -> bool:
        """删除 Lanelet,不存在返回 False"""
        if not LANELET2_AVAILABLE:
            return False
        try:
            lane = self.map.laneletLayer[ll_id]
        except (KeyError, IndexError, RuntimeError):
            return False
        self._require_unreferenced("lanelet", ll_id)
        if any(record.get("lanelet_id") == ll_id for record in [*self._traffic_lights.values(), *self._stop_lines.values()]):
            raise ValueError(f"Lanelet #{ll_id} 被信号灯或停止线引用")
        if any(ll_id in record.get("lanelet_ids", []) for record in self._regulatory_elements.values()):
            raise ValueError(f"Lanelet #{ll_id} 被交通规则引用")
        center = lane.centerline
        generated = center.id in self._generated_centerline_ids
        replacement = self._copy_map(
            exclude_lanelets={ll_id},
            exclude_lines={center.id} if generated else (),
            exclude_points={point.id for point in center} if generated else (),
        )
        if replacement.laneletLayer.exists(ll_id):
            raise ValueError(f"Lanelet {ll_id} 被其他要素引用")
        self.map = replacement
        if generated:
            self._generated_centerline_ids.discard(center.id)
        return True

    # ---------- 拓扑关系(前驱/后继) ----------

    @map_edit
    def set_lanelet_relations(
        self,
        ll_id: int,
        predecessor_ids: list[int] | None,
        successor_ids: list[int] | None,
    ) -> bool:
        """设置 Lanelet 的前驱/后继关系

        简化实现: 将关系存储在 Lanelet 的 attributes 中,
        "predecessor" / "successor" 为逗号分隔的 ID 字符串。
        - None: 不修改该方向的关系
        - 空列表: 清除该方向的关系(删除对应 attribute)
        - 非空列表: 设置为逗号分隔字符串
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        try:
            ll = self.map.laneletLayer[ll_id]
        except (KeyError, IndexError, RuntimeError) as e:
            raise ValueError(f"Lanelet {ll_id} 不存在") from e

        attrs = ll.attributes
        if predecessor_ids is not None:
            if len(predecessor_ids) == 0:
                # 清除前驱关系
                try:
                    del attrs["predecessor"]
                except KeyError:
                    pass
            else:
                attrs["predecessor"] = ",".join(str(i) for i in predecessor_ids)

        if successor_ids is not None:
            if len(successor_ids) == 0:
                # 清除后继关系
                try:
                    del attrs["successor"]
                except KeyError:
                    pass
            else:
                attrs["successor"] = ",".join(str(i) for i in successor_ids)
        return True

    @map_read
    def get_lanelet_relations(self, ll_id: int) -> dict[str, Any] | None:
        """获取 Lanelet 的前驱/后继关系

        返回 {id, predecessor: [int], successor: [int]}
        不存在返回 None。
        """
        if not LANELET2_AVAILABLE:
            return None
        try:
            ll = self.map.laneletLayer[ll_id]
        except (KeyError, IndexError, RuntimeError):
            return None

        attrs = dict(ll.attributes)
        return {
            "id": ll.id,
            "predecessor": self._parse_id_list(attrs.get("predecessor", "")),
            "successor": self._parse_id_list(attrs.get("successor", "")),
        }

    @map_edit
    def update_line_properties(self, ls_id: int, line_type: str, subtype: str, roles: list[str]) -> dict:
        item = self.get_linestring(ls_id)
        if item is None:
            raise KeyError(f"线段 #{ls_id} 不存在")
        old = item["attributes"]
        options = {
            "line_thin": {"solid", "dashed", "dotted"}, "line_thick": {"solid", "dashed", "dotted"},
            "curbstone": {"low", "high"}, "virtual": {""},
            "road_border": {"solid", "dashed"}, "stop_line": {"solid", "dashed"},
        }
        same_subtype = line_type == old.get("type") and subtype == old.get("subtype", "")
        if (old.get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE} or line_type not in options
                or (subtype not in options[line_type] and not same_subtype)):
            raise ValueError("不支持该线段类型或子类型")
        if not set(roles) <= hd.BOUNDARY_ROLES or (line_type == "stop_line" and roles):
            raise ValueError("该类型不支持所选边界角色")

        native = self.map.lineStringLayer[ls_id]
        stops = {key for key, stop in self._stop_lines.items() if stop["linestring_id"] == ls_id}
        replacement = self._stop_lines.copy()
        if line_type == "stop_line" and item["lanelet_ids"]:
            raise ValueError("线段正作为 Lanelet 边界使用，不能转换为停止线")
        if line_type != old.get("type") and "stop_line" in {line_type, old.get("type")}:
            if any(parameter.id == ls_id
                   for rule in self.map.regulatoryElementLayer
                   for parameters in rule.parameters.values()
                   for parameter in parameters):
                raise ValueError("线段被原生交通规则引用，无法转换停止线类型")
        if line_type == "stop_line":
            if not stops and old.get("type") != "stop_line":
                stop_id = getId()
                replacement[stop_id] = {"id": stop_id, "linestring_id": ls_id, "lanelet_id": None}
        else:
            for stop_id in stops:
                self._require_unreferenced("stop_line", stop_id)
                del replacement[stop_id]

        attrs = {**old, "type": line_type, "subtype": subtype, "boundary_roles": ",".join(sorted(set(roles)))}
        previous_stops = self._stop_lines
        native.attributes = attrs
        self._stop_lines = replacement
        try:
            self._check_feature_links(self._features)
        except Exception:
            native.attributes = old
            self._stop_lines = previous_stops
            raise
        return {**item, "attributes": attrs, "revision": self.geometry_revision + 1}

    @map_edit
    def set_boundary_roles(self, ls_id: int, roles: list[str]) -> dict:
        item = self.get_linestring(ls_id)
        if item is None:
            raise KeyError(f"边界 #{ls_id} 不存在")
        if not set(roles) <= hd.BOUNDARY_ROLES or item["attributes"].get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE, "stop_line"}:
            raise ValueError("该对象不适用道路或车道边界角色")
        attrs = item["attributes"]
        attrs["boundary_roles"] = ",".join(sorted(set(roles)))
        self.map.lineStringLayer[ls_id].attributes = attrs
        return {**item, "attributes": attrs, "revision": self.geometry_revision + 1}

    @staticmethod
    def _serialize_feature(feature_id: int, feature: hd.MapFeature) -> dict:
        return {"id": feature_id, **feature.model_dump(mode="json")}

    @map_read
    def list_hd_features(self) -> list[dict]:
        return [self._serialize_feature(feature_id, feature) for feature_id, feature in sorted(self._features.items())]

    @map_read
    def get_hd_feature(self, feature_id: int) -> dict | None:
        feature = self._features.get(feature_id)
        return self._serialize_feature(feature_id, feature) if feature is not None else None

    @map_read
    def hd_feature_display(self, feature_id: int) -> dict | None:
        from .opendrive_export import Path as Centerline
        feature = self._features.get(feature_id)
        if feature is None:
            return None
        record = self._serialize_feature(feature_id, feature)
        paths = []
        if isinstance(feature, hd.RoadGroup):
            for lane_id in feature.lanelet_ids:
                paths.append([[point.x, point.y, point.z] for point in self.map.laneletLayer[lane_id].centerline])
        elif isinstance(feature, hd.SpeedLimit):
            group = self._features.get(feature.target_id) if feature.scope == "road_group" else None
            lanes = group.lanelet_ids if isinstance(group, hd.RoadGroup) else [feature.target_id]
            if isinstance(group, hd.RoadGroup) and group.reference_boundary_id is not None:
                points = self.map.lineStringLayer[group.reference_boundary_id]
                reference = Centerline([(p.x, p.y, p.z) for p in points])
            else:
                reference = None
            for lane_id in lanes:
                native = self.map.laneletLayer[lane_id]
                direction = dict(native.attributes).get("direction", "forward")
                if feature.direction not in {"both", direction}:
                    continue
                line = Centerline([(p.x, p.y, p.z) for p in native.centerline])
                ratio = line.length / reference.length if reference else 1
                start = feature.start * ratio
                end = feature.end * ratio if feature.end is not None else line.length
                stations = [start, *(s for s in line.stations if start < s < end), end]
                paths.append([line.interpolate(s) for s in stations])
        elif isinstance(feature, hd.SignalControl):
            if feature.stop_line_id is not None:
                stop = self._stop_lines[feature.stop_line_id]
                path = self.map.lineStringLayer[stop["linestring_id"]]
                paths.append([[point.x, point.y, point.z] for point in path])
            elif feature.crosswalk_id is not None:
                paths.append(self._features[feature.crosswalk_id].ring)
        if paths:
            record["display_paths"] = paths
        return record

    def _require_unreferenced(self, kind: str, element_id: int):
        for feature_id, feature in self._features.items():
            if hd.references(feature, kind, element_id):
                raise ValueError(f"#{element_id} 被 {feature.kind} #{feature_id} 引用")

    def _check_lanelet_ids(self, ids: list[int], feature_id: int):
        if len(ids) != len(set(ids)):
            raise ValueError(f"要素 #{feature_id} 包含重复车道")
        for lane_id in ids:
            if not self.map.laneletLayer.exists(lane_id):
                raise ValueError(f"要素 #{feature_id} 引用不存在的 Lanelet #{lane_id}")

    def _check_feature_links(self, features: dict[int, hd.MapFeature]):
        assigned: dict[int, int] = {}
        speed_rules = []
        for feature_id, feature in features.items():
            self._check_lanelet_ids(getattr(feature, "lanelet_ids", []), feature_id)
            road_group_id = getattr(feature, "road_group_id", None)
            if road_group_id is not None and not isinstance(features.get(road_group_id), hd.RoadGroup):
                raise ValueError(f"要素 #{feature_id} 引用不存在的道路组 #{road_group_id}")
            if isinstance(feature, hd.RoadGroup):
                for lane_id in feature.lanelet_ids:
                    if lane_id in assigned:
                        raise ValueError(f"车道 #{lane_id} 同时属于道路组 #{assigned[lane_id]} 和 #{feature_id}")
                    assigned[lane_id] = feature_id
                references = [*feature.boundary_ids]
                if feature.reference_boundary_id is not None:
                    references.append(feature.reference_boundary_id)
                for boundary_id in references:
                    boundary = self.get_linestring(boundary_id)
                    if boundary is None or boundary["attributes"].get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE, "stop_line"}:
                        raise ValueError(f"道路组 #{feature_id} 的边界 #{boundary_id} 无效")
            if isinstance(feature, hd.AreaFeature):
                if self._has_self_intersection([point[:2] for point in feature.ring]):
                    raise ValueError(f"区域 #{feature_id} 的外环自交")
                if feature.kind == "junction":
                    self._check_connections(feature_id, feature.connections)
                elif feature.connections:
                    raise ValueError(f"{feature.kind} #{feature_id} 不支持路口连接")
            if isinstance(feature, hd.PointFeature) and feature.rule_id is not None:
                if feature.kind != "traffic_sign" or not isinstance(features.get(feature.rule_id), hd.SpeedLimit):
                    raise ValueError(f"要素 #{feature_id} 的限速规则无效")
            if isinstance(feature, hd.SignalControl):
                self._check_signal(feature_id, feature, features)
            if isinstance(feature, hd.SpeedLimit):
                self._check_speed_scope(feature_id, feature, features)
                speed_rules.append((feature_id, feature))
        for index, (feature_id, rule) in enumerate(speed_rules):
            for other_id, other in speed_rules[index + 1:]:
                if ((rule.scope, rule.target_id) == (other.scope, other.target_id)
                    and hd.directions_overlap(rule, other) and hd.intervals_overlap(rule, other)
                    and not math.isclose(hd.speed_kmh(rule), hd.speed_kmh(other), rel_tol=1e-9)):
                    raise ValueError(f"限速 #{feature_id} 与 #{other_id} 在同级范围内冲突")

    def _check_connections(self, feature_id: int, connections: list[hd.JunctionConnection]):
        seen = set()
        for item in connections:
            ids = item.incoming_id, item.connecting_id, item.outgoing_id
            self._check_lanelet_ids(list(ids), feature_id)
            if ids in seen:
                raise ValueError(f"路口 #{feature_id} 重复声明行驶连接 {ids}")
            seen.add(ids)
            if not item.allowed:
                continue
            lanes = [self.map.laneletLayer[lane_id] for lane_id in ids]
            lanes = [lane.invert() if dict(lane.attributes).get("direction") == "backward" else lane for lane in lanes]
            for source, target in pairwise(lanes):
                ends = [source.leftBound[-1], source.rightBound[-1]]
                starts = [target.leftBound[0], target.rightBound[0]]
                if any(math.dist((a.x, a.y, a.z), (b.x, b.y, b.z)) > 0.25 for a, b in zip(ends, starts, strict=True)):
                    raise ValueError(f"路口 #{feature_id} 的 Lanelet #{source.id} 与 #{target.id} 端点不衔接")

    def _check_signal(self, feature_id: int, feature: hd.SignalControl, features: dict[int, hd.MapFeature]):
        if feature.signal_id not in self._traffic_lights:
            raise ValueError(f"灯控 #{feature_id} 引用不存在的信号灯 #{feature.signal_id}")
        if feature.crosswalk_id is not None:
            crosswalk = features.get(feature.crosswalk_id)
            if (not isinstance(crosswalk, hd.AreaFeature) or crosswalk.kind != "crosswalk"
                or feature.lanelet_ids or feature.stop_line_id is not None):
                raise ValueError(f"行人灯控 #{feature_id} 须关联有效人行横道")
        elif not feature.lanelet_ids or feature.stop_line_id not in self._stop_lines:
            raise ValueError(f"机动车灯控 #{feature_id} 须关联受控车道和停止线")
        else:
            stop = self._stop_lines[feature.stop_line_id]
            if stop["lanelet_id"] is not None and stop["lanelet_id"] not in feature.lanelet_ids:
                raise ValueError(f"灯控 #{feature_id} 的停止线不属于所选车道")

    def _check_speed_scope(self, feature_id: int, feature: hd.SpeedLimit, features: dict[int, hd.MapFeature]):
        if feature.scope == "lanelet":
            self._check_lanelet_ids([feature.target_id], feature_id)
            line = self.map.laneletLayer[feature.target_id].centerline
        else:
            group = features.get(feature.target_id)
            if not isinstance(group, hd.RoadGroup):
                raise ValueError(f"限速 #{feature_id} 的道路组不存在")
            line = (self.map.lineStringLayer[group.reference_boundary_id] if group.reference_boundary_id is not None
                    else self.map.laneletLayer[group.lanelet_ids[0]].centerline)
        length = sum(math.hypot(a.x - b.x, a.y - b.y) for a, b in pairwise(line))
        if feature.start >= length or (feature.end is not None and not feature.start < feature.end <= length + 1e-6):
            raise ValueError(f"限速 #{feature_id} 的适用区间超过 0–{length:.3f} m 或端点顺序错误")

    def _build_native_feature(self, feature_id: int, feature: hd.MapFeature):
        attrs = {**feature.attrs, "type": feature.kind, "name": feature.name}
        if isinstance(feature, hd.AreaFeature):
            points = [Point3d(getId(), *position) for position in feature.ring[:-1]]
            ring = LineString3d(getId(), [*points, points[0]], {"type": hd.OUTLINE_TYPE})
            return Area(feature_id, [ring], [], {"subtype": feature.kind, **attrs})
        if isinstance(feature, hd.PointFeature):
            return Point3d(feature_id, *feature.position, attrs)
        return None

    def _without_native_feature(self, feature_id: int, feature: hd.MapFeature):
        if isinstance(feature, hd.AreaFeature):
            area = self.map.areaLayer[feature_id]
            lines = {line.id for line in area.outerBound}
            points = {point.id for line in area.outerBound for point in line}
            replacement = self._copy_map(exclude_areas={feature_id}, exclude_lines=lines, exclude_points=points)
            if replacement.areaLayer.exists(feature_id) or any(replacement.lineStringLayer.exists(line_id) for line_id in lines):
                raise ValueError(f"区域 #{feature_id} 被原生地图要素引用")
            return replacement
        if isinstance(feature, hd.PointFeature):
            replacement = self._copy_map(exclude_points={feature_id})
            if replacement.pointLayer.exists(feature_id):
                raise ValueError(f"点状要素 #{feature_id} 被原生地图要素引用")
            return replacement
        return self.map

    @map_edit
    def put_hd_feature(self, feature: hd.MapFeature, feature_id: int | None = None) -> dict:
        if self.map is None:
            raise ValueError("Lanelet2 地图不可用")
        previous = self._features.get(feature_id) if feature_id is not None else None
        if feature_id is not None and previous is None:
            raise KeyError(f"要素 #{feature_id} 不存在")
        if previous is not None and previous.kind != feature.kind:
            raise ValueError("现有要素不能更换类型")
        feature_id = feature_id if feature_id is not None else getId()
        features = {**self._features, feature_id: feature}
        self._check_feature_links(features)
        primitive = self._build_native_feature(feature_id, feature)
        replacement = self._without_native_feature(feature_id, previous) if previous is not None else self.map
        if primitive is not None:
            replacement.add(primitive)
        self.map, self._features = replacement, features
        return self._serialize_feature(feature_id, feature)

    @map_edit
    def delete_hd_feature(self, feature_id: int) -> bool:
        previous = self._features.get(feature_id)
        if previous is None:
            return False
        features = {key: value for key, value in self._features.items() if key != feature_id}
        self._check_feature_links(features)
        self.map, self._features = self._without_native_feature(feature_id, previous), features
        return True

    @map_read
    def effective_speed(self, lanelet_id: int, station: float, direction: str) -> dict | None:
        if not math.isfinite(station) or station < 0 or direction not in {"forward", "backward"}:
            raise ValueError("限速查询须指定正向或反向，以及有效的里程")
        self._check_lanelet_ids([lanelet_id], lanelet_id)
        center = self.map.laneletLayer[lanelet_id].centerline
        length = sum(math.hypot(a.x - b.x, a.y - b.y) for a, b in pairwise(center))
        if station > length:
            return None
        group = next((key for key, item in self._features.items()
                      if isinstance(item, hd.RoadGroup) and lanelet_id in item.lanelet_ids), None)
        for scope, target in (("lanelet", lanelet_id), ("road_group", group)):
            for key, rule in sorted(self._features.items()):
                if isinstance(rule, hd.SpeedLimit) and (rule.scope, rule.target_id) == (scope, target):
                    if rule.direction in {direction, "both"} and rule.start <= station < (rule.end or math.inf):
                        return {**self._serialize_feature(key, rule), "kmh": hd.speed_kmh(rule)}
        return None

    @map_read
    def get_all_relations(self) -> list[dict[str, Any]]:
        """获取所有 Lanelet 的拓扑关系"""
        if not LANELET2_AVAILABLE:
            return []
        result = []
        for ll in self.map.laneletLayer:
            attrs = dict(ll.attributes)
            result.append({
                "id": ll.id,
                "predecessor": self._parse_id_list(attrs.get("predecessor", "")),
                "successor": self._parse_id_list(attrs.get("successor", "")),
            })
        return result

    # ---------- 拓扑关系自动建议 ----------

    def suggest_topology(self, max_distance: float = 5.0) -> list[dict[str, Any]]:
        """根据空间距离自动建议 Lanelet 之间的前驱/后继关系

        规则:
        1. Lanelet A 的终点(左边界最后一点)与 Lanelet B 的起点(左边界第一点)距离 < max_distance
        2. A 和 B 方向一致(都为 forward 或都为 backward)
        3. A 和 B 当前没有拓扑关系

        返回: [{from_id, to_id, distance, relation: 'successor'|'predecessor'}]
        """
        if not LANELET2_AVAILABLE:
            return []

        suggestions: list[dict[str, Any]] = []
        ll_list = list(self.map.laneletLayer)

        # 收集所有 Lanelet 的起止点和方向
        ll_info: dict[int, dict] = {}
        for ll in ll_list:
            try:
                left_bound = list(ll.leftBound)
                start_pt = left_bound[0]
                end_pt = left_bound[-1]
                attrs = dict(ll.attributes)
                direction = attrs.get('direction', 'forward')
                ll_info[ll.id] = {
                    'start': (float(start_pt.x), float(start_pt.y), float(start_pt.z)),
                    'end': (float(end_pt.x), float(end_pt.y), float(end_pt.z)),
                    'direction': direction,
                    'predecessor': self._parse_id_list(attrs.get('predecessor', '')),
                    'successor': self._parse_id_list(attrs.get('successor', '')),
                }
            except (IndexError, RuntimeError):
                continue

        # 两两比较
        for a_id, a_info in ll_info.items():
            for b_id, b_info in ll_info.items():
                if a_id == b_id:
                    continue
                # A 的终点 → B 的起点 = A 的后继是 B
                a_end = a_info['end']
                b_start = b_info['start']
                dist = ((a_end[0] - b_start[0]) ** 2 +
                        (a_end[1] - b_start[1]) ** 2 +
                        (a_end[2] - b_start[2]) ** 2) ** 0.5

                if dist < max_distance:
                    # 检查是否已有拓扑关系
                    if b_id in a_info['successor']:
                        continue
                    # 检查方向是否一致
                    if a_info['direction'] != b_info['direction']:
                        continue
                    suggestions.append({
                        'from_id': a_id,
                        'to_id': b_id,
                        'distance': round(dist, 3),
                        'relation': 'successor',
                        'message': f'车道 {a_id} 的终点距离车道 {b_id} 的起点 {dist:.2f}m,建议设为后继'
                    })

        return suggestions

    @map_edit
    def apply_topology_suggestions(self, suggestions: list[dict]) -> dict[str, Any]:
        """批量应用拓扑建议

        suggestions: [{from_id, to_id, relation: 'successor'|'predecessor'}]
        """
        if not LANELET2_AVAILABLE:
            return {"applied": 0, "failed": 0}

        applied = 0
        failed = 0

        for sug in suggestions:
            try:
                from_id = sug['from_id']
                to_id = sug['to_id']
                relation = sug.get('relation', 'successor')

                # 找到 from Lanelet
                from_ll = None
                for ll in self.map.laneletLayer:
                    if ll.id == from_id:
                        from_ll = ll
                        break

                if from_ll is None:
                    failed += 1
                    continue

                attrs = dict(from_ll.attributes)
                if relation == 'successor':
                    existing = self._parse_id_list(attrs.get('successor', ''))
                    if to_id not in existing:
                        existing.append(to_id)
                        from_ll.attributes['successor'] = ','.join(map(str, existing))
                else:  # predecessor
                    existing = self._parse_id_list(attrs.get('predecessor', ''))
                    if to_id not in existing:
                        existing.append(to_id)
                        from_ll.attributes['predecessor'] = ','.join(map(str, existing))

                applied += 1
            except Exception as e:
                print(f"[suggest_topology] apply failed: {e}")
                failed += 1

        return {"applied": applied, "failed": failed}

    @staticmethod
    def _parse_id_list(raw: str) -> list[int]:
        """将逗号分隔的 ID 字符串解析为 int 列表"""
        if not raw:
            return []
        ids: list[int] = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                ids.append(int(part))
            except ValueError:
                continue
        return ids

    # ---------- Lanelet 可视化几何数据 ----------

    @map_read
    def get_lanelet_geometry(self, ll_id: int) -> dict[str, Any] | None:
        lane = self.get_lanelet(ll_id)
        if lane is not None:
            lane.pop("revision")
        return lane

    @map_read
    def list_lanelets_with_geometry(self) -> list[dict[str, Any]]:
        if self.map is None:
            return []
        return [self.get_lanelet_geometry(lane.id) for lane in self.map.laneletLayer]

    # ---------- RegulatoryElement(红绿灯/停止线/斑马线/交通标志的统一逻辑容器) ----------
    #
    # 设计说明:
    # lanelet2 原生 RegulatoryElement API 在不同版本间签名差异较大(RuleParameter /
    # RegulatoryElementFactory 等),直接依赖会让服务在不同环境上不稳定。因此本服务采用
    # 「Python 侧字典为权威存储 + 尽力创建原生 RegulatoryElement」的混合策略:
    #   - 列表/查询/更新/删除/JSON 持久化 全部基于 Python 侧字典,保证稳定可降级;
    #   - 创建时尽力调用 RegulatoryElementFactory 在 lanelet2 map 中生成原生对象,
    #     以便 OSM 导出与 Autoware 对接;失败则静默跳过,不影响逻辑存储。

    _RE_TYPES: set[str] = {
        "traffic_light", "stop_line", "crosswalk", "traffic_sign",
        "parking", "pedestrian", "priority",
    }

    @map_edit
    def add_regulatory_element(
        self,
        rl_type: str,
        lanelet_ids: list[int],
        attrs: dict[str, str] | None = None,
    ) -> int:
        """创建 RegulatoryElement

        rl_type: 'traffic_light' | 'stop_line' | 'crosswalk' | 'traffic_sign'
                 | 'parking' | 'pedestrian' | 'priority'
        lanelet_ids: 关联的 Lanelet ID 列表(不存在的会被自动过滤)
        attrs: 属性字典
        返回新创建的 RegulatoryElement ID。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        if rl_type not in self._RE_TYPES:
            raise ValueError(
                f"不支持的 regulatory element 类型: {rl_type},"
                f"可选: {sorted(self._RE_TYPES)}"
            )

        # 过滤出真实存在的 Lanelet
        valid_lanelet_ids = self._filter_existing_lanelet_ids(lanelet_ids)

        re_id = getId()
        final_attrs: dict[str, str] = {"type": rl_type}
        if attrs:
            final_attrs.update(attrs)

        record: dict[str, Any] = {
            "id": re_id,
            "type": rl_type,
            "lanelet_ids": valid_lanelet_ids,
            "attrs": final_attrs,
        }

        # 尽力在 lanelet2 map 中创建原生 RegulatoryElement(用于 OSM 导出)
        self._try_create_native_regulatory_element(record)

        self._regulatory_elements[re_id] = record
        return re_id

    def list_regulatory_elements(self) -> list[dict[str, Any]]:
        """列出所有 RegulatoryElement"""
        if not LANELET2_AVAILABLE:
            return []
        return [self._copy_record(r) for r in self._regulatory_elements.values()]

    def get_regulatory_element(self, re_id: int) -> dict[str, Any] | None:
        """获取单个 RegulatoryElement,不存在返回 None"""
        if not LANELET2_AVAILABLE:
            return None
        r = self._regulatory_elements.get(re_id)
        return self._copy_record(r) if r else None

    @map_edit
    def update_regulatory_element(
        self,
        re_id: int,
        rl_type: str | None = None,
        lanelet_ids: list[int] | None = None,
        attrs: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        """更新 RegulatoryElement

        - rl_type / lanelet_ids / attrs 为 None 时保留原值
        - attrs 非 None 时合并到现有属性(type 字段始终跟随 rl_type)
        返回更新后的完整记录;不存在返回 None。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        r = self._regulatory_elements.get(re_id)
        if r is None:
            return None

        changed = False
        if rl_type is not None:
            if rl_type not in self._RE_TYPES:
                raise ValueError(
                    f"不支持的 regulatory element 类型: {rl_type},"
                    f"可选: {sorted(self._RE_TYPES)}"
                )
            r["type"] = rl_type
            r["attrs"]["type"] = rl_type
            changed = True
        if lanelet_ids is not None:
            r["lanelet_ids"] = self._filter_existing_lanelet_ids(lanelet_ids)
            changed = True
        if attrs is not None:
            r["attrs"].update(attrs)
            # 保证 type 字段与 rl_type 一致
            r["attrs"]["type"] = r["type"]
            changed = True

        if changed:
            # 原生对象无法原地修改,先删除再重建
            self._erase_native_regulatory_element(re_id)
            self._try_create_native_regulatory_element(r)

        return self._copy_record(r)

    @map_edit
    def delete_regulatory_element(self, re_id: int) -> bool:
        """删除 RegulatoryElement,不存在返回 False"""
        if not LANELET2_AVAILABLE:
            return False
        removed = self._regulatory_elements.pop(re_id, None)
        if removed is None:
            return False
        self._erase_native_regulatory_element(re_id)
        return True

    # ---- RegulatoryElement 原生对象辅助 ----

    def _try_create_native_regulatory_element(self, record: dict[str, Any]) -> None:
        """尽力在 lanelet2 map 中创建原生 RegulatoryElement,失败则静默跳过"""
        if not _RE_NATIVE_AVAILABLE or _RegulatoryElementFactory is None:
            return
        try:
            lanelets = []
            for lid in record.get("lanelet_ids", []):
                try:
                    lanelets.append(self.map.laneletLayer[lid])
                except (KeyError, IndexError, RuntimeError):
                    continue
            re_id = record["id"]
            role = record["type"]
            re_obj = None
            # 优先用关联 Lanelet 作为 rules;签名不兼容则回退到空 rules
            try:
                re_obj = _RegulatoryElementFactory.create(re_id, role, {}, lanelets)
            except Exception:
                try:
                    re_obj = _RegulatoryElementFactory.create(re_id, role, {}, [])
                except Exception:
                    re_obj = None
            if re_obj is not None:
                self.map.add(re_obj)
        except Exception:
            # 任何异常都不影响 Python 侧逻辑存储
            return

    def _erase_native_regulatory_element(self, re_id: int) -> None:
        """从 lanelet2 map 的 regulatoryElementLayer 中删除原生对象(若存在)"""
        if not LANELET2_AVAILABLE:
            return
        layer = getattr(self.map, "regulatoryElementLayer", None)
        if layer is None:
            return
        try:
            re_obj = layer[re_id]
            layer.erase(re_obj)
        except Exception:
            pass

    def _filter_existing_lanelet_ids(self, lanelet_ids: list[int] | None) -> list[int]:
        """过滤出当前 map 中真实存在的 Lanelet ID(去重,保留顺序)"""
        if not lanelet_ids:
            return []
        seen: set[int] = set()
        valid: list[int] = []
        for lid in lanelet_ids:
            if lid in seen:
                continue
            try:
                self.map.laneletLayer[lid]
            except (KeyError, IndexError, RuntimeError):
                continue
            seen.add(lid)
            valid.append(lid)
        return valid

    @staticmethod
    def _copy_record(record: dict[str, Any]) -> dict[str, Any]:
        """深拷贝一条逻辑记录(避免外部修改内部状态)"""
        out = dict(record)
        out["lanelet_ids"] = list(record.get("lanelet_ids", []))
        out["attrs"] = dict(record.get("attrs", {}))
        return out

    # ---------- TrafficLight(红绿灯) ----------
    #
    # 红绿灯用 lanelet2 的 Point3d 标记位置(attributes.type=traffic_light),
    # 朝向 / 关联车道等 metadata 存储在 Python 侧字典中,一并持久化到 JSON。

    @map_edit
    def add_traffic_light(
        self,
        position: list[float],
        orientation: list[float] | None = None,
        lanelet_id: int | None = None,
        attrs: dict[str, str] | None = None,
    ) -> int:
        """创建红绿灯

        position: [x, y, z]
        orientation: [yaw, pitch, roll](可省略,缺省为 0)
        lanelet_id: 关联的车道(可选,不存在则抛 ValueError)
        attrs: 额外属性
        返回新创建的 TrafficLight 逻辑 ID。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        if not position or len(position) != 3:
            raise ValueError("position 必须是 [x, y, z]")

        x, y, z = float(position[0]), float(position[1]), float(position[2])
        ori = list(orientation) if orientation else [0.0, 0.0, 0.0]
        while len(ori) < 3:
            ori.append(0.0)
        yaw, pitch, roll = float(ori[0]), float(ori[1]), float(ori[2])

        if lanelet_id is not None:
            try:
                self.map.laneletLayer[lanelet_id]
            except (KeyError, IndexError, RuntimeError) as e:
                raise ValueError(f"Lanelet {lanelet_id} 不存在") from e

        # 在 lanelet2 map 中创建 Point3d 标记红绿灯位置(便于 OSM 导出)
        point_attrs: dict[str, str] = {"type": "traffic_light"}
        if attrs:
            point_attrs.update(attrs)
        p = Point3d(getId(), x, y, z, point_attrs)
        self.map.add(p)

        tl_id = getId()
        self._traffic_lights[tl_id] = {
            "id": tl_id,
            "position": [x, y, z],
            "orientation": [yaw, pitch, roll],
            "lanelet_id": lanelet_id,
            "attrs": dict(attrs) if attrs else {},
            "point_id": p.id,
        }
        return tl_id

    def list_traffic_lights(self) -> list[dict[str, Any]]:
        """列出所有红绿灯"""
        if not LANELET2_AVAILABLE:
            return []
        return [self._copy_traffic_light(tl) for tl in self._traffic_lights.values()]

    @map_edit
    def delete_traffic_light(self, tl_id: int) -> bool:
        """删除红绿灯(同时尽量删除 map 中的 Point3d),不存在返回 False"""
        if not LANELET2_AVAILABLE:
            return False
        rec = self._traffic_lights.get(tl_id)
        if rec is None:
            return False
        self._require_unreferenced("signal", tl_id)
        point_id = rec.get("point_id")
        if point_id is not None:
            replacement = self._copy_map(exclude_points={point_id})
            if replacement.pointLayer.exists(point_id):
                raise ValueError(f"信号灯 #{tl_id} 被地图要素引用")
            self.map = replacement
        del self._traffic_lights[tl_id]
        return True

    @staticmethod
    def _copy_traffic_light(record: dict[str, Any]) -> dict[str, Any]:
        out = dict(record)
        out["position"] = list(record.get("position", []))
        out["orientation"] = list(record.get("orientation", []))
        out["attrs"] = dict(record.get("attrs", {}))
        return out

    # ---------- StopLine(停止线) ----------
    #
    # 停止线复用已存在的 LineString3d 作为几何,创建时把该 LineString 的 type 标记为
    # stop_line(遵循 lanelet2 约定),并在 Python 侧字典中记录其与 Lanelet 的关联。

    @map_edit
    def add_stop_line(
        self,
        linestring_id: int,
        lanelet_id: int | None = None,
    ) -> int:
        """创建停止线(关联一条已存在的 LineString + 可选 Lanelet)

        linestring_id: 停止线对应的 LineString ID(必须已存在)
        lanelet_id: 关联的车道(可选,不存在则抛 ValueError)
        返回新创建的 StopLine 逻辑 ID。
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        try:
            ls = self.map.lineStringLayer[linestring_id]
        except (KeyError, IndexError, RuntimeError) as e:
            raise ValueError(f"LineString {linestring_id} 不存在") from e

        if lanelet_id is not None:
            try:
                self.map.laneletLayer[lanelet_id]
            except (KeyError, IndexError, RuntimeError) as e:
                raise ValueError(f"Lanelet {lanelet_id} 不存在") from e

        for record in self._stop_lines.values():
            if record["linestring_id"] == linestring_id:
                if lanelet_id is not None and record["lanelet_id"] != lanelet_id:
                    self._require_unreferenced("stop_line", record["id"])
                    record["lanelet_id"] = lanelet_id
                return record["id"]
        # 标记 LineString 为停止线(遵循 lanelet2 约定 type=stop_line)
        try:
            ls.attributes["type"] = "stop_line"
        except Exception:
            pass

        sl_id = getId()
        self._stop_lines[sl_id] = {
            "id": sl_id,
            "linestring_id": linestring_id,
            "lanelet_id": lanelet_id,
        }
        return sl_id

    def list_stop_lines(self) -> list[dict[str, Any]]:
        """列出所有停止线"""
        if not LANELET2_AVAILABLE:
            return []
        return [dict(sl) for sl in self._stop_lines.values()]

    @map_edit
    def delete_stop_line(self, sl_id: int) -> bool:
        """删除停止线(仅删除关联记录,不删除底层 LineString),不存在返回 False"""
        if not LANELET2_AVAILABLE:
            return False
        self._require_unreferenced("stop_line", sl_id)
        return self._stop_lines.pop(sl_id, None) is not None

    def generate_stop_line_coords(
        self,
        lanelet_id: int,
        offset: float = 0.0,
        width: float | None = None,
    ) -> list[float]:
        """根据 Lanelet 方向生成与车道垂直的停止线坐标

        参数:
        - lanelet_id: 关联的车道 ID
        - offset: 沿车道方向的偏移量(米),正值向车道终点方向,负值向起点方向
        - width: 停止线宽度(米),None 则自动取车道宽度

        返回: [x1, y1, z1, x2, y2, z2] 两个端点的坐标

        原理:
        1. 取车道左边界起点+偏移量得到中心点
        2. 计算车道方向向量
        3. 垂直方向 = 方向向量旋转90度
        4. 中心点 ± 垂直方向 * (width/2) 得到两端点
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")

        try:
            ll = self.map.laneletLayer[lanelet_id]
        except (KeyError, IndexError, RuntimeError) as e:
            raise ValueError(f"Lanelet {lanelet_id} 不存在") from e

        left_bound = list(ll.leftBound)
        right_bound = list(ll.rightBound)

        if len(left_bound) < 2 or len(right_bound) < 2:
            raise ValueError("Lanelet 边界点数不足")

        # 计算左边界总长度(用于 offset 插值)
        left_total_len = 0.0
        for i in range(len(left_bound) - 1):
            p1 = left_bound[i]
            p2 = left_bound[i + 1]
            left_total_len += ((p2.x - p1.x) ** 2 + (p2.y - p1.y) ** 2) ** 0.5

        # 计算右边界总长度(用于 offset 插值)
        right_total_len = 0.0
        for i in range(len(right_bound) - 1):
            p1 = right_bound[i]
            p2 = right_bound[i + 1]
            right_total_len += ((p2.x - p1.x) ** 2 + (p2.y - p1.y) ** 2) ** 0.5

        # 根据 offset 沿左/右边界插值找到对应位置的点
        # offset <= 0: 取起点; offset > 0: 按弧长比例插值
        if offset <= 0:
            center_left = left_bound[0]
            center_right = right_bound[0]
        else:
            center_left = self._interpolate_on_bound(left_bound, offset, left_total_len)
            center_right = self._interpolate_on_bound(right_bound, offset, right_total_len)

        # 车道方向向量(左边界在 offset 处的切线)
        # 简化:使用左边界起点到第二个点的方向
        dx = left_bound[1].x - left_bound[0].x
        dy = left_bound[1].y - left_bound[0].y
        length = (dx * dx + dy * dy) ** 0.5
        if length < 1e-6:
            # 起点和第二个点重合,尝试用最后一个点
            dx = left_bound[-1].x - left_bound[0].x
            dy = left_bound[-1].y - left_bound[0].y
            length = (dx * dx + dy * dy) ** 0.5
        if length < 1e-6:
            raise ValueError("无法计算车道方向(左边界退化)")
        dx /= length
        dy /= length

        # 垂直方向(旋转90度): (-dy, dx)
        perp_x = -dy
        perp_y = dx

        # 确定停止线宽度
        if width is None:
            # 自动取车道宽度(左右边界距离)
            w = ((center_right.x - center_left.x) ** 2
                 + (center_right.y - center_left.y) ** 2) ** 0.5
            width = w if w > 0.1 else 3.0  # 默认 3m

        half_w = width / 2

        # 中心点(左右边界中点)
        cx = (center_left.x + center_right.x) / 2
        cy = (center_left.y + center_right.y) / 2
        cz = (center_left.z + center_right.z) / 2

        # 两端点 = 中心 ± 垂直方向 * half_w
        x1 = cx + perp_x * half_w
        y1 = cy + perp_y * half_w
        z1 = cz
        x2 = cx - perp_x * half_w
        y2 = cy - perp_y * half_w
        z2 = cz

        return [x1, y1, z1, x2, y2, z2]

    @staticmethod
    def _interpolate_on_bound(bound_pts: list, offset: float, total_len: float):
        """沿边界按弧长 offset 插值,返回该处的 Point3d-like 对象

        bound_pts: 边界点列表(每个元素有 x/y/z 属性)
        offset: 沿边界起点的弧长偏移(米)
        total_len: 边界总长度(米)
        """
        # 边界退化或 offset 超出总长,返回起点/终点
        if total_len <= 0 or len(bound_pts) < 2:
            return bound_pts[0]
        if offset >= total_len:
            return bound_pts[-1]
        if offset <= 0:
            return bound_pts[0]

        # 沿各段累加弧长,找到 offset 所在的段
        accumulated = 0.0
        for i in range(len(bound_pts) - 1):
            p1 = bound_pts[i]
            p2 = bound_pts[i + 1]
            seg_len = ((p2.x - p1.x) ** 2 + (p2.y - p1.y) ** 2) ** 0.5
            if seg_len < 1e-9:
                continue
            if accumulated + seg_len >= offset:
                # 在本段内插值
                t = (offset - accumulated) / seg_len
                # 构造一个简单的命名空间对象作为插值点(避免依赖 Point3d)
                class _InterpPt:
                    __slots__ = ('x', 'y', 'z')
                    def __init__(self, x, y, z):
                        self.x = x
                        self.y = y
                        self.z = z
                return _InterpPt(
                    p1.x + (p2.x - p1.x) * t,
                    p1.y + (p2.y - p1.y) * t,
                    p1.z + (p2.z - p1.z) * t,
                )
            accumulated += seg_len
        # 兜底:返回终点
        return bound_pts[-1]

    # ---------- JSON 持久化 ----------

    @map_read
    def save_to_file(self, path: str | Path, *, track: bool = True) -> str:
        """将当前 map 的所有 LineString / Lanelet 序列化到 JSON 文件

        JSON 格式:
        {
          "linestrings": [
            {"id": 123, "coords": [x0,y0,z0,...], "attrs": {"type": "line_thin", ...}}
          ],
          "lanelets": [
            {"id": 456, "left_id": 123, "right_id": 124, "attrs": {"subtype": "road"}}
          ],
          "traffic_lights": [
            {"id": 789, "position": [x,y,z], "orientation": [yaw,pitch,roll],
             "lanelet_id": 456, "attrs": {...}, "point_id": 1001}
          ],
          "stop_lines": [
            {"id": 800, "linestring_id": 123, "lanelet_id": 456}
          ],
          "regulatory_elements": [
            {"id": 900, "type": "traffic_light", "lanelet_ids": [456], "attrs": {...}}
          ]
        }
        """
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")
        data = self._map_document()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".lanelet-map-", dir=path.parent) as workdir:
            staged = Path(workdir) / path.name
            if self._has_legacy_native_features():
                native = Path(workdir) / "native.osm"
                write(str(native), self.map, self.projector)
                data["native_osm"] = native.read_text(encoding="utf-8")
            staged.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            os.replace(staged, path)
        if track:
            self._saved_revision = self.geometry_revision
            self._saved_path = path.resolve()
        return str(path)

    @map_read
    def has_unsaved_edits(self, path: Path) -> bool:
        return (self._saved_revision != self.geometry_revision or
                self._saved_path is not None and self._saved_path != path.resolve())

    def accept_import(self, candidate: Lanelet2Service, expected_revision: int, path: Path,
                      *, discard: bool, backup: Path | None = None) -> None:
        with self._map_lock:
            self._check_geometry_revision(expected_revision)
            if self.has_unsaved_edits(path) and not discard and backup is None:
                raise ValueError("当前地图有未保存编辑，请选择备份后替换或确认替换")
            if backup is not None:
                self.save_to_file(backup, track=False)
            candidate.save_to_file(path, track=False)
            self.map = candidate.map
            self._traffic_lights = candidate._traffic_lights
            self._stop_lines = candidate._stop_lines
            self._regulatory_elements = candidate._regulatory_elements
            self._features = candidate._features
            self._generated_centerline_ids = candidate._generated_centerline_ids
            self.origin_lat = candidate.origin_lat
            self.origin_lon = candidate.origin_lon
            self.origin_alt = candidate.origin_alt
            self.origin_confirmed = candidate.origin_confirmed
            self.origin = candidate.origin
            self.projector_type = candidate.projector_type
            self.projector = candidate.projector
            self._line_requests.clear()
            self.geometry_revision += 1
            self._saved_revision = self.geometry_revision
            self._saved_path = path.resolve()

    def _map_document(self) -> dict:
        # 序列化 LineString
        linestrings = []
        point_attrs = {}
        native_lines = {line.id: line for line in self.map.lineStringLayer}
        for lane in self.map.laneletLayer:
            center = lane.centerline
            if center.id and center.id not in native_lines:
                native_lines[center.id] = center.invert() if center.inverted() else center
        for line in native_lines.values():
            attrs = dict(line.attributes)
            if attrs.get("type") in {OUTLINE_TYPE, hd.OUTLINE_TYPE}:
                continue
            points = list(line)
            for point in points:
                attributes = dict(point.attributes)
                if attributes:
                    point_attrs[str(point.id)] = attributes
            linestrings.append({
                "id": line.id, "attrs": attrs, "point_ids": [point.id for point in points],
                "coords": [coordinate for point in points for coordinate in (point.x, point.y, point.z)],
            })

        # 序列化 Lanelet
        lanelets = []
        for ll in self.map.laneletLayer:
            lanelets.append({
                "id": ll.id,
                "left_id": ll.leftBound.id,
                "right_id": ll.rightBound.id,
                "attrs": dict(ll.attributes),
            })
            if ll.leftBound.inverted():
                lanelets[-1]["left_inverted"] = True
            if ll.rightBound.inverted():
                lanelets[-1]["right_inverted"] = True
            center = ll.centerline
            if center.id:
                lanelets[-1]["centerline"] = {
                    "id": center.id, "inverted": center.inverted(),
                    "source": "generated" if center.id in self._generated_centerline_ids else "existing",
                }

        # 序列化 TrafficLight / StopLine / RegulatoryElement(第 5 轮新增)
        traffic_lights = [self._copy_traffic_light(tl) for tl in self._traffic_lights.values()]
        stop_lines = [dict(sl) for sl in self._stop_lines.values()]
        regulatory_elements = [self._copy_record(r) for r in self._regulatory_elements.values()]

        data = {
            "linestrings": linestrings,
            "lanelets": lanelets,
            "traffic_lights": traffic_lights,
            "stop_lines": stop_lines,
            "regulatory_elements": regulatory_elements,
        }
        if point_attrs:
            data["point_attrs"] = point_attrs
        if self._features:
            data["features"] = self.list_hd_features()
        if self.origin_confirmed:
            data["project_frame"] = {**self.get_origin(), "projector": self.projector_type, "confirmed": True}
        markings = self.list_directional_markings()
        if markings:
            data["directional_markings"] = [
                {key: marking[key] for key in ("id", "direction", "heading_deg", "corners")} for marking in markings
            ]

        save_selection_primitives(self, data)
        return data

    @map_read
    def export_snapshot(self) -> dict:
        if self.map is None:
            raise RuntimeError("Lanelet2 地图不可用")
        result = {"revision": self.geometry_revision, "document": self._map_document()}
        if self._has_legacy_native_features():
            with tempfile.TemporaryDirectory(prefix="lanelet-export-") as directory:
                native = Path(directory) / "native.osm"
                write(str(native), self.map, self.projector)
                result["existing_native_osm"] = native.read_text(encoding="utf-8")
        if self.origin_confirmed and self.projector_type == "utm":
            lat, lon, alt = self.origin_lat, self.origin_lon, self.origin_alt
            zone = max(1, min(60, int((lon + 180) // 6) + 1))
            if 56 <= lat < 64 and 3 <= lon < 12:
                zone = 32
            if 72 <= lat < 84 and 0 <= lon < 42:
                zone = 31 if lon < 9 else 33 if lon < 21 else 35 if lon < 33 else 37
            origin_gps = GPSPoint(lat, lon, alt) if GPSPoint is not None else None
            if origin_gps is not None:
                raw = UtmProjector(self.origin, False, False).forward(origin_gps)
                result["geo_reference"] = (
                    f"+proj=tmerc +lat_0=0 +lon_0={zone * 6 - 183} +k=0.9996 "
                    f"+x_0={500000 - raw.x:.9f} +y_0={(10000000 if lat < 0 else 0) - raw.y:.9f} "
                    "+ellps=WGS84 +units=m +no_defs"
                )
        return result

    def _has_legacy_native_features(self) -> bool:
        return bool(len(self.map.regulatoryElementLayer)) or any(
            area.id not in self._features and self._read_marking(area) is None
            and dict(area.attributes).get(AREA_TAG) != "yes" for area in self.map.areaLayer
        )

    @map_edit
    def load_from_file(self, path: str | Path) -> dict[str, int]:
        """Load a map document atomically, retaining legacy IDs and shared vertices."""
        if not LANELET2_AVAILABLE:
            raise RuntimeError("lanelet2 库未安装")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        previous = (self.map, self._traffic_lights, self._stop_lines, self._regulatory_elements,
                    self._features, self._generated_centerline_ids)
        frame_before = (self.origin_lat, self.origin_lon, self.origin_alt, self.projector_type, self.origin,
                        self.projector, self.origin_confirmed)
        self.map = LaneletMap()
        self._traffic_lights, self._stop_lines, self._regulatory_elements, self._features = {}, {}, {}, {}
        self._generated_centerline_ids = set()
        previous_revision = self.geometry_revision
        try:
            frame = data.get("project_frame")
            if frame and frame.get("confirmed") is True:
                self.set_origin(frame["lat"], frame["lon"], frame["alt"], frame["projector"])
            if "native_osm" in data:
                with tempfile.TemporaryDirectory(prefix="lanelet-native-") as directory:
                    native = Path(directory) / "native.osm"
                    native.write_text(data["native_osm"], encoding="utf-8")
                    loaded = load(str(native), self.projector)
                    self.map = loaded[0] if isinstance(loaded, tuple) else loaded
            result = self._load_document(data)
            if "native_osm" in data:
                for lane in self.map.laneletLayer:
                    lane.resetCache()
                self.map = self._copy_map()
            self._saved_path = Path(path).resolve()
            self._saved_revision = self.geometry_revision + 1
            self._line_requests.clear()
            return result
        except Exception:
            (self.map, self._traffic_lights, self._stop_lines, self._regulatory_elements,
             self._features, self._generated_centerline_ids) = previous
            (self.origin_lat, self.origin_lon, self.origin_alt, self.projector_type, self.origin,
             self.projector, self.origin_confirmed) = frame_before
            self.geometry_revision = previous_revision
            raise

    def _load_document(self, data: dict) -> dict[str, int]:
        def available_id(entry, key="id"):
            value = entry.get(key)
            return value if type(value) is int and value != 0 else getId()

        declared_ids = [
            entry.get("id") for group in (
                "linestrings", "lanelets", "directional_markings", "traffic_lights", "stop_lines", "regulatory_elements", "features", "selection_points", "selection_polygons", "selection_areas",
            ) for entry in data.get(group, [])
        ]
        declared_ids.extend(entry.get("point_id") for entry in data.get("traffic_lights", []))
        declared_ids.extend(point_id for entry in data.get("linestrings", []) for point_id in entry.get("point_ids", []))
        registerId(max((value for value in declared_ids if type(value) is int and value > 0), default=0))

        load_selection_points(self.map, data.get("selection_points", []))
        markings = []
        for record in data.get("directional_markings", []):
            direction, heading, corners = record["direction"], float(record["heading_deg"]), record["corners"]
            if len(corners) != 4 or any(len(corner) != 3 for corner in corners):
                raise ValueError("导向标线须包含四个三维角点")
            marking_geometry(direction=direction, heading=heading, **marking_properties(corners, heading))
            marking_id = available_id(record)
            if self.map.areaLayer.exists(marking_id):
                area = self.map.areaLayer[marking_id]
                if self._read_marking(area) is None:
                    raise ValueError(f"标线 #{marking_id} 与原生区域冲突")
                for point, (x, y, z) in zip(list(area.outerBound[0])[:-1], corners, strict=True):
                    point.x, point.y, point.z = x, y, z
                markings.append(area)
            else:
                markings.append(self._make_marking(corners, heading % 360, direction, marking_id=marking_id))

        # 第一遍: 恢复所有 LineString,建立 old_id -> new_id 映射
        id_mapping: dict[int, int] = {}
        shared_points = {}
        point_attrs = data.get("point_attrs", {})
        for ls_data in data.get("linestrings", []):
            old_id = ls_data.get("id")
            coords = ls_data.get("coords", [])
            attrs = ls_data.get("attrs", {})

            if len(coords) % 3 != 0 or len(coords) < 6:
                continue  # 跳过无效数据

            point_ids = ls_data.get("point_ids")
            if point_ids is not None and (len(point_ids) != len(coords) // 3 or
                                           any(type(value) is not int or value == 0 for value in point_ids)):
                raise ValueError(f"LineString #{old_id} 的角点 ID 不完整")
            points = []
            for vertex, i in enumerate(range(0, len(coords), 3)):
                x, y, z = coords[i:i + 3]
                point_id = point_ids[vertex] if point_ids is not None else getId()
                point = shared_points.get(point_id)
                if point is None:
                    if self.map.pointLayer.exists(point_id):
                        point = self.map.pointLayer[point_id]
                        point.x, point.y, point.z = x, y, z
                    else:
                        point = Point3d(point_id, x, y, z, point_attrs.get(str(point_id), {}))
                    if point_ids is not None:
                        shared_points[point_id] = point
                elif (point.x, point.y, point.z) != (x, y, z):
                    raise ValueError(f"共享点 #{point_id} 的坐标不一致")
                points.append(point)
            line_id = available_id(ls_data)
            if self.map.lineStringLayer.exists(line_id):
                ls = self.map.lineStringLayer[line_id]
                if [point.id for point in ls] != [point.id for point in points]:
                    raise ValueError(f"LineString #{line_id} 与原生快照的节点编号不一致")
                ls.attributes = dict(attrs)
            else:
                ls = LineString3d(line_id, points, dict(attrs))
                self.map.add(ls)
            if old_id is not None:
                id_mapping[old_id] = ls.id
        for area in markings:
            self.map.add(area)
        load_selection_shapes(self.map, data, id_mapping)

        # 第二遍: 恢复所有 Lanelet(通过映射表重定向 left/right 引用)
        # 同时建立 lanelet 的 old_id -> new_id 映射,供 TrafficLight/StopLine/
        # RegulatoryElement 重新关联车道使用。
        lanelet_count = 0
        ll_id_mapping: dict[int, int] = {}
        for ll_data in data.get("lanelets", []):
            old_ll_id = ll_data.get("id")
            left_id = ll_data.get("left_id")
            right_id = ll_data.get("right_id")
            attrs = ll_data.get("attrs", {})

            new_left_id = id_mapping.get(left_id)
            new_right_id = id_mapping.get(right_id)
            if new_left_id is None or new_right_id is None:
                continue  # 跳过引用了不存在 LineString 的 Lanelet

            try:
                left = self.map.lineStringLayer[new_left_id]
                right = self.map.lineStringLayer[new_right_id]
            except (KeyError, IndexError, RuntimeError):
                continue

            if ll_data.get("left_inverted"):
                left = left.invert()
            if ll_data.get("right_inverted"):
                right = right.invert()
            lane_id = available_id(ll_data)
            if self.map.laneletLayer.exists(lane_id):
                ll = self.map.laneletLayer[lane_id]
                if (ll.leftBound.id, ll.rightBound.id) != (left.id, right.id):
                    raise ValueError(f"Lanelet #{lane_id} 与原生快照的边界引用不一致")
                ll.attributes = dict(attrs)
            else:
                ll = Lanelet(lane_id, left, right, dict(attrs))
                self.map.add(ll)
            if center_data := ll_data.get("centerline"):
                center_id = id_mapping.get(center_data.get("id"))
                if center_id is None:
                    raise ValueError(f"Lanelet #{lane_id} 的中心线不存在")
                center = self.map.lineStringLayer[center_id]
                ll.centerline = center.invert() if center_data.get("inverted") else center
                if center_data.get("source") == "generated":
                    self._generated_centerline_ids.add(center.id)
            if old_ll_id is not None:
                ll_id_mapping[old_ll_id] = ll.id
            lanelet_count += 1

        # 第三遍: 恢复 TrafficLight(重建 Point3d,重定向 lanelet_id / point_id)
        traffic_light_count = 0
        for tl_data in data.get("traffic_lights", []):
            position = tl_data.get("position", [0.0, 0.0, 0.0]) or [0.0, 0.0, 0.0]
            orientation = tl_data.get("orientation", [0.0, 0.0, 0.0]) or [0.0, 0.0, 0.0]
            attrs = tl_data.get("attrs", {}) or {}
            old_lanelet_id = tl_data.get("lanelet_id")
            new_lanelet_id = (
                ll_id_mapping.get(old_lanelet_id) if old_lanelet_id is not None else None
            )

            # 重建 Point3d
            point_attrs: dict[str, str] = {"type": "traffic_light"}
            point_attrs.update(attrs)
            new_point_id = None
            try:
                if len(position) >= 3:
                    p = Point3d(
                        available_id(tl_data, "point_id"),
                        float(position[0]), float(position[1]), float(position[2]),
                        point_attrs,
                    )
                    self.map.add(p)
                    new_point_id = p.id
            except Exception:
                new_point_id = None

            new_tl_id = available_id(tl_data)
            self._traffic_lights[new_tl_id] = {
                "id": new_tl_id,
                "position": [float(position[0]), float(position[1]), float(position[2])]
                if len(position) >= 3 else [0.0, 0.0, 0.0],
                "orientation": [float(orientation[i]) if len(orientation) > i else 0.0
                                for i in range(3)],
                "lanelet_id": new_lanelet_id,
                "attrs": dict(attrs),
                "point_id": new_point_id,
            }
            traffic_light_count += 1

        # 第四遍: 恢复 StopLine(重定向 linestring_id / lanelet_id,重新标记 type)
        stop_line_count = 0
        for sl_data in data.get("stop_lines", []):
            old_ls_id = sl_data.get("linestring_id")
            old_lanelet_id = sl_data.get("lanelet_id")
            new_ls_id = id_mapping.get(old_ls_id)
            if new_ls_id is None:
                continue  # 关联的 LineString 已丢失,跳过
            new_lanelet_id = (
                ll_id_mapping.get(old_lanelet_id) if old_lanelet_id is not None else None
            )
            # 重新标记 LineString 为停止线
            try:
                ls = self.map.lineStringLayer[new_ls_id]
                ls.attributes["type"] = "stop_line"
            except Exception:
                pass
            new_sl_id = available_id(sl_data)
            self._stop_lines[new_sl_id] = {
                "id": new_sl_id,
                "linestring_id": new_ls_id,
                "lanelet_id": new_lanelet_id,
            }
            stop_line_count += 1

        # 第五遍: 恢复 RegulatoryElement(重定向 lanelet_ids,尽力重建原生对象)
        re_count = 0
        for re_data in data.get("regulatory_elements", []):
            rl_type = re_data.get("type")
            if rl_type not in self._RE_TYPES:
                continue  # 跳过未知类型
            old_lanelet_ids = re_data.get("lanelet_ids", []) or []
            attrs = re_data.get("attrs", {}) or {}
            new_lanelet_ids = [
                ll_id_mapping[i] for i in old_lanelet_ids if i in ll_id_mapping
            ]
            new_re_id = available_id(re_data)
            final_attrs: dict[str, str] = {"type": rl_type}
            final_attrs.update(attrs)
            final_attrs["type"] = rl_type
            record = {
                "id": new_re_id,
                "type": rl_type,
                "lanelet_ids": new_lanelet_ids,
                "attrs": final_attrs,
            }
            self._try_create_native_regulatory_element(record)
            self._regulatory_elements[new_re_id] = record
            re_count += 1

        feature_adapter = TypeAdapter(hd.MapFeature)
        features = {}
        for entry in data.get("features", []):
            feature_id = available_id(entry)
            if feature_id in features:
                raise ValueError(f"重复要素 ID #{feature_id}")
            features[feature_id] = feature_adapter.validate_python({key: value for key, value in entry.items() if key != "id"})
        self._check_feature_links(features)
        for feature_id, feature in features.items():
            if self.map.areaLayer.exists(feature_id) or self.map.pointLayer.exists(feature_id):
                continue
            primitive = self._build_native_feature(feature_id, feature)
            if primitive is not None:
                self.map.add(primitive)
        self._features = features

        return {
            "linestrings": len(id_mapping),
            "lanelets": lanelet_count,
            "traffic_lights": traffic_light_count,
            "stop_lines": stop_line_count,
            "regulatory_elements": re_count,
            "directional_markings": len(markings),
            "features": len(features),
        }

    @map_edit
    def clear(self) -> int:
        """清空当前 map 的所有 LineString / Lanelet 及第 5 轮新增的交通信号元素

        重新创建一个空的 LaneletMap(比逐个删除更高效、更安全)。
        返回被清空的元素总数(LineString + Lanelet + TrafficLight + StopLine + RegulatoryElement)。
        """
        if not LANELET2_AVAILABLE:
            return 0
        ls_count = len(list(self.map.lineStringLayer))
        ll_count = len(list(self.map.laneletLayer))
        tl_count = len(self._traffic_lights)
        sl_count = len(self._stop_lines)
        re_count = len(self._regulatory_elements)
        # 重新创建空的 map
        self.map = LaneletMap()
        self._traffic_lights.clear()
        self._stop_lines.clear()
        self._regulatory_elements.clear()
        self._features.clear()
        self._generated_centerline_ids.clear()
        self._line_requests.clear()
        return ls_count + ll_count + tl_count + sl_count + re_count

    # ---------- 拓扑校验 ----------

    @map_read
    def validate_topology(self) -> list[dict[str, Any]]:
        """拓扑校验(纯计算,不修改数据)

        检查项:
        - isolated: 孤立车道(没有前驱也没有后继)
        - dangling: 断头路(前驱/后继引用了不存在的 Lanelet)
        - direction_conflict: 方向冲突(前驱/后继关系不对称,如 A 称 B 为后继,
          但 B 未称 A 为前驱)

        返回: [{type, lanelet_id, message}]
        """
        if not LANELET2_AVAILABLE:
            return []

        # 收集所有 Lanelet 的拓扑关系
        relations: dict[int, dict[str, list[int]]] = {}
        for ll in self.map.laneletLayer:
            attrs = dict(ll.attributes)
            relations[ll.id] = {
                "predecessor": self._parse_id_list(attrs.get("predecessor", "")),
                "successor": self._parse_id_list(attrs.get("successor", "")),
            }

        existing_ids = set(relations.keys())
        results: list[dict[str, Any]] = []

        for ll_id, rel in relations.items():
            pred = rel["predecessor"]
            succ = rel["successor"]

            # 1) 孤立车道
            if not pred and not succ:
                results.append({
                    "type": "isolated",
                    "lanelet_id": ll_id,
                    "message": f"车道 {ll_id} 没有前驱也没有后继(孤立车道)",
                })

            # 2) 断头路: 引用了不存在的 Lanelet
            for ref_id in pred:
                if ref_id not in existing_ids:
                    results.append({
                        "type": "dangling",
                        "lanelet_id": ll_id,
                        "message": f"车道 {ll_id} 的前驱 {ref_id} 不存在(断头路)",
                    })
            for ref_id in succ:
                if ref_id not in existing_ids:
                    results.append({
                        "type": "dangling",
                        "lanelet_id": ll_id,
                        "message": f"车道 {ll_id} 的后继 {ref_id} 不存在(断头路)",
                    })

            # 3) 方向冲突: 前驱/后继关系不对称
            for p in pred:
                if p in relations and ll_id not in relations[p]["successor"]:
                    results.append({
                        "type": "direction_conflict",
                        "lanelet_id": ll_id,
                        "message": (
                            f"车道 {ll_id} 的前驱 {p} 未将其列为后继(方向冲突)"
                        ),
                    })
            for s in succ:
                if s in relations and ll_id not in relations[s]["predecessor"]:
                    results.append({
                        "type": "direction_conflict",
                        "lanelet_id": ll_id,
                        "message": (
                            f"车道 {ll_id} 的后继 {s} 未将其列为前驱(方向冲突)"
                        ),
                    })

        # 4) 空间间隙: 两个 Lanelet 没有拓扑关系,但端点距离很近
        #    这通常意味着用户忘记连接前驱/后继
        GAP_THRESHOLD = 5.0  # 米
        ll_list = list(self.map.laneletLayer)
        for i in range(len(ll_list)):
            ll_a = ll_list[i]
            a_rel = relations.get(ll_a.id, {})
            a_succ = set(a_rel.get("successor", []))
            a_pred = set(a_rel.get("predecessor", []))
            # 获取 a 的终点(左边界最后一个点)
            try:
                a_end = ll_a.leftBound[-1]
            except (IndexError, RuntimeError):
                continue
            for j in range(i + 1, len(ll_list)):
                ll_b = ll_list[j]
                # 跳过已有拓扑关系的
                if ll_b.id in a_succ or ll_b.id in a_pred:
                    continue
                b_rel = relations.get(ll_b.id, {})
                if ll_a.id in set(b_rel.get("successor", [])) or ll_a.id in set(b_rel.get("predecessor", [])):
                    continue
                # 获取 b 的起点(左边界第一个点)
                try:
                    b_start = ll_b.leftBound[0]
                except (IndexError, RuntimeError):
                    continue
                dist = ((a_end.x - b_start.x) ** 2 + (a_end.y - b_start.y) ** 2 + (a_end.z - b_start.z) ** 2) ** 0.5
                if dist < GAP_THRESHOLD:
                    results.append({
                        "type": "gap",
                        "lanelet_id": ll_a.id,
                        "message": (
                            f"车道 {ll_a.id} 与 {ll_b.id} 端点距离 {dist:.2f}m"
                            f"(阈值 {GAP_THRESHOLD}m),可能需要设置拓扑关系"
                        ),
                    })

        return results

    # ---------- 几何校验 ----------

    # LineString 重叠判定阈值(米),小于该距离视为重叠/过近
    GEOMETRY_OVERLAP_THRESHOLD: float = 0.05

    @map_read
    def validate_geometry(self) -> list[dict[str, Any]]:
        """几何校验(纯计算,不修改数据)

        检查项:
        - overlap: 两条 LineString 距离过近(平行重叠或相交),且不共享顶点
        - self_intersect: 单条 LineString 自相交
        - boundary_cross: Lanelet 左右边界交叉

        返回: [{type, id, message}]
        """
        if not LANELET2_AVAILABLE:
            return []

        results: list[dict[str, Any]] = []

        # 取出所有 LineString 的二维坐标
        linestrings: list[tuple[int, list[tuple[float, float]]]] = []
        for ls in self.map.lineStringLayer:
            pts = [(float(p.x), float(p.y)) for p in ls]
            if len(pts) >= 2:
                linestrings.append((ls.id, pts))

        # 1) 自相交检查
        for ls_id, pts in linestrings:
            if self._has_self_intersection(pts):
                results.append({
                    "type": "self_intersect",
                    "id": ls_id,
                    "message": f"LineString {ls_id} 存在自相交",
                })

        # 2) 重叠检查(两两比较,带整体 bbox 预筛)
        for i in range(len(linestrings)):
            id_a, pts_a = linestrings[i]
            bbox_a = self._bbox(pts_a)
            for j in range(i + 1, len(linestrings)):
                id_b, pts_b = linestrings[j]
                bbox_b = self._bbox(pts_b)
                if not self._bbox_overlap(bbox_a, bbox_b,
                                         self.GEOMETRY_OVERLAP_THRESHOLD):
                    continue
                # 共享顶点则视为正常衔接(如路口接驳),不算重叠
                if self._share_vertex(pts_a, pts_b):
                    continue
                min_dist = self._linestrings_min_distance(pts_a, pts_b)
                if min_dist < self.GEOMETRY_OVERLAP_THRESHOLD:
                    results.append({
                        "type": "overlap",
                        "id": id_a,
                        "message": (
                            f"LineString {id_a} 与 LineString {id_b} "
                            f"距离过近(最小距离 {min_dist:.3f}m,可能重叠或相交)"
                        ),
                    })

        # 3) Lanelet 左右边界交叉检查
        for ll in self.map.laneletLayer:
            left_pts = [(float(p.x), float(p.y)) for p in ll.leftBound]
            right_pts = [(float(p.x), float(p.y)) for p in ll.rightBound]
            if len(left_pts) < 2 or len(right_pts) < 2:
                continue
            if self._polylines_cross(left_pts, right_pts):
                results.append({
                    "type": "boundary_cross",
                    "id": ll.id,
                    "message": f"Lanelet {ll.id} 的左右边界发生交叉",
                })

        return results

    # ---- 几何辅助方法(2D,忽略 z) ----

    @staticmethod
    def _bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    @staticmethod
    def _bbox_overlap(a: tuple[float, float, float, float],
                      b: tuple[float, float, float, float],
                      eps: float = 0.0) -> bool:
        return not (a[2] < b[0] - eps or b[2] < a[0] - eps
                    or a[3] < b[1] - eps or b[3] < a[1] - eps)

    @staticmethod
    def _share_vertex(pts_a: list[tuple[float, float]],
                      pts_b: list[tuple[float, float]],
                      eps: float = 1e-6) -> bool:
        set_b = {(round(x / eps), round(y / eps)) for x, y in pts_b} if eps else set(pts_b)
        for x, y in pts_a:
            key = (round(x / eps), round(y / eps)) if eps else (x, y)
            if key in set_b:
                return True
        return False

    @staticmethod
    def _has_self_intersection(pts: list[tuple[float, float]]) -> bool:
        """检查折线是否自相交(仅检查非相邻线段对)

        - 相邻线段(共享顶点)默认不算自相交
        - 闭合折线(首尾点重合)的首尾段(0, n-2)共享闭合顶点,亦跳过
        """
        n = len(pts)
        if n < 4:
            return False
        eps = 1e-9
        closed = (abs(pts[0][0] - pts[-1][0]) < eps
                  and abs(pts[0][1] - pts[-1][1]) < eps)
        for i in range(n - 1):
            for j in range(i + 2, n - 1):
                # 闭合折线的首尾段共享闭合顶点,跳过
                if closed and i == 0 and j == n - 2:
                    continue
                if _seg_intersect_2d(pts[i], pts[i + 1], pts[j], pts[j + 1]):
                    return True
        return False

    @staticmethod
    def _polylines_cross(a: list[tuple[float, float]],
                         b: list[tuple[float, float]]) -> bool:
        """检查两条折线的任意线段对是否相交(含端点落在对方线段上)"""
        for i in range(len(a) - 1):
            for j in range(len(b) - 1):
                if _seg_intersect_2d(a[i], a[i + 1], b[j], b[j + 1]):
                    return True
        return False

    @staticmethod
    def _linestrings_min_distance(a: list[tuple[float, float]],
                                  b: list[tuple[float, float]]) -> float:
        """两条折线之间的最小线段-线段距离"""
        min_d = float("inf")
        for i in range(len(a) - 1):
            for j in range(len(b) - 1):
                d = _seg_seg_dist_2d(a[i], a[i + 1], b[j], b[j + 1])
                if d < min_d:
                    min_d = d
                    if min_d == 0.0:
                        return 0.0
        return min_d

    def is_available(self) -> bool:
        return LANELET2_AVAILABLE


# ---- 模块级几何辅助函数(2D 线段运算) ----

_GEOM_EPS = 1e-9


def _orient(ax: float, ay: float, bx: float, by: float,
            cx: float, cy: float) -> int:
    """向量 ab x ac 的符号"""
    val = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    if val > _GEOM_EPS:
        return 1
    if val < -_GEOM_EPS:
        return -1
    return 0


def _on_segment(ax: float, ay: float, bx: float, by: float,
                cx: float, cy: float) -> bool:
    """共线前提下,点 c 是否在线段 ab 上"""
    return (min(ax, bx) - _GEOM_EPS <= cx <= max(ax, bx) + _GEOM_EPS
            and min(ay, by) - _GEOM_EPS <= cy <= max(ay, by) + _GEOM_EPS)


def _seg_intersect_2d(p1: tuple[float, float], p2: tuple[float, float],
                      p3: tuple[float, float], p4: tuple[float, float]) -> bool:
    """判断二维线段 p1p2 与 p3p4 是否相交(含端点重合 / 共线重叠)"""
    ax, ay = p1
    bx, by = p2
    cx, cy = p3
    dx, dy = p4
    d1 = _orient(cx, cy, dx, dy, ax, ay)
    d2 = _orient(cx, cy, dx, dy, bx, by)
    d3 = _orient(ax, ay, bx, by, cx, cy)
    d4 = _orient(ax, ay, bx, by, dx, dy)
    if d1 != d2 and d3 != d4:
        return True
    if d1 == 0 and _on_segment(cx, cy, dx, dy, ax, ay):
        return True
    if d2 == 0 and _on_segment(cx, cy, dx, dy, bx, by):
        return True
    if d3 == 0 and _on_segment(ax, ay, bx, by, cx, cy):
        return True
    if d4 == 0 and _on_segment(ax, ay, bx, by, dx, dy):
        return True
    return False


def _point_seg_dist_2d(px: float, py: float,
                       ax: float, ay: float,
                       bx: float, by: float) -> float:
    """点 p 到线段 ab 的二维距离"""
    dx = bx - ax
    dy = by - ay
    if abs(dx) < _GEOM_EPS and abs(dy) < _GEOM_EPS:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    cx = ax + t * dx
    cy = ay + t * dy
    return math.hypot(px - cx, py - cy)


def _seg_seg_dist_2d(p1: tuple[float, float], p2: tuple[float, float],
                     p3: tuple[float, float], p4: tuple[float, float]) -> float:
    """两条二维线段之间的最小距离(相交则为 0)"""
    if _seg_intersect_2d(p1, p2, p3, p4):
        return 0.0
    return min(
        _point_seg_dist_2d(p1[0], p1[1], p3[0], p3[1], p4[0], p4[1]),
        _point_seg_dist_2d(p2[0], p2[1], p3[0], p3[1], p4[0], p4[1]),
        _point_seg_dist_2d(p3[0], p3[1], p1[0], p1[1], p2[0], p2[1]),
        _point_seg_dist_2d(p4[0], p4[1], p1[0], p1[1], p2[0], p2[1]),
    )
