# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Audit 5, the remaining AMS driver findings (2026-12-14):

B1    the work mode does not outlive its job: reset at the end of every job (also without the filament watch), and a
      P0 outside a job is dropped before the next one
B2    a +PAUSE in a pause promises the refeed only in an AMS job (work mode 1 / 2); mode 0 says that RESUME does not
B4    the advice after a second failed change: a released port, an unknown slot and a lost home get their own words
B6    the cold check follows the configured min_extrude_temp
A5-3  a tool map that no print used is dropped after MAP_STALE s
A5-4  a load by hand whose purge fails gives the fans back

py -3 -m pytest tests/test_arco_ams_audit5_rest.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import test_arco_ams_motion as tm                                     # noqa: E402
import test_arco_ams_resume_change as rc                              # noqa: E402
from test_arco_ams_single_colour_slot import single_rig               # noqa: E402
import arco_ams                                                       # noqa: E402
from arco_ams import motion                                           # noqa: E402

WAY_OUT = ', or load another slot first (AMS page on the display, or T<n>)'
PROMISE = 'RESUME will feed the slot again first'
HONEST = ('arco_ams: the AMS reported +PAUSE:7 for slot 1 while the print is paused - this print set no AMS work mode '
          '(P0 M1 / M2), so RESUME does not feed the slot again. Check that the filament still reaches the toolhead '
          'before resuming')


def tick(rig, state=None, n=1, step=1.):
    if state:
        rig.printer.print_stats.state = state
    for _ in range(n):
        rig.reactor.t += step
        rig.ams._z_tick(rig.reactor.t)


def cleared(rig):
    rig.gcode.scripts[:] = []
    rig.gcode.out[:] = []
    del rig.sent[:]


def hands(rig):
    """what on the wire cuts away or pulls back a slot (H, G)"""
    return [t for t in rig.wire() if t[:1] in ('H', 'G')]


# -- B1: the work mode ends with its job ---------------------------------------------------------------------------
class TestWorkModeEndsWithTheJob(unittest.TestCase):
    def next_job_t1(self, rig):
        """a print from a profile without the kit's start G-code (no P0): its T1 means slot 2"""
        tick(rig, 'printing')
        cleared(rig)
        rig.gcode.run('T1')
        return rig.ams.motion.loaded

    def test_the_end_of_a_job_resets_it_without_the_filament_watch(self):
        rig, pr = single_rig(loaded=3, mode=2)
        rig.ams.watch.stop()                              # runout_watch off, or no sensor pin
        tick(rig, 'printing', 2)
        tick(rig, 'complete')
        self.assertEqual(rig.ams.watch.mode, 0)
        self.assertEqual(self.next_job_t1(rig), 2)
        self.assertIn('H3', rig.wire())
        self.assertFalse(any('single-colour print' in o for o in rig.gcode.out), rig.gcode.out)

    def test_each_end_of_a_job(self):
        for state in ('complete', 'cancelled', 'error'):
            rig, pr = single_rig(loaded=3, mode=2)
            rig.ams.watch.stop()
            tick(rig, 'printing')
            tick(rig, state)
            self.assertEqual(rig.ams.watch.mode, 0, state)

    def test_a_p0_at_idle_is_dropped_at_the_next_look(self):
        rig, pr = single_rig(loaded=3, mode=0)
        rig.ams.watch.stop()
        rig.printer.print_stats.state = 'standby'
        rig.gcode.run('P0', M='2')                        # UNBOUND_PRINT_START typed at idle
        self.assertEqual(rig.ams.watch.mode, 2)
        tick(rig)
        self.assertEqual(rig.ams.watch.mode, 0)
        self.assertEqual(self.next_job_t1(rig), 2)

    def test_a_p0_at_idle_is_dropped_when_the_next_job_starts_before_the_look(self):
        rig, pr = single_rig(loaded=3, mode=0)
        rig.ams.watch.stop()
        rig.printer.print_stats.state = 'standby'
        rig.gcode.run('P0', M='2')
        self.assertEqual(self.next_job_t1(rig), 2)        # the first look is in the job already

    def test_the_jobs_own_p0_stays(self):
        rig, pr = single_rig(loaded=3, mode=0)
        rig.ams.watch.stop()
        rig.printer.print_stats.state = 'standby'
        rig.gcode.run('P0', M='1')                        # at idle
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P0', M='2')                        # the job's own, before the first look
        tick(rig, 'printing', 3)
        self.assertEqual(rig.ams.watch.mode, 2)
        tick(rig, 'paused', 2)
        self.assertEqual(rig.ams.watch.mode, 2)


