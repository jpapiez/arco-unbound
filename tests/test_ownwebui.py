"""Offline tests for the display language in Mainsail and Fluidd (arcoscreen/ownwebui.py).   py tests/test_ownwebui.py"""
import asyncio
import logging
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import countries, ownwebui                # noqa: E402
from test_ownpanel import make_screen, settle             # noqa: E402

M_KEY, F_KEY = ('mainsail', 'general.language'), ('fluidd', 'uiSettings.general.locale')


class WebUiLang(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.s, self.panel, _, _ = make_screen(tempfile.mkdtemp())
        self.db, self.posts = {}, []

        async def call(method, params=None, timeout=10):
            if method == 'server.database.get_item':
                k = (params['namespace'], params['key'])
                if k not in self.db:
                    raise RuntimeError("Key '%s' in namespace '%s' not found" % (params['key'], params['namespace']))
                return {'value': self.db[k]}
            if method == 'server.database.post_item':
                k = (params['namespace'], params['key'])
                self.db[k] = params['value']
                self.posts.append((k, params['value']))
                return {}
            return {}
        self.s.mr.call = call

    def lang(self, code):
        self.s.handle('lang:%s' % code)                    # the setup's language page
        settle()

    def test_setup_language_goes_to_both(self):
        self.lang('de')
        self.assertEqual(self.db, {M_KEY: 'de', F_KEY: 'de'})
        self.lang('zh_hant')                                 # the codes of each interface
        self.assertEqual(self.db, {M_KEY: 'zh_TW', F_KEY: 'zh-HK'})
        self.lang('zh_hans')
        self.assertEqual(self.db, {M_KEY: 'zh', F_KEY: 'zh-CN'})
        self.assertEqual(self.s.settings.get('webui_lang'), {'mainsail': 'zh', 'fluidd': 'zh-CN'})

    def test_a_language_the_interface_does_not_have_becomes_english(self):
        with mock.patch.dict(ownwebui.WEBUI_LANGS, fluidd=(F_KEY[1], {'de': 'de', 'en': 'en'})):
            self.lang('fr')
        self.assertEqual(self.db, {M_KEY: 'fr', F_KEY: 'en'})

    def test_every_language_of_the_display_is_in_both(self):
        for _, codes in ownwebui.WEBUI_LANGS.values():
            self.assertEqual(set(codes), {row if isinstance(row, str) else row[0] for row in countries.LANGS})

    def test_a_language_chosen_in_the_web_interface_stays(self):
        self.lang('de')
        self.db[M_KEY] = 'fr'                                # the owner switched Mainsail to French
        self.lang('es')
        self.assertEqual(self.db[M_KEY], 'fr')               # left alone
        self.assertEqual(self.db[F_KEY], 'es')               # Fluidd still followed the display

    def test_fluidd_browser_default_counts_as_unset(self):
        self.db[F_KEY] = 'default'
        self.db[M_KEY] = 'it'                                # set before, not by the display
        self.lang('fr')
        self.assertEqual(self.db, {M_KEY: 'it', F_KEY: 'fr'})

    def test_settings_slider_and_connect(self):
        self.s.settings.set('lang', 'es')                   # chosen before this existed
        self.s.spawn(self.s.webui_lang_sync())              # as on_connect does
        settle()
        self.assertEqual(self.db, {M_KEY: 'es', F_KEY: 'es'})
        self.s.lang_from_panel(0)                            # settings page: Deutsch
        settle()
        self.assertEqual(self.db, {M_KEY: 'de', F_KEY: 'de'})
        n = len(self.posts)
        self.s.spawn(self.s.webui_lang_sync())              # nothing changed: nothing written
        settle()
        self.assertEqual(len(self.posts), n)

    def test_moonraker_trouble_changes_nothing(self):
        async def broken(method, params=None, timeout=10):
            raise RuntimeError('connection lost')
        self.s.mr.call = broken
        self.lang('de')
        self.assertFalse(self.s.settings.get('webui_lang'))


if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
