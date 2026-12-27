"""Audit 5, the rest of the Klipper configuration, the kit macros and the small extras (2026-12-14).

  K5-2   an unknown command does not stop a print in Klipper: G30 has a fallback that stops the print instead of
         printing without a mesh, and the warnings say what really happens
  K5-3   "AddOn all off" keeps the core sections (they are in unbound_macro.cfg) and the board fan (printer.cfg's
         plain [output_pin board_fan] comes on, and goes off again with AddOn.cfg)
  K5-4   the adaptive Orca profiles keep their part mesh as `adaptive`, not as the full mesh `default`
  K5-5   the stand-in pins of unbound_soak and arco_virtual_pins take an unknown method of a newer Klipper as a no-op
  K5-6..8  printer.cfg template: Klipper's own max_error / hysteresis, max_temp kept at 350 / 140, Z position_min -2
  K5-9   switching the bed off ends the heat soak
  K5-10  the board fan block is (un)commented cleanly, and added when it is missing
  K5-11  the macro groups: a failed read changes nothing; an owner's own macro is not hidden
  K5-12  a real [filament_switch_sensor AMS] wins over the presence indicator, wherever it stands
  K5-13  small tests for the extras that had none (presence sensor, virtual pins, MCU timing, sensorless template)
  K5-14  Beacon mode: M84 / M18 forget the mesh too
  K5-15  Katapult keeps double-reset entry (decided 2026-12-14)
  K5-16  Z_ENDSTOP_CALIBRATE is refused where Z homes on the probe's pin
  M5-4   the Z offset test stops between its steps on a CANCEL_PRINT / PAUSE, and its SOAK wait gives way
  M5-5   SWITCH_THEME says nothing before its script ran
  B5     M106 passes over a fan section the printer does not have; the idle timeout switches the motors off first

The macro checks render the jinja templates and need jinja2, the shell checks bash on a POSIX system (WSL:
python3 -m unittest test_config_audit5_rest); the rest runs anywhere."""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
from unittest import mock

try:
    import jinja2
except ImportError:                                   # pragma: no cover - the test venv has it
    jinja2 = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, 'config')
TEMPLATES = os.path.join(CONFIG, 'templates')
MACROS = os.path.join(CONFIG, 'unbound_macro.cfg')
ADDON = os.path.join(TEMPLATES, 'AddOn.cfg.template')
PRINTER = os.path.join(TEMPLATES, 'printer.cfg.template')
SCRIPTS = os.path.join(ROOT, 'scripts')
EXTRAS = os.path.join(ROOT, 'klippy-extras')
ORCA = os.path.join(ROOT, 'orca')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    with open(path, encoding='utf-8', newline='') as fh:
        return fh.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


UM = load('unbound_macros_for_config_audit5_rest', os.path.join(HERE, 'test_unbound_macros.py'))
SOAK_T = load('unbound_soak_tests_for_config_audit5_rest', os.path.join(HERE, 'test_unbound_soak.py'))
soak = SOAK_T.soak
features = load('addon_features_config_audit5_rest', os.path.join(SCRIPTS, 'addon_features.py'))


def options(path, section):
    """{option: value} of one section, all its occurrences in the file merged (later wins, as in Klipper)"""
    out = {}
    for line in UM.sections(path).get(section, []) if section in UM.sections(path) else []:
        m = re.match(r'^([A-Za-z0-9_]+)\s*[:=]\s*(.*?)\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


class Render:
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = UM.gcode(MACROS)
        self.addon = UM.gcode(ADDON)

    def render(self, name, params=None, src=None, **printer):
        text = self.env.from_string((src or self.m)['gcode_macro ' + name]).render(
            params=params or {}, printer=printer, action_raise_error=refuse)
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]


# ---- K5-2: G30 without its feature stops the print -------------------------------------------------------------
class G30Fallback(unittest.TestCase):
    def test_unbound_macro_cfg_declares_a_g30_that_raises(self):
        body = UM.gcode(MACROS).get('gcode_macro G30')
        self.assertIsNotNone(body, 'no G30 fallback in unbound_macro.cfg')
        self.assertIn('action_raise_error', body)
        self.assertIn('g30_measure', body)

    @unittest.skipIf(jinja2 is None, 'jinja2 missing')
    def test_the_fallback_stops_with_what_to_do(self):
        env = jinja2.Environment('{%', '%}', '{', '}')
        with self.assertRaises(Refused) as cm:
            env.from_string(UM.gcode(MACROS)['gcode_macro G30']).render(
                params={}, printer={'print_stats': {'state': 'printing'}}, action_raise_error=refuse)
        self.assertIn('AddOn features', str(cm.exception))

    def test_addon_cfg_still_declares_the_real_one_later(self):
        # the include order lets AddOn.cfg's G30 win while g30_measure is on
        tpl = read(PRINTER)
        self.assertLess(tpl.index('unbound_macro.cfg]'), tpl.index('[include AddOn.cfg]'))
        self.assertIn('BED_MESH_CALIBRATE PROFILE=default', UM.gcode(ADDON)['gcode_macro G30'])

    def test_no_text_says_a_print_stops_on_an_unknown_command(self):
        feat = read(os.path.join(SCRIPTS, 'addon-features.sh'))
        code = '\n'.join(ln for ln in feat.splitlines() if not ln.lstrip().startswith('#'))
        self.assertNotIn("Unknown command", code)
        self.assertIn('stops at G30 with a message', feat)
        macros = read(MACROS)
        self.assertNotIn('an unknown command, a move out of range', macros)
        self.assertNotIn('stopped on\n# "Unknown command"', macros)
        toggle = read(os.path.join(SCRIPTS, 'addon-toggle.sh'))
        self.assertIn('stops at G30 with a message', toggle)


