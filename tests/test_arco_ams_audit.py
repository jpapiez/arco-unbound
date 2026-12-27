"""arco_ams after the audit of 2026-11-26: the cases in which a sequence cut the wrong filament, ran in a running
print, or left its own settings behind when it failed. Against the fakes of test_arco_ams_motion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
from test_arco_ams import GcodeError            # noqa: E402

FULL, EMPTY = [(0., 0.21)], [(0., 0.47)]        # the toolhead sensor: filament / none


class GcodeMove(m.Status):
    """gcode_move with Klipper's saved states (SAVE_GCODE_STATE NAME=...)"""

    def __init__(self, **kw):
        m.Status.__init__(self, **kw)
        self.saved_states = {}


class PauseResume(object):
    def __init__(self, paused=False):
        self.paused = paused

    def get_status(self, eventtime):
        return {'is_paused': self.paused}


class FromFile(object):
    cmd_from_sd = True


def loaded_rig(slot=4, **kw):
    """a rig with `slot` loaded by hand and the wire / script lists empty again"""
    rig = m.MotionRig(**kw)
    rig.gcode.run('P1', T=str(slot), S='240')
    del rig.sent[:]
    rig.gcode.scripts[:] = []
    rig.gcode.out[:] = []
    return rig


class TestUnloadOfAnotherSlot(unittest.TestCase):
    def test_only_that_slot_rolls_back_and_nothing_is_cut(self):
        rig = loaded_rig(4)
        rig.gcode.run('P1', B='2', S='230')
        self.assertEqual(rig.wire(), ['MC', 'B2', 'RD', 'M0'])           # no AP: nothing was cut
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(rig.ams.motion.loaded, 4)                       # the slot in the head is still known
        self.assertFalse(any(s.startswith(('M109', 'G1', 'G28')) for s in rig.gcode.scripts))   # the head stays
        self.assertEqual([x for x in rig.markers() if not x.startswith('+AMSCONNECT')],
                         ['+P1START:0,2', '+P1Bn:0,2', '+B:0,2', '+B:1,2', '+P1Bn:1,2', '+P1END:0,2'])
        self.assertFalse(rig.ams.motion.busy)

    def test_in_a_paused_print_the_ams_rests_and_resume_owes_the_work_mode(self):
        rig = loaded_rig(4)
        rig.printer.print_stats.state = 'paused'
        rig.ams.watch.mode = 1
        rig.gcode.run('P1', B='2')
        self.assertEqual(rig.wire(), ['MC', 'B2', 'RD', 'M0'])           # at rest: no red slot a minute later
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertEqual(rig.cuts(), [])

    def test_the_slot_in_the_head_is_unloaded_as_before(self):
        rig = loaded_rig(4)
        rig.gcode.run('P1', B='4')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'B4'])
        self.assertEqual(len(rig.cuts()), 1)
        self.assertIsNone(rig.ams.motion.loaded)

    def test_a_cut_that_failed_keeps_the_slot(self):
        rig = loaded_rig(3)
        rig.gcode.on_script = lambda script: None                        # the cutter moves, the strand stays
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', B='3')
        self.assertIn('check the cutter', str(e.exception))
        self.assertEqual(rig.ams.motion.loaded, 3)                       # was None: the next change met "unknown"


class TestByHandInARunningPrint(unittest.TestCase):
    def test_refused_without_touching_anything(self):
        for name, params in (('P1', {'B': '1'}), ('P1', {'T': '2'}), ('P2', {'A': '2'}), ('P11', {'T': '1'})):
            rig = loaded_rig(1)
            rig.printer.print_stats.state = 'printing'
            with self.assertRaises(GcodeError) as e:
                rig.gcode.run(name, **params)
            self.assertIn('a print is running', str(e.exception), name)
            self.assertEqual(rig.wire(), [], name)
            self.assertEqual(rig.gcode.scripts, [], name)                # no move, no cut -- and no PAUSE either
            self.assertEqual(rig.ams.motion.loaded, 1, name)
            self.assertFalse(rig.ams.motion.busy)

    def test_what_the_print_file_sends_runs(self):
        rig = loaded_rig(1)
        rig.printer.print_stats.state = 'printing'
        rig.printer.extra['virtual_sdcard'] = FromFile()
        rig.gcode.run('P1', B='1')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'B1'])

    def test_start_and_end_of_a_print_still_talk_to_the_ams(self):
        rig = loaded_rig(1)
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P2', A='1')
        rig.gcode.run('P2', A='7')
        self.assertEqual(rig.wire(), ['AP', 'RD', 'M0'])

    def test_park_is_for_the_pause_not_for_the_running_print(self):
        rig = loaded_rig(3)
        rig.printer.print_stats.state = 'printing'
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_PARK')
        self.assertIn('not for a running print', str(e.exception))
        self.assertEqual(rig.wire(), [])
        rig.printer.print_stats.state = 'paused'                         # the display's "only into the buffer"
        rig.ams.watch.mode = 1
        rig.gcode.run('ARCO_AMS_PARK')
        self.assertEqual(rig.wire(), ['MC', 'H3', 'G3', 'RD', 'M0'])     # at rest until RESUME (2026-11-27)
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertEqual(len(rig.cuts()), 1)


