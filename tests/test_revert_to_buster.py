"""The guided way back to Buster (audit 2026-11-30): everything is checked before the first write, one confirmation
covers every step, the steps run in order and the state reached is kept, so an abort can be continued.

  scripts/_arco-lib.sh a_revert_to_buster   checks the MCU files, the display file and the eMMC image before anything is
                                            written; one confirmation; MCUs, display, eMMC in that order; a state file
                                            in ~/.arco-unbound; the eMMC only once the MCUs and the display are settled
  scripts/_arco-lib.sh a_image_restore      a backup named as the original system goes the guided way, never alone
  revert-to-buster/flash-buster-mcus.sh     both files checked before anything is stopped; `check` touches nothing;
                                            cut short before a write, Klipper and the display start again; after a
                                            write began, it says what state each board is in (exit 3)
  arcoscreen/tftflash.py, flashcli.py       --factory refuses the kit's own display firmware however it is named, a
                                            checksum beside the file must match, and after the upload the panel must
                                            not answer the kit's version question

The shell tests need bash on a POSIX system (WSL: python3 -m unittest tests.test_revert_to_buster)."""
import hashlib
import importlib
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arcoscreen import tftflash   # noqa: E402

POSIX = os.name == 'posix' and bool(shutil.which('bash'))
BUSTER = os.path.join(ROOT, 'revert-to-buster', 'flash-buster-mcus.sh')
LIB = os.path.join(ROOT, 'scripts', '_arco-lib.sh')
KIT_TFT = os.path.join(ROOT, 'firmware', 'display', 'arco-unbound.tft')


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


def tft(path, body=b'', size=4096):
    """a .tft that passes tftflash.inspect: header, 800x480, declared size = file size"""
    head = bytearray(64)
    head[0:4] = b'\x00\x01CT'
    struct.pack_into('<HH', head, 0x0C, 800, 480)
    struct.pack_into('<I', head, 0x3C, size)
    data = bytes(head) + body
    data += b'\x00' * (size - len(data))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as fh:
        fh.write(data)


