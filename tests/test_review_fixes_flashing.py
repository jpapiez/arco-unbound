"""Review fixes, display and flashing (review-1.0.12 "Display and flashing" 1-6, review-1.0.11 "Display and MCU
flashing" 1-2), 2026-12-14:

  * a write that broke off -- the toolhead's through Katapult ("partial") or the main board's DFU download ("fail
    write", may be partly written) -- leaves Klipper stopped at the end and in the abort handler, and the last
    lines say "FIRST flash <board> again, THEN power-cycle" instead of "POWER-CYCLE NOW";
  * the display: the note to flash again comes first on the power-cycle page under a title of its own, and after a
    run that wrote nothing else at once, without the wait for Klipper; the main board's failed write has a note;
  * the erased-toolhead note stands beside a fail reason (aborted-written), not instead of it;
  * "connected" only at the start of a line counts as a begun toolhead write ("disconnected" does not);
  * ams-update.py: once the update-mode request went out, nothing is "untouched" any more;
  * ams-menu.sh rescue: a firmware path typed relative to the current folder;
  * the old-panel print start: a timeout has a body.

The shell parts run with tests/test_flash_guards.py's stand-ins (POSIX only, WSL on Windows):
    python3 -m unittest test_review_fixes_flashing           (from tests/)
The display and Python parts also run on Windows:    py -m pytest tests/test_review_fixes_flashing.py
"""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import signal
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownmcu, ownpanel, textfit                   # noqa: E402
from test_ams_update import Device, FakePort, tool as amsup                # noqa: E402
from test_flash_audit5_rest import FLASHTOOL, lines, run_task, size, stub   # noqa: E402
from test_flash_guards import POSIX, SCRIPTS, read                          # noqa: E402
from test_mcu_flash_state import StateRig                                   # noqa: E402
from test_mcuflash import FakeProc                                          # noqa: E402
from test_mcuflash import Base as McuBase                                   # noqa: E402
import test_ownpanel as tp                                                  # noqa: E402

FLASH = os.path.join(SCRIPTS, 'flash_mcus.sh')
LANGS = ownpanel.LANGS
DFU = 'Bus 001 Device 004: ID 0483:df11 STMicroelectronics'

# make whose F407 write never says "File downloaded successfully" (the DFU download stopped part-way)
MAKE_F407_FAILS = r'''#!/bin/bash
echo "make $*" >> "$CALLS"
if [ -n "${FAKE_BLOCK:-}" ] && [[ "make $*" == *"$FAKE_BLOCK"* ]]; then : > "$STATE/blocked"; exec "$REAL_SLEEP" 60; fi
case " $* " in
  *" flash "*) [[ "$*" == *stm32f407* ]] && echo "dfu-util: error during download";;
  *" clean "*|*" olddefconfig "*|*" menuconfig "*) ;;
  *) mkdir -p out && : > out/katapult.bin && : > out/klipper.bin;;
esac
exit 0
'''


