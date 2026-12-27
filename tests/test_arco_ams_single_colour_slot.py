# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""arco_ams, 2026-12-14. A single-colour print with the AMS (P0 M2) prints with the loaded slot: the start G-code's T0
meant slot 1 and cut the loaded slot 3. A +PAUSE the AMS pushes while the print is paused already is no longer lost:
RESUME feeds the slot again. And the advice after a second failed change on RESUME fits the failure. Against the
fakes of test_arco_ams_motion and test_arco_ams_resume_change."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_resume_change as rc        # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
import arco_ams                                 # noqa: E402

WAY_OUT = ', or load another slot first (AMS page on the display, or T<n>)'
OLD = 'change to another slot by hand'


def single_rig(loaded=3, mode=2, **kw):
    """a print with `loaded` in the head (filament at the sensor), work mode `mode`, the lists empty"""
    rig, pr, gm, head = rc.printing_rig(loaded=loaded, **kw)
    rig.ams.watch.mode = mode
    del rig.sent[:]
    rig.gcode.scripts[:] = []
    rig.gcode.out[:] = []
    return rig, pr


def loads(rig):
    """what on the wire cuts away or pulls back a slot (H, G) -- a change, not the prime of the slot in the head"""
    return [t for t in rig.wire() if t[:1] in ('H', 'G')]


class TestSingleColourUsesTheLoadedSlot(unittest.TestCase):
    def test_t0_keeps_the_loaded_slot_3(self):
        rig, pr = single_rig(loaded=3)
        rig.gcode.run('T0')
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(loads(rig), [])
        self.assertNotIn('T1', rig.wire())
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertFalse(pr.paused)
        self.assertIn('// arco_ams: single-colour print - T0 uses the loaded slot 3', rig.gcode.out)
        # the same as T0 does with slot 1 loaded: the start's feed of the slot in the head, nothing else
        ref, _ = single_rig(loaded=1)
        ref.gcode.run('T0')
        self.assertEqual(rig.wire(), [t.replace('1', '3') for t in ref.wire()])
        self.assertFalse(any('single-colour print' in o for o in ref.gcode.out))

    def test_nothing_loaded_loads_slot_1_as_before(self):
        rig, pr = single_rig(loaded=None)
        rig.adc.cb(rc.EMPTY)
        rig.gcode.run('T0')
        self.assertIn('T1', rig.wire())
        self.assertEqual(rig.ams.motion.loaded, 1)

    def test_a_map_entry_wins(self):
        rig, pr = single_rig(loaded=3)
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='2')
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertIn('H3', rig.wire())
        self.assertEqual(len(rig.cuts()), 1)

    def test_multi_colour_t0_still_means_slot_1(self):
        rig, pr = single_rig(loaded=3, mode=1)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertIn('H3', rig.wire())

    def test_no_mode_set_t0_still_means_slot_1(self):
        rig, pr = single_rig(loaded=3, mode=0)
        rig.printer.print_stats.state = 'standby'                # a T0 typed at idle
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertIn('H3', rig.wire())

    def test_an_unknown_head_is_still_refused(self):
        rig, pr = single_rig(loaded=None)                         # filament at the sensor, no slot on record
        rig.gcode.run('T0')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.fail[0], 'unknown_slot')
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(loads(rig), [])
        self.assertEqual(rig.ams.motion.pending_change[0], 1)     # owed to slot 1, as before

    def test_after_an_auto_refill_t0_stays_on_the_slot_that_took_over(self):
        rig, pr = single_rig(loaded=3)
        rig.ams.refilled = {1: 3}
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertEqual(rig.cuts(), [])


