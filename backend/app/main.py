"""FastAPI 主入口

第 2 轮目标:
1. PCD 上传后自动触发 PCD→LAS→Potree 两步转换
2. SSE 流式推送转换进度
3. 文件管理(删除/下载/重命名)
4. 统一文件列表
"""
from __future__ import annotations

import asyncio
import csv
import json
import math
import os
import shutil
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Request
from starlette.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from yaml import YAMLError

from .config import settings
from .converters import PcdParseError
from .converters.potree import complete_output, convert as convert_to_potree, display_attributes
from .lanelet2_service import Lanelet2Service
from .hd_features import MapFeature
from .projects import MAX_FEEDBACK_LENGTH, Project, ProjectCatalog, ProjectCompletion
from . import map_import, map_resources, reference_layers
from .selection_commands import available_commands, execute_selection_command, restore_selection_command
from .selection_geometry import selection_geometry
from .map_export import ExportFormat, SUFFIX, prepare_export, save_report


app = FastAPI(
    title="Lanelet Editor API",
    description="Web 端 Lanelet2 地图编辑器后端",
    version="0.2.0",
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局 Lanelet2 服务实例
ll_service = Lanelet2Service()

# 启动时自动加载默认地图文件(如果存在)
_default_map = str(settings.map_file)
if os.path.exists(_default_map):
    try:
        _load_result = ll_service.load_from_file(_default_map)
        print(f"[startup] 自动加载地图: {_default_map} -> {_load_result}")
    except Exception as _e:
        print(f"[startup] 自动加载地图失败(忽略): {_e}")

projects = ProjectCatalog(settings.data_dir / "projects", settings.map_file, settings.pointcloud_dir)
project_context: ContextVar[tuple[Project, Lanelet2Service] | None] = ContextVar("map_project", default=None)
import_candidates = map_import.Candidates()
import_preflight_slots = BoundedSemaphore(2)


@app.middleware("http")
async def select_project(request: Request, call_next):
    project_id = request.headers.get("X-Map-Project")
    path = request.url.path
    if (not project_id or not path.startswith("/api/")
            or path == "/api/projects" or path.startswith("/api/projects/")):
        return await call_next(request)
    try:
        project = projects.get(project_id)
        if not project.pointcloud:
            return JSONResponse({"detail": "请先在项目入口绑定点云"}, status_code=409)
        if not complete_output(settings.pointcloud_dir / project.pointcloud):
            return JSONResponse({"detail": f"点云 {project.pointcloud} 未就绪，请恢复原点云资源"}, status_code=409)
        service = ll_service if project.id == "default" else await run_in_threadpool(projects.service, project)
    except KeyError:
        return JSONResponse({"detail": "项目不存在"}, status_code=404)
    except (TypeError, ValueError, OSError, RuntimeError) as error:
        return JSONResponse({"detail": f"无法打开项目地图：{error}"}, status_code=422)
    token = project_context.set((project, service))
    try:
        return await call_next(request)
    finally:
        project_context.reset(token)


def map_service() -> Lanelet2Service:
    context = project_context.get()
    return context[1] if context else ll_service


def working_map_file(path: str | None = None) -> str:
    context = project_context.get()
    if context:
        assigned = context[0].map_file
        if path and Path(path).resolve() != assigned.resolve():
            raise HTTPException(409, "项目只能保存或加载自己的矢量地图")
        return str(assigned)
    if path and Path(path).resolve().is_relative_to(projects.root.resolve()):
        raise HTTPException(409, "请打开对应项目来访问其地图")
    return path or str(settings.map_file)


class ProjectCreate(BaseModel):
    name: str
    pointcloud: str
    source_project: str | None = None


class ProjectPointcloud(BaseModel):
    pointcloud: str


class ProjectUpdate(BaseModel):
    name: str | None = None
    status: ProjectCompletion | None = None


class ProjectFeedbackCreate(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_FEEDBACK_LENGTH)


@app.get("/api/projects")
def list_projects() -> dict:
    return {"items": [project.summary(settings.pointcloud_dir) for project in projects.list()]}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    try:
        return projects.get(project_id).summary(settings.pointcloud_dir)
    except KeyError as error:
        raise HTTPException(404, "项目不存在") from error


def _project_workflow_call(operation, *args, **kwargs) -> Project:
    try:
        return operation(*args, **kwargs)
    except KeyError as error:
        raise HTTPException(404, "项目或修改意见不存在") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error


def _project_feedback_response(project: Project) -> dict:
    return {
        "project": project.summary(settings.pointcloud_dir),
        "items": [asdict(item) for item in project.feedback],
    }


@app.patch("/api/projects/{project_id}")
def update_project(project_id: str, req: ProjectUpdate) -> dict:
    project = _project_workflow_call(projects.update, project_id, name=req.name, status=req.status)
    return project.summary(settings.pointcloud_dir)


@app.get("/api/projects/{project_id}/feedback")
def get_project_feedback(project_id: str) -> dict:
    return _project_feedback_response(_project_workflow_call(projects.get, project_id))


@app.post("/api/projects/{project_id}/feedback", status_code=201)
def add_project_feedback(project_id: str, req: ProjectFeedbackCreate) -> dict:
    return _project_feedback_response(_project_workflow_call(projects.add_feedback, project_id, req.content))


@app.put("/api/projects/{project_id}/feedback/{feedback_id}/resolved")
def resolve_project_feedback(project_id: str, feedback_id: str) -> dict:
    return _project_feedback_response(_project_workflow_call(projects.resolve_feedback, project_id, feedback_id))


@app.put("/api/projects/default/pointcloud")
def bind_default_pointcloud(request: ProjectPointcloud) -> dict:
    try:
        return projects.bind_default(request.pointcloud).summary(settings.pointcloud_dir)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error


@app.post("/api/projects", status_code=201)
def create_project(req: ProjectCreate) -> dict:
    try:
        return projects.create(req.name, req.pointcloud, req.source_project).summary(settings.pointcloud_dir)
    except KeyError as error:
        raise HTTPException(404, "来源项目不存在") from error
    except (ValueError, TypeError, RuntimeError) as error:
        raise HTTPException(422, str(error)) from error


# 转换任务状态(内存,重启后清空)
# task_id -> {"status", "stage", "progress", "message", "name", "created_at"}
_tasks: dict[str, dict[str, Any]] = {}


# ---------------- 健康检查 ----------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    """健康检查 + 依赖状态"""
    return {
        "status": "ok",
        "lanelet2_available": map_service().is_available(),
        "origin": map_service().get_origin(),
        "data_dir": str(settings.data_dir),
        "potreeconverter": Path(settings.potreeconverter_path).exists(),
    }


# ---------------- 文件列表 ----------------

@app.get("/api/files")
def list_files() -> dict[str, Any]:
    """统一文件列表: 原始文件 + 转换状态 + Potree 是否就绪"""
    raw_dir = settings.raw_dir
    pc_dir = settings.pointcloud_dir

    items = []
    # 扫描 raw 目录
    if raw_dir.exists():
        for f in raw_dir.iterdir():
            if f.is_dir() or f.name.startswith("."):
                continue
            name = f.stem  # 不含扩展名
            ext = f.suffix.lower()

            # 检查 Potree 是否已转换
            pc_path = pc_dir / name
            converted = complete_output(pc_path)

            # 检查是否还有对应的 LAS(同名的 .las)
            las_path = raw_dir / f"{name}.las"
            has_las = las_path.exists()

            items.append({
                "name": name,
                "ext": ext,
                "size": f.stat().st_size,
                "created_at": int(f.stat().st_mtime),
                "has_las": has_las,
                "converted": converted,
                "status": "done" if converted else ("pending" if has_las else "raw"),
            })

    # 按 name 去重(raw 里可能同时有 pcd 和 las,只展示一次)
    seen = {}
    for it in items:
        n = it["name"]
        if n not in seen or it["ext"] in (".pcd", ".las"):
            seen[n] = it
    return {"items": list(seen.values())}


# ---------------- 上传 + 自动转换 ----------------

@app.post("/api/pointclouds/upload")
async def upload_pointcloud(
    file: UploadFile = File(...),
    auto_convert: bool = True,
) -> dict[str, Any]:
    """上传原始 PCD/LAS 文件,可选自动触发转换

    - auto_convert=true: 上传完成后后台自动跑 PCD→LAS→Potree,返回 task_id
    - auto_convert=false: 仅存盘,需手动调 /convert 接口
    """
    if not file.filename:
        raise HTTPException(400, "文件名为空")

    filename = Path(file.filename)
    name = filename.stem
    ext = filename.suffix.lower()
    if filename.name != file.filename or not _is_safe_name(name):
        raise HTTPException(400, "非法文件名")
    if ext not in (".pcd", ".ply", ".las", ".laz"):
        raise HTTPException(400, "仅支持 pcd/ply/las/laz 格式")
    if projects.uses_ready_cloud(name):
        raise HTTPException(409, "点云已与项目绑定，请使用其他名称上传")

    raw_dir = settings.raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    dst = raw_dir / f"{name}{ext}"

    # 完成上传后再替换源文件，后台转换不会读到只写了一半的内容。
    with tempfile.TemporaryDirectory(prefix=".upload-", dir=raw_dir) as folder:
        pending = Path(folder) / dst.name
        with pending.open("wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        with projects.asset_lock:
            if projects.uses_ready_cloud(name):
                raise HTTPException(409, "点云已与项目绑定，请使用其他名称上传")
            pending.replace(dst)

    size = dst.stat().st_size

    if not auto_convert:
        return {"saved": str(dst), "size": size, "name": name, "task_id": None}

    # 创建转换任务
    task_id = str(uuid.uuid4())[:8]
    _tasks[task_id] = {
        "status": "pending",
        "stage": "queued",
        "progress": 0,
        "message": "已入队",
        "name": name,
        "created_at": time.time(),
    }

    # 后台启动转换协程(不阻塞响应)
    asyncio.create_task(_run_convert_pipeline(task_id, name, ext))

    return {
        "saved": str(dst),
        "size": size,
        "name": name,
        "task_id": task_id,
    }


async def _run_convert_pipeline(task_id: str, name: str, src_ext: str, *, force: bool = False) -> None:
    """执行 PCD→LAS→Potree 转换流水线(后台任务)"""
    task = _tasks[task_id]
    output = settings.pointcloud_dir / name
    loop = asyncio.get_running_loop()

    def update_progress(stage: str, progress: int, message: str) -> None:
        loop.call_soon_threadsafe(task.update, {
            "status": "converting", "stage": stage, "progress": progress, "message": message,
        })

    try:
        converted = await asyncio.to_thread(
            convert_to_potree,
            settings.raw_dir / f"{name}{src_ext}",
            output,
            Path(settings.potreeconverter_path),
            update_progress,
            force=force,
        )
        task.update(status="done", stage="finished" if converted else "skipped", progress=100,
                    message=f"转换完成: {output}" if converted else "源文件和转换版本相同，已复用现有结果")

    except PcdParseError as e:
        task.update(status="error", stage="pcd2las", progress=0,
                    message=f"PCD 解析失败: {e}")
    except Exception as e:
        task.update(status="error", stage="unknown", progress=0,
                    message=f"转换失败: {type(e).__name__}: {e}")


# ---------------- 转换状态 ----------------

# ---------------- 手动触发转换 ----------------

@app.post("/api/pointclouds/{name}/convert")
async def convert_pointcloud(name: str) -> dict[str, Any]:
    """手动触发已上传文件的转换(无需重新上传)

    适用于:
    - 上传时未自动转换(auto_convert=false)
    - 转换失败后重试
    - PotreeConverter 修复后重新转换
    """
    if not _is_safe_name(name):
        raise HTTPException(400, "非法名称")

    raw_dir = settings.raw_dir

    # 查找原始文件(pcd/las/laz/ply)
    src_ext = None
    for ext in (".pcd", ".las", ".laz", ".ply"):
        if (raw_dir / f"{name}{ext}").exists():
            src_ext = ext
            break

    if src_ext is None:
        raise HTTPException(404, f"未找到原始文件: {name}")

    # 创建转换任务
    task_id = str(uuid.uuid4())[:8]
    _tasks[task_id] = {
        "status": "pending",
        "stage": "queued",
        "progress": 0,
        "message": "手动触发转换",
        "name": name,
        "created_at": time.time(),
    }

    # 后台启动转换
    asyncio.create_task(_run_convert_pipeline(task_id, name, src_ext, force=True))

    return {"task_id": task_id, "name": name, "message": "转换已启动"}


@app.get("/api/pointclouds/{name}/status")
def get_status(name: str) -> dict[str, Any]:
    """查询点云转换状态(从最近一次转换任务中查)"""
    # 找到最近一个该 name 的任务
    candidates = [t for t in _tasks.values() if t.get("name") == name]
    if not candidates:
        # 没有任务,看文件系统
        pc = settings.pointcloud_dir / name
        if complete_output(pc):
            return {"status": "done", "stage": "filesystem", "progress": 100,
                    "message": "已存在转换结果"}
        return {"status": "unknown", "stage": "none", "progress": 0, "message": "无任务记录"}
    task = max(candidates, key=lambda t: t.get("created_at", 0))
    return task


@app.get("/api/pointclouds/{name}/progress")
async def progress_sse(name: str) -> StreamingResponse:
    """SSE 流式推送转换进度

    客户端用 EventSource 订阅,每秒推送一次状态,直到 status 变为 done/error
    """
    async def event_stream() -> AsyncGenerator[bytes, None]:
        last_progress = -1
        while True:
            # 查询状态
            candidates = [t for t in _tasks.values() if t.get("name") == name]
            if candidates:
                task = max(candidates, key=lambda t: t.get("created_at", 0))
            else:
                pc = settings.pointcloud_dir / name
                if complete_output(pc):
                    task = {"status": "done", "progress": 100, "message": "已就绪", "stage": "filesystem"}
                else:
                    task = {"status": "pending", "progress": 0, "message": "等待中", "stage": "queued"}

            # 只在进度变化时推送
            if task.get("progress") != last_progress or task.get("status") in ("done", "error"):
                last_progress = task.get("progress")
                data = json.dumps(task)
                yield f"data: {data}\n\n".encode()

            if task.get("status") in ("done", "error"):
                break

            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nginx 不缓冲
        },
    )


