"""Local project catalog with independently saved vector maps."""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from .converters.potree import complete_output
from .lanelet2_service import Lanelet2Service
from .map_resources import write_json


ProjectCompletion = Literal['in_progress', 'completed']
ProjectStatus = Literal['in_progress', 'needs_changes', 'completed']
PROJECT_ID = re.compile(r'[0-9a-f]{32}')
MAX_FEEDBACK_LENGTH = 2000


@dataclass(frozen=True)
class ProjectFeedback:
    id: str
    content: str
    created_at: str
    resolved_at: str | None = None


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    pointcloud: str | None
    map_file: Path
    status: ProjectStatus
    updated_at: str | None
    feedback: tuple[ProjectFeedback, ...]

    @property
    def pending_feedback_count(self) -> int:
        return sum(item.resolved_at is None for item in self.feedback)

    def summary(self, pointcloud_dir: Path) -> dict:
        return {
            'id': self.id,
            'name': self.name,
            'pointcloud': self.pointcloud,
            'has_vectors': self.map_file.is_file(),
            'pointcloud_ready': bool(self.pointcloud and complete_output(pointcloud_dir / self.pointcloud)),
            'status': self.status,
            'updated_at': self.updated_at,
            'pending_feedback_count': self.pending_feedback_count,
        }


