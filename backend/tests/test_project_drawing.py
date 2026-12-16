from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lanelet2.core import TrafficLight, getId

from app.projects import ProjectCatalog
from app.lanelet2_service import Lanelet2Service


class ProjectDrawingTest(unittest.TestCase):
    def test_retry_after_lost_response_does_not_create_another_line(self):
        service = Lanelet2Service()
        coords = [0, 0, 0, 0, 12, 0]
        attrs = {'type': 'stop_line', 'subtype': 'solid'}
        request_id = 'b' * 32
        first = service.add_editor_linestring(coords, attrs, request_id=request_id)
        revision = service.geometry_revision
        second = service.add_editor_linestring(coords, attrs, request_id=request_id)
        self.assertEqual(second, first)
        self.assertEqual(service.geometry_revision, revision)
        self.assertEqual(len(service.map.lineStringLayer), 1)

    def test_legacy_binding_is_persistent_and_leaves_the_working_map_intact(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            projects, work, clouds = root / 'projects', root / 'map.json', root / 'clouds'
            work.write_bytes(b'original geometry')
            for name in ('one', 'two'):
                cloud = clouds / name
                cloud.mkdir(parents=True)
                for artifact in ('metadata.json', 'hierarchy.bin', 'octree.bin'):
                    (cloud / artifact).write_text('fixture')
            catalog = ProjectCatalog(projects, work, clouds)
            self.assertIsNone(catalog.get('default').pointcloud)
            self.assertEqual(catalog.bind_default('one').pointcloud, 'one')
            self.assertTrue(catalog.uses_cloud('one'))
            with self.assertRaises(RuntimeError):
                catalog.bind_default('two')
            restarted = ProjectCatalog(projects, work, clouds)
            self.assertEqual(restarted.get('default').pointcloud, 'one')
            self.assertEqual(restarted.get('default').map_file, work)
            self.assertEqual(work.read_bytes(), b'original geometry')

    def test_line_properties_preserve_geometry_and_shared_lane_reference(self):
        service = Lanelet2Service()
        left = service.add_linestring([0,0,0,0,12,0])
        right = service.add_linestring([3,0,0,3,12,0])
        lane = service.add_lanelet(left, right)
        before = service.get_linestring(left)
        result = service.update_line_properties(left, 'road_border', 'solid', ['road','lane'])
        self.assertEqual(result['id'], left)
        self.assertEqual(result['coords'], before['coords'])
        self.assertEqual(result['attributes']['boundary_roles'], 'lane,road')
        self.assertEqual(service.get_lanelet(lane)['left_id'], left)
        with self.assertRaises(ValueError):
            service.update_line_properties(left, 'stop_line', 'solid', [])
        self.assertEqual(service.get_linestring(left), result)

    def test_native_traffic_rule_prevents_retyping_its_stop_line(self):
        service = Lanelet2Service()
        line_id = service.add_linestring([0, 0, 0, 0, 12, 0], {'type': 'stop_line'})
        line = service.map.lineStringLayer[line_id]
        service.map.add(TrafficLight(getId(), {}, [line], line))
        with self.assertRaisesRegex(ValueError, '原生交通规则'):
            service.update_line_properties(line_id, 'line_thin', 'solid', ['lane'])
        self.assertEqual(service.get_linestring(line_id)['attributes']['type'], 'stop_line')