# ---------------- 点云列表 + 加载 ----------------

@app.get("/api/pointclouds")
def list_pointclouds() -> dict[str, Any]:
    """列出所有已转换为 Potree 格式的点云"""
    pc_root = settings.pointcloud_dir
    if not pc_root.exists():
        return {"items": []}

    items = []
    context = project_context.get()
    paths = [pc_root / context[0].pointcloud] if context else pc_root.iterdir()
    for sub in paths:
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        if not complete_output(sub):
            continue
        items.append({
            "name": sub.name,
            "url": f"/pointclouds/{sub.name}/metadata.json",
            "attributes": display_attributes(sub),
        })
    return {"items": items}


# ---------------- 文件管理: 删除/下载/重命名 ----------------

@app.delete("/api/pointclouds/{name}")
def delete_pointcloud(name: str) -> dict[str, Any]:
    """删除点云: 同时删除原始文件和转换结果"""
    if not _is_safe_name(name):
        raise HTTPException(400, "非法名称")

    deleted: list[str] = []
    with projects.asset_lock:
        if projects.uses_cloud(name):
            raise HTTPException(409, "点云已与项目绑定")

        raw_dir = settings.raw_dir
        pc_dir = settings.pointcloud_dir

        # 删 raw(所有扩展名)
        for ext in (".pcd", ".las", ".laz", ".ply"):
            p = raw_dir / f"{name}{ext}"
            if p.exists():
                p.unlink()
                deleted.append(str(p))

        # 删 Potree 输出
        pc = pc_dir / name
        if pc.exists():
            shutil.rmtree(pc)
            deleted.append(str(pc))

        if not deleted:
            raise HTTPException(404, f"未找到点云: {name}")

        # 删任务记录
        for tid in [tid for tid, t in _tasks.items() if t.get("name") == name]:
            _tasks.pop(tid, None)

        return {"deleted": deleted}