class TestAmsPauseWhileThePrintIsPaused(unittest.TestCase):
    def paused(self, loaded=1):
        rig, pr, gm, head = rc.printing_rig(loaded=loaded)
        pr.pause()
        rig.gcode.scripts[:] = []
        rig.gcode.out[:] = []
        return rig, pr

    def test_pause7_for_the_loaded_slot_owes_the_feed(self):
        rig, pr = self.paused()
        seq = rig.ams.fail_seq
        rc.ams_push(rig, pr, b'+PAUSE:7,1')
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)
        self.assertEqual(rig.ams.fail_seq, seq)                   # no failure for the display
        self.assertIn('arco_ams: the AMS reported +PAUSE:7 for slot 1 while the print is paused - RESUME will '
                      'feed the slot again first', rig.gcode.out)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')                         # filament in the head: the short refeed
        self.assertEqual(rig.wire(), ['MC', 'T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(rig.ams.motion.work_mode_due)

    def test_another_slot_a_hot_code_or_idle_owe_nothing(self):
        for raw in (b'+PAUSE:7,2', b'+PAUSE:e,1', b'+PAUSE:f,1'):
            rig, pr = self.paused()
            rc.ams_push(rig, pr, raw)
            self.assertFalse(rig.ams.motion.work_mode_due, raw)
        rig, pr, gm, head = rc.printing_rig(loaded=1)
        rig.printer.print_stats.state = 'standby'
        rc.ams_push(rig, pr, b'+PAUSE:7,1')
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)

    def test_a_running_print_is_still_paused(self):
        rig, pr, gm, head = rc.printing_rig(loaded=1)
        rc.ams_push(rig, pr, b'+PAUSE:7,1')
        self.assertIn('[cb] PAUSE', rig.gcode.scripts)
        self.assertTrue(pr.paused)
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertEqual(rig.ams.fail[0], 'ams_pause')


class TestAdviceAfterASecondFailure(unittest.TestCase):
    LEAD = 'arco_ams: RESUME: the change to slot 2 failed again ('

    def again(self, rig):
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        return str(e.exception)

    def test_a_cut_that_fails_again_points_at_the_cutter(self):
        rig, pr = single_rig(loaded=1, mode=1)
        rig.on_cut = lambda: rig.adc.cb(rc.FULL)                  # the cutter moves, the strand stays
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        text = self.again(rig)
        self.assertTrue(text.startswith(self.LEAD), text)
        self.assertIn(') - still paused. Check the cutter, then resume' + WAY_OUT, text)
        self.assertTrue(text.endswith(WAY_OUT))
        self.assertNotIn('Put filament into', text)
        self.assertNotIn(OLD, text)

    def test_a_slot_that_never_feeds_asks_for_filament(self):
        rig, pr = single_rig(loaded=1, mode=1, arrive_after=None)
        rig.gcode.run('T1')
        text = self.again(rig)
        self.assertTrue(text.startswith(self.LEAD), text)
        self.assertTrue(text.endswith(') - still paused. Put filament into slot 2 and resume' + WAY_OUT), text)

    def test_each_key_group(self):
        advice = arco_ams.ArcoAms._again_advice
        cases = [('cut', 'x - check the cutter', 'Check the cutter, then resume'),
                 ('no_answer', 'the AMS did not answer T2', 'Check the AMS cable and that the AMS is switched on, '
                                                            'then resume'),
                 ('port', 'the AMS is not connected', 'Check the AMS cable and that the AMS is switched on, '
                                                      'then resume'),
                 ('no_feed', 'no filament reached the toolhead', 'Put filament into slot 2 and resume'),
                 ('slot_empty', 'slot 2 is empty', 'Put filament into slot 2 and resume'),
                 ('cold', 'the nozzle is at 40 C - heat it to 170 C first', 'Heat the nozzle, then resume'),
                 # not_homed, unknown_slot and the released port end without the way out since 2026-12-14
                 # (test_arco_ams_audit5_rest)
                 ('no_filament', 'no filament at the toolhead sensor - load it on the AMS page first', 'Then resume'),
                 ('ams_pause', 'the AMS reported +PAUSE:7', 'Remove the cause and resume'),
                 ('other', 'something', 'Remove the cause and resume')]
        for key, reason, want in cases:
            text = advice(key, reason, 2)
            self.assertEqual(text, want + WAY_OUT, key)
            self.assertNotIn(OLD, text, key)

    def test_the_messages_fit_the_display(self):
        try:
            from arcoscreen import ownams, textfit
        except ImportError:                                       # the display's fonts are not here
            self.skipTest('arcoscreen not importable')
        advice = arco_ams.ArcoAms._again_advice
        reason = 'the toolhead still sees filament 5 s after the cut - check the cutter'
        for key in ('cut', 'no_answer', 'no_feed', 'cold', 'other'):
            text = ('arco_ams: RESUME: the change to slot 2 failed again (%s) - still paused. %s'
                    % (reason, advice(key, reason, 2)))
            shown = ownams.refusal_text(RuntimeError(text))
            self.assertFalse(shown.endswith(textfit.ELLIPSIS), key)
            self.assertLessEqual(len(shown.split('\r')), ownams.CONFIRM_LINES, key)


if __name__ == '__main__':
    unittest.main()
