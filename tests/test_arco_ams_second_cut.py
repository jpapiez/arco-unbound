"""arco_ams (2026-12-14): a colour change whose cut did not clear the toolhead cuts once more before the print pauses,
and a slot chosen by hand in a paused print settles the change the print owes. Against the fakes of
test_arco_ams_motion and the RESUME rig of test_arco_ams_resume_change."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
import test_arco_ams_resume_change as rc        # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
from arco_ams import motion                     # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none
ONCE_MORE = 'arco_ams: the toolhead still sees filament after the cut - cutting once more'
FROM_CHUTE = 'G1 X138.00 Y322.00 F12000\nG1 X140.00 Y295.00 F12000'
TO_CUT = 'G1 X312.00 Y260.00 F12000'

# T1 (slot 1 -> slot 2) in a print whose first cut clears, as the change ran before the second cut existed
GOLDEN_WIRE = ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND']
GOLDEN_SCRIPTS = [
    'SAVE_GCODE_STATE NAME=arco_ams_change',
    'M83\nG1 E-2 F1800\nM104 S250',
    'G91\nG1 Z1.00 F600\nG90',
    'G1 X312.00 Y260.00 F12000',
    'UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0',
    'SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=0',
    'G1 X140.00 Y295.00 F12000\nG1 X138.00 Y322.00 F12000\nG1 X123.00 Y322.00 F12000',
    'M109 S250\nM83\nG1 E9 F150',
    'M83\nG1 E5 F150',
    'M83\nG1 E5 F150',
    'M83\nG1 E5 F150',
    'SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=2',
    'M106 S0\nM106 P2 S0\nM83',
    'G1 X123.00 Y322.00 F4000',
    'G1 E85.00 F250\nG1 E-2 F1800',
    'M106 S255\nM106 P2 S255\nG4 P5000\nM106 S0\nM106 P2 S0',
    'G1 X138.00 F12000\nG1 X123.00 F4000\nG1 X138.00 F12000',
    'G1 X123.00 Y322.00 F4000',
    'G1 E87.00 F250\nG1 E-2 F1800',
    'M106 S255\nM106 P2 S255\nG4 P5000\nM106 S0\nM106 P2 S0',
    'G1 X138.00 F12000\nG1 X123.00 F4000\nG1 X138.00 F12000',
    'G1 X140.00 Y322.00 F8000\nG1 X200.00 F8000\nG1 X140.00 F8000\nG1 X200.00 F8000\n'
    'G1 X140.00 F8000\nG1 X200.00 F8000\nG1 X140.00 F8000\nG1 X200.00 F8000\nG1 Y300.00 F8000',
    'M104 S245\nM106 S153\nM106 P2 S255',
    'G90\nG1 X150.000 Y150.000 F12000\nG1 Z0.600 F600',
    'RESTORE_GCODE_STATE NAME=arco_ams_change',
]
GOLDEN_OUT = ['arco_ams: change to channel 2', '+Cut:0,1', '+Cut:1,1', '+MSG:1,0,1,2',
              'arco_ams: purge 170.0 mm (prime 60 + flush 110.0)', '+MSG:1,1,1,2', '+T:1,2']


def covered_after(rig, cuts):
    """the sensor stays covered after the first `cuts` presses (the blade did not sever it), clear after later ones;
    returns the slot loaded (as the driver holds it) at every press"""
    seen = []
    mo = rig.ams.motion

    def on_cut():
        seen.append(mo.loaded)
        if len(seen) <= cuts:
            rig.adc.cb(FULL)
    rig.on_cut = on_cut
    return seen


def pauses(rig):
    return rig.gcode.scripts.count('PAUSE')


class TestSecondCutInAChange(unittest.TestCase):
    def test_first_check_clears_nothing_changes(self):
        rig, pr, gm, head = rc.printing_rig()
        del rig.sent[:]
        start, out0 = len(rig.gcode.scripts), len(rig.gcode.out)
        rig.gcode.run('T1')
        self.assertEqual(rig.wire(), GOLDEN_WIRE)
        self.assertEqual(rig.gcode.scripts[start:], GOLDEN_SCRIPTS)
        self.assertEqual(rig.gcode.out[out0:], GOLDEN_OUT)
        self.assertEqual(len(rig.cuts()), 1)

    def test_first_check_fails_second_clears(self):
        rig, pr, gm, head = rc.printing_rig()
        seen = covered_after(rig, 1)
        del rig.sent[:]
        start = len(rig.gcode.scripts)
        rig.gcode.run('T1')
        mo = rig.ams.motion
        self.assertEqual(rig.wire(), ['H1', 'G1', 'H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(len(rig.cuts()), 2)
        self.assertEqual(seen, [1, 1])                           # the second press notes slot 1 again
        self.assertFalse(any(o.startswith('+PAUSE:8') for o in rig.gcode.out))
        self.assertEqual(rig.gcode.out.count(ONCE_MORE), 1)
        self.assertFalse(any(o.startswith('!!') for o in rig.gcode.out))
        self.assertEqual((mo.loaded, mo.before_cut, mo.pending_change, mo.failed_state), (2, None, None, None))
        self.assertFalse(pr.paused)
        self.assertEqual(pauses(rig), 0)
        self.assertEqual(head, {'pos': rc.PRINT_POS, 'abs': True})
        # back from the chute by the ways that already run there, then the cutter line as the first time
        scripts = rig.gcode.scripts[start:]
        i = scripts.index(FROM_CHUTE)
        self.assertEqual(scripts[i + 1], TO_CUT)
        self.assertEqual(scripts.count(TO_CUT), 2)
        self.assertEqual(scripts[-1], 'RESTORE_GCODE_STATE NAME=arco_ams_change')

    def test_both_checks_fail(self):
        rig, pr, gm, head = rc.printing_rig()
        seen = covered_after(rig, 2)
        del rig.sent[:]
        rig.gcode.run('T1')                                       # in a print: pauses, does not raise
        mo = rig.ams.motion
        self.assertEqual(rig.wire(), ['H1', 'G1', 'H1', 'G1'])    # no feed against a stuck strand
        self.assertEqual(len(rig.cuts()), 2)
        self.assertEqual(seen, [1, 1])
        self.assertEqual([o for o in rig.gcode.out if o.startswith('+PAUSE:8')], ['+PAUSE:8,1,1'])
        self.assertEqual(rig.gcode.out.count(ONCE_MORE), 1)
        self.assertIn('!! arco_ams: T1: the toolhead still sees filament after 2 cuts - check the cutter',
                      rig.gcode.out)
        self.assertEqual(rig.ams.fail[:2], ('cut', 1))
        self.assertEqual((mo.loaded, mo.before_cut), (1, None))  # as after one failed cut before
        self.assertEqual(mo.pending_change[0], 2)
        self.assertTrue(pr.paused)
        self.assertEqual(pauses(rig), 1)

    def test_both_checks_fail_raises_the_cut_error(self):
        rig = m.MotionRig()
        rig.adc.cb(FULL)
        mo = rig.ams.motion
        mo.loaded = 1
        covered_after(rig, 2)
        with self.assertRaises(motion.MotionError) as e:
            mo.change(2)
        self.assertEqual((e.exception.key, e.exception.slot), ('cut', 1))
        self.assertIn('after 2 cuts', str(e.exception))
        self.assertEqual((mo.loaded, mo.before_cut), (1, None))

    def test_unknown_slot_after_both_fail_stays_unknown(self):
        # nothing was on record before the cut: the strand still seen is UNKNOWN after either failure
        rig = m.MotionRig()
        rig.adc.cb(FULL)
        mo = rig.ams.motion
        mo.loaded = 1
        covered_after(rig, 2)
        real = mo.cut

        def cut(chan, pos, lift=True):
            real(chan, pos, lift)
            mo.before_cut = None
        mo.cut = cut
        with self.assertRaises(motion.MotionError):
            mo.change(2)
        self.assertEqual((mo.loaded, mo.before_cut), (motion.UNKNOWN, None))


class TestOtherCutsStayOnePress(unittest.TestCase):
    def test_unload_by_hand(self):
        rig = m.MotionRig()
        rig.adc.cb(FULL)
        rig.ams.motion.loaded = 1
        covered_after(rig, 9)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', B='1')
        self.assertEqual(len(rig.cuts()), 1)
        self.assertEqual([o for o in rig.gcode.out if o.startswith('+PAUSE:8')], ['+PAUSE:8,1,1'])
        self.assertIn('s after the cut - check the cutter', str(e.exception))
        self.assertNotIn(ONCE_MORE, rig.gcode.out)

    def test_cutter_check(self):
        rig = m.MotionRig()
        covered_after(rig, 9)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P11', T='1')
        self.assertEqual(len(rig.cuts()), 1)
        self.assertEqual([o for o in rig.gcode.out if o.startswith('+PAUSE:8')], ['+PAUSE:8,1,1'])
        self.assertIn('s after the cut - check the cutter', str(e.exception))
        self.assertNotIn(ONCE_MORE, rig.gcode.out)

    def test_park(self):
        rig = m.MotionRig()
        rig.adc.cb(FULL)
        rig.ams.motion.loaded = 1
        covered_after(rig, 9)
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_PARK')
        self.assertEqual(len(rig.cuts()), 1)
        self.assertNotIn(ONCE_MORE, rig.gcode.out)


def owed_after_failed_cut(rig):
    """T1 (slot 2) fails at the cutter macro: slot 1 stays in the head, the change to slot 2 is owed, paused"""
    undo = rc.fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
    rig.gcode.run('T1')
    undo()


class TestSlotChosenByHandSettlesTheOwedChange(unittest.TestCase):
    def test_a_swap_by_hand_in_the_pause_settles_it(self):
        rig, pr, gm, head = rc.printing_rig()
        owed_after_failed_cut(rig)
        mo = rig.ams.motion
        self.assertTrue(pr.paused)
        self.assertEqual(mo.pending_change[0], 2)
        rig.ams.refill_owed = (1, 2)                              # as if the failed change was a refill's
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='4')                                # the AMS page: slot 4, slot 1 in the head
        self.assertEqual(mo.loaded, 4)
        self.assertIsNone(mo.pending_change)
        self.assertIsNone(rig.ams.refill_owed)
        self.assertTrue(mo.work_mode_due)                         # end_manual in the paused print
        del rig.sent[:]
        cuts = len(rig.cuts())
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # slot 4 fed, no change to 2
        self.assertEqual(len(rig.cuts()), cuts)
        self.assertEqual(mo.loaded, 4)
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(mo.work_mode_due)
        self.assertEqual(rig.ams.refilled, {})

    def test_a_load_by_hand_into_an_empty_head_settles_it(self):
        rig, pr, gm, head = rc.printing_rig(arrive_after=None)
        rc.failed_refill(rig)                                     # slot 1 cut, slot 2 never arrived
        mo = rig.ams.motion
        self.assertIsNone(mo.loaded)
        self.assertEqual(mo.pending_change[0], 2)
        self.assertIsNotNone(rig.ams.refill_owed)
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='4')
        self.assertEqual(mo.loaded, 4)
        self.assertIsNone(mo.pending_change)
        self.assertIsNone(rig.ams.refill_owed)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertNotIn('T2', rig.wire())
        self.assertEqual(mo.loaded, 4)
        self.assertEqual(pr.resumed, 1)
        self.assertEqual(rig.ams.refilled, {})

    def test_a_swap_by_hand_that_fails_leaves_it_owed(self):
        rig, pr, gm, head = rc.printing_rig()
        owed_after_failed_cut(rig)
        mo = rig.ams.motion
        rig.ams.refill_owed = (1, 2)
        rig.arrive_after = None                                   # slot 4 never arrives
        rig.gcode.run('P1', T='4')                                # paused print: the failure pauses, not raises
        self.assertEqual(mo.pending_change[0], 2)
        self.assertEqual(rig.ams.refill_owed, (1, 2))
        self.assertTrue(pr.paused)

    def test_the_owed_slot_by_hand_is_left_to_resume(self):
        rig, pr, gm, head = rc.printing_rig(arrive_after=None)
        rc.failed_refill(rig)
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='2')                                # the owed slot itself
        self.assertEqual(rig.ams.motion.pending_change[0], 2)     # RESUME settles it and records the refill
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIsNone(rig.ams.motion.pending_change)
        self.assertEqual(rig.ams.refilled, {1: 2})

    def test_the_owed_slot_swapped_in_by_hand_is_left_to_resume(self):
        # the same P1 T<n> as the load of that slot: RESUME settles it without a cut and records the refill
        rig, pr, gm, head = rc.printing_rig()
        rig.ams.watch.mode = 2
        undo = rc.fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')               # the refill's cut fails: slot 1 stays in the head
        undo()
        mo = rig.ams.motion
        self.assertEqual((mo.loaded, mo.pending_change[0], rig.ams.refill_owed), (1, 2, (1, 2)))
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='2')                                # slot 1 in the head: a swap to slot 2
        self.assertEqual(mo.loaded, 2)
        self.assertEqual(mo.pending_change[0], 2)
        del rig.sent[:]
        cuts = len(rig.cuts())
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(len(rig.cuts()), cuts)
        self.assertNotIn('G2', rig.wire())
        self.assertIsNone(mo.pending_change)
        self.assertEqual(rig.ams.refilled, {1: 2})
        self.assertEqual(pr.resumed, 1)

    def test_at_idle_a_load_changes_nothing(self):
        rig = m.MotionRig()
        mo = rig.ams.motion
        mo.pending_change = (2, None, None)                       # left over: at idle nothing by hand settles it
        rig.ams.refill_owed = (1, 2)
        rig.gcode.run('P1', T='4')                                # empty head: a load
        self.assertEqual(mo.loaded, 4)
        self.assertEqual(mo.pending_change, (2, None, None))
        self.assertEqual(rig.ams.refill_owed, (1, 2))

    def test_at_idle_a_swap_changes_nothing_new(self):
        rig = m.MotionRig()
        rig.adc.cb(FULL)
        mo = rig.ams.motion
        mo.loaded = 1
        rig.ams.refill_owed = (1, 2)
        rig.gcode.run('P1', T='4')                                # slot 1 in the head: a swap
        self.assertEqual(mo.loaded, 4)
        self.assertIsNone(mo.pending_change)
        self.assertEqual(rig.ams.refill_owed, (1, 2))
        self.assertFalse(any('no longer owed' in o for o in rig.gcode.out))


if __name__ == '__main__':
    unittest.main()