@app.get("/api/pointclouds/{name}/download")
def download_pointcloud(name: str, which: str = "pcd") -> FileResponse:
    """下载原始文件
    - which=pcd: 下载原始 PCD
    - which=las: 下载转换后的 LAS
    """
    if not _is_safe_name(name):
        raise HTTPException(400, "非法名称")

    raw_dir = settings.raw_dir
    ext_map = {"pcd": ".pcd", "las": ".las", "laz": ".laz", "ply": ".ply"}
    ext = ext_map.get(which.lower())
    if not ext:
        raise HTTPException(400, f"不支持的文件类型: {which}")

    path = raw_dir / f"{name}{ext}"
    if not path.exists():
        raise HTTPException(404, f"文件不存在: {path.name}")

    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type="application/octet-stream",
    )


class RenameReq(BaseModel):
    new_name: str


@app.post("/api/pointclouds/{name}/rename")
def rename_pointcloud(name: str, req: RenameReq) -> dict[str, Any]:
    """重命名点云(同时改 raw 文件名和 Potree 目录名)"""
    if not _is_safe_name(name) or not _is_safe_name(req.new_name):
        raise HTTPException(400, "非法名称")
    if name == req.new_name:
        raise HTTPException(400, "新旧名称相同")

    with projects.asset_lock:
        if projects.uses_cloud(name) or projects.uses_cloud(req.new_name):
            raise HTTPException(409, "点云已与项目绑定")

        raw_dir = settings.raw_dir
        pc_dir = settings.pointcloud_dir
        renamed: list[str] = []

        # 重命名 raw
        for ext in (".pcd", ".las", ".laz", ".ply"):
            src = raw_dir / f"{name}{ext}"
            if src.exists():
                dst = raw_dir / f"{req.new_name}{ext}"
                src.rename(dst)
                renamed.append(f"{src.name} -> {dst.name}")

        # 重命名 Potree 输出
        pc_src = pc_dir / name
        if pc_src.exists():
            pc_dst = pc_dir / req.new_name
            pc_src.rename(pc_dst)
            renamed.append(f"{pc_src.name} -> {pc_dst.name}")

        if not renamed:
            raise HTTPException(404, f"未找到点云: {name}")

        return {"renamed": renamed, "new_name": req.new_name}


def _is_safe_name(name: str) -> bool:
    """安全检查: 不允许路径穿越"""
    if not name or not all(c.isalnum() or c in "_-." for c in name):
        return False
    if ".." in name or "/" in name or "\\" in name:
        return False
    return True


# ---------------- Lanelet2 CRUD ----------------

class LineStringReq(BaseModel):
    coords: list[float]            # [x0,y0,z0, x1,y1,z1, ...]
    attrs: dict[str, str] | None = None
    lanelet_id: int | None = None
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class LineStringUpdateReq(BaseModel):
    coords: list[float] | None = None
    attrs: dict[str, str] | None = None


class SmoothBoundaryReq(BaseModel):
    strength: float
    max_offset: float


class SmoothBoundaryCommitReq(SmoothBoundaryReq):
    revision: int


class RestoreBoundaryReq(BaseModel):
    revision: int
    coords: list[float]
    max_offset: float


class BoundaryRolesReq(BaseModel):
    roles: list[Literal["road", "lane"]]


class LaneletReq(BaseModel):
    left_id: int
    right_id: int
    attrs: dict[str, str] | None = None
    revision: int | None = None


class LaneletUpdateReq(BaseModel):
    left_id: int | None = None
    right_id: int | None = None
    attrs: dict[str, str] | None = None


class DirectionalMarkingReq(BaseModel):
    center: tuple[float, float, float]
    heading_deg: float
    length: float
    width: float
    direction: str
    corners: list[tuple[float, float, float]] | None = None

    def geometry(self) -> tuple:
        return self.center, self.heading_deg, self.length, self.width, self.direction


class LaneletRelationsReq(BaseModel):
    predecessor: list[int] | None = None
    successor: list[int] | None = None


class TopologySuggestionReq(BaseModel):
    max_distance: float = 5.0


class ApplySuggestionsReq(BaseModel):
    suggestions: list[dict]


class MapFileReq(BaseModel):
    path: str | None = None        # 为 None 时使用 settings.map_file 默认路径


class ExportReq(MapFileReq):
    format: ExportFormat | None = None
    revision: int | None = None
    confirmed: bool = False


# ---- 第 5 轮: RegulatoryElement / TrafficLight / StopLine 请求模型 ----

class RegulatoryElementCreateReq(BaseModel):
    type: str                      # 'traffic_light' | 'stop_line' | 'crosswalk' | 'traffic_sign'
    lanelet_ids: list[int] = []    # 关联的 Lanelet ID 列表
    attrs: dict[str, str] | None = None


class RegulatoryElementUpdateReq(BaseModel):
    type: str | None = None
    lanelet_ids: list[int] | None = None
    attrs: dict[str, str] | None = None


class TrafficLightCreateReq(BaseModel):
    position: list[float]          # [x, y, z]
    orientation: list[float] = [0.0, 0.0, 0.0]  # [yaw, pitch, roll]
    lanelet_id: int | None = None  # 关联的车道
    attrs: dict[str, str] | None = None


class StopLineCreateReq(BaseModel):
    linestring_id: int             # 停止线对应的 LineString ID(必须已存在)
    lanelet_id: int | None = None  # 关联的车道


class StopLineGenerateReq(BaseModel):
    """根据车道方向生成停止线坐标的请求体"""
    lanelet_id: int                # 关联的车道 ID(与路径参数一致,便于校验)
    offset: float = 0.0            # 沿车道方向的偏移量(米)
    width: float | None = None     # 停止线宽度(米),None 则自动取车道宽度


