"""arco_ams: a colour change with a cold nozzle (2026-12-14). A T<n> by hand after the idle timeout switched the nozzle
off met Klipper's "Extrude below minimum temp" on the opening retract, which ran in front of the change's undo: relative
extrusion and the saved state were left behind. Now the change refuses before anything is touched, and the opening
lines run inside the undo. Against the fakes of test_arco_ams_motion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
from arco_ams import motion                     # noqa: E402

FULL = [(0., 0.21)]                             # the toolhead sensor: filament
OPENING = 'M83\nG1 E-2 F1800'                   # the change's first lines after its saved state


def rig_with(temperature, state='standby', loaded=1):
    rig = m.MotionRig()
    rig.printer.print_stats.state = state
    rig.adc.cb(FULL)
    rig.ams.motion.loaded = loaded
    if temperature is not None:
        rig.printer.extra['extruder'] = m.Status(target=0., temperature=temperature)
    return rig


class TestColdChangeIsRefused(unittest.TestCase):
    def test_refused_before_anything_is_sent(self):
        rig = rig_with(25.)
        mo = rig.ams.motion
        mo.next_flush, mo.next_temp = 300., 230.
        scripts, wire = len(rig.gcode.scripts), len(rig.wire())
        with self.assertRaises(motion.MotionError) as e:
            mo.change(2)
        self.assertEqual(e.exception.key, 'cold')
        self.assertIn('heat it to %d C first' % motion.MIN_EXTRUDE_TEMP, str(e.exception))
        self.assertEqual(rig.gcode.scripts[scripts:], [])         # no SAVE_GCODE_STATE, no M83, no retract
        self.assertEqual(rig.wire()[wire:], [])                    # no AMS token, not even the work mode
        self.assertEqual((mo.next_flush, mo.next_temp), (300., 230.))   # kept for the change that follows
        self.assertEqual(mo.loaded, 1)

    def test_in_a_print_it_leaves_what_an_unhomed_head_leaves(self):
        def refuse(prepare):
            rig = rig_with(25., state='printing')
            prepare(rig)
            mo = rig.ams.motion
            mo.next_flush, mo.next_temp = 300., 230.
            start = len(rig.gcode.scripts)
            rig.gcode.run('T1')                                   # tool 1 = channel 2; pauses, does not raise
            return rig, (mo.pending_change, mo.failed_state, mo.next_flush, mo.next_temp, mo.busy,
                         rig.gcode.scripts[start:], rig.wire())

        def unhomed(rig):
            rig.printer.toolhead.homed = ''
        cold_rig, cold = refuse(lambda rig: None)
        _, not_homed = refuse(unhomed)
        self.assertEqual(cold, not_homed)
        self.assertEqual(cold[0], (2, 300., 230.))                # owed to the print: RESUME tries it again
        self.assertIsNone(cold[1])
        self.assertEqual(cold[5], ['PAUSE'])
        self.assertEqual(cold_rig.ams.get_status(0.).get('fail_key'), 'cold')

    def test_a_hot_nozzle_saves_the_state_first_then_retracts(self):
        rig = rig_with(245.)
        start = len(rig.gcode.scripts)
        rig.ams.motion.change(2)
        scripts = rig.gcode.scripts[start:]
        self.assertEqual(scripts[0], 'SAVE_GCODE_STATE NAME=arco_ams_change')
        self.assertTrue(scripts[1].startswith(OPENING))
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_no_temperature_reading_does_not_refuse(self):
        rig = rig_with(None)
        rig.ams.motion.change(2)
        self.assertIn('SAVE_GCODE_STATE NAME=arco_ams_change', rig.gcode.scripts)
        self.assertEqual(rig.ams.motion.loaded, 2)


class TestFailedRetractIsUndone(unittest.TestCase):
    def test_the_undo_restores_the_saved_state(self):
        rig = rig_with(245.)
        plain = rig.gcode.on_script

        def on_script(script):
            if script.startswith(OPENING):
                raise GcodeError('Extrude below minimum temp')
            plain(script)
        rig.gcode.on_script = on_script
        start = len(rig.gcode.scripts)
        with self.assertRaises(GcodeError):
            rig.ams.motion.change(2)
        scripts = rig.gcode.scripts[start:]
        self.assertEqual(scripts[0], 'SAVE_GCODE_STATE NAME=arco_ams_change')
        self.assertTrue(scripts[-1].endswith('RESTORE_GCODE_STATE NAME=arco_ams_change'))
        self.assertEqual(rig.ams.motion.failed_state, 'arco_ams_change')
        self.assertEqual(rig.ams.motion.loaded, 1)


if __name__ == '__main__':
    unittest.main()
