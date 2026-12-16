import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from lanelet2.core import Area, Lanelet, LineString3d, Point3d, getId
from lanelet2.io import load, write

from app.hd_features import SpeedLimit
from app.lanelet2_export import build_lanelet2
from app.lanelet2_service import Lanelet2Service
from app.map_export import prepare_export


class VertexCenterlineTest(unittest.TestCase):
    def setUp(self):
        self.service = service = Lanelet2Service(31.2, 121.4, 5)
        self.boundary = service.add_linestring(
            [0, 0, 2, 3, 0.4, 2.5, 7, 0.2, 3, 10, 0, 4], {"type": "line_thin"}
        )
        self.upper = service.add_linestring([0, 3, 2, 10, 3, 4])
        self.lower = service.add_linestring([0, -3, 3, 4, -3, 4, 10, -3, 5])
        self.lanes = [service.add_lanelet(self.upper, self.boundary),
                      service.add_lanelet(self.boundary, self.lower)]
        self.point = service.map.lineStringLayer[self.boundary][1]
        self.shared = LineString3d(getId(), [self.point, Point3d(getId(), 3, -1, 2.5)], {"type": "virtual"})
        service.map.add(self.shared)
        self.independent = service.add_linestring([3, 0.4, 2.5, 2.5, 0.4, 2.5], {"type": "virtual"})

    def test_move_shared_point_and_reject_stale_or_invalid_geometry(self):
        service = self.service
        initial = service.get_linestring(self.boundary)
        self.assertEqual(initial["point_ids"][1], self.point.id)
        self.assertEqual(service.get_lanelet(self.lanes[0])["right_point_ids"][1], self.point.id)
        result = service.move_boundary_vertex(self.boundary, self.point.id, initial["revision"], (3, 0.3, 3.1))
        self.assertEqual(result["line_ids"], sorted([self.boundary, self.shared.id]))
        self.assertEqual({lane["id"] for lane in result["lanes"]}, set(self.lanes))
        self.assertEqual(service.get_linestring(self.shared.id)["coords"][:3], [3, 0.3, 3.1])
        self.assertEqual(service.get_linestring(self.independent)["coords"][:3], [3, 0.4, 2.5])
        with self.assertRaisesRegex(RuntimeError, "版本"):
            service.move_boundary_vertex(self.boundary, self.point.id, initial["revision"], (3, 0.3, 3.2))
        for target in [(3, 3.5, 3.1), (0, 0, 2)]:
            with self.assertRaises(ValueError):
                service.move_boundary_vertex(self.boundary, self.point.id, result["revision"], target)
        self.assertEqual(service.geometry_revision, result["revision"])
        service.move_boundary_vertex(self.boundary, self.point.id, result["revision"], tuple(result["original"]))
        self.assertEqual(service.get_linestring(self.boundary)["coords"], initial["coords"])

    def test_generate_preserves_custom_centerline_and_refreshes_generated_geometry(self):
        service = self.service
        native = service.map.laneletLayer[self.lanes[1]]
        manual = LineString3d(getId(), [Point3d(getId(), 0, -1, 3), Point3d(getId(), 10, -1, 4)])
        native.centerline = manual
        service.map.add(manual)
        report = service.generate_centerlines(service.geometry_revision)
        self.assertEqual(report["generated"], 1)
        self.assertEqual(report["skipped"], 1)
        first = service.get_lanelet(self.lanes[0])["centerline"]
        report = service.generate_centerlines(service.geometry_revision, self.lanes[0])
        self.assertEqual(report["updated"], 1)
        result = service.move_boundary_vertex(self.boundary, self.point.id, service.geometry_revision, (3, 0.3, 3.1))
        changed = service.get_lanelet(self.lanes[0])["centerline"]
        self.assertEqual(changed["id"], first["id"])
        self.assertNotEqual(changed["coords"], first["coords"])
        self.assertEqual(service.get_lanelet(native.id)["centerline"]["id"], manual.id)
        service.move_boundary_vertex(self.boundary, self.point.id, result["revision"], tuple(result["original"]))
        self.assertEqual(service.get_lanelet(self.lanes[0])["centerline"]["coords"], first["coords"])

    def test_native_association_round_trip_and_backward_speed_splits(self):
        service = self.service
        service.update_lanelet(self.lanes[0], attrs={"type": "lanelet", "subtype": "road", "direction": "backward"})
        service.generate_centerlines(service.geometry_revision, self.lanes[0])
        service.put_hd_feature(SpeedLimit(**{
            "kind": "speed_limit", "scope": "lanelet", "target_id": self.lanes[0], "value": 30,
            "unit": "km/h", "start": 2, "end": 7, "direction": "backward",
        }))
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "map.json"
            service.save_to_file(file)
            reopened = Lanelet2Service()
            reopened.load_from_file(file)
            self.assertEqual(reopened.get_lanelet(self.lanes[0])["centerline"],
                             service.get_lanelet(self.lanes[0])["centerline"])
            native, _, _ = build_lanelet2(reopened.export_snapshot())
            osm = file.with_suffix(".osm")
            write(str(osm), native, reopened.projector)
            relations = ElementTree.parse(osm).findall(".//relation")
            self.assertEqual(sum(member.get("role") == "centerline"
                                 for relation in relations for member in relation.findall("member")), 3)
            exported = load(str(osm), reopened.projector)
            centers = [list(lane.centerline) for lane in exported.laneletLayer
                       if dict(lane.attributes).get("lanelet_editor_source_id") == str(self.lanes[0])]
            self.assertEqual(len(centers), 3)
            self.assertTrue(all(points[0].x > points[-1].x and points[0].z > points[-1].z for points in centers))
            centers.sort(key=lambda points: points[0].x, reverse=True)
            self.assertAlmostEqual(centers[0][0].x, 10, places=5)
            self.assertAlmostEqual(centers[-1][-1].x, 0, places=5)
            self.assertEqual([centers[0][-1].id, centers[1][-1].id], [centers[1][0].id, centers[2][0].id])

    def test_inverted_bound_points_and_invalid_batch_entry(self):
        service = self.service
        left = service.map.lineStringLayer[self.upper].invert()
        right = service.map.lineStringLayer[self.boundary].invert()
        inverted = Lanelet(getId(), right, left)
        service.map.add(inverted)
        invalid = Lanelet(getId(), right, right)
        service.map.add(invalid)
        detail = service.get_lanelet(inverted.id)
        self.assertEqual(detail["left_point_ids"], [point.id for point in right])
        result = service.generate_centerlines(service.geometry_revision)
        self.assertEqual(result["generated"], 3)
        self.assertEqual([failure["id"] for failure in result["errors"]], [invalid.id])
        self.assertGreater(service.get_lanelet(inverted.id)["centerline"]["coords"][0],
                           service.get_lanelet(inverted.id)["centerline"]["coords"][-3])

    def test_smoothing_refresh_and_failed_move_restore_centerline_and_revision(self):
        service = self.service
        lane = self.lanes[1]
        service.update_lanelet(lane, attrs={"subtype": "road", "successor": str(self.lanes[0])})
        service.generate_centerlines(service.geometry_revision, lane)
        original = service.get_linestring(self.boundary)
        center = service.get_lanelet(lane)["centerline"]
        with patch.object(service, "_copy_map", side_effect=RuntimeError("copy failed")):
            with self.assertRaisesRegex(RuntimeError, "copy failed"):
                service.move_boundary_vertex(self.boundary, self.point.id, original["revision"], (3, 0.3, 2.6))
        self.assertEqual(service.get_linestring(self.boundary), original)
        self.assertEqual(service.get_lanelet(lane)["centerline"], center)
        applied = service.commit_boundary_smoothing(self.boundary, original["revision"], 0.5, 1.0)
        self.assertNotEqual(service.get_lanelet(lane)["centerline"]["coords"], center["coords"])
        self.assertEqual(service.get_lanelet_relations(lane)["successor"], [self.lanes[0]])
        service.restore_boundary_geometry(self.boundary, applied["revision"], original["coords"], 1.0)
        self.assertEqual(service.get_lanelet(lane)["centerline"]["coords"], center["coords"])

    def test_imported_explicit_centerline_survives_native_passthrough(self):
        service = self.service
        lane = service.map.laneletLayer[self.lanes[0]]
        points = [Point3d(getId(), 0, 1.4, 2), Point3d(getId(), 10, 1.4, 4)]
        center = LineString3d(getId(), points)
        lane.centerline = center
        service.map.add(center)
        # Include a native area to exercise the preservation path.
        ring = [Point3d(getId(), *coords) for coords in [(0, 12, 1), (2, 12, 1), (2, 14, 1), (0, 14, 1)]]
        service.map.add(Area(getId(), [LineString3d(getId(), [*ring, ring[0]])], [], {"subtype": "parking"}))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "source.osm"
            service.export_osm(source)
            imported = Lanelet2Service(31.2, 121.4, 5)
            imported.import_osm(source)
            saved = folder / "saved.json"
            imported.save_to_file(saved)
            restored = Lanelet2Service()
            restored.load_from_file(saved)
            self.assertEqual(restored.get_lanelet(lane.id)["centerline"]["source"], "existing")
            report = restored.generate_centerlines(restored.geometry_revision, lane.id)
            self.assertEqual(report["skipped"], 1)
            export = prepare_export(restored.export_snapshot(), "lanelet2")
            self.assertFalse(export.report["blocked"])
            osm = folder / "export.osm"
            osm.write_text(export.payload)
            actual = load(str(osm), restored.projector).laneletLayer[lane.id].centerline
            self.assertEqual(actual.id, center.id)
            self.assertEqual([point.id for point in actual], [point.id for point in points])
            self.assertAlmostEqual(actual[0].z, 2)
            self.assertAlmostEqual(actual[-1].z, 4)
