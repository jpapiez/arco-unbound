"""Home's AMS tile on a printer without an AMS (2026-12-14). [arco_ams] stays in printer.cfg on every printer, so the
display always has the object: the tile goes by the driver's `connected`, not by the object. Not connected: the "No
AMS" hint, no red circle. Connected and answering: the slot circles as before. Not known yet (no object list, Klipper
not ready, no status frame): grey circles and no hint, so it does not flash up on a printer with an AMS.
py tests/test_home_without_ams.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi                                              # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen                     # noqa: E402

COL = own_hmi.PICTURES['colours'][0]
CENTRES = (112, 176, 240, 304)
HINT = 't_noams.txt="No AMS – single-colour printing"'


def fills(cmds):
    """the fill colour of each of the four slot circles drawn, in order (the inner 22 px circle)"""
    return [int(c.split(',')[-1]) for c in cmds if c.startswith('cirs ') and ',428,22,' in c]


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.s.objects = ['extruder', 'arco_ams']
        self.s.ams_obj = 'arco_ams'
        self.s.klippy = 'ready'
        self.panel.page_detected(own_hmi.PAGES['settings'])
        drain(self.panel)

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['settings'])
        drain(self.panel)
        self.panel.page_detected(own_hmi.PAGES['home'])
        return drain(self.panel)


class NotConnected(Base):
    def test_hint_and_no_red_circle(self):
        """the section is there, the AMS is not: the hint, and no circle at all (it lies over them)"""
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=False, responsive=False, slots=[False] * 4, loaded=None)
        cmds = self.home()
        self.assertIn('vis t_noams,1', cmds)
        self.assertIn(HINT, cmds)
        self.assertEqual(fills(cmds), [])
        self.assertNotIn(COL['danger'], fills(cmds))
        self.assertEqual(self.s.home_ams_look(), 'none')


class Connected(Base):
    def test_circles_as_before_and_no_hint(self):
        self.s.state['arco_ams'] = dict(AMS_STATE, slots=[True, False, True, False], loaded=None)
        cmds = self.home()
        self.assertIn('vis t_noams,0', cmds)
        self.assertNotIn(HINT, cmds)
        self.assertEqual(fills(cmds), [COL['ok'], COL['danger'], COL['ok'], COL['danger']])
        for k, x in enumerate(CENTRES):
            self.assertIn('cirs %d,428,22,%d' % (x, (COL['ok'], COL['danger'])[k % 2]), cmds)


class FollowsTheAms(Base):
    def test_unplugged_and_plugged_in_again(self):
        """the AMS switched off while the printer runs and back on: the page follows without a restart"""
        self.s.state['arco_ams'] = dict(AMS_STATE, slots=[True, False, True, False], loaded=None)
        self.home()
        self.s.merge({'arco_ams': {'connected': False, 'responsive': False, 'slots': [False] * 4}})
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,1', cmds)
        self.assertIn(HINT, cmds)
        self.assertEqual(fills(cmds), [])
        # plugged in: the port opens first, the slots come with the first status frame
        self.s.merge({'arco_ams': {'connected': True}})
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,0', cmds)
        self.assertEqual(fills(cmds), [COL['dim']] * 4)              # not known yet: grey, not red
        self.s.merge({'arco_ams': {'responsive': True, 'slots': [True, False, True, False]}})
        cmds = drain(self.panel)
        self.assertNotIn('vis t_noams,1', cmds)
        self.assertEqual(fills(cmds), [COL['ok'], COL['danger'], COL['ok'], COL['danger']])
        # and off again, then the same slots back: drawn again (the hint had covered them)
        self.s.merge({'arco_ams': {'connected': False, 'responsive': False}})
        self.assertIn('vis t_noams,1', drain(self.panel))
        self.s.merge({'arco_ams': {'connected': True, 'responsive': True}})
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,0', cmds)
        self.assertEqual(fills(cmds), [COL['ok'], COL['danger'], COL['ok'], COL['danger']])
        self.assertLess(cmds.index('vis t_noams,0'), [i for i, c in enumerate(cmds) if c.startswith('cirs ')][0])


class NoObject(Base):
    def test_no_section_as_before(self):
        """printer.cfg really without [arco_ams]: the hint, no circles"""
        self.s.objects = ['extruder']
        self.s.ams_obj = None
        cmds = self.home()
        self.assertIn('vis t_noams,1', cmds)
        self.assertIn(HINT, cmds)
        self.assertEqual(fills(cmds), [])


class NotKnownYet(Base):
    def test_before_the_object_list(self):
        """the display just started, Klipper's objects not read: neither hint nor circles"""
        self.s.objects = []
        self.s.ams_obj = None
        self.s.klippy = None
        cmds = self.home()
        self.assertNotIn('vis t_noams,1', cmds)
        self.assertNotIn(HINT, cmds)
        self.assertEqual(fills(cmds), [])
        self.assertEqual(self.s.home_ams_look(), 'unknown')

    def test_object_but_no_status_yet(self):
        """subscribed, the driver's status not in: grey circles, no hint"""
        self.s.state.pop('arco_ams', None)
        cmds = self.home()
        self.assertNotIn('vis t_noams,1', cmds)
        self.assertEqual(fills(cmds), [COL['dim']] * 4)

    def test_port_open_no_frame_yet(self):
        """connected but no status frame: the slots would all read empty -- grey, not red"""
        self.s.state['arco_ams'] = dict(AMS_STATE, responsive=False, slots=[False] * 4, loaded=None)
        cmds = self.home()
        self.assertNotIn('vis t_noams,1', cmds)
        self.assertEqual(fills(cmds), [COL['dim']] * 4)

    def test_klipper_not_ready(self):
        """starting, error, shutdown, disconnected: the status held is stale (a shutdown closes the port) -- no
        hint, grey circles; ready again with the AMS there: the colours"""
        for state in ('startup', 'error', 'shutdown', 'disconnected', 'offline', None):
            self.s.klippy = state
            self.s.state['arco_ams'] = dict(AMS_STATE, connected=False, responsive=False)
            cmds = self.home()
            self.assertNotIn('vis t_noams,1', cmds, state)
            self.assertEqual(fills(cmds), [COL['dim']] * 4, state)
        self.s.klippy = 'ready'
        self.s.merge({'arco_ams': dict(AMS_STATE, slots=[True, False, True, False], loaded=None)})
        cmds = drain(self.panel)
        self.assertEqual(fills(cmds), [COL['ok'], COL['danger'], COL['ok'], COL['danger']])


if __name__ == '__main__':
    unittest.main()