# ------------------------------------------------------------------------------------------- shell: flash_mcus.sh
@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class BrokenOffWrite(StateRig):
    def setUp(self):
        super().setUp()
        self.byid = os.path.join(self.tmp, 'by-id')
        os.makedirs(self.byid)
        self.env['ARCO_BYID_DIR'] = self.byid
        self.katapult_on_board()

    def toolhead_breaks_off(self):
        stub(self, 'python3', FLASHTOOL)
        return {'FAKE_FT_SAY': 'Katapult Connected', 'FAKE_FT_FAILS': '9'}

    def klipper_starts(self):
        return self.count('helper klipper-start') + self.ctl(' start klipper')

    # 12-D-1: the toolhead alone, broken off
    def test_toolhead_alone_at_the_terminal_leaves_klipper_stopped(self):
        rc, out = self.run_in([FLASH, 'f103'], answers='\n\n\n\n', **self.toolhead_breaks_off())
        self.assertIn('FIRST flash the toolhead (F103) again (see above), THEN power-cycle the printer.', out)
        self.assertNotIn('POWER-CYCLE THE PRINTER NOW', out)
        self.assertNotIn('Starting Klipper', out)
        self.assertEqual(self.klipper_starts(), 0, self.log())

    def test_toolhead_alone_from_the_display_leaves_klipper_stopped(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n', **self.toolhead_breaks_off())
        self.assertIn('::result f103 fail partial', out)
        self.assertIn('::finished', out)
        self.assertNotIn('::powercycle', out)
        self.assertEqual(self.klipper_starts(), 0, self.log())

    # 11-D-1: the main board's write failed
    def test_main_board_alone_leaves_klipper_stopped_and_says_flash_first(self):
        stub(self, 'make', MAKE_F407_FAILS)
        rc, out = self.run_in([FLASH, 'f407'], FAKE_LSUSB=DFU)
        self.assertIn('FLASH FAILED', out)
        self.assertIn('FIRST flash the main board (F407) again (see above), THEN power-cycle the printer.', out)
        self.assertNotIn('Starting Klipper', out)
        self.assertEqual(self.klipper_starts(), 0, self.log())

    def test_main_board_alone_from_the_display(self):
        stub(self, 'make', MAKE_F407_FAILS)
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f407'], FAKE_LSUSB=DFU)
        self.assertIn('::result f407 fail write', out)
        self.assertIn('::finished', out)
        self.assertEqual(self.klipper_starts(), 0, self.log())

    def test_main_board_failed_toolhead_written_flashes_the_main_board_first(self):
        stub(self, 'make', MAKE_F407_FAILS)
        rc, out = self.run_in([FLASH, 'f407', 'f103'], answers='\n\n', FAKE_LSUSB=DFU)
        self.assertIn('[F103] firmware WRITTEN OK', out)
        self.assertIn('FIRST flash the main board (F407) again (see above), THEN power-cycle the printer.', out)
        self.assertNotIn('POWER-CYCLE THE PRINTER NOW', out)

    def test_a_good_run_still_says_power_cycle_now(self):
        rc, out = self.run_in([FLASH, 'f407'], FAKE_LSUSB=DFU)
        self.assertIn('POWER-CYCLE THE PRINTER NOW', out)
        self.assertNotIn('FIRST flash', out)

    def test_nothing_written_starts_klipper_again(self):
        stub(self, 'python3', FLASHTOOL)
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n',
                              FAKE_FT_SAY='Attempting to connect to bootloader', FAKE_FT_FAILS='9')
        self.assertIn('::result f103 fail write', out)
        self.assertGreaterEqual(self.klipper_starts(), 1, self.log())

    # 12-D-5
    def test_disconnected_is_no_begun_write(self):
        stub(self, 'python3', FLASHTOOL)
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n',
                              FAKE_FT_SAY='Error: serial port disconnected', FAKE_FT_FAILS='9')
        self.assertIn('::result f103 fail write', out)
        self.assertNotIn('partial', out)
        self.assertFalse(os.path.exists(self.erased), out)

    def test_a_connect_line_is_a_begun_write(self):
        stub(self, 'python3', FLASHTOOL)
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n',
                              FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9')
        self.assertIn('::result f103 fail partial', out)

    # 12-D-1 / 11-D-1: the abort handler
    def cut_with_answers(self, argv, answers, **env):
        """cut_short with lines waiting on stdin: the toolhead's question is answered, then the run blocks later"""
        out = os.path.join(self.tmp, 'out.txt')
        blocked = os.path.join(self.state, 'blocked')
        with open(out, 'w') as o:
            p = subprocess.Popen(['bash'] + argv, env=dict(self.env, **env), stdin=subprocess.PIPE, stdout=o,
                                 stderr=subprocess.STDOUT, start_new_session=True)
            try:
                p.stdin.write(answers.encode())
                p.stdin.flush()
                end = time.time() + 30
                while time.time() < end and p.poll() is None and not os.path.exists(blocked):
                    time.sleep(0.05)
                self.assertIsNone(p.poll(), 'the script ended by itself:\n' + read(out))
                time.sleep(0.2)
                os.killpg(p.pid, signal.SIGTERM)
                rc = p.wait(timeout=30)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                p.stdin.close()
        return rc, read(out)

    def test_cut_short_after_a_broken_off_toolhead_write(self):
        stub(self, 'python3', FLASHTOOL)
        rc, out = self.cut_with_answers([FLASH, '--ui', 'display', 'f103', 'host'], 'yes\n',
                                        FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9',
                                        FAKE_BLOCK='config.linux -j4')
        self.assertEqual(rc, 143, out)
        self.assertIn('::result f103 fail partial', out)
        self.assertIn('::fail aborted-reflash', out)
        self.assertNotIn('::fail aborted\n', out)
        self.assertIn('FIRST flash the toolhead (F103) again, THEN power-cycle', read(self.mcu_log))
        self.assertEqual(self.klipper_starts(), 0, self.log())

    def test_cut_short_after_a_failed_main_board_write(self):
        stub(self, 'make', MAKE_F407_FAILS)
        rc, out = self.cut_with_answers([FLASH, '--ui', 'display', 'f407', 'host'], '', FAKE_LSUSB=DFU,
                                        FAKE_BLOCK='config.linux -j4')
        self.assertEqual(rc, 143, out)
        self.assertIn('::result f407 fail write', out)
        self.assertIn('::fail aborted-reflash', out)
        self.assertEqual(self.klipper_starts(), 0, self.log())


