"""Constrained planar smoothing in the original line's arc-length parameter."""

from bisect import bisect_right
from itertools import pairwise
import math

from .directional_markings import Position


def smooth_boundary(points: list[Position], pinned: set[int], strength: float) -> list[Position]:
    if not math.isfinite(strength) or not 0 < strength <= 1:
        raise ValueError("平滑程度须大于 0 且不超过 1")
    if len(points) < 3:
        raise ValueError("边界至少需要三个有效顶点")
    if any(not all(map(math.isfinite, point)) for point in points):
        raise ValueError("边界包含无效坐标")
    stations = [0.0]
    for a, b in pairwise(points):
        step = math.dist(a[:2], b[:2])
        if step < 1e-6:
            raise ValueError("边界包含重复或退化顶点")
        stations.append(stations[-1] + step)

    def sample(station):
        end = min(len(stations) - 1, bisect_right(stations, station))
        begin = end - 1
        fraction = (station - stations[begin]) / (stations[end] - stations[begin])
        return tuple(points[begin][axis] * (1 - fraction) + points[end][axis] * fraction for axis in (0, 1))

    candidate = points.copy()
    for begin, end in pairwise(sorted(pinned)):
        radius = (stations[end] - stations[begin]) / (end - begin)
        for index in range(begin + 1, end):
            station = stations[index]
            step = min(radius, station - stations[begin], stations[end] - station)
            before = sample(station - step)
            after = sample(station + step)
            x, y, z = points[index]
            candidate[index] = (
                x + strength * ((before[0] + after[0]) / 2 - x),
                y + strength * ((before[1] + after[1]) / 2 - y),
                z,
            )
    return candidate


def max_displacement(original: list[Position], candidate: list[Position]) -> float:
    # Linear correspondence on each segment bounds the distance in both
    # directions, including the space between vertices.
    return max(math.dist(before[:2], after[:2]) for before, after in zip(original, candidate, strict=True))
