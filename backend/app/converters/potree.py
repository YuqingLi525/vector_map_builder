"""Shared point-cloud conversion used by the API and local CLI."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .pcd2las import SOURCE_ALPHA, SOURCE_INTENSITY, SOURCE_LABEL, PcdParseError, pcd_to_las

MANIFEST_NAME = "lanelet-display.json"
CONVERSION_VERSION = 1
_REQUIRED_OUTPUTS = ("metadata.json", "hierarchy.bin", "octree.bin")
_PROGRESS = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*%")

Progress = Callable[[str, int, str], None]


def complete_output(output: Path) -> bool:
    try:
        return all((output / name).stat().st_size > 0 for name in _REQUIRED_OUTPUTS)
    except OSError:
        return False


def _source_version(source: Path) -> dict[str, int | str]:
    stat = source.stat()
    return {
        "name": source.name,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "ctime_ns": stat.st_ctime_ns,
    }


def _cached(output: Path, source_version: dict) -> bool:
    if not complete_output(output):
        return False
    try:
        manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
        return manifest["version"] == CONVERSION_VERSION and manifest["source"] == source_version
    except (OSError, ValueError, KeyError, TypeError):
        return False


def display_attributes(output: Path) -> dict[str, dict]:
    """Expose only capabilities supported by this cloud, including legacy Potree data."""
    try:
        metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
        attributes = {attr["name"]: attr for attr in metadata["attributes"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    try:
        manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
        from_pcd = Path(manifest["source"]["name"]).suffix.lower() == ".pcd"
    except (OSError, ValueError, KeyError, TypeError):
        from_pcd = False

    display = {}
    for kind, names in (
        ("color", ("rgb", "rgba")),
        ("intensity", (SOURCE_INTENSITY,) if from_pcd else (SOURCE_INTENSITY, "intensity")),
        ("label", (SOURCE_LABEL,) if from_pcd else (SOURCE_LABEL, "classification")),
    ):
        name = next((candidate for candidate in names if candidate in attributes), None)
        if name is None:
            continue
        if kind == "intensity":
            attr = attributes[name]
            try:
                display[kind] = {"name": name, "range": [float(attr["min"][0]), float(attr["max"][0])]}
            except (KeyError, IndexError, ValueError, TypeError):
                continue
        else:
            display[kind] = {"name": name}
    alpha = attributes.get(SOURCE_ALPHA)
    if alpha is not None and "color" in display:
        max_value = {"uint8": 255, "uint16": 65535, "float": 1, "double": 1}.get(alpha.get("type"))
        if max_value is not None:
            display["alpha"] = {"name": SOURCE_ALPHA, "scale": max_value}
    return display


def _run_converter(converter: Path, las: Path, output: Path, progress: Progress) -> None:
    # PotreeConverter 2.1.3 expects the full LAS record order for copying Extra Bytes.
    # An attribute whitelist changes the offsets and can corrupt the original values.
    command = [str(converter), str(las), "-o", str(output), "--encoding", "UNCOMPRESSED"]
    tail: deque[str] = deque(maxlen=20)
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    ) as process:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            tail.append(line)
            value = _PROGRESS.search(line)
            if value:
                progress("potree", min(99, 50 + int(float(value[1]) / 2)), line)
        if process.wait() != 0:
            raise RuntimeError(f"PotreeConverter 退出码 {process.returncode}\n" + "\n".join(tail))


def _metadata(output: Path, expected_count: int | None, expected_fields: set[str]) -> dict[str, Any]:
    if not complete_output(output):
        raise RuntimeError("PotreeConverter 输出不完整，需包含 metadata.json、hierarchy.bin、octree.bin")
    metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    count = metadata["points"]
    attributes = {attribute["name"]: attribute for attribute in metadata["attributes"]}
    if not isinstance(count, int) or count < 1 or (expected_count is not None and count != expected_count):
        raise RuntimeError(f"Potree 点数异常：实际 {count}，预期 {expected_count}")
    missing = (expected_fields | {"position"}) - attributes.keys()
    if missing:
        raise RuntimeError(f"Potree 输出缺少字段：{', '.join(sorted(missing))}")
    return {"points": count}


def _publish(staged: Path, output: Path) -> None:
    # Do not touch the previous result until the replacement passes validation.
    backup = output.with_name(f".{output.name}.previous-{uuid.uuid4().hex}")
    if output.exists():
        output.rename(backup)
    try:
        staged.rename(output)
    except OSError:
        if backup.exists():
            backup.rename(output)
        raise
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


def convert(
    source: Path, output: Path, converter: Path, progress: Progress, *, force: bool = False,
) -> bool:
    """Convert once per output path. Return False when the current result is reusable."""
    if not output.name or output.name in {".", ".."} or output.is_symlink():
        raise ValueError("Potree 输出需要独立的普通目录")
    lock_dir = output.parent / ".conversion-locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / output.name).open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if output.exists() and not (
            output.is_dir() and ((output / "metadata.json").is_file() or not any(output.iterdir()))
        ):
            raise ValueError(f"输出路径包含非 Potree 文件，未覆盖：{output}")
        fingerprint = _source_version(source)
        if not force and _cached(output, fingerprint):
            return False
        if not converter.is_file():
            raise RuntimeError(f"PotreeConverter 未找到：{converter}")
        extension = source.suffix.lower()
        with tempfile.TemporaryDirectory(prefix=f".{output.name}.convert-", dir=output.parent) as folder:
            scratch = Path(folder)
            expected_count = None
            expected_fields = set()
            if extension == ".pcd":
                las = scratch / "source.las"
                progress("pcd2las", 10, "正在解析 PCD → LAS")
                stats = pcd_to_las(source, las)
                expected_count = stats["points"]
                expected_fields = set(stats["potree_attributes"])
                progress("pcd2las_done", 40, f"PCD→LAS 完成：{expected_count} 点")
            elif extension in {".las", ".laz"}:
                las = source
            else:
                raise ValueError(f"暂不支持 {extension} 转换")

            staged = scratch / "tiles"
            progress("potree", 50, "正在调用 PotreeConverter")
            _run_converter(converter, las, staged, progress)
            summary = _metadata(staged, expected_count, expected_fields)
            if _source_version(source) != fingerprint:
                raise RuntimeError("转换期间源文件已替换，请重新转换")
            manifest = {"version": CONVERSION_VERSION, "source": fingerprint, **summary}
            (staged / MANIFEST_NAME).write_text(json.dumps(manifest) + "\n", encoding="utf-8")
            _publish(staged, output)
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert binary PCD, LAS or LAZ to Potree")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--converter", type=Path, default=Path(
        os.environ.get("POTREECONVERTER_PATH", "/opt/potreeconverter/PotreeConverter")
    ))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        converted = convert(args.source, args.output, args.converter, lambda _, __, message: print(message),
                            force=args.force)
    except (OSError, PcdParseError, ValueError, RuntimeError) as error:
        parser.exit(1, f"转换失败：{error}\n")
    print(f"{'转换完成' if converted else '已复用现有结果'}：{args.output}")


if __name__ == "__main__":
    main()
