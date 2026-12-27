"""klippy-extras/unbound_filament_temp.py (2026-12-25): the load temperatures of the materials in a dialog of Mainsail
and Fluidd, kept in the file the display reads them from."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arcoscreen import ownams, ownpages, ownpanel               # noqa: E402

spec = importlib.util.spec_from_file_location('unbound_filament_temp_test',
                                              os.path.join(ROOT, 'klippy-extras', 'unbound_filament_temp.py'))
ft = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ft)


class Refused(Exception):
    pass


class Gcmd:
    error = Refused

    def __init__(self, said, params):
        self.said, self.params = said, params

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        value = int(self.params.get(name, default))
        if name in self.params and ((minval is not None and value < minval) or (maxval is not None and value > maxval)):
            raise Refused(name)
        return value

    def respond_info(self, text):
        self.said.append(text)


class FilamentTemp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='filtemp_')
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, 'arcoscreen_filament.cfg')
        self.saved, self.ran, self.raw, self.said, self.cmds = {}, [], [], [], {}
        gcode = types.SimpleNamespace(register_command=lambda name, fn, desc=None: self.cmds.__setitem__(name, fn),
                                      respond_raw=self.raw.append, run_script_from_command=self.ran.append)
        objects = {'gcode': gcode, 'save_variables': types.SimpleNamespace(allVariables=self.saved)}
        printer = types.SimpleNamespace(lookup_object=lambda name, default=None: objects.get(name, default),
                                        get_start_args=lambda: {'config_file': os.path.join(self.dir, 'printer.cfg')})
        self.ft = ft.load_config(types.SimpleNamespace(get_printer=lambda: printer))
        self.assertEqual(self.ft.panel, ownpanel.SETTINGS_FILE)
        self.ft.panel = os.path.join(self.dir, 'none', 'ownpanel.json')    # never the one in ~: no display here

    def presets(self, value):
        self.ft.panel = os.path.join(self.dir, 'ownpanel.json')
        with open(self.ft.panel, 'w', encoding='utf-8') as f:
            f.write(value if isinstance(value, str) else json.dumps(value))

    def run_cmd(self, **params):
        del self.raw[:], self.ran[:], self.said[:]
        self.cmds['_UNBOUND_FILAMENT_TEMP'](Gcmd(self.said, {k: str(v) for k, v in params.items()}))
        return '\n'.join(self.raw)

    def write(self, text):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(text)

    def text(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def test_the_dialog(self):
        out = self.run_cmd()
        self.assertFalse(os.path.exists(self.path))                     # only looked at
        self.assertTrue(self.raw[0].startswith('// action:prompt_begin '))
        self.assertEqual(self.raw[-1], '// action:prompt_show')
        self.assertIn('always loads and purges hotter', out)
        self.assertIn('prompt_text PLA · TPU: 230 °C', out)
        self.assertIn('prompt_button -5 °C|_UNBOUND_FILAMENT_TEMP BUTTON=2 TEMP=245|secondary', out)
        self.assertIn('prompt_button +5 °C|_UNBOUND_FILAMENT_TEMP BUTTON=3 TEMP=275|secondary', out)
        self.assertEqual(out.count('button_group_start'), out.count('button_group_end'))
        for line in self.raw:
            self.assertLessEqual(line.count('|'), 2, line)

    def test_the_defaults_are_those_of_the_display(self):
        self.assertEqual(ft.DEFAULTS, list(ownams.TEMP_CHOICES))
        self.assertEqual((ft.LOW, ft.HIGH), (ownams.TEMP_MIN, ownams.TEMP_MAX))
        self.assertEqual(ft.FILE, os.path.basename(ownams.TEMP_FILE))
        self.assertEqual([e[1:] for e in ft.read(ownams.TEMP_FILE_TEXT)], ft.DEFAULTS)

    def test_a_change_is_what_the_display_reads_next(self):
        out = self.run_cmd(BUTTON=2, TEMP=255)
        self.assertIn('prompt_text PETG: 255 °C', out)
        self.assertEqual(ownams.temp_choices(self.path), [(230, 'PLA · TPU'), (255, 'PETG'), (270, 'ABS · ASA · PA')])
        self.assertEqual(self.said, ['PETG: loads at 255 C now (was 250 C)'])

    def test_the_owners_file_keeps_its_other_lines(self):
        self.write('# mine\n[buttons]\n235 = PLA\n# note\n255 °C = PETG / CPE\nhot = x\n400 = y\n275 = ABS\n')
        self.run_cmd(BUTTON=2, TEMP=260)
        self.assertEqual(self.text(), '# mine\n[buttons]\n235 = PLA\n# note\n260 °C = PETG / CPE\nhot = x\n400 = y\n'
                                      '275 = ABS\n')
        self.assertEqual(ownams.temp_choices(self.path), [(235, 'PLA'), (260, 'PETG / CPE'), (275, 'ABS')])
        self.assertEqual(os.listdir(self.dir), ['arcoscreen_filament.cfg'])          # no temporary file left

    def test_two_materials_with_the_same_temperature(self):
        """the display read the file as an ini file: the same key twice, and all buttons were the defaults again"""
        self.write('[buttons]\n245 = PLA\n250 = PETG\n270 = ABS\n')
        self.saved.update(arco_ams_temp1=245, arco_ams_temp2=250)
        self.run_cmd(BUTTON=1, TEMP=250)
        self.assertEqual(ownams.temp_choices(self.path), [(250, 'PLA'), (250, 'PETG'), (270, 'ABS')])
        self.assertEqual(self.ran, ['SAVE_VARIABLE VARIABLE=arco_ams_temp1 VALUE=250'])
        self.saved.update(arco_ams_temp1=250)
        self.run_cmd(BUTTON=1, TEMP=245)                                # which slot holds which is not known any more
        self.assertEqual(self.ran, [])

    def test_the_slots_of_the_material_follow(self):
        self.saved.update(arco_ams_temp1=250, arco_ams_temp2=230, arco_ams_temp3=250.0, arco_ams_temp4='x', other=250)
        self.run_cmd(BUTTON=2, TEMP=245)
        self.assertEqual(self.ran, ['SAVE_VARIABLE VARIABLE=arco_ams_temp1 VALUE=245',
                                    'SAVE_VARIABLE VARIABLE=arco_ams_temp3 VALUE=245'])

    def display_takes(self, presets):
        """the temperatures of the display's own buttons for this file (ownams.load_choices)"""
        s = types.SimpleNamespace(settings={'presets_n': presets} if presets else {}, temp_file=self.path)
        s.temp_presets = lambda k: ownpages.PagesMixin.temp_presets(s, k)
        return [t for t, _ in ownams.AmsMixin.load_choices(s)]

    def test_the_dialog_shows_what_the_display_takes(self):
        """the display loads at least 10 C above its nozzle preset: 245 in the dialog stayed 250 on the display"""
        self.assertEqual((ft.PRESETS, ft.PRESET_RANGE),
                         (ownpages.PRESET_DEFAULTS['n'], ownpages.PRESET_RANGE['n']))
        for presets in (None, [200, 250, 290], [215, 'x'], [100, 240, 260], []):
            self.write('[buttons]\n225 = PLA\n245 = PETG\n290 = ABS\n')
            self.presets({'presets_n': presets} if presets is not None else {})
            out = self.run_cmd()
            for name, t in zip(('PLA', 'PETG', 'ABS'), self.display_takes(presets)):
                self.assertIn('prompt_text %s: %d °C' % (name, t), out, presets)

    def test_not_below_the_preset_of_the_display(self):
        self.presets({'presets_n': [220, 230, 260]})
        out = self.run_cmd()
        self.assertIn('PLA · TPU: 230 °C (lowest)', out)
        self.assertNotIn('BUTTON=1 TEMP=225', out)                      # no button that does nothing
        self.assertIn('BUTTON=2 TEMP=245', out)
        self.saved.update(arco_ams_temp2=250)
        self.run_cmd(BUTTON=2, TEMP=235)
        self.assertIn('not below 240 C', self.said[0])
        self.assertEqual(ownams.temp_choices(self.path)[1], (240, 'PETG'))
        self.assertEqual(self.ran, ['SAVE_VARIABLE VARIABLE=arco_ams_temp2 VALUE=240'])
        for broken in ('', '[1, 2]', '{"presets_n": 5}'):               # never an error for a settings file it cannot read
            self.presets(broken)
            self.assertIn('PETG', self.run_cmd())

    def test_limits_and_defaults(self):
        for params in ({'BUTTON': 4, 'TEMP': 230}, {'BUTTON': 0, 'TEMP': 230}, {'BUTTON': 1, 'TEMP': 169},
                       {'BUTTON': 1, 'TEMP': 301}):
            with self.assertRaises(Refused):
                self.run_cmd(**params)
        self.assertFalse(os.path.exists(self.path))
        out = self.run_cmd(BUTTON=3, TEMP=300)
        self.assertIn('BUTTON=3 TEMP=295|', out)
        self.assertNotIn('+5 °C|_UNBOUND_FILAMENT_TEMP BUTTON=3', out)
        self.run_cmd(RESET=1)
        self.assertEqual(ownams.temp_choices(self.path), ft.DEFAULTS)

    def test_an_unusable_file_shows_the_defaults(self):
        for text in ('', 'nonsense', '[buttons]\n', '230 = PLA\n'):
            self.write(text)
            self.assertIn('PETG: 250 °C', self.run_cmd())


if __name__ == '__main__':
    unittest.main()
