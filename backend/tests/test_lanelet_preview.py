from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.lanelet2_service import Lanelet2Service


class LaneletPreviewTest(unittest.TestCase):
    def setUp(self):
        self.service = Lanelet2Service()
        self.left = self.service.add_linestring([0, 3, 0, 10, 3, 0])
        self.right = self.service.add_linestring([10, 0, 0, 0, 0, 0])

    def test_preview_aligns_shared_boundaries_and_preserves_their_geometry(self):
        original = self.service.get_linestring(self.right)
        preview = self.service.preview_lanelet(self.left, self.right)
        self.assertEqual(preview["right_coords"], [0, 0, 0, 10, 0, 0])
        self.assertEqual(self.service.list_lanelets(), [])
        shared = self.service.add_linestring([10, -3, 0, 0, -3, 0])
        neighbour_id = self.service.add_lanelet(self.right, shared)
        neighbour = self.service.get_lanelet_geometry(neighbour_id)
        preview = self.service.preview_lanelet(self.left, self.right)
        lane_id = self.service.add_lanelet(self.left, self.right, revision=preview["revision"])
        self.assertEqual(self.service.get_lanelet_geometry(lane_id)["right_coords"], preview["right_coords"])
        self.assertEqual(self.service.get_lanelet_geometry(neighbour_id), neighbour)
        current = self.service.get_linestring(self.right)
        self.assertEqual(current["coords"], original["coords"])
        self.assertEqual(current["attributes"], original["attributes"])
        self.assertEqual(current["lanelet_ids"], sorted((neighbour_id, lane_id)))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "map.json"
            self.service.save_to_file(path)
            restored = Lanelet2Service()
            restored.load_from_file(path)
            self.assertEqual(restored.get_lanelet_geometry(lane_id), self.service.get_lanelet_geometry(lane_id))

    def test_swap_left_right_changes_preview_travel_orientation(self):
        preview = self.service.preview_lanelet(self.right, self.left)
        self.assertEqual(preview["left_coords"], [10, 0, 0, 0, 0, 0])
        self.assertEqual(preview["right_coords"], [10, 3, 0, 0, 3, 0])

    def test_invalid_duplicate_and_stale_preview_never_create_a_lanelet(self):
        stop = self.service.add_linestring([0, 2, 0, 10, 2, 0], {"type": "stop_line"})
        crossing = self.service.add_linestring([0, 0, 0, 10, 5, 0])
        for line in (stop, crossing, self.left):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.service.preview_lanelet(self.left, line)
        preview = self.service.preview_lanelet(self.left, self.right)
        self.service.add_linestring([0, -3, 0, 10, -3, 0])
        with self.assertRaisesRegex(RuntimeError, "重新预览"):
            self.service.add_lanelet(self.left, self.right, revision=preview["revision"])
        self.assertEqual(self.service.list_lanelets(), [])
        preview = self.service.preview_lanelet(self.left, self.right)
        self.service.add_lanelet(self.left, self.right, revision=preview["revision"])
        with self.assertRaisesRegex(ValueError, "已组成"):
            self.service.preview_lanelet(self.right, self.left)