def _is_safe_path(path: str, must_suffix: str = ".json") -> bool:
    """文件路径安全检查: 不允许路径穿越,且必须在 data_dir 内,扩展名匹配"""
    if not path:
        return False
    if ".." in path:
        return False
    p = Path(path)
    if must_suffix and p.suffix != must_suffix:
        return False
    try:
        resolved = p.resolve()
        data_dir = settings.data_dir.resolve()
        # 确保路径在 data_dir 目录内
        resolved.relative_to(data_dir)
        return True
    except (ValueError, OSError):
        return False


@app.post("/api/linestrings")
def create_linestring(req: LineStringReq) -> dict[str, Any]:
    try:
        return map_service().add_editor_linestring(req.coords, req.attrs, req.lanelet_id, req.request_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/linestrings")
def get_linestrings() -> dict[str, Any]:
    return {"items": map_service().list_linestrings()}


@app.get("/api/linestrings/{ls_id}")
def get_linestring(ls_id: int) -> dict[str, Any]:
    """获取单个 LineString"""
    ls = map_service().get_linestring(ls_id)
    if ls is None:
        raise HTTPException(404, f"LineString {ls_id} 不存在")
    return ls


def _boundary_edit_call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error


class SelectionItem(BaseModel):
    kind: Literal["point", "line", "polygon", "area", "lanelet", "traffic-light", "regulatory", "hd-feature", "directional-marking"]
    id: int


class SelectionRequest(BaseModel):
    selection: list[SelectionItem] = Field(max_length=1024)


class SelectionCommandRequest(SelectionRequest):
    command: str
    options: dict[str, float | str] = Field(default_factory=dict)
    revision: int


class SelectionHistoryRequest(BaseModel):
    revision: int
    direction: Literal["undo", "redo"]


@app.get("/api/selection-geometry")
def get_selection_geometry() -> dict:
    return selection_geometry(map_service())


@app.post("/api/selection-commands/available")
def get_available_selection_commands(request: SelectionRequest) -> dict:
    items = [item.model_dump() for item in request.selection]
    return _boundary_edit_call(available_commands, map_service(), items)


@app.post("/api/selection-commands")
def run_selection_command(request: SelectionCommandRequest) -> dict:
    items = [item.model_dump() for item in request.selection]
    return _boundary_edit_call(execute_selection_command, map_service(), request.command,
                               items, request.options, request.revision)


@app.put("/api/selection-commands/history/{token}")
def restore_selection_history(token: str, request: SelectionHistoryRequest) -> dict:
    return _boundary_edit_call(restore_selection_command, map_service(), token, request.direction, request.revision)


class VertexMoveReq(BaseModel):
    revision: int
    coords: tuple[float, float, float]


class CenterlineGenerationReq(BaseModel):
    revision: int
    lanelet_id: int | None = None


@app.get("/api/linestrings/{ls_id}/vertices/{point_id}")
def get_vertex(ls_id: int, point_id: int) -> dict:
    return _boundary_edit_call(map_service().boundary_vertex, ls_id, point_id)


@app.put("/api/linestrings/{ls_id}/vertices/{point_id}")
def move_vertex(ls_id: int, point_id: int, request: VertexMoveReq) -> dict:
    return _boundary_edit_call(map_service().move_boundary_vertex, ls_id, point_id, request.revision, request.coords)


@app.post("/api/centerlines")
def generate_centerlines(request: CenterlineGenerationReq) -> dict:
    return _boundary_edit_call(map_service().generate_centerlines, request.revision, request.lanelet_id)


@app.get("/api/geometry-revision")
def get_geometry_revision() -> dict:
    return {"revision": map_service().geometry_revision}


@app.post("/api/linestrings/{ls_id}/smooth/preview")
def preview_smoothing(ls_id: int, request: SmoothBoundaryReq) -> dict:
    return _boundary_edit_call(map_service().preview_boundary_smoothing, ls_id, request.strength, request.max_offset)


@app.post("/api/linestrings/{ls_id}/smooth")
def commit_smoothing(ls_id: int, request: SmoothBoundaryCommitReq) -> dict:
    return _boundary_edit_call(map_service().commit_boundary_smoothing, ls_id, request.revision,
                               request.strength, request.max_offset)


@app.put("/api/linestrings/{ls_id}/smooth/geometry")
def restore_boundary_geometry(ls_id: int, request: RestoreBoundaryReq) -> dict:
    return _boundary_edit_call(map_service().restore_boundary_geometry, ls_id, request.revision,
                               request.coords, request.max_offset)


@app.put("/api/linestrings/{ls_id}/roles")
def set_boundary_roles(ls_id: int, request: BoundaryRolesReq) -> dict:
    return _boundary_edit_call(map_service().set_boundary_roles, ls_id, request.roles)


class LinePropertiesReq(BaseModel):
    type: str
    subtype: str
    roles: list[str] = Field(default_factory=list)


@app.put("/api/linestrings/{ls_id}/properties")
def update_line_properties(ls_id: int, req: LinePropertiesReq) -> dict:
    return _boundary_edit_call(map_service().update_line_properties, ls_id, req.type, req.subtype, req.roles)


@app.put("/api/linestrings/{ls_id}")
def update_linestring(ls_id: int, req: LineStringUpdateReq) -> dict[str, Any]:
    """更新线段坐标或属性，保留 ID 和已有引用。"""
    try:
        new_id = map_service().update_linestring(ls_id, req.coords, req.attrs)
        return {"old_id": ls_id, "id": new_id}
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.delete("/api/linestrings/{ls_id}")
def delete_linestring(ls_id: int) -> dict[str, Any]:
    """删除单个 LineString"""
    try:
        deleted = map_service().delete_linestring(ls_id)
        if not deleted:
            raise HTTPException(404, f"LineString {ls_id} 不存在")
        return {"deleted": ls_id}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.delete("/api/linestrings")
def clear_linestrings() -> dict[str, Any]:
    """清空所有 LineString 和 Lanelet"""
    try:
        count = map_service().clear()
        return {"cleared": count}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/linestrings/save")
def save_linestrings(req: MapFileReq) -> dict[str, Any]:
    """将当前 map 的所有 LineString / Lanelet 保存到 JSON 文件"""
    path = working_map_file(req.path)
    if not _is_safe_path(path):
        raise HTTPException(400, f"非法路径(必须在 data_dir 内且为 .json 文件): {path}")
    try:
        saved = map_service().save_to_file(path)
        return {"path": saved}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/linestrings/load")
def load_linestrings(req: MapFileReq) -> dict[str, Any]:
    """从 JSON 文件加载 LineString / Lanelet(会清空当前 map)"""
    path = working_map_file(req.path)
    if not _is_safe_path(path):
        raise HTTPException(400, f"非法路径(必须在 data_dir 内且为 .json 文件): {path}")
    try:
        result = map_service().load_from_file(path)
        return {"path": path, **result}
    except FileNotFoundError:
        raise HTTPException(404, f"文件不存在: {path}")
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"JSON 解析失败: {e}")
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/lanelets")
def create_lanelet(req: LaneletReq) -> dict[str, Any]:
    if req.revision is not None:
        lane_id = _boundary_edit_call(map_service().add_lanelet, req.left_id, req.right_id,
                                      req.attrs, revision=req.revision)
        return {"id": lane_id}
    try:
        lid = map_service().add_lanelet(req.left_id, req.right_id, req.attrs)
        return {"id": lid}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/lanelets/preview")
