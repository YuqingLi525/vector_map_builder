"""Geometry and tags for Lanelet2 directional-marking Areas."""

import math
from collections.abc import Sequence

DIRECTIONS = frozenset({"straight", "left", "right", "straight_left", "straight_right"})
MARKING_SUBTYPE = "directional_marking"
OUTLINE_TYPE = "directional_marking_outline"
Position = tuple[float, float, float]


def marking_geometry(center: Position, heading: float, length: float, width: float,
                     direction: str) -> tuple[float, list[Position]]:
    if direction not in DIRECTIONS:
        raise ValueError("无效的导向标线方向")
    if len(center) != 3 or not all(math.isfinite(value) for value in (*center, heading, length, width)):
        raise ValueError("标线坐标、朝向和尺寸须为有限数值")
    if length <= 0 or width <= 0:
        raise ValueError("标线长度和宽度须大于零")
    heading %= 360
    angle = math.radians(heading)
    sin, cos = math.sin(angle), math.cos(angle)
    x, y, z = center
    corners = [
        (x + along * sin + across * cos, y + along * cos - across * sin, z)
        for along, across in ((-length / 2, -width / 2), (length / 2, -width / 2),
                              (length / 2, width / 2), (-length / 2, width / 2))
    ]
    if not all(math.isfinite(coord) for corner in corners for coord in corner) or len(set(corners)) != 4:
        raise ValueError("标线尺寸超出坐标精度范围")
    return heading, corners


def marking_properties(corners: Sequence[Position], heading: float) -> dict:
    center = tuple(sum(corner[axis] for corner in corners) / 4 for axis in range(3))
    angle = math.radians(heading)
    sin, cos = math.sin(angle), math.cos(angle)
    along = [x * sin + y * cos for x, y, _ in corners]
    across = [x * cos - y * sin for x, y, _ in corners]
    return {"center": center, "length": max(along) - min(along), "width": max(across) - min(across)}
