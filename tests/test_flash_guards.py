"""The scripts that stop Klipper, take the panel or arm the eMMC flash (audit 2026-11-26).

  * scripts/flash_mcus.sh, install-katapult.sh, display-flash.sh and revert-to-buster/flash-buster-mcus.sh refuse
    while a print is running or paused -- asked through Moonraker, and no answer is no refusal;
  * cut short (Ctrl+C, an SSH session that drops, a kill) they start again what they stopped, once;
  * selfflash: an arming holds for one boot (the one-shot unit of install-unbound.sh, for the flash as for the
    backup), --disarm takes the unit along, and the initramfs flasher boots on when its target is missing.

The scripts run for real, with stand-ins for curl / systemctl / sudo / make / python3 in front of PATH; nothing
outside the test's own directory is touched.   python3 -m unittest tests.test_flash_guards   (POSIX only)
"""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
BUSTER = os.path.join(ROOT, 'revert-to-buster', 'flash-buster-mcus.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()

STUBS = {
    # Moonraker's answer to print_stats, or nobody there
    'curl': r'''#!/bin/bash
[ "${FAKE_PRINT_STATE:-standby}" = down ] && exit 7
printf '{"result": {"eventtime": 1.0, "status": {"print_stats": {"filename": "a.gcode", "state": "%s", "message": ""}}}}\n' "${FAKE_PRINT_STATE:-standby}"
''',
    # klipper / arcoscreen: is-active from a state file, stop and start write it; every call is logged
    'systemctl': r'''#!/bin/bash
echo "systemctl $*" >> "$CALLS"
what=klipper; case " $* " in *" arcoscreen "*) what=display;; esac
case " $* " in
  *" is-active "*) [ "$(cat "$STATE/$what" 2>/dev/null)" = 1 ]; exit $?;;
  *" stop "*)      echo 0 > "$STATE/$what";;
  *" start "*)     echo 1 > "$STATE/$what";;
  *" status "*)    echo "klipper.service - stand-in";;
esac
exit 0
''',
    # runs the other stand-ins, logs everything else; -n fails on request (no cached password), the root
    # helper of the display always works (sudoers, no password)
    'sudo': r'''#!/bin/bash
echo "sudo $*" >> "$CALLS"
n=0
while [ $# -gt 0 ]; do case "$1" in -n) n=1; shift;; -u) shift 2;; *=*) shift;; *) break;; esac; done
[ $# -gt 0 ] || exit 0
if [ "$1" = /usr/local/sbin/arco-mcuflash ]; then
  echo "helper $2" >> "$CALLS"
  case "$2" in klipper-stop) echo 0 > "$STATE/klipper";; klipper-start) echo 1 > "$STATE/klipper";; esac
  exit 0
fi
[ "$n" = 1 ] && [ "${FAKE_SUDO_N_FAILS:-0}" = 1 ] && exit 1
cmd="$STUBDIR/$(basename "$1")"; shift
[ -x "$cmd" ] && exec "$cmd" "$@"
exit 0
''',
    # the build and the F407 write; blocks on request so the test can cut the script short
    'make': r'''#!/bin/bash
echo "make $*" >> "$CALLS"
if [ -n "${FAKE_BLOCK:-}" ] && [[ "make $*" == *"$FAKE_BLOCK"* ]]; then : > "$STATE/blocked"; exec "$REAL_SLEEP" 60; fi
case " $* " in
  *" flash "*) [[ "$*" == *stm32f407* ]] && echo "File downloaded successfully";;
  *" clean "*|*" olddefconfig "*|*" menuconfig "*) ;;
  *) mkdir -p out && : > out/katapult.bin && : > out/klipper.bin;;
esac
exit 0
''',
    'python3': r'''#!/bin/bash
echo "python3 $*" >> "$CALLS"
if [ -n "${FAKE_BLOCK:-}" ] && [[ "python3 $*" == *"$FAKE_BLOCK"* ]]; then : > "$STATE/blocked"; exec "$REAL_SLEEP" 60; fi
exit "${FAKE_PY_RC:-0}"
''',
    'lsusb': r'''#!/bin/bash
[ -n "${FAKE_LSUSB:-}" ] && echo "$FAKE_LSUSB"
exit 0
''',
    'id': r'''#!/bin/bash
[ "${FAKE_ROOT:-0}" = 1 ] && [ "$*" = "-u" ] && { echo 0; exit 0; }
exec "$REAL_ID" "$@"
''',
    'sleep': '#!/bin/bash\nexit 0\n',
    'fuser': '#!/bin/bash\nexit 1\n',
    'stm32flash': '#!/bin/bash\necho "stm32flash $*" >> "$CALLS"\nexit 0\n',
    'dfu-util': '#!/bin/bash\necho "dfu-util $*" >> "$CALLS"\nexit 0\n',
    'git': '#!/bin/bash\necho "git $*" >> "$CALLS"\nexit 0\n',
    'update-initramfs': '#!/bin/bash\necho "update-initramfs $*" >> "$CALLS"\nexit 0\n',
}


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-flash-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.stubs = os.path.join(self.tmp, 'bin')
        self.state = os.path.join(self.tmp, 'state')
        self.home = os.path.join(self.tmp, 'home')
        self.klipper = os.path.join(self.tmp, 'klipper')
        self.katapult = os.path.join(self.tmp, 'katapult')
        for d in (self.stubs, self.state, self.home, self.klipper, self.katapult):
            os.makedirs(d)
        for name, body in STUBS.items():
            path = os.path.join(self.stubs, name)
            with open(path, 'w', newline='\n') as f:
                f.write(body)
            os.chmod(path, 0o755)
        self.calls = os.path.join(self.tmp, 'calls.log')
        open(self.calls, 'w').close()
        self.set_state('klipper', 1)
        self.set_state('display', 1)
        self.env = dict(os.environ, PATH=self.stubs + os.pathsep + os.environ['PATH'], HOME=self.home,
                        CALLS=self.calls, STATE=self.state, STUBDIR=self.stubs,
                        REAL_SLEEP=shutil.which('sleep'), REAL_ID=shutil.which('id'),
                        ARCO_KLIPPER_DIR=self.klipper, ARCO_KATAPULT_DIR=self.katapult,
                        # a lock of the test's own (2026-12-14): the machine's /run/lock/arco-mcuflash.lock was taken,
                        # and tests running side by side found it held by each other
                        ARCO_MCU_LOCKS=os.path.join(self.tmp, 'arco-mcuflash.lock'))
        for k in ('SUDO_USER', 'ARCO_MCU_UI', 'ARCO_KATAPULT_INLINE', 'ARCO_DISPLAY_PAUSED'):
            self.env.pop(k, None)

    def set_state(self, what, on):
        with open(os.path.join(self.state, what), 'w') as f:
            f.write('%d\n' % on)

    def log(self):
        with open(self.calls) as f:
            return f.read().splitlines()

    def count(self, text):
        return sum(1 for line in self.log() if text in line)

    def started(self, text):
        """calls of a stand-in itself (not the "sudo ..." line that led to it)"""
        return sum(1 for line in self.log() if line.startswith(text))

    def ctl(self, text):
        """calls that reached systemctl (a "sudo systemctl ..." line is the same call on its way there)"""
        return sum(1 for line in self.log() if line.startswith('systemctl ') and text in line)

    def run_script(self, argv, **env):
        r = subprocess.run(['bash'] + argv, env=dict(self.env, **env), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        return r.returncode, r.stdout

    def cut_short(self, argv, sig, until=None, **env):
        """start the script as a terminal would (its own process group), wait until it blocks -- a stand-in that
        sleeps, or `until` in its output -- then send the signal to the whole group, as Ctrl+C or a hang-up does"""
        out = os.path.join(self.tmp, 'out.txt')
        blocked = os.path.join(self.state, 'blocked')
        with open(out, 'w') as o:
            p = subprocess.Popen(['bash'] + argv, env=dict(self.env, **env), stdin=subprocess.PIPE, stdout=o,
                                 stderr=subprocess.STDOUT, start_new_session=True)
            try:
                end = time.time() + 30
                while time.time() < end and p.poll() is None:
                    if until is None and os.path.exists(blocked):
                        break
                    if until is not None and until in read(out):
                        break
                    time.sleep(0.05)
                self.assertIsNone(p.poll(), 'the script ended by itself:\n' + read(out))
                time.sleep(0.2)
                os.killpg(p.pid, sig)
                rc = p.wait(timeout=30)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                p.stdin.close()
        return rc, read(out)


class McuFlash(Rig):
    SCRIPT = os.path.join(SCRIPTS, 'flash_mcus.sh')

    def test_refused_while_printing_before_anything_is_stopped(self):
        for state in ('printing', 'paused'):
            rc, out = self.run_script([self.SCRIPT, 'f407'], FAKE_PRINT_STATE=state)
            self.assertEqual(rc, 1, out)
            self.assertIn('This printer is %s right now' % state, out)
            self.assertEqual(self.ctl(' stop '), 0, self.log())
            self.assertEqual(self.count('make'), 0)

    def test_the_display_gets_a_reason(self):
        rc, out = self.run_script([self.SCRIPT, '--ui', 'display', 'host'], FAKE_PRINT_STATE='printing')
        self.assertEqual(rc, 1)
        self.assertIn('::fail printing', out)
        self.assertEqual(self.count('helper'), 0)

    def test_no_answer_from_moonraker_is_no_refusal(self):
        """Klipper down is when an MCU gets flashed"""
        rc, out = self.run_script([self.SCRIPT, 'f407'], FAKE_PRINT_STATE='down')
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ctl('stop klipper'), 1)

    def test_a_regular_run_starts_everything_once(self):
        rc, out = self.run_script([self.SCRIPT, 'f407'])            # no F407 in reach: nothing written
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ctl('stop klipper'), 1)
        self.assertEqual(self.ctl('start klipper'), 1, self.log())
        self.assertEqual(self.ctl('--user stop arcoscreen'), 1)
        self.assertEqual(self.ctl('--user start arcoscreen'), 1, self.log())
        self.assertNotIn('ended before it was done', out)

    def test_cut_short_it_starts_klipper_and_the_display_again(self):
        for sig, code in ((signal.SIGINT, 130), (signal.SIGHUP, 129), (signal.SIGTERM, 143)):
            self.setUp()
            rc, out = self.cut_short([self.SCRIPT, 'f407'], sig, FAKE_BLOCK='config.stm32f407 -j4')
            self.assertEqual(rc, code, out)
            self.assertIn('ended before it was done', out)
            self.assertEqual(self.ctl('start klipper'), 1, self.log())
            self.assertEqual(self.ctl('--user start arcoscreen'), 1, self.log())

    def test_cut_short_without_a_cached_password_the_root_helper_starts_klipper(self):
        if os.geteuid() == 0:
            self.skipTest('root needs no sudo')
        rc, out = self.cut_short([self.SCRIPT, 'f407'], signal.SIGHUP, FAKE_BLOCK='config.stm32f407 -j4',
                                 FAKE_SUDO_N_FAILS='1')
        self.assertEqual(rc, 129, out)
        self.assertEqual(self.count('helper klipper-start'), 1, self.log())

    def test_what_was_not_running_is_not_started(self):
        self.set_state('klipper', 0)
        self.set_state('display', 0)
        rc, out = self.cut_short([self.SCRIPT, 'f407'], signal.SIGINT, FAKE_BLOCK='config.stm32f407 -j4')
        self.assertEqual(rc, 130, out)
        self.assertEqual(self.ctl('start klipper'), 0, self.log())
        self.assertEqual(self.ctl('start arcoscreen'), 0, self.log())

    def test_cut_short_after_a_written_mcu_klipper_stays_down_for_the_power_cycle(self):
        rc, out = self.cut_short([self.SCRIPT, 'f407', 'host'], signal.SIGINT, FAKE_BLOCK='config.linux -j4',
                                 FAKE_LSUSB='Bus 001 Device 004: ID 0483:df11 STMicroelectronics')
        self.assertEqual(rc, 130, out)
        self.assertIn('firmware WRITTEN OK', out)
        self.assertIn('POWER-CYCLE the printer', out)
        self.assertEqual(self.ctl('start klipper'), 0, self.log())
        self.assertEqual(self.ctl('--user start arcoscreen'), 1)

    def test_from_the_display_the_helper_starts_klipper_and_the_page_gets_a_reason(self):
        """arcoscreen is the parent in display mode: when its service goes away the script gets SIGTERM"""
        rc, out = self.cut_short([self.SCRIPT, '--ui', 'display', 'host'], signal.SIGTERM,
                                 FAKE_BLOCK='config.linux -j4')
        self.assertEqual(rc, 143, out)
        self.assertEqual(self.count('helper klipper-stop'), 1)
        self.assertEqual(self.count('helper klipper-start'), 1, self.log())
        self.assertIn('::fail aborted', out)


