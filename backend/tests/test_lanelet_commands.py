import math
import unittest

from lanelet2.core import Area, Lanelet, LineString3d, Point3d, RightOfWay, TrafficLight, getId

from app.hd_features import RoadGroup, SignalControl, SpeedLimit
from app.lanelet2_service import Lanelet2Service
from app.lanelet_commands import apply_lanelet_command


def selected(kind, primitive_id):
    return {"kind": kind, "id": primitive_id}


class LaneletCommandsTest(unittest.TestCase):
    def setUp(self):
        self.service = Lanelet2Service()

    def lane(self, left, right, *, attrs=None, invert_right=False):
        bounds = []
        for points, inverted in ((left, False), (right, invert_right)):
            points = [point if isinstance(point, Point3d) else Point3d(getId(), *point) for point in points]
            line = LineString3d(getId(), list(reversed(points)) if inverted else points)
            self.service.map.add(line)
            bounds.append(line.invert() if inverted else line)
        lane = Lanelet(getId(), *bounds, {"subtype": "road", **(attrs or {})})
        self.service.map.add(lane)
        return lane

    def command(self, name, *items, **options):
        return apply_lanelet_command(self.service, name, list(items), options)["target"]["id"]

    def manual_center(self, lane, coords):
        points = [point if isinstance(point, Point3d) else Point3d(getId(), *point) for point in coords]
        line = LineString3d(getId(), points, {"surveyed": "yes"})
        self.service.map.add(line)
        lane.centerline = line
        return line

    def test_join_respects_backward_travel_and_preserves_inverted_native_bound(self):
        first = self.lane([(8, 4, 1), (12, 4, 2)], [(8, 0, 1), (12, 0, 2)],
                          attrs={"direction": "backward"}, invert_right=True)
        second = self.lane([(0, 4, 0), (5, 4, 0.5)], [(0, 0, 0), (5, 0, 0.5)],
                           attrs={"direction": "backward"})
        result = self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        joined = self.service.map.laneletLayer[result]
        self.assertEqual(result, first.id)
        self.assertTrue(joined.rightBound.inverted())
        self.assertEqual(joined.leftBound[0].id, second.leftBound[-1].id)
        self.assertEqual(joined.rightBound[0].id, second.rightBound[-1].id)
        self.assertEqual(self.service.get_lanelet_relations(first.id)["successor"], [second.id])
        self.assertEqual(self.service.get_lanelet_relations(second.id)["predecessor"], [first.id])

    def test_join_does_not_expand_a_backward_speed_interval_to_new_geometry(self):
        attrs = {"direction": "backward"}
        first = self.lane([(8, 4, 0), (12, 4, 0)], [(8, 0, 0), (12, 0, 0)], attrs=attrs)
        second = self.lane([(0, 4, 0), (5, 4, 0)], [(0, 0, 0), (5, 0, 0)], attrs=attrs)
        rule = self.service.put_hd_feature(SpeedLimit(kind="speed_limit", scope="lanelet", target_id=first.id,
                                                      value=30, unit="km/h", direction="backward", start=1))
        self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        restored = self.service.get_hd_feature(rule["id"])
        self.assertAlmostEqual(restored["start"], 4)
        self.assertIsNone(self.service.effective_speed(first.id, 2, "backward"))
        self.assertEqual(self.service.effective_speed(first.id, 5, "backward")["id"], rule["id"])

    def test_join_keeps_manual_center_vertices_when_extending_the_seam(self):
        first = self.lane([(0, 4, 0), (8, 4, 1)], [(0, 0, 0), (8, 0, 1)])
        second = self.lane([(12, 4, 2), (16, 4, 2)], [(12, 0, 2), (16, 0, 2)])
        center = self.manual_center(first, [(0, 3, 0), (4, 3, 0.5), (8, 3, 1)])
        self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        joined = self.service.get_lanelet(first.id)["centerline"]
        self.assertEqual(joined["source"], "existing")
        self.assertEqual(joined["id"], center.id)
        self.assertEqual(joined["point_ids"][:-1], [p.id for p in center])
        self.assertEqual(joined["coords"][-3:], [12, 3, 2])

    def test_join_welds_coincident_endpoints_that_have_independent_ids(self):
        first = self.lane([(0, 4, 0), (8, 4, 1)], [(0, 0, 0), (8, 0, 1)])
        second = self.lane([(8, 4, 1), (16, 4, 2)], [(8, 0, 1), (16, 0, 2)])
        center = self.manual_center(first, [(0, 3, 0), (8, 3, 1)])
        old_ids = {first.leftBound[-1].id, first.rightBound[-1].id}
        self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        replaced = self.service.map.laneletLayer[first.id]
        self.assertEqual([p.id for p in replaced.leftBound], [first.leftBound[0].id, second.leftBound[0].id])
        self.assertEqual([p.id for p in replaced.rightBound], [first.rightBound[0].id, second.rightBound[0].id])
        self.assertFalse(any(self.service.map.pointLayer.exists(point_id) for point_id in old_ids))
        self.assertEqual([p.id for p in replaced.centerline], [p.id for p in center])

    def test_join_rejects_welding_a_seam_point_used_by_another_line(self):
        first = self.lane([(0, 4, 0), (8, 4, 1)], [(0, 0, 0), (8, 0, 1)])
        second = self.lane([(8, 4, 1), (16, 4, 2)], [(8, 0, 1), (16, 0, 2)])
        shared = first.leftBound[-1]
        self.service.map.add(LineString3d(getId(), [shared, Point3d(getId(), 8, 7, 1)]))
        with self.assertRaisesRegex(ValueError, "节点"):
            self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        self.assertEqual(self.service.map.laneletLayer[first.id].leftBound[-1].id, shared.id)

    def test_joint_connector_reuses_seams_and_interpolates_elevation_at_meter_spacing(self):
        first = self.lane([(0, 4, 0), (4, 4, 1)], [(0, 0, 0), (4, 0, 1)])
        second = self.lane([(11, 4, 4), (15, 4, 5)], [(11, 0, 4), (15, 0, 5)])
        result = self.command("add_joint_lanelet", selected("lanelet", first.id), selected("lanelet", second.id),
                              turn_direction="straight", interval=2)
        joint = self.service.map.laneletLayer[result]
        self.assertNotIn(result, {first.id, second.id})
        self.assertEqual(dict(joint.attributes)["turn_direction"], "straight")
        for side in ("leftBound", "rightBound"):
            bound = getattr(joint, side)
            self.assertEqual(bound[0].id, getattr(first, side)[-1].id)
            self.assertEqual(bound[-1].id, getattr(second, side)[0].id)
            self.assertGreater(len(bound), 2)
            self.assertTrue(all(1 < point.z < 4 for point in list(bound)[1:-1]))
            self.assertTrue(all(b.x - a.x <= 2.00001 for a, b in zip(list(bound), list(bound)[1:])))
        self.assertEqual(self.service.get_lanelet_relations(result)["successor"], [second.id])
        self.assertEqual(self.service.get_lanelet_relations(first.id)["successor"], [result])

    def test_left_turn_connector_follows_endpoint_headings(self):
        first = self.lane([(0, 3, 0), (4, 3, 0)], [(0, 0, 0), (4, 0, 0)])
        second = self.lane([(9, 7, 3), (9, 12, 3)], [(12, 7, 3), (12, 12, 3)])
        result = self.command("add_joint_lanelet", selected("lanelet", first.id), selected("lanelet", second.id),
                              turn_direction="left", interval=1)
        left = self.service.map.laneletLayer[result].leftBound
        self.assertGreater(left[1].x - left[0].x, left[1].y - left[0].y)
        self.assertGreater(left[-1].y - left[-2].y, left[-1].x - left[-2].x)
        self.assertGreater(left[1].z, 0)
        self.assertLess(left[-2].z, 3)

    def test_unify_rewires_related_records_and_preserves_speed_scope(self):
        first = self.lane([(0, 4, 0), (8, 4, 1)], [(0, 0, 0), (8, 0, 1)])
        second = self.lane([first.leftBound[-1], (16, 4, 2)], [first.rightBound[-1], (16, 0, 2)])
        third = self.lane([second.leftBound[-1], (24, 4, 3)], [second.rightBound[-1], (24, 0, 3)])
        self.service.set_lanelet_relations(first.id, [], [second.id])
        self.service.set_lanelet_relations(second.id, [first.id], [third.id])
        self.service.set_lanelet_relations(third.id, [second.id], [])
        group = self.service.put_hd_feature(RoadGroup(kind="road_group", lanelet_ids=[first.id, second.id],
                                                     boundary_ids=[first.leftBound.id, second.leftBound.id]))
        light = self.service.add_traffic_light([15, 2, 4], lanelet_id=second.id)
        rule = self.service.put_hd_feature(SpeedLimit(kind="speed_limit", scope="lanelet", target_id=second.id,
                                                     value=30, unit="km/h", start=1))
        result = self.command("unify_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        self.assertEqual(result, first.id)
        self.assertFalse(self.service.map.laneletLayer.exists(second.id))
        self.assertEqual(self.service.get_lanelet_relations(third.id)["predecessor"], [first.id])
        self.assertEqual(self.service.get_hd_feature(group["id"])["boundary_ids"], [first.leftBound.id])
        self.assertEqual(self.service.get_hd_feature(group["id"])["lanelet_ids"], [first.id])
        self.assertEqual(self.service.list_traffic_lights()[0]["id"], light)
        self.assertEqual(self.service.list_traffic_lights()[0]["lanelet_id"], first.id)
        self.assertAlmostEqual(self.service.get_hd_feature(rule["id"])["start"], 9)
        self.assertEqual([point.x for point in self.service.map.laneletLayer[first.id].leftBound], [0, 8, 16])

    def test_unify_resolves_travel_order_when_selected_in_reverse(self):
        first = self.lane([(0, 4, 0), (8, 4, 0)], [(0, 0, 0), (8, 0, 0)])
        second = self.lane([first.leftBound[-1], (16, 4, 0)], [first.rightBound[-1], (16, 0, 0)])
        self.assertEqual(self.command("unify_lanelets", selected("lanelet", second.id), selected("lanelet", first.id)),
                         first.id)
        self.assertFalse(self.service.map.laneletLayer.exists(second.id))

    def test_split_reuses_selected_nodes_and_assigns_signal_by_stop_line(self):
        lane = self.lane([(0, 4, 0), (8, 4, 1), (16, 4, 2)], [(0, 0, 0), (8, 0, 1), (16, 0, 2)])
        downstream = self.lane([lane.leftBound[-1], (24, 4, 3)], [lane.rightBound[-1], (24, 0, 3)])
        self.service.set_lanelet_relations(lane.id, [], [downstream.id])
        self.service.set_lanelet_relations(downstream.id, [lane.id], [])
        group = self.service.put_hd_feature(RoadGroup(kind="road_group", lanelet_ids=[lane.id],
                                                     boundary_ids=[lane.leftBound.id]))
        light = self.service.add_traffic_light([15, 5, 4], lanelet_id=lane.id)
        bar = self.service.add_linestring([14, 4, 1.5, 14, 0, 1.5])
        stop = self.service.add_stop_line(bar, lane.id)
        control = self.service.put_hd_feature(SignalControl(kind="signal_control", signal_id=light,
                                                           stop_line_id=stop, lanelet_ids=[lane.id]))
        left_cut, right_cut = lane.leftBound[1].id, lane.rightBound[1].id
        second_id = self.command("split_lanelet", selected("point", right_cut), selected("point", left_cut),
                                 selected("lanelet", lane.id))
        self.assertNotEqual(second_id, lane.id)
        first, second = (self.service.map.laneletLayer[lane_id] for lane_id in (lane.id, second_id))
        self.assertEqual((first.leftBound[-1].id, first.rightBound[-1].id), (left_cut, right_cut))
        self.assertEqual((second.leftBound[0].id, second.rightBound[0].id), (left_cut, right_cut))
        self.assertEqual(self.service.get_lanelet_relations(lane.id)["successor"], [second_id])
        self.assertEqual(self.service.get_lanelet_relations(downstream.id)["predecessor"], [second_id])
        self.assertEqual(self.service.get_hd_feature(group["id"])["lanelet_ids"], [lane.id, second_id])
        self.assertEqual(self.service.get_hd_feature(control["id"])["lanelet_ids"], [second_id])
        self.assertEqual(self.service.list_stop_lines()[0]["lanelet_id"], second_id)

    def test_split_clips_a_manual_center_and_shares_its_interpolated_seam_node(self):
        lane = self.lane([(0, 4, 0), (8, 4, 1), (16, 4, 2)], [(0, 0, 0), (8, 0, 1), (16, 0, 2)])
        center = self.manual_center(lane, [(0, 3, 0), (4, 3, 0.5), (16, 3, 2)])
        second_id = self.command("split_lanelet", selected("point", lane.leftBound[1].id),
                                 selected("point", lane.rightBound[1].id), selected("lanelet", lane.id))
        first, second = (self.service.get_lanelet(lane_id)["centerline"] for lane_id in (lane.id, second_id))
        self.assertEqual(first["id"], center.id)
        self.assertEqual(first["point_ids"][:-1], [center[0].id, center[1].id])
        self.assertEqual(second["point_ids"][-1], center[-1].id)
        self.assertEqual(first["point_ids"][-1], second["point_ids"][0])
        for actual, expected in zip(first["coords"][-3:], [8, 3, 1], strict=True):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual((first["source"], second["source"]), ("existing", "existing"))

    def test_unify_merges_connected_manual_center_lines_with_all_existing_vertices(self):
        first = self.lane([(0, 4, 0), (8, 4, 1)], [(0, 0, 0), (8, 0, 1)])
        second = self.lane([first.leftBound[-1], (16, 4, 2)], [first.rightBound[-1], (16, 0, 2)])
        center = self.manual_center(first, [(0, 3, 0), (4, 3, 0.5), (8, 3, 1)])
        tail = self.manual_center(second, [center[-1], (16, 3, 2)])
        self.command("unify_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        joined = self.service.get_lanelet(first.id)["centerline"]
        self.assertEqual(joined["source"], "existing")
        self.assertEqual(joined["id"], center.id)
        self.assertEqual(joined["point_ids"], [center[0].id, center[1].id, center[2].id, tail[-1].id])
        self.assertFalse(self.service.map.lineStringLayer.exists(tail.id))

    def test_straighten_keeps_nodes_and_ends_when_refreshing_generated_centerline(self):
        lane = self.lane([(0, 4, 0), (4, 5, 0.3), (8, 4, 2)], [(0, 0, 0), (4, 1, 0.3), (8, 0, 2)])
        self.service.generate_centerlines(self.service.geometry_revision, lane.id)
        initial = self.service.get_lanelet(lane.id)
        self.command("straighten_lanelet", selected("lanelet", lane.id))
        final = self.service.get_lanelet(lane.id)
        self.assertEqual(final["left_coords"], [0, 4, 0, 4, 4, 1, 8, 4, 2])
        self.assertEqual(final["right_coords"], [0, 0, 0, 4, 0, 1, 8, 0, 2])
        self.assertEqual(final["left_point_ids"], initial["left_point_ids"])
        self.assertEqual(final["centerline"]["id"], initial["centerline"]["id"])
        self.assertNotEqual(final["centerline"]["coords"], initial["centerline"]["coords"])

    def test_straighten_preserves_an_imported_centerline_inside_the_new_shape(self):
        lane = self.lane([(0, 4, 0), (4, 5, 0.3), (8, 4, 2)], [(0, 0, 0), (4, 1, 0.3), (8, 0, 2)])
        self.manual_center(lane, [(0, 2.5, 0), (4, 3.5, 0.5), (8, 2.5, 2)])
        original = self.service.get_lanelet(lane.id)["centerline"]
        self.command("straighten_lanelet", selected("lanelet", lane.id))
        self.assertEqual(self.service.get_lanelet(lane.id)["centerline"], original)

    def test_width_keeps_baseline_and_updates_shared_nodes(self):
        lane = self.lane([(0, 4, 2), (8, 4, 2)], [(0, 0, 0), (8, 0, 0)])
        neighbor = self.lane([(0, 9, 1), (8, 9, 1)], list(lane.leftBound))
        self.command("change_lanelet_width", selected("lanelet", lane.id), width=5, baseline="right")
        updated = self.service.map.laneletLayer[lane.id]
        self.assertEqual([(p.y, p.z) for p in updated.rightBound], [(0, 0), (0, 0)])
        self.assertEqual([(p.y, p.z) for p in updated.leftBound], [(5, 2.5), (5, 2.5)])
        self.assertEqual([p.id for p in self.service.map.laneletLayer[neighbor.id].rightBound],
                         [p.id for p in updated.leftBound])
        self.assertEqual([p.y for p in self.service.map.laneletLayer[neighbor.id].rightBound], [5, 5])

    def test_width_uses_manual_centerline_as_datum_when_its_nodes_match(self):
        lane = self.lane([(0, 4, 2), (8, 4, 2)], [(0, 0, 0), (8, 0, 0)])
        self.manual_center(lane, [(0, 3, 1.5), (8, 3, 1.5)])
        original = self.service.get_lanelet(lane.id)["centerline"]
        self.command("change_lanelet_width", selected("lanelet", lane.id), width=5, baseline="centerline")
        updated = self.service.get_lanelet(lane.id)
        self.assertEqual(updated["left_coords"], [0, 5.5, 2.75, 8, 5.5, 2.75])
        self.assertEqual(updated["right_coords"], [0, 0.5, 0.25, 8, 0.5, 0.25])
        self.assertEqual(updated["centerline"], original)

    def test_width_rejects_when_the_imported_center_would_leave_the_lane(self):
        lane = self.lane([(0, 4, 0), (8, 4, 0)], [(0, 0, 0), (8, 0, 0)])
        self.manual_center(lane, [(0, 2.5, 0), (4, 3.5, 0), (8, 2.5, 0)])
        with self.assertRaisesRegex(ValueError, "中心线"):
            self.command("change_lanelet_width", selected("lanelet", lane.id), width=3, baseline="right")

    def test_width_rejects_invalid_input_and_crossing_geometry(self):
        lane = self.lane([(0, 4, 0), (8, 4, 0)], [(0, 0, 0), (8, 0, 0)])
        self.service.add_linestring([4, 5, 0, 4, 8, 0])
        for width in (math.inf, 7):
            with self.subTest(width=width), self.assertRaises(ValueError):
                self.command("change_lanelet_width", selected("lanelet", lane.id), width=width, baseline="right")
        self.assertEqual([point.y for point in self.service.map.laneletLayer[lane.id].leftBound], [4, 4])

    def test_split_protects_native_rules_with_ambiguous_use(self):
        lane = self.lane([(0, 4, 0), (8, 4, 1), (16, 4, 2)], [(0, 0, 0), (8, 0, 1), (16, 0, 2)])
        lamp = self.service.map.lineStringLayer[self.service.add_linestring([7, 6, 4, 8, 6, 4])]
        rule = TrafficLight(getId(), {}, [lamp], None)
        lane.addRegulatoryElement(rule)
        self.service.map.add(rule)
        with self.assertRaises(ValueError):
            self.command("split_lanelet", selected("point", lane.leftBound[1].id),
                         selected("point", lane.rightBound[1].id), selected("lanelet", lane.id))
        self.assertEqual(len(self.service.map.laneletLayer), 1)
        self.assertEqual([item.id for item in lane.regulatoryElements], [rule.id])

    def test_unify_protects_lanelet_used_as_native_rule_member(self):
        first = self.lane([(0, 4, 0), (8, 4, 0)], [(0, 0, 0), (8, 0, 0)])
        second = self.lane([first.leftBound[-1], (16, 4, 0)], [first.rightBound[-1], (16, 0, 0)])
        other = self.lane([(0, 9, 0), (8, 9, 0)], [(0, 6, 0), (8, 6, 0)])
        rule = RightOfWay(getId(), {}, [second], [other])
        self.service.map.add(rule)
        with self.assertRaisesRegex(ValueError, "交通规则"):
            self.command("unify_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
        self.assertTrue(self.service.map.laneletLayer.exists(second.id))

    def test_width_keeps_geometric_topology_with_distinct_endpoint_nodes(self):
        first = self.lane([(0, 4, 0), (8, 4, 0)], [(0, 0, 0), (8, 0, 0)])
        second = self.lane([(8, 4, 0), (16, 4, 0)], [(8, 0, 0), (16, 0, 0)])
        self.service.set_lanelet_relations(first.id, [], [second.id])
        # Only the predecessor's record exists in this imported map.
        with self.assertRaisesRegex(ValueError, "拓扑"):
            self.command("change_lanelet_width", selected("lanelet", second.id), width=5, baseline="right")
        self.assertEqual(self.service.map.laneletLayer[second.id].leftBound[0].y, 4)

    def test_join_rejects_boundaries_referenced_by_native_areas(self):
        first = self.lane([(0, 4, 0), (4, 4, 0)], [(0, 0, 0), (4, 0, 0)])
        second = self.lane([(7, 4, 0), (12, 4, 0)], [(7, 0, 0), (12, 0, 0)])
        outline = LineString3d(getId(), [first.leftBound[-1], Point3d(getId(), 2, 6, 0), first.leftBound[0]])
        self.service.map.add(Area(getId(), [first.leftBound, outline], [], {"subtype": "parking"}))
        with self.assertRaises(ValueError):
            self.command("join_lanelets", selected("lanelet", first.id), selected("lanelet", second.id))
