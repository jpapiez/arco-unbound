"""Review fixes, Klipper side (review-1.0.12 "Klipper side" 1-4, review-1.0.11 "Klipper side" 1, 2, 5).

  12-K-1  printer.cfg's plain board fan follows the REAL state at every Klipper start (addon_features.py --sync in
          apply-addon-merge.sh): an include switched on again by hand no longer claims PA2 twice; addon-toggle.sh
          and the features menu read the include as it really is
  12-K-2  the Z offset test's stop watch has its own words: Mainsail's "clear last job" (SDCARD_RESET_FILE), M25
          and M524 no longer stop the test
  12-K-3  the stand-in pins implement the known MCU methods (flush callbacks go to the real MCU); only an unknown
          setup_* call is a no-op, anything else unknown stops the start with a sentence
  12-K-4  arco_mcu_timing on a Klipper without the patched names warns (log and console) and Klipper starts with
          its own timings
  11-K-1  the owner's M600 values and empty-toolhead action live in the block filament_own, which the kit never
          refreshes; the kit-owned filament blocks read it; the texts say which blocks are the kit's
  11-K-2  _UNBOUND_PRINT_ERROR clears Klipper's pause flag
  11-K-5  the features menu switches a withdrawn block that is still on off, also when nothing else changed

The macro checks need jinja2, the shell runs bash on a POSIX system (WSL: python3 -m unittest
test_review_fixes_klipper); the rest runs anywhere."""
import contextlib
import importlib.util
import io
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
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
EXTRAS = os.path.join(ROOT, 'klippy-extras')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    with open(path, encoding='utf-8', newline='') as fh:
        return fh.read()


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


UM = load('unbound_macros_for_review_klipper', os.path.join(HERE, 'test_unbound_macros.py'))
SOAK_T = load('unbound_soak_tests_for_review_klipper', os.path.join(HERE, 'test_unbound_soak.py'))
AF = load('addon_features_review_klipper', os.path.join(SCRIPTS, 'addon_features.py'))

PLAIN_ON = '[output_pin board_fan]\npin:PA2\nvalue:1\n'
PLAIN_OFF = '#[output_pin board_fan]\n#pin:PA2\n#value:1\n'
ADDON_FAN_ON = ('#@FEAT board_fan | Board fan (PA2), PID-controlled\n[temperature_fan board_fan]\npin: PA2\n'
                'sensor_type: temperature_host\n#@ENDFEAT\n')
ADDON_FAN_OFF = ('#@FEAT board_fan | Board fan (PA2), PID-controlled\n#:off:[temperature_fan board_fan]\n'
                 '#:off:pin: PA2\n#:off:sensor_type: temperature_host\n#@ENDFEAT\n')


def printer_cfg(include, fan):
    return '[include unbound_macro.cfg]\n%s\n\n[mcu]\nserial: /dev/x\n\n%s\n[printer]\nkinematics: corexy\n' % (
        include, fan)


