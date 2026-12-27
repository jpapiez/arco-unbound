"""arco_ams: a print that starts with its slot already in the head asks the AMS for that slot -- T<n> and a feed
phase with a purge at the chute -- because the work mode alone feeds nothing (two prints on the test printer went on
printing air, 2026-11-27). Against the fakes of test_arco_ams_motion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402

FULL = [(0., 0.21)]                             # the toolhead sensor: filament


def rig(state='printing', slot=2, hot=True, values=None):
    r = m.MotionRig(values=values)
    r.printer.print_stats.state = state
    r.adc.cb(FULL)
    r.ams.motion.loaded = slot
    r.printer.extra['extruder'] = m.Status(target=245., temperature=245. if hot else 25.)
    r.printer.extra['gcode_move'] = m.Status(gcode_position=[150., 150., 10., 0.], position=[150., 150., 10., 0.])
    return r


def after(r, command='T1'):                     # tool 1 = channel 2
    start = len(r.gcode.scripts)
    r.gcode.run(command)
    return r.gcode.scripts[start:]


class TestStartPrime(unittest.TestCase):
    def test_the_slot_in_the_head_gets_a_purge_a_wipe_and_the_way_back(self):
        r = rig()
        s = after(r)
        j = '\n'.join(s)
        self.assertEqual(s[0], 'SAVE_GCODE_STATE NAME=arco_ams_start_prime')
        self.assertIn('G1 E30.00 F250', j)                              # start_purge at the purge speed
        self.assertIn('G1 X140.00 Y322.00 F8000', j)                    # wiped
        back = j.index('G1 X150.000 Y150.000')
        self.assertLess(j.index('G1 X140.00 Y322.00 F8000'), back)      # back to where the head stood ...
        self.assertIn('G1 Z10.000 F600', j[back:])                      # ... at the hop height, then down
        self.assertLess(j.index('RESTORE_GCODE_STATE NAME=arco_ams_start_prime'), j.index('arco_ams_unretract'))
        self.assertIn('G1 E2.0 F1800', j)                               # what the purge pulled in comes back
        # what the end of a colour change sends: without it the AMS does not feed the print
        self.assertEqual(r.wire(), ['T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertLess(r.gcode.scripts.index('G1 E30.00 F250\nG1 E-2 F1800'), len(r.gcode.scripts))
        self.assertIn('+T:1,2', r.gcode.out)
        self.assertEqual(r.cuts(), [])
        self.assertTrue(any('30 mm at the chute' in o for o in r.gcode.out))

    def test_once_per_job(self):
        r = rig()
        self.assertTrue(after(r))
        self.assertEqual(after(r), [])
        r.printer.print_stats.state = 'standby'                         # the job is over ...
        r.ams._z_tick(0.)
        r.printer.print_stats.state = 'printing'                        # ... the next one gets its own
        self.assertTrue(after(r))

    def test_not_once_the_job_has_printed(self):
        r = rig()
        r.ams.print_max_z = 3.2                                         # a T<n> for the same slot later in the file
        self.assertEqual(after(r), [])

    def test_not_at_idle_not_in_a_pause_not_with_a_cold_nozzle(self):
        self.assertEqual(after(rig(state='standby')), [])
        self.assertEqual(after(rig(state='paused')), [])
        self.assertEqual(after(rig(hot=False)), [])

    def test_the_length_can_be_set_but_a_feed_phase_always_draws_something(self):
        self.assertIn('G1 E12.00 F250', '\n'.join(after(rig(values={'start_purge': '12'}))))
        r = rig(values={'start_purge': '0'})                             # no way to switch the feed itself off
        self.assertIn('G1 E10.00 F250', '\n'.join(after(r)))
        self.assertEqual(r.wire(), ['T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])

    def test_a_silent_ams_pauses_the_print(self):
        r = rig()
        r.mute['T2'] = True
        after(r)
        self.assertEqual(r.gcode.scripts[-1], 'PAUSE')
        self.assertEqual(r.ams.get_status(0.)['fail_key'], 'no_answer')
        self.assertTrue(r.ams.motion.work_mode_due)                     # RESUME asks for the slot again

    def test_a_start_that_went_well_owes_nothing(self):
        r = rig()
        after(r)
        self.assertFalse(r.ams.motion.work_mode_due)

    def test_a_start_that_loads_another_slot_is_the_change_as_before(self):
        r = rig(slot=1)
        j = '\n'.join(after(r))
        self.assertNotIn('arco_ams_start_prime', j)
        self.assertIn('SAVE_GCODE_STATE NAME=arco_ams_change', j)
        self.assertEqual(r.wire(), ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])


if __name__ == '__main__':
    unittest.main()
