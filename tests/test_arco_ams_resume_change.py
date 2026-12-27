"""arco_ams: RESUME after a colour change that failed in a print (2026-11-30). The change is owed to the print: RESUME
runs it again first and stays paused while it fails, instead of printing on with the slot from before. And a change
that fails only on its way back from the chute hands the print's position and extrusion mode to the pause, not the
chute's. Against the fakes of test_arco_ams_motion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none
PRINT_POS = [150., 150.]                        # where the print stood when the change began (gcode_position)
RETURN = 'G1 X150.000 Y150.000'                 # the way back over the print after the purge


class GcodeMove(m.Status):
    """gcode_move with Klipper's saved states (SAVE_GCODE_STATE NAME=...)"""

    def __init__(self, **kw):
        m.Status.__init__(self, **kw)
        self.saved_states = {}


class PauseResume(object):
    """pause_resume: PAUSE keeps the state it is called in as PAUSE_STATE, RESUME brings it back"""
    cmd_RESUME_help = 'Resume the print'

    def __init__(self, rig, gm, head):
        self.rig, self.gm, self.head = rig, gm, head
        self.paused, self.resumed = False, 0

    def pause(self):
        if self.paused:
            return
        self.gm.saved_states['PAUSE_STATE'] = {'last_position': list(self.head['pos']),
                                               'absolute_extrude': self.head['abs']}
        self.paused = True
        self.rig.printer.print_stats.state = 'paused'

    def cmd_RESUME(self, gcmd):
        st = self.gm.saved_states['PAUSE_STATE']
        self.head['pos'], self.head['abs'] = list(st['last_position']), st['absolute_extrude']
        self.resumed += 1
        self.paused = False
        self.rig.printer.print_stats.state = 'printing'

    def get_status(self, eventtime):
        return {'is_paused': self.paused}


def printing_rig(loaded=1, arrive_after=3):
    """a print on slot `loaded` with filament in the head, RESUME hooked as on the printer. The head is followed
    as far as the pause needs it: X/Y of the moves, absolute or relative extrusion, the saved states."""
    rig = m.MotionRig(arrive_after=arrive_after)
    head = {'pos': list(PRINT_POS), 'abs': True}
    gm = GcodeMove(gcode_position=PRINT_POS + [0.6, 100.])
    pr = PauseResume(rig, gm, head)
    rig.printer.extra['gcode_move'] = gm
    rig.printer.extra['pause_resume'] = pr
    cmds = rig.gcode.cmds

    def register(name, func, desc=None):
        if func is None:
            return cmds.pop(name, None)
        assert name not in cmds, name
        cmds[name] = func
    rig.gcode.register_command = register
    klipper = (lambda f: (lambda params: f(params)))
    cmds['BASE_RESUMEPRINT'] = klipper(klipper(pr.cmd_RESUME))
    rig.gcode.base_gcode_handlers = cmds
    rig.ams._hook_resume()
    rig.ams.ensure_open()
    rig.printer.print_stats.state = 'printing'
    rig.ams.watch.mode = 1
    rig.ams.motion.loaded = loaded
    rig.adc.cb(FULL)
    plain = rig.on_script

    def on_script(script):
        plain(script)
        for line in script.split('\n'):
            w = line.split()
            if not w:
                continue
            if w[0] == 'SAVE_GCODE_STATE':
                gm.saved_states[w[1][5:]] = {'last_position': list(head['pos']), 'absolute_extrude': head['abs']}
            elif w[0] == 'RESTORE_GCODE_STATE':
                head['abs'] = gm.saved_states[w[1][5:]]['absolute_extrude']
            elif w[0] in ('M82', 'M83'):
                head['abs'] = w[0] == 'M82'
            elif w[0] in ('G0', 'G1'):
                for p in w[1:]:
                    if p[0] in 'XY':
                        head['pos']['XY'.index(p[0])] = float(p[1:])
            elif w[0] == 'PAUSE':
                pr.pause()
    rig.gcode.on_script = on_script
    return rig, pr, gm, head


