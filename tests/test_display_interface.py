"""display-interface/interface.json is the editable source of arcoscreen/own_hmi.py: the two must agree, and the
description must be complete enough for a host of its own.   py tests/test_display_interface.py"""
import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
spec = importlib.util.spec_from_file_location('gen_own_hmi', os.path.join(ROOT, 'tools', 'gen_own_hmi.py'))
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

from arcoscreen import own_hmi        # noqa: E402


class Interface(unittest.TestCase):
    def setUp(self):
        self.iface = gen.load()

    def test_own_hmi_is_what_interface_json_gives(self):
        with open(gen.OUT, encoding='utf-8') as f:
            self.assertEqual(f.read(), gen.render(self.iface),
                             'arcoscreen/own_hmi.py differs: edit display-interface/interface.json and run '
                             'tools/gen_own_hmi.py')

    def test_every_page_and_component_is_described(self):
        self.assertEqual(list(own_hmi.PAGES), self.iface['pages'])
        for page, comps in own_hmi.OBJECTS.items():
            self.assertEqual(set(comps), set(self.iface['objects'][page]), page)

    def test_events_name_known_pages_and_components(self):
        events = self.iface['events']
        self.assertGreater(len(events), 100)
        for key, texts in events.items():
            parts = key.split('.')                 # page.preinit / page.component.event
            self.assertIn(parts[0], self.iface['pages'], key)
            if len(parts) == 3:
                self.assertIn(parts[1], self.iface['objects'][parts[0]], key)
            for text in texts if isinstance(texts, list) else [texts]:
                self.assertTrue(text.startswith('@') and ':' in text, (key, text))

    def test_the_version_variable_is_there(self):
        self.assertEqual(self.iface['objects']['boot']['va_ver'], {'type': 'variable', 'global': True})

    def test_nothing_private_in_it(self):
        with open(gen.SRC, encoding='utf-8') as f:
            text = f.read()
        for word in ('E:\\\\', 'C:\\\\', '/home/', '.HMI', 'gen_art', 'Windows'):
            self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
