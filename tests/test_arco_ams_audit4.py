# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""arco_ams, 2026-12-14 (audit 4: with and without the AMS, the single-colour print). The loaded-slot rule only for
the file's own T<n> and only while the slot has filament; an empty slot said at once; naming the slot settles the
owed change; no owed change without an AMS job; the slot on record ends while no AMS is there and the head is empty;
RESUME with an empty head and nothing to feed it refused, the filament watch armed again; the work mode owed after
the AMS comes back; the tool map ends with its job; the auto-refill keeps to the material. Against the fakes of
test_arco_ams_motion, test_arco_ams_resume_change and test_refill_by_slot."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as tm               # noqa: E402
import test_arco_ams_resume_change as rc        # noqa: E402
import test_refill_by_slot as rb                # noqa: E402
from test_arco_ams import GcodeError, status_frame   # noqa: E402
from test_arco_ams_single_colour_slot import single_rig   # noqa: E402
from arco_ams import motion                     # noqa: E402
import arco_ams                                 # noqa: E402

FULL, EMPTY = rc.FULL, rc.EMPTY


class VirtualSdcard(object):
    def __init__(self, from_sd):
        self.cmd_from_sd = from_sd


def frame(rig, mask, answer=None):
    """a status frame from unit 1 with filament at the slots of `mask` (bit 0 = slot 1); `answer`: the frame the
    unit sends to the next SD (default: the same)"""
    p = rig.ports[-1]
    p.frame = status_frame(entry=mask if answer is None else answer, park=mask if answer is None else answer)
    p.rx.extend(status_frame(entry=mask, park=mask))
    rig.reactor.pause(rig.reactor.t + 0.1)


def gone(rig):
    """the AMS is unplugged: its port closes and stays closed"""
    ln = rig.ams.links[0]
    ln.exists = lambda p: False
    ln.close('device gone')


def wire(rig):
    """the tokens that went out, without the status asks"""
    return [t for t in rig.wire() if t != 'SD']


def cleared(rig):
    rig.gcode.scripts[:] = []
    rig.gcode.out[:] = []
    del rig.sent[:]


# -- 1. the loaded-slot rule only for the file's own T<n> ----------------------------------------------------------
class TestLoadedSlotOnlyForTheFile(unittest.TestCase):
    def test_a_t_typed_in_the_pause_maps_as_before(self):
        rig, pr = single_rig(loaded=3)
        pr.pause()
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 1)                 # slot 1, the T0 the owner typed
        self.assertIn('H3', rig.wire())
        self.assertFalse(any('uses the loaded slot' in o for o in rig.gcode.out))
        rig.gcode.run('T1')                                        # and on to another slot
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_the_files_t0_in_the_running_print_still_means_the_loaded_slot(self):
        rig, pr = single_rig(loaded=3)
        rig.printer.extra['virtual_sdcard'] = VirtualSdcard(True)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertEqual(rig.cuts(), [])
        self.assertIn('// arco_ams: single-colour print - T0 uses the loaded slot 3', rig.gcode.out)

    def test_a_console_t_in_the_running_print_maps_as_before(self):
        rig, pr = single_rig(loaded=3)
        rig.printer.extra['virtual_sdcard'] = VirtualSdcard(False)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 1)