class Katapult(Rig):
    SCRIPT = os.path.join(SCRIPTS, 'install-katapult.sh')
    CONFIG = ('CONFIG_MACH_STM32F103=y\nCONFIG_STM32_CLOCK_REF_8M=y\nCONFIG_STM32_APP_START_2000=y\n'
              'CONFIG_STM32_SERIAL_USART1=y\nCONFIG_SERIAL_BAUD=250000\nCONFIG_LAUNCH_APP_ADDRESS=0x8002000\n')

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.katapult, '.config'), 'w') as f:
            f.write(self.CONFIG)

    def test_refused_while_printing(self):
        rc, out = self.run_script([self.SCRIPT], FAKE_PRINT_STATE='printing')
        self.assertEqual(rc, 1, out)
        self.assertIn('installing Katapult stops Klipper', out)
        self.assertEqual(self.log(), [])

    def test_cut_short_at_the_button_question_it_puts_everything_back(self):
        rc, out = self.cut_short([self.SCRIPT], signal.SIGINT, until='Press ENTER here.')
        self.assertEqual(rc, 130, out)
        self.assertEqual(self.ctl('stop klipper'), 1)
        self.assertEqual(self.ctl('start klipper'), 1, self.log())
        self.assertEqual(self.ctl('--user start arcoscreen'), 1, self.log())
        self.assertEqual(self.started('stm32flash '), 0)

    def test_called_by_the_mcu_flash_it_leaves_both_to_the_caller(self):
        rc, out = self.cut_short([self.SCRIPT], signal.SIGINT, until='Press ENTER here.',
                                 ARCO_KATAPULT_INLINE='1', ARCO_DISPLAY_PAUSED='1', FAKE_PRINT_STATE='printing')
        self.assertEqual(rc, 130, out)                     # not refused: the caller asked, Klipper is down already
        self.assertEqual(self.ctl('start klipper'), 0, self.log())
        self.assertEqual(self.ctl('start arcoscreen'), 0)