# ---- 12-K-1: the board fan follows the real state ----------------------------------------------------------------
class BoardFanSync(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, 'printer.cfg')
        self.a = os.path.join(self.d, 'AddOn.cfg')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def sync(self):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['addon_features.py', '--sync', self.a, self.p]), \
                contextlib.redirect_stdout(out):
            AF.cmd_sync(self.a, self.p)
        return out.getvalue()

    def test_include_on_by_hand_comments_the_plain_fan(self):
        # addon-toggle.sh off un-commented the plain fan; the owner then put the include back by hand
        put(self.p, printer_cfg('[include AddOn.cfg]', PLAIN_ON))
        put(self.a, ADDON_FAN_ON)
        put(self.p + '.addon.bak', 'menu backup')
        out = self.sync()
        self.assertIn(PLAIN_OFF, read(self.p))
        self.assertIn('commented out', out)
        self.assertIn(PLAIN_ON, read(self.p + '.boardfan.bak'))
        self.assertEqual(read(self.p + '.addon.bak'), 'menu backup')        # the menu's roll-back stays its own

    def test_include_off_brings_the_plain_fan_back(self):
        put(self.p, printer_cfg('#[include AddOn.cfg]', PLAIN_OFF))
        put(self.a, ADDON_FAN_ON)
        self.sync()
        self.assertIn(PLAIN_ON, read(self.p))

    def test_include_on_with_the_pid_fan_off_brings_the_plain_fan_back(self):
        put(self.p, printer_cfg('[include AddOn.cfg]', PLAIN_OFF))
        put(self.a, ADDON_FAN_OFF)
        self.sync()
        self.assertIn(PLAIN_ON, read(self.p))

    def test_in_order_nothing_is_written(self):
        for inc, fan, addon in (('[include AddOn.cfg]', PLAIN_OFF, ADDON_FAN_ON),
                                ('#[include AddOn.cfg]', PLAIN_ON, ADDON_FAN_ON),
                                ('[include AddOn.cfg]', PLAIN_ON, ADDON_FAN_OFF)):
            put(self.p, printer_cfg(inc, fan))
            put(self.a, addon)
            before = os.stat(self.p).st_mtime_ns
            self.assertEqual(self.sync(), '')
            self.assertEqual(os.stat(self.p).st_mtime_ns, before)
            self.assertFalse(os.path.exists(self.p + '.boardfan.bak'))

    def test_a_missing_block_is_not_added_at_start(self):
        put(self.p, printer_cfg('#[include AddOn.cfg]', ''))
        put(self.a, ADDON_FAN_ON)
        text = read(self.p)
        self.sync()
        self.assertEqual(read(self.p), text)

    def test_another_section_on_pa2_keeps_the_plain_fan_off(self):
        own = '[fan_generic my_board_fan]\npin: PA2\n'
        put(self.p, printer_cfg('#[include AddOn.cfg]', PLAIN_OFF) + '\n' + own)
        put(self.a, ADDON_FAN_ON)
        self.sync()
        self.assertIn(PLAIN_OFF, read(self.p))
        # a pin of the toolhead board with the same name is another pin
        put(self.p, printer_cfg('#[include AddOn.cfg]', PLAIN_OFF) + '\n[filament_switch_sensor x]\n'
                                                                       'switch_pin: MKS_THR:PA2\n')
        self.sync()
        self.assertIn(PLAIN_ON, read(self.p))

    def test_include_forms_the_sed_does_not_match_count_as_on(self):
        for inc in ('[include ./AddOn.cfg]', '  [include AddOn.cfg]', '[include *.cfg]',
                    '[include /home/mks/printer_data/config/AddOn.cfg]'):
            put(self.p, printer_cfg(inc, PLAIN_ON))
            self.assertTrue(AF.include_active(self.p), inc)
        for inc in ('#[include AddOn.cfg]', '# [include AddOn.cfg]', '[include beacon.cfg]'):
            put(self.p, printer_cfg(inc, PLAIN_ON))
            self.assertFalse(AF.include_active(self.p), inc)

    def test_toggle_off_whose_sed_missed_the_include_keeps_the_plain_fan_off(self):
        # addon-toggle.sh off: its sed matches only "[include AddOn.cfg]"; this include stays active
        put(self.p, printer_cfg('[include ./AddOn.cfg]', PLAIN_OFF))
        put(self.a, ADDON_FAN_ON)
        with contextlib.redirect_stdout(io.StringIO()):
            AF.cmd_include(self.a, self.p, 'off')
        self.assertIn(PLAIN_OFF, read(self.p))

    def test_features_menu_with_the_include_off_keeps_the_plain_fan_on(self):
        put(self.p, printer_cfg('#[include AddOn.cfg]', PLAIN_ON))
        put(self.a, ADDON_FAN_OFF)
        with contextlib.redirect_stdout(io.StringIO()):
            AF.cmd_apply(self.a, self.p, 'board_fan')
        self.assertIn('\npin: PA2', read(self.a))                          # the feature itself is switched on
        self.assertIn(PLAIN_ON, read(self.p))                               # but it is not read: the plain fan runs
        put(self.p, printer_cfg('[include AddOn.cfg]', PLAIN_ON))
        put(self.a, ADDON_FAN_OFF)
        with contextlib.redirect_stdout(io.StringIO()):
            AF.cmd_apply(self.a, self.p, 'board_fan')
        self.assertIn(PLAIN_OFF, read(self.p))                              # included: as before

    def test_the_guard_runs_the_sync_on_every_exit(self):
        text = read(os.path.join(SCRIPTS, 'apply-addon-merge.sh'))
        self.assertIn('trap board_fan_sync EXIT', text)
        self.assertIn('addon_features.py" --sync', text)
        self.assertLess(text.index('trap board_fan_sync EXIT'), text.index('[ -f "$CFG" ] || exit 0'))

    @unittest.skipUnless(POSIX, 'needs bash')
    def test_the_guard_comments_the_plain_fan_on_a_real_start(self):
        home = self.d
        cfgdir = os.path.join(home, 'printer_data', 'config')
        put(os.path.join(cfgdir, 'printer.cfg'), printer_cfg('[include AddOn.cfg]', PLAIN_ON))
        shutil.copy(TEMPLATE, os.path.join(cfgdir, 'AddOn.cfg'))              # nothing to merge
        put(os.path.join(home, '.arco-unbound', 'printer-cfg-safety-migrated'), '')
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-addon-merge.sh')], capture_output=True, text=True,
                           env=dict(os.environ, HOME=home), timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(PLAIN_OFF, read(os.path.join(cfgdir, 'printer.cfg')))
        self.assertIn('commented out', r.stdout)

    @unittest.skipUnless(POSIX, 'needs bash')
    def test_toggle_script_off_with_an_include_its_sed_misses(self):
        home = self.d
        cfgdir = os.path.join(home, 'printer_data', 'config')
        p = os.path.join(cfgdir, 'printer.cfg')
        put(p, printer_cfg('[include ./AddOn.cfg]', PLAIN_OFF))
        put(os.path.join(cfgdir, 'AddOn.cfg'), ADDON_FAN_ON)
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'addon-toggle.sh'), 'off'], capture_output=True,
                           text=True, env=dict(os.environ, HOME=home), timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(PLAIN_OFF, read(p))                     # still commented: AddOn.cfg's fan is still read


