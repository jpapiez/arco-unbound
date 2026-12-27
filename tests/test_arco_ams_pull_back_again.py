"""
(2026-12-14) A colour change whose new slot does not reach the head within the first wait pulls the old slot back
once more (G<old>) before the second T. On the test printer the old strand stayed in the tube to the head although
its G was answered, and the new slot could not pass it (2 x 60 s, then +PAUSE:7 for the new slot from the AMS).
A load into an empty head has no old slot and feeds again as before.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'klippy-extras'))

import test_arco_ams_second_unit as su                          # noqa: E402
import test_refill_by_slot as rb                                # noqa: E402
from test_arco_ams import GcodeError                            # noqa: E402
import arco_ams                                                 # noqa: E402


class PullBackAgain(unittest.TestCase):
    def test_the_old_slot_is_pulled_back_before_the_second_feed(self):
        rig, _, error = rb.refill(arrive_after=25)              # arrives only during the second wait
        self.assertIsNone(error)
        self.assertEqual(rig.order()[:5], [(1, 'H1'), (1, 'G1'), (1, 'T2'), (1, 'G1'), (1, 'T2')])
        self.assertTrue(any('pulling slot 1 back once more, then feeding again' in o for o in rig.gcode.out),
                        rig.gcode.out)
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_the_failure_names_the_old_slot_and_the_way_out(self):
        rig, _, error = rb.refill(arrive_after=None)
        self.assertIsNone(error)                                # the print pauses, it does not end
        line = [o for o in rig.gcode.out if o.startswith('!! arco_ams: T1: no filament reached the toolhead')]
        self.assertTrue(line, rig.gcode.out)
        self.assertIn('slot 1 may still be in the tube to the head', line[0])
        self.assertEqual(rig.ams.fail[0], 'no_feed')            # the display's text and way out stay the same key

    def test_the_resume_advice_for_it(self):
        what = arco_ams.ArcoAms._again_advice(
            'no_feed', 'no filament reached the toolhead (channel 2, 2 x 60 s) - slot 1 may still be in the tube to '
            'the head', 2)
        self.assertTrue(what.startswith('Pull the old filament out of the tube to the head, then resume'), what)
        plain = arco_ams.ArcoAms._again_advice('no_feed', 'no filament reached the toolhead (channel 2, 2 x 60 s)', 2)
        self.assertTrue(plain.startswith('Put filament into slot 2 and resume'), plain)

    def test_a_load_into_an_empty_head_feeds_again_without_a_g(self):
        rig = su.Rig(two=False, arrive_after=None)
        rig.ams.units[0].status = {'entry_state': 0b1111, 'park_state': 0b1111}
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='3')
        tokens = [t for _, t in rig.order()]
        self.assertEqual(tokens.count('T3'), 2)
        self.assertFalse([t for t in tokens if t.startswith('G')], tokens)
        self.assertTrue(any('channel 3 not at the toolhead after 60 s - feeding again' in o for o in rig.gcode.out))


if __name__ == '__main__':
    unittest.main()