# -- 2. the slot on record counts only with filament for it ----------------------------------------------------
class TestSlotOnRecordNeedsFilament(unittest.TestCase):
    def test_head_sees_filament(self):
        rig, pr = single_rig(loaded=3)
        frame(rig, 0b0001)                                         # even with slot 3 empty at the AMS
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertEqual(rig.cuts(), [])

    def test_head_empty_and_slot_3_has_filament_loads_slot_3_again(self):
        rig, pr = single_rig(loaded=3)
        rig.adc.cb(EMPTY)
        frame(rig, 0b0100)
        rig.gcode.run('T0')
        self.assertIn('arco_ams: slot 3 counts as loaded but the toolhead is empty - loading it again', rig.gcode.out)
        self.assertEqual(wire(rig), ['T3', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.ams.motion.loaded, 3)

    def test_head_empty_and_slot_3_empty_loads_slot_1(self):
        rig, pr = single_rig(loaded=3)
        rig.adc.cb(EMPTY)
        frame(rig, 0b0001)
        rig.gcode.run('T0')
        self.assertIn('// arco_ams: single-colour print - slot 3 is on record, but the toolhead and slot 3 at the '
                      'AMS are empty - T0 loads slot 1', rig.gcode.out)
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertIn('T1', wire(rig))
        self.assertFalse(pr.paused)

    def test_no_status_frame_counts_as_filament(self):
        rig, pr = single_rig(loaded=3)
        rig.adc.cb(EMPTY)
        self.assertIsNone(rig.ams.units[0].status)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertNotIn('T1', wire(rig))


# -- 3. an empty slot is said at once ---------------------------------------------------------------------------
class TestEmptySlotSaidAtOnce(unittest.TestCase):
    def nothing_fed(self, rig):
        self.assertEqual(rig.cuts(), [])
        self.assertEqual([t for t in wire(rig) if t[:1] in 'HGTJ' or t in ('MC', 'MA')], [])

    def test_a_print_change(self):
        rig, pr = single_rig(loaded=1, mode=1)
        frame(rig, 0b0001)                                         # slot 2 empty at the AMS
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.fail[:2], ('slot_empty', 2))
        self.assertIn('!! arco_ams: T1: slot 2 is empty at the AMS - put a spool into slot 2 first', rig.gcode.out)
        self.nothing_fed(rig)
        self.assertEqual(rig.ams.motion.loaded, 1)
        self.assertEqual(rig.ams.motion.pending_change[0], 2)     # owed: RESUME tries it once the spool is in

    def test_a_reload_of_the_slot_on_record(self):
        rig, pr = single_rig(loaded=3, mode=1)
        rig.adc.cb(EMPTY)
        frame(rig, 0b0011)
        rig.gcode.run('T2')                                        # slot 3, on record, head empty
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.fail[:2], ('slot_empty', 3))
        self.nothing_fed(rig)
        self.assertEqual(rig.ams.motion.loaded, 3)                 # nothing was changed on the way

    def test_a_refill(self):
        rig, pr = single_rig(loaded=1, mode=2)
        frame(rig, 0b0001)
        rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.fail[:2], ('slot_empty', 2))
        self.nothing_fed(rig)
        self.assertEqual(rig.ams.refill_owed, (1, 2))

    def test_a_load_and_a_change_by_hand(self):
        for loaded, sensor in ((None, EMPTY), (1, FULL)):
            with self.subTest(loaded=loaded):
                rig = tm.MotionRig()
                rig.ams.ensure_open()
                rig.ams.motion.loaded = loaded
                rig.adc.cb(sensor)
                frame(rig, 0b1101)
                cleared(rig)
                with self.assertRaises(GcodeError) as e:
                    rig.gcode.run('P1', T='2')
                self.assertIn('slot 2 is empty at the AMS', str(e.exception))
                self.assertEqual(rig.ams.fail[:2], ('slot_empty', 2))
                self.nothing_fed(rig)
                self.assertNotIn('M109', rig.joined())             # not heated, not homed
                self.assertEqual(rig.ams.motion.loaded, loaded)

    def test_a_spool_put_in_a_moment_ago_is_asked_for_once_more(self):
        rig, pr = single_rig(loaded=1, mode=1)
        frame(rig, 0b0001, answer=0b0011)                          # the last poll: empty; asked again: filament
        rig.gcode.run('T1')
        self.assertFalse(pr.paused)
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.wire().count('SD'), 1)


