"""arco_ams after the review of 2026-11-27: no exception from a reactor callback or timer (Klipper shuts down on one),
an AMS too warm to print stops a feed at once, a +PAUSE left from before or about another slot does not pause a
print, RESUME waits for a set nozzle target, a failed cutter check does not leave the nozzle hot, the watch forgets
the kept pause target at the end of a job, and in Beacon mode a Z home is refused in a paused print. Against the
fakes of test_arco_ams_motion; the Beacon macro rendered with jinja2 as in test_unbound_macros (runs where jinja2
is installed)."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'klippy-extras'))   # without conftest (unittest)

import test_arco_ams_motion as m                # noqa: E402
import test_pause_nozzle as pn                  # noqa: E402
import test_unbound_macros as um                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402
import arco_ams                                 # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none
KEPT = 'gcode_macro _UNBOUND_PAUSE_NOZZLE'
RESET = 'SET_GCODE_VARIABLE MACRO=_UNBOUND_PAUSE_NOZZLE VARIABLE=target VALUE=0'
CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config')
BEACON = os.path.join(CONFIG, 'templates', 'beacon.cfg.template')


def raising(script):
    raise GcodeError('refused: %s' % script)


def push_on(rig, when, code):
    """push `code` from the AMS port the first time a script matching `when` runs; returns a list that is filled
    once it was pushed"""
    plain, sent = rig.gcode.on_script, []

    def on_script(script):
        if when(script) and not sent:
            sent.append(1)
            rig.ports[0].rx.extend(code)
            rig.reactor.pause(rig.reactor.t + 0.3)
        plain(script)
    rig.gcode.on_script = on_script
    return sent


def resume_rig(loaded=None, mode=1):
    """a rig with the RESUME hook in place; RESUME from a command reaches it the way the macro's BASE_RESUMEPRINT
    does, and the callback path (run_script) runs the command it names"""
    rig, pr = m.TestRefeedOnResume.rig(None, mode=mode, loaded=loaded)
    rig.gcode.error = GcodeError                   # Klipper: gcode.error is the class gcmd.error raises
    plain = rig.gcode.on_script

    def on_script(script):
        plain(script)
        if script == 'RESUME':
            rig.gcode.cmds['BASE_RESUMEPRINT'](m.Gcmd(rig.gcode, {}))
    rig.gcode.on_script = on_script

    def run_script(script):                        # from a reactor callback: the command itself runs
        rig.gcode.scripts.append('[cb] ' + script)
        if script in rig.gcode.cmds:
            rig.gcode.run(script)
    rig.gcode.run_script = run_script
    return rig, pr


# -- finding 1: no exception into the reactor --------------------------------------------------------------------
class TestCoolDownResume(unittest.TestCase):
    def test_a_refused_resume_after_the_cool_down_stays_paused(self):
        # the change failed with an empty head (loaded = None); after the cool-down RESUME wants to refeed and
        # refeed() refuses: that gcode.error must not leave the command (it ran from a reactor callback)
        rig, pr = resume_rig(loaded=None)
        rig.adc.cb(EMPTY)
        rig.ams._hot_begin('f')
        rig.gcode.run('_UNBOUND_AMS_COOL_CHECK')     # was: GcodeError out of the command, into the reactor
        self.assertEqual(pr.resumed, 0)
        self.assertTrue(pr.paused)
        self.assertIsNone(rig.ams.hot)
        self.assertEqual(rig.ams.hot_timer.when, rig.reactor.NEVER)     # no new try fires
        self.assertFalse(rig.ams.motion.busy)
        self.assertTrue(any('RESUME was refused' in o and 'which slot this print uses is not known' in o
                            for o in rig.gcode.out), rig.gcode.out)
        rig.ams.motion.loaded = 2                     # the owner loads the slot on the AMS page ...
        rig.gcode.run('BASE_RESUMEPRINT')             # ... and resumes by hand
        self.assertEqual(pr.resumed, 1)

    def test_the_whole_way_from_the_hot_push_to_the_paused_print(self):
        # multi-colour print, the AMS pushes +PAUSE:f,0 during the change; later the timer tries the work mode
        # again, the AMS takes it, RESUME is refused -- and Klipper keeps running with the print paused
        rig, pr = resume_rig(loaded=1)
        rig.arrive_after = None
        pr.paused = False
        rig.printer.print_stats.state = 'printing'
        rig.adc.cb(FULL)
        sent = push_on(rig, lambda s: 'G1 E5 F150' in s, b'+PAUSE:f,0\n')
        rig.gcode.run('T1')                           # no GcodeError: the print survives the failed change
        self.assertTrue(sent)
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertIsNotNone(rig.ams.hot)
        pr.paused, rig.printer.print_stats.state = True, 'paused'       # what Klipper's PAUSE does
        rig.reactor.pause(rig.reactor.t + arco_ams.HOT_FIRST + 1.)      # the timer: must not raise
        self.assertIn('[cb] _UNBOUND_AMS_COOL_CHECK', rig.gcode.scripts)
        self.assertEqual(pr.resumed, 0)
        self.assertTrue(pr.paused)
        self.assertIsNone(rig.ams.hot)
        self.assertFalse(rig.ams.motion.busy)


class TestHotPushDuringAFeed(unittest.TestCase):
    def test_too_warm_stops_the_feed_at_once(self):
        rig = m.MotionRig(arrive_after=None)
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        sent = push_on(rig, lambda s: 'G1 E5 F150' in s, b'+PAUSE:f,0\n')
        rig.gcode.run('T1')
        self.assertTrue(sent)
        self.assertFalse(any('ignored while feeding' in o for o in rig.gcode.out), rig.gcode.out)
        self.assertTrue(any('the AMS reported +PAUSE:f' in o for o in rig.gcode.out), rig.gcode.out)
        self.assertEqual(rig.catches, 1)              # was: catch pushes until 2 x feed timeout
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')

    def test_a_pause_about_another_slot_is_still_ignored(self):
        rig = m.MotionRig(arrive_after=2)
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        sent = push_on(rig, lambda s: 'G1 E5 F150' in s, b'+PAUSE:7,1\n')
        rig.gcode.run('T1')
        self.assertTrue(sent)
        self.assertTrue(any('ignored while feeding channel 2' in o for o in rig.gcode.out), rig.gcode.out)
        self.assertIn('+T:1,2', rig.gcode.out)
        self.assertNotIn('PAUSE', rig.gcode.scripts)


class TestCallbacksNeverRaise(unittest.TestCase):
    def test_pause_from_a_port_event(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.ensure_open()
        rig.gcode.run_script = raising                # PAUSE refused
        rig.ports[0].rx.extend(b'+PAUSE:7,1\n')
        rig.reactor.pause(rig.reactor.t + 0.2)        # was: GcodeError out of the reactor
        self.assertTrue(any(o.startswith('!! arco_ams: PAUSE failed') for o in rig.gcode.out), rig.gcode.out)

    def test_the_cool_check_timer(self):
        rig = m.MotionRig()
        rig.ams.hot = 'f'
        rig.gcode.run_script = raising
        t = rig.reactor.t
        self.assertEqual(rig.ams._hot_tick(t), t + arco_ams.HOT_RETRY)
        self.assertTrue(any('_UNBOUND_AMS_COOL_CHECK failed' in o for o in rig.gcode.out), rig.gcode.out)

    def test_the_feed_watchdog(self):
        rig = m.MotionRig()
        rig.ams.motion.feeding = 1
        rig.ams.feed_idle = arco_ams.FEED_IDLE_LOOKS - 1
        rig.printer.extra['idle_timeout'] = m.Status(state='Idle')
        rig.gcode.run_script = raising
        t = rig.reactor.t
        self.assertEqual(rig.ams._feed_tick(t), t + arco_ams.FEED_CHECK)
        self.assertTrue(any('ARCO_AMS_FEED ENABLE=0 failed' in o for o in rig.gcode.out), rig.gcode.out)


# -- finding 2: a stale or foreign +PAUSE --------------------------------------------------------------------------
class TestPauseLook(unittest.TestCase):
    def test_a_warm_push_at_idle_does_not_pause_a_standalone_print(self):
        rig = m.MotionRig()
        rig.ams.ensure_open()
        rig.ports[0].rx.extend(b'+PAUSE:e,0\n')       # at idle: relayed, kept in ams_pause
        rig.reactor.pause(rig.reactor.t + 0.2)
        self.assertIsNotNone(rig.ams.ams_pause)
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P0', M='3')
        rig.gcode.run('T0')                           # the start G-code's T0 ...
        rig.gcode.run('T1')                           # ... and any later one
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertEqual(rig.wire(), [])

    def test_a_push_about_another_slot_during_the_purge_does_not_pause(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        sent = push_on(rig, lambda s: s.startswith('G1 X') and 'F8000' in s, b'+PAUSE:7,3\n')   # the wipe
        rig.gcode.run('T1')
        self.assertTrue(sent)
        self.assertIn('+T:1,2', rig.gcode.out)
        self.assertNotIn('PAUSE', rig.gcode.scripts)

    def test_a_warm_push_during_the_purge_still_pauses(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        push_on(rig, lambda s: s.startswith('G1 X') and 'F8000' in s, b'+PAUSE:f,0\n')
        rig.gcode.run('T1')
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')

    def test_a_push_about_another_slot_during_the_refeed_lets_the_print_resume(self):
        rig, pr = m.TestRefeedOnResume.rig(None)      # slot 2 refeeds
        push_on(rig, lambda s: s.startswith('G1 X') and 'F8000' in s, b'+PAUSE:7,3\n')
        rig.gcode.run('BASE_RESUMEPRINT')             # was: GcodeError, still paused
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(rig.ams.motion.busy)


# -- finding 3: a set target that is not reached yet ---------------------------------------------------------------
class TestResumeWaitsForTheTarget(unittest.TestCase):
    def test_heating_to_a_set_target_is_waited_for(self):
        r = pn.rig(target=240., temperature=190.)     # switched on by hand at 240, RESUME at 190
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['M109 S240', '<resume>'])
        self.assertTrue(any('waiting for the nozzle to reach 240 C' in o for o in r.gcode.out), r.gcode.out)

    def test_close_to_the_target_goes_on_at_once(self):
        r = pn.rig(target=240., temperature=236.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(r.gcode.scripts, ['<resume>'])


# -- finding 4: a failed cutter check --------------------------------------------------------------------------------
class TestCutterCheckFailure(unittest.TestCase):
    def test_the_nozzle_goes_back_to_its_target_when_a_step_fails(self):
        rig = m.MotionRig(arrive_after=None)          # the feed never arrives
        rig.printer.extra['extruder'] = m.Status(target=0.)
        with self.assertRaises(GcodeError):
            rig.gcode.run('P11', T='1')
        temps = [s for s in rig.gcode.scripts if s.startswith(('M104', 'M109'))]
        self.assertEqual(temps[0], 'M109 S230')
        self.assertEqual(temps[-1], 'M104 S0')         # was: left at 230 C at idle
        self.assertFalse(rig.ams.motion.busy)


# -- finding 6: the kept pause target at the end of a job -------------------------------------------------------------
class TestWatchForgetsTheKeptTarget(unittest.TestCase):
    def ended(self, kept=None, run_script=None):
        r = m.MotionRig()
        if kept is not None:
            r.printer.extra[KEPT] = m.Status(target=kept)
        if run_script is not None:
            r.gcode.run_script = run_script
        r.ams.watch.in_job = True
        r.printer.print_stats.state = 'cancelled'
        r.ams.watch.check(r.reactor.t)
        return r

    def test_a_paused_print_that_ended_without_print_end_forgets_it(self):
        r = self.ended(kept=215.)
        self.assertIn('[cb] ' + RESET, r.gcode.scripts)           # through a callback, not from the timer
        self.assertNotIn(RESET, r.gcode.scripts)

    def test_nothing_kept_or_no_macro_sends_nothing(self):
        for kept in (None, 0.):
            r = self.ended(kept=kept)
            self.assertFalse(any(RESET in s for s in r.gcode.scripts), kept)

    def test_a_refusal_does_not_reach_the_timer(self):
        r = self.ended(kept=215., run_script=raising)
        self.assertTrue(any('failed' in o for o in r.gcode.out), r.gcode.out)


# -- finding 5: Beacon mode, G28 in a paused print ----------------------------------------------------------------------
@unittest.skipIf(um.jinja2 is None, 'jinja2 missing')
class TestBeaconG28(unittest.TestCase):
    def setUp(self):
        self.env = um.jinja2.Environment('{%', '%}', '{', '}')
        self.text = um.gcode(BEACON)['gcode_macro G28']

    def render(self, rawparams='', paused=None):
        params = {}
        for word in rawparams.split():
            params[word[0].upper()] = word[1:]
        printer = {} if paused is None else {'pause_resume': {'is_paused': paused}}
        out = self.env.from_string(self.text).render(params=params, rawparams=rawparams, printer=printer,
                                                     action_raise_error=um.refuse)
        return [ln.strip() for ln in out.splitlines() if ln.strip()]

    def test_passes_through_when_not_paused(self):
        for raw in ('', 'X', 'Y', 'Z', 'X Y', 'X Y Z', 'X0 Y0'):
            self.assertEqual(self.render(raw, paused=False), [('G28.1 ' + raw).strip()], raw)
            self.assertEqual(self.render(raw), [('G28.1 ' + raw).strip()], raw)     # no [pause_resume]

    def test_a_z_home_is_refused_in_a_pause(self):
        for raw in ('', 'Z', 'X Y Z', 'Z0'):
            with self.assertRaises(um.Refused) as e:
                self.render(raw, paused=True)
            self.assertIn('G28 refused: a print is paused', str(e.exception))

    def test_x_y_alone_stays_possible_in_a_pause(self):
        for raw in ('X', 'Y', 'X Y', 'X0 Y0'):
            self.assertEqual(self.render(raw, paused=True), ['G28.1 ' + raw], raw)

    def test_the_same_message_as_honest_homing(self):
        def message(text):
            return re.search(r'action_raise_error\("([^"]+)"\)', text).group(1)
        homing = um.gcode(um.HOMING)['homing_override']
        self.assertEqual(message(self.text), message(homing))

    def test_renamed_once_and_nowhere_else(self):
        self.assertEqual([ln.split(':', 1)[1].strip() for ln in um.sections(BEACON)['gcode_macro G28']
                          if ln.startswith('rename_existing:')], ['G28.1'])
        for root, _, files in os.walk(CONFIG):
            for name in files:
                path = os.path.join(root, name)
                if path == os.path.join(CONFIG, 'templates', 'beacon.cfg.template') or not name.endswith(
                        ('.cfg', '.template')):
                    continue
                with open(path, encoding='utf-8') as f:
                    text = f.read()
                self.assertNotRegex(text, r'(?m)^\[gcode_macro G28\]', path)
                self.assertNotRegex(text, r'(?m)^rename_existing:\s*G28', path)


if __name__ == '__main__':
    unittest.main()
