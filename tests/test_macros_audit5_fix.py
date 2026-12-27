"""Audit 5, macros (2026-12-14).

  M5-1  A pause without a print. Klipper's own PAUSE sets its pause flag with nothing printing; a click on M600, M601,
        PAUSE or UNBOUND_FILA_EMPTY in the idle printer did that, the idle timeout then kept the bed and motors on for
        good, and G30 / Z_TILT_ADJUST refused with "a print is paused". The macros refuse outside a print now, the idle
        timeout, RESUME and _UNBOUND_NOT_WHEN_PAUSED clear a flag left without a print, and Mainsail shows M600 / M601
        in a print only.
  M5-3  The start question "Multicolour print without AMS" is pending until it is answered, the print resumes or
        ends; an answer from a dialog left open does nothing in a later pause.
  M5-2  A feature block whose #@ENDFEAT is missing is neither listed nor switched by the features menu (it took the
        next block with it), and the merge says why it does not retire it.

The macro checks render the jinja templates and need jinja2 (WSL: python3 -m unittest test_macros_audit5_fix); the
script checks run anywhere."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

try:
    import jinja2
except ImportError:                                   # pragma: no cover - the test venv has it
    jinja2 = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, 'config')
MACROS = os.path.join(CONFIG, 'unbound_macro.cfg')
TEMPLATE = os.path.join(CONFIG, 'templates', 'AddOn.cfg.template')
SCRIPTS = os.path.join(ROOT, 'scripts')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


UM = load('unbound_macros_for_audit5_fix', os.path.join(HERE, 'test_unbound_macros.py'))


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


IDLE = {'state': 'standby'}
PRINTING = {'state': 'printing'}
PAUSED = {'state': 'paused'}


class Render:
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = UM.gcode(MACROS)
        self.addon = UM.gcode(TEMPLATE)

    def render(self, name, params=None, src=None, **printer):
        text = self.env.from_string((src or self.m)['gcode_macro ' + name]).render(
            params=params or {}, printer=printer, action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]


# ---- M5-1: nothing pauses outside a print ---------------------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class NoPauseWithoutAPrint(Render, unittest.TestCase):
    th = {'homed_axes': 'xyz'}

    def test_pause_refuses_in_the_idle_printer_and_pauses_a_print(self):
        for state in ('standby', 'complete', 'cancelled', 'error'):
            out = self.render('PAUSE', pause_resume={'is_paused': False}, print_stats={'state': state},
                              toolhead=self.th)
            self.assertNotIn('BASE_PAUSE', out, state)
            self.assertTrue(out and out[0].startswith('RESPOND TYPE=error MSG="PAUSE: no print is running'), out)
        stale = self.render('PAUSE', pause_resume={'is_paused': True}, print_stats=IDLE, toolhead=self.th)
        self.assertIn('CLEAR_PAUSE clears it', stale[0])
        out = self.render('PAUSE', pause_resume={'is_paused': False}, print_stats=PRINTING, toolhead=self.th)
        self.assertEqual(out, ['BASE_PAUSE', '_UNBOUND_PARK'])
        # without print_stats (a print streamed over the serial line) the old rule stays
        self.assertEqual(self.render('PAUSE', pause_resume={'is_paused': False}, toolhead=self.th)[0], 'BASE_PAUSE')

    def test_m600_refuses_in_the_idle_printer(self):
        for src in (self.m, self.addon):                  # the fallback and AddOn.cfg's filament change
            out = self.render('M600', src=src, pause_resume={'is_paused': False}, print_stats=IDLE,
                              toolhead={'homed_axes': 'xyz'})
            self.assertEqual(len(out), 1, out)
            self.assertTrue(out[0].startswith('RESPOND TYPE=error MSG="M600: no print is running'), out)
            self.assertIn('UNLOAD_FILAMENT and LOAD_FILAMENT', out[0])
        out = self.render('M600', src=self.addon, pause_resume={'is_paused': False}, print_stats=PRINTING,
                          toolhead={'homed_axes': ''})
        self.assertIn('PAUSE', out)
        self.assertIn('G1 E5 F300', out)                  # the unload runs in a print
        self.assertEqual(self.render('M600', pause_resume={'is_paused': False}, print_stats=PRINTING)[-1], 'PAUSE')

    def test_m601_is_known_without_addon_and_goes_through_pause(self):
        self.assertEqual(self.render('M601'), ['PAUSE'])
        self.assertEqual(self.render('M601', src=self.addon), ['PAUSE'])

    def test_runout_action_refuses_in_the_idle_printer(self):
        printer = {'toolhead': {'extruder': 'extruder'}, 'extruder': {'temperature': 220.},
                   'configfile': {'settings': {'extruder': {'min_extrude_temp': 170.}}}}
        for mode in ('0', '1', '3'):
            out = self.render('UNBOUND_FILA_EMPTY', {'MODE': mode}, src=self.addon, print_stats=IDLE, **printer)
            self.assertEqual(len(out), 1, out)
            self.assertIn('UNBOUND_FILA_EMPTY: no print is running', out[0])
        out = self.render('UNBOUND_FILA_EMPTY', {'MODE': '3'}, src=self.addon, print_stats=PRINTING, **printer)
        self.assertEqual(out[-1], 'M600')

    def idle(self, flag, state, target=215.):
        printer = {'pause_resume': {'is_paused': flag}, 'extruder': {'target': target},
                   'arco_ams': {'resume_reheat': True}}
        if state is not None:
            printer['print_stats'] = {'state': state}
        return self.render('_UNBOUND_IDLE_TIMEOUT', **printer)

    def test_idle_timeout_clears_a_pause_flag_without_a_print_and_switches_everything_off(self):
        out = self.idle(True, 'standby')
        self.assertEqual(out[0], 'CLEAR_PAUSE')
        for cmd in ('TURN_OFF_HEATERS', 'M107', 'M84'):
            self.assertIn(cmd, out)
        self.assertLess(out.index('CLEAR_PAUSE'), out.index('M84'))      # M84 keeps the mesh only in a pause
        self.assertFalse(any('stay on' in ln for ln in out), out)
        for state in ('complete', 'cancelled', 'error'):
            self.assertEqual(self.idle(True, state)[0], 'CLEAR_PAUSE', state)

    def test_idle_timeout_still_keeps_a_paused_print(self):
        out = self.idle(True, 'paused')
        self.assertIn('M104 S0', out)
        self.assertNotIn('TURN_OFF_HEATERS', out)
        self.assertNotIn('CLEAR_PAUSE', out)
        out = self.idle(False, 'paused')                  # print_stats paused, the flag cleared by hand
        self.assertIn('M104 S0', out)
        self.assertIn('M104 S0', self.idle(True, None))   # without print_stats the flag decides
        out = self.idle(False, 'standby')
        self.assertIn('TURN_OFF_HEATERS', out)
        self.assertNotIn('CLEAR_PAUSE', out)

    def test_resume_clears_a_pause_flag_without_a_print_and_moves_nothing(self):
        m600 = {'filament_change': 1, 'stage': 0, 'load_length': 50, 'load_speed': 300, 'antiooze': 2.0,
                'antiooze_speed': 600}
        for src in (self.m, self.addon):
            out = self.render('RESUME', src=src, pause_resume={'is_paused': True}, print_stats=IDLE,
                              **{'gcode_macro M600': m600})
            self.assertEqual(out[0], 'CLEAR_PAUSE', out)
            self.assertNotIn('BASE_RESUMEPRINT', out)
            self.assertFalse(any(ln.startswith('G1') or '_UNBOUND_REHEAT' in ln for ln in out), out)

    def test_g30_and_z_tilt_clear_a_flag_without_a_print_and_refuse_in_a_pause(self):
        out = self.render('_UNBOUND_NOT_WHEN_PAUSED', {'NAME': 'G30'}, pause_resume={'is_paused': True},
                          print_stats=IDLE)
        self.assertEqual(out[0], 'CLEAR_PAUSE')
        self.assertIn('G30: a pause flag without a print', out[1])
        for ps in (PAUSED, PRINTING, None):
            printer = {'pause_resume': {'is_paused': True}}
            if ps:
                printer['print_stats'] = ps
            with self.assertRaises(Refused):
                self.render('_UNBOUND_NOT_WHEN_PAUSED', {'NAME': 'G30'}, **printer)

    def test_addon_cfg_gets_the_new_filament_block(self):
        merge = load('addon_merge_audit5_fix_owned', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.assertIn(('feature', 'filament'), merge.KIT_OWNED)
        self.assertIn(('feature', 'fila_empty_action'), merge.KIT_OWNED)     # its refusal outside a print


# ---- M5-3: the start question belongs to its own pause ---------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class StartQuestion(Render, unittest.TestCase):
    def test_asking_marks_it_pending_before_the_pause(self):
        out = self.render('UNBOUND_PRINT_START', {'MULTI': '1'}, toolhead={'homed_axes': 'xyz'})
        mark = 'SET_GCODE_VARIABLE MACRO=_ARCO_MANUAL_MULTI VARIABLE=pending VALUE=1'
        self.assertIn(mark, out)
        self.assertLess(out.index(mark), out.index('PAUSE'))

    def test_an_answer_without_a_pending_question_does_nothing(self):
        for pending in (None, 0):
            printer = {'pause_resume': {'is_paused': True}}
            if pending is not None:
                printer['gcode_macro _ARCO_MANUAL_MULTI'] = {'pending': pending}
            for answer in ('GO', 'CANCEL'):
                out = self.render('_ARCO_MANUAL_MULTI', {'ANSWER': answer}, **printer)
                self.assertNotIn('RESUME', out)
                self.assertNotIn('CANCEL_PRINT', out)
                self.assertIn('RESPOND MSG="No print is waiting for this answer."', out)
                self.assertIn('RESPOND TYPE=command MSG="action:prompt_end"', out)   # the old dialog still closes

    def test_a_pending_answer_acts_once(self):
        printer = {'pause_resume': {'is_paused': True}, 'gcode_macro _ARCO_MANUAL_MULTI': {'pending': 1}}
        out = self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'CANCEL'}, **printer)
        clear = 'SET_GCODE_VARIABLE MACRO=_ARCO_MANUAL_MULTI VARIABLE=pending VALUE=0'
        self.assertLess(out.index(clear), out.index('CANCEL_PRINT'))
        self.assertEqual(self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'GO'}, **printer)[-1], 'RESUME')

    def test_close_only_when_pending(self):
        out = self.render('_ARCO_MANUAL_MULTI_CLOSE', **{'gcode_macro _ARCO_MANUAL_MULTI': {'pending': 1}})
        self.assertEqual(out, ['SET_GCODE_VARIABLE MACRO=_ARCO_MANUAL_MULTI VARIABLE=pending VALUE=0',
                               'RESPOND TYPE=command MSG="action:prompt_end"',
                               'RESPOND PREFIX=arcoscreen-manual MSG=done'])
        self.assertEqual(self.render('_ARCO_MANUAL_MULTI_CLOSE', **{'gcode_macro _ARCO_MANUAL_MULTI': {'pending': 0}}),
                         [])
        self.assertEqual(self.render('_ARCO_MANUAL_MULTI_CLOSE'), [])

    def test_end_cancel_error_and_resume_close_it(self):
        self.assertIn('_ARCO_MANUAL_MULTI_CLOSE', self.render('_UNBOUND_END_OFF'))
        self.assertIn('PRINT_END TOP=0.0', self.render('CANCEL_PRINT'))              # cancel -> PRINT_END
        self.assertIn('_UNBOUND_END_OFF', self.render('PRINT_END', gcode_move={'position': {'z': 1.0}},
                                                      toolhead={'homed_axes': ''},
                                                      **{'gcode_macro GLOBAL_PARAM': {}}))
        self.assertIn('_UNBOUND_END_OFF', self.render('_UNBOUND_PRINT_ERROR', gcode_move={'position': {'z': 1.0}},
                                                      toolhead={'homed_axes': ''},
                                                      **{'gcode_macro GLOBAL_PARAM': {}}))
        m600 = {'filament_change': 0, 'stage': 0}
        for src in (self.m, self.addon):
            out = self.render('RESUME', src=src, pause_resume={'is_paused': True}, print_stats=PAUSED,
                              **{'gcode_macro M600': m600})
            self.assertEqual(out[-2:], ['_ARCO_MANUAL_MULTI_CLOSE', 'BASE_RESUMEPRINT'])


# ---- M5-1: the buttons ----------------------------------------------------------------------------------------
class FakeMoonraker:
    def __init__(self, macros, ms, fl):
        self.db = {('mainsail', 'macros'): ms, ('fluidd', 'macros'): fl, ('mainsail', 'dashboard'): {'x': []}}
        self.macros = macros
        self.posts = []

    def call(self, method, path, body=None):
        if path.startswith('/printer/objects/list'):
            return {'result': {'objects': ['gcode_macro ' + m for m in self.macros]}}
        if path.startswith('/printer/objects/query'):
            cfg = {'gcode_macro ' + m.lower(): {'rename_existing': 'BASE_' + m}
                   for m in ('PAUSE', 'RESUME', 'CANCEL_PRINT')}
            return {'result': {'status': {'configfile': {'settings': cfg}}}}
        if method == 'POST':
            self.db[(body['namespace'], body['key'])] = body['value']
            self.posts.append(body['key'])
            return {'result': {}}
        ns = path.split('namespace=')[1].split('&')[0]
        key = path.split('key=')[1]
        if (ns, key) not in self.db:
            raise KeyError(key)
        return {'result': {'value': self.db[(ns, key)]}}


class MacroButtons(unittest.TestCase):
    MACROS = ['PAUSE', 'RESUME', 'CANCEL_PRINT', 'M600', 'M601', 'M84', 'LOAD_FILAMENT', 'UNLOAD_FILAMENT',
              'UNBOUND_FILA_EMPTY', 'UNBOUND_AMS_CUT', 'UNBOUND_Z_OFFSET_TEST']

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {'HOME': self.home, 'USERPROFILE': self.home})
        self.env.start()
        self.g = load('macro_groups_audit5_fix', os.path.join(SCRIPTS, 'apply-macro-groups.py'))

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def run_with(self, ms, fl, argv=()):
        fake = FakeMoonraker(self.MACROS, ms, fl)
        with mock.patch.object(self.g, 'call', fake.call), mock.patch.object(sys, 'argv', ['x'] + list(argv)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.g.main()
        return fake, out.getvalue()

    @staticmethod
    def entries(ms):
        return {e['name']: e for g in ms['macrogroups'].values() for e in g['macros']}

    def test_a_fresh_printer_shows_m600_and_m601_in_a_print_only(self):
        fake, _ = self.run_with({}, {})
        e = self.entries(fake.db[('mainsail', 'macros')])
        for name in ('M600', 'M601'):
            self.assertFalse(e[name]['showInStandby'], name)
            self.assertTrue(e[name]['showInPrinting'] and e[name]['showInPause'], name)
        self.assertTrue(e['M84']['showInStandby'])
        self.assertNotIn('UNBOUND_FILA_EMPTY', e)                 # it could only refuse: no button
        fl = {s['name']: s for s in fake.db[('fluidd', 'macros')]['stored']}
        self.assertFalse(fl['M600']['disabledWhilePrinting'])
        self.assertFalse(fl['UNBOUND_FILA_EMPTY']['visible'])

    def test_an_existing_wall_is_switched_once_and_the_owner_keeps_the_last_word(self):
        def group(standby):
            return {'name': 'Printing', 'showInStandby': True, 'showInPrinting': True, 'showInPause': True,
                    'macros': [{'pos': 1, 'name': 'M600', 'color': 'group', 'showInStandby': standby,
                                'showInPrinting': True, 'showInPause': True},
                               {'pos': 2, 'name': 'M601', 'color': 'group', 'showInStandby': standby,
                                'showInPrinting': True, 'showInPause': True}]}
        own = {'name': 'Mine', 'macros': [{'pos': 1, 'name': 'M600', 'showInStandby': True}]}
        ms = {'mode': 'expert', 'macrogroups': {'a': group(True), 'b': own}}
        fake, out = self.run_with(ms, {})
        self.assertIn('hidden in the idle printer (2 entr(ies), once)', out)
        groups = fake.db[('mainsail', 'macros')]['macrogroups']
        self.assertEqual([e['showInStandby'] for e in groups['a']['macros']][:2], [False, False])
        self.assertEqual([e['name'] for e in groups['a']['macros']][2:], ['M84'])       # top-up adds as before
        self.assertTrue(groups['b']['macros'][0]['showInStandby'])       # the owner's own group is theirs
        self.assertTrue(os.path.exists(os.path.join(self.home, '.arco-unbound', 'macro-standby-print-only')))
        ms2 = {'mode': 'expert', 'macrogroups': {'a': group(True)}}          # shown again by the owner
        fake, out = self.run_with(ms2, {})
        self.assertNotIn('hidden in the idle printer', out)
        self.assertTrue(fake.db[('mainsail', 'macros')]['macrogroups']['a']['macros'][0]['showInStandby'])


# ---- M5-2: a block without its #@ENDFEAT --------------------------------------------------------------------------
BROKEN = """# head
#@FEAT light | Chamber light
[output_pin chamber_light]
pin: PA1

