"""Audit 4 (2026-12-14): the print start of the kit's slicer profiles is a fixed part of the kit, and it and the
colour change decide better whether there is an AMS.

  M3  UNBOUND_PRINT_START, _ARCO_MANUAL_MULTI, UNBOUND_SPOOLCHANGE, PHROZEN_AMS_START and PHROZEN_TOOLCHANGE live in
      config/unbound_macro.cfg. The AddOn.cfg feature `auto_mode` that carried them is retired: switched off in the
      features menu, every print sliced with the kit's profiles stopped after the mesh on "Unknown command". An
      update takes the block out of an existing AddOn.cfg whether it was on, off or edited (a copy left there is
      read after unbound_macro.cfg and would win).
  W1  The start counts an AMS only when it is connected AND responsive: an AMS switched off with its cable in
      keeps the port open, and every start chose the AMS work mode and paused.
  W4  The colour change follows the work mode the job started in (1/2: the AMS, 3: by hand), as M600 and
      UNBOUND_FILA_EMPTY do; only mode 0 (the start macro was not called) goes by the live state.

The macro checks render the jinja templates and need jinja2 (WSL: python3 -m unittest test_macros_audit4)."""
import contextlib
import importlib.util
import io
import json
import glob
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
AMS_MACROS = os.path.join(CONFIG, 'arco_ams_macros.cfg')
PRINTER = os.path.join(CONFIG, 'templates', 'printer.cfg.template')
SCRIPTS = os.path.join(ROOT, 'scripts')

FIVE = ('UNBOUND_PRINT_START', '_ARCO_MANUAL_MULTI', 'UNBOUND_SPOOLCHANGE', 'PHROZEN_AMS_START', 'PHROZEN_TOOLCHANGE')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


UM = load('unbound_macros_for_audit4', os.path.join(HERE, 'test_unbound_macros.py'))


def read(path):
    with open(path, encoding='utf-8', newline='') as fh:
        return fh.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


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

    @staticmethod
    def ams(connected=True, responsive=True, mode=0, refill=False):
        return {'connected': connected, 'responsive': responsive, 'refill': refill,
                'filament_watch': {'mode': mode}}


