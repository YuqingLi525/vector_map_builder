"""Typed editor metadata for Lanelet2 map features and their references."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .directional_markings import Position

OUTLINE_TYPE = "hd_feature_outline"
AREA_TYPES = {"junction", "crosswalk", "parking", "no_parking"}
POINT_TYPES = {"traffic_sign", "obstacle", "pole"}
BOUNDARY_ROLES = {"road", "lane"}
UNIT_TO_KMH = {"km/h": 1.0, "m/s": 3.6, "mph": 1.609344}


class FeatureBase(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = ""
    attrs: dict[str, str] = Field(default_factory=dict)


class RoadGroup(FeatureBase):
    kind: Literal["road_group"]
    lanelet_ids: list[int] = Field(min_length=1)
    boundary_ids: list[int] = Field(default_factory=list)
    reference_boundary_id: int | None = None
    driving_side: Literal["right", "left"] = "right"


class JunctionConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    incoming_id: int
    connecting_id: int
    outgoing_id: int
    allowed: bool


class AreaFeature(FeatureBase):
    kind: Literal["junction", "crosswalk", "parking", "no_parking"]
    ring: list[Position] = Field(min_length=4)
    lanelet_ids: list[int] = Field(default_factory=list)
    road_group_id: int | None = None
    connections: list[JunctionConnection] = Field(default_factory=list)

    @field_validator("ring")
    @classmethod
    def _closed(cls, ring):
        if ring[0] != ring[-1]:
            raise ValueError("区域外环必须闭合")
        if any(not math.isfinite(value) for point in ring for value in point):
            raise ValueError("区域外环坐标无效")
        distinct = {(x, y) for x, y, _ in ring[:-1]}
        if len(distinct) != len(ring) - 1:
            raise ValueError("区域外环包含重复顶点")
        x0, y0, _ = ring[0]
        twice_area = sum((xa - x0) * (yb - y0) - (xb - x0) * (ya - y0)
                         for (xa, ya, _), (xb, yb, _) in zip(ring, ring[1:]))
        if abs(twice_area) < 1e-8:
            raise ValueError("区域外环面积为零")
        return ring if twice_area < 0 else list(reversed(ring))


class PointFeature(FeatureBase):
    kind: Literal["traffic_sign", "obstacle", "pole"]
    position: Position
    lanelet_ids: list[int] = Field(default_factory=list)
    road_group_id: int | None = None
    rule_id: int | None = None


class SpeedLimit(FeatureBase):
    kind: Literal["speed_limit"]
    scope: Literal["road_group", "lanelet"]
    target_id: int
    value: float = Field(gt=0)
    unit: Literal["km/h", "m/s", "mph"]
    direction: Literal["forward", "backward", "both"] = "both"
    start: float = Field(default=0, ge=0)
    end: float | None = Field(default=None, gt=0)


class SignalControl(FeatureBase):
    kind: Literal["signal_control"]
    signal_id: int
    lanelet_ids: list[int] = Field(default_factory=list)
    stop_line_id: int | None = None
    crosswalk_id: int | None = None


MapFeature = Annotated[RoadGroup | AreaFeature | PointFeature | SpeedLimit | SignalControl,
                       Field(discriminator="kind")]


def intervals_overlap(a: SpeedLimit, b: SpeedLimit) -> bool:
    return max(a.start, b.start) < min(a.end or math.inf, b.end or math.inf)


def directions_overlap(a: SpeedLimit, b: SpeedLimit) -> bool:
    return a.direction == b.direction or "both" in {a.direction, b.direction}


def speed_kmh(rule: SpeedLimit) -> float:
    return rule.value * UNIT_TO_KMH[rule.unit]


def references(feature: MapFeature, kind: str, primitive_id: int) -> bool:
    if kind == "lanelet":
        if isinstance(feature, SpeedLimit):
            return feature.scope == kind and feature.target_id == primitive_id
        if primitive_id in getattr(feature, "lanelet_ids", []):
            return True
        return any(primitive_id in (item.incoming_id, item.connecting_id, item.outgoing_id)
                   for item in getattr(feature, "connections", []))
    if kind == "linestring":
        return isinstance(feature, RoadGroup) and (
            primitive_id in feature.boundary_ids or feature.reference_boundary_id == primitive_id
        )
    if kind == "signal":
        return isinstance(feature, SignalControl) and feature.signal_id == primitive_id
    if kind == "stop_line":
        return isinstance(feature, SignalControl) and feature.stop_line_id == primitive_id
    return False