def preview_lanelet(left_id: int, right_id: int) -> dict:
    return _boundary_edit_call(map_service().preview_lanelet, left_id, right_id)


@app.get("/api/lanelets")
def get_lanelets() -> dict[str, Any]:
    return {"items": map_service().list_lanelets()}


# 以下两个字面量路由必须放在 /api/lanelets/{ll_id} 之前注册,
# 否则 {ll_id}(int) 会先尝试匹配 "relations"/"geometry"(虽 int 转换会失败,但显式靠前更清晰)


@app.get("/api/lanelets/relations")
def get_all_lanelet_relations() -> dict[str, Any]:
    """获取所有 Lanelet 的拓扑关系(前驱/后继)"""
    return {"items": map_service().get_all_relations()}


@app.get("/api/lanelets/geometry")
def list_lanelets_geometry() -> dict[str, Any]:
    """列出所有 Lanelet 带几何数据(左右边界坐标)"""
    return {"items": map_service().list_lanelets_with_geometry()}


@app.get("/api/lanelets/suggest_topology")
def suggest_topology(req: TopologySuggestionReq | None = None) -> dict[str, Any]:
    """自动建议 Lanelet 拓扑关系"""
    max_dist = req.max_distance if req else 5.0
    try:
        suggestions = map_service().suggest_topology(max_dist)
        return {"suggestions": suggestions, "count": len(suggestions)}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/lanelets/apply_suggestions")
def apply_topology_suggestions(req: ApplySuggestionsReq) -> dict[str, Any]:
    """批量应用拓扑建议"""
    try:
        result = map_service().apply_topology_suggestions(req.suggestions)
        return result
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/lanelets/{lanelet_id}/generate_stop_line")
def generate_stop_line(lanelet_id: int, req: StopLineGenerateReq) -> dict[str, Any]:
    """根据车道方向生成与车道垂直的停止线坐标

    路径参数 lanelet_id 与请求体中的 lanelet_id 应一致;
    返回 {coords: [x1, y1, z1, x2, y2, z2]} 两个端点的坐标。
    """
    # 校验路径参数与请求体一致(不一致时以路径参数为准,但提示警告)
    if req.lanelet_id != lanelet_id:
        # 以路径参数为准,忽略 body 中的 lanelet_id
        pass
    try:
        coords = map_service().generate_stop_line_coords(
            lanelet_id=lanelet_id,
            offset=req.offset,
            width=req.width,
        )
        return {"coords": coords}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/lanelets/{ll_id}")
def get_lanelet(ll_id: int) -> dict[str, Any]:
    """获取单个 Lanelet(含左右边界坐标)"""
    ll = map_service().get_lanelet(ll_id)
    if ll is None:
        raise HTTPException(404, f"Lanelet {ll_id} 不存在")
    return ll


@app.put("/api/lanelets/{ll_id}")
def update_lanelet(ll_id: int, req: LaneletUpdateReq) -> dict[str, Any]:
    """更新 Lanelet 的左右边界或属性

    由于 lanelet2 ID 固定,更新会删除旧的并创建新的,返回新 ID。
    """
    try:
        new_id = map_service().update_lanelet(
            ll_id, req.left_id, req.right_id, req.attrs
        )
        return {"old_id": ll_id, "id": new_id}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.delete("/api/lanelets/{ll_id}")
def delete_lanelet(ll_id: int) -> dict[str, Any]:
    """删除单个 Lanelet"""
    try:
        deleted = map_service().delete_lanelet(ll_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    if not deleted:
        raise HTTPException(404, f"Lanelet {ll_id} 不存在")
    return {"deleted": ll_id}


@app.get("/api/lanelets/{ll_id}/geometry")
def get_lanelet_geometry(ll_id: int) -> dict[str, Any]:
    """获取 Lanelet 几何数据(左右边界坐标,用于前端绘制)"""
    geom = map_service().get_lanelet_geometry(ll_id)
    if geom is None:
        raise HTTPException(404, f"Lanelet {ll_id} 不存在")
    return geom


@app.put("/api/lanelets/{ll_id}/relations")
def set_lanelet_relations(ll_id: int, req: LaneletRelationsReq) -> dict[str, Any]:
    """设置 Lanelet 的前驱/后继拓扑关系

    body: {predecessor: [int] | null, successor: [int] | null}
    - null 表示不修改该方向
    - 空数组表示清除该方向
    """
    try:
        map_service().set_lanelet_relations(ll_id, req.predecessor, req.successor)
        # 返回设置后的实际关系
        rel = map_service().get_lanelet_relations(ll_id)
        return rel
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/lanelets/{ll_id}/relations")
def get_lanelet_relations(ll_id: int) -> dict[str, Any]:
    """获取 Lanelet 的前驱/后继拓扑关系"""
    rel = map_service().get_lanelet_relations(ll_id)
    if rel is None:
        raise HTTPException(404, f"Lanelet {ll_id} 不存在")
    return rel


@app.get("/api/map/health")
def map_health() -> dict[str, Any]:
    """检查 lanelet2 和当前 map 状态"""
    linestrings = map_service().list_linestrings()
    lanelets = map_service().list_lanelets()
    return {
        "lanelet2_available": map_service().is_available(),
        "linestring_count": len(linestrings),
        "lanelet_count": len(lanelets),
        "directional_marking_count": len(map_service().list_directional_markings()),
        "origin": map_service().get_origin(),
        "projector_type": map_service().get_projector_type(),
        "mgrs_available": map_service().is_mgrs_available(),
        "map_file": working_map_file(),
        "map_exists": os.path.exists(working_map_file()),
    }


@app.post("/api/map/save")
def save_map_endpoint(req: MapFileReq | None = None) -> dict[str, Any]:
    """保存当前所有标注(LineString + Lanelet + RE)到默认或指定 JSON 文件"""
    path = working_map_file(req.path if req else None)
    if not _is_safe_path(path):
        raise HTTPException(400, f"非法路径: {path}")
    try:
        saved = map_service().save_to_file(path)
        linestrings = map_service().list_linestrings()
        lanelets = map_service().list_lanelets()
        return {
            "path": saved,
            "linestring_count": len(linestrings),
            "lanelet_count": len(lanelets),
            "message": f"已保存 {len(linestrings)} 条线段 + {len(lanelets)} 个 Lanelet",
        }
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/map/load")
def load_map_endpoint(req: MapFileReq | None = None) -> dict[str, Any]:
    """从默认或指定 JSON 文件加载标注(会清空当前 map)"""
    path = working_map_file(req.path if req else None)
    if not _is_safe_path(path):
        raise HTTPException(400, f"非法路径: {path}")
    try:
        result = map_service().load_from_file(path)
        return {"path": path, **result}
    except FileNotFoundError:
        raise HTTPException(404, f"文件不存在: {path}")
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"JSON 解析失败: {e}")
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/export")
def export_map(req: ExportReq | None = None) -> dict[str, Any]:
    """导出当前地图为 Lanelet2 .osm 文件

    body: { path?: string }
    - path 为空时,输出到 data/exports/map_<timestamp>.osm
    - path 必须位于 data_dir 内且扩展名为 .osm
    返回: { path, filename, size, download_url }
    """
    body = req or ExportReq()
    if body.format is not None:
        return _export_checked(body)
    exports_dir = settings.exports_dir
    exports_dir.mkdir(parents=True, exist_ok=True)

    if body.path:
        if not _is_safe_path(body.path, must_suffix=".osm"):
            raise HTTPException(
                400, f"非法路径(必须在 data_dir 内且为 .osm 文件): {body.path}"
            )
        out_path = body.path
    else:
        filename = f"map_{int(time.time())}.osm"
        out_path = str(exports_dir / filename)

    try:
        written = map_service().export_osm(out_path)
    except RuntimeError as e:
        # lanelet2 未安装
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))

    p = Path(written)
    return {
        "path": str(p),
        "filename": p.name,
        "size": p.stat().st_size,
        "download_url": f"/api/export/download/{p.name}",
    }


