import tempfile
import unittest
from pathlib import Path

from lanelet2.core import LineString3d, Point3d, Polygon3d, TrafficLight, getId
from lanelet2.io import load, write

from app.lanelet2_service import Lanelet2Service
from app.primitive_commands import apply_primitive_command


class PrimitiveCommandTest(unittest.TestCase):
    def setUp(self):
        self.editor = Lanelet2Service(31.2, 121.4)

    def point(self, x, y, z=0):
        point = Point3d(getId(), x, y, z)
        self.editor.map.add(point)
        return point

    def line(self, points, attrs=None):
        line = LineString3d(getId(), points, attrs or {})
        self.editor.map.add(line)
        return line

    def apply(self, command, *selection, **options):
        return apply_primitive_command(
            self.editor, command, [{"kind": kind, "id": item.id} for kind, item in selection], options
        )

    def test_lane_change_updates_both_native_bounds(self):
        left = self.line([self.point(0, 3), self.point(5, 3)], {"subtype": "solid"})
        right = self.line([self.point(0, 0), self.point(5, 0)])
        lane_id = self.editor.add_lanelet(left.id, right.id)

        self.apply("enable_lane_change", ("line", left), ("line", right))

        lane = self.editor.map.laneletLayer[lane_id]
        self.assertEqual(dict(lane.leftBound.attributes), {"subtype": "solid", "lane_change": "yes"})
        self.assertEqual(dict(lane.rightBound.attributes), {"lane_change": "yes"})

    def test_line_and_polygon_conversion_preserves_ids(self):
        a, b, c = self.point(0, 0), self.point(0, 2), self.point(2, 0)
        source = self.line([a, b, c, a], {"name": "Triangle"})

        polygon_id = self.apply("line_to_polygon", ("line", source))["target"]["id"]
        polygon = self.editor.map.polygonLayer[polygon_id]
        self.assertFalse(self.editor.map.lineStringLayer.exists(source.id))
        self.assertEqual([p.id for p in polygon], [a.id, b.id, c.id])
        self.assertEqual(dict(polygon.attributes)["name"], "Triangle")

        line_id = self.apply("polygon_to_line", ("polygon", polygon))["target"]["id"]
        self.assertEqual([source.id, polygon_id, line_id], [source.id] * 3)
        self.assertFalse(self.editor.map.polygonLayer.exists(polygon_id))
        self.assertEqual([p.id for p in self.editor.map.lineStringLayer[line_id]], [a.id, b.id, c.id, a.id])

    def test_conversion_cannot_remove_a_lanelet_or_area_boundary(self):
        a, b, c, d = self.point(0, 0), self.point(0, 5), self.point(3, 0), self.point(3, 5)
        left = self.line([a, b])
        right = self.line([c, d])
        self.editor.add_lanelet(left.id, right.id)
        area_bound = self.line([a, b, d, c, a])
        self.apply("create_area", ("line", area_bound))

        for source in (left, area_bound):
            with self.assertRaisesRegex(ValueError, "引用"):
                self.apply("line_to_polygon", ("line", source))
            self.assertTrue(self.editor.map.lineStringLayer.exists(source.id))

    def test_polygon_to_line_removes_the_osm_area_tag(self):
        a, b, c = self.point(0, 0), self.point(0, 2), self.point(2, 0)
        polygon = Polygon3d(getId(), [a, b, c], {"area": "true", "name": "Triangle"})
        self.editor.map.add(polygon)

        self.apply("polygon_to_line", ("polygon", polygon))

        with tempfile.TemporaryDirectory() as scratch:
            path = str(Path(scratch) / "map.osm")
            write(path, self.editor.map, self.editor.projector)
            reopened = load(path, self.editor.projector)
        self.assertTrue(reopened.lineStringLayer.exists(polygon.id))
        self.assertFalse(reopened.polygonLayer.exists(polygon.id))
        self.assertEqual(dict(reopened.lineStringLayer[polygon.id].attributes)["name"], "Triangle")

    def test_line_conversion_keeps_a_native_regulatory_reference(self):
        a, b, c = self.point(0, 0), self.point(0, 2), self.point(2, 0)
        line = self.line([a, b, c])
        rule = TrafficLight(getId(), {}, [line])
        self.editor.map.add(rule)

        with self.assertRaisesRegex(ValueError, "引用"):
            self.apply("line_to_polygon", ("line", line))

        self.assertTrue(self.editor.map.lineStringLayer.exists(line.id))
        self.assertTrue(self.editor.map.regulatoryElementLayer.exists(rule.id))

    def test_join_lines_uses_order_and_orients_including_closing_seam(self):
        a, b, c, d = self.point(0, 0), self.point(10, 0), self.point(10, 2), self.point(0, 2)
        e, f, g, h = self.point(11, 0), self.point(11, 2), self.point(10, 3), self.point(0, 3)
        lines = [self.line([b, a]), self.line([f, e]), self.line([g, h]), self.line([a, d])]

        result = self.apply("polygon_from_lines", *(("line", line) for line in lines))

        polygon = self.editor.map.polygonLayer[result["target"]["id"]]
        self.assertEqual([point.id for point in polygon], [a.id, b.id, e.id, f.id, g.id, h.id, d.id])
        self.assertTrue(all(self.editor.map.lineStringLayer.exists(line.id) for line in lines))

    def test_join_lines_rejects_intersecting_ring(self):
        a, b, c, d = self.point(0, 0), self.point(4, 3), self.point(0, 4), self.point(3, 0)
        first, second = self.line([a, b]), self.line([c, d])

        with self.assertRaises(ValueError):
            self.apply("polygon_from_lines", ("line", first), ("line", second))
        self.assertEqual(len(self.editor.map.polygonLayer), 0)

    def test_area_keeps_connected_boundaries(self):
        a, b, c, d = self.point(0, 0), self.point(0, 4), self.point(5, 4), self.point(5, 0)
        first, second = self.line([a, b, c]), self.line([a, d, c])

        result = self.apply("create_area", ("line", first), ("line", second))

        area = self.editor.map.areaLayer[result["target"]["id"]]
        self.assertEqual([bound.id for bound in area.outerBound], [first.id, second.id])
        self.assertEqual([[p.id for p in bound] for bound in area.outerBound], [[a.id, b.id, c.id], [c.id, d.id, a.id]])

    def test_area_closes_a_single_open_outline_with_existing_endpoints(self):
        a, b, c = self.point(0, 0), self.point(0, 4), self.point(5, 0)
        boundary = self.line([a, b, c])

        result = self.apply("create_area", ("line", boundary))

        area = self.editor.map.areaLayer[result["target"]["id"]]
        self.assertEqual(area.outerBound[0].id, boundary.id)
        self.assertEqual([p.id for p in area.outerBound[1]], [c.id, a.id])
        self.assertEqual([p.id for p in self.editor.map.lineStringLayer[boundary.id]], [a.id, b.id, c.id])

    def test_area_rejects_disconnected_boundaries(self):
        first = self.line([self.point(0, 0), self.point(0, 4)])
        second = self.line([self.point(4, 4), self.point(4, 0)])

        with self.assertRaises(ValueError):
            self.apply("create_area", ("line", first), ("line", second))
        self.assertEqual(len(self.editor.map.areaLayer), 0)

    def test_area_with_coincident_endpoints_round_trips_as_native_osm(self):
        a, b, c, d = self.point(0, 0), self.point(0, 4), self.point(5, 4), self.point(5, 0)
        coincident_a = self.point(0, 0)
        first, second = self.line([a, b, c]), self.line([c, d, coincident_a])

        result = self.apply("create_area", ("line", first), ("line", second))

        with tempfile.TemporaryDirectory() as scratch:
            path = str(Path(scratch) / "map.osm")
            write(path, self.editor.map, self.editor.projector)
            reopened = load(path, self.editor.projector)
        area = reopened.areaLayer[result["target"]["id"]]
        self.assertEqual([point.id for point in area.outerBoundPolygon()], [a.id, b.id, c.id, d.id, a.id])
        self.assertTrue(reopened.lineStringLayer.exists(first.id))
        self.assertEqual([point.id for point in reopened.lineStringLayer[second.id]], [c.id, d.id, coincident_a.id])

    def test_point_distance_moves_following_points_and_refreshes_centerline(self):
        a, b, c = self.point(-1, 0), self.point(1, 0), self.point(6, 0)
        right = self.line([b, c])
        left = self.line([self.point(0, 3), self.point(6, 3)])
        lane_id = self.editor.add_lanelet(left.id, right.id)
        self.editor.generate_centerlines(self.editor.geometry_revision, lane_id)
        center_before = self.editor.get_lanelet(lane_id)["centerline"]

        self.apply("point_distance", ("point", a), ("point", b), ("point", c), distance=3)

        self.assertEqual(self.editor.get_linestring(right.id)["point_ids"], [b.id, c.id])
        self.assertEqual(self.editor.get_linestring(right.id)["coords"], [2, 0, 0, 7, 0, 0])
        center_after = self.editor.get_lanelet(lane_id)["centerline"]
        self.assertEqual(center_after["id"], center_before["id"])
        self.assertNotEqual(center_after["coords"], center_before["coords"])

    def test_point_distance_rejects_invalid_values(self):
        a, b = self.point(0, 0), self.point(3, 4)

        for value in (0, -1, float("inf"), "5", 10**400):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "距离"):
                self.apply("point_distance", ("point", a), ("point", b), distance=value)
        self.assertEqual((b.x, b.y, b.z), (3, 4, 0))

    def test_point_distance_applies_the_same_3d_shift_to_later_points(self):
        a, b, c = self.point(0, 0), self.point(3, 0, 4), self.point(10, 2, 6)

        self.apply("point_distance", ("point", a), ("point", b), ("point", c), distance=10)

        self.assertEqual([(point.x, point.y, point.z) for point in (a, b, c)],
                         [(0, 0, 0), (6, 0, 8), (13, 2, 10)])

    def test_add_and_extend_reuses_selected_native_points(self):
        a, b, c = self.point(1, 0), self.point(4, 0), self.point(0, 0)
        result = self.apply("add_linestring", ("point", a), ("point", b))
        line = self.editor.map.lineStringLayer[result["target"]["id"]]

        self.apply("extend_linestring", ("line", line), ("point", c))

        self.assertEqual(self.editor.get_linestring(line.id)["point_ids"], [c.id, a.id, b.id])
        self.assertEqual(len(self.editor.map.lineStringLayer.findUsages(c)), 1)

    def test_extend_falls_back_when_nearest_end_would_create_self_intersection(self):
        a, b, c = self.point(0, 0), self.point(4, 0), self.point(2, 2)
        point = self.point(3, -0.1)
        line = self.line([a, b, c])

        self.apply("extend_linestring", ("line", line), ("point", point))

        self.assertEqual(self.editor.get_linestring(line.id)["point_ids"], [point.id, a.id, b.id, c.id])

    def test_extend_updates_a_lanelet_and_refreshes_its_generated_centerline(self):
        a, b, c = self.point(0, 0), self.point(5, 0), self.point(6, 0)
        bound = self.line([a, b])
        left = self.line([self.point(0, 3), self.point(5, 3)])
        lane_id = self.editor.add_lanelet(left.id, bound.id)
        self.editor.generate_centerlines(self.editor.geometry_revision, lane_id)
        before = self.editor.get_lanelet(lane_id)["centerline"]

        self.apply("extend_linestring", ("point", c), ("line", bound))

        lane = self.editor.get_lanelet(lane_id)
        self.assertEqual(lane["right_point_ids"], [a.id, b.id, c.id])
        self.assertEqual(lane["centerline"]["id"], before["id"])
        self.assertNotEqual(lane["centerline"]["coords"], before["coords"])