# -- 4. naming the slot settles the owed change of a single-colour print -------------------------------------------
class TestSetLoadedSettles(unittest.TestCase):
    def test_single_colour(self):
        rig, pr = single_rig(loaded=None)                          # filament at the sensor, no slot on record
        rig.gcode.run('T0')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.motion.pending_change[0], 1)
        rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='3')
        self.assertIsNone(rig.ams.motion.pending_change)
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertIn('// arco_ams: slot 3 is in the toolhead - this single-colour print goes on with it, the change '
                      'to slot 1 is no longer owed (RESUME feeds slot 3 first)', rig.gcode.out)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MA', 'T3', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertEqual(pr.resumed, 1)

    def test_multi_colour_and_a_mapped_tool_keep_it_owed(self):
        for mode, tool_map in ((1, None), (2, {'T0': '1'})):
            with self.subTest(mode=mode):
                rig, pr = single_rig(loaded=None, mode=mode)
                if tool_map:
                    rig.gcode.run('ARCO_AMS_MAP', RESET='1', **tool_map)
                rig.gcode.run('T0')
                rig.gcode.run('ARCO_AMS_SET_LOADED', SLOT='3')
                self.assertEqual(rig.ams.motion.pending_change[0], 1)
                self.assertIn('// arco_ams: slot 3 counts as loaded in the toolhead (saved)', rig.gcode.out)


# -- 5. without an AMS job a change the AMS check refuses is not owed ----------------------------------------------
class TestNoAmsJobOwesNothing(unittest.TestCase):
    def test_mode_0_pauses_once_and_resume_prints_on(self):
        for loaded, sensor in ((None, FULL), (None, EMPTY), (1, FULL)):   # unknown head, empty head, slot 1
            with self.subTest(loaded=loaded, sensor=sensor):
                rig, pr = single_rig(loaded=loaded, mode=0)
                rig.adc.cb(sensor)
                gone(rig)
                rig.gcode.run('T0')
                self.assertTrue(pr.paused)
                self.assertIsNone(rig.ams.motion.pending_change)
                self.assertIn('arco_ams: this print has no AMS work mode and the AMS is not there - the change to '
                              'slot 1 is not owed, RESUME prints on with the filament in the toolhead', rig.gcode.out)
                rig.gcode.run('BASE_RESUMEPRINT')
                self.assertEqual(pr.resumed, 1)
                self.assertFalse(pr.paused)

    def test_mode_1_with_the_ams_gone_stays_owed(self):
        rig, pr = single_rig(loaded=1, mode=1)
        gone(rig)
        rig.gcode.run('T1')
        self.assertTrue(pr.paused)
        self.assertEqual(rig.ams.motion.pending_change[0], 2)

    def test_mode_0_with_the_ams_there_keeps_the_unknown_head_owed(self):
        rig, pr = single_rig(loaded=None, mode=0)
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.fail[0], 'unknown_slot')
        self.assertEqual(rig.ams.motion.pending_change[0], 1)