@app.get("/api/export/preflight")
def export_preflight(format: ExportFormat) -> dict:
    return prepare_export(map_service().export_snapshot(), format).report


def _export_checked(request: ExportReq) -> dict:
    assert request.format is not None
    snapshot = map_service().export_snapshot()
    if request.revision != snapshot["revision"]:
        raise HTTPException(409, "地图版本已变化，请重新预检")
    prepared = prepare_export(snapshot, request.format)
    report = prepared.report
    if report["blocked"]:
        text = "；".join(item["message"] for item in report["items"] if item["status"] == "blocked")
        raise HTTPException(422, text)
    if report["confirmation_required"] and not request.confirmed:
        raise HTTPException(409, "请先确认预检中的近似或附带记录")

    root = settings.exports_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    extension = SUFFIX[request.format]
    if request.path:
        path = Path(request.path).resolve()
        if not path.is_relative_to(root) or path.parent != root or path.suffix.lower() != extension:
            raise HTTPException(400, "输出文件须在导出目录内，并使用对应格式的扩展名")
    else:
        path = root / f"map_{snapshot['revision']}_{uuid.uuid4().hex[:8]}{extension}"
    report_path = path.with_name(f"{path.name}.report.json")
    with tempfile.TemporaryDirectory(prefix=".export-", dir=root) as workdir:
        staged = Path(workdir) / path.name
        staged_report = Path(workdir) / report_path.name
        try:
            prepared.write(staged)
            save_report(report, staged_report)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(422, str(error)) from error
        with map_service()._map_lock:
            if map_service().geometry_revision != request.revision:
                raise HTTPException(409, "地图版本已变化，请重新预检")
            os.replace(staged_report, report_path)
            os.replace(staged, path)
    return {
        "path": str(path), "filename": path.name, "size": path.stat().st_size,
        "download_url": f"/api/export/download/{path.name}",
        "report_url": f"/api/export/download/{report_path.name}", "revision": request.revision,
    }


class ImportReq(BaseModel):
    path: str


@app.post("/api/import")
def import_map(req: ImportReq) -> dict[str, Any]:
    """导入 .osm 文件(会清空当前 map 后重建)

    body: { path: string }
    返回: { linestring_count, lanelet_count, regulatory_count }
    """
    if not _is_safe_path(req.path, must_suffix=".osm"):
        raise HTTPException(
            400, f"非法路径(必须在 data_dir 内且为 .osm 文件): {req.path}"
        )
    if not Path(req.path).exists():
        raise HTTPException(404, f"文件不存在: {req.path}")

    try:
        stats = map_service().import_osm(req.path)
        return stats
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/export/download/{filename}")
def download_export(filename: str) -> FileResponse:
    """下载已导出的 .osm 文件"""
    if not _is_safe_name(filename) or not filename.lower().endswith((".osm", ".xodr", ".osm.report.json", ".xodr.report.json")):
        raise HTTPException(400, "非法文件名")
    path = settings.exports_dir / filename
    if not path.exists():
        raise HTTPException(404, f"文件不存在: {filename}")
    return FileResponse(
        path=str(path),
        filename=filename,
        media_type="application/octet-stream",
    )


# ---------------- 校验: 拓扑 / 几何 ----------------

@app.get("/api/validate/topology")
def validate_topology() -> dict[str, Any]:
    """拓扑校验(孤立车道 / 断头路 / 方向冲突)"""
    try:
        return {"items": map_service().validate_topology()}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/validate/geometry")
def validate_geometry() -> dict[str, Any]:
    """几何校验(LineString 重叠 / 自相交 / Lanelet 左右边界交叉)"""
    try:
        return {"items": map_service().validate_geometry()}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


# ---------------- 坐标系原点配置 ----------------

class OriginReq(BaseModel):
    lat: float
    lon: float
    alt: float = 0.0
    # 投影器类型: 'utm' 或 'mgrs',可选。为 None 时保持当前类型不变
    projector_type: str | None = None


@app.put("/api/config/origin")
def set_origin(req: OriginReq) -> dict[str, Any]:
    """设置投影原点(WGS84 经纬度 + 高程),可选切换 projector 类型

    body: { lat, lon, alt, projector_type? }
    - projector_type 为 'utm' 或 'mgrs',省略时保持当前类型不变
    - 切换 projector 类型会重建投影器,已有几何数据建议重新加载
    """
    try:
        map_service().set_origin(req.lat, req.lon, req.alt, req.projector_type)
        return {
            **map_service().get_origin(),
            "projector_type": map_service().get_projector_type(),
            "mgrs_available": map_service().is_mgrs_available(),
        }
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/config/origin")
def get_origin() -> dict[str, Any]:
    """获取当前投影原点 {lat, lon, alt} 与投影器类型"""
    return {
        **map_service().get_origin(),
        "confirmed": map_service().origin_confirmed,
        "projector_type": map_service().get_projector_type(),
        "mgrs_available": map_service().is_mgrs_available(),
    }


# ---------------- 第 5 轮: RegulatoryElement / TrafficLight / StopLine ----------------

@app.get("/api/directional_markings")
def list_directional_markings() -> dict[str, Any]:
    return {"items": map_service().list_directional_markings()}


@app.get("/api/features")
def list_hd_features() -> dict:
    return {"items": [map_service().hd_feature_display(item["id"]) for item in map_service().list_hd_features()]}


@app.post("/api/features", status_code=201)
def create_hd_feature(feature: MapFeature) -> dict:
    record = _boundary_edit_call(map_service().put_hd_feature, feature)
    return map_service().hd_feature_display(record["id"])


@app.get("/api/features/{feature_id}")
def get_hd_feature(feature_id: int) -> dict:
    feature = map_service().hd_feature_display(feature_id)
    if feature is None:
        raise HTTPException(404, f"要素 #{feature_id} 不存在")
    return feature


@app.put("/api/features/{feature_id}")
def update_hd_feature(feature_id: int, feature: MapFeature) -> dict:
    record = _boundary_edit_call(map_service().put_hd_feature, feature, feature_id)
    return map_service().hd_feature_display(record["id"])


@app.delete("/api/features/{feature_id}")
def delete_hd_feature(feature_id: int) -> dict:
    if not _boundary_edit_call(map_service().delete_hd_feature, feature_id):
        raise HTTPException(404, f"要素 #{feature_id} 不存在")
    return {"deleted": feature_id}


