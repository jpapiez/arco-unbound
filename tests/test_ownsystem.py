"""Offline tests for the system page's version lines (arcoscreen/ownsystem.py).   py tests/test_ownsystem.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import updatepkg                               # noqa: E402
from test_ownpanel import make_screen, run                     # noqa: E402


class KitVersion(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.s, self.panel, _, _ = make_screen(tempfile.mkdtemp())
        self.s.wifi.refresh_status = self.nothing
        self.real = updatepkg.detect_unbound
        updatepkg.detect_unbound = lambda: '1.0.7'

    def tearDown(self):
        updatepkg.detect_unbound = self.real

    async def nothing(self):
        return None

    def test_private_repository_shows_the_version_file(self):
        """field report, 2026-11-26: the update manager says "?" while the repository is private; the page showed no kit
        version, only the display's 0.6.9, and nobody could tell whether 1.0.7 had arrived"""
        self.s.mr.version_info = {'arco-unbound': {'version': '?'}, 'klipper': {'version': 'v0.14.0-1'}}
        run(self.s.system_info())
        self.assertEqual(self.panel.desired[('system', 't_v2', 'txt')], '"1.0.7"')
        self.assertEqual(self.panel.desired[('system', 't_v3', 'txt')], '"v0.14.0-1"')

    def test_a_known_version_stays(self):
        self.s.mr.version_info = {'arco-unbound': {'version': 'v1.0.7-0-g6655a45'}}
        run(self.s.system_info())
        self.assertEqual(self.panel.desired[('system', 't_v2', 'txt')], '"v1.0.7-0-g6655a45"')


if __name__ == '__main__':
    unittest.main()