class DisplayFlash(Rig):
    SCRIPT = os.path.join(SCRIPTS, 'display-flash.sh')

    def test_refused_while_printing(self):
        for state in ('printing', 'paused'):
            rc, out = self.run_script([self.SCRIPT], FAKE_PRINT_STATE=state)
            self.assertEqual(rc, 5, out)                       # refused before anything was sent (2026-12-14)
            self.assertEqual(self.ctl(' stop '), 0, self.log())

    def test_the_service_is_started_once_whatever_the_flash_says(self):
        for want in (0, 3):
            self.setUp()
            rc, out = self.run_script([self.SCRIPT], FAKE_PY_RC=str(want))
            self.assertEqual(rc, want, out)
            self.assertEqual(self.started('python3 -m arcoscreen.flashcli'), 1)
            self.assertEqual(self.ctl('--user stop arcoscreen'), 1)
            self.assertEqual(self.ctl('--user start arcoscreen'), 1, self.log())

    def test_cut_short_the_service_comes_back(self):
        for sig, code in ((signal.SIGINT, 130), (signal.SIGHUP, 129)):
            self.setUp()
            rc, out = self.cut_short([self.SCRIPT], sig, FAKE_BLOCK='arcoscreen.flashcli')
            self.assertEqual(rc, code, out)
            self.assertEqual(self.ctl('--user start arcoscreen'), 1, self.log())
            self.assertIn('starting the display service again', out)


