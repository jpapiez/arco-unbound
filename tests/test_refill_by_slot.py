"""arco_ams auto-refill: the change goes by slot (_ARCO_AMS_REFILL SLOT=<n>), not as T<n> through ARCO_AMS_MAP.

Against fakes only. The refill picks the next slot with filament; a T<slot-1> went through tool_map, which maps the
slicer's tools, and with a map in place loaded the slot mapped to that tool. Without a map the wire, the console and
the G-code of the change must stay exactly as they were (compared with the driver at HEAD_BEFORE when git has it).
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from test_arco_ams import GcodeError                            # noqa: E402
import test_arco_ams_second_unit as su                          # noqa: E402
from test_arco_ams_motion import Status                         # noqa: E402
import arco_ams                                                 # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD_BEFORE = '28c7e91401ddcdd37b28ddbbd7b6ec92d0940aeb'        # the driver whose refill sent T<slot-1>
PKG_BEFORE = 'arco_ams_refill_before'


def _load_before():
    """the driver at HEAD_BEFORE as package PKG_BEFORE (git archive into a temp folder); None without git"""
    tmp = tempfile.mkdtemp(prefix='arco_ams_refill_before_')
    try:
        archive = os.path.join(tmp, 'before.zip')
        r = subprocess.run(['git', '-C', ROOT, 'archive', '--format=zip', '-o', archive, HEAD_BEFORE,
                            'klippy-extras/arco_ams'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return None, None
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        pkg_dir = os.path.join(tmp, PKG_BEFORE)
        shutil.move(os.path.join(tmp, 'klippy-extras', 'arco_ams'), pkg_dir)
        spec = importlib.util.spec_from_file_location(PKG_BEFORE, os.path.join(pkg_dir, '__init__.py'),
                                                      submodule_search_locations=[pkg_dir])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[PKG_BEFORE] = mod
        spec.loader.exec_module(mod)
        return mod, tmp
    except (OSError, ImportError, zipfile.BadZipFile):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None


def run_script(rig, script):
    """what Klipper's run_script does with the refill's callback: one command per line, KEY=VALUE parameters"""
    for line in script.split('\n'):
        words = line.split()
        rig.gcode.run(words[0], **dict(w.split('=', 1) for w in words[1:]))


def printing_rig(pkg=arco_ams, arrive_after=3, state='printing'):
    """one unit, a single-colour print with refill on (P0 M2), slot 1 loaded and in the head, slots 1 + 2 full"""
    rig = su.Rig(two=False, pkg=pkg, arrive_after=arrive_after)
    rig.job = {'state': state, 'print_duration': 0.}
    rig.printer.print_stats.get_status = lambda e: dict(rig.job)
    rig.ams.watch.mode = 2
    rig.ams.watch.refill = True
    rig.ams.motion._loaded = 1
    rig.ams.units[0].status = {'entry_state': 0b0011, 'park_state': 0b0011}
    return rig


def unknown_material(line):
    """the console line of a refill between slots without a load temperature on record (2026-12-14)"""
    return line.startswith('arco_ams: the material of ') and 'is not known' in line


def tick(rig):
    rig.reactor.t += 0.5
    rig.adc.cb([(0., 0.21)])                                    # the head still has filament
    rig.ams.watch.check(rig.reactor.t)


def refill(pkg=arco_ams, tool_map=None, arrive_after=3, mode=2, colours=None, listed=()):
    """spool 1 runs out at the AMS entry; the refill's callback then runs as Klipper would run it"""
    rig = printing_rig(pkg, arrive_after)
    rig.ams.watch.mode = mode
    if colours is not None:
        rig.printer.extra['unbound_filecheck'] = Status(colours=colours, filaments=listed)
    if tool_map:
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', **tool_map)
    tick(rig)
    rig.ams.units[0].status = {'entry_state': 0b0010, 'park_state': 0b0010}
    for _ in range(4):
        tick(rig)
    callbacks = [s[len('[cb] '):] for s in rig.gcode.scripts if s.startswith('[cb] ')]
    rig.clear()
    error = None
    for script in callbacks:
        try:
            run_script(rig, script)
        except GcodeError as e:                                 # Klipper: logged by watch._run
            error = str(e)
    return rig, callbacks, error


