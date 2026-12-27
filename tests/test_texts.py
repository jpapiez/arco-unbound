"""Offline tests for the own display texts (arcoscreen/texts.py and its use in ownpanel).   py tests/test_texts.py"""
import asyncio
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, texts      # noqa: E402
from test_ownpanel import drain, make_screen, settle  # noqa: E402

LANGS = ['de', 'en', 'zh_hans', 'zh_hant']
MSG = {'hello': ('Hallo', 'Hello', '你好', '你好'),
       'fin': ('%s\rDauer %s · %.1f m', '%s\rtime %s · %.1f m', '%s\r%s %.1f', '%s\r%s %.1f'),
       'count': ('%d Dateien', '%d files', '%d 个', '%d 個')}


class Parse(unittest.TestCase):
    def test_sections_keys_and_breaks(self):
        o, p = texts.parse('# c\n[de]\nhello = Moin\nfin = %s\\nZeit %s · %.1f m\n[en]\nhello=Hi there\n',
                           MSG, LANGS)
        self.assertEqual(p, [])
        self.assertEqual(o['de']['hello'], 'Moin')
        self.assertEqual(o['de']['fin'], '%s\rZeit %s · %.1f m')
        self.assertEqual(o['en']['hello'], 'Hi there')

    def test_wrong_placeholders_are_skipped(self):
        o, p = texts.parse('[de]\ncount = viele Dateien\nfin = %d %s %s\n', MSG, LANGS)
        self.assertEqual(o, {})
        self.assertEqual(len(p), 2)
        self.assertIn('%d', p[0])

    def test_unknown_things_reported(self):
        o, p = texts.parse('hello = x\n[fr]\nhello = salut\n[de]\nnope = x\njunk line\n', MSG, LANGS)
        self.assertEqual(o, {})
        self.assertEqual(len(p), 5)        # also the line inside [fr]

    def test_percent_sign_kept(self):
        msg = {'v': ('%.1f %%', '%.1f %%', '%.1f %%', '%.1f %%')}
        o, p = texts.parse('[de]\nv = %.1f Prozent\n', msg, LANGS)
        self.assertEqual(o['de']['v'], '%.1f Prozent')

    def test_template_round_trip(self):
        own = {'de': {'hello': 'Moin'}}
        t = texts.template(MSG, LANGS, own)
        self.assertIn('# hello = Hallo\nhello = Moin', t)
        o, p = texts.parse(t, MSG, LANGS)
        self.assertEqual(p, [])
        self.assertEqual(o['de']['hello'], 'Moin')
        self.assertEqual(o['de']['fin'], MSG['fin'][0])
        self.assertEqual(o['zh_hant']['hello'], '你好')

    def test_escape(self):
        self.assertEqual(texts.unescape(texts.escape('a\rb\\c')), 'a\rb\\c')


class File(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, 'arcoscreen_texts.cfg')
        self.t = texts.Texts(self.path, MSG, LANGS)

    def test_missing_file(self):
        self.assertFalse(self.t.load())
        self.assertIsNone(self.t.get('de', 'hello'))
        self.assertFalse(self.t.changed())

    def test_change_detected(self):
        self.t.load()
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('[de]\nhello = Servus\n')
        self.assertTrue(self.t.changed())
        self.assertTrue(self.t.load())
        self.assertEqual(self.t.get('de', 'hello'), 'Servus')
        self.assertFalse(self.t.changed())

    def test_export_new_then_all(self):
        self.assertEqual(self.t.export(), self.path)
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(self.t.export(), self.path[:-4] + '.all.cfg')


class Screen(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.settings.set('lang', 'de')
        self.path = os.path.join(self.tmp, 'arcoscreen_texts.cfg')

    def write(self, content):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(content)
        t = time.time() + 5                       # a new mtime even on coarse file systems
        os.utime(self.path, (t, t))

    def test_override_used_and_original_back(self):
        self.write('[de]\npr_pause = Anhalten\n')
        self.s.texts.load()
        self.assertEqual(self.s.msg('pr_pause'), 'Anhalten')
        self.s.settings.set('lang', 'en')
        self.assertEqual(self.s.msg('pr_pause'), 'Pause')     # other languages untouched
        self.s.settings.set('lang', 'de')
        os.remove(self.path)
        self.s.texts.load()
        self.assertEqual(self.s.msg('pr_pause'), 'Pause')

    def test_poll_picks_up_a_change_and_reopens_the_page(self):
        self.panel.page_detected(own_hmi.PAGES['settings'])
        drain(self.panel)
        self.write('[de]\npr_pause = Anhalten\n')
        self.assertTrue(self.s.texts.changed())
        self.assertTrue(self.s.texts.load())
        self.s.texts_applied()
        self.assertIn('page settings', drain(self.panel))

    def test_not_while_a_dialog_is_up(self):
        self.s.confirm('t', 'b')
        drain(self.panel)
        self.s.texts_applied()
        self.assertNotIn('page confirm', drain(self.panel))

    def test_macro_lines(self):
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-texts export'])
        settle()
        self.assertTrue(os.path.exists(self.path))
        replies = [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']
        self.assertTrue(replies and 'arcoscreen_texts.cfg' in replies[-1])
        with open(self.path, encoding='utf-8') as f:
            content = f.read().replace('pr_pause = Pause', 'pr_pause = Halt').replace(
                'f_count = %d Dateien', 'f_count = viele')
        self.write(content)
        self.s.on_notify('notify_gcode_response', ['arcoscreen-texts reload'])
        settle()
        self.assertEqual(self.s.msg('pr_pause'), 'Halt')
        replies = [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']
        self.assertIn('skipped', replies[-1])

    def test_own_reply_does_not_trigger(self):
        self.s.on_notify('notify_gcode_response', ['arcoscreen: texts written to arcoscreen_texts.cfg'])
        settle()
        self.assertFalse(os.path.exists(self.path))

    def test_every_message_has_valid_placeholders_in_all_languages(self):
        for key, vals in ownpanel.MSG.items():
            ref = texts.placeholders(vals[1])
            for v in vals:
                self.assertEqual(texts.placeholders(v), ref, key)


if __name__ == '__main__':
    unittest.main()
