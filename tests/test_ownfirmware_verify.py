"""The automatic display flash (arcoscreen/ownfirmware.py): an upload counts only once the panel reports the kit's
version after its restart, and every automatic start -- an interrupted flash, a fresh install, the installer's
"install it anyway" -- shares one bounded attempt counter.   py -m pytest tests/test_ownfirmware_verify.py"""
import asyncio
import os
import re
import tempfile
import unittest

from arcoscreen import own_hmi, ownfirmware, textfit   # noqa: E402
from arcoscreen.countries import LANGS                 # noqa: E402
from test_ownpanel import make_screen, run   # noqa: E402  (tests/conftest.py puts the repo on sys.path)

WANT = '0.6.0'


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.flashed = []
        self.should_fail = False
        self.s, self.panel, _, self.uart = make_screen(self.tmp, flasher=self.flash)
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw)
        with open(os.path.join(fw, 'arco-unbound.tft'), 'wb') as f:
            f.write(b'x' * 64)
        with open(os.path.join(fw, 'VERSION'), 'w') as f:
            f.write(WANT + '\n')
        self.s.FW_DIR = fw
        self.tft = os.path.join(fw, 'arco-unbound.tft')
        self.answer = None           # what the panel says now (None: nothing)
        self.after = WANT            # what it says once an upload went through
        self.asked = []
        self.confirms = []
        self.scripts = []
        self.naps = []

        async def ask(expr, timeout=3.0):
            self.asked.append(expr)
            return self.answer
        self.s.ask_panel = ask
        self.s.confirm = lambda title, body, **kw: self.confirms.append((title, body))

        async def call(method, params=None, timeout=10):
            if method == 'printer.gcode.script':
                self.scripts.append(params['script'])
            return {}
        self.s.mr.call = call

        async def nap(secs):
            self.naps.append(secs)
        self.s.sleep = nap
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}   # known: no print

    def flash(self, port, path, progress=None):
        self.flashed.append(path)
        if self.should_fail:
            raise RuntimeError('panel does not answer on any baud rate')
        self.answer = self.after

    def mark(self, name):
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        open(self.s.fw_path(name), 'w').close()
        return self.s.fw_path(name)

    def marker(self):
        try:
            with open(self.s.FW_MARKER) as f:
                return f.read()
        except OSError:
            return None


class ConfirmedByThePanel(Base):
    """finding 1: the flasher's success alone is not the panel's word"""

    def test_the_new_version_reported_after_the_restart_is_done(self):
        force = self.mark('display-flash.force')
        run(self.s.flash_firmware(self.tft, 0))
        self.assertEqual(self.s.fw_state(), ('done', 0))
        self.assertEqual(self.marker(), WANT)
        self.assertFalse(os.path.exists(force))
        self.assertIn('boot.va_ver.txt', self.asked)
        self.assertFalse(self.s.fw_flashing)
        self.assertEqual(self.uart.events, ['close', 'open'])

    def test_a_panel_that_answers_only_after_its_restart_is_waited_for(self):
        silent = [3]

        async def ask(expr, timeout=3.0):
            self.asked.append(expr)
            if silent[0]:
                silent[0] -= 1
                return None
            return self.answer
        self.s.ask_panel = ask
        run(self.s.flash_firmware(self.tft, 0))
        self.assertEqual(self.s.fw_state(), ('done', 0))
        self.assertEqual(len(self.asked), 4)

    def test_a_silent_panel_after_the_upload_is_not_done(self):
        force = self.mark('display-flash.force')
        self.after = None
        run(self.s.flash_firmware(self.tft, 0))
        state, attempts = self.s.fw_state()
        self.assertNotEqual(state, 'done')
        self.assertEqual(attempts, 1)
        self.assertIsNone(self.marker())
        self.assertTrue(os.path.exists(force))                 # the job stays for the next start
        self.assertNotEqual(getattr(self.s, 'panel_fw', None), WANT)
        self.assertFalse(self.s.fw_flashing)
        self.assertTrue(any('did not report' in c for c in self.scripts), self.scripts)

    def test_the_wait_for_a_silent_panel_is_bounded(self):
        self.after = None
        run(asyncio.wait_for(self.s.flash_firmware(self.tft, 0), 2))
        self.assertLessEqual(sum(self.naps), self.s.FW_VERIFY_MAX)
        self.assertGreater(len(self.asked), 1)

    def test_another_version_after_the_upload_is_failed_and_said_on_the_display(self):
        force = self.mark('display-flash.force')
        self.after = '0.5.0'
        run(self.s.flash_firmware(self.tft, 0))
        self.assertEqual(self.s.fw_state(), ('failed', 1))
        self.assertIsNone(self.marker())
        self.assertTrue(os.path.exists(force))
        self.assertEqual(len(self.confirms), 1)
        self.assertIn('0.5.0', self.confirms[0][1])
        self.assertIn(WANT, self.confirms[0][1])

    def test_a_silent_panel_is_flashed_again_at_the_next_start_within_the_limit(self):
        self.mark('first-setup')
        self.after = None
        for _ in range(self.s.FW_MAX_AUTO + 2):
            run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), self.s.FW_MAX_AUTO)
        self.assertEqual(self.s.fw_state(), ('failed', self.s.FW_MAX_AUTO))

    def test_a_silent_panel_after_an_interrupted_flash_is_repaired_without_a_fresh_install(self):
        self.s.fw_set_state('running', 0)
        self.after = None
        run(self.s.display_firmware_check())
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 2)                 # not handed to the question in Mainsail
        self.after = WANT
        run(self.s.display_firmware_check())
        self.assertEqual(self.s.fw_state(), ('done', 0))


