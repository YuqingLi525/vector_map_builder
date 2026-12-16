import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.lanelet2_service import Lanelet2Service


class DirectionalMarkingsTest(unittest.TestCase):
    def setUp(self):
        self.service = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def test_envelope_update_keeps_center_heading_and_length(self):
        service = self.service
        marking = service.add_directional_marking((7, 12, 5.25), 25, 3.2, 1, "straight_right")
        marking_id = marking["id"]
        resized = service.update_directional_marking(marking_id, (7, 12, 5.25), 25, 3.2, 1.5, "straight_right")
        self.assertEqual(resized["id"], marking_id)
        self.assertEqual(resized["direction"], "straight_right")
        self.assertEqual(resized["heading_deg"], 25)
        np.testing.assert_allclose(resized["center"], (7, 12, 5.25), atol=1e-9)
        self.assertAlmostEqual(math.dist(resized["corners"][0], resized["corners"][1]), 3.2)
        self.assertAlmostEqual(math.dist(resized["corners"][1], resized["corners"][2]), 1.5)
        for heading, width, direction in [(math.nan, 1.5, "right"), (25, 0, "right"), (25, 1.5, "bad")]:
            with self.subTest(heading=heading, width=width, direction=direction):
                with self.assertRaises(ValueError):
                    service.update_directional_marking(marking_id, (7, 12, 5.25), heading, 3.2, width, direction)
                self.assertEqual(service.get_directional_marking(marking_id), resized)

    def test_native_osm_and_json_roundtrip_and_delete(self):
        service = self.service
        left = service.add_linestring([0, 0, 1, 0, 15, 1])
        right = service.add_linestring([3.5, 0, 1, 3.5, 15, 1])
        lane = service.add_lanelet(left, right)
        marking = service.add_directional_marking((1.75, 4, 1.04), 15, 3.2, 1.5, "straight_right")
        service.update_lanelet(lane, attrs={"direction": "backward"})
        self.assertEqual(service.get_directional_marking(marking["id"]), marking)
        self.assertEqual(len(service.list_linestrings()), 2)
        for export, load, extension in [
            (service.export_osm, "import_osm", "osm"),
            (service.save_to_file, "load_from_file", "json"),
        ]:
            with self.subTest(format=extension):
                path = self.scratch / f"markings.{extension}"
                export(path)
                reloaded = Lanelet2Service(origin_lat=23.0, origin_lon=114.0)
                getattr(reloaded, load)(path)
                [actual] = reloaded.list_directional_markings()
                self.assertEqual(actual["direction"], marking["direction"])
                self.assertEqual(actual["heading_deg"], marking["heading_deg"])
                np.testing.assert_allclose(actual["corners"], marking["corners"], atol=0.025)
                self.assertTrue(reloaded.delete_directional_marking(actual["id"]))
                self.assertIsNone(reloaded.get_directional_marking(actual["id"]))
                self.assertEqual(len(reloaded.map.areaLayer), 0)
                self.assertEqual(len(reloaded.list_linestrings()), 2)
                self.assertEqual(len(reloaded.list_lanelets()), 1)