# ------------------------------------------------------------------------------------------- shell: ams-menu.sh
# python3 that records where it ran and with what, and refuses (the menu then stops after the first call)
PY_RECORD = r'''#!/bin/bash
echo "python3|$PWD|$*" >> "$CALLS"
exit 1
'''


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class AmsMenuRelativePath(StateRig):
    def test_a_relative_firmware_path_reaches_the_updater_whole(self):
        stub(self, 'python3', PY_RECORD)
        stub(self, 'curl', '#!/bin/bash\nexit 7\n')
        here = os.path.join(self.tmp, 'here')
        os.makedirs(here)
        with open(os.path.join(here, 'fw.bin'), 'wb') as f:
            f.write(b'x')
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'ams-menu.sh'), 'waiting'], env=self.env, cwd=here,
                           input='fw.bin\n', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        calls = [line for line in self.log() if line.startswith('python3|') and 'ams-rescue' in line]
        self.assertEqual(len(calls), 1, r.stdout + '\n'.join(self.log()))
        args = calls[0].split('|', 2)[2].split()
        fw = args[args.index('--firmware') + 1]
        self.assertTrue(os.path.isabs(fw), fw)
        self.assertTrue(os.path.isfile(fw), fw)


# ------------------------------------------------------------------------------------------- ams-update.py (12-D-2)
class FlushFailsAfterTheSwitch(FakePort):
    """the AMS takes the update-mode request, then the write's flush fails on the host"""

    def write(self, data):
        super().write(data)
        if data == amsup.UPDATE_MODE and not getattr(self.dev, 'failed', False):
            self.dev.failed = True
            raise OSError('write failed')