# -- 6. the slot on record ends when the head runs empty while no AMS is there ------------------------------------
class TestSlotForgottenWithoutAms(unittest.TestCase):
    SAVED = '[cb] SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=0'

    def setUp(self):
        # (2026-12-14) test_released_ports_keep_it releases the ports for 900 s and never ends it; arco_ams keeps
        # that release in RELEASE_FILE. Unpatched it was the real /tmp file, and later modules' rigs read it back
        # at klippy:ready. A private file per test keeps the release here.
        p = mock.patch.object(arco_ams, 'RELEASE_FILE',
                              os.path.join(tempfile.mkdtemp(prefix='arco-ams-test-'), 'arco-ams-port.release'))
        p.start()
        self.addCleanup(p.stop)

    def rig(self, ams=False):
        rig = tm.MotionRig()
        rig.ams.ensure_open()
        rig.ams.motion.loaded = 3
        if ams:
            frame(rig, 0b1111)
        else:
            gone(rig)
        cleared(rig)
        return rig

    def ticks(self, rig, n, sensor=EMPTY, ams=False):
        for _ in range(n):
            rig.reactor.t += 1.
            rig.adc.cb(sensor)
            if ams:
                frame(rig, 0b1111)
            rig.ams._z_tick(rig.reactor.t)

    def test_no_ams_and_an_empty_head_clear_it(self):
        rig = self.rig()
        self.ticks(rig, 12)
        self.assertEqual(rig.ams.motion.loaded, 3)                 # not yet: 11 s
        self.ticks(rig, 1)
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertIn(self.SAVED, rig.gcode.scripts)
        self.assertIn('arco_ams: the toolhead is empty and no AMS is connected - slot 3 no longer counts as loaded '
                      '(saved). Filament fed by hand now counts as from an unknown slot', rig.gcode.out)
        rig.adc.cb(FULL)                                           # a strand fed by hand: unknown, refused
        with self.assertRaises(motion.MotionError) as e:
            rig.ams.motion.known_head()
        self.assertEqual(e.exception.key, 'unknown_slot')

    def test_an_ams_that_answers_keeps_it(self):
        rig = self.rig(ams=True)
        self.ticks(rig, 30, ams=True)
        self.assertEqual(rig.ams.motion.loaded, 3)

    def test_an_ams_on_its_port_that_does_not_answer_counts_as_none(self):
        rig = self.rig(ams=True)                                   # one frame, then silence
        self.ticks(rig, 45)
        self.assertIsNone(rig.ams.motion.loaded)

    def test_an_ams_job_keeps_it(self):
        rig = self.rig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.watch.mode = 2
        self.ticks(rig, 30)
        self.assertEqual(rig.ams.motion.loaded, 3)

    def test_a_short_glitch_keeps_it(self):
        rig = self.rig()
        for _ in range(3):
            self.ticks(rig, 11)
            self.ticks(rig, 1, sensor=FULL)
        self.assertEqual(rig.ams.motion.loaded, 3)
        self.assertNotIn(self.SAVED, rig.gcode.scripts)

    def test_released_ports_keep_it(self):
        rig = self.rig()
        rig.ams.release_ports(900.)
        self.ticks(rig, 30)
        self.assertEqual(rig.ams.motion.loaded, 3)


# -- 7. RESUME with an empty head and nothing to feed it ----------------------------------------------------------
class TestResumeEmptyWithoutAms(unittest.TestCase):
    TEXT = ('arco_ams: RESUME: the toolhead is empty and the AMS is not connected - connect the AMS, or load '
            'filament by hand (filament page), then resume')

    def test_refused_in_mode_2_with_the_port_closed(self):
        for mode in (1, 2):
            with self.subTest(mode=mode):
                rig, pr = single_rig(loaded=1, mode=mode)
                gone(rig)
                rig.adc.cb(EMPTY)
                pr.pause()
                with self.assertRaises(GcodeError) as e:
                    rig.gcode.run('BASE_RESUMEPRINT')
                self.assertEqual(str(e.exception), self.TEXT)
                self.assertEqual(pr.resumed, 0)

    def test_allowed_with_filament_at_the_sensor(self):
        rig, pr = single_rig(loaded=1, mode=2)
        gone(rig)
        pr.pause()
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(pr.resumed, 1)

    def watch_ticks(self, rig, n, sensor):
        for _ in range(n):
            rig.reactor.t += 0.5
            rig.adc.cb(sensor)
            rig.ams.watch.check(rig.reactor.t)

    def test_the_watch_trips_again_after_a_resume(self):
        rig, pr = single_rig(loaded=1, mode=3)                     # a print without the AMS
        self.watch_ticks(rig, 2, FULL)
        self.watch_ticks(rig, 4, EMPTY)
        self.assertEqual(rig.ams.watch.tripped, 'runout')
        self.assertEqual(rig.gcode.scripts.count('[cb] PAUSE'), 1)
        pr.pause()
        rig.gcode.run('BASE_RESUMEPRINT')                          # resumed without loading
        self.assertIsNone(rig.ams.watch.tripped)
        self.watch_ticks(rig, 4, EMPTY)
        self.assertEqual(rig.gcode.scripts.count('[cb] PAUSE'), 2)

    def test_the_refeed_purge_does_not_trip_it(self):
        rig, pr = single_rig(loaded=1, mode=2)
        rig.ams.watch.seen, rig.ams.watch.tripped = True, 'runout'
        rig.adc.cb(EMPTY)
        pr.pause()
        plain = rig.gcode.on_script

        def on_script(script):                                     # the watch looks during every step of it
            plain(script)
            rig.ams.watch.check(rig.reactor.t)
        rig.gcode.on_script = on_script
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(pr.resumed, 1)
        self.watch_ticks(rig, 6, FULL)
        self.assertIsNone(rig.ams.watch.tripped)
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)


