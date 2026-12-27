"""The display's privacy setting follows the system's real state: the helper's "status" (no sudo) is read at the
service start and before the System button asks, so a mode switched off without the display (a rescue file on a
USB stick) is not shown as on any more. Without the helper the setting stays what it was.
py -m pytest tests/test_privacy_state.py"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpages                                 # noqa: E402
from test_ownpanel import drain, make_screen, run, settle                # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.helper = os.path.join(self.tmp, 'arco-privacy')
        with open(self.helper, 'w') as f:
            f.write('#!/bin/sh\n')
        self.real = 'off'                    # what the helper's status answers
        self.calls = []
        for attr, new in (('PRIVACY_PATH', self.helper), ('PRIVACY_STATUS', [self.helper, 'status'])):
            p = mock.patch.object(ownpages, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def runner(self, args, timeout=45):
        self.calls.append(list(args))

        async def answer():
            if args[-1] == 'status':
                return (0, self.real + '\n', '') if self.real else (1, '', 'boom')
            return 0, '', ''
        return answer()

    def screen(self, remembered):
        s, panel, _, _ = make_screen(self.tmp)
        s.settings.set('privacy', remembered)
        s.cmd = self.runner
        return s, panel

    def title(self, panel):
        return panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"')


class Start(Base):
    def test_the_start_reads_the_real_state(self):
        s, panel = self.screen(True)
        run(s.privacy_sync())
        self.assertFalse(s.settings.get('privacy'))
        self.assertIn([self.helper, 'status'], self.calls)             # straight, no sudo
        self.assertNotIn('sudo', [a for c in self.calls for a in c])

    def test_the_start_spawns_the_check_when_the_helper_is_there(self):
        seen = []
        with mock.patch.object(ownpages.PagesMixin, 'privacy_sync', lambda self: seen.append(1) or asyncio.sleep(0)):
            s, _ = self.screen(True)
            settle()
        self.assertEqual(seen, [1])

    def test_on_in_the_system_is_taken_over_too(self):
        self.real = 'on'
        s, _ = self.screen(False)
        run(s.privacy_sync())
        self.assertTrue(s.settings.get('privacy'))

    def test_no_clear_answer_keeps_the_setting(self):
        for real in (None, 'maybe'):
            self.real = real
            s, _ = self.screen(True)
            self.assertIsNone(run(s.privacy_sync()))
            self.assertTrue(s.settings.get('privacy'))

    def test_without_the_helper_nothing_is_asked(self):
        os.remove(self.helper)
        s, _ = self.screen(True)
        self.assertIsNone(run(s.privacy_sync()))
        self.assertTrue(s.settings.get('privacy'))
        self.assertEqual(self.calls, [])

    def test_the_system_page_is_drawn_again(self):
        s, panel = self.screen(True)
        panel.page_detected(own_hmi.PAGES['system'])
        drain(panel)
        run(s.privacy_sync())
        out = drain(panel)
        self.assertIn('page system', out)
        self.assertNotIn('b_privacy.picc=b_privacy.picc2', out)         # the button no longer pressed


class Button(Base):
    def test_switched_off_elsewhere_the_button_offers_on(self):
        s, panel = self.screen(True)
        panel.page_detected(own_hmi.PAGES['system'])
        s.handle('system:privacy')
        settle()
        self.assertEqual(self.title(panel), 'Switch on the privacy mode?')
        s.handle('confirm:yes')
        settle()
        self.assertIn(['sudo', '-n', '/usr/local/sbin/arco-privacy', 'on'], self.calls)
        self.assertTrue(s.settings.get('privacy'))

    def test_without_the_helper_the_button_works_as_before(self):
        os.remove(self.helper)
        s, panel = self.screen(True)
        self.assertIsNone(run(s.privacy_actual()))                       # nothing to read: the setting stays
        panel.page_detected(own_hmi.PAGES['system'])
        s.handle('system:privacy')                                       # and the question comes at once
        self.assertEqual(self.title(panel), 'Switch off the privacy mode?')
        self.assertEqual(self.calls, [])

    def test_a_failed_switch_leaves_the_real_state(self):
        s, panel = self.screen(False)

        async def refuse(args, timeout=45):
            self.calls.append(list(args))
            if args[-1] == 'status':
                return 0, 'off\n', ''
            return 1, '', 'arco-privacy: could not write\n'
        s.cmd = refuse
        panel.page_detected(own_hmi.PAGES['system'])
        s.handle('system:privacy')
        settle()
        s.handle('confirm:yes')
        settle()
        self.assertEqual(self.title(panel), 'Privacy mode not switched')
        self.assertFalse(s.settings.get('privacy'))
        # read at the start, before the question, and after the failed switch
        self.assertEqual(sum(1 for c in self.calls if c[-1] == 'status'), 3)


if __name__ == '__main__':
    unittest.main()
