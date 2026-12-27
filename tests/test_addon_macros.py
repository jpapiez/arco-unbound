"""AddOn.cfg macros rendered the way Klipper renders them (jinja2 with { } for expressions): LOAD_FILAMENT /
UNLOAD_FILAMENT go through the AMS when one is connected (Mainsail / Fluidd buttons), else straight to the extruder."""
import io
import os
import re
import unittest

try:
    import jinja2
except ImportError:                                   # pragma: no cover - the test venv has it
    jinja2 = None

TEMPLATE = os.path.join(os.path.dirname(__file__), '..', 'config', 'templates', 'AddOn.cfg.template')
# the print start macros moved here from the template (2026-12-14)
KIT_MACROS = os.path.join(os.path.dirname(__file__), '..', 'config', 'unbound_macro.cfg')


def macros(path=TEMPLATE):
    """{name: gcode template text} from the [gcode_macro ...] sections of path (default: the template)"""
    out, name, body = {}, None, None
    with open(path, encoding='utf-8') as f:
        for line in f:
            m = re.match(r'^\[gcode_macro (\S+)\]', line)
            if m or line.startswith('['):
                if name and body is not None:
                    out[name] = ''.join(body)
                name, body = (m.group(1) if m else None), None
                continue
            if name and line.startswith('gcode:'):
                body = []
            elif body is not None:
                if line.strip() and not line[0].isspace():     # the next option of the section ends the gcode
                    out[name], body = ''.join(body), None
                    name = None
                else:
                    body.append(line[4:] if line.startswith('    ') else line)
    if name and body is not None:
        out[name] = ''.join(body)
    return out


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class FilamentMacros(unittest.TestCase):
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = macros(KIT_MACROS)
        self.m.update(macros())                    # AddOn.cfg is read later and wins, as in Klipper

    def run_macro(self, name, params=None, ams=None, target=0.0, temp=25.0):
        printer = {'extruder': {'target': target, 'temperature': temp}}
        if ams is not None:
            printer['arco_ams'] = ams
        text = self.env.from_string(self.m[name]).render(params=params or {}, printer=printer)
        return [ln.strip() for ln in text.splitlines() if ln.strip()]

    def test_load_with_ams_is_the_display_load(self):
        ams = {'connected': True, 'responsive': True, 'loaded': 0}
        self.assertEqual(self.run_macro('LOAD_FILAMENT', {'SLOT': '2', 'TEMP': '250'}, ams), ['P1 T2 S250'])
        self.assertEqual(self.run_macro('LOAD_FILAMENT', {'SLOT': '3'}, ams), ['P1 T3'])   # the slot's own temperature
        out = self.run_macro('LOAD_FILAMENT', {}, ams)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith('RESPOND TYPE=error'))          # no blind push without a slot

    def test_unload_with_ams_takes_the_loaded_slot(self):
        on = {'connected': True, 'responsive': True}
        self.assertEqual(self.run_macro('UNLOAD_FILAMENT', {}, dict(on, loaded=4)), ['P1 B4'])
        self.assertEqual(self.run_macro('UNLOAD_FILAMENT', {'SLOT': '1', 'TEMP': '270'}, dict(on, loaded=4)),
                         ['P1 B1 S270'])
        out = self.run_macro('UNLOAD_FILAMENT', {}, dict(on, loaded=None))
        self.assertTrue(out[0].startswith('RESPOND TYPE=error'))

    def test_without_ams_straight_to_the_extruder(self):
        for ams in (None, {'connected': False, 'responsive': False, 'loaded': 0},
                    {'connected': True, 'responsive': False, 'loaded': 2}):     # port open, AMS quiet
            self.assertEqual(self.run_macro('LOAD_FILAMENT', {'TEMP': '250', 'LENGTH': '60'}, ams),
                             ['_ARCO_LOAD_DIRECT TEMP=250 LENGTH=60'])
            self.assertEqual(self.run_macro('UNLOAD_FILAMENT', {}, ams), ['_ARCO_UNLOAD_DIRECT'])

    def render(self, name, params=None, **printer):
        text = self.env.from_string(self.m[name]).render(params=params or {}, printer=printer)
        return [ln.strip() for ln in text.splitlines() if ln.strip()]

    def test_multicolour_without_ams_asks_instead_of_failing(self):
        """2026-11-17: no error any more - standalone mode, a question, and the print waits paused"""
        out = self.render('UNBOUND_PRINT_START', {'MULTI': '1'}, toolhead={'homed_axes': 'xyz'})
        self.assertIn('P0 M3', out)
        self.assertIn('RESPOND PREFIX=arcoscreen-manual MSG=ask', out)
        self.assertEqual(out[-1], 'PAUSE')
        self.assertTrue(any('_ARCO_MANUAL_MULTI ANSWER=GO' in ln for ln in out))
        self.assertFalse(any('action_raise_error' in ln for ln in out))
        single = self.render('UNBOUND_PRINT_START', {'MULTI': '0'}, toolhead={'homed_axes': 'xyz'})
        self.assertNotIn('PAUSE', single)
        with_ams = self.render('UNBOUND_PRINT_START', {'MULTI': '1'}, toolhead={'homed_axes': 'xyz'},
                               arco_ams={'connected': True, 'responsive': True, 'refill': False})
        self.assertIn('P0 M1', with_ams)
        self.assertNotIn('PAUSE', with_ams)

    def test_one_used_colour_without_ams_asks_nothing(self):
        """2026-12-25: four filaments in the slicer's list, one used"""
        homed, move = {'homed_axes': 'xyz'}, {'absolute_extrude': False}
        for ams in ({}, {'arco_ams': {'connected': True, 'responsive': False, 'filament_watch': {'mode': 3}}}):
            for used, asks in ((1, False), (2, True), (0, True)):
                fc = {'unbound_filecheck': {'colours': used}}
                out = self.render('UNBOUND_PRINT_START', {'MULTI': '1'}, toolhead=homed, **ams, **fc)
                self.assertIn('P0 M3', out)
                self.assertEqual('PAUSE' in out, asks)
                self.assertEqual(any('MSG=ask' in ln for ln in out), asks)
                out = self.render('UNBOUND_SPOOLCHANGE', {'FLUSH': '0', 'TOOL': '1'}, gcode_move=move, **ams, **fc)
                self.assertEqual('M600 TOOL=1' in out, asks)
                self.assertEqual(any(ln.startswith('G1 E') for ln in out), asks)
        # with the AMS everything stays as it was
        ams = {'connected': True, 'responsive': True, 'refill': False, 'filament_watch': {'mode': 1}}
        one = {'unbound_filecheck': {'colours': 1}}
        self.assertIn('P0 M1', self.render('UNBOUND_PRINT_START', {'MULTI': '1'}, toolhead=homed, arco_ams=ams, **one))
        self.assertTrue(self.render('UNBOUND_SPOOLCHANGE', {'FLUSH': '9', 'TOOL': '1'}, gcode_move=move, arco_ams=ams,
                                    **one)[0].startswith('ARCO_AMS_PREPARE'))

    def test_the_answer(self):
        paused = {'is_paused': True}
        asked = {'gcode_macro _ARCO_MANUAL_MULTI': {'pending': 1}}       # 2026-12-14: only while it is asked
        self.assertIn('RESUME', self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'go'}, pause_resume=paused, **asked))
        out = self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'CANCEL'}, pause_resume=paused, **asked)
        self.assertIn('CANCEL_PRINT', out)
        self.assertNotIn('RESUME', out)
        self.assertIn('RESPOND PREFIX=arcoscreen-manual MSG=done', out)
        late = self.render('_ARCO_MANUAL_MULTI', {'ANSWER': 'GO'}, pause_resume={'is_paused': False})
        self.assertNotIn('RESUME', late)                                   # nothing waits: nothing happens

    def test_toolchange_without_ams_names_the_next_filament(self):
        move = {'absolute_extrude': False}
        out = self.render('UNBOUND_SPOOLCHANGE', {'FLUSH': '120', 'TOOL': '2'}, gcode_move=move)
        self.assertEqual(out[-1], 'M600 TOOL=2')
        self.assertEqual(self.render('UNBOUND_SPOOLCHANGE', {'FLUSH': '120'}, gcode_move=move)[-1], 'M600')
        m600 = self.render('M600', {'TOOL': '2'}, pause_resume={'is_paused': False}, toolhead={'homed_axes': ''})
        self.assertLess(m600.index('RESPOND PREFIX=arcoscreen-manual MSG="change 3"'), m600.index('PAUSE'))
        self.assertTrue(any('insert filament 3' in ln for ln in m600))
        plain = self.render('M600', {}, pause_resume={'is_paused': False}, toolhead={'homed_axes': ''})
        self.assertFalse(any('arcoscreen-manual' in ln for ln in plain))

    def test_pid_nozzle_parks_over_the_bed_centre(self):
        th = {'axis_minimum': {'x': -10, 'y': -10}, 'axis_maximum': {'x': 330, 'y': 330}}
        out = [ln.split(';')[0].strip() for ln in self.render('PID_NOZZLE', {'TEMP': '220'}, toolhead=th)]
        out = [ln for ln in out if ln]                                  # Klipper drops ; comments the same way
        self.assertLess(out.index('UNBOUND_HOME_IF_NEEDED'), out.index('G1 Z10 F900'))
        self.assertLess(out.index('G1 Z10 F900'), out.index('G1 X160.0 Y160.0 F6000'))
        self.assertLess(out.index('G1 X160.0 Y160.0 F6000'), out.index('PID_CALIBRATE HEATER=extruder TARGET=220'))

    def test_m600_shapes_the_tip_before_the_unload(self):
        out = self.render('M600', {}, pause_resume={'is_paused': False}, toolhead={'homed_axes': ''})
        out = [ln.split(';')[0].strip() for ln in out if not ln.strip().startswith('#')]
        self.assertLess(out.index('G1 E5 F300'), out.index('G1 E-5 F1800'))
        self.assertLess(out.index('G1 E-5 F1800'), [i for i, ln in enumerate(out) if ln.startswith('G1 E-') and
                                                     'F1800' not in ln][0])

    def test_m600_purge_only_after_the_load(self):
        loaded = {'filament_change': 1, 'stage': 1, 'load_speed': 300, 'antiooze': 2.0, 'antiooze_speed': 600}
        out = self.render('_ARCO_M600_PURGE', {}, **{'gcode_macro M600': loaded})
        self.assertIn('G1 E30.0 F300', out)
        out = self.render('_ARCO_M600_PURGE', {'LENGTH': '50'}, **{'gcode_macro M600': loaded})
        self.assertIn('G1 E50.0 F300', out)
        idle = dict(loaded, filament_change=0)
        self.assertFalse(any(ln.startswith('G1') for ln in
                             self.render('_ARCO_M600_PURGE', {}, **{'gcode_macro M600': idle})))

    def test_g30_homes_before_a_mesh_outside_a_print(self):
        out = self.render('G30', {}, print_stats={'state': 'standby'}, bed_mesh={'profiles': {}})
        out = [ln.split(';')[0].strip() for ln in out]
        self.assertLess(out.index('UNBOUND_HOME_IF_NEEDED'), out.index('BED_MESH_CALIBRATE PROFILE=default'))

    def test_reheat_ceiling_is_300(self):
        with io.open(os.path.join(os.path.dirname(TEMPLATE), '..', 'unbound_macro.cfg'), encoding='utf-8') as f:
            self.assertIn('M109 S{[[t, 200]|max, 300]|min}', f.read())

    def test_old_names_pass_on(self):
        """files sliced before the rename (2026-11-17) and with the Unleashed profiles call the old names"""
        self.assertEqual(self.render('PHROZEN_AMS_START', {'MULTI': '1'}), ['UNBOUND_PRINT_START MULTI=1'])
        self.assertEqual(self.render('PHROZEN_TOOLCHANGE', {'FLUSH': '120.5'}), ['UNBOUND_SPOOLCHANGE FLUSH=120.5'])

    def test_profiles_call_the_new_names(self):
        import glob
        import json
        files = glob.glob(os.path.join(os.path.dirname(TEMPLATE), '..', '..', 'orca', '*.json'))
        self.assertEqual(sorted(os.path.basename(f) for f in files), ['UNBOUND (adaptive + tower).json', 'UNBOUND (adaptive).json', 'UNBOUND.json'])
        for f in files:
            with open(f, encoding='utf-8') as fh:
                p = json.load(fh)
            self.assertEqual(p['name'], os.path.basename(f)[:-5])
            self.assertIn('UNBOUND_PRINT_START', p['machine_start_gcode'])
            self.assertEqual(p['change_filament_gcode'], 'UNBOUND_SPOOLCHANGE FLUSH=[flush_length] TOOL=[next_extruder]')
            self.assertNotIn('PHROZEN_', json.dumps(p))
            for k, v in dict(x=10000, y=10000, z=500, e=5000, extruding=20000, retracting=5000, travel=20000).items():
                self.assertEqual(p['machine_max_acceleration_' + k], [str(v)] * 2)      # as in Orca's own Arco profile

    def test_direct_always_heats_to_the_material(self):
        """a warm nozzle (205 C) below PETG's temperature is heated on, not taken as hot enough"""
        out = self.run_macro('_ARCO_LOAD_DIRECT', {'TEMP': '250'}, target=205.0, temp=205.0)
        self.assertIn('M109 S250', out)
        self.assertIn('M109 S230', self.run_macro('_ARCO_LOAD_DIRECT', {}))           # default: PLA / TPU
        self.assertIn('M109 S260', self.run_macro('_ARCO_UNLOAD_DIRECT', {}, target=260.0))   # never cooler
        self.assertIn('G1 E-90 F1200', self.run_macro('_ARCO_UNLOAD_DIRECT', {}))