# ---------------------------------------------------------------------------------------------------- the menu
MENU_STUBS = {
    'sudo': r'''#!/bin/bash
echo "sudo $*" >> "$CALLS"
while [ $# -gt 0 ]; do case "$1" in -*) shift;; *=*) export "$1"; shift;; *) break;; esac; done
exec "$@"
''',
    # the factory display firmware check of flashcli (--check --factory): the verdict comes from the test
    'python3': r'''#!/bin/bash
echo "python3 $*" >> "$CALLS"
exit "${FAKE_TFT_RC:-0}"
''',
    'clear': '#!/bin/bash\nexit 0\n',
}
FB = r'''#!/bin/bash
echo "mcus $*" >> "$CALLS"
case "$1" in
  check) [ "${FAKE_MCU_CHECK_RC:-0}" = 0 ] && echo "  arco-f103-buster.bin: checksum OK"; exit "${FAKE_MCU_CHECK_RC:-0}";;
  *)     exit "${FAKE_MCU_RC:-0}";;
esac
'''
DISPLAY = r'''#!/bin/bash
echo "display-flash $*" >> "$CALLS"
exit "${FAKE_DISPLAY_RC:-0}"
'''
# what the menu needs of selfflash/install-unbound.sh: --check (verify, change nothing) and --arm
INSTALLER = r'''#!/bin/bash
echo "installer $* restoring=${ARCO_RESTORING:-0}" >> "$CALLS"
case " $* " in
  *" --check "*)
    if [ "${FAKE_IMG_RC:-0}" = 0 ]; then echo "  · checksum OK"; echo "CHECK OK image=x target=/dev/mmcblk9 raw=123"
    else echo "  ✗ sha256 MISMATCH -- aborting before touching the eMMC." >&2; fi
    exit "${FAKE_IMG_RC:-0}";;
  *" --arm "*)
    [ "${FAKE_ARM_RC:-0}" = 0 ] || echo "  ✗ not confirmed -- aborted, nothing changed." >&2
    exit "${FAKE_ARM_RC:-0}";;
esac
exit 2
'''


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Menu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-revert-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kit = os.path.join(self.tmp, 'kit')
        self.stick = os.path.join(self.tmp, 'stick')
        self.home = os.path.join(self.tmp, 'home')
        self.bin = os.path.join(self.tmp, 'bin')
        for d in (self.stick, self.home, self.bin):
            os.makedirs(d)
        os.makedirs(os.path.join(self.kit, 'scripts'))
        shutil.copy(LIB, os.path.join(self.kit, 'scripts'))
        write(os.path.join(self.kit, 'scripts', 'display-flash.sh'), DISPLAY, 0o755)
        write(os.path.join(self.kit, 'revert-to-buster', 'flash-buster-mcus.sh'), FB, 0o755)
        self.sf = os.path.join(self.kit, 'selfflash', 'install-unbound.sh')
        write(self.sf, INSTALLER, 0o755)
        for name, body in MENU_STUBS.items():
            write(os.path.join(self.bin, name), body, 0o755)
        self.calls = os.path.join(self.tmp, 'calls.log')
        open(self.calls, 'w').close()
        self.state = os.path.join(self.home, '.arco-unbound', 'revert-to-buster.state')
        self.img = os.path.join(self.stick, 'arco-buster.img.gz')
        write(self.img, 'not really gzip\n')
        write(self.img + '.sha256', '%s  arco-buster.img.gz\n' % ('0' * 64))
        tft(os.path.join(self.stick, 'factory.tft'))

    def menu(self, answers, func='a_revert_to_buster', **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], HOME=self.home, CALLS=self.calls,
                 KIT=self.kit, STICK=self.stick, SF=self.sf)
        e.update(env)
        drv = 'DIR="$KIT/scripts"; . "$DIR/_arco-lib.sh"; %s "$STICK" "$SF"; echo "RC=$?"' % func
        r = subprocess.run(['bash', '-c', drv], input=answers, env=e, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, encoding='utf-8', timeout=60)
        return r.stdout

    def log(self):
        return read(self.calls).splitlines()

    def writes(self):
        return [l for l in self.log() if l.startswith('mcus all') or l.startswith('display-flash')
                or (l.startswith('installer') and '--arm' in l)]

    def state_of(self):
        try:
            return dict(l.split('=', 1) for l in read(self.state).splitlines() if '=' in l)
        except OSError:
            return {}

    # ---- finding 1: the checks before the first write -------------------------------------------------------
    def test_a_damaged_image_stops_before_any_firmware_is_written(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_IMG_RC='1', FAKE_ARM_RC='1')
        self.assertEqual(self.writes(), [], out)
        self.assertTrue([l for l in self.log() if l.startswith('installer --check')], self.log())
        self.assertIn('Nothing was written', out)
        self.assertEqual(self.state_of(), {})

    def test_a_wrong_mcu_file_stops_before_anything(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_MCU_CHECK_RC='1')
        self.assertEqual(self.writes(), [], out)
        self.assertIn('Nothing was written', out)

    def test_the_display_file_is_checked_as_factory_firmware(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_TFT_RC='3')
        self.assertEqual(self.writes(), [], out)
        check = [l for l in self.log() if l.startswith('python3')]
        self.assertTrue(check and '--check' in check[0] and '--factory' in check[0], self.log())
        self.assertIn('factory.tft', check[0])

    def test_checks_first_one_confirmation_then_the_steps_in_order(self):
        out = self.menu('y\nREMOVE UNBOUND\n')
        self.assertIn('RC=0', out)
        log = self.log()
        order = [next(i for i, l in enumerate(log) if l.startswith(p)) for p in
                 ('mcus check', 'python3', 'installer --check', 'mcus all', 'display-flash', 'sudo ARCO_RESTORING=1 bash')]
        self.assertEqual(order[:3], sorted(order[:3]))
        self.assertLess(max(order[:3]), log.index('mcus all'))
        self.assertLess(log.index('mcus all'), next(i for i, l in enumerate(log) if l.startswith('display-flash')))
        arm = [l for l in log if l.startswith('installer') and '--arm' in l]
        self.assertEqual(len(arm), 1, log)
        self.assertIn('--yes', arm[0])                       # the one confirmation was the menu's
        self.assertIn('restoring=1', arm[0])
        self.assertLess(next(i for i, l in enumerate(log) if l.startswith('display-flash')), log.index(arm[0]))
        disp = [l for l in log if l.startswith('display-flash')][0]
        self.assertIn('--factory', disp)
        self.assertEqual(out.count('REMOVE UNBOUND'), 1, out)  # one question for the whole way
        confirm = out[:out.index('REMOVE UNBOUND')]
        for word in ('arco-buster.img.gz', 'factory.tft', '/dev/mmcblk9', 'MCU'):
            self.assertIn(word, confirm)
        st = self.state_of()
        self.assertEqual((st.get('mcus'), st.get('display'), st.get('emmc')), ('done', 'done', 'armed'), st)

    def test_no_at_the_confirmation_changes_nothing(self):
        out = self.menu('y\nno\n')
        self.assertEqual(self.writes(), [], out)
        self.assertEqual(self.state_of(), {})

    # ---- finding 1: the state per component and the way to continue -----------------------------------------
    def test_a_failed_display_step_is_kept_and_continued_there(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_DISPLAY_RC='1')
        self.assertNotIn('nothing changed', out.lower())
        self.assertNotIn('Nothing was written', out)
        self.assertEqual(self.state_of().get('mcus'), 'done')
        self.assertNotIn('--arm', ' '.join(self.log()))
        open(self.calls, 'w').close()
        out = self.menu('c\nREMOVE UNBOUND\n')
        self.assertIn('RC=0', out)
        log = self.log()
        self.assertNotIn('mcus all', log, out)                 # the MCUs are done: not again
        self.assertEqual(len([l for l in log if l.startswith('display-flash')]), 1, log)
        self.assertEqual(len([l for l in log if l.startswith('installer') and '--arm' in l]), 1, log)
        self.assertTrue([l for l in log if l.startswith('installer --check')], log)   # checked again first

    def test_a_no_at_the_emmc_step_is_not_reported_as_nothing_changed(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_ARM_RC='1')
        tail = out[out.index('nothing changed'):]             # the installer's own words, about the eMMC
        self.assertIn('MCUs', tail)
        self.assertIn('Buster firmware', tail)
        st = self.state_of()
        self.assertEqual((st.get('mcus'), st.get('display')), ('done', 'done'), st)
        self.assertNotEqual(st.get('emmc'), 'armed')

    def test_a_board_touched_by_a_failed_mcu_step_is_said(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_MCU_RC='3')
        self.assertEqual([l for l in self.writes() if not l.startswith('mcus all')], [], out)
        self.assertNotIn('nothing changed', out.lower())
        self.assertEqual(self.state_of().get('mcus'), 'partial')

    def test_an_mcu_step_that_wrote_nothing_leaves_no_state(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_MCU_RC='1')
        self.assertEqual(self.state_of(), {}, out)
        self.assertNotIn('display-flash', ' '.join(self.log()))

    def test_without_a_display_file_it_is_named_and_skipped(self):
        os.remove(os.path.join(self.stick, 'factory.tft'))
        out = self.menu('y\ny\nREMOVE UNBOUND\n')
        self.assertIn('RC=0', out)
        self.assertNotIn('display-flash', ' '.join(self.log()))
        self.assertEqual(self.state_of().get('display'), 'skipped')

    def test_the_kits_own_tft_by_name_is_not_offered(self):
        os.remove(os.path.join(self.stick, 'factory.tft'))
        tft(os.path.join(self.stick, 'Arco-Unbound-0.6.11.tft'))
        out = self.menu('y\nn\n')
        self.assertIn('No factory display firmware', out)
        self.assertEqual(self.writes(), [])

    # ---- finding 4: the restore menu and a backup of the original system --------------------------------------
    def test_restore_does_not_put_the_original_system_on_the_emmc_alone(self):
        os.remove(self.img)
        os.remove(self.img + '.sha256')
        img = os.path.join(self.stick, 'arco-emmc-backup-stock.img.gz')
        write(img, 'x\n')
        write(img + '.sha256', '%s  arco-emmc-backup-stock.img.gz\n' % ('0' * 64))
        out = self.menu('n\n', func='a_image_restore')
        self.assertEqual([l for l in self.log() if l.startswith('installer') and '--arm' in l], [], out)
        self.assertIn('going back to Buster', out)

    def test_restore_of_the_original_system_goes_the_guided_way(self):
        os.remove(self.img)
        os.remove(self.img + '.sha256')
        img = os.path.join(self.stick, 'arco-emmc-backup-stock.img.gz')
        write(img, 'x\n')
        write(img + '.sha256', '%s  arco-emmc-backup-stock.img.gz\n' % ('0' * 64))
        out = self.menu('y\ny\nREMOVE UNBOUND\n', func='a_image_restore')
        log = self.log()
        self.assertIn('mcus all', log, out)
        arm = [l for l in log if l.startswith('installer') and '--arm' in l]
        self.assertEqual(len(arm), 1, log)
        self.assertIn('--yes', arm[0])

    def test_restore_of_an_unbound_backup_is_as_before(self):
        os.remove(self.img)
        os.remove(self.img + '.sha256')
        img = os.path.join(self.stick, 'arco-emmc-backup-unbound.img.gz')
        write(img, 'x\n')
        write(img + '.sha256', '%s  arco-emmc-backup-unbound.img.gz\n' % ('0' * 64))
        out = self.menu('y\n', func='a_image_restore')
        arm = [l for l in self.log() if l.startswith('installer') and '--arm' in l]
        self.assertEqual(len(arm), 1, out)
        self.assertNotIn('mcus', ' '.join(self.log()))


