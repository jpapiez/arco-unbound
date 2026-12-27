"""klippy-extras/unbound_zsave.py with a fake Klipper: the Z-offset save of Mainsail and Fluidd
(Z_OFFSET_APPLY_ENDSTOP) goes to [probe] z_offset when Z homes on the probe's own pin, and Klipper's command
stays untouched everywhere else (2026-12-03: a save landed in position_endstop, which the mesh of every print
cancels)."""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('unbound_zsave',
                                              os.path.join(HERE, '..', 'klippy-extras', 'unbound_zsave.py'))
zsave = importlib.util.module_from_spec(spec)
spec.loader.exec_module(zsave)

SENTINEL = object()


class Section:
    def __init__(self, values):
        self.values = values

    def get(self, option, default=SENTINEL, note_valid=True):
        if option in self.values:
            return self.values[option]
        if default is SENTINEL:
            raise KeyError(option)
        return default


class GCode:
    """mirrors klippy/gcode.py register_command: func None removes the command and returns the old handler,
    registering a name that is still there is a config error"""

    def __init__(self):
        self.handlers = {}
        self.scripts = []

    def register_command(self, cmd, func, when_not_ready=False, desc=None):
        if func is None:
            return self.handlers.pop(cmd, None)
        if cmd in self.handlers:
            raise RuntimeError('gcode command %s already registered' % cmd)
        self.handlers[cmd] = func

    def run_script_from_command(self, script):
        self.scripts.append(script)


class GCmd:
    def __init__(self):
        self.said = []

    def respond_info(self, msg, log=True):
        self.said.append(msg)


class Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=SENTINEL):
        if name in self.objects:
            return self.objects[name]
        if default is SENTINEL:
            raise KeyError(name)
        return default

    def connect(self):
        for cb in self.handlers.get('klippy:connect', []):
            cb()


class Config:
    def __init__(self, printer, sections):
        self.printer = printer
        self.sections = sections

    def get_printer(self):
        return self.printer

    def has_section(self, name):
        return name in self.sections

    def getsection(self, name):
        return Section(self.sections[name])


def rig(probe_pin='!PB9', z_pin='!PB9', with_probe=True, klipper_cmd=True):
    gcode = GCode()

    def klipper_apply_endstop(gcmd):
        gcode.scripts.append('KLIPPER_ENDSTOP')
    if klipper_cmd:
        gcode.register_command('Z_OFFSET_APPLY_ENDSTOP', klipper_apply_endstop)
    objects = {'gcode': gcode}
    sections = {'stepper_z': {'endstop_pin': z_pin}}
    if with_probe:
        objects['probe'] = object()
        sections['probe'] = {'pin': probe_pin}
    printer = Printer(objects)
    mod = zsave.load_config(Config(printer, sections))
    printer.connect()
    return mod, gcode


class TestZSave(unittest.TestCase):
    def test_same_pin_saves_to_the_probe(self):
        mod, gcode = rig()
        self.assertTrue(mod.get_status()['active'])
        gcmd = GCmd()
        gcode.handlers['Z_OFFSET_APPLY_ENDSTOP'](gcmd)
        self.assertEqual(gcode.scripts, ['Z_OFFSET_APPLY_PROBE'])
        self.assertIn('[probe] z_offset', gcmd.said[0])

    def test_marks_and_spaces_do_not_matter(self):
        mod, _ = rig(probe_pin='^!PB9', z_pin=' !pb9 ')
        self.assertTrue(mod.get_status()['active'])

    def test_separate_z_switch_keeps_klippers_command(self):
        mod, gcode = rig(probe_pin='!PB9', z_pin='PA1')
        self.assertFalse(mod.get_status()['active'])
        gcode.handlers['Z_OFFSET_APPLY_ENDSTOP'](GCmd())
        self.assertEqual(gcode.scripts, ['KLIPPER_ENDSTOP'])

    def test_no_probe_keeps_klippers_command(self):
        mod, gcode = rig(with_probe=False)
        self.assertFalse(mod.get_status()['active'])
        self.assertIn('Z_OFFSET_APPLY_ENDSTOP', gcode.handlers)

    def test_virtual_endstop_without_the_command_registers_nothing(self):
        # Z on probe:z_virtual_endstop: Klipper registers no Z_OFFSET_APPLY_ENDSTOP (no position_endstop)
        mod, gcode = rig(z_pin='probe:z_virtual_endstop', klipper_cmd=False)
        self.assertFalse(mod.get_status()['active'])
        self.assertNotIn('Z_OFFSET_APPLY_ENDSTOP', gcode.handlers)

    def test_same_pin_but_command_missing_registers_nothing(self):
        mod, gcode = rig(klipper_cmd=False)
        self.assertFalse(mod.get_status()['active'])
        self.assertNotIn('Z_OFFSET_APPLY_ENDSTOP', gcode.handlers)

    def test_config_declares_the_section(self):
        with open(os.path.join(HERE, '..', 'config', 'unbound_macro.cfg'), encoding='utf-8') as f:
            self.assertIn('\n[unbound_zsave]\n', f.read())


if __name__ == '__main__':
    unittest.main()