class AmsAskedIsNotUntouched(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]

        def now():
            self.clock[0] += 0.5
            return self.clock[0]
        for target, attr, new in ((amsup.time, 'sleep', lambda s: None), (amsup.time, 'time', now),
                                  (amsup, 'find_port', lambda: 'PORT'), (amsup, 'log', lambda msg: None)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def test_an_error_after_the_request_goes_on_in_the_update_mode(self):
        dev = Device()
        p = amsup.enter_update_mode(lambda name: FlushFailsAfterTheSwitch(dev), (18, 18))
        self.assertIsNotNone(p)
        self.assertEqual(dev.sent.count(amsup.UPDATE_MODE), 1)
        self.assertEqual(dev.sent[-1], amsup.REBOOT)

    def test_a_silent_ams_after_the_request_is_a_failure_not_untouched(self):
        class Silent(FlushFailsAfterTheSwitch):
            def write(self, data):
                try:
                    FlushFailsAfterTheSwitch.write(self, data)
                finally:
                    if self.dev.waiting:
                        self.out = b''               # in its update mode it never says ready
        dev = Device()
        with self.assertRaises(amsup.Failed) as cm:
            amsup.enter_update_mode(lambda name: Silent(dev), (18, 18))
        self.assertNotIsInstance(cm.exception, amsup.Refused)

    def test_only_the_version_query_is_still_untouched(self):
        dev = Device(version=None)
        with self.assertRaises(amsup.Refused):
            amsup.enter_update_mode(dev.port, (18, 18))


# ------------------------------------------------------------------------------------------- display: MCU flash
class McuReflash(McuBase):
    def body(self):
        return self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"').replace('\\r', '\r')

    def first(self, key):
        return self.s.msg(key).split('\r')[0][:25]

    def setUp(self):
        super().setUp()
        self.waits = []
        tiny = self.s.sleep

        async def counted(secs):
            self.waits.append(secs)
            await tiny(secs)
        self.s.sleep = counted

    def wide(self):
        return self.panel.desired.get(('mcuhelp', 't_wide', 'txt'), '').strip('"').replace('\\r', '\r')

    def help_title(self):
        return self.panel.desired.get(('mcuhelp', 't_title', 'txt'), '').strip('"')

    # 12-D-1: the toolhead alone -- at once, no two minutes for a Klipper the script leaves stopped
    def test_partial_alone_is_said_at_once(self):
        self.s.klippy = 'startup'
        self.procs.append(FakeProc(['::start f103', '::step f103 flash', '::result f103 fail partial',
                                    '::finished']))
        run_task(self.start(self.s.mcu_flash(['f103'])))
        self.assertIn(self.first('mcu_fail_partial'), self.body())
        self.assertNotIn(3, self.waits)                # mcu_verify's look at Klipper every 3 s

    # 11-D-1: the main board alone
    def test_main_board_write_alone_has_its_note_at_once(self):
        self.s.klippy = 'startup'
        self.procs.append(FakeProc(['::start f407', '::step f407 flash', '::result f407 fail write', '::finished']))
        run_task(self.start(self.s.mcu_flash(['f407'])))
        self.assertIn(self.first('mcu_fail_f407-write'), self.body())
        self.assertNotIn(3, self.waits)
        self.assertEqual(self.s.mcu_verified.get('f407'), False)

    def test_other_reasons_still_wait_for_klipper(self):
        self.s.klippy = 'startup'
        self.procs.append(FakeProc(['::start f407', '::result f407 fail build', '::finished']))
        run_task(self.start(self.s.mcu_flash(['f407'])))
        self.assertIn(3, self.waits)

    # 11-D-1 / 12-D-3: the power-cycle page puts the note before the switch-off steps
    def test_power_cycle_page_main_board_note_first(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 fail write', '::start f103',
                                    '::result f103 ok', '::powercycle']))
        run_task(self.start(self.s.mcu_flash(['f407', 'f103'])))
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertIn('mcu_fail_f407-write', self.s.mcu_help_notes)
        body = self.wide().replace('\r', ' ')       # the panel wraps the lines
        note = self.s.msg('mcu_fail_f407-write')
        self.assertTrue(body.startswith(note), body)
        self.assertEqual(self.help_title(), self.s.msg('mh_reflash_t'))
        self.assertEqual(self.s.mcu_info, self.s.msg('mh_reflash_t'))

    def test_power_cycle_page_toolhead_note_first(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::start f103', '::ask reset-once',
                                    '::result f103 fail partial', '::powercycle']))
        task = self.start(self.s.mcu_flash(['f407', 'f103']))
        self.settle()
        self.s.handle('mcuhelp:yes')
        self.settle()
        run_task(task)
        body = self.wide().replace('\r', ' ')       # the panel wraps the lines
        self.assertTrue(body.startswith(self.s.msg('mcu_fail_partial')), body)
        self.assertLess(len(self.s.msg('mcu_fail_partial')), body.index(self.s.msg('mh_cycle_rest').split('\r')[0][:20]))
        self.assertEqual(self.help_title(), self.s.msg('mh_reflash_t'))

    def test_a_plain_power_cycle_keeps_its_title(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::powercycle']))
        run_task(self.start(self.s.mcu_flash(['f407'])))
        self.assertEqual(self.help_title(), self.s.msg('mh_cycle_t'))

    def test_cut_short_after_a_broken_off_write_names_the_board(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 fail write', '::start host',
                                    '::fail aborted-reflash'], rc=143))
        run_task(self.start(self.s.mcu_flash(['f407', 'host'])))
        self.assertIn(self.first('mcu_fail_f407-write'), self.body())

    def test_cut_short_without_the_result_line_has_its_own_text(self):
        self.procs.append(FakeProc(['::start f407', '::fail aborted-reflash'], rc=143))
        run_task(self.start(self.s.mcu_flash(['f407'])))
        self.assertIn(self.first('mcu_fail_aborted-reflash'), self.body())

    # 12-D-4: the erased toolhead beside "aborted-written"
    def test_erased_toolhead_note_beside_aborted_written(self):
        with open(self.s.fw_path('f103-flash.state'), 'w') as f:
            f.write('erased 2026-12-14 10:00\n')
        run_ = {'sel': ['f407', 'f103'], 'res': {'f407': 'ok'}, 'why': {}, 'fail': 'aborted-written'}
        keys = self.s.mcu_notes(run_)
        self.assertIn('mcu_fail_aborted-written', keys)
        self.assertIn('mcu_empty_info', keys)

    def test_the_katapult_step_says_empty_itself(self):
        with open(self.s.fw_path('f103-flash.state'), 'w') as f:
            f.write('erased 2026-12-14 10:00\n')
        run_ = {'sel': ['f407', 'f103'], 'res': {'f407': 'ok', 'f103': 'fail'}, 'why': {}, 'fail': 'katapult-write'}
        self.assertNotIn('mcu_empty_info', self.s.mcu_notes(run_))

    # a flash that outlived the display service: the why is kept and said
    def test_after_a_display_restart_the_note_comes_at_once(self):
        self.s.klippy = 'startup'
        st = {'stage': 'running', 'sel': ['f407'], 'opened': False, 'res': {'f407': 'fail'},
              'why': {'f407': 'write'}}
        run_task(self.start(self.s.mcu_bg_end(st)))
        self.assertIn(self.first('mcu_fail_f407-write'), self.body())
        self.assertNotIn(3, self.waits)