class BusterMcus(Rig):
    """runs from a stick: its own copy of the question, no kit beside it"""

    def setUp(self):
        super().setUp()
        self.stick = os.path.join(self.tmp, 'stick')
        os.makedirs(self.stick)
        shutil.copy(BUSTER, self.stick)
        open(os.path.join(self.stick, 'arco-f103-test.bin'), 'w').close()
        self.script = os.path.join(self.stick, 'flash-buster-mcus.sh')

    def test_refused_while_printing(self):
        rc, out = self.run_script([self.script, 'f103'], FAKE_PRINT_STATE='paused')
        self.assertEqual(rc, 1, out)
        self.assertIn('This printer is paused right now', out)
        self.assertEqual(self.ctl(' stop '), 0, self.log())

    def test_no_answer_is_no_refusal(self):
        rc, out = self.run_script([self.script, 'f103'], FAKE_PRINT_STATE='down')
        self.assertNotIn('right now', out)                 # past the print question
        self.assertEqual(rc, 1)                            # no flashtool in this home: reported, not hidden
        self.assertIn('Katapult flashtool not found', out)
        # found before anything is stopped (2026-11-30): Klipper is not touched for a run that cannot flash
        self.assertEqual(self.ctl('stop klipper'), 0, out)


class OneBootArming(Rig):
    """selfflash/install-unbound.sh: the unit that takes an arming back, and --disarm taking the unit along"""

    def setUp(self):
        super().setUp()
        self.sd = os.path.join(self.tmp, 'etc-arco-selfflash')
        self.it = os.path.join(self.tmp, 'initramfs-tools')
        self.units = os.path.join(self.tmp, 'systemd')
        os.makedirs(self.units)
        self.env.update(ARCO_STATE_DIR=self.sd, ARCO_INITRAMFS_DIR=self.it, ARCO_SYSTEMD_DIR=self.units,
                        ARCO_SELFFLASH_TEST='1', FAKE_ROOT='1')

    def armed(self, conf='flash.conf'):
        for path in (os.path.join(self.sd, conf), os.path.join(self.it, 'hooks', 'arco-emmc-flash'),
                     os.path.join(self.it, 'scripts', 'init-premount', 'arco-emmc-flash')):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'w').close()

    def harness(self, body):
        """the unit's functions out of the installer, run with this test's directories"""
        path = os.path.join(self.tmp, 'harness.sh')
        with open(path, 'w', newline='\n') as f:
            f.write('set -uo pipefail\nSTATE_DIR="$ARCO_STATE_DIR"\nnote(){ echo "note: $*"; }\n'
                    'warn(){ echo "warn: $*"; }\n'
                    'eval "$(sed -n \'/^SYSTEMD_DIR=/,/^# A writable directory on a mounted USB stick/p\' "$1")"\n'
                    + body + '\n')
        return self.run_script([path, INSTALLER])

    def test_arming_writes_the_unit_and_keeps_a_copy_of_the_script(self):
        old = os.path.join(self.units, 'arco-backup-disarm.service')
        open(old, 'w').close()
        rc, out = self.harness('install_autodisarm flash')
        self.assertEqual(rc, 0, out)
        copy = os.path.join(self.sd, 'install-unbound.sh')
        self.assertTrue(os.path.isfile(copy), out)
        unit = read(os.path.join(self.units, 'arco-selfflash-disarm.service'))
        self.assertIn('ExecStart=/bin/bash "%s" --disarm' % copy, unit)
        self.assertIn('WantedBy=multi-user.target', unit)
        self.assertNotIn('ExecStartPost', unit)            # --disarm removes the unit; a failed one tries again
        self.assertFalse(os.path.exists(old))              # the unit's earlier name does not stay beside it
        self.assertEqual(self.ctl(''), 0)                 # not the system's unit directory: nothing enabled

    def test_flash_and_backup_both_arm_it_and_take_it_back_when_the_rebuild_fails(self):
        text = read(INSTALLER)
        arm = text[text.index('\narm() {'):text.index('\nregen_bootloader_ramdisk() {')]
        backup = text[text.index('\nbackup_emmc() {'):text.index('\ninstall_autodisarm() {')]
        self.assertIn('install_autodisarm flash', arm)
        self.assertIn('install_autodisarm backup', backup)
        for body in (arm, backup):
            failed = body[body.index('run_update_initramfs strict || {'):]
            self.assertIn('remove_autodisarm', failed[:failed.index('}')])
        self.assertNotIn('systemctl start', text[text.index('\ninstall_autodisarm() {'):text.index('\ndisarm() {')])

    def test_disarm_takes_the_unit_under_both_names_and_the_copy(self):
        self.armed()
        wants = os.path.join(self.units, 'multi-user.target.wants')
        os.makedirs(wants)
        for name in ('arco-selfflash-disarm.service', 'arco-backup-disarm.service'):
            open(os.path.join(self.units, name), 'w').close()
            os.symlink(os.path.join(self.units, name), os.path.join(wants, name))
        os.makedirs(self.sd, exist_ok=True)
        shutil.copy(INSTALLER, os.path.join(self.sd, 'install-unbound.sh'))
        rc, out = self.run_script([INSTALLER, '--disarm'])
        self.assertEqual(rc, 0, out)
        self.assertEqual(os.listdir(self.units), ['multi-user.target.wants'], out)
        self.assertEqual(os.listdir(wants), [])
        # the empty lock file stays (2026-12-14): a lock file without a holder holds nothing
        self.assertEqual([n for n in os.listdir(self.sd) if n != 'install.lock'], [], out)
        self.assertFalse(os.path.exists(os.path.join(self.it, 'hooks', 'arco-emmc-flash')))

    def test_the_copy_alone_can_disarm(self):
        """what the unit runs at the next boot: the one file, with nothing of the tool beside it"""
        self.armed('backup.conf')
        copy = os.path.join(self.sd, 'install-unbound.sh')
        shutil.copy(INSTALLER, copy)
        open(os.path.join(self.units, 'arco-selfflash-disarm.service'), 'w').close()
        rc, out = self.run_script([copy, '--disarm'])
        self.assertEqual(rc, 0, out)
        self.assertEqual([n for n in os.listdir(self.sd) if n != 'install.lock'], [], out)   # see above
        self.assertEqual(os.listdir(self.units), [])
        self.assertFalse(os.path.exists(os.path.join(self.it, 'scripts', 'init-premount', 'arco-emmc-flash')))


