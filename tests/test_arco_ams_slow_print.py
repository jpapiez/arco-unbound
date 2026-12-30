"""arco_ams (2026-12-30): a print that needs hardly any filament (a thin tip) keeps the AMS buffer full, and after 60 s
the AMS reports +PAUSE:7 and stops feeding. That is no clog: the print goes on, one token takes the AMS back to feeding,
and only when no frame shows that it feeds the print pauses as before. Against the fakes of test_arco_ams_motion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import arco_ams                                 # noqa: E402
import test_arco_ams_resume_change as rc        # noqa: E402
from test_arco_ams import status_frame          # noqa: E402

MOTOR, FULL = 1 << 2, 1 << 4                    # bits of the frame's mode byte
MC = 1


class SlowRig(object):
    def __init__(self, mode=1):
        self.rig, self.pr, self.gm, self.head = rc.printing_rig()
        self.ams = self.rig.ams
        self.ams.watch.mode = mode
        self.used = 100.
        ps = self.rig.printer.print_stats
        ps.get_status = lambda e: {'state': ps.state, 'filament_used': self.used, 'print_duration': 600.}
        self.frame(MC | FULL)

    def frame(self, mode):
        """what the AMS answers to SD from now on"""
        for p in self.rig.ports:
            p.frame = status_frame(mode=mode)

    def go(self, seconds, mm_per_min):
        """print on: one look of _z_tick a second"""
        for _ in range(int(seconds)):
            self.used += mm_per_min / 60.
            self.rig.reactor.pause(self.rig.reactor.t + 1.)
            self.ams._z_tick(self.rig.reactor.t)

    def push(self, raw=b'+PAUSE:7,1'):
        rc.ams_push(self.rig, self.pr, raw)

    def sent(self, token):
        return self.rig.wire().count(token)


class TestSlowPrint(unittest.TestCase):
    def test_a_slow_print_goes_on_and_the_ams_feeds_again(self):
        s = SlowRig()
        s.go(70, 3.7)                                             # the print of 2026-12-29
        s.push()
        self.assertFalse(s.pr.paused)
        self.assertEqual(s.sent('AT+MCRS=F'), 1)
        self.assertEqual(s.sent('T1'), 0)                         # nothing that moves filament or waits
        self.assertEqual(s.ams.fail_seq, 0)                       # the display is told of no fault
        self.assertNotIn('+PAUSE:7,-1,1', s.rig.gcode.out)
        self.assertIsNotNone(s.ams.slow)
        s.frame(MC | MOTOR)
        s.go(3, 3.7)
        self.assertIsNone(s.ams.slow)                             # it feeds: nothing left to look after
        s.go(120, 60.)
        self.assertFalse(s.pr.paused)

    def test_a_buffer_that_fills_again_counts_as_feeding(self):
        s = SlowRig()
        s.go(70, 3.7)
        s.push()
        s.go(5, 3.7)
        self.assertIsNotNone(s.ams.slow)                          # full all along says nothing
        s.frame(MC)
        s.go(5, 3.7)
        self.assertIsNotNone(s.ams.slow)
        s.frame(MC | FULL)
        s.go(3, 3.7)
        self.assertIsNone(s.ams.slow)

    def test_every_minute_again_while_the_print_stays_slow(self):
        s = SlowRig()
        s.go(70, 3.7)
        for n in range(1, 6):
            s.push()
            self.assertFalse(s.pr.paused)
            self.assertEqual(s.sent('AT+MCRS=F'), n)
            s.go(62, 3.7)

    def test_an_ams_that_does_not_feed_again_pauses_the_print(self):
        s = SlowRig()
        s.go(70, 3.7)
        s.push()
        s.frame(MC)                                               # the buffer runs down, no motor
        n = len(s.rig.gcode.scripts)
        used = s.used
        while '[cb] PAUSE' not in s.rig.gcode.scripts[n:]:
            s.go(1, 60.)
            self.assertLess(s.used - used, arco_ams.SLOW_SLACK + 3.)
        self.assertEqual(s.ams.fail[0::2], ('ams_pause', '7'))
        self.assertTrue(s.ams.motion.work_mode_due)               # RESUME feeds the slot again first
        self.assertIsNone(s.ams.slow)

    def test_a_clog_pauses_as_before(self):
        s = SlowRig()
        s.go(70, 40.)
        s.push()
        self.assertTrue(s.pr.paused)
        self.assertEqual(s.sent('AT+MCRS=F'), 0)
        self.assertTrue(s.ams.motion.work_mode_due)

    def test_too_little_seen_to_judge_pauses_as_before(self):
        s = SlowRig()
        s.go(20, 3.7)
        s.push()
        self.assertTrue(s.pr.paused)

    def test_other_codes_slots_and_modes_are_left_alone(self):
        for raw, mode, sent in ((b'+PAUSE:4,1', 1, None), (b'+PAUSE:e,1', 1, None), (b'+PAUSE:7,1', 3, None),
                                (b'+PAUSE:7,2', 1, None), (b'+PAUSE:7,1', 2, 'AT+MARS=F')):
            s = SlowRig(mode)
            s.go(70, 3.7)
            s.push(raw)
            self.assertEqual([t for t in s.rig.wire() if 'RS=F' in t], [sent] if sent else [], raw)
            self.assertEqual(s.pr.paused, sent is None, raw)

    def test_an_empty_head_pauses_as_before(self):
        s = SlowRig()
        s.go(70, 3.7)
        s.rig.adc.cb(rc.EMPTY)
        s.push()
        self.assertTrue(s.pr.paused)

    def test_a_pause_before_the_ams_feeds_leaves_the_feed_to_resume(self):
        s = SlowRig()
        s.go(70, 3.7)
        s.push()
        s.pr.pause()
        s.ams._z_tick(s.rig.reactor.t)
        self.assertIsNone(s.ams.slow)
        self.assertTrue(s.ams.motion.work_mode_due)

    def test_a_purge_starts_the_look_back_afresh(self):
        s = SlowRig()
        s.go(70, 3.7)
        s.ams.motion.busy = True
        s.go(1, 600.)
        s.ams.motion.busy = False
        s.go(50, 3.7)                                             # the purge is not in the last minute's draw
        s.push()
        self.assertFalse(s.pr.paused)


if __name__ == '__main__':
    unittest.main()