def variable(section, name):
    """the literal value of variable_<name> in [gcode_macro <section>], parsed the way Klipper parses it"""
    import ast
    inside = False
    with open(TEMPLATE, encoding='utf-8') as f:
        for line in f:
            if line.startswith('['):
                inside = line.strip() == '[gcode_macro %s]' % section
            elif inside and line.startswith('variable_%s:' % name):
                return ast.literal_eval(line.split(':', 1)[1].strip())
    raise KeyError(name)


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


ZPREFIX = 'RESPOND PREFIX=arcoscreen-zoffset MSG='


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class ZOffsetTest(unittest.TestCase):
    """UNBOUND_Z_OFFSET_TEST: where the temperatures come from, the material question, the display lines"""

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = macros()
        self.table = variable('_UNBOUND_Z_OFFSET_MATERIALS', 'table')

    def printer(self, **over):
        p = {'print_stats': {'state': 'standby'},
             'configfile': {'settings': {'probe': {'z_offset': -0.04}}},
             'toolhead': {'max_accel': 40000, 'axis_maximum': {'x': 300, 'y': 300}},
             'gcode_macro GLOBAL_PARAM': {'g_wait_pause_x': 150, 'g_bottom_print_y': 290},
             'gcode_macro _UNBOUND_Z_OFFSET_MATERIALS': {'table': self.table}}
        p.update(over)
        return p

    def ams(self, loaded=2, saved=None, **kw):
        a = {'connected': True, 'responsive': True, 'loaded': loaded, 'filament_present': True, 'feeding': False}
        a.update(kw)
        out = {'arco_ams': a}
        if saved is not None:
            out['save_variables'] = {'variables': saved}
        return out

    def render(self, name, params=None, **printer):
        text = self.env.from_string(self.m[name]).render(params=params or {}, printer=printer,
                                                         action_raise_error=refuse)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return [ln for ln in lines if not ln.startswith('#')]          # Klipper drops the # comment lines

    def run_test(self, params=None, **over):
        return self.render('UNBOUND_Z_OFFSET_TEST', params, **self.printer(**over))

    def heats(self, out):
        return [ln for ln in out if ln.startswith(('M104 S', 'M109 S', 'M140 S', 'M190 S'))]

    def assertQuestion(self, out):
        self.assertIn('RESPOND TYPE=command MSG="action:prompt_begin Z offset test: material"', out)
        self.assertIn(ZPREFIX + '"material PLA:220:60 PETG:240:80 ABS:260:100"', out)
        self.assertEqual(self.heats(out), [])
        self.assertFalse(any(ln.startswith(('G1', 'G28', 'BED_MESH', 'ARCO_AMS_FEED')) for ln in out))
        self.assertFalse(any(ln.startswith(ZPREFIX + '"start') for ln in out))

    def test_table_is_the_display_presets(self):
        self.assertEqual(self.table, {'PLA': [220, 60], 'PETG': [240, 80], 'ABS': [260, 100]})

    def test_phase_lines_in_order(self):
        """the display's progress: each phase line right before its step, one per field"""
        out = self.run_test({'TEMP': '240', 'BED': '80', 'FIELDS': '5'})
        idx = lambda text: out.index(text)                                  # noqa: E731
        ph = lambda name: idx(ZPREFIX + '"phase %s"' % name)               # noqa: E731
        self.assertLess(idx(ZPREFIX + '"start 240 80"'), ph('warm'))
        self.assertLess(ph('warm'), idx('M190 S80'))
        self.assertLess(idx('M190 S80'), ph('home'))
        self.assertLess(ph('home'), idx('G28'))
        self.assertLess(ph('mesh'), [i for i, ln in enumerate(out) if ln.startswith('BED_MESH_CALIBRATE')][0])
        self.assertLess(ph('heat'), idx('M109 S240'))
        fields = [i for i, ln in enumerate(out) if ln.startswith(ZPREFIX + '"phase field')]
        self.assertEqual([out[i] for i in fields], [ZPREFIX + '"phase field %d 5"' % n for n in range(1, 6)])
        self.assertLess(idx('M109 S240'), fields[0])
        self.assertLess(fields[-1], ph('finish'))
        self.assertLess(ph('finish'), idx('_UNBOUND_Z_OFFSET_DIALOG'))

    def test_explicit_temperatures(self):
        out = self.run_test({'TEMP': '230', 'BED': '75'})
        self.assertIn('M109 S230', out)
        self.assertIn('M190 S75', out)
        self.assertIn(ZPREFIX + '"start 230 75"', out)
        self.assertIn('_UNBOUND_Z_OFFSET_DIALOG', out)
        with self.assertRaises(Refused):
            self.run_test({'TEMP': '170', 'BED': '60'})
        with self.assertRaises(Refused):
            self.run_test({'TEMP': '215', 'BED': '120'})
        # given values win over the AMS slot and over MATERIAL
        out = self.run_test({'TEMP': '230', 'BED': '75', 'MATERIAL': 'ABS'}, **self.ams(saved={'arco_ams_temp2': 260}))
        self.assertIn(ZPREFIX + '"start 230 75"', out)

    def test_only_one_temperature_is_an_error(self):
        for p in ({'TEMP': '215'}, {'BED': '60'}, {'TEMP': '215', 'MATERIAL': 'PLA'}):
            with self.assertRaises(Refused) as e:
                self.run_test(p)
            self.assertIn('TEMP and BED go together', str(e.exception))

    def test_material_lookup(self):
        for mat, t, b in (('PLA', 220, 60), ('petg', 240, 80), ('Abs', 260, 100)):
            out = self.run_test({'MATERIAL': mat})
            self.assertIn('M109 S%d' % t, out)
            self.assertIn('M140 S%d' % b, out)
            self.assertIn(ZPREFIX + '"start %d %d"' % (t, b), out)
        with self.assertRaises(Refused) as e:
            self.run_test({'MATERIAL': 'TPU'})
        self.assertIn('PLA, PETG, ABS', str(e.exception))

    def test_material_answer_is_saved_for_the_ams_slot(self):
        """the answer to the question is the loaded slot's material from then on (as a load by hand saves it:
        processing + 10); without an AMS, and for typed values, nothing is saved"""
        out = self.run_test({'MATERIAL': 'PETG'}, **self.ams(loaded=4, saved={}))
        save = 'SAVE_VARIABLE VARIABLE=arco_ams_temp4 VALUE=250'
        self.assertIn(save, out)
        self.assertLess(out.index(ZPREFIX + '"start 240 80"'), out.index(save))
        self.assertFalse(any('SAVE_VARIABLE' in ln for ln in self.run_test({'MATERIAL': 'PETG'})))
        given = self.run_test({'TEMP': '240', 'BED': '80'}, **self.ams(loaded=4, saved={}))
        self.assertFalse(any('SAVE_VARIABLE' in ln for ln in given))

    def test_ams_slot_temperature(self):
        """saved load temperature = processing + 10; the bed follows the nozzle"""
        for saved, t, b in ((225, 215, 60), (239, 229, 60), (240, 230, 80), (259, 249, 80), (260, 250, 100),
                            (265, 255, 100)):
            out = self.run_test({}, **self.ams(loaded=3, saved={'arco_ams_temp3': saved}))
            self.assertIn(ZPREFIX + '"start %d %d"' % (t, b), out, saved)
            self.assertIn('ARCO_AMS_PURGE LENGTH=30.0 TEMP=%d' % t, out)       # waits for it at the chute
            self.assertIn('M190 S%d' % b, out)
            self.assertTrue(any('AMS slot 3' in ln and 'nozzle %d C, bed %d C' % (t, b) in ln for ln in out))

    def test_ams_without_saved_temperature_asks(self):
        params = {'STEP': '0.01', 'FIELDS': '5'}
        for extra in (self.ams(loaded=2, saved={'arco_ams_temp1': 250}), self.ams(loaded=2)):
            out = self.run_test(dict(params), **extra)
            self.assertQuestion(out)
            buttons = [ln for ln in out if 'action:prompt_button ' in ln]
            self.assertEqual(buttons, [
                'RESPOND TYPE=command MSG="action:prompt_button PLA 220/60|UNBOUND_Z_OFFSET_TEST MATERIAL=PLA FIELDS=5 STEP=0.01|primary"',
                'RESPOND TYPE=command MSG="action:prompt_button PETG 240/80|UNBOUND_Z_OFFSET_TEST MATERIAL=PETG FIELDS=5 STEP=0.01|primary"',
                'RESPOND TYPE=command MSG="action:prompt_button ABS 260/100|UNBOUND_Z_OFFSET_TEST MATERIAL=ABS FIELDS=5 STEP=0.01|primary"'])
            self.assertIn('RESPOND TYPE=command MSG="action:prompt_footer_button Cancel|_UNBOUND_Z_OFFSET_CLOSE|secondary"',
                          out)

    def test_no_ams_asks(self):
        out = self.run_test({'CENTER': '-0.02'})
        self.assertQuestion(out)
        self.assertTrue(any('MATERIAL=PLA CENTER=-0.02|primary' in ln for ln in out))
        self.assertQuestion(self.run_test({}, **self.ams(connected=False, responsive=False, loaded=None)))

    def test_refusals_come_before_the_question(self):
        cases = [({}, {'print_stats': {'state': 'printing'}}, 'not while a print'),
                 ({'FIELDS': '4'}, {}, 'FIELDS must be'),
                 ({'STEP': '0.1'}, {}, 'STEP must be'),
                 ({'CENTER': '-0.2'}, {}, 'allowed is -0.20 to 0.06'),
                 ({}, self.ams(filament_present=False), 'load an AMS slot first'),
                 ({}, self.ams(loaded=None), 'load an AMS slot first'),
                 ({}, {'arco_ams': {'connected': True, 'responsive': True, 'loaded': 2, 'filament_present': True}},
                  'cannot feed')]
        for params, over, text in cases:
            with self.assertRaises(Refused) as e:
                self.run_test(params, **over)
            self.assertIn(text, str(e.exception))

    AMS_LOAD = ('UNBOUND_Z_OFFSET_TEST: no filament loaded - load an AMS slot first (AMS page on the display, '
                'or LOAD_FILAMENT SLOT=<n>)')
    PLAIN_LOAD = ('UNBOUND_Z_OFFSET_TEST: no filament loaded - load filament first (Filament page on the display, '
                  'or LOAD_FILAMENT)')

    def test_no_filament_says_how_to_load(self):
        """with an AMS: load a slot (filament in the head without a known slot is not enough); without: plain load"""
        cases = [(self.ams(filament_present=False), self.AMS_LOAD),
                 (self.ams(filament_present=False, loaded=None), self.AMS_LOAD),
                 (self.ams(filament_present=True, loaded=None), self.AMS_LOAD),
                 (self.ams(connected=False, responsive=False, loaded=None, filament_present=False), self.PLAIN_LOAD),
                 (self.ams(responsive=False, loaded=None, filament_present=False), self.PLAIN_LOAD)]
        for over, text in cases:
            with self.assertRaises(Refused) as e:
                self.run_test({}, **over)
            self.assertEqual(str(e.exception), text, over)
        # the driver that cannot feed is told first: loading would not get past it
        old = {'arco_ams': {'connected': True, 'responsive': True, 'loaded': None, 'filament_present': False}}
        with self.assertRaises(Refused) as e:
            self.run_test({}, **old)
        self.assertIn('cannot feed', str(e.exception))

    def extrusions(self, out):
        return [i for i, ln in enumerate(out) if ln.startswith('G1') and ' E' in ln]

    def test_ams_feed_around_the_extrusion(self):
        out = self.run_test({'TEMP': '240', 'BED': '80'}, **self.ams())
        ex = self.extrusions(out)
        self.assertTrue(ex)
        self.assertLess(out.index('ARCO_AMS_FEED ENABLE=1 TEMP=240'), ex[0])
        self.assertGreater(out.index('ARCO_AMS_FEED ENABLE=0'), ex[-1])
        # the nozzle heats on the way (M104) and is waited for at the chute BEFORE the AMS is told to feed
        # (TEMP= on the feed): an open feed phase with nothing drawn ends in +PAUSE:c (2026-11-27)
        self.assertLess(out.index('M104 S240'), out.index('ARCO_AMS_FEED ENABLE=1 TEMP=240'))
        self.assertLess(out.index('ARCO_AMS_FEED ENABLE=1 TEMP=240'),
                        out.index('ARCO_AMS_PURGE LENGTH=30.0 TEMP=240'))
        plain = self.run_test({'TEMP': '240', 'BED': '80'})
        self.assertTrue(self.extrusions(plain))
        self.assertFalse(any('ARCO_AMS_FEED' in ln for ln in plain))

    def test_soak_waits_hot_before_the_first_field(self):
        # 2026-11-28: SOAK= waits at the print temperature (over the chute with an AMS) before the feed and purge
        out = self.run_test({'TEMP': '240', 'BED': '80', 'SOAK': '3'}, **self.ams())
        wait = out.index('G4 P180000')
        self.assertLess(out.index('_UNBOUND_TO_CHUTE'), wait)
        self.assertLess(out.index('M109 S240'), wait)
        self.assertLess(wait, out.index('ARCO_AMS_FEED ENABLE=1 TEMP=240'))
        self.assertLess(wait, self.extrusions(out)[0])
        plain = self.run_test({'TEMP': '240', 'BED': '80', 'SOAK': '20'})
        self.assertIn('G4 P600000', plain)                                  # at most 10 minutes
        self.assertLess(plain.index('G4 P600000'), self.extrusions(plain)[0])
        none = self.run_test({'TEMP': '240', 'BED': '80'}, **self.ams())
        self.assertFalse(any(ln.startswith('G4 P') and int(ln.split('P')[1]) >= 60000 for ln in none))
        self.assertFalse(any('(SOAK)' in ln for ln in none))

    def test_start_line_once_and_before_heating(self):
        out = self.run_test({'MATERIAL': 'PLA'})
        starts = [i for i, ln in enumerate(out) if ln.startswith(ZPREFIX + '"start')]
        self.assertEqual(len(starts), 1)
        self.assertLess(starts[0], out.index('M104 S140'))

    def test_the_row_is_in_the_middle_and_not_too_full(self):
        """2026-11-27: a value picked from a row at the front edge, printed at flow 1, left a print in the middle
        of the bed in the air"""
        out = self.run_test({'TEMP': '240', 'BED': '80'})
        mesh = [ln for ln in out if ln.startswith('BED_MESH_CALIBRATE')][0]
        self.assertIn('MESH_MIN=56.0,158.0 MESH_MAX=244.0,189.0', mesh)
        # 2026-11-28: one touch can sit a whole field off -- three touches, median; 2026-12-02: at 5 mm/s like every
        # other probing, so the offset found here holds for the print's mesh
        self.assertTrue(mesh.endswith('PROBE_COUNT=7,4 PROBE_SPEED=5.0 SAMPLES=3 SAMPLES_RESULT=median'), mesh)
        slow = self.run_test({'TEMP': '240', 'BED': '80', 'MESH_SPEED': '2'})
        self.assertIn('PROBE_SPEED=2.0 SAMPLES=3 ', [ln for ln in slow if ln.startswith('BED_MESH_CALIBRATE')][0])
        fast = self.run_test({'TEMP': '240', 'BED': '80', 'MESH_SPEED': '9', 'MESH_SAMPLES': '0'})
        self.assertIn('PROBE_SPEED=5 SAMPLES=1 ', [ln for ln in fast if ln.startswith('BED_MESH_CALIBRATE')][0])
        self.assertIn('G1 X58.0 Y160.0 F6000', out)                         # the prime line, 5 mm in front
        # field 1: its lead-in starts 12 mm right of the field's corner, 2.5 mm in front, and runs into it
        i = out.index('G1 X70.0 Y162.5 F6000')
        self.assertEqual(out[i + 1:i + 3], ['G1 Z0.25 F600', 'G1 E0.8 F2400'])
        self.assertTrue(out[i + 3].startswith('G1 X58.0 E') and out[i + 4].startswith('G1 Y165.0 E'), out[i + 3:i + 5])
        self.assertTrue(out[i + 5].startswith('G1 Y187.0 E'))               # the field's first line follows
        self.assertEqual(sum(ln.endswith('Y162.5 F6000') for ln in out), 7)  # one lead-in per field
        plain = self.run_test({'TEMP': '240', 'BED': '80', 'LEAD': '0'})     # LEAD=0: as it was
        self.assertIn('G1 X58.0 Y165.0 F6000', plain)
        self.assertFalse(any('Y162.5' in ln for ln in plain))
        self.assertFalse(any(' Y150' in ln for ln in out))                  # the homing spot stays free
        full = [ln for ln in self.run_test({'TEMP': '240', 'BED': '80', 'FLOW': '1.0'}) if ln.startswith('G1 Y')][0]
        lean = [ln for ln in out if ln.startswith('G1 Y')][0]
        e = lambda ln: float(ln.split(' E')[1].split()[0])                  # noqa: E731
        self.assertAlmostEqual(e(lean) / e(full), 0.95, places=3)
        for name in ('flow VALUE=0.95', 'y VALUE=165.0', 'h VALUE=0.25'):
            self.assertIn('SET_GCODE_VARIABLE MACRO=UNBOUND_Z_OFFSET_TEST VARIABLE=' + name, out)
        with self.assertRaises(Exception) as err:
            self.run_test({'TEMP': '240', 'BED': '80', 'FLOW': '1.5'})
        self.assertIn('FLOW must be 0.8 to 1.2', str(err.exception))
        for ok in ('0.8', '1.2', '1.04'):                                  # a flow above 1 is a real case
            self.assertTrue(self.run_test({'TEMP': '240', 'BED': '80', 'FLOW': ok}))
        self.assertTrue(any('flow 0.95' in ln and 'slicer profile' in ln for ln in out))

    def finished(self, **kw):
        m = {'done': 1, 'fields': 7, 'step': 0.02, 'center': 0.0, 'base': -0.04, 'temp': 240, 'bed': 80,
             'flow': 0.9, 'y': 139.0, 'h': 0.2}
        m.update(kw)
        return {'gcode_macro UNBOUND_Z_OFFSET_TEST': m, 'print_stats': {'state': 'standby'},
                'configfile': {'settings': {'probe': {'z_offset': m['base']}}}}

    def test_pick_dialog(self):
        out = self.render('_UNBOUND_Z_OFFSET_DIALOG', {}, **self.finished())
        self.assertIn('RESPOND TYPE=command MSG="action:prompt_text Pick the smoothest field: no gaps between the '
                      'lines and no ridges."', out)
        self.assertIn('RESPOND TYPE=command MSG="action:prompt_text Ridges or a see-through field: the nozzle is too '
                      'close. Separate round lines: too far."', out)
        self.assertTrue(any('Field 1 (left' in ln and '0.020 mm' in ln and 'field 7 (right) is -0.100 mm' in ln
                            for ln in out))
        self.assertEqual(out[-2], ZPREFIX + '"pick 7 -0.040 0.02 0.0"')
        self.assertEqual(sum('|UNBOUND_Z_OFFSET_PICK FIELD=' in ln for ln in out), 7)
        # at 0.02 a whole row further or closer would leave -0.20 .. 0.06: no repeat button
        self.assertFalse(any('|UNBOUND_Z_OFFSET_TEST ' in ln for ln in out))
        out = self.render('_UNBOUND_Z_OFFSET_DIALOG', {}, **self.finished(step=0.01))
        repeats = [ln for ln in out if '|UNBOUND_Z_OFFSET_TEST ' in ln]
        self.assertEqual(len(repeats), 2)
        self.assertIn('CENTER=0.0600 STEP=0.01', repeats[0])
        self.assertIn('CENTER=-0.0600 STEP=0.01', repeats[1])
        for ln in repeats:
            self.assertIn('TEMP=240 BED=80', ln)
            self.assertIn('FIELDS=7', ln)
            # the repeat prints where and how the first row was printed (2026-11-28: it fell back to the defaults)
            self.assertIn('Y=139.0 FLOW=0.9 H=0.2|secondary', ln)
        self.assertIn('RESPOND TYPE=command MSG="action:prompt_footer_button Later|_UNBOUND_Z_OFFSET_CLOSE|secondary"',
                      out)

    def test_pick_applies_and_says_chosen(self):
        out = self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '6'}, **self.finished())
        self.assertIn('SET_GCODE_OFFSET Z=0.04 MOVE=0', out)
        self.assertIn('Z_OFFSET_APPLY_PROBE', out)
        self.assertEqual(out[-1], ZPREFIX + '"chosen 6 -0.080"')
        self.assertIn('RESPOND TYPE=command MSG="action:prompt_footer_button Later|_UNBOUND_Z_OFFSET_CLOSE|secondary"',
                      out)

    def test_pick_half_field(self):
        out = self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '4.5'}, **self.finished())
        self.assertIn('SET_GCODE_OFFSET Z=0.01 MOVE=0', out)
        self.assertEqual(out[-1], ZPREFIX + '"chosen 4.5 -0.050"')
        self.assertFalse(any('edge of the row' in ln for ln in out))
        for bad in ('0.5', '7.5', '4.3', '0'):
            with self.assertRaises(Refused) as e:
                self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': bad}, **self.finished())
            self.assertIn('steps of 0.5', str(e.exception))
        self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '1'}, **self.finished())       # the edges stay valid
        self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '7'}, **self.finished())

    def test_pick_of_the_running_value_closes(self):
        out = self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '4'}, **self.finished())
        self.assertNotIn('Z_OFFSET_APPLY_PROBE', out)
        self.assertIn('_UNBOUND_Z_OFFSET_CLOSE', out)
        # the display says why nothing is saved (2026-11-23), before the close
        self.assertLess(out.index(ZPREFIX + '"same 4 -0.040"'), out.index('_UNBOUND_Z_OFFSET_CLOSE'))

    def test_purge_at_the_chute_with_the_ams(self):
        """2026-11-23: heat and purge over the chute, then the prime line; without the AMS as before"""
        out = self.run_test({'PURGE': '25'}, **self.ams(saved={'arco_ams_temp2': 250}))
        feed = out.index('ARCO_AMS_FEED ENABLE=1 TEMP=240')
        purge = out.index('ARCO_AMS_PURGE LENGTH=25.0 TEMP=240')
        self.assertLess(out.index(ZPREFIX + '"phase heat"'), feed)
        self.assertLess(feed, purge)
        self.assertNotIn('M109 S240', out)                          # the purge heats, at the chute
        self.assertLess(purge, out.index('G1 E2.5 F300'))
        self.assertLess(purge, out.index(ZPREFIX + '"phase field 1 7"'))
        out = self.run_test({'TEMP': '240', 'BED': '80'})
        self.assertFalse(any(ln.startswith('ARCO_AMS_PURGE') for ln in out))
        self.assertLess(out.index('M109 S240'), out.index('G1 E4 F300'))

    def test_close_and_save(self):
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_CLOSE'),
                         ['RESPOND TYPE=command MSG="action:prompt_end"', ZPREFIX + 'end'])
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_SAVE', print_stats={'state': 'standby'}),
                         ['RESPOND TYPE=command MSG="action:prompt_end"', 'SAVE_CONFIG'])

    def test_pick_and_save_wait_for_the_print(self):
        """2026-11-30: a dialog left open and answered during a print set the print's G-code offset to 0, and the
        save restarted Klipper in the middle of it"""
        for state in ('printing', 'paused'):
            with self.assertRaises(Refused) as e:
                self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '6'}, **dict(self.finished(), print_stats={'state': state}))
            self.assertIn('not while a print', str(e.exception))
            with self.assertRaises(Refused):
                self.render('_UNBOUND_Z_OFFSET_SAVE', print_stats={'state': state})
        for state in ('standby', 'complete', 'cancelled'):
            self.assertIn('Z_OFFSET_APPLY_PROBE', self.render('UNBOUND_Z_OFFSET_PICK', {'FIELD': '6'},
                                                               **dict(self.finished(), print_stats={'state': state})))
            self.assertIn('SAVE_CONFIG', self.render('_UNBOUND_Z_OFFSET_SAVE', print_stats={'state': state}))

    def test_a_test_that_stops_on_an_error_is_cleaned_up(self):
        """2026-11-30: a failing command ended the test before heaters, AMS feed, offset and mesh were reset"""
        out = self.run_test({'TEMP': '240', 'BED': '80'})
        arm = out.index('UPDATE_DELAYED_GCODE ID=_UNBOUND_Z_OFFSET_GUARD DURATION=1')
        self.assertLess(out.index('SET_GCODE_VARIABLE MACRO=UNBOUND_Z_OFFSET_TEST VARIABLE=running VALUE=1'), arm)
        self.assertLess(arm, out.index('M190 S80') if 'M190 S80' in out else len(out))
        self.assertLess(out.index('TURN_OFF_HEATERS'),
                        out.index('SET_GCODE_VARIABLE MACRO=UNBOUND_Z_OFFSET_TEST VARIABLE=running VALUE=0'))
        m = {'gcode_macro UNBOUND_Z_OFFSET_TEST': {'running': 1},
             'configfile': {'settings': {'printer': {'max_accel': 40000.0}}},
             'bed_mesh': {'profiles': {'z_offset_test': {}, 'default': {}}}, 'arco_ams': {}}
        out = self.render('_UNBOUND_Z_OFFSET_GUARD_CHECK', **m)
        self.assertEqual(out[:3], ['SET_GCODE_VARIABLE MACRO=UNBOUND_Z_OFFSET_TEST VARIABLE=running VALUE=0',
                                   'TURN_OFF_HEATERS', 'M107'])
        for ln in ('SET_GCODE_OFFSET Z=0 MOVE=0', 'SET_VELOCITY_LIMIT ACCEL=40000.0',
                   'BED_MESH_PROFILE REMOVE=z_offset_test', '_UNBOUND_LOAD_MESH', '_UNBOUND_Z_OFFSET_CLOSE',
                   'ARCO_AMS_FEED ENABLE=0'):
            self.assertIn(ln, out)
        m['gcode_macro UNBOUND_Z_OFFSET_TEST'] = {'running': 0}                 # finished normally: nothing
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_GUARD_CHECK', **m), [])

    def test_every_later_and_cancel_closes_both(self):
        block = self.block()
        footers = [ln for ln in block if 'prompt_footer_button' in ln]
        self.assertGreaterEqual(len(footers), 3)
        for ln in footers:
            self.assertIn('|_UNBOUND_Z_OFFSET_CLOSE|', ln)

    def block(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            lines = f.read().splitlines()
        start = [i for i, ln in enumerate(lines) if ln.startswith('#@FEAT z_offset_test |')]
        self.assertEqual(len(start), 1)
        end = next(i for i in range(start[0] + 1, len(lines)) if lines[i].startswith('#@'))
        self.assertEqual(lines[end], '#@ENDFEAT')
        return lines[start[0]:end + 1]

    def test_feat_block_is_well_formed_and_names_are_new(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            lines = f.read().splitlines()
        block = self.block()
        start = lines.index(block[0])
        self.assertEqual(lines[start - 2], '#@ENDFEAT')                 # right after another block
        self.assertFalse(any(ln.startswith('#@FEAT cal_z_offset') for ln in lines))     # taken out 2026-12-26
        self.assertTrue(any(ln.startswith('#@RETIRE cal_z_offset |') for ln in lines))
        mine = [ln for ln in block if ln.startswith('[')]
        self.assertEqual(sorted(mine), sorted([
            '[gcode_macro _UNBOUND_Z_OFFSET_MATERIALS]', '[gcode_macro UNBOUND_Z_OFFSET_TEST]',
            '[gcode_macro _UNBOUND_Z_OFFSET_DIALOG]', '[gcode_macro UNBOUND_Z_OFFSET_PICK]',
            '[gcode_macro _UNBOUND_Z_OFFSET_CLOSE]', '[gcode_macro _UNBOUND_Z_OFFSET_SAVE]',
            '[delayed_gcode _UNBOUND_Z_OFFSET_GUARD]', '[gcode_macro _UNBOUND_Z_OFFSET_GUARD_CHECK]',
            '[gcode_macro _UNBOUND_Z_OFFSET_STOP_CHECK]', '[gcode_macro _UNBOUND_Z_OFFSET_STOPPED]']))
        rest = lines[:start] + lines[start + len(block):]
        bare = [ln[len('#:off:'):].strip() if ln.startswith('#:off:') else ln.strip() for ln in rest]
        others = {ln for ln in bare if ln.startswith('[')}           # switched-off blocks count as well
        for sec in mine:
            self.assertNotIn(sec, others)
        self.assertFalse(any('#@REVISE' in ln for ln in block))


if __name__ == '__main__':
    unittest.main()