# ---- M3: the five macros are the kit's ------------------------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class FixedInTheKit(Render, unittest.TestCase):
    def test_the_five_render_from_unbound_macro_cfg(self):
        for name in FIVE:
            self.assertIn('gcode_macro ' + name, self.m, name)
        out = self.render('UNBOUND_PRINT_START', {'MULTI': '0'}, toolhead={'homed_axes': 'xyz'})
        self.assertEqual(out[-1], 'P0 M3')
        self.assertIn('RESUME', self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'GO'}, pause_resume={'is_paused': True},
                                            **{'gcode_macro _ARCO_MANUAL_MULTI': {'pending': 1}}))   # 2026-12-14
        self.assertEqual(self.render('UNBOUND_SPOOLCHANGE', {'TOOL': '1'}, gcode_move={'absolute_extrude': False})[-1],
                         'M600 TOOL=1')
        self.assertEqual(self.render('PHROZEN_AMS_START', {'MULTI': '1'}), ['UNBOUND_PRINT_START MULTI=1'])
        self.assertEqual(self.render('PHROZEN_TOOLCHANGE', {'FLUSH': '120', 'TOOL': '2', 'TEMP': '250'}),
                         ['UNBOUND_SPOOLCHANGE FLUSH=120 TOOL=2 TEMP=250'])       # every parameter passed on

    def test_no_other_config_file_defines_them(self):
        tpl = read(TEMPLATE)
        bare = [ln[len('#:off:'):] if ln.startswith('#:off:') else ln for ln in tpl.split('\n')]
        ams = read(AMS_MACROS).split('\n')
        for name in FIVE:
            self.assertNotIn('[gcode_macro %s]' % name, bare, name)
            self.assertNotIn('[gcode_macro %s]' % name, ams, name)

    def test_the_feature_is_retired_and_the_chain_holds(self):
        tpl = read(TEMPLATE).split('\n')
        self.assertFalse([ln for ln in tpl if ln.startswith('#@FEAT auto_mode')])
        self.assertTrue([ln for ln in tpl if ln.startswith('#@RETIRE auto_mode |')])
        self.assertTrue([ln for ln in tpl if ln.startswith('#@RETIRE auto_mode2 |')])
        self.assertFalse([ln for ln in tpl if ln.startswith('#@REVISE')])
        merge = load('addon_merge_audit4_ids', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.assertNotIn('auto_mode', {f for f, _, _ in merge.blocks(TEMPLATE)})

    def test_printer_cfg_reads_the_kit_file_first(self):
        p = read(PRINTER)
        self.assertLess(p.index('config/unbound_macro.cfg]'), p.index('[include AddOn.cfg]'))
        self.assertLess(p.index('[include AddOn.cfg]'), p.index('config/arco_ams_macros.cfg]'))

    def test_the_profiles_call_macros_the_kit_defines(self):
        for path in sorted(glob.glob(os.path.join(ROOT, 'orca', '*.json'))):
            with open(path, encoding='utf-8') as fh:
                p = json.load(fh)
            self.assertIn('UNBOUND_PRINT_START MULTI=1', p['machine_start_gcode'], path)
            self.assertIn('UNBOUND_PRINT_START MULTI=0', p['machine_start_gcode'], path)
            self.assertTrue(p['change_filament_gcode'].startswith('UNBOUND_SPOOLCHANGE '), path)

    def test_the_rendered_start_keeps_the_order_of_the_profiles(self):
        """test_print_start_order: heat, home, mesh, print temperature, then UNBOUND_PRINT_START, then T0. The macro
        itself must not home again after the mesh, heat, measure or load: only the work mode"""
        for ams in (None, self.ams(), self.ams(responsive=False)):
            for multi in ('0', '1'):
                printer = {'toolhead': {'homed_axes': 'xyz'}}
                if ams:
                    printer['arco_ams'] = ams
                out = self.render('UNBOUND_PRINT_START', {'MULTI': multi}, **printer)
                self.assertFalse([ln for ln in out if ln.startswith(
                    ('G28', 'G30', 'BED_MESH', 'M104', 'M109', 'M140', 'M190', 'T0', 'P1 '))], (ams, multi, out))
                self.assertEqual(len([ln for ln in out if ln.startswith('P0 M')]), 1, out)
        # a manual call without a home homes first
        out = self.render('UNBOUND_PRINT_START', {'MULTI': '0'}, toolhead={'homed_axes': 'xy'})
        self.assertLess(out.index('G28'), out.index('P0 M3'))


# ---- M3: what an update does to an existing AddOn.cfg ---------------------------------------------------------
OLD_BLOCK = '''#@FEAT auto_mode | Orca auto AMS-mode: arco_ams work mode at print start, the colour change per tool change
# ───── AMS mode for OrcaSlicer, on arco_ams ─────
[gcode_macro UNBOUND_PRINT_START]
description: Set the arco_ams work mode at print start (P0 M1/M2/M3)
gcode:
    {% set ams   = printer.arco_ams is defined and printer.arco_ams.connected %}
    {% if ams %}
        P0 M{1 if params.MULTI|default(0)|int else 2}
    {% else %}
        P0 M3
    {% endif %}

[gcode_macro _ARCO_MANUAL_MULTI]
gcode:
    RESUME

[gcode_macro UNBOUND_SPOOLCHANGE]
gcode:
    {% set ams = printer.arco_ams is defined and printer.arco_ams.connected %}
    {% if ams %}
        ARCO_AMS_PREPARE FLUSH={params.FLUSH|default(0)|float}
    {% else %}
        M600
    {% endif %}

[gcode_macro PHROZEN_AMS_START]
gcode:
    UNBOUND_PRINT_START{% for k, v in params.items() %} {k}={v}{% endfor %}

[gcode_macro PHROZEN_TOOLCHANGE]
gcode:
    UNBOUND_SPOOLCHANGE{% for k, v in params.items() %} {k}={v}{% endfor %}
#@ENDFEAT'''

ANCHOR = '#@REMOVE gcode_macro P114 |'


class RetiredOnUpdate(unittest.TestCase):
    """an installed AddOn.cfg = the current template with the old block where it stood; apply as an update does"""

    def setUp(self):
        self.mod = load('addon_merge_audit4', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.cfg = os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg')
        self.tpl_lines = read(TEMPLATE).split('\n')

    def installed(self, block):
        at = [i for i, ln in enumerate(self.tpl_lines) if ln.startswith(ANCHOR)][0] + 2   # after the blank line
        lines = self.tpl_lines[:at] + block.split('\n') + [''] + self.tpl_lines[at:]
        return '\n'.join(lines)

    def apply(self):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', self.cfg, TEMPLATE]), \
                mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}), \
                contextlib.redirect_stdout(out):
            rc = self.mod.main()
        self.assertEqual(rc, 0, out.getvalue())
        return out.getvalue()

    def check_removed(self, block):
        before = self.installed(block)
        write(self.cfg, before)
        out = self.apply()
        after = read(self.cfg)
        self.assertIn('removing', out)
        self.assertIn('auto_mode', out)
        lines = before.split('\n')
        a = lines.index(block.split('\n')[0])
        b = a + len(block.split('\n')) - 1
        expected = '\n'.join(lines[:a] + lines[b + 1:]).rstrip('\n') + '\n'
        self.assertEqual(after, expected)                       # the block, and nothing else
        bare = [ln[len('#:off:'):] if ln.startswith('#:off:') else ln for ln in after.split('\n')]
        for name in FIVE:
            self.assertNotIn('[gcode_macro %s]' % name, bare, name)
        self.assertEqual(read(self.cfg + '.pre-merge.bak'), before)        # the owner's file kept
        # a second run finds nothing more to do and writes nothing
        self.assertIn('nothing to do', self.apply())
        self.assertEqual(read(self.cfg), after)

    def test_on(self):
        self.check_removed(OLD_BLOCK)

    def test_off(self):
        off = '\n'.join(self.mod.with_off(OLD_BLOCK.split('\n')))
        self.assertTrue(self.mod.block_is_off(off.split('\n')))
        self.check_removed(off)

    def test_edited_by_hand(self):
        edited = OLD_BLOCK.replace('        M600\n', '        M118 my own change\n        M600\n').replace(
            '[gcode_macro _ARCO_MANUAL_MULTI]\ngcode:\n', '[gcode_macro _ARCO_MANUAL_MULTI]\n# mine\ngcode:\n')
        self.assertNotEqual(edited, OLD_BLOCK)
        self.check_removed(edited)

    def test_auto_mode2_of_an_older_printer_goes_as_well(self):
        self.check_removed(OLD_BLOCK.replace('#@FEAT auto_mode |', '#@FEAT auto_mode2 |', 1))

    def test_never_had_it(self):
        text = read(TEMPLATE)
        write(self.cfg, text)
        self.assertIn('nothing to do', self.apply())
        self.assertEqual(read(self.cfg), text)
        self.assertFalse(os.path.exists(self.cfg + '.pre-merge.bak'))


# ---- W1: a switched-off AMS with its cable in is no AMS at the start --------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class StartNeedsAnAnswer(Render, unittest.TestCase):
    def start(self, multi, ams):
        printer = {'toolhead': {'homed_axes': 'xyz'}, 'pause_resume': {'is_paused': False}}
        if ams is not None:
            printer['arco_ams'] = ams
        return self.render('UNBOUND_PRINT_START', {'MULTI': multi}, **printer)

    def test_port_open_but_silent_prints_without_it(self):
        mute = self.ams(connected=True, responsive=False)
        single = self.start('0', mute)
        self.assertIn('P0 M3', single)
        self.assertFalse([ln for ln in single if ln in ('P0 M1', 'P0 M2', 'P28', 'P2 A1')])
        self.assertTrue(any('does not answer' in ln for ln in single))          # said, not silent
        multi = self.start('1', mute)
        self.assertIn('P0 M3', multi)
        self.assertNotIn('P0 M1', multi)
        self.assertIn('RESPOND PREFIX=arcoscreen-manual MSG=ask', multi)
        self.assertEqual(multi[-1], 'PAUSE')

    def test_connected_and_responsive_is_the_ams(self):
        self.assertEqual([ln for ln in self.start('1', self.ams()) if not ln.startswith('M118')],
                         ['P0 M1', 'P28', 'P2 A1'])
        self.assertEqual([ln for ln in self.start('0', self.ams()) if not ln.startswith('M118')], ['P0 M2', 'P28'])

    def test_unplugged_says_nothing_extra(self):
        for ams in (None, self.ams(connected=False, responsive=False)):
            out = self.start('0', ams)
            self.assertIn('P0 M3', out)
            self.assertFalse(any('does not answer' in ln for ln in out))


# ---- W4: the colour change follows the job's mode -------------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class ChangeFollowsTheJob(Render, unittest.TestCase):
    PREPARE = 'ARCO_AMS_PREPARE FLUSH=120.0 TEMP=0.0'

    def change(self, ams):
        printer = {'gcode_move': {'absolute_extrude': False}}
        if ams is not None:
            printer['arco_ams'] = ams
        return self.render('UNBOUND_SPOOLCHANGE', {'FLUSH': '120', 'TOOL': '2'}, **printer)

    def test_manual_job_stays_manual_when_the_ams_comes(self):
        out = self.change(self.ams(connected=True, responsive=True, mode=3))
        self.assertEqual(out[-1], 'M600 TOOL=2')
        self.assertNotIn(self.PREPARE, out)
        self.assertTrue(any('started without the AMS' in ln for ln in out))
        # and that M600 does the full change in mode 3 (it skips itself only in modes 1 and 2)
        m600 = self.render('M600', {'TOOL': '2'}, src=self.addon, pause_resume={'is_paused': False},
                           toolhead={'homed_axes': ''}, arco_ams=self.ams(mode=3))
        self.assertIn('PAUSE', m600)

    def test_ams_job_stays_with_the_ams_when_it_is_lost(self):
        for mode in (1, 2):
            for lost in (self.ams(connected=False, responsive=False, mode=mode),
                         self.ams(connected=True, responsive=False, mode=mode)):
                self.assertEqual(self.change(lost), [self.PREPARE], (mode, lost))

    def test_no_job_mode_goes_by_the_live_state(self):
        self.assertEqual(self.change(self.ams(mode=0)), [self.PREPARE])
        for ams in (None, self.ams(connected=True, responsive=False), self.ams(connected=False, responsive=False)):
            out = self.change(ams)
            self.assertEqual(out[-1], 'M600 TOOL=2', ams)
            self.assertNotIn(self.PREPARE, out)
            self.assertTrue(any('No AMS' in ln for ln in out))

    def test_the_mode_is_read_as_m600_reads_it(self):
        expr = "{% set mode = printer.arco_ams.filament_watch.mode|default(0)|int if printer.arco_ams is defined else 0 %}"
        self.assertIn(expr, read(MACROS))
        self.assertIn(expr, read(TEMPLATE))


if __name__ == '__main__':
    unittest.main()
