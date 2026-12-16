"""PCD -> LAS 转换器(纯 Python,numpy + laspy 实现)

支持:
- DATA binary(最常见)
- 任意字段顺序(按 offset 精确读取)
- padding 字段 `_`
- COUNT > 1 的字段(如 rgb)
- F/U/I 类型(1/2/4/8 字节)

不支持:
- DATA ascii(纯文本,后续可扩展)
- DATA binary_compressed(LZF 压缩)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, BinaryIO

import numpy as np

try:
    import laspy
    LASPY_AVAILABLE = True
except ImportError:
    LASPY_AVAILABLE = False


class PcdParseError(Exception):
    """PCD 解析错误"""


# numpy 类型映射: (TYPE, SIZE) -> numpy dtype 字符
_TYPE_MAP = {
    ("F", 4): "f4", ("F", 8): "f8",
    ("U", 1): "u1", ("U", 2): "u2", ("U", 4): "u4", ("U", 8): "u8",
    ("I", 1): "i1", ("I", 2): "i2", ("I", 4): "i4", ("I", 8): "i8",
}
SOURCE_INTENSITY = "source_intensity"
SOURCE_LABEL = "source_label"
SOURCE_ALPHA = "source_alpha"
POSITION_SCALE = 0.001


def _parse_header(f: BinaryIO) -> dict[str, Any]:
    """解析 PCD 文件头(ASCII 部分,直到 DATA 行)"""
    header: dict[str, Any] = {}
    while True:
        line = f.readline()
        if not line:
            raise PcdParseError("意外的文件结束,未找到 DATA 行")
        line = line.decode("ascii", errors="ignore").strip()
        if not line or line.startswith("#"):
            continue

        key, *vals = line.split()
        try:
            if key in ("VERSION", "DATA"):
                header[key.lower()] = vals[0] if vals else ""
            elif key == "FIELDS":
                header["fields"] = [value.lower() for value in vals]
            elif key in ("SIZE", "COUNT"):
                header[key.lower()] = [int(value) for value in vals]
            elif key == "TYPE":
                header["type"] = vals
            elif key in ("WIDTH", "HEIGHT", "POINTS"):
                header[key.lower()] = int(vals[0])
        except (IndexError, ValueError) as error:
            raise PcdParseError(f"PCD 头部 {key} 字段无效") from error

        if key == "DATA":
            header["data_offset"] = f.tell()
            break

    # 校验
    for required in ("fields", "size", "type", "width", "height", "points"):
        if required not in header:
            raise PcdParseError(f"PCD 头部缺少必填字段: {required}")
    fields = header["fields"]
    header.setdefault("count", [1] * len(fields))
    if not fields or any(len(header[key]) != len(fields) for key in ("size", "type", "count")):
        raise PcdParseError("PCD FIELDS/SIZE/TYPE/COUNT 长度不一致")
    if any(count < 1 for count in header["count"]):
        raise PcdParseError("PCD COUNT 必须为正数")
    names = [name for name in fields if name != "_"]
    if len(names) != len(set(names)):
        raise PcdParseError("PCD 包含重复字段")
    if any(header[key] < 1 for key in ("width", "height", "points")):
        raise PcdParseError("PCD WIDTH/HEIGHT/POINTS 必须为正数")
    if header["width"] * header["height"] != header["points"]:
        raise PcdParseError("PCD WIDTH × HEIGHT 与 POINTS 不一致")

    return header


def _build_dtype(header: dict) -> np.dtype:
    """根据 PCD 头部构建 numpy structured dtype

    关键: padding 字段(名为 `_`)不能跳过!
    如果跳过,numpy dtype 的 itemsize 会小于实际 PCD 点大小,
    导致 frombuffer 读取错位,坐标完全错误。
    padding 字段用唯一名 `_pad{i}` 保留在 dtype 中。
    """
    fields = header["fields"]
    sizes = header["size"]
    types = header["type"]
    counts = header["count"]

    field_specs: list[tuple[str, Any]] = []
    for i, (name, sz, t, cnt) in enumerate(zip(fields, sizes, types, counts)):
        # padding 字段不能跳过,用唯一名保留以保持字节对齐
        field_name = f"_pad{i}" if name == "_" else name
        np_t = _TYPE_MAP.get((t, sz))
        if np_t is None:
            raise PcdParseError(f"不支持的字段类型: ({t}, {sz}) 字段={name}")
        dt = np.dtype(f"<{np_t}")
        if cnt > 1:
            dt = np.dtype((dt, cnt))
        field_specs.append((field_name, dt))

    return np.dtype(field_specs)


def _scalar(points: np.ndarray, name: str, *, integer: bool = False) -> np.ndarray:
    values = points[name]
    if values.ndim != 1 or (integer and values.dtype.kind not in "ui"):
        raise PcdParseError(f"PCD 字段 {name} 必须为{'整数' if integer else '数值'}标量")
    if values.dtype.kind == "f" and not np.isfinite(values).all():
        raise PcdParseError(f"PCD 字段 {name} 包含非有限值")
    return values


def _color_channel(values: np.ndarray, name: str) -> np.ndarray:
    """Validate unorm color channels without silently saturating source values."""
    kind = values.dtype.kind
    size = values.dtype.itemsize
    if values.ndim == 1 and kind == "u" and size in (1, 2):
        return values
    if (
        values.ndim == 1 and kind == "f" and np.isfinite(values).all()
        and np.all((values >= 0) & (values <= 1))
    ):
        return values
    raise PcdParseError(f"PCD 颜色字段 {name} 必须为 uint8/uint16 或 0–1 浮点通道")


def _colors(points: np.ndarray) -> tuple[tuple[np.ndarray, ...], np.ndarray | None]:
    names = points.dtype.names or ()
    for name in ("rgba", "rgb"):
        if name not in names:
            continue
        values = points[name]
        has_alpha = name == "rgba"
        if values.ndim == 1 and values.dtype.itemsize == 4:
            # PCL packs colors as 0xAARRGGBB and sometimes declares the bit pattern as FLOAT32.
            packed = values.view("<u4")
            rgb = tuple(((packed >> shift) & 255).astype("u1") for shift in (16, 8, 0))
            alpha = (packed >> 24).astype("u1") if has_alpha else None
            return rgb, alpha
        channel_count = 4 if has_alpha else 3
        if values.ndim == 2 and values.shape[1] in (channel_count, 4):
            channels = tuple(_color_channel(values[:, index], name) for index in range(channel_count))
            return channels[:3], channels[3] if has_alpha else None
        raise PcdParseError(f"无法识别 PCD 颜色字段 {name} 的编码")

    for rgb_names, alpha_name in ((("r", "g", "b"), "a"), (("red", "green", "blue"), "alpha")):
        if not any(name in names for name in (*rgb_names, alpha_name)):
            continue
        if not all(name in names for name in rgb_names):
            raise PcdParseError(f"PCD 颜色字段不完整，需要 {'/'.join(rgb_names)}")
        rgb = tuple(_color_channel(points[name], name) for name in rgb_names)
        alpha = _color_channel(points[alpha_name], alpha_name) if alpha_name in names else None
        return rgb, alpha
    return (), None


def _las_color(channel: np.ndarray) -> np.ndarray:
    if channel.dtype.kind == "f":
        return np.rint(channel.astype(np.float64) * 65535).astype(np.uint16)
    if channel.dtype.itemsize == 1:
        return channel.astype(np.uint16) * 257
    return channel


def pcd_to_las(pcd_path: str | Path, las_path: str | Path) -> dict[str, Any]:
    """PCD 文件转 LAS 文件

    返回统计信息 dict
    """
    if not LASPY_AVAILABLE:
        raise RuntimeError("laspy 未安装,pip install laspy")

    pcd_path = Path(pcd_path)
    las_path = Path(las_path)

    with pcd_path.open("rb") as f:
        header = _parse_header(f)
        data_format = header.get("data", "binary")

        if data_format != "binary":
            raise PcdParseError(
                f"暂不支持 DATA={data_format},仅支持 binary。"
                f"ascii/binary_compressed 后续可扩展"
            )

        np_dtype = _build_dtype(header)
        point_size = np_dtype.itemsize
        n_points = header["points"]

        # 验证 dtype 大小与 PCD 头部声明的点大小一致
        header_point_size = sum(s * c for s, c in zip(header["size"], header["count"]))
        if point_size != header_point_size:
            raise PcdParseError(
                f"dtype 大小 {point_size} != PCD 点大小 {header_point_size},"
                f"字段对齐可能有误"
            )

        # 读取二进制数据
        expected_size = n_points * point_size
        available = pcd_path.stat().st_size - header["data_offset"]
        if available < expected_size:
            raise PcdParseError(
                f"数据不足: 期望 {expected_size} 字节,实际 {available} 字节"
            )
        raw = f.read(expected_size)
        if len(raw) != expected_size:
            raise PcdParseError(f"数据不足: 期望 {expected_size} 字节,实际 {len(raw)} 字节")

        points = np.frombuffer(raw, dtype=np_dtype, count=n_points)

    # 提取 x/y/z(必填)
    field_names = points.dtype.names or []
    if "x" not in field_names or "y" not in field_names or "z" not in field_names:
        raise PcdParseError(f"PCD 缺少 x/y/z 字段,现有字段: {field_names}")

    coords = [_scalar(points, axis).astype(np.float64) for axis in "xyz"]
    rgb, alpha = _colors(points)
    extra = {}
    for output, aliases in ((SOURCE_INTENSITY, ("intensity", "i")), (SOURCE_LABEL, ("label", "l"))):
        name = next((alias for alias in aliases if alias in field_names), None)
        if name is not None:
            values = _scalar(points, name, integer=output == SOURCE_LABEL)
            if values.dtype.kind in "iu" and values.dtype.itemsize > 4:
                raise PcdParseError(f"Potree 不支持 PCD 字段 {name} 的 64 位整数")
            extra[output] = values
    if alpha is not None:
        extra[SOURCE_ALPHA] = alpha

    las_header = laspy.LasHeader(version="1.4", point_format=2 if rgb else 0)
    las_header.scales = [POSITION_SCALE] * 3
    las_header.offsets = [float(axis.min()) for axis in coords]
    las_header.add_extra_dims([
        laspy.ExtraBytesParams(name=name, type=values.dtype) for name, values in extra.items()
    ])
    las = laspy.LasData(las_header)
    for axis, values, offset in zip("XYZ", coords, las_header.offsets):
        encoded = np.rint((values - offset) / POSITION_SCALE)
        if np.any(encoded > np.iinfo(np.int32).max):
            raise PcdParseError(f"PCD {axis} 坐标范围超出毫米精度 LAS 表示范围")
        las[axis] = encoded.astype(np.int32)

    for name, values in zip(("red", "green", "blue"), rgb):
        las[name] = _las_color(values)
    for name, values in extra.items():
        las[name] = values
    if SOURCE_INTENSITY in extra:
        # Standard LAS intensity remains available to conventional LAS readers.
        # The editor uses the original scalar kept in Extra Bytes.
        las.intensity = np.rint(np.clip(extra[SOURCE_INTENSITY], 0, 65535)).astype(np.uint16)

    las.write(str(las_path))

    return {
        "points": int(n_points),
        "fields": list(field_names),
        "potree_attributes": [*extra, *(["rgb"] if rgb else [])],
        "point_size": point_size,
        **{f"{axis}_range": [float(values.min()), float(values.max())]
           for axis, values in zip("xyz", coords)},
        "las_path": str(las_path),
        "las_size": int(las_path.stat().st_size),
    }
