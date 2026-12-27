"""A long pause: _UNBOUND_IDLE_TIMEOUT switches the nozzle off after an hour (bed and motors stay on) and keeps the
target in _UNBOUND_PAUSE_NOZZLE. arco_ams heats back to it in front of Klipper's resume, before the refeed and
before the print goes on -- in every stage, on every printer with [pause_resume]. Against the fakes of
test_arco_ams_motion (the resume hook as in its TestRefeedOnResume)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
import arco_ams                                 # noqa: E402

KEPT = 'gcode_macro _UNBOUND_PAUSE_NOZZLE'
RESET = 'SET_GCODE_VARIABLE MACRO=_UNBOUND_PAUSE_NOZZLE VARIABLE=target VALUE=0'
FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none


class PauseResume(m.FakePauseResume):
    """Klipper's pause_resume; its resume leaves a mark in the script list, so the order can be checked"""

    def __init__(self, scripts, paused=True):
        m.FakePauseResume.__init__(self)
        self.scripts, self.paused = scripts, paused

    def cmd_RESUME(self, gcmd):
        self.scripts.append('<resume>')
        m.FakePauseResume.cmd_RESUME(self, gcmd)


def rig(stage='motion', paused=True, target=0., temperature=None, kept=None, pause_temp=None, mode=3,
        sensor=FULL, ready=False, prime=0.):
    """a paused print; `kept` = what _UNBOUND_IDLE_TIMEOUT kept (None: the macro is not there); `prime` = the
    purge after a reheat (resume_purge, 0 = off: the tests of the heating look at the heating alone)"""
    r = m.MotionRig(values={'stage': stage})
    r.ams.motion.resume_purge = prime
    pr = PauseResume(r.gcode.scripts, paused)
    r.printer.extra['pause_resume'] = pr
    ex = {'target': target}
    if temperature is not None:
        ex['temperature'] = temperature
    r.printer.extra['extruder'] = m.Status(**ex)
    if kept is not None:
        r.printer.extra[KEPT] = m.Status(target=kept)
    cmds = r.gcode.cmds

    def register(name, func, desc=None):
        if func is None:
            return cmds.pop(name, None)
        assert name not in cmds, name
        cmds[name] = func
    r.gcode.register_command = register
    klipper = (lambda f: (lambda params: f(params)))
    r.original = cmds['BASE_RESUMEPRINT'] = klipper(klipper(pr.cmd_RESUME))
    r.gcode.base_gcode_handlers = cmds

    # the commands act on the fakes the way Klipper does: M109 sets the target and waits for it, the reset clears
    first = r.on_script

    def on_script(script):
        first(script)
        for ln in script.split('\n'):
            if ln.startswith('M109 S') or ln.startswith('M104 S'):
                t = float(ln.split()[1][1:])
                r.printer.extra['extruder'].kw['target'] = t
                if ln.startswith('M109'):
                    r.printer.extra['extruder'].kw['temperature'] = t
            elif ln == RESET:
                r.printer.extra[KEPT].kw['target'] = 0
    r.gcode.on_script = on_script

    if ready:
        with mock.patch.object(arco_ams, 'RELEASE_FILE', os.path.join(tempfile.gettempdir(), 'no-such-release')):
            r.ams._handle_ready()
    else:
        r.ams._hook_resume()
    r.ams.ensure_open()
    r.printer.print_stats.state = 'paused' if paused else 'printing'
    r.ams.watch.mode = mode
    r.ams.motion.loaded = 2
    r.ams.motion.pause_temp = pause_temp
    r.adc.cb(sensor)
    del r.gcode.scripts[:]
    del r.gcode.out[:]
    del r.sent[:]
    r.pr = pr
    return r


def heats(r):
    return [s for s in r.gcode.scripts if s.startswith('M109')]


PRIME = 'SAVE_GCODE_STATE NAME=arco_ams_resume_prime\nM83'
PRIMED = 'RESTORE_GCODE_STATE NAME=arco_ams_resume_prime'
UNRETRACT = ('SAVE_GCODE_STATE NAME=arco_ams_unretract\nM83\nG1 E2.0 F1800\n'
             'RESTORE_GCODE_STATE NAME=arco_ams_unretract')


