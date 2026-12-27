"""The display step of the USB update: flash_tft keeps the flash state (an interrupted upload is repaired on the next
start), the start's own display question stays away while saved update steps wait, and the resumed update leaves
out what is at its version already.   py tests/test_update_display_step.py"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, update                                   # noqa: E402
from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_ownpanel import make_screen, run                               # noqa: E402
from test_update import Base as UpdateBase                               # noqa: E402


class FlashState(unittest.TestCase):
    """flash_tft, as the update step and System -> USB use it"""

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.during = []                     # the state file while the upload runs
        self.fail = False
        self.s, self.panel, _, self.uart = make_screen(self.tmp, flasher=self.flash)
        self.answer = '0.6.9'                # what the panel says after a failed upload (None: nothing)
        self.asked = []

        async def ask(expr, timeout=3.0):
            self.asked.append(expr)
            return self.answer
        self.s.ask_panel = ask
        self.tft = os.path.join(self.tmp, 'new.tft')
        open(self.tft, 'wb').close()

    def flash(self, port, path, progress=None):
        self.during.append(self.s.fw_state())
        if self.fail:
            raise RuntimeError('no answer on any baud rate')

    def test_running_while_the_upload_runs_done_after(self):
        self.s.fw_set_state('done')
        self.assertTrue(run(self.s.flash_tft(self.tft)))
        self.assertEqual(self.during, [('running', 0)])
        self.assertEqual(self.s.fw_state(), ('done', 0))

    def test_a_firmware_left_alone_on_purpose_stays_left_alone(self):
        self.s.fw_set_state('foreign')
        self.assertTrue(run(self.s.flash_tft(self.tft)))
        self.assertEqual(self.during, [('running', 0)])
        self.assertEqual(self.s.fw_state(), ('foreign', 0))    # not `done`: the start would ask about it again

    def test_failed_upload_with_a_panel_that_answers_keeps_the_old_state(self):
        self.s.fw_set_state('foreign')
        self.fail = True
        self.assertFalse(run(self.s.flash_tft(self.tft)))
        self.assertEqual(self.during, [('running', 0)])
        self.assertIn('boot.va_ver.txt', self.asked)
        self.assertEqual(self.s.fw_state(), ('foreign', 0))
        self.assertEqual(self.uart.events[-1], 'open')         # the UART is back for the question

    def test_failed_upload_with_no_state_before_leaves_none(self):
        self.fail = True
        run(self.s.flash_tft(self.tft))
        self.assertFalse(os.path.exists(self.s.FW_STATE))

    def test_failed_upload_with_a_silent_panel_stays_running(self):
        self.s.fw_set_state('done')
        self.fail, self.answer = True, None
        self.assertFalse(run(self.s.flash_tft(self.tft)))
        self.assertEqual(self.s.fw_state(), ('running', 0))

    def test_the_next_start_repairs_it_within_the_automatic_attempts(self):
        """running 0 from flash_tft: the start flashes the kit's firmware; FW_MAX_AUTO interrupted repairs, then
        it gives up (failed)"""
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw)
        with open(os.path.join(fw, 'arco-unbound.tft'), 'wb') as f:
            f.write(b'x' * 64)
        with open(os.path.join(fw, 'VERSION'), 'w') as f:
            f.write('0.6.9\n')
        self.s.FW_DIR = fw
        self.s.fw_set_state('running', 0)
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}   # known: no print
        run(self.s.display_firmware_decide())
        self.assertEqual(self.during[-1], ('running', 1))           # the repair, counted
        self.assertEqual(self.s.fw_state(), ('done', 0))
        self.s.fw_set_state('running', self.s.FW_MAX_AUTO)          # interrupted that often: no further try
        n = len(self.during)
        run(self.s.display_firmware_decide())
        self.assertEqual(len(self.during), n)
        self.assertEqual(self.s.fw_state(), ('failed', self.s.FW_MAX_AUTO))


class StartQuestion(unittest.TestCase):
    """display_firmware_decide after the host step's restart: "Continue the update?" is the one question"""

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.pend = os.path.join(self.tmp, 'pending.json')
        patcher = mock.patch.object(uu, 'PENDING', self.pend)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.flashed = []
        self.confirms = []

    def screen(self, waiting):
        if waiting:
            with open(self.pend, 'w') as f:
                json.dump({'package': '/media/x/UNBOUND-UPDATE', 'remaining': ['display', 'ams']}, f)
        self.s, self.panel, _, _ = make_screen(self.tmp, flasher=lambda port, path, progress=None:
                                               self.flashed.append(path))
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw, exist_ok=True)
        with open(os.path.join(fw, 'arco-unbound.tft'), 'wb') as f:
            f.write(b'x' * 64)
        with open(os.path.join(fw, 'VERSION'), 'w') as f:
            f.write('0.7.0\n')
        self.s.FW_DIR = fw

        async def ask(expr, timeout=3.0):
            return '0.6.9'                                       # older than the kit's 0.7.0
        self.s.ask_panel = ask
        real = self.s.confirm

        def confirm(title, body, **kw):
            self.confirms.append(title)
            real(title, body, **kw)
        self.s.confirm = confirm

    def test_no_question_while_steps_wait(self):
        self.screen(waiting=True)
        run(self.s.display_firmware_decide())
        self.assertEqual(self.confirms, [])
        self.assertEqual(self.flashed, [])

    def test_no_question_after_the_resume_dropped_the_file(self):
        """update_resume may run first: it removes the file before it asks"""
        self.screen(waiting=True)
        os.remove(self.pend)
        run(self.s.display_firmware_decide())
        self.assertEqual(self.confirms, [])

    def test_asked_without_waiting_steps(self):
        self.screen(waiting=False)
        run(self.s.display_firmware_decide())
        self.assertEqual(self.confirms, [self.s.msg('hmi_upd_t')])

    def test_the_question_asks_again_at_yes(self):
        self.screen(waiting=False)
        run(self.s.display_firmware_decide())
        self.s.state['print_stats'] = {'state': 'printing'}      # a print started while it stood
        self.s.handle('confirm:yes')
        run(asyncio.sleep(0.05))
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.confirms[-1], self.s.msg('busy_t'))

    def test_force_still_flashes(self):
        self.screen(waiting=True)
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        open(self.s.fw_path('display-flash.force'), 'w').close()
        run(self.s.display_firmware_decide())
        self.assertEqual(len(self.flashed), 1)

    def test_a_fresh_install_still_flashes(self):
        self.screen(waiting=True)
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        open(self.s.fw_path('first-setup'), 'w').close()
        run(self.s.display_firmware_decide())
        self.assertEqual(len(self.flashed), 1)


