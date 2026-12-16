import json
import tempfile
import unittest
from pathlib import Path

from lanelet2.io import load

from app.hd_features import RoadGroup
from app.lanelet2_service import Lanelet2Service
from app.map_export import prepare_export, save_report
from app.selection_commands import execute_selection_command, restore_selection_command


class SelectionCommandTest(unittest.TestCase):
    def setUp(self):
        self.editor = Lanelet2Service(31.2, 121.4)

    def execute(self, command, *selection, revision=None, **options):
        return execute_selection_command(
            self.editor, command, [{"kind": kind, "id": element_id} for kind, element_id in selection],
            options, self.editor.geometry_revision if revision is None else revision,
        )

    def restore(self, edit, direction):
        return restore_selection_command(self.editor, edit["history"], direction, self.editor.geometry_revision)

    def lane(self, offset):
        left = self.editor.add_linestring([0, offset + 3, 2, 12, offset + 3, 2])
        right = self.editor.add_linestring([0, offset, 2, 12, offset, 2])
        return self.editor.add_lanelet(left, right, {"type": "lanelet", "subtype": "road"})

    def test_polygon_conversion_keeps_identity_through_two_undos_and_redos(self):
        coords = [0, 0, 2, 0, 5, 2, 5, 5, 3, 5, 0, 3]
        line_id = self.editor.add_linestring(coords, {"name": "Closed geometry"})
        initial = self.editor.get_linestring(line_id)

        polygon_edit = self.execute("line_to_polygon", ("line", line_id))
        self.assertEqual(polygon_edit["target"], {"kind": "polygon", "id": line_id})
        self.assertTrue(polygon_edit["history"])
        self.assertFalse(self.editor.map.lineStringLayer.exists(line_id))

        line_edit = self.execute("polygon_to_line", ("polygon", line_id))
        self.assertEqual(line_edit["target"], {"kind": "line", "id": line_id})
        self.assertNotEqual(line_edit["history"], polygon_edit["history"])
        self.assertEqual(self.editor.get_linestring(line_id)["point_ids"],
                         [*initial["point_ids"], initial["point_ids"][0]])
        self.assertFalse(self.editor.map.polygonLayer.exists(line_id))

        with self.assertRaises(RuntimeError):
            self.restore(polygon_edit, "undo")
        self.assertEqual(self.editor.geometry_revision, line_edit["revision"])
        self.restore(line_edit, "undo")
        self.assertEqual([point.id for point in self.editor.map.polygonLayer[line_id]], initial["point_ids"])
        self.restore(polygon_edit, "undo")
        self.assertEqual(self.editor.get_linestring(line_id)["coords"], coords)
        self.assertFalse(self.editor.map.polygonLayer.exists(line_id))

        polygon_redo = self.restore(polygon_edit, "redo")
        self.assertEqual(polygon_redo["target"], polygon_edit["target"])
        self.assertEqual(dict(self.editor.map.polygonLayer[line_id].attributes)["name"], "Closed geometry")
        line_redo = self.restore(line_edit, "redo")
        self.assertEqual(line_redo["target"], line_edit["target"])
        self.assertEqual(self.editor.get_linestring(line_id)["coords"], [*coords, *coords[:3]])
        self.assertEqual(line_redo["revision"], line_edit["revision"] + 4)

    def test_area_reopens_with_same_native_bounds_and_shared_nodes(self):
        coords = [0, 10, 2, 0, 15, 2, 5, 15, 2, 5, 10, 2]
        line_id = self.editor.add_linestring(coords)
        points = self.editor.get_linestring(line_id)["point_ids"]

        edit = self.execute("create_area", ("line", line_id))
        area_id = edit["target"]["id"]
        self.assertEqual(edit["target"]["kind"], "area")
        cap_id = self.editor.map.areaLayer[area_id].outerBound[1].id

        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "map.json"
            self.editor.save_to_file(path)
            reopened = Lanelet2Service()
            reopened.load_from_file(path)

        area = reopened.map.areaLayer[area_id]
        self.assertEqual([bound.id for bound in area.outerBound], [line_id, cap_id])
        self.assertEqual([p.id for p in area.outerBoundPolygon()], [*points, points[0]])
        self.assertEqual(reopened.get_linestring(line_id)["coords"], coords)
        self.assertEqual([point.id for point in area.outerBound[1]], [points[-1], points[0]])

    def test_centerline_generation_only_changes_selected_lanes(self):
        first, second, third = [self.lane(offset) for offset in (0, 5, 10)]

        edit = self.execute("create_centerline", ("lanelet", third), ("lanelet", first))

        self.assertEqual(edit["report"]["generated"], 2)
        self.assertEqual([lane["id"] for lane in edit["report"]["lanes"]], [third, first])
        self.assertEqual(edit["report"]["revision"], edit["revision"])
        self.assertEqual({lane["revision"] for lane in edit["report"]["lanes"]}, {edit["revision"]})
        self.assertIsNone(self.editor.get_lanelet(second)["centerline"])
        first_center = self.editor.get_lanelet(first)["centerline"]
        self.assertEqual(first_center["source"], "generated")
        self.assertEqual(self.editor.get_lanelet(third)["centerline"]["source"], "generated")
        self.restore(edit, "undo")
        self.assertIsNone(self.editor.get_lanelet(first)["centerline"])
        self.assertIsNone(self.editor.get_lanelet(third)["centerline"])
        self.restore(edit, "redo")
        self.assertEqual(self.editor.get_lanelet(first)["centerline"], first_center)
        self.assertIsNone(self.editor.get_lanelet(second)["centerline"])

    def test_invalid_geometry_and_stale_revision_leave_the_live_map_unchanged(self):
        line_id = self.editor.add_linestring([0, 0, 0, 4, 3, 0, 0, 4, 0, 3, 0, 0])
        before = self.editor.export_snapshot()

        with self.assertRaises(ValueError):
            self.execute("line_to_polygon", ("line", line_id))
        self.assertEqual(self.editor.export_snapshot(), before)

        good_id = self.editor.add_linestring([0, 5, 0, 4, 5, 0, 4, 8, 0])
        edited = self.editor.export_snapshot()
        with self.assertRaises(RuntimeError):
            self.execute("line_to_polygon", ("line", good_id), revision=before["revision"])
        self.assertEqual(self.editor.export_snapshot(), edited)

    def test_native_export_and_opendrive_sidecar_retain_polygon_and_area(self):
        lane_id = self.lane(0)
        self.editor.put_hd_feature(RoadGroup(kind="road_group", lanelet_ids=[lane_id],
                                            reference_boundary_id=self.editor.get_lanelet(lane_id)["left_id"]))
        outline_id = self.editor.add_linestring([0, 8, 2, 0, 12, 2, 3, 12, 2, 3, 8, 2])
        poly_id = self.editor.add_linestring([5, 8, 2, 5, 12, 2, 8, 8, 2], {"name": "Triangle"})
        point_ids = self.editor.get_linestring(poly_id)["point_ids"]
        area_id = self.execute("create_area", ("line", outline_id))["target"]["id"]
        self.execute("line_to_polygon", ("line", poly_id))
        snapshot = self.editor.export_snapshot()

        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)
            prepared_osm = prepare_export(snapshot, "lanelet2")
            self.assertFalse(prepared_osm.report["blocked"], prepared_osm.report["items"])
            prepared_osm.write(path / "map.osm")
            reopened = load(str(path / "map.osm"), self.editor.projector)
            self.assertEqual([p.id for p in reopened.polygonLayer[poly_id]], point_ids)
            self.assertEqual(dict(reopened.polygonLayer[poly_id].attributes)["name"], "Triangle")
            self.assertIn(outline_id, {bound.id for bound in reopened.areaLayer[area_id].outerBound})

            prepared_xodr = prepare_export(snapshot, "opendrive")
            self.assertFalse(prepared_xodr.report["blocked"], prepared_xodr.report["items"])
            self.assertTrue(prepared_xodr.report["confirmation_required"])
            prepared_xodr.write(path / "map.xodr")
            save_report(prepared_xodr.report, path / "map.xodr.report.json")
            sidecar = json.loads((path / "map.xodr.report.json").read_text(encoding="utf-8"))

        self.assertEqual([p["id"] for p in sidecar["selection_polygons"]], [poly_id])
        self.assertEqual(sidecar["selection_polygons"][0]["point_ids"], point_ids)
        self.assertEqual([a["id"] for a in sidecar["selection_areas"]], [area_id])
        self.assertIn(outline_id, {bound["id"] for bound in sidecar["selection_areas"][0]["bounds"][0]})
        self.assertTrue({poly_id, area_id} <= {item.get("object_id") for item in sidecar["items"]
                                               if item["status"] == "sidecar"})

    def test_lanelet2_export_reopens_a_polygon_only_map(self):
        line_id = self.editor.add_linestring([0, 0, 2, 0, 4, 2, 3, 0, 3])
        point_ids = self.editor.get_linestring(line_id)["point_ids"]
        self.execute("line_to_polygon", ("line", line_id))

        prepared = prepare_export(self.editor.export_snapshot(), "lanelet2")

        self.assertFalse(prepared.report["blocked"], prepared.report["items"])
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "polygon.osm"
            prepared.write(path)
            reopened = load(str(path), self.editor.projector)
        self.assertEqual(len(reopened.laneletLayer), 0)
        self.assertEqual(len(reopened.polygonLayer), 1)
        self.assertEqual([p.id for p in reopened.polygonLayer[line_id]], point_ids)

    def test_delete_selection_is_atomic_and_undoable(self):
        service = Lanelet2Service()
        left = service.add_linestring([0, 4, 0, 10, 4, 0])
        right = service.add_linestring([0, 0, 0, 5, 0.2, 0, 10, 0, 0])
        lanelet = service.add_lanelet(left, right)
        standalone = service.add_linestring([1, 10, 0, 5, 10, 0, 5, 13, 0])
        revision = service.geometry_revision
        with self.assertRaisesRegex(ValueError, "引用"):
            execute_selection_command(service, "delete_selection", [
                {"kind": "line", "id": standalone}, {"kind": "line", "id": right},
            ], {}, revision)
        self.assertEqual(service.geometry_revision, revision)
        self.assertIsNotNone(service.get_linestring(standalone))
        middle = service.get_linestring(right)["point_ids"][1]
        deleted = execute_selection_command(service, "delete_selection", [{"kind": "point", "id": middle}], {}, revision)
        self.assertEqual(service.get_lanelet(lanelet)["right_coords"], [0, 0, 0, 10, 0, 0])
        self.assertFalse(service.map.pointLayer.exists(middle))
        restore_selection_command(service, deleted["history"], "undo", deleted["revision"])
        self.assertEqual(service.get_linestring(right)["point_ids"][1], middle)

    def test_can_delete_a_native_polygon_and_undo(self):
        service = Lanelet2Service()
        outline = service.add_linestring([0, 0, 1, 3, 0, 1, 0, 2, 1])
        polygon = execute_selection_command(service, "line_to_polygon",
                                            [{"kind": "line", "id": outline}], {}, service.geometry_revision)
        deleted = execute_selection_command(service, "delete_selection",
                                             [{"kind": "polygon", "id": outline}], {}, polygon["revision"])
        self.assertFalse(service.map.polygonLayer.exists(outline))
        restore_selection_command(service, deleted["history"], "undo", deleted["revision"])
        self.assertTrue(service.map.polygonLayer.exists(outline))