class BoundedAutomaticAttempts(Base):
    """finding 2: one counter for every automatic start"""

    def test_a_forced_reflash_that_keeps_failing_stops_after_the_limit(self):
        self.mark('display-flash.force')
        self.answer = '0.5.0'                                   # an answering panel on older firmware
        self.should_fail = True
        for _ in range(5):
            run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), self.s.FW_MAX_AUTO)
        self.assertEqual(self.s.fw_state(), ('failed', self.s.FW_MAX_AUTO))

    def test_a_forced_reflash_the_panel_does_not_confirm_stops_after_the_limit(self):
        self.mark('display-flash.force')
        self.answer = self.after = '0.5.0'
        for _ in range(5):
            run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), self.s.FW_MAX_AUTO)
        self.assertEqual(self.s.fw_state(), ('failed', self.s.FW_MAX_AUTO))

    def test_a_given_up_forced_reflash_is_not_repeated_after_a_flash_from_the_menu(self):
        force = self.mark('display-flash.force')
        self.answer = '0.5.0'
        self.should_fail = True
        for _ in range(self.s.FW_MAX_AUTO + 1):
            run(self.s.display_firmware_check())
        self.assertFalse(os.path.exists(force))                # given up: the menu is the way now
        self.s.fw_set_state('done')                             # the menu flashed it
        self.answer, self.should_fail = WANT, False
        n = len(self.flashed)
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), n)

    def test_another_version_on_a_fresh_install_stops_after_the_limit(self):
        self.mark('first-setup')
        self.answer = '0.5.0'
        self.should_fail = True
        for _ in range(5):
            run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), self.s.FW_MAX_AUTO)
        self.assertEqual(self.s.fw_state(), ('failed', self.s.FW_MAX_AUTO))

    def test_the_owners_yes_still_flashes_after_the_limit_and_starts_counting_anew(self):
        self.mark('first-setup')
        self.answer = '0.5.0'
        self.should_fail = True
        for _ in range(self.s.FW_MAX_AUTO + 1):
            run(self.s.display_firmware_check())
        n = len(self.flashed)
        self.should_fail = False
        self.s.display_command('flash')                         # the dialog's button
        run(asyncio.sleep(0.05))
        self.assertEqual(len(self.flashed), n + 1)
        self.assertEqual(self.s.fw_state(), ('done', 0))

    def test_the_panel_reporting_the_kit_version_is_done_even_after_the_limit(self):
        self.s.fw_set_state('failed', self.s.FW_MAX_AUTO)
        self.mark('display-flash.force')
        self.answer = WANT
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.s.fw_state(), ('done', 0))


class Texts(unittest.TestCase):
    def test_six_languages_same_placeholders_glyphs_in_the_font_and_fit_the_dialog(self):
        width = own_hmi.SIZES['confirm']['t_body'][0] - 2
        rows = own_hmi.SIZES['confirm']['t_body'][1] // 25
        for key, texts in ownfirmware.FW_MSG.items():
            self.assertEqual(len(texts), len(LANGS), key)
            marks = [re.findall(r'%[sd]', t) for t in texts]
            self.assertTrue(all(m == marks[0] for m in marks), key)
            for i, t in enumerate(texts):
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))
                self.assertNotIn('->', t, (key, LANGS[i]))
        for i in range(len(LANGS)):
            body = '%s\r%s' % (ownfirmware.FW_MSG['fw_other_b'][i] % ('10.10.10', '10.10.11'),
                               ownfirmware.FW_MSG['fw_menu_b'][i])
            self.assertLessEqual(len(textfit.wrap(body, width, textfit.DEFAULT_FONT).split('\r')), rows, LANGS[i])

    def test_every_language_of_the_screen_picks_its_own_line(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s = make_screen(tempfile.mkdtemp())[0]
        for i, lang in enumerate(LANGS):
            s.settings.set('lang', lang)
            self.assertEqual(s.fw_msg('fw_again_b'), ownfirmware.FW_MSG['fw_again_b'][i])


if __name__ == '__main__':
    unittest.main()
