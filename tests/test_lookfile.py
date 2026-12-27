# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The colour files of the display's designs (arcoscreen/lookfile.py)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arcoscreen import lookfile as lf          # noqa: E402


class LookFileTest(unittest.TestCase):
    def test_every_ready_set_is_a_valid_file_and_reads_back_the_same(self):
        for name, look in lf.SETS.items():
            again, problems = lf.parse(lf.template(look))
            self.assertEqual(problems, [], name)
            self.assertEqual(again, look, name)

    def test_empty_file_is_the_built_in_look(self):
        self.assertEqual(lf.parse(''), (lf.Look(), []))

    def test_one_key_ground_only_keeps_the_tile_text(self):
        look, bad = lf.parse('[tiles]\nmove = #2a3543\nfans = #1f3f47, #22D3EE\n')
        self.assertEqual(bad, [])
        v = look.values()
        self.assertEqual(v['c_g00'], lf.rgb565('#2a3543'))
        self.assertEqual(v['c_s00'], lf.rgb565(lf.STANDARD['c_sk']))
        self.assertEqual((v['c_g01'], v['c_s01']), (lf.rgb565('#1f3f47'), lf.rgb565('#22d3ee')))
        self.assertEqual(v['c_g02'], v['c_ka'])                       # without an entry: the normal key

    def test_print_key_follows_the_main_action(self):
        look, bad = lf.parse('[areas]\nmain_action = #006633\n[text]\nmain_action = #ffffff\n')
        self.assertEqual((look.values()['c_g05'], bad), (lf.rgb565('#006633'), []))
        for design, var in (('unbound', 'n_g05'), ('graphite', 'g_g05')):
            look, bad = lf.parse('[areas]\nmain_action = #006633\n', design)
            self.assertEqual((look.values()[var], bad), (lf.rgb565('#006633'), []))

    def test_a_mistake_keeps_the_built_in_look_and_says_where(self):
        for text, part in (('[tiles]\nmoev = #112233\n', '[tiles] moev'), ('[areas]\nleft = blue\n', '[areas] left'),
                           ('[tile]\n', '[tile]'), ('[look]\nbutton_text = huge\n', 'button_text'),
                           ('[bars]\nshow = on\n', '[bars] show'), ('no section\n', 'cannot be read'),
                           ('[tiles]\nmove = #111111, #222222\n', '[tiles] move'),
                           ('[tiles]\nmove = #111111, #222222, #333333\n', 'has more'),
                           ('[text]\nleft = #222222\n', 'hard to read')):
            look, bad = lf.parse(text)
            self.assertEqual(look, lf.Look(), text)
            self.assertTrue(any(part in b for b in bad), (text, bad))

    def test_bars_off(self):
        v = lf.parse('[bars]\nshow = no\n')[0].values()
        self.assertEqual({v[k] for k in ('c_b1', 'c_b2', 'c_b3', 'c_zs', 'c_fe')}, {v['c_zl']})
        self.assertNotEqual(v['c_pr'], v['c_zl'])                     # the print progress keeps its track

    def test_button_text_size(self):
        for i, size in enumerate(lf.SIZES):
            self.assertEqual(lf.parse('[look]\nbutton_text = %s\n' % size)[0].values()['c_fs'], i)

    def test_every_ready_set_survives_its_own_file(self):
        for design, sets in lf.READY.items():
            for name, look in sets.items():
                self.assertEqual(lf.parse(lf.template(look), design), (look, []), (design, name))
                self.assertEqual(lf.parse(lf.template(look), design)[0].values(), look.values())

    def test_the_macro_and_the_page_know_every_set(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
        with open(os.path.join(root, 'config', 'arcoscreen-theme-painter.cfg'), encoding='utf-8') as f:
            macro = f.read()
        with open(os.path.join(root, 'web', 'theme-painter', 'page.js'), encoding='utf-8') as f:
            page = f.read()
        for design, sets in lf.READY.items():
            self.assertIn("'%s': [%s]" % (design, ', '.join("'%s'" % n for n in sets)), macro)
            for name in sets:
                self.assertIn("%s: T('" % name, page)

    def test_file_is_followed_and_a_set_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'arcoscreen_flexit.cfg')
            f = lf.LookFile(path)
            self.assertFalse(f.load())
            self.assertIsNone(f.write_set('graphite'))
            self.assertTrue(f.changed() and f.load())
            self.assertEqual(f.look, lf.SETS['graphite'])
            self.assertIsNone(f.write_set('graphite'))                # the same text: nothing to keep
            self.assertEqual(f.write_set('plain'), 'arcoscreen_flexit.old1.cfg')
            self.assertEqual(sorted(os.listdir(d)), ['arcoscreen_flexit.cfg', 'arcoscreen_flexit.old1.cfg'])
            with open(path, 'wb') as g:
                g.write(b'[areas]\nleft = \xff\n')
            self.assertTrue(f.load())
            self.assertTrue(f.problems)
            os.remove(path)
            self.assertTrue(f.load())
            self.assertEqual((f.look, f.problems), (lf.Look(), []))

    def test_panel_variable_names_are_unique_and_short(self):
        names = [n for d in lf.DESIGNS.values() for n in d['look']().values()]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(len(n) <= 5 for n in names))

    def test_a_key_of_unbound_lies_on_the_card_until_it_has_a_ground_of_its_own(self):
        for look in lf.READY['unbound'].values():
            v = look.values()
            self.assertEqual({v['n_g%02d' % k] for k, n in enumerate(lf.TILES) if n != 'print'}, {v['n_cc']})
        own = lf.Unbound(None, {'fans': ('#0f766e', '#ffffff', '#bff5ec')}).values()
        self.assertNotEqual(own['n_g%02d' % lf.TILES.index('fans')], own['n_cc'])

    def test_a_key_of_unbound_and_graphite_has_three_colours(self):
        look, bad = lf.parse('[tiles]\nmove = #103050, #ffffff, #ffee00\nfans = #103050\n', 'graphite')
        self.assertEqual(bad, [])
        v = look.values()
        self.assertEqual([v[k] for k in ('g_g00', 'g_s00', 'g_i00')], [lf.rgb565(c) for c in ('#103050', '#ffffff', '#ffee00')])
        self.assertEqual(v['g_i01'], lf.Graphite().values()['g_i01'])  # the symbol keeps its built-in colour
        self.assertTrue(lf.parse('[tiles]\nmove = #103050, #ffffff, #ffee00, #000000\n', 'graphite')[1])
        self.assertTrue(lf.parse('[bars]\nshow = no\n', 'unbound')[1])   # Flexit's alone


if __name__ == '__main__':
    unittest.main()
