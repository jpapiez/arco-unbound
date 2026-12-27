"""unbound_macro.cfg macros rendered the way Klipper renders them (jinja2 with { } for expressions): PAUSE parks,
M107 works without a [fan], CANCEL_PRINT ends as "cancelled", PRINT_END clears a half-done manual filament change,
the idle timeout leaves a paused print alone. Plus the guards of AddOn.cfg's calibration macros and a few lines of
unbound-homing.cfg and the printer.cfg template that the macros rely on."""
import os
import re
import types
import unittest

try:
    import jinja2
except ImportError:                                   # pragma: no cover - the test venv has it
    jinja2 = None

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, '..', 'config')
MACROS = os.environ.get('UNBOUND_MACRO_CFG') or os.path.join(CONFIG, 'unbound_macro.cfg')
ADDON = os.environ.get('UNBOUND_ADDON_CFG') or os.path.join(CONFIG, 'templates', 'AddOn.cfg.template')
HOMING = os.path.join(CONFIG, 'unbound-homing.cfg')
PRINTER = os.path.join(CONFIG, 'templates', 'printer.cfg.template')


def sections(path):
    """{section header: [lines]} - a later section of the same name merges into the first, as in Klipper"""
    out, name = {}, None
    with open(path, encoding='utf-8') as f:
        for line in f:
            m = re.match(r'^\[([^\]]+)\]', line)
            if m:
                name = m.group(1).strip()
                out.setdefault(name, [])
            elif name is not None:
                out[name].append(line.rstrip('\n'))
    return out


def gcode(path):
    """{section header: gcode template text} for every section with a gcode: option"""
    out = {}
    for name, lines in sections(path).items():
        body = None
        for line in lines:
            if body is None:
                if line.startswith('gcode:'):
                    body = []
            elif line.startswith('#'):
                continue                                # a comment line, dropped by Klipper's config parser
            elif line.strip() and not line[0].isspace():
                break                                   # the next option of the section ends the gcode
            else:
                body.append(line[4:] if line.startswith('    ') else line)
        if body is not None:
            out[name] = '\n'.join(body)
    return out


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