# ---------------------------------------------------------------------------------------------------- the MCUs
MCU_STUBS = {
    'curl': '#!/bin/bash\nexit 7\n',
    'systemctl': r'''#!/bin/bash
echo "systemctl $*" >> "$CALLS"
what=klipper; case " $* " in *" arcoscreen "*) what=display;; esac
case " $* " in
  *" is-active "*) [ "$(cat "$STATE/$what" 2>/dev/null)" = 1 ]; exit $?;;
  *" stop "*)      echo 0 > "$STATE/$what";;
  *" start "*)     echo 1 > "$STATE/$what";;
esac
exit 0
''',
    'sudo': r'''#!/bin/bash
echo "sudo $*" >> "$CALLS"
while [ $# -gt 0 ]; do case "$1" in -u) shift 2;; -*) shift;; *=*) shift;; *) break;; esac; done
exec "$@"
''',
    'python3': r'''#!/bin/bash
echo "python3 $*" >> "$CALLS"
if [ -n "${FAKE_BLOCK:-}" ] && [[ "python3 $*" == *"$FAKE_BLOCK"* ]]; then : > "$STATE/blocked"; exec "$REAL_SLEEP" 60; fi
case " $* " in *" -f "*) exit "${FAKE_FLASH_RC:-0}";; esac
exit 0
''',
    'dfu-util': '#!/bin/bash\necho "dfu-util $*" >> "$CALLS"\necho "File downloaded successfully"\nexit 0\n',
    'lsusb': '#!/bin/bash\necho "Bus 001 Device 002: ID 0483:df11 STM Device in DFU Mode"\n',
    'sleep': '#!/bin/bash\nexit 0\n',
}