@app.get("/api/lanelets/{lanelet_id}/effective_speed")
def effective_speed(lanelet_id: int, station: float, direction: Literal["forward", "backward"] = "forward") -> dict:
    return {"limit": _boundary_edit_call(map_service().effective_speed, lanelet_id, station, direction)}


def project_resources() -> Path:
    context = project_context.get()
    root = context[0].map_file.parent if context and context[0].id != "default" else settings.data_dir
    return root / "resources"


def read_exchange_file(upload: UploadFile, extensions: set[str], limit: int) -> tuple[str, bytes]:
    name = Path(upload.filename or "").name
    if Path(name).suffix.lower() not in extensions:
        raise HTTPException(415, "文件扩展名与导入格式不符")
    data = upload.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"文件超过 {limit // (1024 * 1024)} MiB")
    return name, data


@app.post("/api/map/import/preflight")
def preflight_map_import(
    file: UploadFile = File(...),
    format: Literal["lanelet2", "opendrive"] = Form(...),
    lat: float = Form(...), lon: float = Form(...), alt: float = Form(...),
    projector: Literal["utm", "mgrs"] = Form(...),
    confirmed: bool = Form(False),
) -> dict:
    if not import_preflight_slots.acquire(blocking=False):
        raise HTTPException(429, "同时处理的导入预检已达上限，请稍后重试")
    try:
        return _preflight_map_import(file, format, lat, lon, alt, projector, confirmed)
    finally:
        import_preflight_slots.release()


def _preflight_map_import(file, format, lat, lon, alt, projector, confirmed) -> dict:
    extensions = {".osm"} if format == "lanelet2" else {".xodr", ".opendrive"}
    filename, data = read_exchange_file(file, extensions, map_import.MAX_MAP_BYTES)
    if not confirmed:
        raise HTTPException(422, "请明确确认导入地图使用的坐标基准")
    current = map_service()
    path = Path(working_map_file())
    with current._map_lock:
        revision = current.geometry_revision
        original_frame = {**current.get_origin(), "projector": current.projector_type,
                          "confirmed": current.origin_confirmed}
        counts = map_import.summary(current)
        dirty = current.has_unsaved_edits(path)
    frame = {"lat": lat, "lon": lon, "alt": alt, "projector": projector, "confirmed": True}
    report = {"filename": filename, "format": format, "current_revision": revision, "frame": frame,
              "current_frame": original_frame, "current_counts": counts, "has_unsaved_edits": dirty}
    if not all(map(math.isfinite, (lat, lon, alt))):
        raise HTTPException(422, "投影原点必须使用有限数值")
    try:
        candidate, details = map_import.prepare(data, format, frame)
        key, expires = import_candidates.put(str(path), revision, candidate)
    except (ValueError, RuntimeError, ET.ParseError, OverflowError, KeyError, IndexError) as error:
        return {**report, "candidate_id": None, "blockers": [str(error)[:1000]]}
    details["differences"] = [
        *details["differences"],
        *(["导入后采用本次确认的坐标原点与投影，请核对点云和参考层配准"]
          if frame != original_frame else []),
    ]
    return {**report, **details, "candidate_id": key, "expires_at": expires, "blockers": []}


class MapImportCommit(BaseModel):
    decision: Literal["replace", "discard", "save"] = "replace"


@app.post("/api/map/import/{candidate_id}/commit")
def commit_map_import(candidate_id: str, request: MapImportCommit) -> dict:
    current = map_service()
    path = Path(working_map_file())
    backup = (project_resources() / "import-backups" / f"{uuid.uuid4().hex}.json"
              if request.decision == "save" else None)
    try:
        import_candidates.accept(str(path), candidate_id, current, path, request.decision, backup)
    except KeyError as error:
        raise HTTPException(410, "导入预检已过期或已取消，请重新上传") from error
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from error
    except OSError as error:
        raise HTTPException(500, "无法保存地图，当前地图仍保留") from error
    return {"counts": map_import.summary(current), "backup": backup.stem if backup else None}


@app.delete("/api/map/import/{candidate_id}")
def cancel_map_import(candidate_id: str) -> dict:
    try:
        import_candidates.cancel(working_map_file(), candidate_id)
    except KeyError:
        pass
    return {"cancelled": True}


@app.get("/api/map/import/backups/{backup_id}")
def download_import_backup(backup_id: str) -> FileResponse:
    if len(backup_id) != 32 or any(char not in "0123456789abcdef" for char in backup_id):
        raise HTTPException(404, "地图备份不存在")
    path = project_resources() / "import-backups" / f"{backup_id}.json"
    if not path.is_file():
        raise HTTPException(404, "地图备份不存在")
    return FileResponse(path, filename=f"map-backup-{backup_id[:8]}.json", media_type="application/json")


@app.post("/api/resources/trajectory", status_code=201)
def import_trajectory(file: UploadFile = File(...), confirmed: bool = Form(False)) -> dict:
    if not confirmed:
        raise HTTPException(422, "请确认轨迹使用当前项目的局部米制 XYZ 坐标")
    name, data = read_exchange_file(file, {".csv"}, map_resources.MAX_RESOURCE_BYTES)
    try:
        record = map_resources.trajectory(data, name)
        map_resources.write_json(project_resources() / "trajectories" / f"{record['id']}.json", record)
    except (ValueError, csv.Error) as error:
        raise HTTPException(422, str(error)) from error
    return {"id": record["id"], "name": record["name"], "point_count": len(record["coordinates"])}


def pcd_dataset_path(dataset: str) -> Path:
    context = project_context.get()
    if not _is_safe_name(dataset) or dataset.startswith("."):
        raise HTTPException(422, "点云资源名称无效")
    if context and context[0].pointcloud != dataset:
        raise HTTPException(422, "请选择当前项目绑定的点云")
    if not complete_output(settings.pointcloud_dir / dataset):
        raise HTTPException(404, "点云资源未就绪")
    return project_resources() / "pcd-index" / f"{dataset}.json"


@app.post("/api/resources/pcd-meta")
def import_pcd_meta(file: UploadFile = File(...), dataset: str = Form(...), confirmed: bool = Form(False)) -> dict:
    destination = pcd_dataset_path(dataset)
    _, data = read_exchange_file(file, {".yaml", ".yml"}, map_resources.MAX_RESOURCE_BYTES)
    group = settings.raw_dir / dataset
    has_group = group.is_dir()
    paths = group.iterdir() if has_group else settings.raw_dir.iterdir()
    available = {path.name for path in paths if path.suffix.lower() == ".pcd" and path.is_file()}
    available.update(
        f"{path.name}.pcd" for path in settings.pointcloud_dir.iterdir()
        if path.is_dir() and not path.name.startswith(".") and complete_output(path)
        and (not has_group or path.name == dataset)
    )
    try:
        report = map_resources.pcd_index(data, dataset, available)
    except (ValueError, YAMLError, RecursionError) as error:
        raise HTTPException(422, f"PCD Map Meta 无法读取：{str(error)[:240]}") from error
    if confirmed:
        if report["counts"]["conflict"]:
            raise HTTPException(409, "索引存在重复文件或冲突网格，请修正后重新预检")
        map_resources.write_json(destination, report)
    return report