GLOBAL = {'g_wait_pause_x': 140, 'g_bottom_print_y': 295, 'g_spitting_start_x': 123.0}


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class UnboundMacros(unittest.TestCase):
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = gcode(MACROS)

    def render(self, name, params=None, **printer):
        text = self.env.from_string(self.m['gcode_macro ' + name]).render(params=params or {}, printer=printer,
                                                                          action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]      # Klipper drops the comments the same way

    def pause(self, params=None, paused=False, homed='xyz'):
        return self.render('PAUSE', params, pause_resume={'is_paused': paused}, toolhead={'homed_axes': homed})

    def test_pause_parks_only_a_running_homed_print(self):
        self.assertEqual(self.pause(), ['BASE_PAUSE', '_UNBOUND_PARK'])      # pause first, then park
        self.assertEqual(self.pause(paused=True), ['BASE_PAUSE'])            # a second PAUSE moves nothing
        self.assertEqual(self.pause({'PARK': '0'}), ['BASE_PAUSE'])
        self.assertEqual(self.pause({'PARK': '1'}), ['BASE_PAUSE', '_UNBOUND_PARK'])
        for homed in ('', 'xy', 'z', 'xz'):
            self.assertEqual(self.pause(homed=homed), ['BASE_PAUSE'], homed)

    def lift(self, dz, z, homed='xyz', top=303.0):
        return self.render('_UNBOUND_LIFT', {'DZ': str(dz)},
                           toolhead={'homed_axes': homed, 'axis_maximum': {'z': top}, 'position': {'z': z}})

    def test_lift_never_moves_down(self):
        self.assertEqual(self.lift(5, 10.0), ['G91', 'G1 Z5.0 F1000', 'G90'])
        self.assertEqual(self.lift(5, 300.0), ['G91', 'G1 Z2.5 F1000', 'G90'])     # as far as the travel allows
        self.assertEqual(self.lift(5, 302.75), [])                                 # was G1 Z-0.25
        self.assertEqual(self.lift(5, 302.5), [])
        self.assertEqual(self.lift(5, 303.0), [])
        self.assertEqual(self.lift(0, 10.0), [])
        self.assertEqual(self.lift(-2, 10.0), [])
        self.assertEqual(self.lift(5, 10.0, homed='xy'), [])                       # Z not homed: no move

    def park(self, params=None, z=10.0, **printer):
        return self.render('_UNBOUND_PARK', params, gcode_move={'position': {'z': z}},
                           **dict({'gcode_macro GLOBAL_PARAM': GLOBAL}, **printer))

    def to_wait(self, x, y):
        G = dict(GLOBAL, g_spitting_start_x=123.0, g_bottom_y=322, g_waittingarea_x=140, g_wipemouth_start_x=140,
                 g_wipe_out_y=300)
        return self.render('_UNBOUND_TO_WAIT', {'F': '3000'}, toolhead={'position': {'x': x, 'y': y}},
                           **{'gcode_macro GLOBAL_PARAM': G})

    def test_to_wait_leaves_the_chute_to_the_right_first(self):
        """2026-12-23: a load that failed at the chute parked straight across the scraper"""
        way = 'G1 X140 Y295 F3000'
        self.assertEqual(self.to_wait(123.0, 322.0), ['G90', 'G1 X138.0 F3000', way])
        for x, y in ((138.0, 322.0), (200.0, 322.0), (123.0, 150.0), (10.0, 290.0), (319.0, 260.0)):
            self.assertEqual(self.to_wait(x, y), ['G90', way], (x, y))

    def test_the_wipe_leaves_the_back_row_straight_to_the_front(self):
        """2026-12-23: the next move started at the wiper, and towards the back left it hit the scraper"""
        G = dict(GLOBAL, g_spitting_start_x=123.0, g_bottom_y=322, g_waittingarea_x=140, g_wipemouth_start_x=140,
                 g_wipe_out_y=300)
        out = self.render('_UNBOUND_WIPE', toolhead={'max_accel': 10000}, **{'gcode_macro GLOBAL_PARAM': G})
        self.assertEqual(out[-3:], ['G1 X200.0 F8000', 'G1 Y300 F8000', 'SET_VELOCITY_LIMIT ACCEL=10000'])

    # the nozzle switches (2026-12-23) -----------------------------------------------------------------------------
    BACK_ROW = dict(GLOBAL, g_spitting_start_x=123.0, g_bottom_y=322, g_waittingarea_x=140, g_wipemouth_start_x=140,
                    g_wipe_out_y=300)

    def cool_wipe(self, params=None, **printer):
        return self.render('_UNBOUND_COOL_WIPE', params, toolhead={'max_accel': 40000},
                           **dict({'gcode_macro GLOBAL_PARAM': self.BACK_ROW, 'extruder': {'temperature': 240.0}},
                                  **printer))

    def test_cool_wipe_heater_off_and_fans_full_as_the_wipe_begins(self):
        out = self.cool_wipe({'BACK': '140', 'FROM_CHUTE': '1', 'HOT': '240'}, **{'fan_generic cooling_fan': {'speed': 0.5},
                                                                    'output_pin fan_assist': {'value': 0.0}})
        self.assertEqual(out[:8], ['SET_VELOCITY_LIMIT ACCEL=20000', 'G90', 'G1 X140.0 Y322 F8000', 'M400', 'M104 S140',
                                   'M106 S255', 'M106 P2 S255', 'G1 X200.0 F8000'])
        waits = [ln.split('MAXIMUM=')[1] for ln in out if ln.startswith('TEMPERATURE_WAIT')]
        self.assertEqual(waits, ['215', '190', '165', '141'])
        for i, ln in enumerate(out):                                  # it waits right of the wiper, wipes after each
            if ln.startswith('TEMPERATURE_WAIT'):
                self.assertEqual((out[i - 1], out[i + 1]), ('G1 X200.0 F8000', 'G1 X140.0 F8000'))
        # out of the back row to the front, the fans and the acceleration back as they were
        self.assertEqual(out[-4:], ['G1 Y300 F8000', 'M106 S128', 'M106 P2 S0', 'SET_VELOCITY_LIMIT ACCEL=40000'])

    def test_cool_wipe_never_crosses_the_scraper(self):
        for params in ({'HOT': '240'}, {'BACK': '140', 'FROM_CHUTE': '1', 'HOT': '240'}):
            xs = [float(ln.split('X')[1].split()[0]) for ln in self.cool_wipe(params) if ln.startswith('G1 X')]
            self.assertGreaterEqual(min(xs), 140.0)

    def test_cool_wipe_does_not_wait_for_less_than_the_heater_keeps(self):
        self.assertEqual(self.steps(240, 165), [215, 190, 166])
        out = self.cool_wipe({'BACK': '0', 'HOT': '240'})                           # the end of a print: the heater is off already
        self.assertFalse([ln for ln in out if ln.startswith('M104')])
        self.assertIn('_UNBOUND_TO_BACK_ROW', out)

    def steps(self, hot, back=0):
        out = self.cool_wipe({'BACK': str(back), 'HOT': str(hot)})
        return [int(ln.split('MAXIMUM=')[1]) for ln in out if ln.startswith('TEMPERATURE_WAIT')]

    def test_cool_wipe_every_25_degrees_for_every_material(self):
        """2026-12-24: from the temperature it starts at, and always once more at 140 C"""
        self.assertEqual(self.steps(210), [185, 160, 141])                  # PLA
        self.assertEqual(self.steps(240), [215, 190, 165, 141])             # PETG
        self.assertEqual(self.steps(250), [225, 200, 175, 150, 141])        # ABS, ASA
        self.assertEqual(self.steps(260), [235, 210, 185, 160, 141])        # nylon
        self.assertEqual(self.steps(350)[-2:], [150, 141])
        self.assertEqual(self.steps(150), [141])
        out = self.cool_wipe(extruder={'temperature': 240.0})               # without HOT: what the nozzle has
        self.assertIn('TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=215', out)

    def home_wipe(self, on=1, state='printing', duration=0.0, target=140, slot=1, saved=None, calib=0, **more):
        return self.render('_UNBOUND_HOME_WIPE', {'CALIB': str(calib)}, **dict({
            'gcode_macro GLOBAL_PARAM': self.BACK_ROW, 'unbound_switches': {'clean_before_mesh': on},
            'print_stats': {'state': state, 'print_duration': duration}, 'extruder': {'target': target},
            'arco_ams': {'loaded': slot},
            'save_variables': {'variables': {'arco_ams_temp1': 250} if saved is None else saved}}, **more))

    def test_home_wipe_heats_for_the_loaded_slot_over_the_chute(self):
        out = self.home_wipe()
        self.assertEqual(out[1:], ['_UNBOUND_TO_BACK_ROW', 'G1 X123.0 F4000', 'M109 S240',
                                   '_UNBOUND_COOL_WIPE FROM_CHUTE=1 BACK=140 HOT=240', '_UNBOUND_WIPE'])
        # no AMS, or a slot it does not know: what the last print ran at
        for kw in ({'slot': 0}, {'slot': 3}):
            self.assertIn('M109 S215', self.home_wipe(saved={'unbound_last_nozzle': 215}, **kw))
        self.assertEqual(self.home_wipe(saved={})[-1], '_UNBOUND_WIPE')     # nothing known: as usual, no heating
        self.assertFalse([ln for ln in self.home_wipe(saved={}) if ln.startswith('M109')])

    def test_home_wipe_goes_by_the_file_when_nothing_else_is_known(self):
        """2026-12-27: the first print of an installation, no slot loaded: it wiped cold although the switch was on"""
        file = {'unbound_filecheck': {'nozzle': 245}}
        self.assertIn('M109 S245', self.home_wipe(slot=None, saved={}, **file))
        self.assertIn('M109 S245', self.home_wipe(slot=3, saved={}, **file))
        # what is known about the nozzle comes first
        self.assertIn('M109 S215', self.home_wipe(slot=None, saved={'unbound_last_nozzle': 215}, **file))
        self.assertIn('M109 S240', self.home_wipe(**file))
        # not known, no sense, an older extra without the value, or a calibration (no file starts): the plain wipe
        for kw in ({'unbound_filecheck': {'nozzle': 0}}, {'unbound_filecheck': {'nozzle': 420}}, {'unbound_filecheck': {}},
                   dict(file, calib=1, state='standby', target=150)):
            self.assertFalse([ln for ln in self.home_wipe(slot=None, saved={}, **kw) if ln.startswith('M109')], kw)

    def test_home_wipe_stays_the_plain_wipe_everywhere_else(self):
        for kw in ({'on': 0}, {'state': 'standby'}, {'state': 'paused'}, {'duration': 30.0}, {'target': 245},
                   {'target': 0}):
            self.assertEqual(self.home_wipe(**kw), ['_UNBOUND_WIPE'], kw)
        self.assertEqual(self.render('_UNBOUND_HOME_WIPE', extruder={'target': 140}), ['_UNBOUND_WIPE'])

    def test_home_wipe_before_a_calibration_from_the_display(self):
        """2026-12-25: bed mesh and Z tilt by hand are cleaned for as well, at the 150 C the display measures at"""
        for state in ('standby', 'complete', 'cancelled', 'error'):
            out = self.home_wipe(calib=1, state=state, duration=500.0, target=150)
            self.assertEqual(out[1:], ['_UNBOUND_TO_BACK_ROW', 'G1 X123.0 F4000', 'M109 S240',
                                       '_UNBOUND_COOL_WIPE FROM_CHUTE=1 BACK=150 HOT=240', '_UNBOUND_WIPE'], state)
            self.assertIn('cools to 150 C', out[0])
        for kw in ({'on': 0, 'state': 'standby'}, {'state': 'paused'}, {'state': 'printing', 'duration': 30.0},
                   {'state': 'standby', 'target': 0}, {'state': 'standby', 'target': 245}):
            self.assertEqual(self.home_wipe(calib=1, **kw), ['_UNBOUND_WIPE'], kw)
        self.assertFalse([ln for ln in self.home_wipe(calib=1, state='standby', saved={}) if ln.startswith('M109')])

    def nozzle_clean(self, params=None, homed='xyz', z=50.0, slot=1, saved=None):
        return self.render('NOZZLE_CLEAN', params, **{
            'gcode_macro GLOBAL_PARAM': self.BACK_ROW, 'arco_ams': {'loaded': slot},
            'toolhead': {'homed_axes': homed, 'position': types.SimpleNamespace(z=z)},
            'save_variables': {'variables': {'arco_ams_temp1': 250} if saved is None else saved}})

    def test_nozzle_clean_by_hand(self):
        """2026-12-25: the hot clean as a button in Mainsail and Fluidd; the heater is off afterwards"""
        clean = ['_UNBOUND_TO_BACK_ROW', 'G1 X123.0 F4000', 'M109 S240', 'M104 S0',
                 '_UNBOUND_COOL_WIPE FROM_CHUTE=1 BACK=0 HOT=240']
        out = self.nozzle_clean()
        self.assertEqual(out[0], '_UNBOUND_NOT_IN_PRINT NAME=NOZZLE_CLEAN')
        self.assertEqual(out[2:-1], clean)
        self.assertEqual(self.nozzle_clean(z=2.0)[2:-1], ['G90', 'G1 Z10 F600'] + clean)
        # never a Z home: a part may stand on the bed
        self.assertEqual(self.nozzle_clean(homed='')[2:-1], ['BED_MESH_CLEAR', 'G28 X Y'] + clean)
        self.assertEqual(self.nozzle_clean(homed='xy')[2:-1], ['BED_MESH_CLEAR'] + clean)
        self.assertIn('M109 S215', self.nozzle_clean(slot=0, saved={'unbound_last_nozzle': 215}))
        self.assertIn('M109 S260', self.nozzle_clean({'TEMP': '260'}))
        for kw in ({'params': {'TEMP': '150'}}, {'params': {'TEMP': '320'}}, {'saved': {}}):
            with self.assertRaises(Exception):
                self.nozzle_clean(**kw)

    def test_filament_temp_opens_the_dialog(self):
        self.assertEqual(self.render('FILAMENT_TEMP'), ['_UNBOUND_FILAMENT_TEMP'])
        self.assertIn('unbound_filament_temp', sections(MACROS))

    def test_park_lifts_and_goes_to_the_waiting_point(self):
        self.assertEqual(self.park(), ['_UNBOUND_LIFT DZ=5.0', '_UNBOUND_TO_WAIT F=4000'])   # no arco_ams
        self.assertEqual(self.park({'DZ': '2'})[0], '_UNBOUND_LIFT DZ=2.0')

    def test_park_lifts_above_the_highest_point_of_the_print(self):
        """object by object: a finished object of 80 mm, the nozzle at 10 mm -- 5 mm up would travel through it"""
        out = self.park(z=10.0, arco_ams={'print_max_z': 80.0})
        self.assertEqual(out, ['_UNBOUND_LIFT DZ=75.0', '_UNBOUND_TO_WAIT F=4000'])
        # layer by layer the highest point is the layer itself: 5 mm, as before
        self.assertEqual(self.park(z=42.4, arco_ams={'print_max_z': 42.4})[0], '_UNBOUND_LIFT DZ=5.0')
        # a nozzle above the highest point already (a hop): never less than DZ
        self.assertEqual(self.park(z=50.0, arco_ams={'print_max_z': 42.4})[0], '_UNBOUND_LIFT DZ=5.0')
        # an arco_ams that does not report the height (an older module): DZ
        self.assertEqual(self.park(z=10.0, arco_ams={})[0], '_UNBOUND_LIFT DZ=5.0')
        self.assertEqual(self.park({'DZ': '2'}, z=10.0, arco_ams={'print_max_z': 80.0})[0], '_UNBOUND_LIFT DZ=72.0')

    def soak(self, target, held=0, was=80.0, seconds=360):
        v = {'seconds': seconds, 'held': held, 'target': was}
        return self.render('_UNBOUND_BED_SOAK', {'TARGET': str(target)}, **{'gcode_macro _UNBOUND_BED_SOAK': v})

    def test_bed_soak_waits_six_minutes_from_when_the_bed_got_there(self):
        """2026-11-29: the nozzle came closer for ~30 min after the bed reached 80 C -- M190 lets it settle first;
        6 minutes since 2026-11-30 (10 at first); off by default since 2026-12-02, 6 minutes when switched on"""
        sec = sections(MACROS)['gcode_macro _UNBOUND_BED_SOAK']
        self.assertIn('variable_seconds: 0', sec)
        self.assertIn('variable_on_minutes: 6', sec)
        self.assertIn('_UNBOUND_BED_SOAK TARGET=80.0', self.render('M190', {'S': '80'}))
        self.assertNotIn('_UNBOUND_BED_SOAK TARGET=0.0', self.render('M190', {'S': '0'}))
        out = self.soak(80.0)                                       # just got there: the full 6 minutes
        self.assertIn('G4 P360000', out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=360', out)
        self.assertIn('G4 P120000', self.soak(80.0, held=240))      # hot for 4 minutes already: the rest
        self.assertFalse(any(ln.startswith('G4') for ln in self.soak(80.0, held=900)))     # a second print
        self.assertIn('G4 P360000', self.soak(100.0, held=900, was=80.0))   # another temperature counts anew
        self.assertFalse(any(ln.startswith('G4') for ln in self.soak(35.0)))                 # a warm bed only
        self.assertFalse(any(ln.startswith('G4') for ln in self.soak(80.0, seconds=0)))       # switched off

    def test_print_start_keeps_an_active_mesh(self):
        """2026-11-30: without a saved 'default' START_PRINT cleared an active mesh and printed flat silently"""
        for name in ('START_PRINT', 'G31'):
            self.assertEqual(self.render(name), ['_UNBOUND_PRINT_MESH'])
        def mesh(active, profiles):
            return self.render('_UNBOUND_PRINT_MESH', bed_mesh={'profile_name': active, 'profiles': profiles})
        out = mesh('adaptive', {})
        self.assertEqual(len(out), 1)
        self.assertIn("'adaptive' is active", out[0])
        self.assertFalse(any(ln.startswith('BED_MESH_CLEAR') for ln in out))
        self.assertEqual(mesh('', {'default': {}}), ['BED_MESH_PROFILE LOAD=default'])
        out = mesh('', {})
        self.assertTrue(out[0].startswith('RESPOND TYPE=error') and 'without mesh correction' in out[0])

    def test_heat_soak_can_be_switched_off_for_good(self):
        """2026-11-30: an owner may not want the soak; the setting lives in save_variables. Off by default since
        2026-12-02: nothing saved, no wait; switched on without MINUTES, on_minutes"""
        base = {'seconds': 0, 'on_minutes': 6, 'held': 0, 'target': 80.0}
        def soak(saved):
            return self.render('_UNBOUND_BED_SOAK', {'TARGET': '80'},
                               **{'gcode_macro _UNBOUND_BED_SOAK': base, 'unbound_soak': {'waited': 0.0},
                                  'save_variables': {'variables': saved}})
        self.assertFalse(any(ln.startswith(('_UNBOUND_SOAK_WAIT', 'G4', 'RESPOND')) for ln in soak({})))
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=360 TARGET=80.0', soak({'unbound_heat_soak_s': 360}))
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=180 TARGET=80.0', soak({'unbound_heat_soak_s': 180}))
        out = soak({'unbound_heat_soak_s': 0})
        self.assertFalse(any(ln.startswith(('_UNBOUND_SOAK_WAIT', 'G4', 'RESPOND')) for ln in out))
        def switch(params, saved=None):
            return self.render('UNBOUND_HEAT_SOAK', params, **{'gcode_macro _UNBOUND_BED_SOAK': base,
                                                               'save_variables': {'variables': saved or {}}})
        self.assertIn('SAVE_VARIABLE VARIABLE=unbound_heat_soak_s VALUE=0', switch({'ENABLE': '0'}))
        self.assertIn('SAVE_VARIABLE VARIABLE=unbound_heat_soak_s VALUE=360', switch({'ENABLE': '1'}))
        self.assertIn('SAVE_VARIABLE VARIABLE=unbound_heat_soak_s VALUE=240', switch({'ENABLE': '1', 'MINUTES': '4'}))
        for bad in ('0', '11'):
            with self.assertRaises(Refused):
                switch({'ENABLE': '1', 'MINUTES': bad})
        self.assertTrue(any('Heat soak: off' in ln for ln in switch({}, {'unbound_heat_soak_s': 0})))
        self.assertTrue(any('Heat soak: off' in ln for ln in switch({})))                  # the default
        self.assertTrue(any('Heat soak: 6 min' in ln for ln in switch({}, {'unbound_heat_soak_s': 360})))

    def test_heat_soak_switch_in_mainsail(self):
        """2026-12-03: [output_pin heat_soak] (a pin of unbound_soak) is the switch in Mainsail, like the chamber
        light; it follows the saved setting and passes on only a real change"""
        sec = sections(MACROS)
        self.assertIn('pin: unbound_soak:switch', sec['output_pin heat_soak'])
        names = list(sec)
        self.assertLess(names.index('unbound_soak'), names.index('output_pin heat_soak'))   # the chip comes first
        base = {'seconds': 0, 'on_minutes': 6, 'held': 0, 'target': 0.0}
        pin = {'output_pin heat_soak': {'value': 0.0}}
        def switch(params, saved=None, **extra):
            return self.render('UNBOUND_HEAT_SOAK', params, **dict({'gcode_macro _UNBOUND_BED_SOAK': base,
                                                                   'save_variables': {'variables': saved or {}}},
                                                                  **extra))
        self.assertEqual(switch({'ENABLE': '1'}, **pin)[-1], 'SET_PIN PIN=heat_soak VALUE=1')
        self.assertEqual(switch({'ENABLE': '0'}, **pin)[-1], 'SET_PIN PIN=heat_soak VALUE=0')
        self.assertFalse(any(ln.startswith('SET_PIN') for ln in switch({'ENABLE': '1'})))   # no switch configured
        def flipped(value, saved):
            return self.render('_UNBOUND_HEAT_SOAK_SWITCH', {'VALUE': value},
                               **{'gcode_macro _UNBOUND_BED_SOAK': base, 'save_variables': {'variables': saved}})
        self.assertEqual(flipped('1', {}), ['UNBOUND_HEAT_SOAK ENABLE=1'])
        self.assertEqual(flipped('1', {'unbound_heat_soak_s': 0}), ['UNBOUND_HEAT_SOAK ENABLE=1'])
        self.assertEqual(flipped('1', {'unbound_heat_soak_s': 240}), [])          # 4 minutes stay 4 minutes
        self.assertEqual(flipped('0', {'unbound_heat_soak_s': 240}), ['UNBOUND_HEAT_SOAK ENABLE=0'])
        self.assertEqual(flipped('0', {}), [])
        def sync(saved, value):
            return self.render_section('delayed_gcode _UNBOUND_HEAT_SOAK_SYNC',
                                       **{'gcode_macro _UNBOUND_BED_SOAK': base,
                                          'save_variables': {'variables': saved},
                                          'output_pin heat_soak': {'value': value}})
        self.assertEqual(sync({'unbound_heat_soak_s': 360}, 0.0), ['SET_PIN PIN=heat_soak VALUE=1'])
        self.assertEqual(sync({'unbound_heat_soak_s': 360}, 1.0), [])
        self.assertEqual(sync({}, 0.0), [])
        self.assertEqual(sync({'unbound_heat_soak_s': 0}, 1.0), ['SET_PIN PIN=heat_soak VALUE=0'])

    def test_probe_up_waits_after_switching_on(self):
        """2026-11-30: the load cell zeroes when switched on; the mesh used to move right after it"""
        out = self.render('probe_up', **{'gcode_macro probe_up': {'settle_ms': 200}})
        self.assertEqual(out, ['G4 P500', 'SET_PIN PIN=probe_pin VALUE=1', 'G4 P200'])
        out = self.render('probe_up', **{'gcode_macro probe_up': {'settle_ms': 0}})
        self.assertEqual(out, ['G4 P500', 'SET_PIN PIN=probe_pin VALUE=1'])
        self.assertIn('variable_settle_ms: 200', sections(MACROS)['gcode_macro probe_up'])

    def test_bed_soak_uses_the_wait_that_gives_way_to_cancel(self):
        """2026-11-30: as a G4 the soak held the G-code lock and a cancel waited up to six minutes; with
        [unbound_soak] loaded it is _UNBOUND_SOAK_WAIT, and only what that wait counted is booked"""
        self.assertIn('unbound_soak', sections(MACROS))
        v = {'seconds': 360, 'held': 240, 'target': 80.0}
        out = self.render('_UNBOUND_BED_SOAK', {'TARGET': '80'},
                          **{'gcode_macro _UNBOUND_BED_SOAK': v, 'unbound_soak': {'waited': 0.0}})
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=120 TARGET=80.0', out)
        self.assertIn('_UNBOUND_BED_SOAK_DONE TARGET=80.0 HAVE=240', out)
        self.assertFalse(any(ln.startswith(('G4', 'SET_GCODE_VARIABLE')) for ln in out))
        # nothing left to wait: no wait at all, and the module changes nothing
        out = self.render('_UNBOUND_BED_SOAK', {'TARGET': '80'},
                          **{'gcode_macro _UNBOUND_BED_SOAK': dict(v, held=900), 'unbound_soak': {'waited': 0.0}})
        self.assertFalse(any(ln.startswith(('_UNBOUND_SOAK_WAIT', 'G4')) for ln in out))

    def test_bed_soak_books_only_what_was_waited(self):
        def done(have, waited):
            return self.render('_UNBOUND_BED_SOAK_DONE', {'TARGET': '80', 'HAVE': str(have)},
                               **{'gcode_macro _UNBOUND_BED_SOAK': {'seconds': 360, 'held': have, 'target': 80.0},
                                  'unbound_soak': {'waited': waited}})
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=360', done(0, 360.0))
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=95', done(0, 95.4))   # cut short
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=360', done(240, 120.0))
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=target VALUE=80.0', done(0, 0.0))

    def test_bed_soak_takes_the_time_held_from_the_module(self):
        """2026-12-01: the start loads and purges before the mesh; a change holds the G-code lock for minutes and
        the macro tick could not count that time -- the module's reactor timer does (held / held_target)"""
        v = {'seconds': 360, 'held': 0, 'target': 0.0}
        def soak(held, held_target, macro_held=0):
            return self.render('_UNBOUND_BED_SOAK', {'TARGET': '80'},
                               **{'gcode_macro _UNBOUND_BED_SOAK': dict(v, held=macro_held, target=80.0),
                                  'unbound_soak': {'waited': 0.0, 'held': held, 'held_target': held_target}})
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=60 TARGET=80.0', soak(300, 80.0))
        self.assertFalse(any(ln.startswith('_UNBOUND_SOAK_WAIT') for ln in soak(400, 80.0)))   # nothing left
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=360 TARGET=80.0', soak(300, 100.0))   # held another target
        self.assertIn('_UNBOUND_SOAK_WAIT SECONDS=360 TARGET=80.0', soak(0, 0.0, macro_held=900))   # module wins
        self.assertTrue(any('settle before measuring' in ln for ln in soak(300, 80.0)))

    def test_no_hot_nozzle_clean_before_the_mesh(self):
        """2026-12-01: wiping the nozzle hot and cooling it to 140 C left a film that made the first touches read up
        to 0.25 mm high -- dropped; the start keeps the wipe at 140 C inside G28"""
        self.assertNotIn('gcode_macro UNBOUND_NOZZLE_CLEAN', sections(MACROS))

    def tick(self, temp, target, held=0, was=80.0):
        v = {'seconds': 600, 'held': held, 'target': was}
        return self.render_section('delayed_gcode _UNBOUND_BED_SOAK_TICK',
                                   **{'gcode_macro _UNBOUND_BED_SOAK': v,
                                      'heater_bed': {'temperature': temp, 'target': target}})

    def test_bed_soak_tick_counts_the_time_at_temperature(self):
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=330', self.tick(79.2, 80.0, 300))
        out = self.tick(99.4, 100.0, 300)                           # a new target reached: counted from now
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=target VALUE=100.0', out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=0', out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=0', self.tick(60.0, 80.0, 300))
        self.assertIn('SET_GCODE_VARIABLE MACRO=_UNBOUND_BED_SOAK VARIABLE=held VALUE=0', self.tick(25.0, 0.0, 300))
        for out in (self.tick(79.2, 80.0), self.tick(25.0, 0.0)):
            self.assertEqual(out[-1], 'UPDATE_DELAYED_GCODE ID=_UNBOUND_BED_SOAK_TICK DURATION=30')

    def render_section(self, section, params=None, **printer):
        text = self.env.from_string(self.m[section]).render(params=params or {}, printer=printer,
                                                            action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]

    def test_cancel_keeps_the_cancelled_state(self):
        out = self.render('CANCEL_PRINT')
        self.assertNotIn('SDCARD_RESET_FILE', out)
        self.assertEqual(out, ['TURN_OFF_HEATERS', 'BASE_CANCEL_PRINT', 'PRINT_END TOP=0.0'])

    def test_cancel_does_not_depend_on_the_park(self):
        """2026-11-30: a refused park move stopped the macro before the heaters went off and the print was
        cancelled; now both come first, and the height of the print goes to PRINT_END from before the cancel"""
        out = self.render('CANCEL_PRINT', arco_ams={'print_max_z': 80.0})
        self.assertEqual(out, ['TURN_OFF_HEATERS', 'BASE_CANCEL_PRINT', 'PRINT_END TOP=80.0'])
        # after the cancel arco_ams reports 0 again; PRINT_END still lifts above the 80 mm part
        out = self.print_end_p({'TOP': '80.0'}, gcode_move={'position': {'z': 20.0}}, arco_ams={'print_max_z': 0.0})
        self.assertEqual(out[1], '_UNBOUND_LIFT DZ=75.0')                 # after _UNBOUND_END_OFF

    def print_end_p(self, params, **extra):
        printer = {'gcode_macro GLOBAL_PARAM': GLOBAL, 'toolhead': {'homed_axes': 'xyz'},
                   'gcode_move': {'position': {'z': 10.0}}}
        printer.update(extra)
        return self.render('PRINT_END', params, **printer)

    def print_end(self, **extra):
        printer = {'gcode_macro GLOBAL_PARAM': GLOBAL, 'toolhead': {'homed_axes': 'xyz'},
                   'gcode_move': {'position': {'z': 10.0}}}
        printer.update(extra)
        return self.render('PRINT_END', **printer)

    def end_off(self, **extra):
        """what PRINT_END switches off first (2026-12-14: moved into _UNBOUND_END_OFF, ahead of the moves)"""
        self.assertEqual(self.print_end(**extra)[0], '_UNBOUND_END_OFF')
        return self.render('_UNBOUND_END_OFF', **extra)

    def test_print_end_lifts_above_the_highest_part(self):
        """2026-11-27: the end of a print (and a cancel, which runs PRINT_END) lifted 15 mm from the nozzle and
        travelled; printing object by object the way to the waiting point may lead across a higher finished object"""
        # out[0] is _UNBOUND_END_OFF (heaters and fans off before any move, 2026-12-14)
        self.assertEqual(self.print_end()[1:3], ['_UNBOUND_LIFT DZ=15.0', '_UNBOUND_TO_WAIT F=3000'])  # no arco_ams
        out = self.print_end(gcode_move={'position': {'z': 20.0}}, arco_ams={'print_max_z': 80.0})
        self.assertEqual(out[1:3], ['_UNBOUND_LIFT DZ=75.0', '_UNBOUND_TO_WAIT F=3000'])        # to 95: 80 + 15
        out = self.print_end(gcode_move={'position': {'z': 42.4}}, arco_ams={'print_max_z': 42.4})
        self.assertEqual(out[1], '_UNBOUND_LIFT DZ=15.0')                                         # layer by layer
        out = self.print_end(gcode_move={'position': {'z': 90.0}}, arco_ams={'print_max_z': 80.0})
        self.assertEqual(out[1], '_UNBOUND_LIFT DZ=15.0')                                         # above it already
        self.assertEqual(self.print_end(arco_ams={})[1], '_UNBOUND_LIFT DZ=15.0')                 # no height yet
        out = self.print_end(toolhead={'homed_axes': 'z'}, gcode_move={'position': {'z': 20.0}},
                             arco_ams={'print_max_z': 80.0})
        self.assertEqual(out[1], '_UNBOUND_LIFT DZ=75.0')                                         # lifts, no XY move
        self.assertFalse(any(ln.startswith('G1 X') for ln in out))

    def test_print_end_restores_the_configured_limits(self):
        """2026-11-29: Orca left its first layer's 500 mm/s^2 behind, and the next home and wipe crawled"""
        cfg = {'settings': {'printer': {'max_velocity': 1000.0, 'max_accel': 40000.0,
                                        'square_corner_velocity': 9.0, 'minimum_cruise_ratio': 0.5}}}
        out = self.end_off(configfile=cfg)
        line = 'SET_VELOCITY_LIMIT VELOCITY=1000.0 ACCEL=40000.0 SQUARE_CORNER_VELOCITY=9.0 MINIMUM_CRUISE_RATIO=0.5'
        self.assertIn(line, out)
        self.assertFalse(any(ln.startswith('SET_VELOCITY_LIMIT') for ln in self.end_off()))     # no config: nothing

    def test_print_end_clears_the_m600_flags(self):
        out = self.end_off(**{'gcode_macro M600': {'filament_change': 1, 'stage': 1}})
        self.assertIn('SET_GCODE_VARIABLE MACRO=M600 VARIABLE=filament_change VALUE=0', out)
        self.assertIn('SET_GCODE_VARIABLE MACRO=M600 VARIABLE=stage VALUE=0', out)
        self.assertIn('M107', out)
        for extra in ({}, {'gcode_macro M600': {}}, {'gcode_macro M600': {'filament_change': 0}}):
            out = self.end_off(**extra)                                 # no M600, or one without the flags
            self.assertFalse(any('MACRO=M600' in ln for ln in out), extra)
            self.assertIn('M84', self.print_end(**extra))

    def test_m107_switches_off_through_m106(self):
        self.assertEqual(self.render('M107'), ['M106 P0 S0'])
        self.assertEqual(self.render('M107', {'P': '2'}), ['M106 P2 S0'])
        self.assertEqual(self.render('M107', {'P': '3'}), ['M106 P3 S0'])

    def idle(self, paused, target, **printer):
        printer.setdefault('arco_ams', {'resume_reheat': True})
        return self.render('_UNBOUND_IDLE_TIMEOUT', pause_resume={'is_paused': paused},
                           extruder={'target': target}, **{k: v for k, v in printer.items() if v is not None})

    def test_idle_timeout_in_a_pause_keeps_the_nozzle_where_nothing_heats_it_back(self):
        """Klipper's RESUME does not heat; arco_ams does it in front of it. Without the module (no [arco_ams] in an
        older printer.cfg) or without its hook, a nozzle switched off would make RESUME extrude cold"""
        for ams in (None, {}, {'resume_reheat': False}):
            out = self.idle(True, 215., arco_ams=ams)
            self.assertEqual(len(out), 1, out)
            self.assertIn('heaters and motors stay on', out[0])
            self.assertFalse(any('M104' in ln or '_UNBOUND_PAUSE_NOZZLE' in ln for ln in out), out)
        out = self.idle(False, 215., arco_ams=None)                    # no pause: off, with or without the module
        self.assertIn('TURN_OFF_HEATERS', out)

    def test_idle_timeout_in_a_pause_switches_only_the_nozzle_off(self):
        out = self.idle(True, 215.)
        keep = 'SET_GCODE_VARIABLE MACRO=_UNBOUND_PAUSE_NOZZLE VARIABLE=target VALUE=215.0'
        self.assertIn(keep, out)
        self.assertIn('M104 S0', out)
        self.assertLess(out.index(keep), out.index('M104 S0'))         # kept before it goes off
        self.assertNotIn('TURN_OFF_HEATERS', out)                       # the bed holds the part
        self.assertNotIn('M84', out)                                    # the motors hold the position
        self.assertFalse(any(ln.startswith(('M140', 'M190', 'M106', 'M107')) for ln in out), out)
        msg = [ln for ln in out if ln.startswith('RESPOND')]
        self.assertEqual(len(msg), 1)
        # no ';' in the line: Klipper cuts a G-code line there (a comment), the message would end early
        self.assertIn('nozzle off, bed and motors stay on - RESUME heats it again', msg[0])
        out = self.idle(False, 215.)                                    # no pause: everything off, as before
        self.assertIn('TURN_OFF_HEATERS', out)
        self.assertIn('M84', out)
        self.assertFalse(any('_UNBOUND_PAUSE_NOZZLE' in ln for ln in out), out)

    def test_idle_timeout_in_a_pause_keeps_what_was_kept_when_the_nozzle_is_off(self):
        out = self.idle(True, 0.)                    # a second timeout, or a load by hand that set it back to 0
        self.assertFalse(any('_UNBOUND_PAUSE_NOZZLE' in ln for ln in out), out)
        self.assertNotIn('M104 S0', out)
        self.assertNotIn('TURN_OFF_HEATERS', out)
        self.assertNotIn('M84', out)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith('RESPOND'))
        self.assertIn('the nozzle is off already', out[0])             # says what is true, not "heaters stay on"

    def test_the_change_remembers_the_target_not_the_reading(self):
        keep = 'SET_GCODE_VARIABLE MACRO=GLOBAL_PARAM VARIABLE=g_extruder_temperature VALUE=%s'
        out = self.render('_UNBOUND_REMEMBER_TEMP', extruder={'target': 230.0, 'temperature': 216.4})
        self.assertEqual(out, [keep % '230.0'])
        out = self.render('_UNBOUND_REMEMBER_TEMP', extruder={'target': 0.0, 'temperature': 208.9})
        self.assertEqual(out, [keep % '208.9'])

    def test_pause_nozzle_macro_starts_empty(self):
        opts = sections(MACROS)['gcode_macro _UNBOUND_PAUSE_NOZZLE']
        self.assertIn('variable_target: 0', [ln.split('#')[0].strip() for ln in opts])

    def test_print_end_forgets_the_kept_nozzle_target(self):
        reset = 'SET_GCODE_VARIABLE MACRO=_UNBOUND_PAUSE_NOZZLE VARIABLE=target VALUE=0'
        self.assertIn(reset, self.end_off())
        self.assertTrue(any(ln.startswith('PRINT_END') for ln in self.render('CANCEL_PRINT')))   # a cancel too

    def test_m600_fallback_pauses(self):
        """the filament feature of AddOn.cfg switched off: M600 still exists and pauses (no Unknown command)"""
        self.assertEqual(self.render('M600')[-1], 'PAUSE')
        opts = sections(MACROS)['gcode_macro M600']
        # it merges with AddOn.cfg's M600 when that one is there: nothing of its own may leak into it
        self.assertFalse(any(ln.startswith(('rename_existing', 'variable_')) for ln in opts))

    def test_not_in_print_guard(self):
        for state in ('printing', 'paused'):
            with self.assertRaises(Refused) as e:
                self.render('_UNBOUND_NOT_IN_PRINT', {'NAME': 'PID_BED'}, print_stats={'state': state})
            self.assertIn('PID_BED', str(e.exception))
        for state in ('standby', 'complete', 'cancelled', 'error'):
            self.assertEqual(self.render('_UNBOUND_NOT_IN_PRINT', {'NAME': 'X'}, print_stats={'state': state}), [])


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class AddOnGuards(unittest.TestCase):
    """the AddOn.cfg template's calibration macros"""

    GUARDED = ('PID_BED', 'PID_NOZZLE', 'BELT_WARMUP', 'BELT_TENSION', 'SCREWS_TILT_CALCULATE')

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = gcode(ADDON)

    def render(self, section, params=None, **printer):
        text = self.env.from_string(self.m[section]).render(params=params or {}, printer=printer,
                                                            action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]

    def test_calibration_macros_refuse_during_a_print(self):
        for name in self.GUARDED:
            body = [ln.split(';')[0].strip() for ln in self.m['gcode_macro ' + name].splitlines()]
            cmds = [ln for ln in body if ln and not ln.startswith(('#', '{%'))]
            self.assertEqual(cmds[0], '_UNBOUND_NOT_IN_PRINT NAME=%s' % name, name)
        self.assertIn('gcode_macro _UNBOUND_NOT_IN_PRINT', gcode(MACROS))

    def test_clean_idlers_stops_when_a_print_starts(self):
        s = {'running': 1, 'dwell': 3, 'dwell_turn': 1, 'y0': 50.0, 'y1': 110.0, 'speed': 45, 'pass': 2,
             'max_passes': 75}
        for state in ('printing', 'paused'):
            out = self.render('delayed_gcode _clean_idlers_step', print_stats={'state': state},
                              **{'gcode_macro CLEAN_IDLERS': s})
            self.assertEqual(out, ['CLEAN_IDLERS_STOP'])
        out = self.render('delayed_gcode _clean_idlers_step', print_stats={'state': 'standby'},
                          **{'gcode_macro CLEAN_IDLERS': s})
        self.assertIn('G1 Y110.0 F2700', out)
        self.assertEqual(out[-1], 'UPDATE_DELAYED_GCODE ID=_clean_idlers_step DURATION=1')
        idle = self.render('delayed_gcode _clean_idlers_step', print_stats={'state': 'printing'},
                           **{'gcode_macro CLEAN_IDLERS': dict(s, running=0)})
        self.assertEqual(idle, [])

    def test_resume_runs_the_m600_stages_only_in_a_pause(self):
        m600 = {'filament_change': 1, 'stage': 0, 'load_length': 50, 'load_speed': 300, 'antiooze': 2.0,
                'antiooze_speed': 600}
        out = self.render('gcode_macro RESUME', pause_resume={'is_paused': True}, **{'gcode_macro M600': m600})
        self.assertIn('_UNBOUND_REHEAT', out)
        self.assertNotIn('BASE_RESUMEPRINT', out)
        out = self.render('gcode_macro RESUME', pause_resume={'is_paused': True},
                          **{'gcode_macro M600': dict(m600, stage=1)})
        self.assertEqual(out[-1], 'BASE_RESUMEPRINT')
        self.assertIn('_UNBOUND_WIPE', out)
        for stage in (0, 1):                                  # a stale flag, no pause: nothing heats or pushes
            out = self.render('gcode_macro RESUME', pause_resume={'is_paused': False},
                              **{'gcode_macro M600': dict(m600, stage=stage)})
            self.assertEqual(out, ['_ARCO_MANUAL_MULTI_CLOSE', 'BASE_RESUMEPRINT'])   # 2026-12-14: closes the start question

    def test_feat_blocks_stay_closed(self):
        with open(ADDON, encoding='utf-8') as f:
            marks = [ln.split(' ')[0].strip() for ln in f if ln.startswith(('#@FEAT', '#@ENDFEAT'))]
        self.assertEqual(marks, ['#@FEAT', '#@ENDFEAT'] * (len(marks) // 2))


class OtherFiles(unittest.TestCase):
    """lines in files the macros above depend on (read only)"""

    def test_homing_clears_z_without_marking_it(self):
        with open(HOMING, encoding='utf-8') as f:
            lines = [ln.split('#')[0].strip() for ln in f]
        self.assertIn('SET_KINEMATIC_POSITION SET_HOMED=Y CLEAR_HOMED=Z', lines)
        for ln in lines:
            if ln.startswith('SET_KINEMATIC_POSITION') and 'CLEAR_HOMED=Z' in ln:
                self.assertIn('SET_HOMED=', ln)

    def option(self, sec, name):
        for ln in sections(PRINTER)[sec]:
            if ln.startswith(name + ':'):
                return ln.split(':', 1)[1].split('#')[0].strip()
        raise KeyError((sec, name))

    def test_printer_template_values(self):
        self.assertEqual(self.option('idle_timeout', 'timeout'), '3600')
        self.assertTrue(any(ln.strip() == '_UNBOUND_IDLE_TIMEOUT' for ln in sections(PRINTER)['idle_timeout']))
        self.assertEqual(self.option('extruder', 'min_temp'), '-20')
        self.assertEqual(self.option('heater_bed', 'min_temp'), '-20')
        self.assertEqual(self.option('verify_heater extruder', 'check_gain_time'), '20')
        self.assertEqual(self.option('verify_heater extruder', 'heating_gain'), '2')


class DisplayTextMacros(unittest.TestCase):
    """UNBOUND_SCREEN_TEXTS and its two helpers were in a file nothing included"""

    def test_the_kit_macro_file_includes_them(self):
        self.assertIn('include arcoscreen-texts.cfg', sections(MACROS))
        texts = os.path.join(CONFIG, 'arcoscreen-texts.cfg')
        self.assertTrue(os.path.isfile(texts))            # a relative include: beside unbound_macro.cfg
        for name in ('UNBOUND_SCREEN_TEXTS', 'UNBOUND_SCREEN_TEXTS_EXPORT', 'UNBOUND_SCREEN_TEXTS_RELOAD'):
            self.assertIn('gcode_macro ' + name, sections(texts))

    def test_the_theme_painter_macro(self):
        self.assertIn('include arcoscreen-theme-painter.cfg', sections(MACROS))
        self.assertIn('gcode_macro UNBOUND_THEME_PAINTER', sections(os.path.join(CONFIG, 'arcoscreen-theme-painter.cfg')))

    @unittest.skipIf(jinja2 is None, 'jinja2 missing')
    def test_theme_painter_says_what_the_browser_and_the_display_listen_to(self):
        body = gcode(os.path.join(CONFIG, 'arcoscreen-theme-painter.cfg'))['gcode_macro UNBOUND_THEME_PAINTER']
        t = jinja2.Environment('{%', '%}', '{', '}').from_string(body)

        def said(**params):
            return [line.strip() for line in t.render(params=params).splitlines() if line.strip()]
        self.assertEqual(said()[0], 'RESPOND PREFIX="arcoscreen-theme" MSG="open"')
        self.assertEqual(said(THEME='Flexit')[0], 'RESPOND PREFIX="arcoscreen-theme" MSG="open flexit"')
        self.assertEqual(said(THEME='graphite', SET='Plain'), ['RESPOND PREFIX="arcoscreen-theme" MSG="graphite plain"'])
        self.assertEqual(said(THEME='unbound', SHOW='1'), ['RESPOND PREFIX="arcoscreen-theme" MSG="unbound show"'])
        self.assertEqual(len(said(THEME='unbound', SET='grey', SHOW='1')), 2)
        for wrong in ({'THEME': 'pink'}, {'SET': 'blue'}, {'THEME': 'unbound', 'SET': 'steel'}, {'SHOW': '1'}):
            out = said(**wrong)
            self.assertEqual(len(out), 1)
            self.assertIn('TYPE=error', out[0])


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class HomingInAPause(unittest.TestCase):
    """Z homes with the nozzle at the bed centre: in a paused print that is where the part stands"""

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.body = gcode(HOMING)['homing_override']

    def render(self, params, paused, homed='xyz', **more):
        printer = {'toolhead': {'homed_axes': homed, 'max_accel': 40000}, **more,
                   'gcode_move': {'position': {'z': 10.0}},
                   'configfile': {'settings': {'stepper_z': {'position_max': 300}}},
                   'pause_resume': {'is_paused': paused}}
        text = self.env.from_string(self.body).render(params=params, printer=printer, action_raise_error=refuse)
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]

    def test_z_home_is_refused_while_paused(self):
        for params in ({}, {'Z': ''}, {'X': '', 'Z': ''}):
            with self.assertRaises(Refused) as e:
                self.render(params, paused=True)
            self.assertIn('paused', str(e.exception))

    def test_x_and_y_still_home_while_paused(self):
        out = self.render({'X': '', 'Y': ''}, paused=True)
        self.assertIn('G28 Y0', out)
        self.assertIn('G28 X0', out)
        self.assertNotIn('G28 Z0', out)

    def test_outside_a_pause_nothing_changes(self):
        out = self.render({}, paused=False)
        self.assertIn('G28 Z0', out)
        self.assertLess(out.index('probe_up'), out.index('G28 Z0'))     # the probe is armed before the Z home

    def test_gentle_until_the_end_then_the_value_from_before(self):
        """at most 10000 mm/s^2: a fresh install has no input shaper yet (2026-12-26)"""
        out = self.render({}, paused=False)
        accel = [ln for ln in out if ln.startswith('SET_VELOCITY_LIMIT')]
        self.assertEqual(accel, ['SET_VELOCITY_LIMIT ACCEL=10000', 'SET_VELOCITY_LIMIT ACCEL=40000'])
        self.assertLess(out.index(accel[0]), out.index('G28 Y0'))
        self.assertGreater(out.index(accel[1]), out.index('G28 Z0'))

    def test_only_the_homing_of_a_calibration_asks_for_the_hot_clean(self):
        """2026-12-25: G28 CLEAN=1, read by Klipper as {'CLEAN': '=1'}, homes everything and passes CALIB=1 on"""
        wipe = {'gcode_macro _UNBOUND_HOME_WIPE': {}}
        out = self.render({'CLEAN': '=1'}, paused=False, **wipe)
        self.assertIn('G28 Z0', out)
        self.assertLess(out.index('_UNBOUND_HOME_WIPE CALIB=1'), out.index('G28 Z0'))
        self.assertIn('_UNBOUND_HOME_WIPE CALIB=0', self.render({}, paused=False, **wipe))
        self.assertIn('_UNBOUND_HOME_WIPE CALIB=0', self.render({'Z': ''}, paused=False, **wipe))
        with self.assertRaises(Refused):
            self.render({'CLEAN': '=1'}, paused=True, **wipe)
        body = gcode(HOMING)['gcode_macro _UNBOUND_HOME_CALIB']
        for printer, home in (({'unbound_switches': {'clean_before_mesh': 1}}, 'G28 CLEAN=1'),
                              ({'unbound_switches': {'clean_before_mesh': 0}}, 'UNBOUND_HOME_IF_NEEDED'),
                              ({}, 'UNBOUND_HOME_IF_NEEDED')):
            self.assertEqual(self.env.from_string(body).render(params={}, printer=printer).strip(), home)

    def test_y_alone_does_not_mark_x_homed(self):
        out = self.render({'Y': ''}, paused=False, homed='')
        self.assertIn('SET_KINEMATIC_POSITION SET_HOMED=Y CLEAR_HOMED=Z', out)
        self.assertNotIn('SET_KINEMATIC_POSITION CLEAR_HOMED=Z', out)

    def test_the_stand_in_z_home_is_guarded(self):
        """2026-11-30: a homing that failed after the stand-in Z=0 left Z "homed" there"""
        arm = ['SET_GCODE_VARIABLE MACRO=_UNBOUND_HOME_GUARD_CHECK VARIABLE=provisional VALUE=1',
               'UPDATE_DELAYED_GCODE ID=_UNBOUND_HOME_GUARD DURATION=1']
        done = 'SET_GCODE_VARIABLE MACRO=_UNBOUND_HOME_GUARD_CHECK VARIABLE=provisional VALUE=0'
        out = self.render({}, paused=False, homed='')
        i = out.index('SET_KINEMATIC_POSITION Z=0 SET_HOMED=Z')
        self.assertEqual(out[i + 1:i + 3], arm)
        self.assertEqual(out[out.index('G28 Z0') + 1], done)                # cleared right after the real Z home
        out = self.render({'Y': ''}, paused=False, homed='')
        self.assertLess(out.index('SET_KINEMATIC_POSITION SET_HOMED=Y CLEAR_HOMED=Z'), out.index(done))
        out = self.render({}, paused=False, homed='xyz')                    # Z known: no stand-in, no guard
        self.assertFalse(any(ln in arm for ln in out))

    def test_the_guard_takes_the_stand_in_back(self):
        body = gcode(HOMING)['gcode_macro _UNBOUND_HOME_GUARD_CHECK']
        def check(flag, homed):
            text = self.env.from_string(body).render(params={}, printer={
                'gcode_macro _UNBOUND_HOME_GUARD_CHECK': {'provisional': flag}, 'toolhead': {'homed_axes': homed}})
            return [ln.strip() for ln in text.splitlines() if ln.strip()]
        out = check(1, 'xyz')
        self.assertIn('SET_KINEMATIC_POSITION SET_HOMED=xy CLEAR_HOMED=Z', out)
        self.assertIn('probe_off', out)
        self.assertIn('SET_KINEMATIC_POSITION SET_HOMED=none CLEAR_HOMED=Z', check(1, 'z'))
        self.assertEqual(check(0, 'xyz'), [])                               # the homing finished: nothing


def first_command(body):
    """the first G-code line of a macro body (comments and Jinja statements skipped)"""
    lines = [ln.split(';')[0].strip() for ln in body.splitlines()]
    return next(ln for ln in lines if ln and not ln.startswith(('#', '{%')))


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class CalibrationGuards(unittest.TestCase):
    """input shaper never in a print; Z tilt and G30 not in a pause (a start G-code may call them while printing)"""

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.kit = gcode(MACROS)
        self.addon = gcode(ADDON)

    def render(self, body, params=None, **printer):
        text = self.env.from_string(body).render(params=params or {}, printer=printer, action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]

    def test_save_config_switches_the_heaters_off_first(self):
        """2026-12-08: SAVE_CONFIG with the bed at 80 C left the MCU shut down after the host restart"""
        sec = sections(MACROS)['gcode_macro SAVE_CONFIG']
        self.assertIn('rename_existing: _UNBOUND_SAVE_CONFIG', sec)
        self.assertEqual(self.render(self.kit['gcode_macro SAVE_CONFIG']),
                         ['TURN_OFF_HEATERS', 'G4 P1000', 'M400', '_UNBOUND_SAVE_CONFIG'])

    def test_shaper_refuses_in_a_print(self):
        self.assertEqual(first_command(self.kit['gcode_macro SHAPER_CALIBRATE']),
                         '_UNBOUND_NOT_IN_PRINT NAME=SHAPER_CALIBRATE')
        self.assertEqual(first_command(self.addon['gcode_macro CALIBRATE_SHAPER_NEW']),
                         '_UNBOUND_NOT_IN_PRINT NAME=CALIBRATE_SHAPER_NEW')

    def test_tilt_and_g30_refuse_only_when_paused(self):
        for name in ('Z_TILT_ADJUST', 'Z_TILT_LEVEL', 'G30'):
            body = self.addon['gcode_macro ' + name]
            self.assertEqual(first_command(body), '_UNBOUND_NOT_WHEN_PAUSED NAME=%s' % name, name)
            self.assertNotIn('_UNBOUND_NOT_IN_PRINT', body, name)       # a start G-code calls it while printing

    def test_not_when_paused_helper(self):
        body = self.kit['gcode_macro _UNBOUND_NOT_WHEN_PAUSED']
        with self.assertRaises(Refused) as e:
            self.render(body, {'NAME': 'Z_TILT_ADJUST'}, pause_resume={'is_paused': True})
        self.assertIn('Z_TILT_ADJUST', str(e.exception))
        self.assertIn('paused', str(e.exception))
        self.assertEqual(self.render(body, {'NAME': 'G30'}, pause_resume={'is_paused': False}), [])
        self.assertEqual(self.render(body, {'NAME': 'G30'}), [])          # no [pause_resume]: nothing to refuse

    def test_g30_still_measures_in_a_running_print(self):
        out = self.render(self.addon['gcode_macro G30'], print_stats={'state': 'printing'},
                          bed_mesh={'profiles': {'default': {}}})
        self.assertEqual(out[0], '_UNBOUND_NOT_WHEN_PAUSED NAME=G30')
        self.assertIn('BED_MESH_CALIBRATE PROFILE=default', out)


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class CleanIdlersLimit(unittest.TestCase):
    """CLEAN_IDLERS stops by itself after max_passes and restores the acceleration the way Stop does"""

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = gcode(ADDON)
        opts = sections(ADDON)['gcode_macro CLEAN_IDLERS']
        self.var = {ln.split(':', 1)[0][len('variable_'):]: ln.split(':', 1)[1].strip()
                    for ln in opts if ln.startswith('variable_')}

    def step(self, **s):
        state = {'running': 1, 'dwell': 3, 'dwell_turn': 1, 'y0': 50.0, 'y1': 110.0, 'speed': 45, 'pass': 0,
                 'max_passes': int(self.var['max_passes'])}
        state.update(s)
        text = self.env.from_string(self.m['delayed_gcode _clean_idlers_step']).render(
            params={}, printer={'print_stats': {'state': 'standby'}, 'gcode_macro CLEAN_IDLERS': state},
            action_raise_error=refuse)
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]

    def test_limit_is_about_ten_minutes(self):
        n = int(self.var['max_passes'])
        v = {k: float(self.var[k]) for k in ('dwell', 'dwell_turn', 'speed')}
        travel = 1.5 * 20 * 2                                             # the defaults: 1.5 turns of a 20T GT2
        per_pass = v['dwell'] + v['dwell_turn'] + 2 * travel / v['speed'] + 1   # + the 1 s re-arm
        self.assertGreater(n, 0)
        self.assertLessEqual(n * per_pass, 10 * 60)
        self.assertGreater(n * per_pass, 5 * 60)

    def test_stops_at_the_limit(self):
        n = int(self.var['max_passes'])
        out = self.step(**{'pass': n})
        self.assertEqual(out[-1], 'CLEAN_IDLERS_STOP')
        self.assertTrue(out[0].startswith('RESPOND') and str(n) in out[0], out)
        self.assertFalse(any(ln.startswith('G1') for ln in out))
        out = self.step(**{'pass': n - 1})                               # the last pass still runs
        self.assertIn('G1 Y110.0 F2700', out)
        self.assertEqual(out[-1], 'UPDATE_DELAYED_GCODE ID=_clean_idlers_step DURATION=1')

    def test_stop_restores_the_acceleration(self):
        out = self.env.from_string(self.m['gcode_macro CLEAN_IDLERS_STOP']).render(
            params={}, printer={'gcode_macro CLEAN_IDLERS': {'pass': 75, 'prev_accel': 20000}})
        self.assertIn('SET_VELOCITY_LIMIT ACCEL=20000', [ln.strip() for ln in out.splitlines()])


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class MotorsOffForgetTheMesh(unittest.TestCase):
    """2026-12-08: after a print the saved mesh stayed active with Z not homed; every X/Y move then carried a small
    Z part from the mesh and Klipper refused it ("Must home axis first") - a force move of X or Y after the print
    did nothing while Z worked. M84 (and M18) now drop the active mesh, except in a pause."""

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.h = gcode(HOMING)

    def render(self, name, **printer):
        text = self.env.from_string(self.h[name]).render(params={}, printer=printer, action_raise_error=refuse)
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]

    def test_motors_off_clears_the_mesh(self):
        self.assertEqual(self.render('gcode_macro M84'), ['M84.1', 'BED_MESH_CLEAR'])
        self.assertEqual(self.render('gcode_macro M84', pause_resume={'is_paused': False}), ['M84.1', 'BED_MESH_CLEAR'])

    def test_in_a_pause_the_mesh_stays(self):
        self.assertEqual(self.render('gcode_macro M84', pause_resume={'is_paused': True}), ['M84.1'])

    def test_m18_goes_through_m84(self):
        self.assertIn('rename_existing: M18.1', sections(HOMING)['gcode_macro M18'])
        self.assertEqual(self.render('gcode_macro M18'), ['M84'])

    def test_print_end_no_longer_loads_the_mesh_before_motors_off(self):
        printer = {'gcode_macro GLOBAL_PARAM': GLOBAL, 'toolhead': {'homed_axes': 'xyz'},
                   'gcode_move': {'position': {'z': 10.0}}}
        text = self.env.from_string(gcode(MACROS)['gcode_macro PRINT_END']).render(params={}, printer=printer,
                                                                       action_raise_error=refuse)
        out = [ln.split(';')[0].strip() for ln in text.splitlines()]
        self.assertIn('M84', out)
        self.assertNotIn('_UNBOUND_LOAD_MESH', out)
        self.assertFalse(any(ln.startswith('BED_MESH_PROFILE LOAD') for ln in out))


if __name__ == '__main__':
    unittest.main()