class ProjectCatalog:
    def __init__(self, root: Path, default_map: Path, pointcloud_dir: Path):
        self.root = root
        self.pointcloud_dir = pointcloud_dir
        self._default_map = default_map
        self._default_binding = root / 'default-pointcloud.json'
        self._default_manifest = root / 'default-project.json'
        self._services: dict[str, Lanelet2Service] = {}
        self._catalog_lock = RLock()
        self.asset_lock = RLock()

    def _read_manifest(self, project_id: str) -> tuple[Path, dict]:
        if project_id == 'default':
            path = self._default_manifest
            return path, json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        if not PROJECT_ID.fullmatch(project_id):
            raise KeyError(project_id)
        directory = self.root / project_id
        path = directory / 'project.json'
        if not path.is_file() or directory.is_symlink():
            raise KeyError(project_id)
        return path, json.loads(path.read_text(encoding='utf-8'))

    def _project(self, project_id: str, manifest: Path, record: dict) -> Project:
        if project_id == 'default':
            name = record.get('name', '原有工作地图')
            cloud = None
            if self._default_binding.is_file():
                cloud = json.loads(self._default_binding.read_text(encoding='utf-8'))['pointcloud']
                if not safe_cloud_name(cloud):
                    raise ValueError('旧项目的点云绑定无效')
            map_file = self._default_map
            binding_time = file_timestamp(self._default_binding)
        else:
            name = record['name']
            cloud = record['pointcloud']
            if not safe_cloud_name(cloud):
                raise ValueError('项目点云名称无效')
            map_file = manifest.with_name('map.json')
            binding_time = None
        feedback = tuple(ProjectFeedback(**item) for item in record.get('feedback', []))
        status: ProjectStatus = 'completed' if record.get('status') == 'completed' else 'in_progress'
        if any(item.resolved_at is None for item in feedback):
            status = 'needs_changes'
        timestamps = (
            record.get('updated_at') or file_timestamp(manifest),
            binding_time,
            file_timestamp(map_file),
        )
        updated_at = max((value for value in timestamps if value), default=None)
        return Project(project_id, name, cloud, map_file, status, updated_at, feedback)

    def get(self, project_id: str) -> Project:
        manifest, record = self._read_manifest(project_id)
        return self._project(project_id, manifest, record)

    def list(self) -> list[Project]:
        projects = []
        if self.root.is_dir():
            for entry in self.root.iterdir():
                if not PROJECT_ID.fullmatch(entry.name):
                    continue
                try:
                    projects.append(self.get(entry.name))
                except (KeyError, ValueError, TypeError, OSError):
                    continue
        return [self.get('default'), *sorted(projects, key=lambda project: (project.name.casefold(), project.id))]

    def _save_manifest(self, project_id: str, path: Path, record: dict) -> Project:
        record['updated_at'] = datetime.now(UTC).isoformat()
        write_json(path, record)
        return self._project(project_id, path, record)

    def update(self, project_id: str, *, name: str | None = None, status: ProjectCompletion | None = None) -> Project:
        if name is None and status is None:
            raise ValueError('请选择要更新的项目资料')
        if name is not None:
            name = normalize_project_name(name)
        if status is not None and status not in ('in_progress', 'completed'):
            raise ValueError('无效的项目状态')
        with self._catalog_lock:
            path, record = self._read_manifest(project_id)
            project = self._project(project_id, path, record)
            if status is not None and project.pending_feedback_count:
                raise RuntimeError('请先处理未完成的修改意见')
            if (name is None or name == project.name) and (status is None or status == project.status):
                return project
            if name is not None:
                record['name'] = name
            if status is not None:
                record['status'] = status
            return self._save_manifest(project_id, path, record)

    def add_feedback(self, project_id: str, content: str) -> Project:
        content = content.strip()
        if not 1 <= len(content) <= MAX_FEEDBACK_LENGTH:
            raise ValueError(f'请输入 1 至 {MAX_FEEDBACK_LENGTH} 个字符的修改意见')
        with self._catalog_lock:
            path, record = self._read_manifest(project_id)
            project = self._project(project_id, path, record)
            item = ProjectFeedback(uuid4().hex, content, datetime.now(UTC).isoformat())
            record['feedback'] = [asdict(entry) for entry in (*project.feedback, item)]
            record['status'] = 'needs_changes'
            return self._save_manifest(project_id, path, record)

    def resolve_feedback(self, project_id: str, feedback_id: str) -> Project:
        with self._catalog_lock:
            path, record = self._read_manifest(project_id)
            project = self._project(project_id, path, record)
            feedback = list(project.feedback)
            for index, item in enumerate(feedback):
                if item.id == feedback_id:
                    break
            else:
                raise KeyError(feedback_id)
            if item.resolved_at is not None:
                return project
            feedback[index] = replace(item, resolved_at=datetime.now(UTC).isoformat())
            record['feedback'] = [asdict(entry) for entry in feedback]
            if project.pending_feedback_count == 1:
                record['status'] = 'in_progress'
            return self._save_manifest(project_id, path, record)

    def bind_default(self, pointcloud: str) -> Project:
        with self.asset_lock:
            project = self.get('default')
            if project.pointcloud is not None and project.pointcloud != pointcloud:
                raise RuntimeError('原有工作地图已经绑定点云')
            if not safe_cloud_name(pointcloud) or not complete_output(self.pointcloud_dir / pointcloud):
                raise ValueError('请选择已就绪的点云')
            if project.pointcloud is None:
                write_json(self._default_binding, {'pointcloud': pointcloud})
            return self.get('default')

    def service(self, project: Project) -> Lanelet2Service:
        with self._catalog_lock:
            service = self._services.get(project.id)
            if service is None:
                service = Lanelet2Service()
                service.load_from_file(project.map_file)
                self._services[project.id] = service
            return service

    def uses_cloud(self, name: str) -> bool:
        return any(project.pointcloud == name for project in self.list())

    def uses_ready_cloud(self, name: str) -> bool:
        return complete_output(self.pointcloud_dir / name) and self.uses_cloud(name)

    def create(self, name: str, pointcloud: str, source_project: str | None) -> Project:
        name = normalize_project_name(name)
        if not safe_cloud_name(pointcloud) or not complete_output(self.pointcloud_dir / pointcloud):
            raise ValueError('请选择已就绪的点云')
        source = self.get(source_project) if source_project else None
        if source and not source.map_file.is_file():
            raise ValueError('来源项目没有已保存的矢量地图')
        self.root.mkdir(parents=True, exist_ok=True)
        project_id = uuid4().hex
        with tempfile.TemporaryDirectory(prefix='.new-', dir=self.root) as scratch:
            staged = Path(scratch) / project_id
            staged.mkdir()
            if source:
                shutil.copyfile(source.map_file, staged / 'map.json')
                Lanelet2Service().load_from_file(staged / 'map.json')
            else:
                Lanelet2Service().save_to_file(staged / 'map.json')
            (staged / 'project.json').write_text(
                json.dumps({
                    'name': name, 'pointcloud': pointcloud, 'status': 'in_progress',
                    'updated_at': datetime.now(UTC).isoformat(),
                }, ensure_ascii=False), encoding='utf-8',
            )
            with self.asset_lock:
                if not complete_output(self.pointcloud_dir / pointcloud):
                    raise ValueError('点云已不再就绪，请刷新后重新选择')
                staged.rename(self.root / project_id)
        return self.get(project_id)


def safe_cloud_name(name: str) -> bool:
    return (isinstance(name, str) and bool(name) and not name.startswith('.') and '..' not in name
            and all(char.isalnum() or char in '_-.' for char in name))


def normalize_project_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 80:
        raise ValueError('请输入 1 至 80 个字符的项目名称')
    return name


def file_timestamp(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
    except FileNotFoundError:
        return None