def fail_on(rig, match):
    """every script for which match(script) is true raises a G-code error; returns the way to undo it"""
    plain = rig.gcode.on_script

    def on_script(script):
        if match(script):
            raise GcodeError('Move out of range')
        plain(script)
    rig.gcode.on_script = on_script
    return lambda: setattr(rig.gcode, 'on_script', plain)


class TestResumeAfterAFailedChange(unittest.TestCase):
    def test_a_cut_that_failed_is_run_again_before_the_print_goes_on(self):
        rig, pr, gm, head = printing_rig()
        undo = fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        rig.gcode.run('T1')                                       # tool 1 = slot 2; the cutter macro fails
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.motion.loaded, 1)                # slot 1 is still in the head
        undo()                                                    # the owner fixed the cutter
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.ams.motion.loaded, 2)                # the print goes on with the slot it asked for
        self.assertEqual(pr.resumed, 1)
        self.assertIsNone(rig.ams.motion.pending_change)
        self.assertFalse(rig.ams.motion.busy)
        # the retry ran in the pause: RESUME still returns to where the print was paused, absolute extrusion
        self.assertEqual(head, {'pos': PRINT_POS, 'abs': True})

    def test_a_slot_that_does_not_exist_keeps_the_print_paused(self):
        rig, pr, gm, head = printing_rig()
        rig.gcode.run('T4')                                       # slot 5: one unit has only 1..4
        self.assertTrue(pr.paused)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('still paused', str(e.exception))
        self.assertIn('slot 5', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertEqual(rig.ams.fail[3], 'RESUME')
        self.assertFalse(rig.ams.motion.busy)

    def test_a_retry_that_fails_again_stays_paused_and_keeps_the_pause_position(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)       # slot 2 is empty: nothing arrives
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        pause_state = dict(gm.saved_states['PAUSE_STATE'])
        self.assertEqual(pause_state, {'last_position': PRINT_POS, 'absolute_extrude': True})
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('still paused', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertEqual(gm.saved_states['PAUSE_STATE'], pause_state)   # paused already: its own position stays
        self.assertEqual(rig.ams.motion.pending_change[0], 2)
        self.assertIsNone(rig.ams.motion.failed_state)
        rig.arrive_after = rig.catches + 3                        # the owner put a spool into slot 2
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # slot 1 was cut the first time
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(pr.resumed, 1)
        self.assertEqual(head, {'pos': PRINT_POS, 'abs': True})

    def test_the_flush_and_temperature_of_the_change_are_kept_for_the_retry(self):
        rig, pr, gm, head = printing_rig()
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='200', TEMP='230')
        undo = fail_on(rig, lambda s: s.startswith('UNBOUND_AMS_CUT'))
        rig.gcode.run('T1')
        undo()
        start = len(rig.gcode.scripts)
        rig.gcode.run('BASE_RESUMEPRINT')
        j = '\n'.join(rig.gcode.scripts[start:])
        self.assertIn('M109 S250', j)                             # 230 + 20, the purge temperature of TEMP=230
        self.assertIn('purge 260.0 mm (prime 60 + flush 200.0)', '\n'.join(rig.gcode.out))

    def test_a_change_by_hand_in_the_pause_settles_it(self):
        rig, pr, gm, head = printing_rig()
        rig.gcode.run('T4')                                       # slot 5 does not exist
        rig.gcode.run('T0')                                       # the owner goes on with slot 1 on purpose
        self.assertIsNone(rig.ams.motion.pending_change)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), [])
        self.assertEqual(pr.resumed, 1)

    def test_a_slot_loaded_by_hand_in_the_pause_gets_its_feed_back_only(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)
        rig.gcode.run('T1')                                       # slot 1 cut, slot 2 never arrives
        self.assertIsNone(rig.ams.motion.loaded)
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='2')                                # loaded by hand in the pause: the AMS rests
        self.assertEqual(rig.ams.motion.loaded, 2)
        del rig.sent[:]
        cuts = len(rig.cuts())
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # no second change, no cut
        self.assertEqual(len(rig.cuts()), cuts)
        self.assertIsNone(rig.ams.motion.pending_change)
        self.assertEqual(pr.resumed, 1)

    def test_the_end_of_the_job_forgets_it(self):
        rig, pr, gm, head = printing_rig()
        rig.gcode.run('T4')
        self.assertIsNotNone(rig.ams.motion.pending_change)
        rig.printer.print_stats.state = 'cancelled'
        rig.ams._z_tick(rig.reactor.t)
        self.assertIsNone(rig.ams.motion.pending_change)

    def test_at_idle_nothing_is_owed(self):
        rig, pr, gm, head = printing_rig()
        rig.printer.print_stats.state = 'standby'
        with self.assertRaises(GcodeError):
            rig.gcode.run('T4')
        self.assertIsNone(rig.ams.motion.pending_change)


