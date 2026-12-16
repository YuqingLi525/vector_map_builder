"""Conversion contract exercised with a real PotreeConverter 2.1.3."""

import asyncio
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main
from test_pcd2las import FIXTURES, binary_pcd


@unittest.skipUnless(os.environ.get("LANELET_TEST_POTREE"), "需要独立的 PotreeConverter 2.1.3")
class ConversionPipelineTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        self.raw = root / "raw"
        self.clouds = root / "pointclouds"
        self.raw.mkdir()
        self.clouds.mkdir()
        self.enterContext(patch.object(main.settings, "raw_dir", self.raw))
        self.enterContext(patch.object(main.settings, "pointcloud_dir", self.clouds))
        self.enterContext(patch.object(main.settings, "potreeconverter_path", os.environ["LANELET_TEST_POTREE"]))
        self.enterContext(patch.object(main, "_tasks", {}))
        self.name = "sample"
        self.source = self.raw / "sample.pcd"
        self.destination = self.clouds / self.name
        self.payload = binary_pcd(*FIXTURES["xyzilrgba"])
        self.source.write_bytes(self.payload)

    async def finish(self, task_id):
        async with asyncio.timeout(20):
            while main._tasks[task_id]["status"] not in {"done", "error"}:
                await asyncio.sleep(0.05)
        return main._tasks[task_id]

    async def run_conversion(self, task_id):
        main._tasks[task_id] = {"name": self.name}
        await main._run_convert_pipeline(task_id, self.name, ".pcd")
        return main._tasks[task_id]

    def actual_nodes(self):
        metadata = json.loads((self.destination / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["points"], 2)
        hierarchy = (self.destination / "hierarchy.bin").read_bytes()
        octree = (self.destination / "octree.bin").read_bytes()
        offsets = {}
        stride = 0
        for attribute in metadata["attributes"]:
            offsets[attribute["name"]] = stride
            stride += attribute["size"]
        self.assertIn(metadata["encoding"], {"DEFAULT", "UNCOMPRESSED"})
        self.assertTrue({"source_intensity", "source_label", "source_alpha", "rgb"} <= offsets.keys())
        records = []
        for node_type, _mask, count, offset, size in struct.iter_unpack("<BBIQQ", hierarchy):
            if node_type == 2 or not count:
                continue
            self.assertEqual(size, count * stride)
            for start in range(offset, offset + size, stride):
                intensity = struct.unpack_from("<f", octree, start + offsets["source_intensity"])[0]
                label = struct.unpack_from("<H", octree, start + offsets["source_label"])[0]
                alpha = octree[start + offsets["source_alpha"]]
                rgb = struct.unpack_from("<3H", octree, start + offsets["rgb"])
                records.append((intensity, label, alpha, rgb))
        return sorted(records)

    async def test_actual_octree_preserves_pcd_dimensions_and_same_source_can_skip(self):
        first = await self.run_conversion("first")
        self.assertEqual(first["status"], "done", first["message"])
        self.assertEqual(self.actual_nodes(), [
            (2.25, 7, 128, (13107, 21074, 29041)),
            (71.625, 1024, 64, (257, 62194, 46003)),
        ])
        entry = main.list_pointclouds()["items"][0]
        self.assertEqual(entry["attributes"]["intensity"], {"name": "source_intensity", "range": [2.25, 71.625]})
        self.assertEqual(entry["attributes"]["label"]["name"], "source_label")
        self.assertEqual(entry["attributes"]["alpha"]["scale"], 255)
        second = await self.run_conversion("second")
        self.assertEqual(second["stage"], "skipped", second["message"])
        # Replacing the file under the same name must not return stale data.
        self.source.write_bytes(self.payload[:-10] + struct.pack("<fHI", 82.5, 32, 0x2001F2B3))
        third = await self.run_conversion("third")
        self.assertEqual(third["stage"], "finished", third["message"])
        self.assertEqual(self.actual_nodes()[-1], (82.5, 32, 32, (257, 62194, 46003)))

    async def test_failed_manual_conversion_keeps_previous_downloadable_result(self):
        first = await self.run_conversion("first")
        self.assertEqual(first["status"], "done", first["message"])
        chunks = [self.destination / name for name in ("metadata.json", "hierarchy.bin", "octree.bin")]
        old_result = [path.read_bytes() for path in chunks]
        self.source.write_bytes(self.payload[:-1])
        triggered = await main.convert_pointcloud(self.name)
        self.assertTrue((self.destination / "metadata.json").is_file())
        failed = await self.finish(triggered["task_id"])
        self.assertEqual(failed["status"], "error", failed["message"])
        self.assertEqual([path.read_bytes() for path in chunks], old_result)

    async def test_rgb_only_pcd_does_not_report_las_placeholders(self):
        self.source.write_bytes(binary_pcd(*FIXTURES["xyzrgb"]))
        first = await self.run_conversion("first")
        self.assertEqual(first["status"], "done", first["message"])
        self.assertEqual(main.list_pointclouds()["items"][0]["attributes"], {"color": {"name": "rgb"}})


class LegacyPointcloudDisplayTest(unittest.TestCase):
    def test_rgb_only_metadata_remains_visible_without_new_capabilities(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / "legacy"
            old.mkdir()
            (old / "metadata.json").write_text(json.dumps({
                "version": "2.0", "points": 1,
                "attributes": [{"name": "position"}, {"name": "rgb"}],
            }), encoding="utf-8")
            (old / "hierarchy.bin").write_bytes(b"x" * 22)
            (old / "octree.bin").write_bytes(b"x" * 18)
            with patch.object(main.settings, "pointcloud_dir", root):
                self.assertEqual(main.list_pointclouds()["items"], [{
                    "name": "legacy", "url": "/pointclouds/legacy/metadata.json",
                    "attributes": {"color": {"name": "rgb"}},
                }])