@app.get("/api/resources/pcd-meta/{dataset}")
def get_pcd_meta(dataset: str) -> dict:
    destination = pcd_dataset_path(dataset)
    if not destination.is_file():
        raise HTTPException(404, "该点云尚未关联 PCD Map Meta")
    return json.loads(destination.read_text(encoding="utf-8"))


class MapConfigExport(BaseModel):
    visible_layers: dict[str, bool] = Field(default_factory=dict)
    grid_zoom: int | None = Field(default=None, ge=0, le=24)
    mesh_ids: bool = False


@app.post("/api/resources/map-config")
def export_map_config(request: MapConfigExport) -> JSONResponse:
    service = map_service()
    try:
        config = map_resources.portable_config(
            service, list_reference_layers()["items"], request.visible_layers, request.grid_zoom, request.mesh_ids,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return JSONResponse(config, headers={"Content-Disposition": 'attachment; filename="map-config.json"'})


@app.get("/api/reference_layers")
def list_reference_layers() -> dict:
    return {"items": [*reference_layers.catalog(map_service(), settings.data_dir),
                      *map_resources.trajectory_layers(project_resources())]}


@app.get("/api/reference_layers/{layer_id}/tiles")
def reference_tiles(layer_id: str, min_x: float, min_y: float, max_x: float, max_y: float,
                    zoom: int | None = None) -> dict:
    return _boundary_edit_call(reference_layers.tiles, map_service(), settings.data_dir,
                               layer_id, (min_x, min_y, max_x, max_y), zoom)


@app.get("/api/reference_layers/{layer_id}/vectors")
def reference_vectors(layer_id: str) -> dict:
    if map_resources.TRAJECTORY_ID.fullmatch(layer_id):
        try:
            record = map_resources.read_trajectory(project_resources(), layer_id)
        except FileNotFoundError as error:
            raise HTTPException(404, "轨迹不存在") from error
        return {"points": [], "paths": [record["coordinates"]], "timestamps": record["timestamps"]}
    return _boundary_edit_call(reference_layers.vectors, map_service(), settings.data_dir, layer_id)


@app.post("/api/directional_markings", status_code=201)
def create_directional_marking(req: DirectionalMarkingReq) -> dict[str, Any]:
    if not map_service().is_available():
        raise HTTPException(503, "lanelet2 库未安装")
    try:
        return map_service().add_directional_marking(*req.geometry(), corners=req.corners)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/directional_markings/{marking_id}")
def get_directional_marking(marking_id: int) -> dict[str, Any]:
    marking = map_service().get_directional_marking(marking_id)
    if marking is None:
        raise HTTPException(404, f"导向标线 #{marking_id} 不存在")
    return marking


@app.put("/api/directional_markings/{marking_id}")
def update_directional_marking(marking_id: int, req: DirectionalMarkingReq) -> dict[str, Any]:
    try:
        marking = map_service().update_directional_marking(marking_id, *req.geometry())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if marking is None:
        raise HTTPException(404, f"导向标线 #{marking_id} 不存在")
    return marking


@app.delete("/api/directional_markings/{marking_id}")
def delete_directional_marking(marking_id: int) -> dict[str, Any]:
    try:
        deleted = map_service().delete_directional_marking(marking_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    if not deleted:
        raise HTTPException(404, f"导向标线 #{marking_id} 不存在")
    return {"deleted": marking_id}


@app.post("/api/regulatory_elements")
def create_regulatory_element(req: RegulatoryElementCreateReq) -> dict[str, Any]:
    """创建 RegulatoryElement

    body: { type, lanelet_ids, attrs }
    type: 'traffic_light' | 'stop_line' | 'crosswalk' | 'traffic_sign'
    """
    try:
        re_id = map_service().add_regulatory_element(req.type, req.lanelet_ids, req.attrs)
        return {"id": re_id}
    except RuntimeError as e:
        # lanelet2 未安装(降级模式)
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/regulatory_elements")
def list_regulatory_elements() -> dict[str, Any]:
    """列出所有 RegulatoryElement"""
    return {"items": map_service().list_regulatory_elements()}


@app.get("/api/regulatory_elements/{re_id}")
def get_regulatory_element(re_id: int) -> dict[str, Any]:
    """获取单个 RegulatoryElement"""
    re = map_service().get_regulatory_element(re_id)
    if re is None:
        raise HTTPException(404, f"RegulatoryElement {re_id} 不存在")
    return re


@app.put("/api/regulatory_elements/{re_id}")
def update_regulatory_element(re_id: int, req: RegulatoryElementUpdateReq) -> dict[str, Any]:
    """更新 RegulatoryElement(type / lanelet_ids / attrs,null 表示不修改)"""
    try:
        updated = map_service().update_regulatory_element(
            re_id, req.type, req.lanelet_ids, req.attrs
        )
        if updated is None:
            raise HTTPException(404, f"RegulatoryElement {re_id} 不存在")
        return updated
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.delete("/api/regulatory_elements/{re_id}")
def delete_regulatory_element(re_id: int) -> dict[str, Any]:
    """删除 RegulatoryElement"""
    if not map_service().delete_regulatory_element(re_id):
        raise HTTPException(404, f"RegulatoryElement {re_id} 不存在")
    return {"deleted": re_id}


@app.post("/api/traffic_lights")
def create_traffic_light(req: TrafficLightCreateReq) -> dict[str, Any]:
    """创建红绿灯

    body: { position: [x,y,z], orientation: [yaw,pitch,roll], lanelet_id?, attrs? }
    """
    try:
        tl_id = map_service().add_traffic_light(
            req.position, req.orientation, req.lanelet_id, req.attrs
        )
        return {"id": tl_id}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/traffic_lights")
def list_traffic_lights() -> dict[str, Any]:
    """列出所有红绿灯"""
    return {"items": map_service().list_traffic_lights()}


@app.delete("/api/traffic_lights/{tl_id}")
def delete_traffic_light(tl_id: int) -> dict[str, Any]:
    """删除红绿灯"""
    if not map_service().delete_traffic_light(tl_id):
        raise HTTPException(404, f"TrafficLight {tl_id} 不存在")
    return {"deleted": tl_id}


@app.post("/api/stop_lines")
def create_stop_line(req: StopLineCreateReq) -> dict[str, Any]:
    """创建停止线(关联一条已存在的 LineString + 可选 Lanelet)

    body: { linestring_id, lanelet_id? }
    """
    try:
        sl_id = map_service().add_stop_line(req.linestring_id, req.lanelet_id)
        return {"id": sl_id}
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/stop_lines")
def list_stop_lines() -> dict[str, Any]:
    """列出所有停止线"""
    return {"items": map_service().list_stop_lines()}


@app.delete("/api/stop_lines/{sl_id}")
def delete_stop_line(sl_id: int) -> dict[str, Any]:
    """删除停止线(仅删除关联记录,不删除底层 LineString)"""
    if not map_service().delete_stop_line(sl_id):
        raise HTTPException(404, f"StopLine {sl_id} 不存在")
    return {"deleted": sl_id}


# ---------------- 静态资源:点云目录 ----------------

reference_dir = settings.data_dir / "reference"
reference_dir.mkdir(exist_ok=True)
app.mount("/api/reference-files", StaticFiles(directory=str(reference_dir)), name="reference-files")

app.mount(
    "/pointclouds",
    StaticFiles(directory=str(settings.pointcloud_dir)),
    name="pointclouds",
)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.host, port=settings.port)
