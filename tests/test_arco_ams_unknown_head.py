"""arco_ams: filament in the toolhead whose slot is not known (2026-12-01). The driver keeps it as a state of its own
(motion.UNKNOWN, saved as arco_ams_loaded = -1), apart from "nothing loaded". While the toolhead sensor sees that
filament every load and change refuses before anything moves; ARCO_AMS_SET_LOADED SLOT=<n> names the slot. Against
the fakes of test_arco_ams_motion."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
import arco_ams                                 # noqa: E402
from arco_ams import motion                     # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none
UNKNOWN = motion.UNKNOWN


class FromFile(object):
    cmd_from_sd = True


def saved(rig):
    return rig.printer.extra['save_variables'].allVariables


def rig_with(loaded=UNKNOWN, sensor=FULL, state='standby'):
    rig = m.MotionRig()
    rig.printer.print_stats.state = state
    rig.adc.cb(sensor)
    rig.ams.motion.loaded = loaded
    rig.ams.ensure_open()
    del rig.gcode.scripts[:]
    del rig.gcode.out[:]
    del rig.sent[:]
    return rig


def moves(rig):
    """everything that would move the head, heat or extrude"""
    return [s for s in rig.gcode.scripts
            if any(w in s for w in ('G1 ', 'G91', 'M104', 'M109', 'G28', 'UNBOUND_AMS_CUT', 'SAVE_GCODE_STATE'))]


def status(rig):
    st = rig.ams.get_status(rig.reactor.monotonic())
    return st['loaded'], st['loaded_unknown']


# ---- at the start: what save_variables says, and the toolhead sensor --------------------------------------------
class Restore(unittest.TestCase):
    def restore(self, value, sensor):
        rig = m.MotionRig()
        if value is not None:
            saved(rig)['arco_ams_loaded'] = value
        if sensor is None:
            rig.ams.sensor.present = rig.ams.sensor.value = None     # no sample from the ADC yet
        else:
            rig.adc.cb(sensor)
        rig.ams.motion.restore_loaded()
        return rig

    def test_a_saved_minus_one_is_unknown(self):
        rig = self.restore(-1., EMPTY)
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)
        self.assertEqual(status(rig), (None, True))

    def test_a_known_slot_stays_as_it_was(self):
        rig = self.restore(2., FULL)
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(status(rig), (2, False))

    def test_nothing_saved_with_filament_in_the_head_is_unknown(self):
        rig = self.restore(None, FULL)
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)

    def test_zero_with_filament_in_the_head_is_unknown(self):
        rig = self.restore(0., FULL)
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)

    def test_zero_with_an_empty_head_is_none(self):
        rig = self.restore(0., EMPTY)
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertEqual(status(rig), (None, False))

    def test_a_sensor_without_a_reading_yet_is_looked_at_again(self):
        rig = self.restore(0., None)
        self.assertIsNone(rig.ams.motion.loaded)                  # not known yet: nothing decided
        with mock.patch.object(arco_ams, 'RELEASE_FILE', os.path.join(tempfile.gettempdir(), 'no-such-release')):
            rig.ams._handle_ready()                               # restores once more, then looks again later
        self.assertIsNone(rig.ams.motion.loaded)
        rig.adc.cb(FULL)                                          # the first sample: filament in the head
        rig.reactor.t += 2.
        rig.reactor.run_due()
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)
        self.assertEqual(status(rig), (None, True))

    def test_a_later_first_sample_of_an_empty_head_leaves_none(self):
        rig = self.restore(0., None)
        with mock.patch.object(arco_ams, 'RELEASE_FILE', os.path.join(tempfile.gettempdir(), 'no-such-release')):
            rig.ams._handle_ready()
        rig.adc.cb(EMPTY)
        rig.reactor.t += 2.
        rig.reactor.run_due()
        self.assertIsNone(rig.ams.motion.loaded)


# ---- unknown, the sensor sees filament: every load and change refuses before anything moves ---------------------
class Refused(unittest.TestCase):
    def assert_refused(self, rig, err=None):
        self.assertEqual(rig.wire(), [])
        self.assertEqual(moves(rig), [])
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)
        st = rig.ams.get_status(rig.reactor.monotonic())
        self.assertEqual(st['fail_key'], 'unknown_slot')
        if err is not None:
            text = str(err)
            self.assertIn('unknown slot', text)
            self.assertIn('unload it by hand', text)
            self.assertIn('ARCO_AMS_SET_LOADED SLOT=', text)

    def test_a_change_at_idle(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('T1')
        self.assert_refused(rig, e.exception)

    def test_a_change_in_a_print_pauses_it(self):
        rig = rig_with(state='printing')
        rig.gcode.run('T1')
        self.assertEqual(rig.gcode.scripts, ['PAUSE'])
        self.assertEqual(rig.wire(), [])
        self.assertEqual(rig.ams.get_status(0)['fail_key'], 'unknown_slot')
        self.assertTrue(any('unknown slot' in o for o in rig.gcode.out))

    def test_a_load_by_hand(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='2', S='230')
        self.assert_refused(rig, e.exception)

    def test_an_unload_of_one_slot(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', B='2', S='230')                  # B<n> needs to know the slot it cuts
        self.assert_refused(rig, e.exception)

    def test_the_park(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_PARK')
        self.assert_refused(rig, e.exception)

    def test_the_fed_extrusion(self):
        rig = rig_with()
        rig.printer.extra['extruder'] = m.Status(target=240., temperature=240.)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')
        self.assert_refused(rig, e.exception)

    def test_the_macro_feed(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assert_refused(rig, e.exception)
        self.assertIsNone(rig.ams.motion.feeding)

    def test_the_cutter_check(self):
        rig = rig_with()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P11', T='1')
        self.assert_refused(rig, e.exception)

    def test_the_refill(self):
        rig = rig_with(state='printing')
        rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertEqual(rig.gcode.scripts, ['PAUSE'])
        self.assertEqual(rig.wire(), [])
        self.assertIsNone(rig.ams.refill_owed)                    # no takeover from "slot -1"
        self.assertEqual(rig.ams.refilled, {})

    def test_the_retry_of_a_failed_change_on_resume(self):
        rig = rig_with(state='paused')
        rig.ams.motion.pending_change = (2, None, None)
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.change_again('MC')
        self.assertEqual(e.exception.key, 'unknown_slot')
        self.assertEqual(rig.wire(), [])                         # not even the work mode
        self.assertEqual(moves(rig), [])
        self.assertEqual(rig.ams.motion.pending_change[0], 2)     # still owed for the RESUME after the slot is named

    def test_the_refeed_of_the_resume_with_the_head_full(self):
        rig = rig_with(state='paused')
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.refeed('MC', length=10.)
        self.assertEqual(e.exception.key, 'unknown_slot')
        self.assertEqual(rig.wire(), [])


# ---- unknown, but the head is empty: as if nothing were loaded --------------------------------------------------
class EmptyHead(unittest.TestCase):
    def test_a_load_by_hand_goes_ahead_and_the_state_becomes_none_first(self):
        rig = rig_with(sensor=EMPTY)
        rig.gcode.run('P1', T='2', S='230')
        self.assertIn('T2', rig.wire())
        self.assertEqual(rig.ams.motion.loaded, 2)
        values = [s for s in rig.gcode.scripts if s.startswith('SAVE_VARIABLE VARIABLE=arco_ams_loaded')]
        self.assertEqual(values, ['SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=0',
                                  'SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=2'])

    def test_a_change_is_a_first_load(self):
        rig = rig_with(sensor=EMPTY)
        rig.gcode.run('T0')
        self.assertEqual(rig.cuts(), [])                          # nothing to cut
        self.assertIn('T1', rig.wire())
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertEqual(saved(rig)['arco_ams_loaded'], 1.)


# ---- the driver loses track while the sensor sees filament ------------------------------------------------------
class LostTrack(unittest.TestCase):
    def test_nothing_known_with_filament_in_the_head_becomes_unknown_at_a_load(self):
        rig = rig_with(loaded=None)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1', S='230')
        self.assertEqual(rig.wire(), [])
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)
        self.assertEqual(saved(rig)['arco_ams_loaded'], -1.)

    def test_a_retract_that_failed_after_the_cut_keeps_the_old_slot(self):
        rig = rig_with(loaded=2, state='printing')
        rig.on_cut = lambda: rig.adc.cb(FULL)                    # the strand above the cut still at the sensor
        rig.mute['G2'] = True                                    # the AMS does not answer the retract
        rig.gcode.run('T0')
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertEqual(rig.ams.motion.loaded, 2)               # not "nothing": that strand is still slot 2's
        self.assertEqual(saved(rig)['arco_ams_loaded'], 2.)

    def test_a_failed_unload_keeps_its_slot(self):
        rig = rig_with(loaded=3)
        rig.on_cut = lambda: rig.adc.cb(FULL)
        rig.mute['AP'] = True
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', B='3', S='230')
        self.assertEqual(rig.ams.motion.loaded, 3)


# ---- unload all needs no slot ----------------------------------------------------------------------------------
class UnloadAll(unittest.TestCase):
    def test_unload_all_runs_and_empties_the_state(self):
        rig = rig_with()
        rig.gcode.run('P2', A='2', S='230')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'CL'])
        self.assertEqual(len(rig.cuts()), 1)
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertIn('+P2A2:0,1', rig.gcode.out)                # the markers name slot 1, never -1

    def test_a_cut_that_left_the_strand_keeps_it_unknown(self):
        rig = rig_with()
        rig.on_cut = lambda: rig.adc.cb(FULL)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P2', A='2', S='230')
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)
        self.assertEqual(saved(rig)['arco_ams_loaded'], -1.)


# ---- ARCO_AMS_SET_LOADED ---------------------------------------------------------------------------------------
class SetLoaded(unittest.TestCase):
    def test_names_the_slot_and_moves_nothing(self):
        rig = rig_with()
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='3')
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertEqual(saved(rig)['arco_ams_loaded'], 3.)
        self.assertEqual(rig.wire(), [])
        self.assertEqual(moves(rig), [])
        self.assertEqual(status(rig), (3, False))

    def test_zero_is_nothing_loaded(self):
        rig = rig_with(sensor=EMPTY)
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='0')
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertEqual(saved(rig)['arco_ams_loaded'], 0.)

    def test_zero_with_filament_in_the_head_says_what_follows(self):
        rig = rig_with()
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='0')
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertTrue(any('sensor sees filament' in o for o in rig.gcode.out))

    def test_a_slot_no_unit_has_is_refused(self):
        rig = rig_with()
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='5')       # one unit: slots 1..4
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='-1')
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)

    def test_refused_in_a_running_print_by_hand(self):
        rig = rig_with(state='printing')
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='2')
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)

    def test_allowed_in_a_paused_print(self):
        rig = rig_with(state='paused')
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='2')
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_allowed_from_the_print_file(self):
        rig = rig_with(state='printing')
        rig.printer.extra['virtual_sdcard'] = FromFile()
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='2')
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_refused_while_a_sequence_runs(self):
        rig = rig_with()
        rig.ams.motion.busy = True
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='2')
        self.assertEqual(rig.ams.motion.loaded, UNKNOWN)

    def test_after_it_a_change_cuts_and_retracts_that_slot(self):
        rig = rig_with()
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='2')
        rig.gcode.run('T0')
        self.assertEqual(rig.wire()[:2], ['H2', 'G2'])
        self.assertEqual(len(rig.cuts()), 1)
        self.assertEqual(rig.ams.motion.loaded, 1)


# ---- the status other programs read ----------------------------------------------------------------------------
class Status(unittest.TestCase):
    def test_nothing_loaded_is_not_unknown(self):
        rig = rig_with(loaded=None, sensor=EMPTY)
        self.assertEqual(status(rig), (None, False))

    def test_unknown_keeps_loaded_none_for_the_readers_of_a_slot_number(self):
        rig = rig_with()
        self.assertEqual(status(rig), (None, True))


if __name__ == '__main__':
    unittest.main()
