"""Offline tests for the result page (arcoscreen/ownviews.py, arcoscreen/views.py).   py tests/test_ownviews.py"""
import asyncio
import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, views                          # noqa: E402
from test_ownpanel import drain, make_screen, settle           # noqa: E402


def write_shaper_csv(path, peak=52.0):
    with open(path, 'w') as f:
        f.write('freq,psd_x,psd_y,psd_z,psd_xyz,zv(59.0),mzv(53.8)\n')
        for i in range(0, 271):
            fr = 5 + i * 0.5
            psd = 1e3 / (1 + ((fr - peak) / 4.0) ** 2)
            resp = min(1.0, abs(math.sin(fr / 30.0)))
            f.write('%.1f,%.3f,%.3f,%.3f,%.3f,%.4f,%.4f\n' % (fr, psd, psd / 3, psd / 9, psd, resp, resp * 0.8))


class Views(unittest.TestCase):
    def test_heatmap_cells_and_values(self):
        cmds = views.heatmap([[0.1, 0.0], [-0.1, 0.05]], 0, 0, 200, 100, 65535)
        fills = [c for c in cmds if c.startswith('fill')]
        self.assertEqual(len(fills), 4)
        self.assertIn('xstr 0,0,97,47,4,65535,0,1,1,3,"-0.10"', cmds)      # back row (second probed row) on top
        self.assertEqual(views.mesh_stats([[0.1, 0.0], [-0.1, 0.05]]), (-0.1, 0.1, 0.2))

    def test_colour_scale_ends(self):
        self.assertEqual(views.scale_colour(-1), views.rgb565(0, 110, 255))
        self.assertEqual(views.scale_colour(1), views.rgb565(255, 60, 40))

    def test_graph_and_csv(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, 'calibration_data_x_20261109_110000.csv')
        write_shaper_csv(path)
        data = views.parse_shaper_csv(path)
        self.assertEqual(sorted(data['shapers']), ['mzv', 'zv'])
        self.assertEqual(len(data['freq']), 271)
        cols = {'accent_hi': 1, 'ok': 2, 'muted': 3, 'card_line': 4, 'danger_hi': 5}
        cmds = views.shaper_graph(data, 'mzv', 53.8, 80, 60, 704, 160, cols, 'X: MZV 53.8 Hz')
        self.assertTrue(any(c.endswith(',5') and c.startswith('line') for c in cmds))      # the marker
        self.assertEqual(views.newest_csv('x', tmp), path)
        self.assertIsNone(views.newest_csv('y', tmp))

    def test_screws_and_turns(self):
        self.assertEqual(views.turn_minutes('CW 01:05'), 65)
        cols = {'deep': 1, 'accent_hi': 2, 'ok': 3, 'danger_hi': 4, 'text': 5}
        cmds = views.screws([{'x': 10, 'y': 10, 'base': True, 'label': 'reference'},
                             {'x': 290, 'y': 10, 'turn': 'CW 00:30', 'label': 'CW 00:30'}],
                            (0, 0, 300, 300), 0, 0, 300, 300, cols)
        self.assertIn('cirs 10,290,14,2', cmds)
        self.assertIn('cirs 290,290,14,4', cmds)


class ResultPage(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.state['print_stats'] = {'state': 'standby'}
        self.s.state['toolhead'] = {'axis_minimum': [0, 0, 0, 0], 'axis_maximum': [300, 300, 300, 0]}
        self.panel.page_detected(own_hmi.PAGES['calib'])
        drain(self.panel)

    def run_job(self, tile, responses):
        s = self.s

        async def call(method, params=None, timeout=10):
            s.mr.calls.append((method, params))
            if method == 'printer.gcode.script':
                for line in responses:
                    s.calib_response(line)
                    s.view_response(line)
            if method == 'printer.objects.query':
                return {'status': {'bed_mesh': {'probed_matrix': [[0.02, -0.03], [0.05, 0.0]],
                                                'profile_name': 'default'}}}
            return {}
        s.mr.call = call
        s.handle('calib:' + tile)
        s.handle('confirm:yes')
        settle()
        self.assertIn('page view', drain(self.panel))
        self.panel.page_detected(own_hmi.PAGES['view'])
        s.handle('view:open')
        settle()
        settle()
        return drain(self.panel)

    def test_mesh_view(self):
        cmds = self.run_job('mesh', [])
        self.assertIn('t_vtitle.txt="Bed mesh"', cmds)
        self.assertIn('t_vinfo.txt="Range 0.080 mm\\rmin -0.030 · max +0.050"', cmds)
        self.assertIn('b_va.txt="Save"', cmds)
        self.assertEqual(len([c for c in cmds if c.startswith('fill')]), 4)
        self.s.handle('view:a')
        self.assertIn('t_title.txt="Save the result?"', drain(self.panel))

    def test_shaper_view_both_axes(self):
        px, py = os.path.join(self.tmp, 'calibration_data_x_1.csv'), os.path.join(self.tmp, 'calibration_data_y_1.csv')
        write_shaper_csv(px, 52)
        write_shaper_csv(py, 41)
        cmds = self.run_job('shaper', [
            "Fitted shaper 'mzv' frequency = 53.8 Hz (vibrations = 2.1%, smoothing ~= 0.067)",
            "To avoid too much smoothing with 'mzv', suggested max_accel <= 6500 mm/sec^2",
            'Shaper calibration data written to %s file' % px,
            'Recommended shaper_type_x = mzv, shaper_freq_x = 53.8 Hz',
            "Fitted shaper 'ei' frequency = 41.2 Hz (vibrations = 1.0%, smoothing ~= 0.1)",
            'Shaper calibration data written to %s file' % py,
            'Recommended shaper_type_y = ei, shaper_freq_y = 41.2 Hz'])
        self.assertIn('t_vinfo.txt="Peak: resonance\\rgreen: with the shaper · red: frequency"', cmds)
        self.assertIn('xstr 86,62,692,26,4,%d,0,0,0,3,"X: MZV 53.8 Hz · vibrations 2.1 %% · max accel 6500 mm/s²"'
                      % own_hmi.PICTURES['colours'][0]['muted'],
                      cmds)
        self.assertTrue(any(c.endswith('"Y: EI 41.2 Hz"') for c in cmds))
        lines = [c for c in cmds if c.startswith('line')]
        self.assertTrue(100 < len(lines) < 600, len(lines))

    def test_pid_view(self):
        cmds = self.run_job('pid', ['PID parameters: pid_Kp=22.865 pid_Ki=1.325 pid_Kd=98.643'])
        self.assertIn('xstr 80,100,704,70,0,65535,0,1,1,3,"Kp 22.865"', cmds)

    def test_screws_view_and_again(self):
        cmds = self.run_job('screws', ['// front left (base) : x=10.0, y=10.0, z=2.48750',
                                       '// front right : x=290.0, y=10.0, z=2.52500 : adjust CW 00:18'])
        self.assertEqual(len([c for c in cmds if c.startswith('cirs')]), 2)
        self.assertIn('b_va.txt="Measure again"', cmds)
        self.s.handle('view:a')
        self.assertIn('t_title.txt="Check the bed screws?"', drain(self.panel))

    def test_close_goes_back(self):
        self.run_job('pid', [])
        self.s.handle('view:b')
        self.assertIn('page calib', drain(self.panel))


if __name__ == '__main__':
    unittest.main()
