import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.hd_features import AreaFeature, JunctionConnection, PointFeature, RoadGroup, SignalControl, SpeedLimit
from app.lanelet2_service import Lanelet2Service


def road_fixture(service):
    def boundary(y, start, end):
        return service.add_linestring([start, y, 2, end, y, 2])

    north = boundary(3.5, 0, 20)
    shared = boundary(0, 0, 20)
    south = boundary(-3.5, 0, 20)
    first = service.add_lanelet(north, shared)
    adjacent = service.add_lanelet(shared, south)
    connecting = service.add_lanelet(boundary(3.5, 20, 24), boundary(0, 20, 24))
    outgoing = service.add_lanelet(boundary(3.5, 24, 44), boundary(0, 24, 44))
    excluded = service.add_lanelet(boundary(3.5, 24, 44), boundary(0, 24, 44))
    return north, shared, first, adjacent, connecting, outgoing, excluded


def ring(x, y):
    return [(x, y, 2), (x, y + 1.5, 2), (x + 1.5, y + 1.5, 2), (x + 1.5, y, 2), (x, y, 2)]


class HDFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        self.north, self.shared, self.first, self.adjacent, self.connecting, self.outgoing, self.excluded = road_fixture(self.service)
        self.service.set_boundary_roles(self.north, ["road", "lane"])
        self.group = self.service.put_hd_feature(RoadGroup(
            kind="road_group", name="Fixture road", lanelet_ids=[self.first, self.adjacent],
            boundary_ids=[self.north], reference_boundary_id=self.north,
        ))["id"]

    def speed(self, scope, target, value, unit="km/h", **kwargs):
        return self.service.put_hd_feature(SpeedLimit(kind="speed_limit", scope=scope, target_id=target,
                                                       value=value, unit=unit, **kwargs))

    def test_limits_apply_to_interval_direction_and_lane_overrides(self):
        self.speed("road_group", self.group, 60, direction="forward")
        override = self.speed("lanelet", self.first, 10, "m/s", direction="forward", start=5, end=12)
        get = self.service.effective_speed
        self.assertEqual(get(self.first, 6, "forward")["id"], override["id"])
        self.assertEqual(get(self.first, 11, "forward")["kmh"], 36)
        for lane, station in [(self.first, 1), (self.first, 12), (self.adjacent, 6)]:
            self.assertEqual(get(lane, station, "forward")["kmh"], 60)
        self.assertIsNone(get(self.first, 7, "backward"))
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.speed("lanelet", self.first, 30, "mph", start=7, end=10)
        self.assertEqual(get(self.first, 7, "forward")["id"], override["id"])
        with self.assertRaisesRegex(ValueError, "区间"):
            self.speed("lanelet", self.first, 40, start=90)

    def test_roles_connections_and_regions_survive_reload(self):
        junction = self.service.put_hd_feature(AreaFeature(kind="junction", ring=ring(20, 0), connections=[
            JunctionConnection(incoming_id=self.first, connecting_id=self.connecting, outgoing_id=self.outgoing, allowed=True),
            JunctionConnection(incoming_id=self.first, connecting_id=self.connecting, outgoing_id=self.excluded, allowed=False),
        ]))
        parking = self.service.put_hd_feature(AreaFeature(kind="parking", ring=ring(5, 4), road_group_id=self.group))
        prohibited = self.service.put_hd_feature(AreaFeature(kind="no_parking", ring=ring(7, 4), lanelet_ids=[self.first]))
        self.service.put_hd_feature(PointFeature(kind="pole", position=(5, 7, 2), road_group_id=self.group))
        self.assertNotEqual(parking["id"], prohibited["id"])
        with self.assertRaises(ValidationError):
            AreaFeature(kind="parking", ring=ring(5, 4)[:-1] + [(1, 1, 0)])
        with self.assertRaisesRegex(ValueError, "引用"):
            self.service.delete_linestring(self.north)
        with self.assertRaisesRegex(ValueError, "引用"):
            self.service.delete_lanelet(self.first)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hd.json"
            self.service.save_to_file(path)
            loaded = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
            loaded.load_from_file(path)
            self.assertEqual(loaded.get_linestring(self.north)["attributes"]["boundary_roles"], "lane,road")
            self.assertEqual(loaded.get_hd_feature(self.group)["lanelet_ids"], [self.first, self.adjacent])
            self.assertEqual(loaded.get_hd_feature(junction["id"])["connections"], junction["connections"])
            self.assertEqual(loaded.get_hd_feature(parking["id"]), parking)
            self.assertEqual(loaded.get_hd_feature(prohibited["id"]), prohibited)
            self.assertEqual(len(loaded.map.areaLayer), 3)
            self.assertEqual(len(loaded.list_linestrings()), 9)

    def test_vehicle_and_pedestrian_signal_roles(self):
        crosswalk = self.service.put_hd_feature(AreaFeature(kind="crosswalk", ring=ring(18, 0)))["id"]
        driver_signal = self.service.add_traffic_light([18, 3.5, 2], lanelet_id=self.first)
        pedestrian_signal = self.service.add_traffic_light([19, 0, 2])
        bar = self.service.add_linestring([18, 0, 2, 18, 3.5, 2])
        stop_line = self.service.add_stop_line(bar, self.first)
        vehicle = self.service.put_hd_feature(SignalControl(kind="signal_control", signal_id=driver_signal,
                                                            lanelet_ids=[self.first], stop_line_id=stop_line))
        pedestrian = self.service.put_hd_feature(SignalControl(kind="signal_control", signal_id=pedestrian_signal,
                                                               crosswalk_id=crosswalk))
        self.assertEqual(vehicle["stop_line_id"], stop_line)
        self.assertEqual(pedestrian["crosswalk_id"], crosswalk)
        self.assertNotEqual(vehicle["id"], pedestrian["id"])

    def test_ordinary_editor_line_creation_registers_stops_and_keeps_ids_when_edited(self):
        result = self.service.add_editor_linestring([4, 0, 2, 4, 3.5, 2], {"type": "stop_line"}, self.first)
        line, stop = result["id"], result["stop_line_id"]
        self.assertEqual(self.service.list_stop_lines()[0]["lanelet_id"], self.first)
        self.assertEqual(self.service.add_stop_line(line, self.first), stop)
        self.assertEqual(self.service.update_linestring(line, [5, 0, 2, 5, 2, 2, 5, 3.5, 2], {"name": "Stop"}), line)
        self.assertEqual(self.service.get_linestring(line)["attributes"]["type"], "stop_line")
        self.assertEqual(self.service.list_stop_lines()[0]["linestring_id"], line)
        self.assertTrue(self.service.delete_linestring(line))
        self.assertEqual(self.service.list_stop_lines(), [])
