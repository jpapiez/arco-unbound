"""arco_ams on its failure paths (audit 2026-11-27): a G-code error inside a colour change, a failure after the new
filament is in the head, sequences by hand that fail at idle, a refeed that fails. Against the fakes of
test_arco_ams_motion."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
import arco_ams                                 # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none


def fail_on(rig, match):
    """every script for which match(script) is true raises a G-code error, as Klipper does for a move out of
    range or a macro that raises; everything else keeps the rig's own behaviour"""
    plain = rig.gcode.on_script

    def on_script(script):
        if match(script):
            raise GcodeError('Move out of range')
        plain(script)
    rig.gcode.on_script = on_script


def is_wipe(script):
    return 'Y322.00 F8000' in script


def loaded_rig(slot=1, state='printing'):
    rig = m.MotionRig()
    rig.printer.print_stats.state = state
    rig.adc.cb(FULL)
    rig.ams.motion.loaded = slot
    return rig


class TestGcodeErrorInAChange(unittest.TestCase):
    def test_in_a_print_it_pauses_and_puts_the_settings_back(self):
        rig = loaded_rig()
        fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        start = len(rig.gcode.scripts)
        rig.gcode.run('T1')                                     # tool 1 = channel 2; must not raise into the file
        scripts = rig.gcode.scripts[start:]
        self.assertEqual(scripts[-1], 'PAUSE')
        undo = [s for s in scripts if 'RESTORE_GCODE_STATE NAME=arco_ams_change' in s]
        self.assertEqual(len(undo), 1)
        self.assertIn('M104 S245', undo[0])                     # the print's own target, not the purge temperature
        self.assertIn('M106 S153', undo[0])                     # the part fan as it ran (0.6)
        self.assertTrue(any('arco_ams: T1: Move out of range' in o for o in rig.gcode.out))
        self.assertFalse(rig.ams.motion.busy)

    def test_at_idle_the_error_is_reported_as_it_is(self):
        rig = loaded_rig(state='standby')
        fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        with self.assertRaises(GcodeError):
            rig.gcode.run('T1')
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertTrue(any('RESTORE_GCODE_STATE NAME=arco_ams_change' in s for s in rig.gcode.scripts))

    def test_a_sequence_by_hand_in_a_paused_print_keeps_its_error(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'paused'
        fail_on(rig, is_wipe)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1')
        self.assertNotIn('PAUSE', rig.gcode.scripts)


class TestLoadedIsKnownAfterTheFeed(unittest.TestCase):
    def test_a_failure_after_the_feed_keeps_the_new_slot(self):
        rig = loaded_rig()
        fail_on(rig, is_wipe)
        rig.gcode.run('T1')
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.printer.extra['save_variables'].allVariables['arco_ams_loaded'], 2.)

    def test_a_failure_before_the_feed_does_not_claim_the_new_slot(self):
        rig = loaded_rig()
        rig.arrive_after = None                                 # the new filament never arrives
        rig.gcode.run('T1')
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIsNone(rig.ams.motion.loaded)


