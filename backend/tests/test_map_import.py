import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.lanelet2_service import Lanelet2Service
from app.map_export import prepare_export
from app.map_import import Candidates, prepare
from app.map_resources import pcd_index, portable_config, read_trajectory, trajectory, write_json
from test_map_export_formats import export_fixture


FRAME = {'lat': 23, 'lon': 114, 'alt': 0, 'confirmed': True, 'projector': 'utm'}
ARC = b'''<OpenDRIVE><header revMajor="1" revMinor="7"/><road id="arc" length="30" junction="-1">
<planView><geometry s="0" x="0" y="0" hdg="0" length="30"><arc curvature="0.04"/></geometry></planView>
<elevationProfile><elevation s="0" a="2" b="0.2" c="0" d="0"/></elevationProfile>
<lanes><laneSection s="0"><right><lane id="-1" type="driving"><width sOffset="0" a="3" b="0.02" c="0" d="0"/></lane>
<lane id="-2" type="driving"><width sOffset="0" a="2" b="0" c="0" d="0"/></lane></right></laneSection></lanes>
</road></OpenDRIVE>'''


class MapImportTest(unittest.TestCase):
    def test_exported_opendrive_readback_retains_explicit_topology_and_rules(self):
        original, _ = export_fixture()
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'source.xodr'
            exported = prepare_export(original.export_snapshot(), 'opendrive')
            exported.write(file)
            service, report = prepare(file.read_bytes(), 'opendrive', FRAME)
            again = prepare_export(service.export_snapshot(), 'opendrive')
            self.assertFalse(again.report['blocked'], again.report['items'])
        self.assertEqual(report['counts']['lanelets'], 5)
        self.assertLessEqual(report['max_plan_error_m'], .10)
        features = service.list_hd_features()
        [junction] = [feature for feature in features if feature['kind'] == 'junction']
        [connection] = junction['connections']
        self.assertTrue(connection['allowed'])
        incoming = connection['incoming_id']
        self.assertEqual(service.get_lanelet_relations(incoming)['successor'], [connection['connecting_id']])
        self.assertEqual(service.get_lanelet_relations(connection['connecting_id'])['successor'], [connection['outgoing_id']])
        self.assertEqual([service.effective_speed(incoming, s, 'forward')['kmh'] for s in (1, 7, 14)], [60, 40, 60])
        controls = [feature for feature in features if feature['kind'] == 'signal_control']
        self.assertEqual(len(controls), 2)
        [motor] = [feature for feature in controls if feature['lanelet_ids']]
        self.assertEqual(motor['lanelet_ids'], [incoming])
        self.assertGreater(motor['stop_line_id'], 0)
        ending_lanes = set(service.get_lanelet_relations(connection['connecting_id'])['successor'])
        for lane in service.list_lanelets():
            if lane['id'] not in {incoming, connection['connecting_id'], connection['outgoing_id']}:
                self.assertNotIn(lane['id'], ending_lanes)

    def test_arc_profile_has_shared_line_and_measured_sub_tenth_meter_error(self):
        service, report = prepare(ARC, 'opendrive', FRAME)
        first, second = sorted(service.list_lanelets(), key=lambda lane: lane['id'])
        self.assertEqual(first['right_id'], second['left_id'])
        coords = service.get_linestring(second['right_id'])['coords']
        points = list(zip(coords[::3], coords[1::3], coords[2::3]))
        self.assertAlmostEqual(points[0][2], 2)
        self.assertAlmostEqual(points[-1][2], 8)
        self.assertLessEqual(report['max_plan_error_m'], .10)
        for i in range(301):
            s = i / 10
            theta = .04*s
            width = 5 + .02*s
            expected = ((25+width)*math.sin(theta), 25-(25+width)*math.cos(theta))
            self.assertLessEqual(min(distance_to_segment(expected, a, b) for a,b in zip(points, points[1:])), .10)
        invalid = ARC.replace(b'<arc curvature="0.04"/>', b'<spiral curvStart="0" curvEnd="0.04"/>')
        with self.assertRaisesRegex(ValueError, 'arc.*不支持'):
            prepare(invalid, 'opendrive', FRAME)

    def test_cancel_expire_conflict_save_failure_and_backup(self):
        current = Lanelet2Service(23, 114, 0)
        line = current.add_linestring([0, 0, 1, 5, 0, 1])
        candidate, _ = prepare(ARC, 'opendrive', FRAME)
        pending = Candidates()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'map.json'
            current.save_to_file(path)
            before = path.read_bytes()
            self.assertFalse(current.has_unsaved_edits(path))
            cancelled, _ = pending.put('one', current.geometry_revision, candidate)
            with self.assertRaises(KeyError):
                pending.cancel('two', cancelled)
            pending.cancel('one', cancelled)
            with self.assertRaises(KeyError):
                pending.accept('one', cancelled, current, path, 'replace')
            with patch('app.map_import.time.time', return_value=10):
                expired, _ = pending.put('one', current.geometry_revision, candidate)
            with self.assertRaises(KeyError):
                pending.accept('one', expired, current, path, 'replace')
            stale, _ = pending.put('one', current.geometry_revision, candidate)
            current.add_linestring([0, 2, 1, 5, 2, 1])
            with self.assertRaisesRegex(RuntimeError, '版本已变化'):
                pending.accept('one', stale, current, path, 'discard')
            token, _ = pending.put('one', current.geometry_revision, candidate)
            with self.assertRaisesRegex(ValueError, '未保存'):
                pending.accept('one', token, current, path, 'replace')
            with patch.object(candidate, 'save_to_file', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    pending.accept('one', token, current, path, 'discard')
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(len(current.list_linestrings()), 2)
            backup = path.with_name('backup.json')
            pending.accept('one', token, current, path, 'save', backup)
            self.assertFalse(current.has_unsaved_edits(path))
            self.assertEqual(len(current.list_lanelets()), 2)
            saved = json.loads(backup.read_text())
            self.assertIn(line, {item['id'] for item in saved['linestrings']})
            self.assertEqual(len(saved['linestrings']), 2)
            restored = Lanelet2Service()
            restored.load_from_file(path)
            self.assertEqual(len(restored.list_lanelets()), 2)

    def test_browser_osm_candidate_keeps_native_signal_and_shared_boundary(self):
        from lanelet2.core import TrafficLight, getId

        sample = Lanelet2Service(23, 114, 0)
        bounds = [sample.add_linestring([x,0,0,x,12,0]) for x in (0,3.5,7)]
        first = sample.add_lanelet(bounds[0],bounds[1])
        second = sample.add_lanelet(bounds[1],bounds[2])
        bar = sample.add_linestring([0,10,0,3.5,10,0])
        lamp = sample.add_linestring([0,10,3,0,10.4,3])
        native = TrafficLight(getId(), {}, [sample.map.lineStringLayer[lamp]], sample.map.lineStringLayer[bar])
        sample.map.laneletLayer[first].addRegulatoryElement(native)
        sample.map.add(native)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)/'fixture.osm'
            sample.export_osm(target)
            current, report = prepare(target.read_bytes(),'lanelet2',FRAME)
            self.assertEqual(report['counts']['regulatory_elements'], 1)
            self.assertEqual(current.get_lanelet(first)['right_id'], current.get_lanelet(second)['left_id'])
            self.assertEqual(current.map.laneletLayer[first].trafficLights()[0].stopLine.id, bar)
            saved = target.with_suffix('.json')
            current.save_to_file(saved)
            current.load_from_file(saved)
            self.assertEqual(current.map.laneletLayer[first].trafficLights()[0].id, native.id)