@unittest.skipUnless(POSIX and shutil.which('sha256sum'), 'needs bash and sha256sum on a POSIX system')
class BusterMcus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-buster-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.stick = os.path.join(self.tmp, 'stick')
        self.bin = os.path.join(self.tmp, 'bin')
        self.st = os.path.join(self.tmp, 'state')
        self.home = os.path.join(self.tmp, 'home')
        for d in (self.stick, self.bin, self.st, self.home):
            os.makedirs(d)
        shutil.copy(BUSTER, self.stick)
        self.script = os.path.join(self.stick, 'flash-buster-mcus.sh')
        self.f103 = os.path.join(self.stick, 'arco-f103-test.bin')
        self.f407 = os.path.join(self.stick, 'arco-f407-test.bin')
        for path, data in ((self.f103, b'f103 firmware'), (self.f407, b'f407 firmware')):
            with open(path, 'wb') as fh:
                fh.write(data)
        write(os.path.join(self.home, 'katapult', 'scripts', 'flashtool.py'), '# stand-in\n')
        for name, body in MCU_STUBS.items():
            write(os.path.join(self.bin, name), body, 0o755)
        self.calls = os.path.join(self.tmp, 'calls.log')
        open(self.calls, 'w').close()
        for what in ('klipper', 'display'):
            write(os.path.join(self.st, what), '1\n')
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], HOME=self.home,
                        CALLS=self.calls, STATE=self.st, REAL_SLEEP=shutil.which('sleep'),
                        # a lock of the test's own, not the machine's /run/lock one (2026-12-14)
                        ARCO_MCU_LOCKS=os.path.join(self.tmp, 'arco-mcuflash.lock'))
        self.env.pop('SUDO_USER', None)

    def sums(self, **override):
        lines = []
        for path in (self.f103, self.f407):
            with open(path, 'rb') as fh:
                h = hashlib.sha256(fh.read()).hexdigest()
            name = os.path.basename(path)
            lines.append('%s  %s' % (override.get(name, h), name))
        write(os.path.join(self.stick, 'SHA256SUMS.txt'), '\n'.join(lines) + '\n')

    def run_it(self, *args, **env):
        r = subprocess.run(['bash', self.script] + list(args), env=dict(self.env, **env), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', timeout=60)
        return r.returncode, r.stdout

    def log(self):
        return read(self.calls)

    def on(self, what):
        return read(os.path.join(self.st, what)).strip() == '1'

    def cut_short(self, sig, block, *args):
        out = os.path.join(self.tmp, 'out.txt')
        blocked = os.path.join(self.st, 'blocked')
        with open(out, 'w') as o:
            p = subprocess.Popen(['bash', self.script] + list(args), env=dict(self.env, FAKE_BLOCK=block),
                                 stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                end = time.time() + 30
                while time.time() < end and p.poll() is None and not os.path.exists(blocked):
                    time.sleep(0.05)
                self.assertIsNone(p.poll(), 'the script ended by itself:\n' + read(out))
                time.sleep(0.2)
                os.killpg(p.pid, sig)
                rc = p.wait(timeout=30)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
        return rc, read(out)

    def test_a_wrong_f407_checksum_stops_before_the_f103_is_touched(self):
        self.sums(**{'arco-f407-test.bin': '1' * 64})
        rc, out = self.run_it('all')
        self.assertEqual(rc, 1, out)
        self.assertNotIn('F103 OK', out)
        self.assertNotIn('flashtool', self.log())
        self.assertNotIn('stop klipper', self.log())
        self.assertTrue(self.on('klipper') and self.on('display'))

    def test_check_touches_nothing(self):
        self.sums()
        rc, out = self.run_it('check')
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count('checksum OK'), 2, out)
        self.assertNotIn('stop', self.log())
        self.assertNotIn('flashtool', self.log())
        self.sums(**{'arco-f103-test.bin': '0' * 64})
        rc, out = self.run_it('check')
        self.assertEqual(rc, 1, out)

    def test_both_good_still_flash(self):
        self.sums()
        rc, out = self.run_it('all')
        self.assertEqual(rc, 0, out)
        self.assertIn('-f %s' % self.f103, self.log())
        self.assertIn('dfu-util', self.log())
        self.assertTrue(self.on('display'))                 # the display runs again
        self.assertFalse(self.on('klipper'))                # Klipper stays off: v0.13 host, v0.11 chips

    def test_a_hangup_before_the_first_write_starts_klipper_and_the_display_again(self):
        self.sums()
        rc, out = self.cut_short(signal.SIGHUP, 'import serial', 'all')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('flashtool', self.log())
        self.assertTrue(self.on('klipper'), out + self.log())
        self.assertTrue(self.on('display'), out + self.log())

    def test_a_hangup_during_a_write_says_what_state_each_board_is_in(self):
        self.sums()
        rc, out = self.cut_short(signal.SIGHUP, ' -f ', 'all')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('F103', out[out.index('interrupted'):])
        self.assertIn('F407', out[out.index('interrupted'):])
        self.assertIn('not touched', out)
        self.assertTrue(self.on('display'), out)

    def test_a_failed_write_exits_3_and_leaves_the_next_board_alone(self):
        self.sums()
        rc, out = self.run_it('all', FAKE_FLASH_RC='1')
        self.assertEqual(rc, 3, out)
        self.assertNotIn('dfu-util', self.log())
        self.assertIn('F407: not touched', out)


# ---------------------------------------------------------------------------------------------------- the display
class KitFirmware(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kitdir = os.path.join(self.tmp, 'fw')
        tft(os.path.join(self.kitdir, 'arco-unbound.tft'), b'kit firmware bytes', 8192)
        write(os.path.join(self.kitdir, 'VERSION'), '9.9.9\n')
        p = mock.patch.object(tftflash, 'KIT_DIR', self.kitdir)
        p.start()
        self.addCleanup(p.stop)

    def test_a_renamed_copy_of_the_kit_firmware_is_recognised(self):
        copy = os.path.join(self.tmp, 'stick', 'factory.tft')
        os.makedirs(os.path.dirname(copy))
        shutil.copy(os.path.join(self.kitdir, 'arco-unbound.tft'), copy)
        tftflash.inspect(copy)                               # the header check alone lets it through
        self.assertIn('9.9.9', tftflash.kit_firmware(copy))

    def test_the_kits_name_inside_is_recognised(self):
        other = os.path.join(self.tmp, 'older.tft')
        tft(other, b'\x00' * 5000 + b'"About Arco Unbound"', 8192)
        self.assertTrue(tftflash.kit_firmware(other))

    def test_by_name(self):
        f = os.path.join(self.tmp, 'Arco-Unbound-1.0.tft')
        tft(f)
        self.assertTrue(tftflash.kit_firmware(f))

    def test_a_factory_file_is_not_the_kits(self):
        f = os.path.join(self.tmp, 'ARCO_factory.tft')
        tft(f, b'some other firmware')
        self.assertIsNone(tftflash.kit_firmware(f))

    @unittest.skipUnless(os.path.isfile(KIT_TFT), 'the kit display firmware is not in this tree')
    def test_the_real_kit_firmware_carries_the_mark(self):
        self.assertTrue(tftflash.carries_kit_text(KIT_TFT))

    def test_a_checksum_beside_the_file_must_match(self):
        f = os.path.join(self.tmp, 'factory.tft')
        tft(f, b'factory')
        self.assertIsNone(tftflash.factory_sum(f))           # none known: nothing to compare
        with open(f, 'rb') as fh:
            h = hashlib.sha256(fh.read()).hexdigest()
        write(f + '.sha256', '%s  factory.tft\n' % h)
        self.assertTrue(tftflash.factory_sum(f))
        write(f + '.sha256', '%s  factory.tft\n' % ('0' * 64))
        with self.assertRaises(tftflash.FlashError):
            tftflash.factory_sum(f)


class AfterFactoryUpload(unittest.TestCase):
    def run_check(self, answers, comok='comok 1,30601-0,TJC8048X550'):
        asked = []

        def ask(port, expr, baud, timeout):
            asked.append(expr)
            return answers.pop(0) if answers else b''
        with mock.patch.object(tftflash, 'ask', ask), mock.patch.object(tftflash, 'alive', lambda port: comok):
            ok, text = tftflash.after_factory_upload('/dev/ttyS1', sleep=lambda s: None)
        return ok, text, asked

    def test_the_kit_firmware_answering_its_version_fails(self):
        ok, text, asked = self.run_check([b'', b'\x70' + b'0.6.11' + tftflash.TERM])
        self.assertFalse(ok)
        self.assertIn('0.6.11', text)
        self.assertEqual(asked[0], 'boot.va_ver.txt')

    def test_no_version_and_a_panel_that_answers_passes(self):
        ok, text, asked = self.run_check([b'\x1a' + tftflash.TERM])
        self.assertTrue(ok, text)
        self.assertEqual(len(asked), tftflash.AFTER_TRIES)

    def test_a_silent_panel_fails(self):
        ok, text, _ = self.run_check([], comok=None)
        self.assertFalse(ok)

    def test_text_answer(self):
        self.assertEqual(tftflash.text_answer(b'\x88\xff\xff\xff\x70abc\xff\xff\xff'), 'abc')
        self.assertIsNone(tftflash.text_answer(b'\x1a\xff\xff\xff'))
        self.assertIsNone(tftflash.text_answer(b''))


@unittest.skipUnless(os.name == 'posix' and tftflash.termios is not None, 'needs a pty')
class AskOverAPty(unittest.TestCase):
    def test_ask_sends_get_and_reads_the_answer(self):
        import pty
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        name = os.ttyname(slave)
        got = []

        def panel():
            buf = b''
            end = time.time() + 5
            while time.time() < end and not buf.endswith(tftflash.TERM):
                try:
                    buf += os.read(master, 64)
                except OSError:
                    break
            got.append(buf)
            os.write(master, b'\x70' + b'0.6.11' + tftflash.TERM)
        t = threading.Thread(target=panel)
        t.start()
        try:
            raw = tftflash.ask(name, 'boot.va_ver.txt', 115200, 3.0)
        finally:
            t.join(10)
            os.close(slave)
        self.assertEqual(got[0], b'get boot.va_ver.txt' + tftflash.TERM)
        self.assertEqual(tftflash.text_answer(raw), '0.6.11')


def flashcli_module():
    if 'arcoscreen.flashcli' not in sys.modules:
        try:
            import fcntl  # noqa: F401
        except ImportError:                          # Windows: flashcli needs it only for the panel lock
            sys.modules['fcntl'] = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_NB=4)
    return importlib.import_module('arcoscreen.flashcli')


class FlashCliFactory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cli = flashcli_module()
        self.kitdir = os.path.join(self.tmp, 'fw')
        tft(os.path.join(self.kitdir, 'arco-unbound.tft'), b'kit firmware bytes', 8192)
        write(os.path.join(self.kitdir, 'VERSION'), '9.9.9\n')
        self.factory = os.path.join(self.tmp, 'stick', 'factory.tft')
        tft(self.factory, b'factory bytes', 8192)
        self.flashed = []
        self.after = (True, 'the panel answers')
        OwnScreen = self.cli.OwnScreen
        fake_fcntl = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_NB=4)
        for p in (mock.patch.object(tftflash, 'KIT_DIR', self.kitdir),
                  mock.patch.object(OwnScreen, 'PANEL_LOCK', os.path.join(self.tmp, 'panel.lock')),
                  mock.patch.object(OwnScreen, 'FW_STATE', os.path.join(self.tmp, 'st', 'display-flash.state')),
                  mock.patch.object(self.cli, 'fcntl', fake_fcntl),
                  mock.patch.object(tftflash, 'flash', lambda *a, **k: self.flashed.append(a) or 'comok 1'),
                  mock.patch.object(tftflash, 'after_factory_upload', lambda port, **k: self.after)):
            p.start()
            self.addCleanup(p.stop)

    def main(self, *argv):
        with mock.patch('sys.stdout'):
            return self.cli.main(list(argv))

    def test_a_renamed_kit_firmware_is_refused_by_the_check(self):
        renamed = os.path.join(self.tmp, 'stick', 'ARCO_V1.tft')
        shutil.copy(os.path.join(self.kitdir, 'arco-unbound.tft'), renamed)
        self.assertEqual(self.main('--check', '--factory', renamed), 3)
        self.assertEqual(self.main('--factory', renamed), 3)
        self.assertEqual(self.flashed, [])

    def test_a_factory_file_passes_the_check(self):
        self.assertEqual(self.main('--check', '--factory', self.factory), 0)
        self.assertEqual(self.flashed, [])

    def test_a_wrong_checksum_beside_it_is_refused(self):
        write(self.factory + '.sha256', '%s  factory.tft\n' % ('0' * 64))
        self.assertEqual(self.main('--check', '--factory', self.factory), 3)

    def test_after_the_upload_the_panel_must_not_be_the_kits(self):
        self.assertEqual(self.main('--factory', self.factory), 0)
        self.assertEqual(len(self.flashed), 1)
        self.after = (False, 'the panel answers the kit version question with 9.9.9')
        self.assertEqual(self.main('--factory', self.factory), 4)

    def test_kit_and_factory_together_is_an_error(self):
        with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
            self.main('--kit', '--factory', self.factory)


if __name__ == '__main__':
    unittest.main()