class TestFailedByHandAtIdle(unittest.TestCase):
    def test_load_that_never_arrives_rests_the_ams_and_cools_the_nozzle(self):
        rig = m.MotionRig(arrive_after=None)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1', S='230')
        self.assertEqual(rig.wire()[-2:], ['RD', 'M0'])
        self.assertNotIn('AT+EBLOCKEND', rig.wire())            # the feed phase was never opened
        j = rig.joined()
        self.assertLess(j.index('RESTORE_GCODE_STATE NAME=arco_ams_load'), j.rindex('M104 S245'))
        self.assertGreater(j.rindex('M104 S245'), j.index('M109 S230'))

    def test_load_that_fails_in_the_wipe_closes_the_feed_phase_first(self):
        rig = m.MotionRig()
        fail_on(rig, is_wipe)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1')
        self.assertEqual(rig.wire()[-3:], ['AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual(rig.ams.motion.loaded, 1)              # the filament is in the head

    def test_in_a_paused_print_the_ams_keeps_its_work_mode(self):
        rig = m.MotionRig(arrive_after=None)
        rig.printer.print_stats.state = 'paused'
        rig.gcode.run('P1', T='1')                              # a failed sequence in a print pauses, it does not raise
        self.assertNotIn('RD', rig.wire())
        self.assertNotIn('M0', rig.wire())

    def test_park_that_fails_rests_the_ams_and_gives_fans_and_nozzle_back(self):
        rig = loaded_rig(slot=2, state='standby')
        fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_PARK')
        self.assertEqual(rig.wire()[-2:], ['RD', 'M0'])
        tail = rig.gcode.scripts[rig.gcode.scripts.index('RESTORE_GCODE_STATE NAME=arco_ams_park'):]
        self.assertIn('M106 S153\nM106 P2 S255', tail)
        self.assertIn('M104 S245', tail)

    def test_swap_that_fails_rests_both_and_cools(self):
        rig = loaded_rig(slot=2, state='standby')
        fail_on(rig, is_wipe)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1')                          # slot 2 is in the head: the change of a print
        self.assertEqual(rig.wire()[-2:], ['RD', 'M0'])
        self.assertEqual(rig.gcode.scripts[-1], 'M104 S245')

    def test_unload_whose_cut_fails_rests_the_ams(self):
        rig = loaded_rig(slot=2, state='standby')
        fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', B='2')
        self.assertEqual(rig.wire()[-2:], ['RD', 'M0'])
        self.assertEqual(rig.ams.motion.loaded, 2)              # nothing was cut


class TestRefeedFailure(unittest.TestCase):
    def test_the_fans_and_the_gcode_state_come_back(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'paused'
        rig.ams.motion.loaded = 2                               # the slot of the print; the head is empty
        fail_on(rig, is_wipe)
        with self.assertRaises(GcodeError):
            rig.ams.motion.refeed()
        self.assertEqual(rig.gcode.scripts[-1], 'M106 S153\nM106 P2 S255\nRESTORE_GCODE_STATE NAME=arco_ams_refeed')
        self.assertEqual(rig.ams.motion.loaded, 2)


class TestWipeAccelerationOnFailure(unittest.TestCase):
    def test_the_limit_from_before_comes_back_when_a_stroke_fails(self):
        rig = m.MotionRig()
        rig.printer.toolhead.get_status = lambda eventtime: {'homed_axes': 'xyz', 'max_accel': 40000.}
        fail_on(rig, is_wipe)
        pos, _ = rig.ams.motion.positions()
        with self.assertRaises(GcodeError):
            rig.ams.motion.wipe(pos)
        self.assertEqual(rig.gcode.scripts[-1], 'SET_VELOCITY_LIMIT ACCEL=40000')


class TestChutePositionIsChecked(unittest.TestCase):
    def rig(self):
        rig = m.MotionRig()
        rig.printer.toolhead.get_status = lambda eventtime: {
            'homed_axes': 'xyz', 'axis_minimum': [0., 0., -5., 0.], 'axis_maximum': [320., 325., 300., 0.]}
        return rig

    def saved(self, rig):
        return [s for s in rig.gcode.scripts if s.startswith('SAVE_VARIABLE VARIABLE=arco_purge')]

    def test_x_where_the_kick_leaves_the_travel_is_refused(self):
        rig = self.rig()
        for x in ('-3', '306', '400'):
            with self.assertRaises(GcodeError):
                rig.gcode.run('ARCO_AMS_SET_PURGE', X=x, Y='322')
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_PURGE', X='123', Y='326')
        self.assertEqual(self.saved(rig), [])

    def test_a_position_inside_is_saved(self):
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_SET_PURGE', X='305', Y='325')
        self.assertEqual(len(self.saved(rig)), 2)

    def test_without_known_limits_it_is_as_before(self):
        rig = m.MotionRig()
        rig.gcode.run('ARCO_AMS_SET_PURGE', X='125.5', Y='323')
        self.assertEqual(len(self.saved(rig)), 2)
        self.assertEqual(arco_ams.motion.CHUTE_STROKE, 15.)


class TestFailureKeywords(unittest.TestCase):
    """the display shows its own translated sentence for the key (arco_ams.fail_*), not the English console text"""

    def status(self, rig):
        st = rig.ams.get_status(rig.reactor.monotonic())
        return st['fail_seq'], st['fail_key'], st['fail_slot'], st['fail_code'], st['fail_cmd']

    def test_nothing_failed_yet(self):
        self.assertEqual(self.status(m.MotionRig()), (0, '', 0, '', ''))

    def test_a_feed_that_never_arrives_names_the_slot(self):
        rig = m.MotionRig(arrive_after=None)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='3')
        self.assertEqual(self.status(rig), (1, 'no_feed', 3, '', 'P1'))

    def test_a_cut_that_does_not_clear_says_cutter(self):
        rig = loaded_rig(slot=2, state='standby')
        rig.on_cut = lambda: rig.adc.cb(FULL)                   # the sensor stays covered after the cut
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', B='2')
        self.assertEqual(self.status(rig)[1:3], ('cut', 2))

    def test_a_gcode_error_in_a_change_is_its_own_key_and_counts_up(self):
        rig = loaded_rig()
        fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        rig.gcode.run('T1')
        self.assertEqual(self.status(rig), (1, 'gcode', 0, '', 'T1'))
        rig.gcode.run('T1')
        self.assertEqual(self.status(rig)[0], 2)

    def test_filament_from_an_unknown_slot(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.adc.cb(FULL)                                        # filament in the head, no slot known for it
        rig.gcode.run('T1')
        self.assertEqual(self.status(rig)[1], 'unknown_slot')

    def test_the_commands_outside_the_p_and_t_handler_record_theirs_too(self):
        rig = m.MotionRig()
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_PARK')                      # nothing is loaded
        self.assertEqual(self.status(rig), (1, 'other', 0, '', 'ARCO_AMS_PARK'))
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')           # which slot is in the head is not known
        self.assertEqual(self.status(rig), (2, 'unknown_slot', 0, '', 'ARCO_AMS_EXTRUDE'))

    def test_every_key_of_the_driver_is_one_of_the_documented_ones(self):
        import re
        known = {'no_answer', 'port', 'ams_pause', 'no_feed', 'cut', 'unknown_slot', 'no_filament', 'cold',
                 'slot_empty', 'not_homed'}
        src = io.open(os.path.join(os.path.dirname(arco_ams.__file__), 'motion.py'), encoding='utf-8').read()
        used = set(re.findall(r"key='([a-z_]+)'", src)) - {'other'}
        self.assertEqual(used, known)

    def test_the_status_does_not_follow_the_sensor_noise(self):
        rig = m.MotionRig()
        seen = set()
        for v in (0.4701, 0.4712, 0.4689, 0.4744):
            rig.adc.cb([(0., v)])
            seen.add(rig.ams.get_status(rig.reactor.monotonic())['filament_adc'])
        self.assertEqual(seen, {0.47})
        st = rig.ams.get_status(rig.reactor.monotonic())
        self.assertIsInstance(st['release_left'], int)
        self.assertIsInstance(st['hot_since'], int)


if __name__ == '__main__':
    unittest.main()
