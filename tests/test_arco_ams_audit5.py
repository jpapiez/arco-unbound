# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Audit 5, AMS driver (2026-12-14):

1. the AMS back during a running AMS print: the print pauses (once), RESUME sends the work mode and feeds the slot
2. a prepared flush / temperature does not outlive its change or its job
3. the display's tool map ends when the print start is refused
4. the fans come back after a purge that failed

py -3 -m pytest tests/test_arco_ams_audit5.py"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_arco_ams_motion as tm                                     # noqa: E402
from test_arco_ams_audit4 import cleared, reopen, wire                # noqa: E402
from test_arco_ams_resume_change import fail_on                       # noqa: E402
from test_arco_ams_single_colour_slot import single_rig               # noqa: E402
from test_ownpanel import AMS_STATE, settle                           # noqa: E402
import test_print_feedback as pf                                      # noqa: E402

LINE = ('!! arco_ams: reconnect: the AMS was gone during the print - check that the filament still reaches the '
        'toolhead, then RESUME (it feeds the slot again first)')


def callbacks(rig):
    return [s for s in rig.gcode.scripts if s.startswith('[cb] ')]


def held(rig):
    """reactor callbacks are kept until release() runs them (the rig runs them at once)"""
    queue = []
    rig.reactor.register_callback = lambda cb, waketime=0: queue.append(cb)

    def release():
        while queue:
            queue.pop(0)(rig.reactor.t)
    return release


def tick(rig, state=None, n=1):
    if state:
        rig.printer.print_stats.state = state
    for _ in range(n):
        rig.reactor.t += 1.
        rig.ams._z_tick(rig.reactor.t)


# -- 1. the AMS back during a running print ------------------------------------------------------------------------
class TestReopenInARunningPrint(unittest.TestCase):
    def test_single_colour_print_pauses_and_resume_feeds_the_slot(self):
        rig, pr = single_rig(loaded=2, mode=2)
        rig.ams.motion.work_units.add(0)
        seq = rig.ams.fail_seq
        reopen(rig)
        self.assertEqual(callbacks(rig), ['[cb] PAUSE'])
        self.assertIn(LINE, rig.gcode.out)
        self.assertEqual(rig.ams.fail_seq, seq + 1)
        self.assertEqual(rig.ams.fail[:2], ('back', 0))
        self.assertEqual(rig.ams.fail[3], 'reconnect')
        self.assertTrue(rig.ams.motion.work_mode_due)
        pr.pause()                                                  # the PAUSE the callback ran
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(wire(rig), ['MA', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertEqual(pr.resumed, 1)

    def test_multi_colour_print_pauses_too(self):
        rig, pr = single_rig(loaded=1, mode=1)
        reopen(rig)
        self.assertEqual(callbacks(rig), ['[cb] PAUSE'])
        pr.pause()
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(wire(rig), ['MC', 'T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])

    def test_a_port_that_flaps_pauses_once(self):
        rig, pr = single_rig(loaded=2, mode=2)
        release = held(rig)
        reopen(rig)
        reopen(rig)
        reopen(rig)
        release()
        self.assertEqual(callbacks(rig), ['[cb] PAUSE'])
        self.assertEqual([o for o in rig.gcode.out if o == LINE], [LINE])

    def test_paused_or_cancelled_before_it_runs_does_not_pause(self):
        for state in ('paused', 'cancelled'):
            rig, pr = single_rig(loaded=2, mode=2)
            seq = rig.ams.fail_seq
            release = held(rig)
            reopen(rig)
            rig.printer.print_stats.state = state
            release()
            self.assertEqual(callbacks(rig), [], state)
            self.assertNotIn(LINE, rig.gcode.out)
            self.assertEqual(rig.ams.fail_seq, seq, state)

    def test_already_paused_keeps_the_owed_mode_and_does_not_pause_again(self):
        rig, pr = single_rig(loaded=2, mode=2)
        pr.pause()
        reopen(rig)
        self.assertEqual(callbacks(rig), [])
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertIn('arco_ams: the AMS is back during the print - it gets the work mode of the print again '
                      'before the next change or RESUME', rig.gcode.out)

    def test_while_a_sequence_runs_only_the_mode_is_owed(self):
        rig, pr = single_rig(loaded=2, mode=2)
        rig.ams.motion.busy = True
        reopen(rig)
        rig.ams.motion.busy = False
        self.assertEqual(callbacks(rig), [])
        self.assertTrue(rig.ams.motion.work_mode_due)

    def test_start_up_and_without_ams_job_nothing(self):
        rig, pr = single_rig(loaded=2, mode=0)
        reopen(rig)
        self.assertEqual(callbacks(rig), [])
        self.assertFalse(rig.ams.motion.work_mode_due)
        rig = tm.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.watch.mode = 2
        rig.ams.ensure_open()                                       # the first open since Klipper started
        self.assertEqual(callbacks(rig), [])


# -- 2. the prepared flush and temperature ---------------------------------------------------------------------
class TestPreparedFlushEndsWithItsChange(unittest.TestCase):
    def test_refused_refill_at_the_end_of_the_job_leaves_nothing(self):
        rig, pr = single_rig(loaded=1, mode=1)
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='0')
        tick(rig, 'complete', 3)
        with self.assertRaises(Exception):
            rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertIsNone(rig.ams.motion.next_flush)
        rig.printer.print_stats.state = 'printing'                  # the next print changes 2 -> 1 at its start
        rig.ams.motion.loaded = 2
        rig.gcode.out[:] = []
        rig.gcode.run('T0')
        self.assertFalse(any('flush 0.0' in o for o in rig.gcode.out), rig.gcode.out)

    def test_t_onto_the_slot_in_the_head_drops_it(self):
        rig, pr = single_rig(loaded=1, mode=1)
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='1', T1='1')
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='300', TEMP='250')
        rig.gcode.run('T1')
        self.assertIsNone(rig.ams.motion.next_flush)
        self.assertIsNone(rig.ams.motion.next_temp)

    def test_a_refused_change_then_cancel_leaves_nothing(self):
        rig, pr = single_rig(loaded=1, mode=1)
        tick(rig)
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='300')
        rig.gcode.run('T4')                                         # slot 5 does not exist: refused, paused
        self.assertEqual(rig.ams.motion.pending_change, (5, 300., None))
        tick(rig, 'cancelled')                                      # cancelled: nothing is owed any more
        self.assertIsNone(rig.ams.motion.pending_change)
        self.assertIsNone(rig.ams.motion.next_flush)

    def test_the_end_of_a_job_clears_it(self):
        rig, pr = single_rig(loaded=1, mode=1)
        tick(rig)
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='300', TEMP='250')  # a change the job never ran
        for state in ('complete', 'cancelled', 'error'):
            rig.ams.motion.next_flush, rig.ams.motion.next_temp = 300., 250.
            tick(rig, 'printing')
            tick(rig, state)
            self.assertIsNone(rig.ams.motion.next_flush, state)
            self.assertIsNone(rig.ams.motion.next_temp, state)

    def test_at_idle_a_prepare_waits_for_its_change(self):
        rig, pr = single_rig(loaded=1, mode=1)
        tick(rig, 'standby', 3)                                     # the job's end is long over
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='300')              # by hand, the T<n> typed a little later
        tick(rig, n=5)
        self.assertEqual(rig.ams.motion.next_flush, 300.)

    def test_a_resumed_owed_change_still_purges_what_it_was_prepared_with(self):
        rig, pr = single_rig(loaded=1, mode=1)
        undo = fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='300')
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        undo()
        rig.gcode.out[:] = []
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertTrue(any('flush 300.0' in o for o in rig.gcode.out), rig.gcode.out)