class TestFailedChange(unittest.TestCase):
    def rig(self, paused=False):
        rig = m.MotionRig(arrive_after=None)                             # the new filament never arrives
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        gm = rig.printer.extra['gcode_move'] = GcodeMove(gcode_position=[150., 150., 0.6, 100.])
        rig.printer.extra['pause_resume'] = PauseResume(paused)
        if paused:
            gm.saved_states['PAUSE_STATE'] = {'last_position': [10., 20., 0.4, 50.]}
        plain = rig.on_script

        def on_script(script):
            if script.startswith('SAVE_GCODE_STATE NAME=arco_ams_change'):
                gm.saved_states['arco_ams_change'] = {'last_position': [150., 150., 0.6, 100.], 'absolute_extrude': True}
            elif script == 'PAUSE' and not paused:
                gm.saved_states['PAUSE_STATE'] = {'last_position': [123., 322., 1.6, 109.], 'absolute_extrude': False}
            plain(script)
        rig.gcode.on_script = on_script
        return rig, gm

    def test_the_print_gets_its_settings_back_before_the_pause(self):
        rig, gm = self.rig()
        rig.gcode.run('T1')                                              # no GcodeError: the print survives
        s = rig.gcode.scripts
        self.assertEqual(s[-1], 'PAUSE')
        # the print's nozzle target (not the purge's 250), both fans as they were, the saved modes
        self.assertEqual(s[-2], 'M104 S245\nM106 S153\nM106 P2 S255\nRESTORE_GCODE_STATE NAME=arco_ams_change')
        self.assertFalse(rig.ams.motion.busy)
        self.assertIsNone(rig.ams.motion.failed_state)

    def test_resume_returns_to_the_part_not_to_where_the_change_stopped(self):
        rig, gm = self.rig()
        rig.gcode.run('T1')
        self.assertEqual(gm.saved_states['PAUSE_STATE'],
                         {'last_position': [150., 150., 0.6, 100.], 'absolute_extrude': True})
        self.assertIsNot(gm.saved_states['PAUSE_STATE'], gm.saved_states['arco_ams_change'])   # a copy

    def test_a_print_that_was_paused_already_keeps_its_older_pause(self):
        rig, gm = self.rig(paused=True)
        rig.printer.print_stats.state = 'paused'
        rig.gcode.run('T1')
        self.assertEqual(gm.saved_states['PAUSE_STATE'], {'last_position': [10., 20., 0.4, 50.]})

    def test_at_idle_the_swap_ends_at_the_target_from_before(self):
        rig = loaded_rig(4)
        rig.printer.extra['extruder'] = m.Status(target=0.)
        rig.arrive_after = None                                          # slot 2 never arrives
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='2', S='230')
        self.assertIn('RESTORE_GCODE_STATE NAME=arco_ams_change', rig.joined())
        self.assertEqual(rig.gcode.scripts[-1], 'M104 S0')               # was left at the purge temperature
        self.assertNotIn('PAUSE', rig.gcode.scripts)

    def test_a_change_that_works_is_untouched(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        rig.gcode.run('T1')
        self.assertEqual(rig.joined().count('RESTORE_GCODE_STATE NAME=arco_ams_change'), 1)
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertEqual(rig.ams.motion.loaded, 2)


class TestPauseFromTheAmsDuringASequence(unittest.TestCase):
    def push_during_the_wipe(self, rig, code=b'+PAUSE:c,2\n'):
        plain, sent = rig.on_script, []

        def on_script(script):
            if script.startswith('G1 X') and 'F8000' in script:          # the wipe: the feed is long over
                if not sent:
                    sent.append(1)
                    rig.ports[0].rx.extend(code)
                    rig.reactor.pause(rig.reactor.t + 0.3)
            plain(script)
        rig.gcode.on_script = on_script
        return sent

    def test_a_pause_pushed_during_the_purge_pauses_when_the_change_is_over(self):
        rig = m.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb(FULL)
        sent = self.push_during_the_wipe(rig)
        rig.gcode.run('T1')
        self.assertTrue(sent)
        self.assertIn('+T:1,2', rig.gcode.out)                           # the change itself finished
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')                 # was: the print went on without feed
        self.assertTrue(any('during T1' in o for o in rig.gcode.out))

    def test_the_end_of_a_print_is_never_paused_by_it(self):
        rig = loaded_rig(1)
        rig.printer.print_stats.state = 'printing'
        rig.ams.ams_pause = None
        plain = rig.ports[0].write

        def write(data):
            n = plain(data)
            if data.startswith(b'RD'):
                rig.ports[0].rx.extend(b'+PAUSE:7,1\n')
            return n
        rig.ports[0].write = write
        rig.gcode.run('P2', A='7')
        self.assertNotIn('PAUSE', rig.gcode.scripts)

    def test_resume_stays_paused_when_the_ams_stops_during_the_refeed(self):
        rig, pr = m.TestRefeedOnResume.rig(None)
        sent = self.push_during_the_wipe(rig)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertTrue(sent)
        self.assertIn('+PAUSE:c', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertFalse(rig.ams.motion.busy)


class TestCutterCheck(unittest.TestCase):
    def test_heats_before_the_feed_and_cools_again(self):
        rig = m.MotionRig()
        rig.printer.extra['extruder'] = m.Status(target=0.)
        rig.gcode.run('P11', T='1')
        j = rig.joined()
        self.assertLess(j.index('M109 S230'), j.index('G1 E5 F150'))     # cold, Klipper refuses the catch pushes
        self.assertEqual(rig.gcode.scripts[-1], 'M104 S0')


if __name__ == '__main__':
    unittest.main()
