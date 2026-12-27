# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Audit 5, display pages (2026-12-14):

1. the move page refuses jog / home / motors off while a job or script of the display runs, not only while
   printing; a forced jog goes out only with nothing ahead of it in Klipper
2. the tool map is reset after a failed start only when Moonraker refused it (not on a timeout or a lost connection)
3. a broken preview image leaves an empty preview, the job page is still drawn

py -3 -m pytest tests/test_display1_audit5_fix.py"""
import asyncio
import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_ownpanel import AMS_STATE, drain, settle                  # noqa: E402
import test_ownpages as tp                                           # noqa: E402
import test_print_feedback as pf                                     # noqa: E402


# -- 1. the move page while something else runs -------------------------------------------------------------------
class TestMoveWhileAJobRuns(tp.Base):
    page = 'move'

    def homed(self):
        self.s.state['toolhead']['homed_axes'] = 'xyz'

    def refused(self, key):
        self.s.mr.calls[:] = []
        self.s.handle(key)
        settle()
        return self.scripts() == [] and 'page confirm' in drain(self.panel)

    def test_each_job_flag_refuses_every_motion_tap(self):
        self.homed()
        for attr, value in (('calib_job', 'mesh'), ('zt_run', True), ('ams_job', 'load'), ('fil_job', 'load'),
                            ('gcode_jobs', 1)):
            setattr(self.s, attr, value)
            for key in ('move:jog z -1', 'move:jog x 1', 'move:home all', 'move:home xy', 'move:off'):
                self.panel.page_detected(tp.own_hmi.PAGES['move'])
                self.assertTrue(self.refused(key), (attr, key))
            setattr(self.s, attr, 0 if attr == 'gcode_jobs' else None if attr != 'zt_run' else False)

    def test_a_display_script_on_its_way_counts_until_it_ends(self):
        self.homed()
        gate = asyncio.Event()
        calls = self.s.mr.calls

        async def call(method, params=None, timeout=10):
            calls.append((method, params))
            if method == 'printer.gcode.script' and params['script'] == 'BELT_TENSION':
                await gate.wait()
            return {}
        self.s.mr.call = call
        task = self.s.spawn(self.s.gcode('BELT_TENSION'))
        settle()
        self.assertEqual(self.s.gcode_jobs, 1)
        self.assertTrue(self.refused('move:jog y 1'))
        gate.set()
        settle()
        self.assertTrue(task.done())
        self.assertEqual(self.s.gcode_jobs, 0)
        self.panel.page_detected(tp.own_hmi.PAGES['move'])
        self.s.mr.calls[:] = []
        self.s.handle('move:jog y 1')
        settle()
        self.assertEqual(self.scripts(), ['G91\nG1 Y10 F6000\nG90'])

    def test_a_failing_script_does_not_leave_the_count_up(self):
        async def call(method, params=None, timeout=10):
            raise RuntimeError('Must home axis first')
        self.s.mr.call = call
        with self.assertRaises(RuntimeError):
            asyncio.get_event_loop().run_until_complete(self.s.gcode('G1 X5'))
        self.assertEqual(self.s.gcode_jobs, 0)

    def test_a_jog_may_follow_a_jog(self):
        self.homed()
        self.s.mv_inflight = 1                                   # the move page's own last jog is on its way
        self.s.handle('move:jog x 1')
        settle()
        self.assertEqual(self.scripts(), ['G91\nG1 X10 F6000\nG90'])

    def forced(self):
        self.s.handle('move:force')
        drain(self.panel)
        self.s.handle('confirm:yes')
        settle()
        self.assertTrue(self.s.mv_force)
        self.panel.page_detected(tp.own_hmi.PAGES['move'])
        drain(self.panel)
        self.s.mr.calls[:] = []

    def test_forced_jog_refused_behind_a_home_on_its_way(self):
        self.forced()
        self.s.mv_inflight = 1                                   # a G28 tapped a moment ago, not done yet
        self.assertTrue(self.refused('move:jog z -1'))

    def test_forced_jog_refused_while_klipper_is_busy(self):
        self.forced()
        self.s.state['idle_timeout'] = {'state': 'Printing'}      # a macro from the web page, a home, heating
        self.assertTrue(self.refused('move:jog z -1'))

    def test_forced_jog_with_nothing_ahead_still_goes(self):
        self.forced()
        self.s.state['idle_timeout'] = {'state': 'Ready'}
        self.s.handle('move:jog z -1')
        settle()
        self.assertEqual(len(self.scripts()), 1)
        self.assertTrue(self.scripts()[0].startswith('SET_KINEMATIC_POSITION Z='))


# -- 2. the tool map after a failed start --------------------------------------------------------------------------
class TestMapAfterAFailedStart(pf.Base):
    def start(self, err):
        self.s.state['print_stats']['state'] = 'standby'
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=True)
        self.s.open_job('two.gcode', {'filament_colors': ['#FF0000', '#00FF00'], 'filament_type': 'PLA;PETG'})
        self.error['printer.print.start'] = err
        self.s.handle('job:start')
        settle()
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_a_lost_connection_keeps_the_map(self):
        # the start may have reached Klipper before Moonraker went away: its map must stay
        self.assertEqual(self.start(ConnectionError('moonraker disconnected')), ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])

    def test_a_refusal_still_resets_it(self):
        self.assertEqual(self.start(RuntimeError('File not found')),
                         ['ARCO_AMS_MAP RESET=1 T0=1 T1=2', 'ARCO_AMS_MAP RESET=1'])

    def test_any_other_error_keeps_it(self):
        self.assertEqual(self.start(OSError('broken pipe')), ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])


# -- 3. a broken preview image -------------------------------------------------------------------------------------
def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)


def png(ctype=2, plte=True, cut=None):
    w = h = 8
    bpp = 3 if ctype == 2 else 1
    raw = b''.join(b'\x00' + b'\x10' * (w * bpp) for _ in range(h))
    out = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ctype, 0, 0, 0))
    if ctype == 3 and plte:
        out += chunk(b'PLTE', b'\x10\x20\x30' * 16)
    out += chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    return out[:cut] if cut else out


class TestBrokenPreview(pf.Base):
    def test_broken_images_give_an_empty_preview(self):
        from arcoscreen import thumb
        cases = {'cut header': png(cut=20), 'cut data': png()[:40] + b'\x00' * 30,
                 'palette without PLTE': png(ctype=3, plte=False)}
        orig = thumb.from_gcode
        try:
            for name, data in cases.items():
                thumb.from_gcode = lambda path, size, data=data: data
                self.s.pr_thumb = {}
                self.assertEqual(self.s.thumb_commands('x.gcode', {}), [], name)
        finally:
            thumb.from_gcode = orig

    def test_a_width_that_is_no_number(self):
        self.s.pr_thumb = {}
        meta = {'thumbnails': [{'width': 'abc', 'height': 32, 'relative_path': '.thumbs/x.png'}]}
        self.assertEqual(self.s.thumb_commands('x.gcode', meta), [])


if __name__ == '__main__':
    unittest.main()
