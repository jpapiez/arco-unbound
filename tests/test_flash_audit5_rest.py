"""Firmware flashing, audit 5 (2026-12-14): MCU, toolhead (Katapult), display and AMS flash, and the update
package's AMS row.

  * F5-2  a toolhead write that broke off after Katapult took it: "partial" record, "do not switch off", its own
          reason for the display; once more by itself, then RESET twice (F5-11);
  * F5-4  a failed build ends the MCU before anything is erased or written;
  * F5-5  no "erased" record and no erase when the ROM bootloader does not answer;
  * F5-6  the AMS updater's "untouched" exit takes the marker back; a marker whose AMS answers with its firmware
          is dropped instead of asking on every start;
  * F5-8  the way back to Buster picks the F407 like flash_mcus.sh (configured wins, several: none);
  * F5-9  an open question of the flash script brings its page back;
  * F5-10 cut short after an MCU was written: its own reason and the power-cycle page;
  * F5-12 an AMS waiting in its update mode without a marker: ams-rescue;
  * F5-13 the display flasher's words when the panel gave no 0x05;
  * F5-14 Klipper still running: nothing flashed, also at the terminal;
  * F5-15 the display upload and the AMS writer, with the bytes they send;
  * the MCU lock: a path of the test's own (ARCO_MCU_LOCKS), never the machine's.

The shell parts run with tests/test_flash_guards.py's stand-ins (POSIX only, WSL on Windows):
    python3 -m unittest test_flash_audit5_rest           (from tests/)
The display and Python parts also run on Windows:    py -m pytest tests/test_flash_audit5_rest.py
"""
import asyncio
import importlib.util
import json
import os
import shutil
import signal
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownmcu, ownpanel, textfit, tftflash, update   # noqa: E402
from arcoscreen import updatepkg as uu                                         # noqa: E402
from test_flash_guards import BUSTER, POSIX, SCRIPTS, Rig, read                # noqa: E402
from test_mcu_flash_state import StateRig                                      # noqa: E402
from test_mcuflash import FakeProc                                             # noqa: E402
from test_mcuflash import Base as McuBase                                      # noqa: E402
from test_update import Base as UpdateBase                                     # noqa: E402
from test_update_plan import AmsStep                                           # noqa: E402

spec = importlib.util.spec_from_file_location('ams_update_a5', os.path.join(ROOT, 'scripts', 'ams-update.py'))
amsup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(amsup)

FLASH = os.path.join(SCRIPTS, 'flash_mcus.sh')
INSTALL = os.path.join(SCRIPTS, 'install-katapult.sh')
LANGS = ownpanel.LANGS


def size(page, obj):
    return own_hmi.SIZES[page][obj]


def lines(text, width):
    return len(textfit.wrap(text, width, textfit.DEFAULT_FONT).split('\r'))


def stub(rig, name, body):
    path = os.path.join(rig.stubs, name)
    with open(path, 'w', newline='\n') as f:
        f.write(body)
    os.chmod(path, 0o755)


# flashtool.py: -s answers while $STATE/katapult exists; -f says what Katapult said (FAKE_FT_SAY) and fails the
# first FAKE_FT_FAILS writes (counted in $STATE/ft-writes)
FLASHTOOL = r'''#!/bin/bash
echo "python3 $*" >> "$CALLS"
case " $* " in
  *" -s "*)
    [ -f "$STATE/katapult" ] || exit 1
    echo "Katapult Connected"; echo "Software Version: v0.0.1-test"; exit 0;;
  *" -f "*)
    n=$(( $(cat "$STATE/ft-writes" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$STATE/ft-writes"
    [ -n "${FAKE_FT_SAY:-}" ] && echo "$FAKE_FT_SAY"
    [ "$n" -le "${FAKE_FT_FAILS:-0}" ] && exit 1
    exit 0;;
esac
exit 0
'''


class LockOwn(object):
    """every script run of these tests takes a lock file of its own"""

    def own_lock(self):
        self.env['ARCO_MCU_LOCKS'] = os.path.join(self.tmp, 'arco-mcuflash.lock')