def failed_refill(rig):
    """the auto-refill's change from slot 1 to slot 2 in a single-colour print (P0 M2); slot 2 never reaches the
    head, so the change fails, slot 1 is cut already and the print pauses"""
    rig.ams.watch.mode = 2
    rig.arrive_after = None
    rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')


class TestRefillCompletedOnResume(unittest.TestCase):
    """(2026-11-30) an auto-refill whose change failed and ran only on RESUME: slot 2 took over from slot 1 all the
    same, so the job's later T0 must go to slot 2 -- exactly as after a refill that succeeded at once"""

    def took_over(self, rig):
        return [o for o in rig.gcode.out if 'took over from slot' in o]

    def test_the_retry_records_the_takeover(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)
        failed_refill(rig)
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.refilled, {})                    # nothing took over yet
        self.assertEqual(rig.ams.motion.pending_change[0], 2)
        rig.arrive_after = rig.catches + 3                        # slot 2 feeds this time
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(pr.resumed, 1)
        self.assertEqual(rig.ams.refilled, {1: 2})
        self.assertEqual(len(self.took_over(rig)), 1)
        self.assertIn('slot 2 took over from slot 1', self.took_over(rig)[0])
        del rig.sent[:]
        rig.gcode.run('T0')                                       # the slicer's tool of slot 1, later in the job
        self.assertEqual(rig.wire(), [])                          # slot 2 is in the head: nothing to change
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_a_retry_that_fails_again_records_it_when_it_finally_runs(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)
        failed_refill(rig)
        with self.assertRaises(GcodeError):
            rig.gcode.run('BASE_RESUMEPRINT')                     # slot 2 still does not feed
        self.assertEqual(rig.ams.refilled, {})
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.ams.refilled, {1: 2})

    def test_the_target_loaded_by_hand_in_the_pause_records_it_too(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)
        failed_refill(rig)
        rig.arrive_after = rig.catches + 3
        rig.gcode.run('P1', T='2')                                # the refill's slot, loaded by hand
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(pr.resumed, 1)
        self.assertEqual(rig.ams.refilled, {1: 2})

    def test_a_change_by_hand_in_the_pause_records_nothing(self):
        for tool, slot in (('T0', 1), ('T1', 2)):                 # back to slot 1 refilled, or to slot 2 by hand
            with self.subTest(tool):
                rig, pr, gm, head = printing_rig(arrive_after=None)
                failed_refill(rig)
                rig.arrive_after = rig.catches + 3
                rig.gcode.run(tool)
                self.assertEqual(rig.ams.motion.loaded, slot)
                self.assertIsNone(rig.ams.motion.pending_change)
                rig.gcode.run('BASE_RESUMEPRINT')
                self.assertEqual(pr.resumed, 1)
                self.assertEqual(rig.ams.refilled, {})
                self.assertEqual(self.took_over(rig), [])

    def test_the_end_of_the_job_forgets_it(self):
        rig, pr, gm, head = printing_rig(arrive_after=None)
        failed_refill(rig)
        rig.printer.print_stats.state = 'cancelled'
        rig.ams._z_tick(rig.reactor.t)
        self.assertIsNone(rig.ams.refill_owed)