class TestRefillBySlot(unittest.TestCase):
    before = tmp = None

    @classmethod
    def setUpClass(cls):
        cls.before, cls.tmp = _load_before()

    @classmethod
    def tearDownClass(cls):
        for name in [n for n in sys.modules if n == PKG_BEFORE or n.startswith(PKG_BEFORE + '.')]:
            sys.modules.pop(name, None)
        if cls.tmp:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def need_before(self):
        if self.before is None:
            self.skipTest('git or commit %s not available' % HEAD_BEFORE[:7])

    # -- no map (the normal case): exactly as before ----------------------------------------------------------
    def test_without_a_map_the_change_is_the_same(self):
        rig, callbacks, error = refill()
        self.assertEqual(callbacks, ['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])
        self.assertIsNone(error)
        self.assertEqual([t for _, t in rig.order()], ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual({u for u, _ in rig.order()}, {1})
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertIn('arco_ams: purge 60.0 mm (prime 60 + flush 0.0)', rig.gcode.out)   # FLUSH=0: prime only
        self.assertFalse(rig.ams.motion.busy)

    def test_one_colour_of_a_project_with_several(self):
        """2026-12-25: work mode 1, the display's full map, one colour used: the same change, and the job's later T0
        goes to the slot that took over"""
        full = {'T0': '1', 'T1': '2', 'T2': '3', 'T3': '4'}
        listed = [['#000000', 'PETG']] * 2 + [['#FFFFFF', 'PETG']] * 2
        rig, callbacks, error = refill(mode=1, colours=1, tool_map=full, listed=listed)
        self.assertEqual((callbacks, error), (['ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'], None))
        self.assertEqual([t for _, t in rig.order()], ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual((rig.ams.motion.loaded, rig.ams.refilled), (2, {1: 2}))
        self.assertIn('arco_ams: purge 60.0 mm (prime 60 + flush 0.0)', rig.gcode.out)
        self.assertEqual(refill(mode=1, colours=2, tool_map=full, listed=listed)[1], [])

    def test_without_a_map_wire_console_and_gcode_as_before(self):
        self.need_before()
        new, new_cb, new_err = refill()
        old, old_cb, old_err = refill(self.before)
        self.assertEqual(old_cb, ['ARCO_AMS_PREPARE FLUSH=0\nT1'])          # the old way: as a tool change
        self.assertEqual(new.order(), old.order(), 'tokens')
        took_over = [o for o in new.gcode.out if 'took over from slot' in o]
        self.assertEqual(len(took_over), 1)                                 # the one new line: the redirect
        # (2026-12-14) and the line that the material of the slots is not known (no load temperature on record)
        self.assertEqual([o for o in new.gcode.out if o not in took_over and not unknown_material(o)],
                         old.gcode.out, 'console')
        # The one thing that moved since (2026-11-27): the new slot counts as loaded as soon as its filament is in
        # the head, so its SAVE_VARIABLE comes right after the feed and no longer at the very end.
        saved = 'SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=2'
        self.assertEqual(new.gcode.scripts.count(saved), 1)
        self.assertEqual(old.gcode.scripts[-1], saved)
        self.assertLess(new.gcode.scripts.index(saved), len(new.gcode.scripts) - 1)
        self.assertEqual([su.wipe_as_before(x) for x in new.gcode.scripts if x != saved],
                         [su.wipe_as_before(x) for x in su.split_change_opening(old.gcode.scripts) if x != saved],
                         'G-code of the change')
        self.assertEqual((new_err, new.ams.motion.loaded), (old_err, old.ams.motion.loaded))

    # -- a map that puts the target slot on another tool ---------------------------------------------------------
    def test_a_map_does_not_redirect_the_refill(self):
        # tool 1 -> slot 4: the old T1 loaded slot 4; the refill means slot 2 (the next one with filament)
        rig, callbacks, error = refill(tool_map={'T0': '1', 'T1': '4'})
        self.assertIsNone(error)
        wire = [t for _, t in rig.order()]
        self.assertEqual(wire, ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertNotIn('T4', wire)
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.ams.tool_map, {0: 1, 1: 4})                    # the map itself stays as it was

    def test_the_old_way_followed_the_map(self):
        """what the change fixes, shown on the driver before it"""
        self.need_before()
        rig, _, _ = refill(self.before, tool_map={'T0': '1', 'T1': '4'})
        self.assertIn('T4', [t for _, t in rig.order()])
        self.assertEqual(rig.ams.motion.loaded, 4)

    def test_a_later_tool_change_of_the_same_print_goes_to_the_refill_slot(self):
        """slot 1 ran empty, slot 2 took over: the slicer's next T0 (-> slot 1) must not change back to the empty
        slot, fail and pause the print -- for the rest of the job it means slot 2, which is loaded already"""
        rig, _, _ = refill(tool_map={'T0': '1', 'T1': '4'})
        self.assertEqual(rig.ams.refilled, {1: 2})
        self.assertTrue(any('slot 2 took over from slot 1' in o for o in rig.gcode.out), rig.gcode.out)
        rig.clear()
        rig.gcode.run('T0')
        self.assertNotIn('T1', [t for _, t in rig.order()])                 # nothing goes to the empty slot
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.ams.tool_map, {0: 1, 1: 4})                   # the owner's map itself is untouched
        rig.clear()
        rig.gcode.run('T1')                                                # other tools as mapped
        self.assertIn('T4', [t for _, t in rig.order()])

    def test_the_redirect_is_one_step_and_ends_with_the_job(self):
        rig, _, _ = refill()
        ams = rig.ams
        self.assertEqual(ams.refilled, {1: 2})
        ams._note_refill(2, 3)                       # slot 2 ran empty too, slot 3 took over
        self.assertEqual(ams.refilled, {1: 3, 2: 3})
        ams._note_refill(3, 1)                       # slot 1 was filled again by hand and takes over from 3
        self.assertEqual(ams.refilled, {2: 1, 3: 1})          # no ring: slot 1 is redirected nowhere
        rig.job['state'] = 'complete'
        ams._z_tick(0.)
        self.assertEqual(ams.refilled, {})

    def test_a_failed_refill_redirects_nothing(self):
        rig, _, _ = refill(arrive_after=None)
        self.assertEqual(rig.ams.refilled, {})

    # -- a refill that fails pauses like a failed change ------------------------------------------------------
    def test_failed_refill_pauses_the_print(self):
        rig, _, error = refill(arrive_after=None)                          # slot 2 never reaches the head
        self.assertIsNone(error)                                           # no error: the print must survive
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIn('+PAUSE:7,-1,2', rig.gcode.out)
        self.assertTrue(any(o.startswith('!! arco_ams: T1: no filament reached the toolhead') for o in rig.gcode.out))
        self.assertFalse(rig.ams.motion.busy)
        self.assertIsNone(rig.ams.motion.failed_state)

    def test_failed_refill_as_before(self):
        self.need_before()
        new, _, new_err = refill(arrive_after=None)
        old, _, old_err = refill(self.before, arrive_after=None)
        # (2026-12-14) one difference on purpose: before the second T the old slot is pulled back once more (G1),
        # and the two lines about it say so (Motion.feed, old=)
        order = new.order()
        self.assertEqual(order[3], (1, 'G1'))
        self.assertEqual(order[:3] + order[4:], old.order(), 'tokens')
        out = [o for o in new.gcode.out if not unknown_material(o)]
        self.assertTrue(any('pulling slot 1 back once more' in o for o in out), out)
        self.assertTrue(any('slot 1 may still be in the tube to the head' in o for o in out), out)
        self.assertEqual(len(out), len(old.gcode.out), 'console')
        self.assertEqual(new.gcode.scripts, su.split_change_opening(old.gcode.scripts), 'G-code')
        self.assertEqual(type(new_err), type(old_err))

    def test_pause_pushed_during_the_refill_pauses_after_it(self):
        """_pause_missed: a +PAUSE about the new slot during the change pauses the print once it is over"""
        rig = printing_rig()
        plain, sent = rig.on_script, []

        def on_script(script):
            if script.startswith('G1 X') and 'F8000' in script and not sent:   # the wipe: the feed is long over
                sent.append(1)
                rig.ports[0].rx.extend(b'+PAUSE:c,2\n')
                rig.reactor.pause(rig.reactor.t + 0.3)
            plain(script)
        rig.gcode.on_script = on_script
        rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertTrue(sent)
        self.assertIn('+T:1,2', rig.gcode.out)                            # the change itself finished
        self.assertTrue(any('during T1 - the print is paused' in o for o in rig.gcode.out))
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')

    def test_refused_while_a_sequence_runs(self):
        rig = printing_rig()
        rig.ams.motion.busy = True
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertIn('T1 refused - an AMS sequence is still running', str(e.exception))
        self.assertEqual(rig.order(), [])

    # -- not a free command outside a print ----------------------------------------------------------------------
    def test_refused_outside_a_print(self):
        for state in ('standby', 'complete', 'cancelled'):
            with self.subTest(state):
                rig = printing_rig(state=state)
                with self.assertRaises(GcodeError) as e:
                    rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
                self.assertIn('_ARCO_AMS_REFILL refused', str(e.exception))
                self.assertEqual(rig.order(), [])
                self.assertEqual(rig.ams.motion.loaded, 1)

    def test_in_a_paused_print_it_is_the_t_handler(self):
        """paused: the change runs as T<n> would in a paused print"""
        rig = printing_rig(state='paused')
        rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_refused_in_a_stage_that_moves_nothing(self):
        rig = su.Rig(two=False, values={'stage': 'status'})
        rig.job = {'state': 'printing', 'print_duration': 0.}
        rig.printer.print_stats.get_status = lambda e: dict(rig.job)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('_ARCO_AMS_REFILL', SLOT='2')
        self.assertIn('is not available yet', str(e.exception))
        self.assertEqual(rig.order(), [])


if __name__ == '__main__':
    unittest.main()