class InitramfsFlasher(Rig):
    """selfflash/initramfs/arco-emmc-flash up to its target check, with /conf and the CPU files moved into the
    test directory; run by sh, as in the initramfs"""

    def flasher(self, conf, text):
        root = os.path.join(self.tmp, 'ramfs')
        os.makedirs(os.path.join(root, 'conf'))
        os.makedirs(os.path.join(root, 'scripts'))
        open(os.path.join(root, 'scripts', 'functions'), 'w').close()    # sh ends on a dot file that is missing
        with open(os.path.join(root, 'conf', conf), 'w') as f:
            f.write(text)
        src = read(FLASHER)
        for path in ('/conf/', '/sys/devices/system/cpu', '/arco_usb', '/dev/kmsg', '/scripts/functions'):
            self.assertIn(path, src)
            src = src.replace(path, root + path)
        script = os.path.join(root, 'arco-emmc-flash')
        with open(script, 'w', encoding='utf-8', newline='\n') as f:
            f.write(src)
        r = subprocess.run(['sh', script], env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=60)
        return r.returncode, r.stdout

    def test_a_missing_target_boots_on_instead_of_waiting_in_a_shell(self):
        gone = os.path.join(self.tmp, 'no-such-emmc')
        rc, out = self.flasher('arco-flash.conf', 'ARCO_FLASH_ARMED=1\nARCO_TARGET=%s\nARCO_IMG_NAME=x.img.gz\n'
                                                  'ARCO_IMG_SHA=0\n' % gone)
        self.assertEqual(rc, 0, out)                       # panic_shell ends in exit 1
        self.assertIn('is not a block device', out)
        self.assertIn('continuing normal boot', out)
        self.assertIn('start the installation again', out)
        self.assertNotIn('ABORT', out)

    def test_the_backup_says_its_own_way_to_retry(self):
        gone = os.path.join(self.tmp, 'no-such-emmc')
        rc, out = self.flasher('arco-backup.conf', 'ARCO_BACKUP_ARMED=1\nARCO_TARGET=%s\n' % gone)
        self.assertEqual(rc, 0, out)
        self.assertIn('start the backup again', out)

    def test_not_armed_does_nothing(self):
        rc, out = self.flasher('arco-flash.conf', 'ARCO_FLASH_ARMED=0\nARCO_TARGET=/dev/null\n')
        self.assertEqual((rc, out), (0, ''))

    def test_no_exit_without_a_write_claims_the_arming_stays(self):
        src = read(FLASHER)
        self.assertNotIn('(still armed)', src)        # the old log line
        flash_exits = [line for line in src.splitlines() if 'normal_boot "' in line and 'NOT flashing' in line
                       or 'image NOT found' in line or 'NOT writing' in line or 'is not a block device' in line]
        self.assertGreaterEqual(len(flash_exits), 5, flash_exits)
        for line in flash_exits:
            self.assertIn('$AGAIN', line)
        self.assertNotIn('panic_shell "target', src)


if __name__ == '__main__':
    unittest.main()