# -- 8. the AMS that comes back in a job gets its work mode again --------------------------------------------------
def reopen(rig):
    ln = rig.ams.links[0]
    ln.close('device gone')
    ln._open()


class TestWorkModeAfterReopen(unittest.TestCase):
    def test_reopen_in_a_running_print_owes_it_and_the_next_change_sends_it(self):
        rig, pr = single_rig(loaded=1, mode=1)
        rig.ams.motion.work_units.add(0)                           # it took MC at the print start
        reopen(rig)
        self.assertTrue(rig.ams.motion.work_mode_due)
        self.assertNotIn(0, rig.ams.motion.work_units)
        # (2026-12-14, audit 5) a running print pauses now (test_arco_ams_audit5); the rig only records the PAUSE
        self.assertIn('[cb] PAUSE', rig.gcode.scripts)
        del rig.sent[:]
        rig.gcode.run('T1')
        self.assertEqual(wire(rig)[:2], ['MC', 'H1'])
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_reopen_in_a_pause_is_sent_on_resume(self):
        rig, pr = single_rig(loaded=1, mode=2)
        pr.pause()
        reopen(rig)
        del rig.sent[:]
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(wire(rig), ['MA', 'T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertFalse(rig.ams.motion.work_mode_due)

    def test_start_up_and_idle_change_nothing(self):
        rig = tm.MotionRig()
        rig.ams.watch.mode = 1
        rig.ams.ensure_open()                                      # the first open, at start-up
        reopen(rig)                                                # and a re-plug at idle
        self.assertFalse(rig.ams.motion.work_mode_due)

    def test_the_first_open_in_a_job_owes_nothing(self):
        rig = tm.MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.watch.mode = 1
        rig.ams.ensure_open()
        self.assertFalse(rig.ams.motion.work_mode_due)


# -- 9. the tool map ends with its job -----------------------------------------------------------------------------
class TestToolMapEndsWithTheJob(unittest.TestCase):
    def tick(self, rig, state=None):
        if state:
            rig.printer.print_stats.state = state
        rig.reactor.t += 1.
        rig.ams._z_tick(rig.reactor.t)

    def test_map_then_start_then_t_keeps_it_and_the_end_clears_it(self):
        rig, pr = single_rig(loaded=1, mode=1)
        self.tick(rig, 'standby')                                  # idle before the display's start
        rig.reactor.t += 0.3
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='2')           # the display: the map first ...
        self.tick(rig)
        self.tick(rig)
        self.assertEqual(rig.ams.tool_map, {0: 2})
        self.tick(rig, 'printing')                                 # ... then the start
        rig.gcode.run('T0')
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.tick(rig)
        self.assertEqual(rig.ams.tool_map, {0: 2})
        self.tick(rig, 'complete')
        self.assertEqual(rig.ams.tool_map, {})

    def test_a_map_sent_between_the_end_and_the_next_look_stays(self):
        rig, pr = single_rig(loaded=1, mode=1)
        self.tick(rig, 'printing')
        rig.printer.print_stats.state = 'complete'
        rig.reactor.t += 0.5
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='3')           # the next job's map, at once
        self.tick(rig)
        self.assertEqual(rig.ams.tool_map, {0: 3})
        self.tick(rig, 'printing')
        self.tick(rig, 'cancelled')
        self.assertEqual(rig.ams.tool_map, {})


