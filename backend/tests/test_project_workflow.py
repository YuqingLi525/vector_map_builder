from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from app.projects import ProjectCatalog


class ProjectWorkflowTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.projects = root / "projects"
        self.clouds = root / "clouds"
        self.default_map = root / "map.json"
        self.catalog = ProjectCatalog(self.projects, self.default_map, self.clouds)

    def test_existing_projects_keep_bindings_and_map_files_when_renamed(self):
        project_id = "a" * 32
        named = self.projects / project_id
        named.mkdir(parents=True)
        manifest = named / "project.json"
        manifest.write_text(json.dumps({"name": "Old name", "pointcloud": "cloud-A", "custom": "keep"}))
        binding = self.projects / "default-pointcloud.json"
        binding.write_text('{"pointcloud": "cloud-B"}')
        maps = {project_id: named / "map.json", "default": self.default_map}
        original_binding = binding.read_bytes()
        for path in maps.values():
            path.write_bytes(b"existing map geometry")
        os.utime(maps[project_id], (1_900_000_000, 1_900_000_000))

        for current_id, cloud in [(project_id, "cloud-A"), ("default", "cloud-B")]:
            with self.subTest(project=current_id):
                before = self.catalog.get(current_id)
                self.assertEqual(before.summary(self.clouds).get("status"), "in_progress")
                self.assertEqual(before.summary(self.clouds)["pending_feedback_count"], 0)
                if current_id == project_id:
                    self.assertEqual(before.updated_at, "2030-03-17T17:46:40+00:00")
                self.catalog.update(current_id, name=" New name ")
                restarted = ProjectCatalog(self.projects, self.default_map, self.clouds)
                after = restarted.get(current_id)
                self.assertEqual((after.id, after.name, after.pointcloud), (current_id, "New name", cloud))
                self.assertEqual(after.map_file, maps[current_id])
                self.assertEqual(after.map_file.read_bytes(), b"existing map geometry")
        self.assertEqual(binding.read_bytes(), original_binding)
        self.assertEqual(json.loads(manifest.read_text())["custom"], "keep")

    def test_pending_feedback_reopens_and_requires_manual_completion(self):
        self.assertEqual(self.catalog.get("default").summary(self.clouds).get("status"), "in_progress")
        self.catalog.update("default", status="completed")
        with self.assertRaises(ValueError):
            self.catalog.add_feedback("default", "  ")
        first = self.catalog.add_feedback("default", "检查左侧车道")
        second = self.catalog.add_feedback("default", "修改路口连接")
        first_id, second_id = (item.id for item in second.feedback)
        self.assertEqual(first.status, "needs_changes")
        self.assertEqual(second.summary(self.clouds)["pending_feedback_count"], 2)
        with self.assertRaises(RuntimeError):
            self.catalog.update("default", status="completed")
        self.assertEqual(self.catalog.resolve_feedback("default", first_id).status, "needs_changes")
        resolved = self.catalog.resolve_feedback("default", second_id)
        self.assertEqual(resolved.status, "in_progress")
        self.assertEqual(resolved.summary(self.clouds)["pending_feedback_count"], 0)
        completed = self.catalog.update("default", status="completed")
        self.assertEqual(self.catalog.resolve_feedback("default", second_id), completed)
        restarted = ProjectCatalog(self.projects, self.default_map, self.clouds)
        final = restarted.get("default")
        self.assertEqual(final.status, "completed")
        self.assertEqual(final.feedback, completed.feedback)

    def test_concurrent_completion_and_feedback_leave_the_project_pending(self):
        self.assertEqual(self.catalog.get("default").summary(self.clouds).get("status"), "in_progress")
        ready = Barrier(2)

        def complete():
            ready.wait(timeout=5)
            try:
                self.catalog.update("default", status="completed")
            except RuntimeError:
                pass

        def request_changes():
            ready.wait(timeout=5)
            self.catalog.add_feedback("default", "调整停止线")

        with ThreadPoolExecutor(max_workers=2) as workers:
            work = [workers.submit(action) for action in (complete, request_changes)]
            for operation in work:
                operation.result(timeout=10)
        project = self.catalog.get("default")
        self.assertEqual(project.status, "needs_changes")
        self.assertEqual(len(project.feedback), 1)