class ResumeSkipsWhatIsThere(UpdateBase):
    """update_resume leaves out the steps at the package's version already"""

    def setUp(self):
        super().setUp()
        self.pend = os.path.join(self.tmp, 'pending.json')
        for target, attr, new in ((uu, 'PENDING', self.pend), (update, 'RESUME_WAIT', 0)):
            patcher = mock.patch.object(target, attr, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def resume(self, remaining):
        with open(self.pend, 'w') as f:
            json.dump({'package': self.pkg, 'remaining': remaining}, f)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.wait()

    def test_display_at_its_version_is_left_out(self):
        self.INSTALLED = {'unbound': '1.4.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25328'}
        self.resume(['display', 'ams'])
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertTrue(self.body().startswith('1. AMS'), self.body())
        self.assertNotIn('Display', self.body())
        self.assertEqual(self.s.up_sel, {'ams'})

    def test_nothing_left_asks_nothing(self):
        self.INSTALLED = {'unbound': '1.4.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25328'}
        self.resume(['display'])
        self.assertNotIn(('confirm', 't_title', 'txt'), self.panel.desired)      # no question at all
        self.assertEqual(self.flashed, [])
        self.assertFalse(os.path.exists(self.pend))

    def test_an_older_display_is_still_offered(self):
        self.resume(['display'])                                 # 2.0.0 -> 2.3.0
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertIn('Display', self.body())


if __name__ == '__main__':
    unittest.main()
