"""Characterize the target Lanelet2 bindings and pre-change JSON / OSM."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from lanelet2.core import Area, LaneletMap, LineString3d, Point3d, TrafficLight, getId
from lanelet2.io import Origin, load, write
from lanelet2.projection import UtmProjector

from app.lanelet2_service import Lanelet2Service


class LaneletBindingBaselineTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.projector = UtmProjector(Origin(23.0, 114.0))

    def test_delete_standalone_boundary_preserves_a_linked_lane(self):
        service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        a = service.add_linestring([0, 0, 0, 0, 5, 0])
        b = service.add_linestring([3.5, 0, 0, 3.5, 5, 0])
        detached = service.add_linestring([5, 0, 0, 5, 5, 0])
        lane = service.add_lanelet(a, b)
        with self.assertRaisesRegex(ValueError, "引用"):
            service.delete_linestring(a)
        self.assertTrue(service.delete_linestring(detached))
        self.assertIsNone(service.get_linestring(detached))
        self.assertEqual(service.get_lanelet(lane)["left_id"], a)

    def test_native_area_preserves_marking_attributes_and_elevation(self):
        geometry = [(0, 0, 5.4), (0, 3.2, 5.6), (1.5, 3.2, 5.6), (1.5, 0, 5.4)]
        points = [Point3d(getId(), *corner) for corner in geometry]
        edge = LineString3d(getId(), [*points, points[0]])
        marking_id = getId()
        area = Area(marking_id, [edge], [], {
            "subtype": "directional_marking", "directional_arrow": "straight_right",
            "heading_deg": "0.0",
        })
        lane_map = LaneletMap()
        lane_map.add(area)
        path = self.scratch / "marking.osm"
        write(str(path), lane_map, self.projector)
        loaded = load(str(path), self.projector)
        actual = loaded.areaLayer[marking_id]
        self.assertEqual(actual.attributes["subtype"], "directional_marking")
        self.assertEqual(actual.attributes["directional_arrow"], "straight_right")
        self.assertEqual(actual.attributes["heading_deg"], "0.0")
        ring = list(actual.outerBound[0])
        self.assertEqual(ring[0].id, ring[-1].id)
        np.testing.assert_allclose([(p.x, p.y, p.z) for p in ring[:-1]], geometry, atol=0.025)

    def test_legacy_json_and_osm_have_the_same_road_boundaries(self):
        # This is the format produced by the editor before adding marking Areas.
        service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        left_id = service.add_linestring([0, 0, 6, 0, 10, 6.5], {"subtype": "solid"})
        right_id = service.add_linestring([3.5, 0, 6, 3.5, 10, 6.5])
        lane_id = service.add_lanelet(left_id, right_id)
        json_path = self.scratch / "legacy.json"
        osm_path = self.scratch / "legacy.osm"
        service.save_to_file(json_path)
        service.export_osm(osm_path)
        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertNotIn("directional_markings", data)
        self.assertEqual(len(data["linestrings"]), 2)
        self.assertEqual(data["lanelets"][0]["left_id"], left_id)
        self.assertEqual(data["lanelets"][0]["right_id"], right_id)
        loaded = load(str(osm_path), self.projector)
        self.assertEqual(len(loaded.areaLayer), 0)
        lane = loaded.laneletLayer[lane_id]
        self.assertEqual(lane.leftBound.id, left_id)
        self.assertEqual(lane.rightBound.id, right_id)
        np.testing.assert_allclose(
            [(p.x, p.y, p.z) for p in lane.rightBound],
            [(3.5, 0, 6), (3.5, 10, 6.5)], atol=0.025,
        )

    def test_editor_json_roundtrip_preserves_native_ids_and_shared_endpoints(self):
        service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        point = Point3d(getId(), 0, 6, 1.25, {"anchor": "yes"})
        point_right = Point3d(getId(), 3, 6, 1.25)
        first_left = LineString3d(getId(), [Point3d(getId(), 0, 1, 1.25), point])
        first_right = LineString3d(getId(), [Point3d(getId(), 3, 1, 1.25), point_right])
        second_left = LineString3d(getId(), [point, Point3d(getId(), 0, 12, 1.25)])
        second_right = LineString3d(getId(), [point_right, Point3d(getId(), 3, 12, 1.25)])
        for boundary in (first_left, first_right, second_left, second_right):
            service.map.add(boundary)
        first = service.add_lanelet(first_left.id, first_right.id)
        second = service.add_lanelet(second_left.id, second_right.id)
        service.set_lanelet_relations(first, [], [second])
        service.set_lanelet_relations(second, [first], [])
        path = self.scratch / "related.json"
        service.save_to_file(path)
        restored = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        restored.load_from_file(path)
        self.assertEqual(restored.get_lanelet(first)["left_id"], first_left.id)
        self.assertEqual(restored.get_lanelet_relations(first)["successor"], [second])
        self.assertEqual(restored.get_lanelet_relations(second)["predecessor"], [first])
        self.assertEqual(restored.map.laneletLayer[first].leftBound[-1].id, point.id)
        self.assertEqual(restored.map.laneletLayer[second].leftBound[0].id, point.id)
        self.assertEqual(restored.map.pointLayer[point.id].attributes["anchor"], "yes")

    def test_imported_native_signal_and_stop_line_survive_json_reload(self):
        service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        left = service.add_linestring([0, 0, 2, 0, 15, 2])
        right = service.add_linestring([3.5, 0, 2, 3.5, 15, 2])
        lane = service.add_lanelet(left, right)
        bar = service.add_linestring([0, 13, 2, 3.5, 13, 2])
        lamp = service.add_linestring([3.5, 13, 4, 3.5, 13.3, 4], {"type": "traffic_light"})
        rule = TrafficLight(getId(), {}, [service.map.lineStringLayer[lamp]], service.map.lineStringLayer[bar])
        service.map.laneletLayer[lane].addRegulatoryElement(rule)
        service.map.add(rule)
        osm_path = self.scratch / "native.osm"
        service.export_osm(osm_path)

        legacy = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        legacy.import_osm(osm_path)
        path = self.scratch / "native.json"
        legacy.save_to_file(path)
        restored = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        restored.load_from_file(path)
        [signal] = restored.map.laneletLayer[lane].trafficLights()
        self.assertEqual(signal.id, rule.id)
        self.assertEqual(signal.stopLine.id, bar)
        self.assertEqual(restored.get_linestring(left)["coords"], legacy.get_linestring(left)["coords"])