def distance_to_segment(point, first, second):
    dx,dy = second[0]-first[0],second[1]-first[1]
    fraction = max(0,min(1,((point[0]-first[0])*dx + (point[1]-first[1])*dy)/(dx*dx+dy*dy)))
    return math.dist(point,(first[0]+dx*fraction,first[1]+dy*fraction))


class MapResourceTest(unittest.TestCase):
    def test_trajectory_persists_order_timestamps_and_rejects_invalid_points(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = trajectory(b'x,y,z,timestamp\n3,1,0,time-A\n1,4,9,time-B\n', 'path.csv')
            write_json(root/'trajectories'/f'{data["id"]}.json', data)
            self.assertEqual(read_trajectory(root,data['id']), data)
            self.assertEqual(data['timestamps'], ['time-A','time-B'])
            self.assertEqual(data['coordinates'][0], [3,1,0])
        with self.assertRaisesRegex(ValueError, '第 2 行'):
            trajectory(b'x,y,z\n3,Inf,0\n2,3,4','path.csv')

    def test_metadata_distinguishes_matches_missing_tiles_and_conflicting_cells(self):
        base = b'x_resolution: 20\ny_resolution: 20\na.pcd: [0, 0]\nb.pcd: [1, 0]\n'
        self.assertEqual(pcd_index(base,'cloud',{'a.pcd','b.pcd'})['counts'], {'matched':2,'missing':0,'conflict':0})
        self.assertEqual(pcd_index(base,'cloud',{'a.pcd'})['counts'], {'matched':1,'missing':1,'conflict':0})
        duplicate = pcd_index(base+b'a.pcd: [2, 0]\nc.pcd: [1, 0]\n','cloud',{'a.pcd'})
        self.assertEqual(duplicate['counts']['conflict'], 4)

    def test_portable_config_excludes_location_credentials_and_raw_layers(self):
        service = Lanelet2Service(23,114,0)
        layers = [{'id':'satellite','kind':'satellite','name':'卫星影像','attribution':'公开署名',
                   'template':'https://user:secret@10.0.0.2/{z}/{x}/{y}', 'data':'/tmp/private.pcd'}]
        config = portable_config(service,layers,{'satellite':True},None,False)
        self.assertEqual(config['version'],1)
        self.assertEqual(config['layers'][0],{'id':'satellite','kind':'satellite','name':'卫星影像','attribution':'公开署名','visible':True})
        self.assertNotRegex(json.dumps(config),r'secret|10\.0\.0\.2|/tmp|\.pcd')
        service.origin_confirmed = False
        with self.assertRaisesRegex(ValueError, 'Setting'):
            portable_config(service,layers,{},None,False)