# -- B2: a +PAUSE while the print is paused ------------------------------------------------------------------------
class TestAmsPauseInAPauseByMode(unittest.TestCase):
    def paused(self, mode):
        rig, pr, gm, head = rc.printing_rig(loaded=1)
        rig.ams.watch.mode = mode
        pr.pause()
        cleared(rig)
        rc.ams_push(rig, pr, b'+PAUSE:7,1')
        return rig, pr

    def test_mode_0_says_that_resume_does_not_feed(self):
        rig, pr = self.paused(0)
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertFalse(any(PROMISE in o for o in rig.gcode.out), rig.gcode.out)
        self.assertIn(HONEST, rig.gcode.out)
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)

    def test_mode_3_promises_nothing(self):
        rig, pr = self.paused(3)
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertFalse(any(PROMISE in o or 'RESUME does not feed' in o for o in rig.gcode.out), rig.gcode.out)

    def test_mode_1_and_2_keep_the_promise(self):
        for mode in (1, 2):
            rig, pr = self.paused(mode)
            self.assertTrue(rig.ams.motion.work_mode_due, mode)
            self.assertTrue(any(PROMISE in o for o in rig.gcode.out), mode)
            self.assertNotIn(HONEST, rig.gcode.out)


# -- B4: the advice after a second failed change -------------------------------------------------------------------
class TestAdviceThatCanBeFollowed(unittest.TestCase):
    advice = staticmethod(arco_ams.ArcoAms._again_advice)

    def test_a_released_port_waits_for_the_update(self):
        text = self.advice('port', 'the AMS port is released for an update', 2)
        self.assertEqual(text, 'Wait until the AMS update has finished, then resume')
        self.assertNotIn('cable', text)

    def test_a_port_that_is_not_open_still_points_at_the_cable(self):
        self.assertEqual(self.advice('port', 'the AMS is not connected', 2),
                         'Check the AMS cable and that the AMS is switched on, then resume' + WAY_OUT)

    def test_an_unknown_slot_offers_no_other_slot(self):
        self.assertEqual(self.advice('unknown_slot', motion.UNKNOWN_TEXT, 2), 'Then resume')

    def test_a_lost_home_says_to_cancel(self):
        for reason in ('not homed - a tool change needs known X/Y/Z (G28 first)', 'home first (G28)'):
            text = self.advice('not_homed', reason, 2)
            self.assertIn('cancel the print', text)
            self.assertNotIn(WAY_OUT, text)
            self.assertNotEqual(text, 'Then resume')

    def test_a_released_port_on_resume(self):
        rig, pr = single_rig(loaded=1, mode=1)
        rig.on_cut = lambda: rig.adc.cb(rc.FULL)          # the first change fails: owed
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        rig.ams.released_until = rig.reactor.t + 900.     # the AMS update took the port meanwhile
        with self.assertRaises(Exception) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('released for an update', str(e.exception))
        self.assertTrue(str(e.exception).endswith('Wait until the AMS update has finished, then resume'),
                        str(e.exception))

    def test_the_new_messages_fit_the_display(self):
        try:
            from arcoscreen import ownams, textfit
        except ImportError:                               # the display's fonts are not here
            self.skipTest('arcoscreen not importable')
        for key, reason in (('port', 'the AMS port is released for an update'),
                            ('not_homed', 'not homed - a tool change needs known X/Y/Z (G28 first)')):
            text = ('arco_ams: RESUME: the change to slot 2 failed again (%s) - still paused. %s'
                    % (reason, self.advice(key, reason, 2)))
            shown = ownams.refusal_text(RuntimeError(text))
            self.assertFalse(shown.endswith(textfit.ELLIPSIS), (key, shown))
            self.assertLessEqual(len(shown.split('\r')), ownams.CONFIRM_LINES, key)


