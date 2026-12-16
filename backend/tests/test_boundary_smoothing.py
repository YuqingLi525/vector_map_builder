import math
import unittest

from lanelet2.core import LineString3d, Point3d, getId

from app.lanelet2_service import Lanelet2Service


class BoundarySmoothingTest(unittest.TestCase):
    def setUp(self):
        self.service = Lanelet2Service()
        self.boundary = self.service.add_linestring([
            0, 0, 2, 2, 0.8, 2.1, 4, -0.5, 2.4, 6, 0.6, 2.5, 8, 0, 3,
        ], {"type": "road_border"})
        self.upper = self.service.add_linestring([0, 3, 2, 8, 3, 3])
        self.lower = self.service.add_linestring([0, -3, 2, 8, -3, 3])
        self.lanes = [self.service.add_lanelet(self.upper, self.boundary),
                      self.service.add_lanelet(self.boundary, self.lower)]

    def test_preview_commit_conflict_undo_with_stable_shared_ids(self):
        service = self.service
        line = service.map.lineStringLayer[self.boundary]
        ids = [point.id for point in line]
        shared_control_point = line[2]
        other_line = LineString3d(getId(), [shared_control_point, Point3d(getId(), 4, -2, 2)], {"type": "virtual"})
        service.map.add(other_line)
        original = service.get_linestring(self.boundary)["coords"]
        preview = service.preview_boundary_smoothing(self.boundary, strength=0.7, max_offset=1)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], original)
        candidate = preview["candidate"]
        self.assertNotEqual(candidate, original)
        self.assertEqual(candidate[:3], original[:3])
        self.assertEqual(candidate[-3:], original[-3:])
        self.assertEqual(candidate[6:9], original[6:9])
        self.assertEqual(candidate[2::3], original[2::3])
        self.assertLessEqual(preview["max_displacement"], 1)

        result = service.commit_boundary_smoothing(self.boundary, preview["revision"], 0.7, 1)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], candidate)
        self.assertEqual([point.id for point in service.map.lineStringLayer[self.boundary]], ids)
        self.assertEqual(service.get_lanelet(self.lanes[0])["right_id"], self.boundary)
        self.assertEqual(service.get_lanelet(self.lanes[1])["left_id"], self.boundary)
        with self.assertRaisesRegex(RuntimeError, "重新预览"):
            service.commit_boundary_smoothing(self.boundary, preview["revision"], 0.7, 1)
        undone = service.restore_boundary_geometry(self.boundary, result["revision"], original, 1)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], original)
        service.restore_boundary_geometry(self.boundary, undone["revision"], candidate, 1)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], candidate)

    def test_offset_short_and_new_crossing_are_rejected(self):
        service = self.service
        with self.assertRaisesRegex(ValueError, "偏移"):
            service.preview_boundary_smoothing(self.boundary, strength=1, max_offset=0.001)
        with self.assertRaisesRegex(ValueError, "顶点"):
            service.preview_boundary_smoothing(self.upper, strength=1, max_offset=1)
        original = service.get_linestring(self.boundary)["coords"]
        candidate = original.copy()
        candidate[4] = 3.1
        self.assertTrue(math.isfinite(candidate[4]))
        with self.assertRaisesRegex(ValueError, "交叉"):
            service.restore_boundary_geometry(self.boundary, service.geometry_revision, candidate, 5)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], original)

    def test_rejects_narrowing_before_it_crosses_the_other_boundary(self):
        service = self.service
        original = service.get_linestring(self.boundary)["coords"]
        candidate = original.copy()
        candidate[4] = 2.75
        with self.assertRaisesRegex(ValueError, "宽度"):
            service.restore_boundary_geometry(self.boundary, service.geometry_revision, candidate, 4)
        self.assertEqual(service.get_linestring(self.boundary)["coords"], original)
