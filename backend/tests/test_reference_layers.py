import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from app.lanelet2_service import Lanelet2Service
from app.reference_layers import catalog, tiles, vectors


class ReferenceLayersTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        reference = self.root / "reference"
        reference.mkdir()
        for name, content in {
            "pos.json": [{"id": 2, "lon": 0.00005, "lat": 0, "alt": 1}, {"id": 1, "lon": 0, "lat": 0, "alt": 0}],
            "tags.json": [{"featureFlagId": 11, "geom": '{"type":"Point","coordinates":[0,0]}', "describe": "原点"}],
            "tile.json": [["524288_524288"], ["524288_524288"]],
        }.items():
            (reference / name).write_text(json.dumps(content), encoding="utf-8")
        self.service = Lanelet2Service(origin_lat=0, origin_lon=0, origin_alt=0)
        self.frame = {"projector": "utm", "lat": 0, "lon": 0, "alt": 0, "confirmed": True}
        self.sources = [
            {"id": "pos", "kind": "pos", "name": "POS", "crs": "EPSG:4326", "data": "pos.json"},
            {"id": "tags", "kind": "tags", "name": "标签", "crs": "EPSG:4326", "data": "tags.json"},
        ]
        for key, kind in (("satellite", "satellite"), ("roads", "map"), ("z0", "reflectivity"),
                          ("z1", "reflectivity"), ("grid", "grid")):
            source = {"id": key, "kind": kind, "name": key, "crs": "EPSG:3857", "zoom": 20,
                      "bounds": [-0.001, -0.001, 0.001, 0.001]}
            if key != "grid":
                source.update(template=f"/api/reference-files/{key}/{{z}}/{{x}}/{{y}}.png", attribution="Local fixture")
            if kind == "reflectivity":
                source.update(tile_index="tile.json", index_level=int(key[1:]))
            self.sources.append(source)
        self.configure()

    def configure(self):
        (self.root / "reference-layers.json").write_text(
            json.dumps({"frame": self.frame, "layers": self.sources}), encoding="utf-8",
        )

    def test_two_reflectivity_levels_and_control_point_alignment(self):
        ready = {item["id"]: item for item in catalog(self.service, self.root)}
        self.assertTrue(all(item["state"] == "ready" for item in ready.values()))
        for layer in ("satellite", "roads", "z0", "z1", "grid"):
            result = tiles(self.service, self.root, layer, (-5, -5, 5, 5))
            origin_tile = next(tile for tile in result["tiles"] if tile["id"] == "524288_524288")
            np.testing.assert_allclose(origin_tile["coords"][0], [0, 0, 0], atol=1e-8)
            self.assertEqual(origin_tile["url"] is None, layer == "grid")
        pos = vectors(self.service, self.root, "pos")
        np.testing.assert_allclose(pos["points"][0]["position"], [0, 0, 0], atol=1e-8)
        self.assertEqual(pos["points"][0]["id"], "1")
        self.assertGreater(pos["points"][1]["position"][0], 5)
        np.testing.assert_allclose(vectors(self.service, self.root, "tags")["points"][0]["position"], [0, 0, 0], atol=1e-8)

    def test_invalid_layer_is_isolated_and_unconfirmed_frame_blocks_overlay(self):
        self.sources[0]["data"] = "missing.json"
        self.configure()
        ready = {item["id"]: item for item in catalog(self.service, self.root)}
        self.assertEqual(ready["pos"]["state"], "unavailable")
        self.assertEqual(ready["satellite"]["state"], "ready")
        self.assertTrue(tiles(self.service, self.root, "satellite", (-1, -1, 1, 1))["tiles"])
        self.frame["confirmed"] = False
        self.configure()
        with self.assertRaisesRegex(ValueError, "坐标基准"):
            tiles(self.service, self.root, "satellite", (-1, -1, 1, 1))

    def test_grid_level_can_change_without_changing_imagery_or_indexed_grid(self):
        layers = {item["id"]: item for item in catalog(self.service, self.root)}
        self.assertEqual(layers["grid"]["zoom"], 20)
        self.assertTrue(layers["grid"]["adjustableZoom"])
        viewport = (-5, -5, 5, 5)
        grid = tiles(self.service, self.root, "grid", viewport, zoom=19)
        self.assertIn("262144_262144", [tile["id"] for tile in grid["tiles"]])
        with self.assertRaises(ValueError):
            tiles(self.service, self.root, "satellite", viewport, zoom=19)
        self.sources[-1]["tile_index"] = "tile.json"
        self.configure()
        with self.assertRaises(ValueError):
            tiles(self.service, self.root, "grid", viewport, zoom=19)
