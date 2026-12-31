"""docs/MACROS.md names every macro, AddOn feature, switch and AMS command of the kit, its pictures and links exist, and
every macro meant as a button is in a group of Mainsail and Fluidd (NOZZLE_CLEAN and FILAMENT_TEMP were in none).

Copyright (C) 2026  Arco Unbound contributors -- AGPL-3.0, see LICENSE.

py -3 -m pytest tests/test_macro_guide.py"""
import glob
import importlib.util
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, 'docs')
# no button on purpose: called by the slicer, by another macro or by the driver, or only a store of values
NO_BUTTON = {'GLOBAL_PARAM', 'START_PRINT', 'PRINT_END', 'UNBOUND_PRINT_START', 'UNBOUND_SPOOLCHANGE',
             'UNBOUND_HEAT_SOAK', 'UNBOUND_Z_OFFSET_PICK', 'UNBOUND_SCREEN_TEXTS_EXPORT',
             'UNBOUND_SCREEN_TEXTS_RELOAD', 'M106', 'M107', 'M109', 'M190', 'M18', 'SAVE_CONFIG', 'PG28', 'PG103',
             'PG104', 'PG109', 'PRZ_WAITINGAREA', 'PRZ_CUT_WAITINGAREA', 'PRZ_WIPEMOUTH', 'PHROZEN_AMS_START',
             'PHROZEN_TOOLCHANGE'}


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def macros(files):
    return {n for f in files for n in re.findall(r'^\[gcode_macro ([^_\]][^\]]*)\]', read(f), re.M)}


class MacroGuide(unittest.TestCase):
    def setUp(self):
        self.text = read(os.path.join(DOCS, 'MACROS.md'))
        self.printer = glob.glob(os.path.join(ROOT, 'config', '*.cfg')) + [
            os.path.join(ROOT, 'config', 'templates', 'AddOn.cfg.template')]
        self.all = self.printer + glob.glob(os.path.join(ROOT, 'config', 'templates', '*.template'))

    def named(self, name):
        return re.search(r'`%s\b' % re.escape(name), self.text)

    def test_every_macro(self):
        found = macros(self.all)
        self.assertGreater(len(found), 50)
        self.assertEqual({n for n in found if not self.named(n)}, set())

    def test_every_ams_command(self):
        src = read(os.path.join(ROOT, 'klippy-extras', 'arco_ams', '__init__.py'))
        found = set(re.findall(r'def cmd_(ARCO_AMS_\w+|P114|PRZ_ADC)\(', src))
        self.assertGreater(len(found), 12)
        self.assertEqual({n for n in found if not self.named(n)}, set())

    def test_every_addon_feature(self):
        found = set(re.findall(r'^#@FEAT (\w+)', read(self.printer[-1]), re.M))
        self.assertGreater(len(found), 15)
        self.assertEqual({n for n in found if not self.named(n)}, set())

    def test_every_switch(self):
        for name in re.findall(r'^\[output_pin (\w+)\]\npin: (?:unbound_|arco:)', ''.join(map(read, self.printer)), re.M):
            self.assertIn('**%s**' % name.replace('_', ' ').lower(), self.text.lower())

    def test_every_button_has_a_group(self):
        spec = importlib.util.spec_from_file_location('groups', os.path.join(ROOT, 'scripts', 'apply-macro-groups.py'))
        g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(g)
        placed = {m for _, members in g.GROUPS for m, _ in members}
        self.assertEqual(macros(self.printer) - placed - set(g.UNGROUPED) - NO_BUTTON, set())

    def test_pictures_and_links(self):
        used = re.findall(r'<img src="\.\./assets/([^"]+)" alt="[^"]+"', self.text)
        self.assertEqual(self.text.count('<img '), len(used))
        for src in used:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, 'assets', src)), src)
        self.assertEqual(sorted(s[7:] for s in used if s.startswith('macros/')),
                         sorted(os.listdir(os.path.join(ROOT, 'assets', 'macros'))))
        anchors = set(re.findall(r'<a id="([^"]+)"', self.text))
        for link in re.findall(r'\]\(([^)\s]+)\)', self.text):
            path, _, anchor = link.partition('#')
            self.assertTrue(link.startswith('https://') or (os.path.exists(os.path.join(DOCS, path)) if path else anchor in anchors), link)


if __name__ == '__main__':
    unittest.main()