# ---- K5-3: core sections out of AddOn.cfg, board fan with the include ------------------------------------------
class CoreSections(unittest.TestCase):
    def test_the_core_sections_are_in_the_kits_fixed_file(self):
        secs = UM.sections(MACROS)
        for name in ('respond', 'exclude_object', 'save_variables', 'arco_mcu_timing'):
            self.assertIn(name, secs, name)
        self.assertEqual(options(MACROS, 'save_variables').get('filename'), '~/printer_data/config/variables.cfg')

    def test_the_template_no_longer_carries_the_ones_that_cannot_be_tuned(self):
        secs = UM.sections(ADDON)
        for name in ('respond', 'exclude_object', 'save_variables'):
            self.assertNotIn(name, secs, name)
        self.assertIn('arco_mcu_timing', secs)            # the place for own values stays


class BoardFanWithTheInclude(unittest.TestCase):
    PRINTER_CFG = ('[include AddOn.cfg]\n\n#[output_pin board_fan]\n#pin:PA2\n#value:1\n\n'
                   '[output_pin chamber_light]\npin: rpi:gpiochip2/gpio15\n')

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, 'printer.cfg')
        self.a = os.path.join(self.d, 'AddOn.cfg')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def addon(self, on):
        body = '[temperature_fan board_fan]\npin: PA2\n'
        if not on:
            body = ''.join('#:off:' + ln + '\n' for ln in body.splitlines())
        write(self.a, '#@FEAT board_fan | Board fan\n' + body + '#@ENDFEAT\n')

    def test_off_switches_the_plain_fan_on_and_on_switches_it_off_again(self):
        write(self.p, self.PRINTER_CFG)
        self.addon(True)
        # review 1.0.12: the include line as addon-toggle.sh leaves it decides, not the word passed
        write(self.p, '# ' + read(self.p))
        with contextlib.redirect_stdout(io.StringIO()):
            features.cmd_include(self.a, self.p, 'off')
        self.assertIn('\n[output_pin board_fan]\npin:PA2\nvalue:1\n', read(self.p))
        write(self.p, read(self.p)[2:])
        with contextlib.redirect_stdout(io.StringIO()):
            features.cmd_include(self.a, self.p, 'on')
        self.assertEqual(read(self.p), self.PRINTER_CFG)
        self.assertTrue(os.path.exists(self.p + '.addon.bak'))

    def test_on_leaves_the_plain_fan_running_when_board_fan_is_off_in_addon(self):
        write(self.p, '# ' + self.PRINTER_CFG)
        self.addon(False)
        with contextlib.redirect_stdout(io.StringIO()):
            features.cmd_include(self.a, self.p, 'off')
        write(self.p, read(self.p)[2:])
        with contextlib.redirect_stdout(io.StringIO()):
            features.cmd_include(self.a, self.p, 'on')
        self.assertIn('\n[output_pin board_fan]\npin:PA2\n', read(self.p))

    def test_the_script_runs_it(self):
        text = read(os.path.join(SCRIPTS, 'addon-toggle.sh'))
        self.assertIn('addon_features.py" --include "$ADDON" "$CFG" off', text)
        self.assertIn('addon_features.py" --include "$ADDON" "$CFG" on', text)

    @unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
    def test_addon_toggle_off_and_on(self):
        cfgdir = os.path.join(self.d, 'printer_data', 'config')
        p, a = os.path.join(cfgdir, 'printer.cfg'), os.path.join(cfgdir, 'AddOn.cfg')
        write(p, '[include unbound_macro.cfg]\n' + self.PRINTER_CFG)
        write(a, '#@FEAT board_fan | Board fan\n[temperature_fan board_fan]\npin: PA2\n#@ENDFEAT\n')
        env = dict(os.environ, HOME=self.d)
        toggle = os.path.join(SCRIPTS, 'addon-toggle.sh')
        r = subprocess.run(['bash', toggle, 'off'], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('# [include AddOn.cfg]', read(p))
        self.assertIn('\n[output_pin board_fan]\npin:PA2\n', read(p))
        r = subprocess.run(['bash', toggle, 'on'], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('\n#[output_pin board_fan]\n#pin:PA2\n', read(p))


# ---- K5-4: the adaptive profiles keep their own mesh -----------------------------------------------------------
class AdaptiveMeshProfile(unittest.TestCase):
    def test_every_bed_mesh_calibrate_of_a_profile_names_a_profile_other_than_default(self):
        seen = 0
        for name in sorted(os.listdir(ORCA)):
            if not name.endswith('.json'):
                continue
            with open(os.path.join(ORCA, name), encoding='utf-8') as fh:
                d = json.load(fh)
            for ln in d['machine_start_gcode'].split('\n'):
                if ln.startswith('BED_MESH_CALIBRATE'):
                    seen += 1
                    self.assertIn(' PROFILE=adaptive', ln, name)
            self.assertEqual(d['inherits'], 'Phrozen Arco 0.4 nozzle', name)
        self.assertEqual(seen, 2)


# ---- K5-5: stand-in pins take an unknown method as a no-op ------------------------------------------------------
class TolerantPins(unittest.TestCase):
    def test_soak_switch_pin_and_mcu(self):
        pin = soak.SwitchPin(owner=None)
        for obj in (pin, pin.get_mcu()):
            # review 1.0.12: only an unknown setup_* call is a no-op; anything else stops with a sentence
            self.assertIsNone(obj.setup_something_of_a_newer_klipper(1, x=2))
            with self.assertRaises(AttributeError):
                obj.some_method_of_a_newer_klipper(1, x=2)
            with self.assertRaises(AttributeError):
                obj._private_thing
        self.assertEqual(pin.get_mcu().min_schedule_time(), 0.100)     # the known ones as before

    def test_virtual_pins(self):
        vp = load('arco_virtual_pins_config_audit5_rest', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        pin = vp.VirtualPin(owner=types.SimpleNamespace(mcu=vp.VirtualMcu()), name='light')
        # review 1.0.12: the MCU stand-in takes flush callbacks (handed on to the real MCU); the pin has none
        self.assertIsNone(pin.get_mcu().register_flush_callback(lambda: None))
        with self.assertRaises(AttributeError):
            pin.register_flush_callback(lambda: None)
        for obj in (pin, pin.get_mcu()):
            with self.assertRaises(AttributeError):
                obj.__deepcopy__
        self.assertEqual(pin.get_status(), {'value': 0.})


# ---- K5-6 .. K5-8: printer.cfg template values ------------------------------------------------------------------
class PrinterTemplateValues(unittest.TestCase):
    def test_verify_heater_uses_klippers_max_error_and_hysteresis(self):
        o = options(PRINTER, 'verify_heater extruder')
        self.assertNotIn('max_error', o)
        self.assertNotIn('hysteresis', o)
        self.assertEqual((o['check_gain_time'], o['heating_gain']), ('20', '2'))

    def test_max_temps_stay_at_the_factory_values(self):
        # decided 2026-12-14: max_temp keeps the factory 350 / 140
        self.assertEqual(options(PRINTER, 'extruder')['max_temp'], '350')
        self.assertEqual(options(PRINTER, 'heater_bed')['max_temp'], '140')

    def test_z_position_min_leaves_no_room_for_a_deep_crash(self):
        self.assertEqual(float(options(PRINTER, 'stepper_z')['position_min']), -2.0)


# ---- K5-9: the bed switched off ends the soak -------------------------------------------------------------------
class BedOffEndsTheSoak(unittest.TestCase):
    def test_stop_words(self):
        for script, want in (('TURN_OFF_HEATERS', 'TURN_OFF_HEATERS'), ('M140 S0', soak.BED_OFF),
                             ('M140', soak.BED_OFF), ('m140 s0', soak.BED_OFF), ('M190 S0', soak.BED_OFF),
                             ('SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0', soak.BED_OFF),
                             ('SET_HEATER_TEMPERATURE HEATER=heater_bed', soak.BED_OFF),
                             ('M140 S60', None), ('M104 S0', None), ('M190 S80', None),
                             ('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0', None),
                             ('SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60', None)):
            self.assertEqual(soak.stop_word(script), want, script)

    def test_cool_down_during_a_soak_ends_it(self):
        p, s = SOAK_T.make()
        p.during = lambda now: now >= 1010. and not p.gcode.ran and p.gcode.run_script('M140 S0')
        cmd = SOAK_T.Cmd(SECONDS=360, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertLess(p.reactor.now, 1011.)
        self.assertIn('Heat soak ended early: bed switched off', cmd.said)


# ---- K5-10: the board fan block ---------------------------------------------------------------------------------
class BoardFanBlock(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, 'printer.cfg')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def switch(self, text, commented):
        write(self.p, text)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            features.board_fan_printer(self.p, commented=commented)
        return read(self.p), out.getvalue()

    def test_hash_and_space_and_a_comment_right_under_it(self):
        text = ('# [output_pin board_fan]\n# pin: PA2\n# value: 1\n# The chamber light, owned by Klipper.\n'
                '[output_pin chamber_light]\npin: x\n')
        new, _ = self.switch(text, False)
        self.assertEqual(new, '[output_pin board_fan]\npin: PA2\nvalue: 1\n# The chamber light, owned by Klipper.\n'
                              '[output_pin chamber_light]\npin: x\n')
        self.assertFalse([ln for ln in new.split('\n') if ln[:1].isspace()], new)   # no continuation lines
        back, _ = self.switch(new, True)
        self.assertEqual(back, '#[output_pin board_fan]\n#pin: PA2\n#value: 1\n# The chamber light, owned by Klipper.\n'
                               '[output_pin chamber_light]\npin: x\n')

    def test_crlf_stays(self):
        new, _ = self.switch('#[output_pin board_fan]\r\n#pin:PA2\r\n#value:1\r\n\r\n[x]\r\n', False)
        self.assertEqual(new, '[output_pin board_fan]\r\npin:PA2\r\nvalue:1\r\n\r\n[x]\r\n')

    def test_a_missing_block_is_added_before_the_save_config_block(self):
        mark = '#*# <---------------------- SAVE_CONFIG ---------------------->'
        new, said = self.switch('[printer]\nkinematics: corexy\n\n' + mark + '\n#*# [probe]\n', False)
        self.assertIn('added it', said)
        head, tail = new.split(mark)
        self.assertIn('\n[output_pin board_fan]\npin:PA2\nvalue:1\n', head)
        self.assertEqual(tail, '\n#*# [probe]\n')
        self.assertTrue(head.startswith('[printer]\nkinematics: corexy\n\n'))
        new2, _ = self.switch(new, False)                  # a second run adds nothing
        self.assertEqual(new2.count('[output_pin board_fan]'), 1)

    def test_a_missing_block_is_not_added_while_the_pid_fan_is_on(self):
        new, said = self.switch('[printer]\n', True)
        self.assertEqual((new, said), ('[printer]\n', ''))


# ---- K5-11: the macro groups --------------------------------------------------------------------------------------
class FakeMoonraker:
    def __init__(self, macros, db, fail=()):
        self.macros, self.db, self.fail, self.posts = macros, db, fail, []

    def call(self, method, path, body=None):
        if path.startswith('/printer/objects/list'):
            return {'result': {'objects': ['gcode_macro ' + m for m in self.macros]}}
        if path.startswith('/printer/objects/query'):
            return {'result': {'status': {'configfile': {'settings': {}}}}}
        if method == 'POST':
            self.db[(body['namespace'], body['key'])] = body['value']
            self.posts.append(body['key'])
            return {'result': {}}
        ns = path.split('namespace=')[1].split('&')[0]
        key = path.split('key=')[1]
        if (ns, key) in self.fail:
            raise socket.timeout('timed out')
        if (ns, key) not in self.db:
            raise urllib.error.HTTPError(path, 404, 'Not Found', {}, io.BytesIO(b''))
        return {'result': {'value': self.db[(ns, key)]}}


class MacroGroups(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {'HOME': self.home, 'USERPROFILE': self.home})
        self.env.start()
        self.g = load('macro_groups_config_audit5_rest', os.path.join(SCRIPTS, 'apply-macro-groups.py'))

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def run_with(self, fake):
        with mock.patch.object(self.g, 'call', fake.call), mock.patch.object(sys, 'argv', ['x']), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rc = self.g.main()
        return rc, out.getvalue()

    def test_a_read_that_fails_changes_nothing(self):
        own = {'mode': 'expert', 'macrogroups': {'mine': {'name': 'Mine', 'macros': []}}}
        fake = FakeMoonraker(['PAUSE', 'RESUME'], {('mainsail', 'macros'): own}, fail={('mainsail', 'macros')})
        rc, out = self.run_with(fake)
        self.assertEqual(rc, 0)
        self.assertEqual(fake.posts, [])
        self.assertIn('nothing changed', out)
        self.assertEqual(fake.db[('mainsail', 'macros')], own)

    def test_a_missing_key_is_an_empty_wall(self):
        fake = FakeMoonraker(['PAUSE', 'RESUME'], {})
        self.run_with(fake)
        self.assertIn('macros', fake.posts)               # seeded

    def test_miscellaneous_stands_on_the_right_under_the_console(self):
        fake = FakeMoonraker(['PAUSE', 'RESUME'], {})
        self.run_with(fake)
        dash = fake.db[('mainsail', 'dashboard')]
        for last in ('widescreenLayout3', 'desktopLayout2', 'tabletLayout2'):
            names = [p['name'] for p in dash[last]]
            self.assertEqual(names[names.index('miniconsole') + 1], 'miscellaneous', last)
        for layout in ('widescreen', 'desktop', 'tablet', 'mobile'):                  # and nowhere twice
            names = [p['name'] for k, v in dash.items() if k.startswith(layout) for p in v]
            self.assertEqual(names.count('miscellaneous'), 1, layout)

    def test_topup_hides_new_kit_macros_but_not_the_owners(self):
        ms = {'mode': 'expert', 'macrogroups': {'a': {'name': 'Printing', 'macros': []}}}
        fl = {'categories': [{'id': 'c', 'name': 'Printing'}], 'stored': []}
        fake = FakeMoonraker(['PAUSE', 'PG28', 'MY_OWN_MACRO'],
                             {('mainsail', 'macros'): ms, ('fluidd', 'macros'): fl, ('mainsail', 'dashboard'): {}})
        self.run_with(fake)
        stored = {e['name']: e for e in fake.db[('fluidd', 'macros')]['stored']}
        self.assertFalse(stored['PG28']['visible'])        # a kit call target, hidden as before
        self.assertNotIn('MY_OWN_MACRO', stored)           # the owner's: left alone

    def test_kit_macros_are_read_from_the_kits_files(self):
        kit = self.g.kit_macros()
        for name in ('pg28', 'unbound_print_start', 'unbound_z_offset_test', 'switch_theme', 'beacon_mesh'):
            self.assertIn(name, kit)


# ---- K5-12 / K5-13: the presence indicator ------------------------------------------------------------------------
class PresenceConfig:
    def __init__(self, printer, name, opts, sections=()):
        self.printer, self.name, self.opts, self.sections = printer, name, opts, set(sections)
        self.error = ValueError

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, key, default=None):
        return self.opts.get(key, default)

    def getfloat(self, key, default=None, **kw):
        return float(self.opts.get(key, default))

    def getboolean(self, key, default=None):
        return bool(self.opts.get(key, default))

    def has_section(self, name):
        return name in self.sections


class PresencePrinter:
    def __init__(self):
        self.objects, self.events, self.mux = {}, {}, []
        self.timers = []
        self.reactor = types.SimpleNamespace(monotonic=lambda: 100.,
                                             register_timer=lambda cb, when: self.timers.append((cb, when)))
        self.objects['gcode'] = types.SimpleNamespace(
            register_mux_command=lambda *a, **kw: self.mux.append(a[:3]))

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def add_object(self, name, obj):
        if name in self.objects:
            raise ValueError('Printer object %s already created' % name)
        self.objects[name] = obj

    def register_event_handler(self, name, cb):
        self.events[name] = cb


class PresenceSensor(unittest.TestCase):
    def setUp(self):
        self.ps = load('arco_presence_sensor_config_audit5_rest', os.path.join(EXTRAS, 'arco_presence_sensor.py'))
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_a_real_sensor_of_the_same_name_later_in_the_config_wins(self):
        p = PresencePrinter()
        cfg = PresenceConfig(p, 'arco_presence_sensor AMS', {'printer_object': 'arco_ams', 'status_field': 'x'},
                             sections={'filament_switch_sensor AMS'})
        s = self.ps.load_config_prefix(cfg) if hasattr(self.ps, 'load_config_prefix') else self.ps.load_config(cfg)
        self.assertFalse(s.registered)
        self.assertNotIn('filament_switch_sensor AMS', p.objects)
        self.assertEqual(p.mux, [])

    def test_the_name_is_registered_once_and_a_second_one_steps_aside(self):
        load_fn = getattr(self.ps, 'load_config_prefix', None) or self.ps.load_config
        p = PresencePrinter()
        a = load_fn(PresenceConfig(p, 'arco_presence_sensor AMS', {'printer_object': 'arco_ams',
                                                                    'status_field': 'connected'}))
        self.assertTrue(a.registered)
        self.assertIs(p.objects['filament_switch_sensor AMS'], a)
        self.assertEqual(len(p.mux), 2)
        b = load_fn(PresenceConfig(p, 'arco_presence_sensor AMS2', {'printer_object': 'arco_ams',
                                                                     'status_field': 'connected',
                                                                     'display_name': 'AMS'}))
        self.assertFalse(b.registered)                     # no "already created", no "mux ... registered"
        self.assertEqual(len(p.mux), 2)

    def test_a_mount_is_read_from_the_mount_table(self):
        mounts = os.path.join(self.d, 'mounts')
        write(mounts, '/dev/sda1 /home/mks/printer_data/gcodes/USB vfat rw 0 0\n')
        p = PresencePrinter()
        load_fn = getattr(self.ps, 'load_config_prefix', None) or self.ps.load_config
        s = load_fn(PresenceConfig(p, 'arco_presence_sensor USB_Stick',
                                   {'mount_point': '/home/mks/printer_data/gcodes/USB', 'mounts_file': mounts,
                                    'poll_interval': 5.}))
        s._handle_ready()
        self.assertTrue(s.get_status()['filament_detected'])
        write(mounts, '/dev/root / ext4 rw 0 0\n')
        s._poll(105.)
        self.assertFalse(s.get_status()['filament_detected'])
        self.assertEqual(s.get_status()['source'], 'mount:/home/mks/printer_data/gcodes/USB')


# ---- K5-13: virtual pins, MCU timing, sensorless template ---------------------------------------------------------
class VirtualPins(unittest.TestCase):
    def test_a_flip_runs_its_macro_outside_the_motion_queue(self):
        vp = load('arco_virtual_pins_flip_config_audit5_rest', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        ran, callbacks = [], []
        chips = {}
        printer = types.SimpleNamespace(
            get_reactor=lambda: types.SimpleNamespace(register_callback=callbacks.append),
            lookup_object=lambda name, default=None: {
                'pins': types.SimpleNamespace(register_chip=chips.__setitem__),
                'gcode': types.SimpleNamespace(run_script=ran.append),
                'gcode_macro _ARCO_PIN_AMS_Refill': object()}.get(name, default),
            register_event_handler=lambda *a: None, config_error=ValueError)
        cfg = types.SimpleNamespace(get_printer=lambda: printer, get=lambda k, d=None: d)
        chip = vp.load_config(cfg)
        self.assertIs(chips['arco'], chip)
        pin = chip.setup_pin('digital_out', {'pin': 'AMS_Refill'})
        pin.setup_start_value(0., 0.)
        pin.set_digital(1.0, 1)
        self.assertEqual(ran, [])                          # nothing from inside the motion queue
        for cb in callbacks:
            cb(0.)
        self.assertEqual(ran, ['_ARCO_PIN_AMS_Refill VALUE=1'])
        pin.set_digital(2.0, 1)                            # no change: nothing
        self.assertEqual(len(callbacks), 1)
        with self.assertRaises(ValueError):
            chip.setup_pin('endstop', {'pin': 'x'})

    def test_the_switch_follows_the_display_without_running_its_macro(self):
        """2026-12-25: the refill switched on the display showed in Mainsail only after a restart"""
        vp = load('arco_virtual_pins_follow_config_audit5_rest', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        callbacks = []
        switch = types.SimpleNamespace(last_value=0.)        # Klipper's [output_pin]: get_status gives last_value
        objects = {'pins': types.SimpleNamespace(register_chip=lambda *a: None), 'output_pin AMS_Refill': switch}
        printer = types.SimpleNamespace(
            get_reactor=lambda: types.SimpleNamespace(register_callback=callbacks.append),
            lookup_object=lambda name, default=None: objects.get(name, default),
            register_event_handler=lambda *a: None, config_error=ValueError)
        chip = vp.load_config(types.SimpleNamespace(get_printer=lambda: printer, get=lambda k, d=None: d))
        chip.follow('AMS_Refill', 1)                         # no such switch on this printer
        self.assertEqual(switch.last_value, 0.)
        pin = chip.setup_pin('digital_out', {'pin': 'AMS_Refill'})
        for value in (1, 0, 1):
            chip.follow('AMS_Refill', value)
            self.assertEqual((switch.last_value, pin.value), (value, value))
        self.assertEqual(callbacks, [])
        pin.set_digital(1.0, 0)                              # then a flip in Mainsail counts as before
        self.assertEqual(len(callbacks), 1)


class McuTiming(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get('mcu')

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop('mcu', None)
        else:
            sys.modules['mcu'] = self.saved

    def make(self, with_trsync=True):
        fake = types.ModuleType('mcu')
        fake.RetryAsyncCommand = type('RetryAsyncCommand', (), {'TIMEOUT_TIME': 5.0, 'RETRY_TIME': .5})
        if with_trsync:
            fake.TRSYNC_TIMEOUT = .025
        sys.modules['mcu'] = fake
        mod = load('arco_mcu_timing_config_audit5_rest', os.path.join(EXTRAS, 'arco_mcu_timing.py'))
        cmds = {}
        printer = types.SimpleNamespace(lookup_object=lambda n, d=None: types.SimpleNamespace(
            register_command=lambda name, fn, desc=None: cmds.__setitem__(name, fn)))
        cfg = types.SimpleNamespace(getfloat=lambda k, d, **kw: d, get_printer=lambda: printer, error=ValueError)
        return fake, mod, cfg, cmds

    def test_the_widening_is_applied(self):
        fake, mod, cfg, cmds = self.make()
        mod.ArcoMcuTiming(cfg)
        self.assertEqual((fake.RetryAsyncCommand.TIMEOUT_TIME, fake.RetryAsyncCommand.RETRY_TIME,
                          fake.TRSYNC_TIMEOUT), (10.0, 1.0, 0.1))
        self.assertIn('ARCO_MCU_TIMING', cmds)

    def test_a_renamed_internal_warns_with_a_sentence(self):
        # review 1.0.12: a warning and Klipper's own timings, no longer a start error
        fake, mod, cfg, _ = self.make(with_trsync=False)
        with self.assertLogs(level='WARNING') as cm:
            mod.ArcoMcuTiming(cfg)
        self.assertIn('mcu.TRSYNC_TIMEOUT', '\n'.join(cm.output))
        self.assertEqual(fake.RetryAsyncCommand.TIMEOUT_TIME, 5.0)


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class SensorlessTemplate(unittest.TestCase):
    def test_the_arm_macro_gates_only_the_axes_on_the_virtual_endstop(self):
        body = UM.gcode(os.path.join(TEMPLATES, 'sensorless.cfg.template'))['delayed_gcode _ARCO_SENSORLESS_ARM']
        env = jinja2.Environment('{%', '%}', '{', '}')
        body = '\n'.join(ln for ln in body.splitlines() if not ln.lstrip().startswith('#'))   # as Klipper reads it
        settings ={'stepper_x': {'endstop_pin': 'tmc5160_stepper_x:virtual_endstop', 'homing_speed': 30.0},
                    'stepper_y': {'endstop_pin': '!PB8', 'homing_speed': 50.0}}
        text = env.from_string(body).render(printer={'configfile': {'settings': settings}})
        sets = [ln.strip() for ln in text.splitlines() if ln.strip().startswith('SET_TMC_FIELD')]
        self.assertEqual(sets, ['SET_TMC_FIELD STEPPER=stepper_x FIELD=tcoolthrs VALUE=474'])


# ---- K5-14: Beacon M84 ---------------------------------------------------------------------------------------------
class BeaconMotorsOff(unittest.TestCase):
    def test_m84_and_m18_forget_the_mesh_in_beacon_mode(self):
        text = read(os.path.join(TEMPLATES, 'beacon.cfg.template'))
        block = text.split('# >>> motors-off >>>')[1].split('# <<< motors-off <<<')[0]
        g = UM.gcode(os.path.join(TEMPLATES, 'beacon.cfg.template'))
        self.assertIn('BED_MESH_CLEAR', g['gcode_macro M84'])
        self.assertIn('M84.1', g['gcode_macro M84'])
        self.assertEqual(g['gcode_macro M18'].strip(), 'M84')
        self.assertIn('rename_existing: M84.1', block)
        self.assertIn('rename_existing: M18.1', block)


# ---- K5-15: Katapult -------------------------------------------------------------------------------------------
class Katapult(unittest.TestCase):
    def test_double_reset_entry_stays_on(self):
        # decided 2026-12-14: the RESET taps are the way back after a failed toolhead flash
        text = read(os.path.join(TEMPLATES, 'katapult-f103.config'))
        self.assertIn('\nCONFIG_ENABLE_DOUBLE_RESET=y\n', text)
        self.assertNotIn('has no reset button', text)


# ---- K5-16: Z_ENDSTOP_CALIBRATE ---------------------------------------------------------------------------------
class ZSaveGCode:
    def __init__(self, known=('Z_OFFSET_APPLY_ENDSTOP', 'Z_ENDSTOP_CALIBRATE'), broken=False):
        self.handlers = {n: ('klipper', n) for n in known}
        self.broken = broken

    def register_command(self, name, func, desc=None):
        if self.broken:
            raise TypeError('another Klipper')
        if func is None:
            return self.handlers.pop(name, None)
        self.handlers[name] = func


class ZSaveConfig:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def has_section(self, name):
        return name in ('probe', 'stepper_z')

    def getsection(self, name):
        pin = '!PB9'
        return types.SimpleNamespace(get=lambda key, default=None, note_valid=True: pin)


class ZEndstopCalibrate(unittest.TestCase):
    def make(self, gcode):
        zs = load('unbound_zsave_config_audit5_rest', os.path.join(EXTRAS, 'unbound_zsave.py'))
        events = {}
        printer = types.SimpleNamespace(
            lookup_object=lambda n, d=None: {'probe': object(), 'gcode': gcode}.get(n, d),
            register_event_handler=events.__setitem__)
        z = zs.load_config(ZSaveConfig(printer))
        events['klippy:connect']()
        return z

    def test_refused_with_the_kits_tools(self):
        g = ZSaveGCode()
        z = self.make(g)
        self.assertTrue(z.get_status()['endstop_calibrate_refused'])
        err = type('CommandError', (Exception,), {})
        gcmd = types.SimpleNamespace(error=err)
        with self.assertRaises(err) as cm:
            g.handlers['Z_ENDSTOP_CALIBRATE'](gcmd)
        self.assertIn('Set the Z offset on the display', str(cm.exception))
        self.assertEqual(g.handlers['Z_OFFSET_APPLY_ENDSTOP'], z.cmd_apply)

    def test_another_klipper_keeps_its_own_commands(self):
        with self.assertLogs(level='ERROR'):
            z = self.make(ZSaveGCode(broken=True))
        self.assertEqual(z.get_status(), {'active': False, 'endstop_calibrate_refused': False})


# ---- M5-4: the Z offset test stops between steps -----------------------------------------------------------------
class Cmd(SOAK_T.Cmd):
    def get_int(self, name, default=None):
        return int(self.params.get(name, default))


class StopWatch(unittest.TestCase):
    def test_a_cancel_during_a_watched_macro_is_noted(self):
        p, s = SOAK_T.make()
        p.gcode.commands['_UNBOUND_STOP_WATCH'](Cmd(ENABLE=1))
        p.gcode.run_script('UNBOUND_HEAT_SOAK ENABLE=0')       # switching the soak off ends a soak, not the test
        self.assertEqual(s.get_status(0)['stop_requested'], '')
        p.gcode.run_script('CANCEL_PRINT')
        self.assertEqual(s.get_status(0)['stop_requested'], 'CANCEL_PRINT')
        p.gcode.run_script('PAUSE')                            # the first one stays
        self.assertEqual(s.get_status(0)['stop_requested'], 'CANCEL_PRINT')
        # a soak that starts after the request ends at once
        cmd = Cmd(SECONDS=60, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertEqual(p.reactor.now, 1000.)
        p.gcode.commands['_UNBOUND_STOP_WATCH'](Cmd(ENABLE=0))
        self.assertEqual(s.get_status(0)['stop_requested'], '')
        p.gcode.run_script('CANCEL_PRINT')                     # not watched: nothing noted
        self.assertEqual(s.get_status(0)['stop_requested'], '')

    def test_the_stoppable_wait(self):
        p, s = SOAK_T.make()
        cmd = Cmd(SECONDS=120)
        p.gcode.commands['_UNBOUND_STOPPABLE_WAIT'](cmd)
        self.assertEqual(p.reactor.now, 1120.)
        p.during = lambda now: now >= 1150. and len(p.gcode.ran) < 2 and p.gcode.run_script('CANCEL_PRINT')
        cmd = Cmd(SECONDS=600)
        p.gcode.commands['_UNBOUND_STOPPABLE_WAIT'](cmd)
        self.assertLess(p.reactor.now, 1151.)
        self.assertIn('Wait ended early: CANCEL_PRINT requested', cmd.said)
        self.assertFalse(s.watching)                           # armed only for the wait


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class ZOffsetTestStops(Render, unittest.TestCase):
    def printer(self, us):
        return {'print_stats': {'state': 'standby'}, 'configfile': {'settings': {'probe': {'z_offset': -0.03}}},
                'toolhead': {'axis_maximum': {'x': 330, 'y': 330, 'z': 303}, 'max_accel': 40000,
                             'homed_axes': 'xyz'},
                'gcode_macro GLOBAL_PARAM': {'g_wait_pause_x': 140, 'g_bottom_print_y': 295},
                'gcode_macro _UNBOUND_Z_OFFSET_MATERIALS': {'table': {'PLA': [220, 60]}},
                'unbound_soak': us}

    def test_the_watch_is_armed_and_checked_between_the_steps(self):
        out = self.render('UNBOUND_Z_OFFSET_TEST', {'TEMP': '220', 'BED': '60', 'SOAK': '2'}, src=self.addon,
                          **self.printer({'stop_requested': ''}))
        self.assertIn('_UNBOUND_STOP_WATCH ENABLE=1', out)
        self.assertEqual(out[-2:], ['_UNBOUND_STOP_WATCH ENABLE=0', '_UNBOUND_Z_OFFSET_DIALOG'])
        checks = [i for i, ln in enumerate(out) if ln == '_UNBOUND_Z_OFFSET_STOP_CHECK']
        self.assertGreaterEqual(len(checks), 7 + 5)            # one before each of the 7 fields, and the steps
        for step in ('M190 S60', 'G28', 'M106 S0', 'M109 S220'):
            self.assertEqual(out[out.index(step) + 1], '_UNBOUND_Z_OFFSET_STOP_CHECK', step)
        self.assertIn('_UNBOUND_STOPPABLE_WAIT SECONDS=120', out)
        self.assertFalse([ln for ln in out if ln.startswith('G4 P')], out)

    def test_without_the_module_it_is_the_g4_as_before(self):
        p = self.printer({})
        del p['unbound_soak']
        out = self.render('UNBOUND_Z_OFFSET_TEST', {'TEMP': '220', 'BED': '60', 'SOAK': '2'}, src=self.addon, **p)
        self.assertIn('G4 P120000', out)
        self.assertNotIn('_UNBOUND_STOP_WATCH ENABLE=1', out)

    def test_the_check_lifts_and_stops_only_after_a_request(self):
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_STOP_CHECK', src=self.addon,
                                     unbound_soak={'stop_requested': ''}), [])
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_STOP_CHECK', src=self.addon), [])
        self.assertEqual(self.render('_UNBOUND_Z_OFFSET_STOP_CHECK', src=self.addon,
                                     unbound_soak={'stop_requested': 'CANCEL_PRINT'}),
                         ['_UNBOUND_LIFT DZ=10', '_UNBOUND_Z_OFFSET_STOPPED'])
        with self.assertRaises(Refused) as cm:
            self.render('_UNBOUND_Z_OFFSET_STOPPED', src=self.addon, unbound_soak={'stop_requested': 'PAUSE'})
        self.assertIn('PAUSE was sent', str(cm.exception))

    def test_the_guard_disarms_and_names_the_stop(self):
        m = {'gcode_macro UNBOUND_Z_OFFSET_TEST': {'running': 1}, 'bed_mesh': {'profiles': {}},
             'unbound_soak': {'stop_requested': 'CANCEL_PRINT'}, 'toolhead': {'homed_axes': ''}}
        out = self.render('_UNBOUND_Z_OFFSET_GUARD_CHECK', src=self.addon, **m)
        self.assertIn('_UNBOUND_STOP_WATCH ENABLE=0', out)
        self.assertIn('BED_MESH_CLEAR', out)                   # Z not homed (a cancel's M84 ran first): no mesh
        self.assertNotIn('_UNBOUND_LOAD_MESH', out)
        self.assertIn('RESPOND MSG="Z offset test stopped (CANCEL_PRINT): heaters off, nothing changed."', out)


# ---- M5-5: SWITCH_THEME ------------------------------------------------------------------------------------------
class SwitchTheme(unittest.TestCase):
    def test_no_success_line_before_the_script(self):
        body = UM.gcode(os.path.join(ROOT, 'theme', 'mainsail', 'unbound-theme-macros.cfg'))['gcode_macro SWITCH_THEME']
        self.assertNotIn('action_respond_info', body)
        self.assertEqual([ln.strip() for ln in body.splitlines() if ln.strip()][-1],
                         'RUN_SHELL_COMMAND CMD=switch_theme PARAMS=next')


# ---- B5: fans that are not there -----------------------------------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class MissingFans(Render, unittest.TestCase):
    ALL = {'fan_generic cooling_fan': {}, 'output_pin fan_assist': {}, 'fan_generic Chamber_fan': {}}

    def test_m106_passes_over_a_missing_section(self):
        self.assertEqual(self.render('M106', {'P': '3', 'S': '0'}), [])
        self.assertEqual(self.render('M106', {'P': '2', 'S': '0'}), [])
        out = self.render('M106', {'P': '3', 'S': '255'})
        self.assertEqual(len(out), 1)
        self.assertIn('no [fan_generic Chamber_fan]', out[0])
        self.assertEqual(self.render('M106', {'P': '3', 'S': '255'}, **self.ALL),
                         ['SET_FAN_SPEED FAN=Chamber_fan SPEED=1.0'])
        self.assertEqual(self.render('M106', {'P': '2', 'S': '127.5'}, **self.ALL), ['SET_PIN PIN=fan_assist VALUE=127.5'])
        self.assertTrue(self.render('M106', {'P': '7'})[0].startswith('RESPOND TYPE=error'))

    def test_the_idle_timeout_switches_the_motors_off_before_the_fans(self):
        out = self.render('_UNBOUND_IDLE_TIMEOUT', pause_resume={'is_paused': False},
                          print_stats={'state': 'standby'}, extruder={'target': 0})
        self.assertLess(out.index('M84'), out.index('M107'))
        self.assertLess(out.index('TURN_OFF_HEATERS'), out.index('M84'))


if __name__ == '__main__':
    unittest.main()