# -- 10. the auto-refill keeps to the material ----------------------------------------------------------------------
def refill(temps, left=0b0110, listed=None, mode=2):
    """slot 1 runs out in a single-colour print with refill on; `left`: the slots with filament afterwards; temps:
    the load temperatures on record (slot -> C); listed: the filaments of the slicer's project"""
    rig = rb.printing_rig()
    rig.ams.watch.mode = mode
    if listed is not None:
        rig.printer.extra['unbound_filecheck'] = rb.Status(colours=1, filaments=listed)
    rig.printer.extra['save_variables'].allVariables.update(
        dict(('arco_ams_temp%d' % s, t) for s, t in temps.items()))
    rig.ams.units[0].status = {'entry_state': 0b0111, 'park_state': 0b0111}
    rb.tick(rig)
    rig.ams.units[0].status = {'entry_state': left, 'park_state': left}
    for _ in range(4):
        rb.tick(rig)
    callbacks = [s[len('[cb] '):] for s in rig.gcode.scripts if s.startswith('[cb] ')]
    return rig, callbacks


class TestRefillKeepsToTheMaterial(unittest.TestCase):
    def unknown(self, rig):
        return [o for o in rig.gcode.out if 'is not known' in o]

    def test_both_known_and_the_same(self):
        rig, cb = refill({1: 230, 2: 230})
        self.assertEqual(cb, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])
        self.assertEqual(self.unknown(rig), [])

    def test_both_known_and_different_is_skipped(self):
        rig, cb = refill({1: 230, 2: 250, 3: 230})
        self.assertEqual(cb, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=3'])
        self.assertIn('arco_ams: spool 1 ran out at the AMS - auto-refill from slot 3 (slot 2: another material)',
                      rig.gcode.out)

    def test_the_next_slot_not_known(self):
        rig, cb = refill({1: 230})
        self.assertEqual(cb, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])
        self.assertEqual(self.unknown(rig), ['arco_ams: the material of slot 2 is not known (no load temperature on '
                                             'record) - the auto-refill takes slot 2 as the same material'])

    def test_the_empty_slot_not_known(self):
        rig, cb = refill({2: 250})
        self.assertEqual(cb, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])
        self.assertEqual(self.unknown(rig), ['arco_ams: the material of slot 1 is not known (no load temperature on '
                                             'record) - the auto-refill takes slot 2 as the same material'])

    def test_all_other_material(self):
        rig, cb = refill({1: 230, 2: 250, 3: 270})
        self.assertEqual(cb, [])
        self.assertIn('arco_ams: spool 1 ran out at the AMS and the other slots with filament hold another material '
                      '(slot 2: 250 C, slot 3: 270 C, by the load temperature) - the print goes on until the toolhead '
                      'runout pauses it', rig.gcode.out)
        self.assertFalse(any('no other slot has filament' in o for o in rig.gcode.out))

    def test_only_a_slot_the_project_lists_the_same(self):
        """2026-12-25: four slots loaded at the same temperature, black first: never on in white"""
        black, white, pla = ['#000000', 'PETG'], ['#FFFFFF', 'PETG'], ['#000000', 'PLA']
        same = dict((s, 250) for s in (1, 2, 3, 4))
        for listed, temps, slot in (([black, white, black, white], same, 3), ([black, black, white, white], same, 2),
                                    ([black, white, pla, black], same, 4), ([black, white, white, white], same, None),
                                    ([black, white], same, None), ([], same, None),
                                    ([black] * 4, {1: 250, 2: 230, 3: 230, 4: 250}, 4)):
            rig, cb = refill(temps, left=0b1110, listed=listed, mode=1)
            self.assertEqual(cb, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=%d' % slot] if slot else [], listed)
            self.assertEqual(any('no other slot with filament has its colour and material' in o
                                 for o in rig.gcode.out), slot is None, listed)
        rig, cb = refill(same, left=0b0000, listed=[black] * 4, mode=1)
        self.assertTrue(any('no other slot has filament' in o for o in rig.gcode.out))

    def test_a_project_of_one_filament_says_nothing_about_the_other_slots(self):
        for listed in (None, [], [['#000000', 'PETG']]):
            self.assertEqual(refill({1: 250, 2: 250}, listed=listed)[1],
                             ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])

    def test_no_other_slot_with_filament_as_before(self):
        rig, cb = refill({1: 230}, left=0b0000)
        self.assertEqual(cb, [])
        self.assertTrue(any('no other slot has filament' in o for o in rig.gcode.out))


if __name__ == '__main__':
    unittest.main()