class TestPrimeAfterReheat(unittest.TestCase):
    """2026-11-27: RESUME after a long pause heated the nozzle back and went straight on. PAUSE does not retract,
    so the nozzle had oozed while it heated: the print went on from a partly empty nozzle with a drop on it. Now a
    short purge at the chute and the wipe come first, and the 2 mm the purge pulls in are given back."""

    def test_after_a_reheat_purge_wipe_then_the_resume(self):
        r = rig(kept=215., prime=8.)
        r.gcode.run('BASE_RESUMEPRINT')
        s = r.gcode.scripts
        order = [s.index('M109 S215'), s.index(PRIME),
                 next(i for i, x in enumerate(s) if x.startswith('G1 E8.00 F250')),
                 next(i for i, x in enumerate(s) if 'F8000' in x),              # the wipe
                 s.index(PRIMED), s.index(UNRETRACT), s.index('<resume>')]
        self.assertEqual(order, sorted(order), s)
        self.assertEqual(s[-1], '<resume>')
        self.assertEqual(r.pr.resumed, 1)
        self.assertFalse(r.ams.motion.busy)
        self.assertTrue(any('heated back' in o for o in r.gcode.out), r.gcode.out)

    def test_a_target_set_by_hand_and_waited_for_counts_as_a_reheat(self):
        r = rig(target=215., temperature=40., prime=8.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertIn(PRIME, r.gcode.scripts)
        self.assertIn(UNRETRACT, r.gcode.scripts)

    def test_no_reheat_no_purge(self):
        r = rig(target=215., temperature=214., prime=8.)                 # a short pause: the nozzle stayed hot
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['<resume>'])

    def test_nothing_kept_and_cold_resumes_without_heating_and_without_purge(self):
        r = rig(kept=0, prime=8.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertNotIn(PRIME, r.gcode.scripts)
        self.assertEqual(r.gcode.scripts[-1], '<resume>')

    def test_switched_off_or_unhomed_it_is_the_resume_of_before(self):
        r = rig(kept=215., prime=0.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', RESET, '<resume>'])
        r = rig(kept=215., prime=8.)
        r.printer.toolhead.homed = ''
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', RESET, '<resume>'])

    def test_the_refeed_purges_already(self):
        r = rig(kept=215., mode=1, sensor=EMPTY, prime=8.)              # the toolhead ran empty: a whole load
        r.gcode.run('BASE_RESUMEPRINT')
        s = r.gcode.scripts
        self.assertTrue(any(x.startswith('SAVE_GCODE_STATE NAME=arco_ams_refeed') for x in s))
        self.assertNotIn(PRIME, s)
        self.assertNotIn(UNRETRACT, s)

    def test_a_purge_that_cannot_be_set_up_is_said_and_skipped(self):
        r = rig(kept=215., prime=8.)

        def no_positions():
            raise arco_ams.motion.MotionError('no purge position')
        r.ams.motion.positions = no_positions
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', RESET, '<resume>'])
        self.assertTrue(any('no purge before resuming' in o for o in r.gcode.out), r.gcode.out)
        self.assertFalse(r.ams.motion.busy)

    def test_status_stage_moves_nothing(self):
        r = rig(stage='status', kept=215., prime=8., ready=True)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertNotIn(PRIME, r.gcode.scripts)


class TestHeatBackOnResume(unittest.TestCase):
    def test_cold_nozzle_with_a_kept_target_heats_before_the_resume(self):
        r = rig(kept=215.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', RESET, '<resume>'])
        self.assertEqual(r.pr.resumed, 1)
        self.assertTrue(any('heating the nozzle back to 215 C before resuming' in o for o in r.gcode.out), r.gcode.out)

    def test_the_kept_target_comes_before_the_one_of_the_filament_watch(self):
        r = rig(kept=215., pause_temp=230.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(heats(r), ['M109 S215'])

    def test_without_a_kept_target_the_filament_watch_target_heats(self):
        r = rig(kept=0, pause_temp=230.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S230', '<resume>'])        # nothing kept: nothing to reset
        self.assertIsNone(r.ams.motion.pause_temp)                           # used up with the resume

    def test_warm_nozzle_does_not_heat_and_forgets_a_stale_kept_target(self):
        r = rig(target=215., temperature=214., kept=200.)                   # heated by hand during the pause
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(heats(r), [])
        self.assertEqual(r.gcode.scripts, [RESET, '<resume>'])

    def test_a_target_set_by_hand_is_waited_for(self):
        r = rig(target=215., temperature=40.)                                # M104 S215, then RESUME at once
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', '<resume>'])

    def test_cold_nozzle_and_nothing_kept_resumes_without_heating(self):
        for kept in (None, 0):                          # no macro, nothing kept
            r = rig(kept=kept)
            r.gcode.run('BASE_RESUMEPRINT')
            self.assertEqual(r.gcode.scripts, ['<resume>'], kept)
            self.assertEqual(r.pr.resumed, 1, kept)
            self.assertTrue(any('no temperature was kept for this pause' in o for o in r.gcode.out), r.gcode.out)
        r = rig(kept=120.)                              # too cold to print counts as nothing kept, and is cleared
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, [RESET, '<resume>'])

    def test_pause_at_the_print_start_resumes_into_the_files_own_heating(self):
        # UNBOUND_PRINT_START MULTI=1 ends with PAUSE before the file heats: nozzle cold, nothing kept, no error
        r = rig(kept=0, target=0., temperature=25., mode=1, sensor=FULL)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(heats(r), [])
        self.assertEqual(r.gcode.scripts, ['<resume>'])
        self.assertTrue(any('no temperature was kept for this pause' in o for o in r.gcode.out), r.gcode.out)
        self.assertFalse(r.pr.paused)

    def test_heat_comes_before_the_refeed(self):
        r = rig(kept=215., mode=1, sensor=EMPTY)        # the AMS print whose toolhead ran empty
        r.gcode.run('BASE_RESUMEPRINT')
        s = r.gcode.scripts
        self.assertEqual(s[0], 'M109 S215')
        refeed = next(i for i, x in enumerate(s) if x.startswith('SAVE_GCODE_STATE NAME=arco_ams_refeed'))
        self.assertLess(s.index(RESET), refeed)
        self.assertIn('M104 S215', s[refeed])           # the refeed takes the target heated back to
        self.assertEqual(s[-1], '<resume>')
        self.assertEqual(r.wire()[:2], ['MC', 'T2'])
        self.assertFalse(r.ams.motion.busy)

    def test_status_stage_hooks_resume_and_heats_without_refeeding(self):
        # a printer whose driver runs without motion (no AMS work): the heating still reaches its RESUME
        r = rig(stage='status', kept=215., mode=1, sensor=EMPTY, ready=True)
        self.assertIsNot(r.gcode.cmds['BASE_RESUMEPRINT'], r.original)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S215', RESET, '<resume>'])
        self.assertEqual(r.wire(), [])                  # no refeed outside the "motion" stage
        self.assertEqual(r.pr.resumed, 1)

    def test_status_stage_not_paused_passes_straight_through(self):
        r = rig(stage='status', paused=False, kept=215., ready=True)
        self.assertIsNot(r.gcode.cmds['BASE_RESUMEPRINT'], r.original)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['<resume>'])


class TestLoadByHandInTheCooledPause(unittest.TestCase):
    def test_a_load_by_hand_keeps_the_nozzle_off_and_the_kept_target(self):
        r = rig(kept=215., sensor=EMPTY)
        r.ams.motion.loaded = None
        r.gcode.run('P1', T='3', S='240')               # the load heats for itself and goes back to 0
        self.assertTrue(any(s.startswith('M104 S0') for s in r.gcode.scripts), r.gcode.scripts)
        self.assertEqual(r.printer.extra[KEPT].kw['target'], 215.)
        self.assertEqual(r.printer.extra['extruder'].kw['target'], 0.)
        del r.gcode.scripts[:]
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts[:2], ['M109 S215', RESET])
        self.assertEqual(r.gcode.scripts[-1], '<resume>')


class TestWatchForgetsAtTheJobEnd(unittest.TestCase):
    def test_a_cancelled_pause_does_not_heat_the_next_print(self):
        r = m.MotionRig()
        r.ams.motion.pause_temp = 230.
        r.ams.watch.in_job = True
        r.printer.print_stats.state = 'cancelled'
        r.ams.watch.check(r.reactor.t)
        self.assertIsNone(r.ams.motion.pause_temp)


if __name__ == '__main__':
    unittest.main()