# ---- 12-K-2: the stop watch has its own words ---------------------------------------------------------------------
class Cmd(SOAK_T.Cmd):
    def get_int(self, name, default=None):
        return int(self.params.get(name, default))


class StopWatchWords(unittest.TestCase):
    def test_clear_last_job_does_not_stop_the_watched_macro(self):
        p, s = SOAK_T.make()
        p.gcode.commands['_UNBOUND_STOP_WATCH'](Cmd(ENABLE=1))
        for script in ('SDCARD_RESET_FILE', 'M25', 'M524'):
            p.gcode.run_script(script)
            self.assertEqual(s.get_status(0)['stop_requested'], '', script)
        p.gcode.run_script('M140 S0')                               # the bed switched off still stops
        self.assertEqual(s.get_status(0)['stop_requested'], 'bed switched off')

    def test_the_watch_words(self):
        for word in ('CANCEL_PRINT', 'BASE_CANCEL_PRINT', 'PAUSE', 'BASE_PAUSE', 'TURN_OFF_HEATERS', 'M112',
                     'RESTART', 'FIRMWARE_RESTART'):
            p, s = SOAK_T.make()
            p.gcode.commands['_UNBOUND_STOP_WATCH'](Cmd(ENABLE=1))
            p.gcode.run_script(word)
            self.assertEqual(s.get_status(0)['stop_requested'], word)

    def test_a_plain_soak_still_ends_on_the_print_words(self):
        soak = SOAK_T.soak
        for word in ('SDCARD_RESET_FILE', 'M25', 'M524'):
            self.assertEqual(soak.stop_word(word), word)
            self.assertIsNone(soak.stop_word(word, stop_words=soak.WATCH_WORDS))


# ---- 12-K-3: the stand-in pins ------------------------------------------------------------------------------------
class RealMcu:
    def __init__(self):
        self.callbacks = []

    def register_flush_callback(self, cb):
        self.callbacks.append(cb)

    def estimated_print_time(self, eventtime):
        return eventtime - 100.