class ReflashTexts(unittest.TestCase):
    KEYS = ('mcu_fail_f407-write', 'mcu_fail_aborted-reflash')

    def test_six_languages_and_the_font(self):
        for key in self.KEYS + ('mh_reflash_t',):
            texts = ownmcu.MSG[key]
            self.assertEqual(len(texts), 6, key)
            for i, t in enumerate(texts):
                self.assertTrue(t.strip(), (key, LANGS[i]))
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))

    def test_they_fit(self):
        body_w, body_h = size('confirm', 't_body')
        wide_w, wide_h = size('mcuhelp', 't_wide')
        title_w = size('mcuhelp', 't_title')[0]
        info_w = size('mcuflash', 't_info')[0]
        for i in range(6):
            for key in self.KEYS:
                self.assertLessEqual(lines(ownmcu.MSG[key][i], body_w - 2), body_h // 25, (key, LANGS[i]))
            self.assertLessEqual(lines(ownmcu.MSG['mcu_fail_f407-write'][i], wide_w - 2), wide_h // 25 - 3, LANGS[i])
            self.assertLessEqual(lines(ownmcu.MSG['mh_reflash_t'][i], title_w - 2), 1, LANGS[i])
            self.assertLessEqual(lines(ownmcu.MSG['mh_reflash_t'][i], info_w - 2), 1, LANGS[i])
            # the whole power-cycle page with a note first: note, "not written", the others' steps
            for note, failed in (('mcu_fail_f407-write', 'mcu_f407'), ('mcu_fail_partial', 'mcu_f103')):
                fail_line = ownmcu.MSG['mh_cycle_fail'][i] % ownmcu.MSG[failed][i]
                page = '\r'.join((ownmcu.MSG[note][i], fail_line, ownmcu.MSG['mh_cycle_rest'][i]))
                self.assertLessEqual(lines(page, wide_w - 2), wide_h // 25, (note, LANGS[i]))


# ------------------------------------------------------------------------------------------- old-panel print start
class OldPanelPrintStart(unittest.TestCase):
    setUp = tp.FilesPanel.setUp                  # the files page with its list (its tests are not run again here)

    def test_a_timeout_has_a_body(self):
        self.panel.pages = {k: v for k, v in self.panel.pages.items() if k != 'job'}   # a panel without the job page
        orig = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.print.start':
                raise asyncio.TimeoutError()
            return await orig(method, params, timeout)
        self.s.mr.call = call
        self.panel.page_detected(own_hmi.PAGES['files'])
        self.s.handle('files:check 1')
        self.s.handle('files:print')
        tp.settle()
        self.s.handle('confirm:yes')
        tp.settle()
        body = self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"').replace('\\r', '\r')
        self.assertIn(self.s.msg('call_timeout_b').split()[0], body)
        self.assertTrue(body.strip(), body)


if __name__ == '__main__':
    unittest.main()
