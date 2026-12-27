"""Offline tests for the maintenance page actions (arcoscreen/ownmaint.py) through the real panel path: a tap on
a choice button arrives as a touch frame and runs on_choice(index) as a task.   py tests/test_ownmaint.py"""
import asyncio
import logging
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi                                   # noqa: E402
from arcoscreen.tjc import Frame                                 # noqa: E402
from test_ownpanel import drain, make_screen, settle             # noqa: E402


class IdlerChoice(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.panel_fw, self.s.klippy = '0.6.7', 'ready'
        self.s.state['print_stats'] = {'state': 'standby'}
        self.panel.page_detected(own_hmi.PAGES['maint'])
        drain(self.panel)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def tap(self, i):
        x, y, w, h = self.s.confirm_choice_boxes()[i]
        self.s.on_frame(Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()

    def test_tapping_a_side_starts_the_idler_job(self):
        """on_choice must be a coroutine function: the tap spawns what it returns (a plain function returning
        None made the spawn raise TypeError, so the idler question did nothing)"""
        self.s.handle('maint:run idlers')
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        self.assertEqual(len(self.s.confirm_choices[0]), 2)            # left / right
        with self.assertLogs('arcoscreen', level='WARNING') as logs:
            logging.getLogger('arcoscreen').warning('marker')          # assertLogs needs at least one record
            self.tap(1)
        self.assertEqual([r.getMessage() for r in logs.records], ['marker'])   # no "task failed"
        self.assertIn('CLEAN_IDLERS SIDE=right', self.scripts())
        self.assertEqual(self.s.idler_job['side'], 'right')
        self.assertIn('Side: Right', self.panel.desired.get(('confirm', 't_body', 'txt'), ''))


if __name__ == '__main__':
    unittest.main()
