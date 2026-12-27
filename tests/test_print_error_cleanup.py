"""2026-12-14: switching off comes before any move, and a print that stops on an error cleans up.
  * PRINT_END switches heaters and fans off (_UNBOUND_END_OFF) before it lifts and parks: a refused move stopped
    the macro and left them on.
  * virtual_sdcard's on_error_gcode runs _UNBOUND_PRINT_ERROR: off first, the AMS told, the moves last and only
    with every axis homed. Before, a print that stopped on an error stayed hot until the idle timeout.
  * the idle timeout switches the fans off too (outside a pause).
  * SAVE_CONFIG refuses in a print or a pause: its restart would end the print.
Rendered the way Klipper renders them, with the helpers of test_unbound_macros."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_unbound_macros import GLOBAL, MACROS, PRINTER, Refused, gcode, jinja2, refuse, sections   # noqa: E402

FANS = ['M107', 'M106 P2 S0', 'M106 P3 S0']


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class PrintErrorCleanup(unittest.TestCase):
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = gcode(MACROS)

    def render(self, name, params=None, **printer):
        text = self.env.from_string(self.m['gcode_macro ' + name]).render(params=params or {}, printer=printer,
                                                                          action_raise_error=refuse)
        # Klipper's config parser drops ';' and '#' comments that follow whitespace when it reads the macro
        lines = [re.split(r'\s[;#]', ' ' + ln)[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith(('#', ';'))]

    def expand(self, lines, **printer):
        """the _UNBOUND_ helpers replaced by what they send, to see the order of the real commands"""
        out = []
        for ln in lines:
            name, _, rest = ln.partition(' ')
            if name in ('_UNBOUND_END_OFF', '_UNBOUND_LIFT', '_UNBOUND_TO_WAIT'):
                params = dict(p.split('=', 1) for p in rest.split()) if rest else {}
                out.extend(self.render(name, params, **printer))
            else:
                out.append(ln)
        return out

    def state(self, homed='xyz', z=10.0, **extra):
        printer = {'gcode_macro GLOBAL_PARAM': GLOBAL,
                   'toolhead': {'homed_axes': homed, 'axis_maximum': {'z': 303.0},
                                'position': {'x': 150.0, 'y': 150.0, 'z': z}},
                   'gcode_move': {'position': {'z': z}}}
        printer.update(extra)
        return printer

    # PRINT_END -------------------------------------------------------------------------------------------------

    def test_print_end_switches_off_before_it_moves(self):
        printer = self.state(configfile={'settings': {'printer': {'max_velocity': 1000.0, 'max_accel': 40000.0}}})
        out = self.render('PRINT_END', **printer)
        self.assertEqual(out[0], '_UNBOUND_END_OFF')
        full = self.expand(out, **printer)
        first_move = min(i for i, ln in enumerate(full) if ln.startswith(('G1', 'G91', '_UNBOUND_LIFT')))
        for cmd in ['TURN_OFF_HEATERS'] + FANS + ['SET_GCODE_OFFSET Z=0']:
            self.assertLess(full.index(cmd), first_move, cmd)
        self.assertTrue(any(ln.startswith('SET_VELOCITY_LIMIT') for ln in full[:first_move]))
        self.assertIn('G1 Z15.0 F1000', full)                          # still lifts and parks
        self.assertIn('G1 X140 Y295 F3000', full)
        self.assertEqual(full[-3:], ['M400', 'M84', 'RESPOND MSG="ARCO_PRINT_END_OK"'])

    def test_print_end_tells_the_ams_after_the_motors(self):
        out = self.render('PRINT_END', **self.state(arco_ams={'connected': True}))
        self.assertEqual(out[-3:], ['M84', 'P2 A7', 'RESPOND MSG="ARCO_PRINT_END_OK"'])

    def test_wipe_after_print(self):
        """2026-12-23: the switch wipe_after_print; heaters off first, the AMS told before the wait for 140 C"""
        on = dict(unbound_switches={'wipe_after_print': 1}, extruder={'temperature': 244.0, 'target': 245.0},
                  arco_ams={'connected': True})
        out = self.render('PRINT_END', **self.state(**on))
        self.assertEqual(out[0], '_UNBOUND_END_OFF')
        self.assertEqual(out.count('P2 A7'), 1)
        order = [out.index(c) for c in ('_UNBOUND_TO_WAIT F=3000', 'P2 A7', '_UNBOUND_COOL_WIPE BACK=0 HOT=245', 'M84')]
        self.assertEqual(order, sorted(order))
        wiped = '_UNBOUND_COOL_WIPE BACK=0 HOT=245'
        self.assertNotIn(wiped, self.render('PRINT_END', {'TOP': '20.0'}, **self.state(**on)))          # a cancel
        self.assertNotIn(wiped, self.render('PRINT_END', **self.state(homed='xy', **on)))
        self.assertNotIn(wiped, self.render('PRINT_END', **self.state(**dict(on, extruder={'temperature': 90.0, 'target': 0}))))
        self.assertNotIn(wiped, self.render('PRINT_END', **self.state(**dict(on, unbound_switches={'wipe_after_print': 0}))))

    def test_print_end_keeps_the_nozzle_temperature_once(self):
        ex = {'temperature': 244.0, 'target': 245.0}
        keep = 'SAVE_VARIABLE VARIABLE=unbound_last_nozzle VALUE=245'
        self.assertIn(keep, self.render('PRINT_END', **self.state(extruder=ex, save_variables={'variables': {}})))
        for sv, params in (({'unbound_last_nozzle': 245}, {}), ({}, {'TOP': '0.0'})):
            self.assertNotIn(keep, self.render('PRINT_END', params, **self.state(extruder=ex, save_variables={'variables': sv})))

    def test_end_off_moves_nothing(self):
        out = self.render('_UNBOUND_END_OFF', **{'gcode_macro M600': {'filament_change': 1, 'stage': 2}})
        self.assertEqual(out[:4], ['TURN_OFF_HEATERS'] + FANS)
        self.assertFalse(any(ln.startswith(('G0', 'G1', 'G28', '_UNBOUND_LIFT', '_UNBOUND_PARK', 'M84'))
                             for ln in out), out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=M600 VARIABLE=stage VALUE=0', out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_PAUSE_NOZZLE VARIABLE=target VALUE=0', out)

    # _UNBOUND_PRINT_ERROR --------------------------------------------------------------------------------------

    def test_error_switches_off_first_and_is_no_print_end(self):
        out = self.render('_UNBOUND_PRINT_ERROR', **self.state())
        self.assertEqual(out[0], '_UNBOUND_END_OFF')
        self.assertFalse(any('ARCO_PRINT_END_OK' in ln for ln in out), out)
        msg = [ln for ln in out if ln.startswith('RESPOND')]
        self.assertEqual(len(msg), 1)
        self.assertIn('stopped on an error', msg[0])
        self.assertIn('Heaters and fans are off', msg[0])
        self.assertNotIn(';', msg[0])                                    # Klipper would cut the line there

    def test_error_makes_no_move_without_z_homed(self):
        for homed in ('', 'xy', 'z', 'xz'):
            out = self.render('_UNBOUND_PRINT_ERROR', **self.state(homed=homed))
            self.assertFalse(any(ln.startswith(('G1', 'G90', 'G91', '_UNBOUND_LIFT')) for ln in out), (homed, out))
            self.assertEqual(out[-2:], ['M400', 'M84'], homed)

    def test_error_lifts_and_parks_when_homed(self):
        printer = self.state()
        out = self.render('_UNBOUND_PRINT_ERROR', **printer)
        i = out.index('_UNBOUND_LIFT DZ=15.0')
        self.assertEqual(out[i + 1:], ['_UNBOUND_TO_WAIT F=3000', 'M400', 'M84'])
        full = self.expand(out, **printer)
        self.assertLess(full.index('TURN_OFF_HEATERS'), full.index('G1 Z15.0 F1000'))
        # object by object: above the highest part, as PRINT_END does
        out = self.render('_UNBOUND_PRINT_ERROR', **self.state(z=20.0, arco_ams={'print_max_z': 80.0}))
        self.assertIn('_UNBOUND_LIFT DZ=75.0', out)

    def test_error_tells_the_ams_before_the_moves(self):
        out = self.render('_UNBOUND_PRINT_ERROR', **self.state(arco_ams={'connected': True}))
        self.assertLess(out.index('P2 A7'), out.index('_UNBOUND_LIFT DZ=15.0'))
        out = self.render('_UNBOUND_PRINT_ERROR', **self.state(arco_ams={'connected': False}))
        self.assertNotIn('P2 A7', out)
        self.assertNotIn('P2 A7', self.render('_UNBOUND_PRINT_ERROR', **self.state()))

    def test_virtual_sdcard_section_only_adds_on_error_gcode(self):
        opts = [ln for ln in sections(MACROS)['virtual_sdcard'] if ln.strip() and not ln.lstrip().startswith('#')]
        self.assertEqual(opts, ['on_error_gcode: _UNBOUND_PRINT_ERROR'])
        # printer.cfg keeps its own section with the path, and includes this file before it
        tpl = open(PRINTER, encoding='utf-8').read()
        self.assertIn('path: /home/mks/printer_data/gcodes', '\n'.join(sections(PRINTER)['virtual_sdcard']))
        self.assertLess(tpl.index('unbound_macro.cfg]'), tpl.index('[virtual_sdcard]'))

    # idle timeout ----------------------------------------------------------------------------------------------

    def idle(self, paused, target, ams=True):
        printer = {'pause_resume': {'is_paused': paused}, 'extruder': {'target': target}}
        if ams:
            printer['arco_ams'] = {'resume_reheat': True}
        return self.render('_UNBOUND_IDLE_TIMEOUT', **printer)

    def test_idle_switches_the_fans_off(self):
        out = self.idle(False, 215.)
        for cmd in FANS + ['TURN_OFF_HEATERS', 'M84']:
            self.assertIn(cmd, out)
        self.assertIn('Idle: heaters, fans and motors off', out[0])

    def test_idle_in_a_pause_leaves_the_fans(self):
        for paused, target, ams in ((True, 215., True), (True, 215., False), (True, 0., True)):
            out = self.idle(paused, target, ams)
            self.assertFalse(any(ln in FANS for ln in out), out)

    # SAVE_CONFIG -----------------------------------------------------------------------------------------------

    def test_save_config_refuses_in_a_print(self):
        for state in ('printing', 'paused'):
            with self.assertRaises(Refused) as e:
                self.render('SAVE_CONFIG', print_stats={'state': state})
            self.assertIn('not while a print is %s' % state, str(e.exception))
            self.assertIn('save them after the print', str(e.exception))

    def test_save_config_runs_outside_a_print(self):
        for state in ('standby', 'complete', 'cancelled', 'error'):
            out = self.render('SAVE_CONFIG', print_stats={'state': state})
            self.assertEqual(out, ['TURN_OFF_HEATERS', 'G4 P1000', 'M400', '_UNBOUND_SAVE_CONFIG'], state)
        self.assertEqual(self.render('SAVE_CONFIG')[0], 'TURN_OFF_HEATERS')     # no print_stats: no refusal


if __name__ == '__main__':
    unittest.main()