#@FEAT filament | Filament change
[gcode_macro M600]
gcode:
    PAUSE
#@ENDFEAT

#@FEAT beeper | Beeper
[output_pin beeper]
pin: PA2
#@ENDFEAT
"""


class DamagedBlock(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfg = os.path.join(self.d, 'AddOn.cfg')
        with open(self.cfg, 'w', encoding='utf-8', newline='') as fh:
            fh.write(BROKEN)
        self.af = load('addon_features_audit5_fix', os.path.join(SCRIPTS, 'addon_features.py'))
        self.merge = load('addon_merge_audit5_fix', os.path.join(SCRIPTS, 'addon_merge.py'))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_the_menu_does_not_offer_it_and_the_neighbour_stays_whole(self):
        lines, feats, damaged = self.af.parse_all(self.cfg)
        self.assertEqual([f[0] for f in feats], ['filament', 'beeper'])
        self.assertEqual(damaged, [('light', 2)])
        self.assertEqual([f[0] for f in self.af.parse(self.cfg)[1]], ['filament', 'beeper'])

    def test_switching_the_rest_leaves_the_damaged_block_and_its_neighbour_alone(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.af.cmd_apply(self.cfg, os.path.join(self.d, 'printer.cfg'), 'filament')   # light off, beeper off
        with open(self.cfg, encoding='utf-8') as fh:
            text = fh.read()
        self.assertIn("the feature 'light' (line 2", out.getvalue())
        self.assertIn('#@ENDFEAT', out.getvalue())
        self.assertIn('\n[output_pin chamber_light]\n', text)            # not switched
        self.assertIn('\n#@FEAT filament | Filament change\n[gcode_macro M600]\n', text)   # untouched
        self.assertIn('#:off:[output_pin beeper]', text)

    def test_the_list_says_it_on_stderr_and_lists_the_rest(self):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), \
                mock.patch.object(sys, 'argv', ['addon_features.py', '--list', self.cfg]):
            exec(compile(open(os.path.join(SCRIPTS, 'addon_features.py'), encoding='utf-8').read(),
                         'addon_features.py', 'exec'), {'__name__': '__main__'})
        self.assertEqual([ln.split('\t')[0] for ln in out.getvalue().splitlines()], ['filament', 'beeper'])
        self.assertIn("'light'", err.getvalue())

    def test_merge_blocks_end_at_the_next_feature(self):
        got = self.merge.blocks(self.cfg)
        self.assertEqual([b[0] for b in got], ['light', 'filament', 'beeper'])
        self.assertFalse(any(ln.startswith('#@FEAT filament') for ln in got[0][2]))
        self.assertIsNone(self.merge.block_span(self.merge.read_lines(self.cfg), 'light'))

    def test_merge_says_why_a_retired_block_stays(self):
        with open(TEMPLATE, encoding='utf-8') as fh:
            tpl = fh.read()
        cfg = tpl + '\n#@FEAT auto_mode | old print start\n[gcode_macro AUDIT5_OLD]\ngcode:\n    M118 x\n'
        with open(self.cfg, 'w', encoding='utf-8', newline='') as fh:
            fh.write(cfg)
        out = io.StringIO()
        with mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}), \
                mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', self.cfg, TEMPLATE]), \
                contextlib.redirect_stdout(out):
            self.merge.main()
        self.assertIn('auto_mode', out.getvalue())
        self.assertIn('NOT removed', out.getvalue())
        self.assertIn("Add a line '#@ENDFEAT'", out.getvalue())
        self.assertNotIn('would redefine', out.getvalue())               # no neighbour taken for absent
        with open(self.cfg, encoding='utf-8') as fh:
            self.assertIn('[gcode_macro AUDIT5_OLD]', fh.read())


if __name__ == '__main__':
    unittest.main()
