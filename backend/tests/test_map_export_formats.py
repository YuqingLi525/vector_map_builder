import os
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

from app.hd_features import AreaFeature, JunctionConnection, RoadGroup, SignalControl, SpeedLimit
from app.lanelet2_service import Lanelet2Service
from app.map_export import prepare_export, save_report
from test_hd_features import ring, road_fixture


def export_fixture():
    service = Lanelet2Service(23.0, 114.0, 0)
    north, shared, first, adjacent, connecting, outgoing, excluded = road_fixture(service)
    service.set_boundary_roles(shared, ["road", "lane"])
    group = service.put_hd_feature(RoadGroup(kind="road_group", name="Incoming", lanelet_ids=[first, adjacent],
                                             reference_boundary_id=north, boundary_ids=[north, shared]))["id"]
    for lane in (connecting, outgoing, excluded):
        bound = service.get_lanelet(lane)["left_id"]
        service.put_hd_feature(RoadGroup(kind="road_group", lanelet_ids=[lane], reference_boundary_id=bound))
    junction = service.put_hd_feature(AreaFeature(kind="junction", ring=ring(20, 0), connections=[
        JunctionConnection(incoming_id=first, connecting_id=connecting, outgoing_id=outgoing, allowed=True),
        JunctionConnection(incoming_id=first, connecting_id=connecting, outgoing_id=excluded, allowed=False),
    ]))
    service.put_hd_feature(SpeedLimit(kind="speed_limit", scope="road_group", target_id=group, value=60, unit="km/h"))
    service.put_hd_feature(SpeedLimit(kind="speed_limit", scope="lanelet", target_id=first, value=40, unit="km/h",
                                      start=5, end=12))
    mark = service.add_linestring([18, 0, 2, 18, 3.5, 2], {"type": "stop_line"})
    stop = service.add_stop_line(mark, first)
    lamp = service.add_traffic_light([18, 3.5, 3], lanelet_id=first, attrs={"signal_type": "1000001"})
    service.put_hd_feature(SignalControl(kind="signal_control", signal_id=lamp, lanelet_ids=[first], stop_line_id=stop))
    cross = service.put_hd_feature(AreaFeature(kind="crosswalk", ring=ring(18, 0), road_group_id=group))
    walk = service.add_traffic_light([18, 4, 3])
    service.put_hd_feature(SignalControl(kind="signal_control", signal_id=walk, crosswalk_id=cross["id"]))
    parking = service.put_hd_feature(AreaFeature(kind="parking", ring=ring(4, 5), road_group_id=group))
    prohibited = service.put_hd_feature(AreaFeature(kind="no_parking", ring=ring(8, 5), road_group_id=group))
    service.add_directional_marking((4, -1, 2), 90, 3, 1.5, "straight_right")
    return service, {"group": group, "junction": junction["id"], "first": first, "shared": shared, "stop": stop,
                     "parking": parking["id"], "no_parking": prohibited["id"], "outgoing": outgoing, "excluded": excluded}


class MapExportFormatsTest(unittest.TestCase):
    def test_same_snapshot_produces_both_maps_and_traffic_semantics(self):
        service, ids = export_fixture()
        snapshot = service.export_snapshot()
        self.assertEqual(snapshot["revision"], service.geometry_revision)
        with tempfile.TemporaryDirectory() as directory:
            sample_dir = Path(os.environ.get("LANELET_EXPORT_SAMPLES", directory))
            sample_dir.mkdir(parents=True, exist_ok=True)
            exports = {}
            for format, suffix in (("lanelet2", "osm"), ("opendrive", "xodr")):
                prepared = prepare_export(snapshot, format)
                self.assertFalse(prepared.report["blocked"], prepared.report["items"])
                self.assertTrue(prepared.report["confirmation_required"])
                path = sample_dir / f"fixture.{suffix}"
                prepared.write(path)
                save_report(prepared.report, sample_dir / f"fixture.{suffix}.report.json")
                exports[format] = path
            service.save_to_file(sample_dir / "fixture.json")
            self.assertEqual(service.geometry_revision, snapshot["revision"])
            document = ET.parse(exports["opendrive"])
            road = document.find(f"./road[@id='{ids['group']}']")
            self.assertIsNotNone(road)
            self.assertEqual(float(road.attrib["length"]), 20.0)
            self.assertEqual([(int(float(speed.attrib["sOffset"])), float(speed.attrib["max"])) for speed in
                              road.findall("./lanes/laneSection/right/lane[@id='-1']/speed")], [(0, 60), (5, 40), (12, 60)])
            self.assertEqual(len(document.findall("./junction/connection/laneLink")), 1)
            self.assertIsNotNone(road.find(f"./objects/object[@id='{ids['parking']}']/parkingSpace"))
            self.assertIsNotNone(road.find(f"./objects/object[@id='{ids['no_parking']}']/outlines"))
            self.assertIsNotNone(road.find(f"./signals/signal/reference[@elementId='{ids['stop']}']"))
            self.assertIsNotNone(road.find("./signals/signal/validity[@fromLane='-1']"))

    def test_preflight_blocks_default_frame_and_missing_links(self):
        service = Lanelet2Service()
        service.origin_confirmed = False
        report = prepare_export(service.export_snapshot(), "opendrive").report
        self.assertTrue(report["blocked"])
        self.assertTrue(any("CRS" in item["message"] for item in report["items"]))
        service, ids = export_fixture()
        edited = service.get_lanelet(ids["outgoing"])
        service.update_lanelet(ids["outgoing"], attrs={**edited["attrs"], "successor": "99999999"})
        self.assertTrue(prepare_export(service.export_snapshot(), "opendrive").report["blocked"])