# -- B6: the configured min_extrude_temp ---------------------------------------------------------------------------
def cold_rig(temperature, min_extrude=None):
    rig = tm.MotionRig()
    rig.printer.print_stats.state = 'standby'
    rig.adc.cb(rc.FULL)
    rig.ams.motion.loaded = 1
    rig.printer.extra['extruder'] = tm.Status(target=0., temperature=temperature)
    if min_extrude is not None:
        rig.printer.extra['configfile'] = tm.Status(settings={'extruder': {'min_extrude_temp': min_extrude}})
    return rig


class TestConfiguredMinExtrudeTemp(unittest.TestCase):
    def test_a_higher_value_refuses_175(self):
        rig = cold_rig(175., 180.)
        scripts = len(rig.gcode.scripts)
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.change(2)
        self.assertEqual(e.exception.key, 'cold')
        self.assertIn('heat it to 180 C first', str(e.exception))
        self.assertEqual(rig.gcode.scripts[scripts:], [])

    def test_a_lower_value_lets_160_through(self):
        rig = cold_rig(160., 150.)
        try:
            rig.ams.motion.change(2)
        except motion.MotionError as e:
            self.assertNotEqual(e.key, 'cold', str(e))
        self.assertEqual(rig.ams.motion.min_extrude(), 150.)

    def test_without_the_setting_170_as_before(self):
        rig = cold_rig(165.)
        self.assertEqual(rig.ams.motion.min_extrude(), 170.)
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.change(2)
        self.assertIn('heat it to 170 C first', str(e.exception))

    def test_the_print_temperature_floor_never_drops_below_170(self):
        self.assertEqual(cold_rig(200., 150.).ams.motion.hot_floor(), 170.)
        self.assertEqual(cold_rig(200., 185.).ams.motion.hot_floor(), 185.)

    def test_the_extrusion_by_hand_follows_it_too(self):
        rig = cold_rig(175., 180.)
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.extrude_fed(20., 300)
        self.assertIn('180 C', str(e.exception))


# -- A5-3: a map that no print used --------------------------------------------------------------------------------
class TestStaleMapIsDropped(unittest.TestCase):
    def idle_with_map(self):
        rig, pr = single_rig(loaded=1, mode=0)
        tick(rig, 'standby', 2)
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='3', T1='2')
        rig.gcode.out[:] = []
        return rig

    def test_dropped_after_the_window_without_a_job(self):
        rig = self.idle_with_map()
        tick(rig, n=int(arco_ams.MAP_STALE) + 2)
        self.assertEqual(rig.ams.tool_map, {})
        self.assertTrue(any('was not used by a print - dropped' in o for o in rig.gcode.out), rig.gcode.out)
        rig.printer.print_stats.state = 'printing'        # the next print from the web page: T0 means slot 1
        cleared(rig)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertEqual(hands(rig), [])

    def test_kept_inside_the_window(self):
        rig = self.idle_with_map()
        tick(rig, n=int(arco_ams.MAP_STALE) - 10)
        self.assertEqual(rig.ams.tool_map, {0: 3, 1: 2})

    def test_kept_for_the_job_that_started(self):
        rig = self.idle_with_map()
        tick(rig, n=3)
        tick(rig, 'printing', n=int(arco_ams.MAP_STALE) * 3)
        self.assertEqual(rig.ams.tool_map, {0: 3, 1: 2})
        tick(rig, 'complete')                             # the end of that job clears it, as before
        self.assertEqual(rig.ams.tool_map, {})


# -- A5-4: the fans after a load by hand whose purge failed --------------------------------------------------------
class TestFansAfterAFailedLoad(unittest.TestCase):
    def test_load_by_hand(self):
        rig = tm.MotionRig()
        m = rig.ams.motion
        m.fans = lambda: 'M106 S77'
        m.wipe = lambda pos: (_ for _ in ()).throw(RuntimeError('wipe failed'))
        cleared(rig)
        with self.assertRaises(RuntimeError):
            m.load_manual(2)
        self.assertIn('M106 S77', rig.gcode.scripts)


if __name__ == '__main__':
    unittest.main()
