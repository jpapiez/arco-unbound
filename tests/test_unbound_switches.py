"""klippy-extras/unbound_switches.py (2026-12-23): on/off settings as switches in Mainsail and Fluidd, kept across
restarts; and the two of the kit, clean_before_mesh and wipe_after_print, both off until the owner switches them on."""
import importlib
import os
import re
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load():
    """as Klipper loads it: a module of the package `extras`"""
    pkg = types.ModuleType('kitextras')
    pkg.__path__ = [os.path.join(ROOT, 'klippy-extras')]
    sys.modules['kitextras'] = pkg
    return importlib.import_module('kitextras.unbound_switches')


class Printer:
    """the printer, its reactor (callbacks wait in `later`), gcode, pins and save_variables in one"""
    config_error = ValueError
    NOW = 0.

    def __init__(self, saved=None, store=True):
        self.saved, self.store = dict(saved or {}), store
        self.ran, self.said, self.later, self.events, self.chip = [], [], [], {}, None

    def lookup_object(self, name, default=None):
        if name == 'save_variables':
            return types.SimpleNamespace(allVariables=self.saved) if self.store else None
        return self if name in ('gcode', 'pins') else default

    def get_reactor(self):
        return self

    def register_chip(self, name, chip):
        self.chip = (name, chip)

    def register_event_handler(self, name, cb):
        self.events[name] = cb

    def register_callback(self, cb, when=0.):
        self.later.append(cb)

    def monotonic(self):
        return 100.

    def respond_info(self, text):
        self.said.append(text)

    def run_script(self, script):
        self.ran.append(script)
        m = re.match(r'SET_PIN PIN=(\w+) VALUE=(\d)', script)
        if m:
            self.sw.pins[m.group(1)].set_digital(0., int(m.group(2)))
        m = re.match(r'SAVE_VARIABLE VARIABLE=(\w+) VALUE=(\d)', script)
        if m:
            self.saved[m.group(1)] = int(m.group(2))

    def settle(self):
        while self.later:
            self.later.pop(0)(0.)


def start(saved=None, store=True, names=('one', 'two')):
    p = Printer(saved, store)
    p.sw = load().UnboundSwitches(types.SimpleNamespace(get_printer=lambda: p))
    for n in names:
        p.sw.setup_pin('digital_out', {'pin': n}).setup_start_value(0., 0.)
    p.events['klippy:ready']()
    p.settle()
    return p


class Switches(unittest.TestCase):
    def test_off_without_a_saved_position(self):
        p = start()
        self.assertEqual((p.sw.get_status(), p.ran), ({'one': 0, 'two': 0}, []))

    def test_a_flip_is_kept_and_said_once(self):
        p = start()
        p.sw.pins['two'].set_digital(0., 1)
        p.settle()
        self.assertEqual(p.sw.get_status(), {'one': 0, 'two': 1})
        self.assertEqual((p.ran, p.said), (['SAVE_VARIABLE VARIABLE=unbound_two VALUE=1'], ['Two: on']))

    def test_the_saved_position_is_back_after_a_restart(self):
        p = start({'unbound_one': 1})
        self.assertEqual(p.sw.get_status(), {'one': 1, 'two': 0})
        self.assertEqual((p.ran, p.said), (['SET_PIN PIN=one VALUE=1'], []))        # the switch follows, nothing saved again

    def test_without_save_variables_it_says_so(self):
        p = start(store=False)
        p.sw.pins['one'].set_digital(0., 1)
        p.settle()
        self.assertEqual(p.ran, [])
        self.assertIn('until the next restart', p.said[0])

    def test_wrong_pins_are_refused(self):
        p = start()
        for kind, name in (('digital_out', 'one'), ('digital_out', 'Bad-Name'), ('endstop', 'three')):
            with self.assertRaises(ValueError):
                p.sw.setup_pin(kind, {'pin': name})


class Config(unittest.TestCase):
    def test_the_two_switches_are_there_and_off(self):
        with open(os.path.join(ROOT, 'config', 'unbound_macro.cfg'), encoding='utf-8') as fh:
            text = fh.read()
        for name in ('clean_before_mesh', 'wipe_after_print'):
            m = re.search(r'^\[output_pin %s\]\npin: unbound_switches:%s\nvalue: 0$' % (name, name), text, re.M)
            self.assertTrue(m, name)
            self.assertLess(text.index('\n[unbound_switches]'), m.start())


if __name__ == '__main__':
    unittest.main()