def fake_printer(objects):
    return types.SimpleNamespace(lookup_object=lambda name, default=None: objects.get(name, default))


class StandInPins(unittest.TestCase):
    def mcus(self):
        vp = load('arco_virtual_pins_review_klipper', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        return [(vp.VirtualMcu, vp.StandInError), (SOAK_T.soak.SwitchMcu, SOAK_T.soak.StandInError)]

    def test_flush_callbacks_reach_the_real_mcu(self):
        for cls, _err in self.mcus():
            real = RealMcu()
            m = cls(fake_printer({'mcu': real}))
            cb = lambda print_time, clock: None                     # noqa: E731
            m.register_flush_callback(cb)
            self.assertEqual(real.callbacks, [cb], cls)
            self.assertEqual(m.estimated_print_time(150.), 50.)

    def test_a_callback_before_the_mcu_is_handed_on_at_connect(self):
        for cls, err in self.mcus():
            objects = {}
            m = cls(fake_printer(objects))
            cb = lambda print_time, clock: None                     # noqa: E731
            m.register_flush_callback(cb)
            real = objects['mcu'] = RealMcu()
            m.connect()
            self.assertEqual(real.callbacks, [cb], cls)
            # no MCU that takes it: a sentence at start, not a switch without an effect
            m2 = cls(fake_printer({'mcu': object()}))
            m2.register_flush_callback(cb)
            with self.assertRaises(err) as cm:
                m2.connect()
            self.assertIn('Update the Arco Unbound kit', str(cm.exception))

    def test_only_unknown_setup_calls_are_no_ops(self):
        vp = load('arco_virtual_pins_review_klipper2', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        pins = [vp.VirtualPin(owner=types.SimpleNamespace(mcu=vp.VirtualMcu()), name='x'),
                SOAK_T.soak.SwitchPin(owner=None)]
        for pin in pins:
            for obj in (pin, pin.get_mcu()):
                with self.assertLogs(level='WARNING'):
                    self.assertIsNone(obj.setup_new_thing_review(1))
                with self.assertRaises(AttributeError) as cm:     # a hasattr() still reads "not there"
                    obj.get_new_answer_review()
                self.assertIn('Update the Arco Unbound kit', str(cm.exception))
                self.assertFalse(hasattr(obj, 'query_review_thing'))

    def test_the_chips_connect_their_mcu(self):
        vp = load('arco_virtual_pins_review_klipper3', os.path.join(EXTRAS, 'arco_virtual_pins.py'))
        events = {}
        printer = types.SimpleNamespace(
            get_reactor=lambda: None,
            lookup_object=lambda name, default=None: {'pins': types.SimpleNamespace(
                register_chip=lambda *a: None)}.get(name, default),
            register_event_handler=lambda name, cb: events.setdefault(name, []).append(cb),
            config_error=ValueError)
        chip = vp.load_config(types.SimpleNamespace(get_printer=lambda: printer, get=lambda k, d=None: d))
        self.assertIn(chip.mcu.connect, events['klippy:connect'])
        p, s = SOAK_T.make()
        pin = s.setup_pin('digital_out', {'pin': 'switch'})
        self.assertIs(pin.mcu.printer, p)


# ---- 12-K-4: arco_mcu_timing warns instead of stopping the start -----------------------------------------------------
class McuTimingSoft(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get('mcu')

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop('mcu', None)
        else:
            sys.modules['mcu'] = self.saved

    def make(self, with_trsync):
        fake = types.ModuleType('mcu')
        fake.RetryAsyncCommand = type('RetryAsyncCommand', (), {'TIMEOUT_TIME': 5.0, 'RETRY_TIME': .5})
        if with_trsync:
            fake.TRSYNC_TIMEOUT = .025
        sys.modules['mcu'] = fake
        mod = load('arco_mcu_timing_review_klipper', os.path.join(EXTRAS, 'arco_mcu_timing.py'))
        self.cmds, self.events, self.raw = {}, {}, []
        gcode = types.SimpleNamespace(register_command=lambda name, fn, desc=None: self.cmds.__setitem__(name, fn),
                                      respond_raw=self.raw.append)
        printer = types.SimpleNamespace(lookup_object=lambda n, d=None: gcode,
                                        register_event_handler=self.events.__setitem__)
        cfg = types.SimpleNamespace(getfloat=lambda k, d, **kw: d, get_printer=lambda: printer, error=ValueError)
        return fake, mod, cfg

    def test_missing_names_warn_and_change_nothing(self):
        fake, mod, cfg = self.make(with_trsync=False)
        with self.assertLogs(level='WARNING') as log:
            t = mod.ArcoMcuTiming(cfg)                              # no exception: Klipper starts
        self.assertIn('mcu.TRSYNC_TIMEOUT', '\n'.join(log.output))
        self.assertEqual((fake.RetryAsyncCommand.TIMEOUT_TIME, fake.RetryAsyncCommand.RETRY_TIME), (5.0, .5))
        self.events['klippy:ready']()
        self.assertEqual(len(self.raw), 1)
        self.assertTrue(self.raw[0].startswith('!! '))
        self.assertIn('NOT applied', self.raw[0])
        said = []
        self.cmds['ARCO_MCU_TIMING'](types.SimpleNamespace(respond_info=said.append))
        self.assertIn('NOT widened', said[0])
        self.assertIsNotNone(t.warning)

    def test_present_names_are_applied_without_a_warning(self):
        fake, mod, cfg = self.make(with_trsync=True)
        mod.ArcoMcuTiming(cfg)
        self.assertEqual(fake.TRSYNC_TIMEOUT, .1)
        self.assertNotIn('klippy:ready', self.events)
        said = []
        self.cmds['ARCO_MCU_TIMING'](types.SimpleNamespace(respond_info=said.append))
        self.assertIn('TIMEOUT_TIME=10.000', said[0])
        self.assertNotIn('stock', said[0])


# ---- 11-K-1: a place of the owner's own for the M600 values and the empty-toolhead action ------------------------------
def block(text, fid):
    m = re.search(r'^#@FEAT %s \|.*?^#@ENDFEAT$' % re.escape(fid), text, re.M | re.S)
    return m.group(0) if m else None


class OwnerPlace(unittest.TestCase):
    def test_texts_name_the_kit_owned_blocks(self):
        tpl = read(TEMPLATE)
        head = tpl[:tpl.index('\n#@FEAT beeper')]
        for fid in ('support_bundle', 'z_offset_test', 'filament', 'fila_empty_action',
                    'filament_own'):
            self.assertIn(fid, head)
        self.assertNotIn('stays yours', block(tpl, 'fila_empty_action'))
        self.assertIn("THE KIT'S BLOCK", block(tpl, 'fila_empty_action'))
        self.assertIn("THE KIT'S BLOCK", block(tpl, 'filament'))
        self.assertNotIn('Make changes outside those two', tpl)

    def test_the_owner_block_is_not_kit_owned_and_reaches_existing_printers(self):
        merge = load('addon_merge_review_klipper', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.assertNotIn(('feature', 'filament_own'), merge.KIT_OWNED)
        own = block(read(TEMPLATE), 'filament_own')
        self.assertIn('[gcode_macro _UNBOUND_M600_OWN]', own)
        self.assertIn('#[gcode_macro _UNBOUND_FILA_EMPTY_OWN]', own)      # an example, off until written
        # every M600 value has its commented line there, so the owner sees what can be set
        for var in ('unload_length', 'unload_speed', 'load_length', 'load_speed', 'antiooze', 'antiooze_speed'):
            self.assertIn('#variable_%s:' % var, own)
        d = tempfile.mkdtemp()
        try:
            cfg = os.path.join(d, 'printer_data', 'config', 'AddOn.cfg')
            tpl = read(TEMPLATE)
            put(cfg, tpl.replace(own + '\n', ''))                           # an AddOn.cfg from before the block
            with mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', cfg, TEMPLATE]), \
                    mock.patch.dict(os.environ, {'HOME': d, 'USERPROFILE': d}), \
                    contextlib.redirect_stdout(io.StringIO()):
                merge.main()
            self.assertIn(own, read(cfg))
            # the owner's values survive the refresh of the kit's blocks
            text = read(cfg).replace('#variable_unload_length: 45', 'variable_unload_length: 60')
            text = text.replace('variable_unload_length: 45         # mm retract to unload (kit default',
                                'variable_unload_length: 99         # mm retract to unload (kit default')
            put(cfg, text)
            with mock.patch.object(sys, 'argv', ['addon_merge.py', 'refresh', cfg, TEMPLATE]), \
                    mock.patch.dict(os.environ, {'HOME': d, 'USERPROFILE': d}), \
                    contextlib.redirect_stdout(io.StringIO()):
                merge.main()
            after = read(cfg)
            self.assertIn('variable_unload_length: 60', block(after, 'filament_own'))
            self.assertNotIn('variable_unload_length: 99', after)          # the kit's block is the kit's again
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class OwnerValuesRendered(unittest.TestCase):
    KIT = {'unload_length': 45, 'unload_speed': 600, 'load_length': 50, 'load_speed': 300, 'antiooze': 2.0,
           'antiooze_speed': 600}

    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = UM.gcode(TEMPLATE)

    def render(self, name, params=None, variables=None, **printer):
        text = self.env.from_string(self.m['gcode_macro ' + name]).render(params=params or {}, printer=printer,
                                                                          **(variables or {}))
        lines = [ln.split(';')[0].strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln and not ln.startswith('#')]

    def m600(self, own=None):
        printer = {'pause_resume': {'is_paused': False}, 'toolhead': {'homed_axes': ''},
                   'print_stats': {'state': 'printing'}}
        if own is not None:
            printer['gcode_macro _UNBOUND_M600_OWN'] = own
        return self.render('M600', {}, self.KIT, **printer)

    def test_m600_unload_takes_the_owners_values(self):
        self.assertIn('G1 E-45 F600', self.m600())
        self.assertIn('G1 E-45 F600', self.m600({}))                       # the block there, nothing set
        self.assertIn('G1 E-60 F900', self.m600({'unload_length': 60, 'unload_speed': 900}))
        self.assertIn('G1 E-60 F600', self.m600({'unload_length': 60}))

    def test_resume_load_and_purge_take_the_owners_values(self):
        m600 = dict(self.KIT, filament_change=1, stage=0)
        base = {'pause_resume': {'is_paused': True}, 'print_stats': {'state': 'paused'},
                'gcode_macro M600': m600}
        out = self.render('RESUME', **base)
        self.assertIn('G1 E50 F300', out)
        self.assertIn('G1 E-2.0 F600', out)
        own = {'load_length': 80, 'load_speed': 240, 'antiooze': 1.5}
        out = self.render('RESUME', **dict(base, **{'gcode_macro _UNBOUND_M600_OWN': own}))
        self.assertIn('G1 E80 F240', out)
        self.assertIn('G1 E-1.5 F600', out)
        loaded = dict(m600, stage=1)
        out = self.render('_ARCO_M600_PURGE', **{'gcode_macro M600': loaded, 'gcode_macro _UNBOUND_M600_OWN': own})
        self.assertIn('G1 E30.0 F240', out)
        self.assertIn('G1 E-1.5 F600', out)

    def empty(self, own, state='printing', mode='3'):
        printer = {'toolhead': {'extruder': 'extruder'}, 'extruder': {'temperature': 220.0},
                   'configfile': {'settings': {'extruder': {'min_extrude_temp': 170}}},
                   'print_stats': {'state': state}}
        if own:
            printer['gcode_macro _UNBOUND_FILA_EMPTY_OWN'] = {}
        return self.render('UNBOUND_FILA_EMPTY', {'MODE': mode}, **printer)

    def test_the_owners_empty_toolhead_action_is_called(self):
        self.assertEqual(self.empty(True), ['_UNBOUND_FILA_EMPTY_OWN MODE=3'])
        self.assertEqual(self.empty(True, mode='1'), ['_UNBOUND_FILA_EMPTY_OWN MODE=1'])
        self.assertIn('M600', self.empty(False))                           # without it: the kit's answer
        out = self.empty(True, state='standby')                             # the refusal stays the kit's
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith('RESPOND TYPE=error'))


# ---- 11-K-2: the error clean-up clears the pause flag --------------------------------------------------------------
@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class PrintErrorClearsPause(unittest.TestCase):
    def test_clear_pause_after_off_and_before_the_motors(self):
        env = jinja2.Environment('{%', '%}', '{', '}')
        body = UM.gcode(MACROS)['gcode_macro _UNBOUND_PRINT_ERROR']
        printer = {'gcode_macro GLOBAL_PARAM': UM.GLOBAL, 'toolhead': {'homed_axes': 'xyz'},
                   'gcode_move': {'position': {'z': 10.0}}, 'pause_resume': {'is_paused': True}}
        text = env.from_string(body).render(params={}, printer=printer, action_raise_error=UM.refuse)
        out = [re.split(r'\s[;#]', ' ' + ln)[0].strip() for ln in text.splitlines()]
        out = [ln for ln in out if ln and not ln.startswith('#')]
        self.assertIn('CLEAR_PAUSE', out)
        self.assertLess(out.index('_UNBOUND_END_OFF'), out.index('CLEAR_PAUSE'))
        self.assertLess(out.index('CLEAR_PAUSE'), out.index('M84'))


# ---- 11-K-5: a withdrawn block still on is switched off by the menu --------------------------------------------------
FAKE_WHIPTAIL = r'''#!/bin/bash
# a whiptail that answers the checklist with what is ON already, and No to every question
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  if [ "${args[$i]}" = "--checklist" ]; then
    out=""; j=$((i + 5))
    while [ $j -lt ${#args[@]} ]; do
      [ "${args[$((j + 2))]}" = ON ] && out="$out \"${args[$j]}\""
      j=$((j + 3))
    done
    echo "$out" >&2; exit 0
  fi
done
exit 1
'''


@unittest.skipUnless(POSIX, 'needs bash')
class RetiredBlockSwitchedOff(unittest.TestCase):
    def test_a_withdrawn_block_still_on_is_switched_off_without_other_changes(self):
        d = tempfile.mkdtemp()
        try:
            kit = os.path.join(d, 'kit')
            os.makedirs(os.path.join(kit, 'scripts'))
            for f in ('addon-features.sh', 'addon_features.py'):
                shutil.copy(os.path.join(SCRIPTS, f), os.path.join(kit, 'scripts', f))
            # a merge that leaves the withdrawn block in place (the case the comment of step 0 talks about)
            put(os.path.join(kit, 'scripts', 'addon_merge.py'), 'print("merge left it")\n')
            os.makedirs(os.path.join(kit, 'config', 'templates'))
            shutil.copy(TEMPLATE, os.path.join(kit, 'config', 'templates', 'AddOn.cfg.template'))
            binp = os.path.join(d, 'bin')
            put(os.path.join(binp, 'whiptail'), FAKE_WHIPTAIL)
            os.chmod(os.path.join(binp, 'whiptail'), 0o755)
            addon = os.path.join(d, 'AddOn.cfg')
            put(addon, ADDON_FAN_ON + '\n#@FEAT auto_mode | the old print start\n[gcode_macro OLD_START]\ngcode:\n'
                                      '    M117 old\n#@ENDFEAT\n')
            printer = os.path.join(d, 'printer.cfg')
            put(printer, printer_cfg('[include AddOn.cfg]', PLAIN_OFF))
            env = dict(os.environ, ADDON=addon, PRINTER=printer, PATH=binp + os.pathsep + os.environ['PATH'],
                       HOME=d)
            r = subprocess.run(['bash', os.path.join(kit, 'scripts', 'addon-features.sh')], capture_output=True,
                               text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('withdrawn by the kit', r.stdout)
            self.assertIn('#:off:[gcode_macro OLD_START]', read(addon))
            self.assertIn('\n[temperature_fan board_fan]', read(addon))          # the rest as it was
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