# -- 3. the display's tool map when the start fails ----------------------------------------------------------------
class TestMapEndsWhenTheStartFails(pf.Base):
    def start(self, err):
        self.s.state['print_stats']['state'] = 'standby'
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=True)
        self.s.open_job('two.gcode', {'filament_colors': ['#FF0000', '#00FF00'], 'filament_type': 'PLA;PETG'})
        if err is not None:
            self.error['printer.print.start'] = err
        self.s.handle('job:start')
        settle()
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_refused_start_resets_the_map(self):
        self.assertEqual(self.start(RuntimeError('File not found')),
                         ['ARCO_AMS_MAP RESET=1 T0=1 T1=2', 'ARCO_AMS_MAP RESET=1'])

    def test_a_timeout_keeps_it(self):
        self.assertEqual(self.start(asyncio.TimeoutError()), ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])

    def test_a_start_that_went_through_keeps_it(self):
        self.assertEqual(self.start(None), ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])


# -- 4. the fans after a failed purge -------------------------------------------------------------------------------
class TestFansAfterAFailedPurge(unittest.TestCase):
    def fans_rig(self):
        rig, pr = single_rig(loaded=1, mode=1)
        m = rig.ams.motion
        m.fans = lambda: 'M106 S77'
        rig.printer.extra['extruder'] = tm.Status(target=245., temperature=245.)
        return rig, pr, m

    def test_start_purge(self):
        rig, pr, m = self.fans_rig()
        m.wipe = lambda pos: (_ for _ in ()).throw(RuntimeError('wipe failed'))
        cleared(rig)
        with self.assertRaises(RuntimeError):
            m.start_prime(1)
        self.assertIn('M106 S77', rig.gcode.scripts)

    def test_resume_purge(self):
        rig, pr, m = self.fans_rig()
        m.resume_purge = 20.
        m.wipe = lambda pos: (_ for _ in ()).throw(RuntimeError('wipe failed'))
        cleared(rig)
        with self.assertRaises(RuntimeError):
            m.resume_prime()
        self.assertIn('M106 S77', rig.gcode.scripts)


if __name__ == '__main__':
    unittest.main()