class TestFailureOnTheWayBack(unittest.TestCase):
    def test_the_pause_takes_the_print_position_and_absolute_extrusion(self):
        rig, pr, gm, head = printing_rig()
        fail_on(rig, lambda s: RETURN in s)
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        # the change's settings came back before the pause was taken ...
        self.assertTrue(rig.gcode.scripts[-2].endswith('RESTORE_GCODE_STATE NAME=arco_ams_change'))
        # ... and the pause resumes at the part, in the print's own extrusion mode -- not at the wiper with M83
        self.assertEqual(gm.saved_states['PAUSE_STATE'], {'last_position': PRINT_POS, 'absolute_extrude': True})
        self.assertIsNone(rig.ams.motion.failed_state)

    def test_the_new_slot_is_in_so_resume_does_not_change_again(self):
        rig, pr, gm, head = printing_rig()
        undo = fail_on(rig, lambda s: RETURN in s)
        rig.gcode.run('T1')
        undo()
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertIsNone(rig.ams.motion.pending_change)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), [])
        self.assertEqual(pr.resumed, 1)
        self.assertEqual(head, {'pos': PRINT_POS, 'abs': True})

    def test_the_start_purge_hands_over_the_start_position_too(self):
        rig, pr, gm, head = printing_rig()
        rig.printer.extra['extruder'] = m.Status(target=245., temperature=245.)
        fail_on(rig, lambda s: RETURN in s)
        rig.gcode.run('T0')                                       # slot 1 in the head at the start: start_prime
        self.assertTrue(pr.paused)
        self.assertEqual(gm.saved_states['PAUSE_STATE'], {'last_position': PRINT_POS, 'absolute_extrude': True})


def ams_push(rig, pr, raw):
    """a +PAUSE the AMS pushes on its own, read by the poll; the PAUSE the driver runs from its reactor callback
    reaches the fake pause_resume here (the rig only records callback scripts)"""
    n = len(rig.gcode.scripts)
    rig.ports[0].rx.extend(raw)
    rig.reactor.pause(rig.reactor.t + 2.)
    if '[cb] PAUSE' in rig.gcode.scripts[n:]:
        pr.pause()


class TestResumeAfterAnAmsPause(unittest.TestCase):
    """2026-12-03, test printer: +PAUSE:4 (the spool in the print's slot would not unwind) paused the print with
    filament still in the head. RESUME did nothing for the AMS, which had stopped feeding -- the print went on and
    printed empty. Now the resume feeds the slot again first, and a new +PAUSE meanwhile keeps it paused."""

    def test_the_slot_of_the_print_is_fed_again_on_resume(self):
        rig, pr, gm, head = printing_rig()
        ams_push(rig, pr, b'+PAUSE:4,1')
        self.assertTrue(pr.paused)
        self.assertTrue(rig.ams.motion.work_mode_due)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MC', 'T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # no cut, no change
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertFalse(rig.ams.motion.busy)

    def test_a_pause_that_names_no_slot_counts_too(self):
        rig, pr, gm, head = printing_rig()
        ams_push(rig, pr, b'+PAUSE:7')
        self.assertTrue(pr.paused)
        self.assertTrue(rig.ams.motion.work_mode_due)

    def test_a_pause_about_another_slot_or_the_dryer_owes_no_feed(self):
        for raw in (b'+PAUSE:7,2', b'+PAUSE:e,1'):
            rig, pr, gm, head = printing_rig()
            ams_push(rig, pr, raw)
            self.assertFalse(rig.ams.motion.work_mode_due, raw)

    def test_a_new_pause_during_the_feed_keeps_the_print_paused(self):
        rig, pr, gm, head = printing_rig()
        ams_push(rig, pr, b'+PAUSE:4,1')
        real = rig.ams.motion.refeed

        def refeed(*a, **kw):                                     # the spool still does not unwind
            real(*a, **kw)
            rig.ams.pause_seq += 1
            rig.ams.pauses.append((rig.ams.pause_seq, '4', 1))
        rig.ams.motion.refeed = refeed
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('+PAUSE:4', str(e.exception))
        self.assertIn('still paused', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertTrue(rig.ams.motion.work_mode_due)            # the next RESUME tries again
        self.assertEqual((rig.ams.fail[0], rig.ams.fail[3]), ('ams_pause', 'RESUME'))
        rig.ams.motion.refeed = real                              # untangled: it goes on
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(rig.ams.motion.work_mode_due)


if __name__ == '__main__':
    unittest.main()