# ------------------------------------------------------------------------------------------- F5-2 / F5-11 shell
@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class ToolheadWrite(StateRig, LockOwn):
    def setUp(self):
        super().setUp()
        self.own_lock()
        stub(self, 'python3', FLASHTOOL)
        self.katapult_on_board()

    def writes(self):
        return sum(1 for line in self.log() if line.startswith('python3 ') and ' -f ' in line)

    def double_reset(self):
        with open(os.path.join(self.katapult, '.config'), 'a') as f:
            f.write('CONFIG_ENABLE_DOUBLE_RESET=y\n')

    def requests(self):
        return sum(1 for line in self.log() if line.startswith('python3 ') and ' -r ' in line)

    def test_a_write_that_began_is_partial_not_nothing_written(self):
        rc, out = self.run_in([FLASH, 'f103'], answers='\n\n\n\n', FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9')
        self.assertEqual(self.writes(), 3, out)                  # the write, once more by itself, after the tap
        self.assertIn('tap RESET on the toolhead ONCE (no BOOT)', out)
        self.assertIn('the write began and did not complete', out)
        self.assertIn('Do NOT switch the printer off', out)
        self.assertNotIn('was NOT written', out)
        self.assertTrue(read(self.erased).startswith('partial'), read(self.erased))

    def test_after_the_tap_katapult_is_asked_for_before_the_write(self):
        """a tap starts the firmware on the toolhead: the request (-r) after it, then the write"""
        self.run_in([FLASH, 'f103'], answers='\n\n\n\n', FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9')
        flow = [('r' if ' -r ' in line else 'f') for line in self.log()
                if line.startswith('python3 ') and (' -r ' in line or ' -f ' in line)]
        self.assertEqual(flow[-4:], ['r', 'f', 'r', 'f'], flow)   # once more by itself, then after the tap

    def test_two_taps_only_with_a_double_reset_katapult(self):
        self.double_reset()
        rc, out = self.run_in([FLASH, 'f103'], answers='\n\n\n\n', FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9')
        self.assertIn('tap RESET on the toolhead TWICE, quickly', out)

    def test_from_the_display_it_says_partial_and_asks_for_the_tap(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n', FAKE_FT_SAY='Flashing',
                              FAKE_FT_FAILS='9')
        self.assertIn('::ask reset-once', out)
        self.assertIn('::result f103 fail partial', out)
        self.assertTrue(read(self.erased).startswith('partial'))

    def test_from_the_display_two_taps_with_a_double_reset_katapult(self):
        self.double_reset()
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n', FAKE_FT_SAY='Flashing',
                              FAKE_FT_FAILS='9')
        self.assertIn('::ask reset-twice', out)
        self.assertNotIn('::ask reset-once', out)

    def test_without_a_connection_nothing_was_written_and_no_record(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='yes\n',
                              FAKE_FT_SAY='Attempting to connect to bootloader', FAKE_FT_FAILS='9')
        self.assertIn('::result f103 fail write', out)
        self.assertIn('Katapult never took the connection, nothing was written', read(self.mcu_log))   # its log
        self.assertFalse(os.path.exists(self.erased), out)

    def test_the_second_write_by_itself_needs_no_button(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f103'], answers='', FAKE_FT_SAY='Katapult Connected',
                              FAKE_FT_FAILS='1')
        self.assertEqual(self.writes(), 2, out)
        self.assertNotIn('::ask reset', out)
        self.assertIn('::result f103 ok', out)

    def test_a_later_good_write_clears_the_partial_record(self):
        self.run_in([FLASH, 'f103'], answers='\n\n\n\n', FAKE_FT_SAY='Katapult Connected', FAKE_FT_FAILS='9')
        self.assertTrue(os.path.exists(self.erased))
        os.remove(os.path.join(self.state, 'ft-writes'))
        rc, out = self.run_in([FLASH, 'f103'], answers='\n\n')
        self.assertIn('firmware WRITTEN OK', out)
        self.assertFalse(os.path.exists(self.erased), out)

    def test_the_partial_record_puts_the_flash_before_the_power_cycle(self):
        """F407 written, toolhead broken off: the last words say flash the toolhead first"""
        rc, out = self.run_in([FLASH, 'f407', 'f103'], answers='\n\n\n\n', FAKE_FT_SAY='Katapult Connected',
                              FAKE_FT_FAILS='9', FAKE_LSUSB='Bus 001 Device 004: ID 0483:df11 STMicroelectronics')
        self.assertIn('FIRST flash the toolhead (F103) again (see above), THEN power-cycle the printer.', out)
        self.assertNotIn('POWER-CYCLE THE PRINTER NOW', out)


# ------------------------------------------------------------------------------------------- F5-4 / F5-5 / F5-14
MAKE_FAILS = r'''#!/bin/bash
echo "make $*" >> "$CALLS"
case " $* " in
  *" clean "*|*" olddefconfig "*|*" menuconfig "*) exit 0;;
esac
if [ -n "${FAKE_MAKE_FAIL:-}" ] && [[ "make $*" == *"$FAKE_MAKE_FAIL"* ]]; then echo "make: *** Error 2"; exit 2; fi
mkdir -p out && : > out/katapult.bin && : > out/klipper.bin
exit 0
'''
# the ROM bootloader: no action = connect and read the id (FAKE_PROBE_RC); -o erases, -w writes Katapult
STM32FLASH_PROBE = r'''#!/bin/bash
echo "stm32flash $*" >> "$CALLS"
case " $* " in
  *" -o "*) exit 0;;
  *" -w "*) echo v0.0.1-test > "$STATE/katapult"; exit 0;;
esac
exit "${FAKE_PROBE_RC:-0}"
'''
# systemctl whose stop does not take (Klipper stays up)
SYSTEMCTL_STAYS = r'''#!/bin/bash
echo "systemctl $*" >> "$CALLS"
what=klipper; case " $* " in *" arcoscreen "*) what=display;; esac
case " $* " in
  *" is-active "*) [ "$(cat "$STATE/$what" 2>/dev/null)" = 1 ]; exit $?;;
  *" stop "*)      [ "$what" = klipper ] || echo 0 > "$STATE/$what";;
  *" start "*)     echo 1 > "$STATE/$what";;
esac
exit 0
'''


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class BeforeTheErase(StateRig, LockOwn):
    def setUp(self):
        super().setUp()
        self.own_lock()
        stub(self, 'make', MAKE_FAILS)
        stub(self, 'stm32flash', STM32FLASH_PROBE)

    def test_f5_4_a_failed_firmware_build_erases_nothing(self):
        rc, out = self.run_in([FLASH, '--install-katapult', 'f103'], answers='\n\n\n',
                              FAKE_MAKE_FAIL='config.stm32f103 -j4')
        self.assertIn('the build FAILED', out)
        self.assertEqual(self.started('stm32flash '), 0, self.log())
        self.assertFalse(os.path.exists(self.erased))

    def test_f5_4_the_display_gets_the_build_reason(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', 'f407'], answers='', FAKE_MAKE_FAIL='config.stm32f407 -j4')
        self.assertIn('::result f407 fail build', out)
        self.assertEqual(self.started('dfu-util'), 0)

    def test_f5_5_no_rom_bootloader_no_record_no_erase(self):
        rc, out = self.run_in([INSTALL], answers='\n\n\n', FAKE_PROBE_RC='1')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('Nothing was erased or written', out)
        self.assertNotIn('stm32flash -b 9600 -o', '\n'.join(self.log()))
        self.assertFalse(os.path.exists(self.erased))

    def test_f5_5_the_display_gets_its_own_reason(self):
        rc, out = self.run_in([FLASH, '--ui', 'display', '--install-katapult', 'f103'], answers='yes\nyes\n',
                              FAKE_PROBE_RC='1')
        self.assertIn('::fail katapult-noboot', out)
        self.assertFalse(os.path.exists(self.erased))

    def test_f5_14_klipper_still_running_flashes_nothing_at_the_terminal(self):
        stub(self, 'systemctl', SYSTEMCTL_STAYS)
        rc, out = self.run_in([FLASH, 'f407'], answers='\n')
        self.assertEqual(rc, 1, out)
        self.assertIn('Nothing was flashed', out)
        self.assertEqual(self.started('make '), 0, self.log())

    def test_f5_14_and_in_the_katapult_installer(self):
        stub(self, 'systemctl', SYSTEMCTL_STAYS)
        rc, out = self.run_in([INSTALL], answers='\n\n\n')
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.started('stm32flash '), 0, self.log())


# ------------------------------------------------------------------------------------------- F5-10
@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class CutShortAfterAWrite(Rig, LockOwn):
    def setUp(self):
        super().setUp()
        self.own_lock()

    def test_the_display_gets_the_written_reason_and_the_power_cycle(self):
        rc, out = self.cut_short([FLASH, '--ui', 'display', 'f407', 'host'], signal.SIGTERM,
                                 FAKE_BLOCK='config.linux -j4',
                                 FAKE_LSUSB='Bus 001 Device 004: ID 0483:df11 STMicroelectronics')
        self.assertEqual(rc, 143, out)
        self.assertIn('::result f407 ok', out)
        self.assertIn('::fail aborted-written', out)
        self.assertIn('::powercycle', out)
        self.assertNotIn('::fail aborted\n', out)
        self.assertEqual(self.count('helper klipper-start'), 0, self.log())

    def test_before_a_write_it_stays_aborted(self):
        rc, out = self.cut_short([FLASH, '--ui', 'display', 'host'], signal.SIGTERM, FAKE_BLOCK='config.linux -j4')
        self.assertIn('::fail aborted\n', out)
        self.assertNotIn('::powercycle', out)


# ------------------------------------------------------------------------------------------- F5-8 / F5-11 buster
@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class BusterPick(Rig, LockOwn):
    def setUp(self):
        super().setUp()
        self.own_lock()
        self.stick = os.path.join(self.tmp, 'stick')
        os.makedirs(self.stick)
        shutil.copy(BUSTER, self.stick)
        self.script = os.path.join(self.stick, 'flash-buster-mcus.sh')
        import hashlib
        sums = []
        for name in ('arco-f103-test.bin', 'arco-f407-test.bin'):
            with open(os.path.join(self.stick, name), 'wb') as f:
                f.write(name.encode())
            sums.append('%s  %s' % (hashlib.sha256(name.encode()).hexdigest(), name))
        with open(os.path.join(self.stick, 'SHA256SUMS.txt'), 'w') as f:
            f.write('\n'.join(sums) + '\n')
        for rel in ('katapult/scripts/flashtool.py', 'klipper/scripts/flash_usb.py'):
            path = os.path.join(self.home, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'w').close()
        self.byid = os.path.join(self.tmp, 'by-id')
        os.makedirs(self.byid)
        self.env['ARCO_BYID_DIR'] = self.byid

    def board(self, name):
        path = os.path.join(self.byid, name)
        open(path, 'w').close()
        return path

    def configure(self, serial):
        cfg = os.path.join(self.home, 'printer_data', 'config', 'printer_MCU.cfg')
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, 'w') as f:
            f.write('[mcu]\nserial: %s\n' % serial)

    def flash_usb_calls(self):
        return [line for line in self.log() if line.startswith('python3 ') and 'flash_usb.py' in line]

    def test_two_boards_none_configured_none_written(self):
        self.board('usb-Klipper_stm32f407xx_AAAA-if00')
        self.board('usb-Klipper_stm32f407xx_BBBB-if00')
        rc, out = self.run_script([self.script, 'f407'])
        self.assertEqual(rc, 1, out)
        self.assertIn('F407 NOT flashed: 2 F407 boards', out)
        self.assertEqual(self.flash_usb_calls(), [])
        self.assertEqual(self.started('dfu-util'), 0)

    def test_the_configured_board_wins(self):
        self.board('usb-Klipper_stm32f407xx_AAAA-if00')
        mine = self.board('usb-Klipper_stm32f407xx_BBBB-if00')
        self.configure(mine)
        rc, out = self.run_script([self.script, 'f407'])
        calls = self.flash_usb_calls()
        self.assertEqual(len(calls), 1, out)
        self.assertIn('-d %s ' % mine, calls[0])

    def test_another_klipper_device_is_not_touched(self):
        self.board('usb-Klipper_rp2040_E66138935F-if00')
        rc, out = self.run_script([self.script, 'f407'])
        self.assertEqual(self.flash_usb_calls(), [], out)
        self.assertNotIn('rp2040', '\n'.join(self.log()))

    def test_two_boards_in_dfu_none_written(self):
        rc, out = self.run_script([self.script, 'f407'],
                                  FAKE_LSUSB='Bus 001 Device 004: ID 0483:df11 STM\nBus 001 Device 005: ID 0483:df11 STM')
        self.assertIn('2 boards wait in DFU mode', out)
        self.assertEqual(self.started('dfu-util'), 0, self.log())

    def test_f5_11_the_toolhead_once_more_then_the_tap_and_a_request(self):
        stub(self, 'python3', FLASHTOOL)
        rc, out = subprocess_run(self, [self.script, 'f103'], '\n', FAKE_FT_FAILS='2')
        self.assertIn('asking for Katapult again and writing once more', out)
        self.assertIn('tap RESET on the toolhead ONCE (no BOOT)', out)
        self.assertIn('F103 OK', out)
        flow = [('r' if ' -r ' in line else 'f') for line in self.log()
                if line.startswith('python3 ') and (' -r ' in line or ' -f ' in line)]
        self.assertEqual(flow, ['r', 'f', 'r', 'f', 'r', 'f'], out)

    def test_f5_11_two_taps_with_a_double_reset_katapult(self):
        stub(self, 'python3', FLASHTOOL)
        with open(os.path.join(self.home, 'katapult', '.config'), 'w') as f:
            f.write('CONFIG_ENABLE_DOUBLE_RESET=y\n')
        rc, out = subprocess_run(self, [self.script, 'f103'], '\n', FAKE_FT_FAILS='2')
        self.assertIn('tap RESET on the toolhead TWICE, quickly (no BOOT)', out)


def subprocess_run(rig, argv, answers, **env):
    import subprocess
    r = subprocess.run(['bash'] + argv, env=dict(rig.env, **env), input=answers, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, timeout=60)
    return r.returncode, r.stdout


# ------------------------------------------------------------------------------------------- lock override
@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class LockOverride(Rig):
    def test_the_three_scripts_take_the_given_lock(self):
        import fcntl
        lock = os.path.join(self.tmp, 'held.lock')
        with open(lock, 'a') as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            for argv in ([FLASH, 'f407'], [INSTALL]):
                rc, out = self.run_script(argv, ARCO_MCU_LOCKS=lock)
                self.assertIn('Another MCU flash is running', out, argv)
                self.assertEqual(self.count('make'), 0, argv)
        # the Buster script runs from a stick; tests/test_audit_small_scripts.py McuFlashLock runs it with the lock
        for path in (FLASH, INSTALL, BUSTER):
            self.assertIn('${ARCO_MCU_LOCKS:-/run/lock/arco-mcuflash.lock /tmp/arco-mcuflash.lock}', read(path))


# ------------------------------------------------------------------------------------------- display texts
class PanelTexts(unittest.TestCase):
    MCU_KEYS = ('mcu_fail_katapult-noboot', 'mcu_fail_aborted-written', 'mcu_fail_build', 'mcu_fail_partial',
                'mcu_partial_t', 'mcu_partial_b', 'mcu_partial_info', 'mh_reset2_t', 'mh_reset2_b')

    def test_six_languages_the_font_holds_german_quotes(self):
        for table, keys in ((ownmcu.MSG, self.MCU_KEYS), (update.MSG, ('up_ams_untouched',))):
            for key in keys:
                texts = table[key]
                self.assertEqual(len(texts), 6, key)
                for i, t in enumerate(texts):
                    self.assertTrue(t.strip(), (key, LANGS[i]))
                    self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))
                    self.assertNotIn('„', t)
                    self.assertNotIn('“', t)

    def test_they_fit_where_they_are_shown(self):
        body_w, body_h = size('confirm', 't_body')
        title_w = size('confirm', 't_title')[0]
        wide_w, wide_h = size('mcuhelp', 't_wide')
        side_w, side_h = size('mcuhelp', 't_body')
        info_w, info_h = size('mcuflash', 't_info')
        for i in range(6):
            for key in ('mcu_fail_katapult-noboot', 'mcu_fail_aborted-written', 'mcu_fail_build', 'mcu_fail_partial',
                        'mcu_partial_b'):
                t = ownmcu.MSG[key][i]
                self.assertLessEqual(lines(t, body_w - 2), body_h // 25, (key, LANGS[i]))
            for key in ('mcu_fail_aborted-written', 'mcu_fail_partial', 'mcu_fail_build'):    # power-cycle page notes
                self.assertLessEqual(lines(ownmcu.MSG[key][i], wide_w - 2), wide_h // 25 - 3, (key, LANGS[i]))
            self.assertLessEqual(lines(ownmcu.MSG['mcu_partial_t'][i], title_w - 2), 1, LANGS[i])
            self.assertLessEqual(lines(ownmcu.MSG['mh_reset2_b'][i], side_w - 2), side_h // 25, LANGS[i])
            self.assertLessEqual(lines(ownmcu.MSG['mcu_partial_info'][i], info_w - 2), info_h // 25 + 0, LANGS[i])
            self.assertLessEqual(lines('AMS\r' + update.MSG['up_ams_untouched'][i], body_w - 2), body_h // 25,
                                 LANGS[i])


# ------------------------------------------------------------------------------------------- display MCU flash
class McuDisplay(McuBase):
    def body(self):
        return self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"').replace('\\r', '\r')

    def first(self, key):
        return self.s.msg(key).split('\r')[0][:25]

    def test_f5_2_partial_is_said_after_the_run(self):
        self.procs.append(FakeProc(['::start f103', '::step f103 flash', '::ask reset-twice',
                                    '::result f103 fail partial', '::finished']))
        task = self.start(self.s.mcu_flash(['f103']))
        self.settle()
        self.assertEqual(self.s.mcu_help, 'reset2')
        self.assertIn(self.s.msg('mh_reset2_t'), self.panel.desired.get(('mcuhelp', 't_title', 'txt'), ''))
        self.s.handle('mcuhelp:yes')
        self.settle()
        run_task(task)
        self.assertIn(self.first('mcu_fail_partial'), self.body())

    def test_f5_2_a_partial_record_is_offered_as_incomplete(self):
        with open(self.s.fw_path('f103-flash.state'), 'w') as f:
            f.write('partial 2026-12-14 10:00 -- firmware write broke off\n')
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertIn(self.s.msg('mcu_partial_t'), self.panel.desired[('confirm', 't_title', 'txt')])
        self.assertEqual(self.s.mcu_toolhead_info(), 'mcu_partial_info')

    def test_f5_4_a_failed_build_is_said(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 fail build', '::finished']))
        run_task(self.start(self.s.mcu_flash(['f407'])))
        self.assertIn(self.first('mcu_fail_build'), self.body())

    def test_f5_5_no_rom_bootloader_has_its_own_text(self):
        self.procs.append(FakeProc(['::start f103', '::fail katapult-noboot'], rc=1))
        run_task(self.start(self.s.mcu_flash(['f103'])))
        self.assertIn(self.first('mcu_fail_katapult-noboot'), self.body())

    def test_f5_9_the_open_question_comes_back(self):
        proc = FakeProc(['::start f103', '::ask reset-twice', '::result f103 ok', '::finished'])
        self.procs.append(proc)
        task = self.start(self.s.mcu_flash(['f103']))
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuhelp')
        self.panel.goto('home')                  # a panel restart, a page pushed in front
        self.s.mcu_help = None
        self.s.mcu_show()                        # More -> Power -> MCU firmware
        self.assertEqual(self.panel.current_page, 'mcuhelp')
        self.assertEqual(self.s.mcu_help, 'reset2')
        self.panel.goto('mcuflash')
        self.s.handle('mcu:open')
        self.assertEqual(self.panel.current_page, 'mcuhelp')
        self.s.handle('mcuhelp:yes')
        self.settle()
        run_task(task)
        self.assertEqual(proc.stdin.data, [b'yes\n'])
        self.s.mcu_show()                        # answered: the run page again
        self.assertEqual(self.panel.current_page, 'mcuflash')

    def test_f5_10_cut_short_after_a_write_shows_the_power_cycle(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::start host',
                                    '::fail aborted-written', '::powercycle'], rc=143))
        run_task(self.start(self.s.mcu_flash(['f407', 'host'])))
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertIn('mcu_fail_aborted-written', self.s.mcu_help_notes)
        with open(self.s.mcu_state_path()) as f:
            self.assertEqual(json.load(f)['stage'], 'powercycle')


def run_task(task):
    return asyncio.get_event_loop().run_until_complete(task)


# ------------------------------------------------------------------------------------------- F5-6 display
class AmsUntouchedOnThePanel(UpdateBase):
    def test_an_untouched_ams_is_no_waiting_ams(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.rc['ams'] = uu.AMS_UNTOUCHED
        self.open()
        self.go()
        self.yes()
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Am AMS wurde nichts geändert', self.body())
        self.assertNotIn('wiederholen', self.body())


class StaleMarker(UpdateBase):
    def setUp(self):
        super().setUp()
        self.s.settings.set(update.AMS_SETTING, True)
        self.fw = os.path.join(self.tmp, 'ams-firmware.bin')
        with open(self.fw, 'wb') as f:
            f.write(b'x')
        with open(uu.AMS_PENDING, 'w') as f:
            json.dump({'version': '25328', 'firmware': self.fw, 'port': '/dev/serial/by-id/ams', 'expect': [18, 18]},
                      f)
        self.stale = [True]

        def stale(pend=None):
            return self.stale.pop(0) if len(self.stale) > 1 else self.stale[0]
        p = mock.patch.object(uu, 'ams_pending_stale', stale)
        p.start()
        self.addCleanup(p.stop)

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.wait()

    def shown(self):
        return self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"') == 'AMS-Update nicht abgeschlossen'

    def test_an_ams_that_answers_drops_the_marker_without_asking(self):
        self.home()
        self.assertFalse(self.shown())
        self.assertFalse(os.path.exists(uu.AMS_PENDING))

    def test_a_waiting_ams_is_still_offered(self):
        self.stale = [False]
        self.home()
        self.assertTrue(self.shown())
        self.assertTrue(os.path.exists(uu.AMS_PENDING))

    def test_no_looks_again(self):
        self.stale = [False, True]
        self.home()
        self.assertTrue(self.shown())
        self.s.handle('confirm:no')
        self.wait()
        self.assertFalse(os.path.exists(uu.AMS_PENDING))


# ------------------------------------------------------------------------------------------- F5-6 / F5-12 package
class AmsPackage(unittest.TestCase):
    ENTRY = AmsStep.ENTRY
    setUp = AmsStep.setUp
    step = AmsStep.step

    def test_f5_6_untouched_takes_the_marker_back(self):
        self.rc = uu.AMS_UNTOUCHED
        self.assertEqual(self.step(), uu.AMS_UNTOUCHED)
        self.assertEqual(self.calls, [uu.AMS_RELEASE, 'run', uu.AMS_TAKE_BACK])
        self.assertIsNotNone(self.seen_marker)            # written while it ran, as before
        self.assertIsNone(uu.ams_pending())
        self.assertFalse(os.path.exists(uu.AMS_COPY))

    def test_f5_6_a_resume_keeps_its_marker(self):
        self.rc = 1
        self.step()
        self.rc = uu.AMS_UNTOUCHED
        with mock.patch.object(uu, 'ams_live', lambda: {}):
            self.assertNotEqual(uu.resume_ams(), 0)
        self.assertIsNotNone(uu.ams_pending())

    def test_f5_6_stale_only_when_that_unit_answers(self):
        pend = {'port': '/dev/serial/by-id/ams-unit-1'}
        self.assertTrue(uu.ams_pending_stale(pend))                    # setUp: arco_ams reads a version there
        with mock.patch.object(uu, 'ams_live', lambda: {}):
            self.assertFalse(uu.ams_pending_stale(pend))               # no Klipper: unknown, kept
        with mock.patch.object(uu, 'ams_live', lambda: {'port': '/dev/ttyACM1', 'version': None}):
            self.assertFalse(uu.ams_pending_stale(pend))               # waiting: no version
        self.assertFalse(uu.ams_pending_stale({'port': '/dev/serial/by-id/another'}))

    def test_f5_12_rescue_repeats_as_a_resume_on_the_named_port(self):
        with mock.patch.object(uu, 'ams_live', lambda: {}), \
                mock.patch.object(uu, 'file_sha256', lambda path, text=False: (
                    uu.AMS_UPDATER_SHA256 if text else '0' * 64)):
            self.assertEqual(uu.rescue_ams(self.fw, '/dev/serial/by-id/ams-unit-1'), 0)
        cmd = self.cmds[0]
        self.assertEqual(cmd[2:], ['--flash', uu.AMS_COPY, '/dev/serial/by-id/ams-unit-1', '--expect', 'H18-I18',
                                   '--resume'])
        self.assertEqual(self.calls, [uu.AMS_RELEASE, 'run', uu.AMS_TAKE_BACK])
        self.assertIsNone(uu.ams_pending())

    def test_f5_12_rescue_refuses_an_ams_that_answers(self):
        self.assertEqual(uu.rescue_ams(self.fw, '/dev/serial/by-id/ams-unit-1'), 1)
        self.assertEqual(self.calls, [])
        self.assertIsNone(uu.ams_pending())

    def test_f5_12_rescue_refuses_an_unknown_file(self):
        with mock.patch.object(uu, 'known_ams', lambda sha: None), mock.patch.object(uu, 'ams_live', lambda: {}):
            self.assertEqual(uu.rescue_ams(self.fw, '/dev/serial/by-id/ams-unit-1'), 1)
        self.assertEqual(self.calls, [])

    def test_f5_12_the_menu_entry_asks_before_it_runs(self):
        text = read(os.path.join(SCRIPTS, 'ams-menu.sh'))
        self.assertIn('4) ams_waiting;;', text)
        self.assertIn('waiting) ams_waiting;;', text)
        i = text.index('ams_waiting(){')
        body = text[i:text.index('\n}\n', i)]
        self.assertLess(body.index('[y/N]'), body.index('--yes'))
        self.assertIn('is_printing', body)


# ------------------------------------------------------------------------------------------- apply over SSH
class ApplyWhilePrinting(unittest.TestCase):
    """updatepkg apply/resume --yes: no display flash and no AMS step under a running print (U5-7 rest)"""

    def setUp(self):
        self.ran = []
        self.state = 'printing'
        for attr, new in (('load_ctx', lambda args: ('/pkg/manifest.json', {}, {}, {})),
                          ('build_plan', lambda comps, installed, sel: (['display', 'ams'], [])),
                          ('check_package_files', lambda *a: None),
                          ('run_steps', lambda *a: self.ran.append(a[-1])),
                          ('print_state', lambda: self.state)):
            p = mock.patch.object(uu, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def apply(self, yes):
        uu.cmd_apply(mock.Mock(select='all', yes=yes))

    def test_refused_while_printing_or_paused(self):
        for st in ('printing', 'paused'):
            self.state = st
            with self.assertRaises(SystemExit) as cm:
                self.apply(True)
            self.assertIn('[printing]', str(cm.exception.code))
        self.assertEqual(self.ran, [])

    def test_a_dry_run_and_an_idle_printer_go_on(self):
        self.apply(False)
        self.state = 'standby'
        self.apply(True)
        self.state = None                         # no answer: nothing prints then
        self.apply(True)
        self.assertEqual(self.ran, [True, False, False])



class PrintState(unittest.TestCase):
    def test_no_moonraker_is_no_state(self):
        with mock.patch.object(uu.urllib.request, 'urlopen', mock.Mock(side_effect=OSError('refused'))):
            self.assertIsNone(uu.print_state())

    def test_the_state_from_print_stats(self):
        import io
        body = io.BytesIO(json.dumps({'result': {'status': {'print_stats': {'state': 'paused'}}}}).encode())
        with mock.patch.object(uu.urllib.request, 'urlopen', mock.MagicMock(
                return_value=mock.MagicMock(__enter__=lambda s: body, __exit__=lambda s, *a: False))):
            self.assertEqual(uu.print_state(), 'paused')


class HostKeywords(unittest.TestCase):
    def test_space_and_printing_have_sentences(self):
        for kw in ('space', 'printing'):
            key = update.HOST_WHY[kw]
            texts = update.MSG[key]
            self.assertEqual(len(texts), 6, key)
            body_w, body_h = size('confirm', 't_body')
            for i, t in enumerate(texts):
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))
                self.assertLessEqual(lines('Unbound (Host)\r' + t, body_w - 2), body_h // 25, (key, LANGS[i]))


# ------------------------------------------------------------------------------------------- F5-6 / F5-15 writer
class FakeAmsPort(object):
    """an AMS in its update mode: answers the write counter's reset and every block, records what it got"""

    def __init__(self, fail_at=None, status=0):
        self.frames, self.fail_at, self.status = [], fail_at, status
        self.closed = False

    def write(self, data):
        self.frames.append(bytes(data))

    def wait(self, cmd, timeout):
        if cmd == amsup.CMD_RESET:
            return 0
        blocks = sum(1 for f in self.frames if f != amsup.RESET)
        if self.fail_at is not None and blocks == self.fail_at:
            return None
        return self.status

    def close(self):
        self.closed = True


def image(n):
    import struct
    # a made-up header that check_image accepts: a stack pointer in RAM, an odd (Thumb) start address in flash
    return struct.pack('<II', 0x20000000 | 0x4000, (0x08 << 24) | 0x1235) + bytes(range(256)) * ((n - 8) // 256) + b'\x01' * ((n - 8) % 256)


class AmsWriter(unittest.TestCase):
    def setUp(self):
        for target, attr, new in ((amsup.time, 'sleep', lambda s: None), (amsup, 'log', lambda msg: None)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def test_blocks_go_out_once_each_in_order(self):
        data = image(1000)
        blocks = amsup.image_blocks(data)
        port = FakeAmsPort()
        amsup.write_image(port, blocks)
        self.assertEqual(port.frames[0], amsup.RESET)
        want = [amsup.write_frame(amsup.ADDR_TOKEN + i * amsup.BLOCK, b) for i, b in enumerate(blocks)]
        self.assertEqual(port.frames[1:], want)
        self.assertEqual(b''.join(blocks)[:len(data)], data)

    def test_the_padding_rules(self):
        self.assertTrue(all(len(b) == amsup.BLOCK for b in amsup.image_blocks(image(1000))))
        # 8 bytes short of a full block in an unfinished page: one more block of padding follows
        blocks = amsup.image_blocks(image(amsup.BLOCK * 3 - 4))
        self.assertEqual(len(blocks), 4)
        self.assertEqual(blocks[-1], b'\xFF' * amsup.BLOCK)

    def test_no_answer_or_a_bad_status_stops_the_write(self):
        with self.assertRaises(amsup.Failed):
            amsup.write_image(FakeAmsPort(fail_at=3), amsup.image_blocks(image(1000)))
        with self.assertRaises(amsup.Failed):
            amsup.write_image(FakeAmsPort(status=2), amsup.image_blocks(image(1000)))

    def test_check_image_refuses_what_is_no_ams_firmware(self):
        amsup.check_image(image(1000))
        for bad in (b'\x00' * 4, b'\x00' * 64, image(amsup.APP_MAX)):
            with self.assertRaises(amsup.Failed):
                amsup.check_image(bad)

    def test_flash_refuses_untouched_before_the_update_mode(self):
        tmp = tempfile.mkdtemp()
        bad = os.path.join(tmp, 'bad.bin')
        with open(bad, 'wb') as f:
            f.write(b'not firmware at all')
        with self.assertRaises(amsup.Refused):
            amsup.flash(bad, 'PORT', (18, 18))
        with self.assertRaises(amsup.Refused):
            amsup.flash(os.path.join(tmp, 'missing.bin'), 'PORT', (18, 18))

    def test_a_failure_after_the_update_mode_is_no_refusal(self):
        tmp = tempfile.mkdtemp()
        fw = os.path.join(tmp, 'fw.bin')
        with open(fw, 'wb') as f:
            f.write(image(1000))
        port = FakeAmsPort()
        calls = []

        def enter(open_port, expect, resume=False):
            calls.append(resume)
            if resume:
                raise amsup.Refused('another model answers now')
            return port

        with mock.patch.object(amsup, 'enter_update_mode', enter), \
                mock.patch.object(amsup, 'write_image', mock.Mock(side_effect=amsup.Failed('cut'))):
            with self.assertRaises(amsup.Failed) as cm:
                amsup.flash(fw, 'PORT', (18, 18))
        self.assertNotIsInstance(cm.exception, amsup.Refused)
        self.assertEqual(calls, [False, True])

    def test_exit_status_three_when_untouched(self):
        with mock.patch.object(sys, 'argv', ['ams-update.py', '--flash', 'fw.bin', 'PORT', '--expect', 'H18-I18']), \
                mock.patch.object(amsup, 'flash', mock.Mock(side_effect=amsup.Refused('no answer'))):
            with self.assertRaises(SystemExit) as cm:
                amsup.main()
        self.assertEqual(cm.exception.code, amsup.EXIT_UNTOUCHED)
        self.assertEqual(amsup.EXIT_UNTOUCHED, uu.AMS_UNTOUCHED)

    def test_no_answer_without_resume_is_untouched(self):
        def never(open_port, timeout=15.0):
            raise amsup.Failed('no port')
        with mock.patch.object(amsup, 'open_retry', never):
            with self.assertRaises(amsup.Refused):
                amsup.enter_update_mode(None, (18, 18))

    def test_check_version_waits_for_the_version_line(self):
        answers = [b'', b'V-H18-I18-F25400']

        class P(object):
            def write(self, d):
                pass

            def read_all(self, t):
                return answers.pop(0)

            def close(self):
                pass
        with mock.patch.object(amsup, 'open_retry', lambda op, timeout=5.0: ('PORT', P())):
            self.assertEqual(amsup.check_version(), b'V-H18-I18-F25400')


# ------------------------------------------------------------------------------------------- F5-13 / F5-15 display
class TftUpload(unittest.TestCase):
    """tftflash._upload with the serial line replaced: what goes out, and what it says when the panel is silent"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, 'fw.tft')
        self.data = bytes(range(256)) * 40 + b'\x07' * 123          # 10363 bytes: three blocks
        with open(self.path, 'wb') as f:
            f.write(self.data)
        self.sent, self.written, self.bauds, self.acks = [], [], [], []
        self.ack_after_cmd = True
        self.closed = []
        for attr, new in (('inspect', lambda path: {'size': len(self.data)}),
                          ('_configure', lambda fd, baud: self.bauds.append(baud)),
                          ('_handshake', lambda fd: 'comok 1,30601-0,TJC8048X570_011N,52,10501,0,0,0x0'),
                          ('_send', lambda fd, payload, addr=False: self.sent.append(payload)),
                          ('_write_all', lambda fd, data: self.written.append(bytes(data))),
                          ('_read_ack', self.read_ack)):
            p = mock.patch.object(tftflash, attr, new)
            p.start()
            self.addCleanup(p.stop)
        if not hasattr(tftflash.os, 'O_NOCTTY'):            # Windows has no such flag
            p = mock.patch.object(tftflash.os, 'O_NOCTTY', 0, create=True)
            p.start()
            self.addCleanup(p.stop)
        for target, attr, new in ((tftflash.os, 'open', lambda path, flags: 99),
                                  (tftflash.os, 'close', lambda fd: self.closed.append(fd)),
                                  (tftflash.time, 'sleep', lambda s: None)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)
        # termios is None on Windows (tftflash imports it only where it exists)
        fake_termios = mock.Mock(TCIFLUSH=0, tcflush=lambda fd, what: None)
        p = mock.patch.object(tftflash, 'termios', fake_termios)
        p.start()
        self.addCleanup(p.stop)

    def read_ack(self, fd, timeout):
        if not self.written:
            return bytes([tftflash.ACK]) if self.ack_after_cmd else b''
        if self.acks:
            return self.acks.pop(0)
        return bytes([tftflash.ACK])

    def test_every_byte_goes_out_after_the_upload_command(self):
        prog = []
        tftflash._upload('/dev/ttyS1', self.path, prog.append, 230400)
        self.assertIn(('whmi-wri %d,230400,0' % len(self.data)).encode(), self.sent)
        self.assertEqual(b''.join(self.written), self.data)
        self.assertEqual([len(b) for b in self.written], [4096, 4096, len(self.data) - 8192])
        self.assertIn(230400, self.bauds)
        self.assertEqual(self.bauds[-1], 115200)                  # left at the rate a next run looks first
        self.assertEqual(prog[-1], 100)
        self.assertEqual(self.closed, [99])

    def test_no_0x05_writes_nothing_and_says_the_panel_may_wait(self):
        self.ack_after_cmd = False
        with self.assertRaises(tftflash.FlashError) as cm:
            tftflash._upload('/dev/ttyS1', self.path, None, 230400)
        self.assertEqual(self.written, [])
        msg = str(cm.exception)
        self.assertIn('nothing was written', msg)
        self.assertIn('upload screen', msg)
        self.assertNotIn('unchanged', msg)
        self.assertTrue(any(key == 'up_fe_panel' and rx.match(msg) for rx, key in update.FLASH_WHY), msg)

    def test_a_missing_ack_stops_at_once(self):
        self.acks = [bytes([tftflash.ACK]), b'']
        with self.assertRaises(tftflash.FlashError) as cm:
            tftflash._upload('/dev/ttyS1', self.path, None, 230400)
        self.assertEqual(len(self.written), 2)
        self.assertIn('no ack at', str(cm.exception))
        self.assertEqual(self.closed, [99])

    def test_a_silent_panel_gets_no_upload_command(self):
        with mock.patch.object(tftflash, '_handshake', lambda fd: None):
            with self.assertRaises(tftflash.FlashError):
                tftflash._upload('/dev/ttyS1', self.path, None, 230400)
        self.assertFalse(any(s.startswith(b'whmi-wri') for s in self.sent))


if __name__ == '__main__':
    unittest.main()
