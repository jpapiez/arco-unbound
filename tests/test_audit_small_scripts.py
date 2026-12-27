"""Audit 2026-11-26, the small script findings (F12, F14, I2, I10-I13, I15, S6, S8, U5, U9, U10, U13, U17, U19,
U20, H12):

  scripts/flash_mcus.sh              an existing config.stm32f407/f103 for another chip or offset builds nothing (F12)
  scripts/install-katapult.sh,       take the MCU flash lock (F14); inside flash_mcus.sh the Katapult install runs
  revert-to-buster/flash-buster-mcus.sh   under its caller's lock
  selfflash/install-unbound.sh       no "ARMED" when uInitrd could not be rewrapped (I2); image and backup names
                                     the initramfs would run as shell are refused (I11)
  scripts/optimize-boot.sh           the reconcile stamp only after a run without failed steps (I10)
  system/arco-usb-mount (+ rule)     a stick without partition table mounts; pulling a second stick leaves the
                                     first one mounted (I12)
  scripts/set-mcu-serial.sh, _arco-lib.sh _cfg_block, ams-menu.sh set_stage   written beside, then renamed (I13)
  selfflash/initramfs/arco-emmc-flash   a stream that does not decompress to its end stops the write (I15)
  scripts/apply-selfflash-seed.sh    .arco-wifi.conf: our header, ssid/psk/key_mgmt lines; what the installer writes
                                     comes out byte for byte as before (S6)
  scripts/wifi-portal/wifi-portal.sh  no secret key in the diagnosis (S8)
  scripts/selfupdate.sh              a failed fast-forward puts the stashed edits back (U5)
  scripts/addon_merge.py             no merge into an emptied or cut-short AddOn.cfg (U9)
  scripts/settings-backup.sh         a restore sets the merged-features record aside (U10); copy first, swap after (U20)
  scripts/apply-update-manager.sh    origin: follows the clone like primary_branch: (U13)
  scripts/support-bundle.sh          VERSION and commit (U17)
  scripts/update-from-usb.sh         sync around the swap; the clone hint names the USB package (U19)
  .gitignore, selfflash/stick-installer.sh.in   (H12)

The shell tests need bash and GNU tools on a POSIX system (WSL: python3 -m unittest tests.test_audit_small_scripts)."""
import gzip
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
SELFFLASH = os.path.join(ROOT, 'selfflash')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
GIT = POSIX and bool(shutil.which('git'))
FLOCK = POSIX and bool(shutil.which('flock'))
BASE = '077828a'          # the last commit before these changes: the reference for "byte for byte as before"

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def read_bytes(path):
    with open(path, 'rb') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def fake(d, name, body):
    write(os.path.join(d, name), '#!/bin/bash\n' + body + '\n', 0o755)


def shell_function(text, name):
    m = re.search(r'(?ms)^%s\(\)\s*\{.*?^\}\n' % re.escape(name), text)
    assert m, name
    return m.group(0)


def base_text(rel):
    if not shutil.which('git'):
        return None
    r = subprocess.run(['git', '-c', 'safe.directory=*', '-C', ROOT, 'show', '%s:%s' % (BASE, rel)],
                       capture_output=True, text=True, encoding='utf-8')
    return r.stdout if r.returncode == 0 else None


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.calls = os.path.join(self.d, 'calls.log')
        open(self.calls, 'w').close()

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e['CALLS'] = self.calls
        e.update(extra)
        return e

    def log(self):
        return read(self.calls)

    def bash(self, script, *args, **env):
        return subprocess.run(['bash', '-c', script, 'b'] + list(args), env=self.env(**env),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def git(self, cwd, *args):
        return subprocess.run(['git', '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()


# ---- F12 flash_mcus.sh: the existing config is checked before the build -------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class McuConfigChecked(Tmp):
    def setUp(self):
        super().setUp()
        self.kl = os.path.join(self.d, 'klipper')
        os.makedirs(self.kl)
        text = read(os.path.join(SCRIPTS, 'flash_mcus.sh'))
        self.funcs = (shell_function(text, 'mcu_config_ok') + shell_function(text, 'build_f407')
                      + shell_function(text, 'build_f103') + shell_function(text, 'build_ok'))

    def build(self, chip):
        # the build leaves out/klipper.bin, which build_ok looks for since 2026-12-14
        script = ('KLIPPER_DIR="$1"; cd "$KLIPPER_DIR" || exit 9\n'
                  'ev(){ echo "EV $*"; }\nmake(){ echo "MAKE $*" >> "$CALLS"; case " $* " in *" -j4 "*) '
                  'mkdir -p out && echo bin > out/klipper.bin;; esac; }\n'
                  + self.funcs + 'build_%s; echo "RC=$?"\n' % chip)
        return self.bash(script, self.kl)

    def built(self, chip):
        return 'MAKE KCONFIG_CONFIG=config.stm32%s -j4' % chip in self.log()

    def test_wrong_offset_builds_nothing(self):
        write(os.path.join(self.kl, 'config.stm32f407'),
              'CONFIG_MCU="stm32f407xx"\nCONFIG_FLASH_APPLICATION_ADDRESS=0x8000000\n')
        r = self.build('f407')
        self.assertIn('RC=1', r.stdout, r.stdout + r.stderr)
        self.assertIn('EV result f407 fail config', r.stdout)
        self.assertFalse(self.built('f407'), self.log())

    def test_wrong_chip_builds_nothing(self):
        write(os.path.join(self.kl, 'config.stm32f103'),
              'CONFIG_MCU="stm32f407xx"\nCONFIG_FLASH_APPLICATION_ADDRESS=0x8002000\n')
        r = self.build('f103')
        self.assertIn('RC=1', r.stdout, r.stdout + r.stderr)
        self.assertIn('EV result f103 fail config', r.stdout)
        self.assertFalse(self.built('f103'), self.log())

    def test_the_kits_own_templates_pass(self):
        for chip in ('f407', 'f103'):
            r = self.build(chip)
            self.assertIn('RC=0', r.stdout, r.stdout + r.stderr)
            self.assertTrue(self.built(chip), self.log())

    def test_a_correct_existing_config_builds(self):
        write(os.path.join(self.kl, 'config.stm32f103'),
              'CONFIG_MCU="stm32f103xe"\nCONFIG_FLASH_APPLICATION_ADDRESS=0x8002000\n')
        r = self.build('f103')
        self.assertIn('RC=0', r.stdout, r.stdout + r.stderr)
        self.assertTrue(self.built('f103'))


class McuConfigRunLine(unittest.TestCase):
    def test_flash_only_after_a_build_that_passed(self):
        text = read(os.path.join(SCRIPTS, 'flash_mcus.sh'))
        self.assertIn('{ { build_f407 && flash_f407; } || echo', text)
        self.assertIn('{ { build_f103 && flash_f103; } || echo', text)


# ---- F14 the MCU flash lock in install-katapult.sh and flash-buster-mcus.sh ----------------------------------
@unittest.skipUnless(FLOCK, 'needs bash and flock on a POSIX system')
class McuFlashLock(Tmp):
    def setUp(self):
        super().setUp()
        import fcntl
        # a lock of the test's own (ARCO_MCU_LOCKS, 2026-12-14): the machine's /run/lock/arco-mcuflash.lock was
        # taken here before, and a flash on that machine meanwhile found it held
        self.lock = os.path.join(self.d, 'arco-mcuflash.lock')
        self.lockfile = open(self.lock, 'a')
        self.addCleanup(self.lockfile.close)
        fcntl.flock(self.lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fake(self.bin, 'sudo', 'echo "sudo $*" >> "$CALLS"; exit 1')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'systemctl', 'echo "systemctl $*" >> "$CALLS"; exit 3')
        fake(self.bin, 'sleep', 'exit 0')

    def env(self, **extra):
        return super().env(**dict({'ARCO_MCU_LOCKS': self.lock}, **extra))

    def test_katapult_install_waits_for_no_one(self):
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'install-katapult.sh')], env=self.env(),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Another MCU flash is running', r.stdout + r.stderr)
        self.assertNotIn('sudo', self.log())                 # nothing installed, nothing stopped

    def test_inside_flash_mcus_it_runs_under_the_callers_lock(self):
        # PATH holds only the fakes: the display mode then stops at its tool check ("missing: stm32flash"),
        # the first step after the lock, before anything is built or flashed
        bash = shutil.which('bash')
        r = subprocess.run([bash, '-c', 'exec 3>/dev/null; "$0" "$1"', bash,
                            os.path.join(SCRIPTS, 'install-katapult.sh')],
                           env=self.env(ARCO_KATAPULT_INLINE='1', ARCO_MCU_UI='display', PATH=self.bin),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertNotIn('Another MCU flash is running', r.stdout + r.stderr)
        self.assertIn('missing: stm32flash', r.stdout + r.stderr)

    def test_buster_flash_waits_for_no_one(self):
        stick = os.path.join(self.d, 'stick')
        os.makedirs(stick)
        shutil.copy(os.path.join(ROOT, 'revert-to-buster', 'flash-buster-mcus.sh'), stick)
        with open(os.path.join(stick, 'arco-f103-test.bin'), 'wb') as fh:
            fh.write(b'f103')
        env = self.env(HOME=self.d)
        env.pop('SUDO_USER', None)
        r = subprocess.run(['bash', os.path.join(stick, 'flash-buster-mcus.sh'), 'f103'], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Another MCU flash is running', r.stdout + r.stderr)
        self.assertNotIn('stop klipper', self.log())


# ---- I2 install-unbound.sh: no uInitrd rewrap, no arming ----------------------------------------------------
# Since 2026-11-30 the verdict is a read-back of the startup image the boot configuration names (header and
# contents), which needs a fuller stand-in than function excerpts: missing or failing mkimage, a working one,
# and --disarm without mkimage are covered by tests/test_selfflash_arm_readback.py (DisarmReadsBack,
# ArmReadsBack), running the installer itself.


class ArmingPathsUseStrict(unittest.TestCase):
    def test_both_arm_paths_strict_and_rebuilt_unarmed(self):
        text = read(os.path.join(SELFFLASH, 'install-unbound.sh'))
        self.assertEqual(text.count('run_update_initramfs strict ||'), 2)
        # the unit goes only after the startup image read back clean (2026-11-30)
        self.assertEqual(text.count('    unarm_startup_image && remove_autodisarm\n'), 2)
        disarm = shell_function(text, 'disarm')
        self.assertIn('run_update_initramfs ||', disarm)


# ---- I11 install-unbound.sh: names that go into flash.conf / backup.conf --------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class ConfNames(Tmp):
    def ok(self, name):
        text = read(os.path.join(SELFFLASH, 'install-unbound.sh'))
        line = next(l for l in text.splitlines() if l.startswith('conf_name_ok(){'))
        r = self.bash(line + '\nconf_name_ok "$1" && echo YES || echo NO\n', name)
        return r.stdout.strip() == 'YES'

    def test_names(self):
        for good in ('Arco-Unbound-1.0.8.img.gz', 'arco-emmc-backup-unbound.img.gz', 'my_image+2.img.gz'):
            self.assertTrue(self.ok(good), good)
        for bad in ('', 'a b.img.gz', 'x;reboot.img.gz', '$(id).img.gz', 'a`id`.img.gz', "it's.img.gz"):
            self.assertFalse(self.ok(bad), bad)


class ConfNamesCheckedBeforeWriting(unittest.TestCase):
    def test_checked_before_the_conf_is_written(self):
        text = read(os.path.join(SELFFLASH, 'install-unbound.sh'))
        arm = shell_function(text, 'arm')
        self.assertLess(arm.index('conf_name_ok "$(basename "$IMG")"'), arm.index('> "$STATE_DIR/flash.conf"'))
        backup = shell_function(text, 'backup_emmc')
        self.assertLess(backup.index('conf_name_ok "$BACKUP_NAME"'), backup.index('> "$STATE_DIR/backup.conf"'))


# ---- I10 optimize-boot.sh: the stamp only after a clean run --------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class ReconcileStamp(Tmp):
    def run_it(self, fail):
        text = read(os.path.join(SCRIPTS, 'optimize-boot.sh'))
        a = text.index('FAILS=0\n')
        b = text.index('\n}\n', text.index('install(){', a)) + 3
        s = text.index('RECONCILE_TRIES=3\n')
        e = text.index('\n# ', text.index('recorded for ${_kit_commit:0:8}"\n  fi\nfi\n', s))
        src = os.path.join(self.d, 'src.txt')
        write(src, 'x\n')
        step = ('install -m644 "%s" "$AHOME/x"\n' % (os.path.join(self.d, 'nowhere') if fail else src))
        script = ('AHOME="$1"; AUSER="$(id -un)"; _kit_commit=0123456789abcdef0123456789abcdef01234567\n'
                  + text[a:b] + step + text[s:e])
        os.makedirs(os.path.join(self.d, 'printer_data'), exist_ok=True)
        return self.bash(script, self.d)

    def test_failed_step_no_stamp(self):
        r = self.run_it(fail=True)
        self.assertIn('NOT recorded', r.stdout, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'printer_data', '.arco-reconcile-done')))

    def test_a_step_that_fails_for_good_is_not_repeated_for_ever(self):
        done = os.path.join(self.d, 'printer_data', '.arco-reconcile-done')
        tries = os.path.join(self.d, 'printer_data', '.arco-reconcile-tries')
        for n in (1, 2):
            r = self.run_it(fail=True)
            self.assertIn('NOT recorded', r.stdout, r.stdout + r.stderr)
            self.assertFalse(os.path.exists(done))
            self.assertEqual(read(tries).split(), ['0123456789abcdef0123456789abcdef01234567', str(n)])
        r = self.run_it(fail=True)                           # the third run records it as it is
        self.assertIn('still fail after 3 runs', r.stdout, r.stdout + r.stderr)
        self.assertEqual(read(done), '0123456789abcdef0123456789abcdef01234567')

    def test_another_kit_version_counts_anew_and_a_clean_run_forgets(self):
        tries = os.path.join(self.d, 'printer_data', '.arco-reconcile-tries')
        os.makedirs(os.path.dirname(tries), exist_ok=True)
        write(tries, 'ffffffffffffffffffffffffffffffffffffffff 2\n')
        r = self.run_it(fail=True)
        self.assertIn('NOT recorded', r.stdout, r.stdout + r.stderr)
        self.assertEqual(read(tries).split()[1], '1')
        self.run_it(fail=False)
        self.assertFalse(os.path.exists(tries))

    def test_clean_run_stamps(self):
        r = self.run_it(fail=False)
        self.assertIn('recorded for 01234567', r.stdout, r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(self.d, 'printer_data', '.arco-reconcile-done')),
                         '0123456789abcdef0123456789abcdef01234567')

    def test_warn_branches_count(self):
        text = read(os.path.join(SCRIPTS, 'optimize-boot.sh'))
        for warn in ('WARN could not restore mcu.py', 'MCU flash: WARN the sudoers rule',
                     'privacy mode: WARN the sudoers rule', 'git: WARN could not write'):
            i = text.index(warn)
            self.assertIn('step_failed', text[i:i + 200], warn)


# ---- I12 USB automount -----------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class UsbMountOwnDevice(Tmp):
    def setUp(self):
        super().setUp()
        self.mnt = os.path.join(self.d, 'USB')
        os.makedirs(self.mnt)
        text = read(os.path.join(ROOT, 'system', 'arco-usb-mount'))
        text = text.replace('mnt=/home/mks/printer_data/gcodes/USB', 'mnt=%s' % self.mnt)
        text = text.replace('PRIVACY_HELPER=/usr/local/sbin/arco-privacy',
                            'PRIVACY_HELPER=%s' % os.path.join(self.d, 'none'))
        self.script = os.path.join(self.d, 'arco-usb-mount')
        write(self.script, text, 0o755)
        fake(self.bin, 'findmnt', 'echo "$SRC"')
        fake(self.bin, 'umount', 'echo "umount $*" >> "$CALLS"')
        fake(self.bin, 'mount', 'echo "mount $*" >> "$CALLS"')
        fake(self.bin, 'mountpoint', 'exit 1')
        fake(self.bin, 'logger', 'echo "logger $*" >> "$CALLS"')

    def run_it(self, action, dev, src=''):
        return subprocess.run(['bash', self.script, action, dev], env=self.env(SRC=src),
                              capture_output=True, text=True)

    def test_pulling_the_second_stick_leaves_the_first(self):
        self.run_it('remove', 'sdc1', src='/dev/sdb1')
        self.assertNotIn('umount', self.log())
        self.assertIn('holds /dev/sdb1, left mounted', self.log())

    def test_pulling_the_mounted_stick_unmounts(self):
        self.run_it('remove', 'sdb1', src='/dev/sdb1')
        self.assertIn('umount %s' % self.mnt, self.log())

    def test_a_stick_without_partition_table(self):
        self.run_it('add', 'sdb')
        self.assertIn('/dev/sdb %s' % self.mnt, self.log())

    def test_the_rule_starts_it_for_a_whole_disk_with_a_filesystem(self):
        rule = read(os.path.join(ROOT, 'system', '99-arco-usb-automount.rules'))
        line = next(l for l in rule.splitlines() if l.startswith('ACTION=='))
        self.assertIn('KERNEL=="sd[a-z]|sd[a-z][0-9]*"', line)
        self.assertIn('ENV{ID_FS_USAGE}=="filesystem"', line)


# ---- I13 written beside, then renamed --------------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('python3'), 'needs bash and python3 on a POSIX system')
class ReplacedNotTruncated(Tmp):
    def test_set_mcu_serial(self):
        cfgdir = os.path.join(self.d, 'cfg')
        real = os.path.join(cfgdir, 'printer_MCU.cfg')
        write(real, '[mcu]\nserial: /dev/serial/by-id/usb-Klipper_stm32f407xx_CHANGE-your-chip-id-if00\n'
                    '[mcu MKS_THR]\nserial: /dev/ttyS0\n', 0o640)
        link = os.path.join(cfgdir, 'link.cfg')
        os.symlink(real, link)
        byid = os.path.join(self.d, 'by-id')
        new = os.path.join(byid, 'usb-Klipper_stm32f407xx_ABC123-if00')
        write(new, '')
        ino = os.stat(real).st_ino
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'set-mcu-serial.sh')],
                           env=self.env(ARCO_MCU_CFG=link, ARCO_BYID_DIR=byid, ARCO_SERIAL_WAIT='0'),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(read(real), '[mcu]\nserial: %s\n[mcu MKS_THR]\nserial: /dev/ttyS0\n' % new)
        self.assertNotEqual(os.stat(real).st_ino, ino)
        self.assertEqual(os.stat(real).st_mode & 0o777, 0o640)
        self.assertEqual([f for f in os.listdir(cfgdir) if f.startswith('.')], [])

    def test_cfg_block(self):
        f = os.path.join(self.d, 'printer.cfg')
        write(f, '[include a.cfg]\n\n[printer]\nkinematics: corexy\n', 0o640)
        ino = os.stat(f).st_ino
        func = shell_function(read(os.path.join(SCRIPTS, '_arco-lib.sh')), '_cfg_block')
        r = self.bash(func + 'printf "[x]\\n" | _cfg_block add "$1" t end; echo "RC=$?"\n', f)
        self.assertIn('RC=0', r.stdout, r.stdout + r.stderr)
        self.assertIn('# >>> arco-unbound: t >>>\n[x]\n# <<< arco-unbound: t <<<', read(f))
        self.assertNotEqual(os.stat(f).st_ino, ino)
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o640)
        self.assertTrue(os.path.exists(f + '.t.bak'))

    def test_ams_stage(self):
        f = os.path.join(self.d, 'printer.cfg')
        write(f, '[arco_ams]\nstage: status\n\n[printer]\n', 0o644)
        ino = os.stat(f).st_ino
        func = shell_function(read(os.path.join(SCRIPTS, 'ams-menu.sh')), 'set_stage')
        r = self.bash('PRINTER="$1"\n' + func + 'set_stage motion; echo "RC=$?"\n', f)
        self.assertIn('RC=0', r.stdout, r.stdout + r.stderr)
        self.assertEqual(read(f), '[arco_ams]\nstage: motion\n\n[printer]\n')
        self.assertNotEqual(os.stat(f).st_ino, ino)
        self.assertEqual(read(f + '.ams-stage.bak'), '[arco_ams]\nstage: status\n\n[printer]\n')


# ---- I15 the initramfs write: gzip's status ----------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('sh') and shutil.which('gzip'), 'needs sh and gzip on a POSIX system')
class FlashWriteChecksGzip(Tmp):
    def run_write(self, payload):
        text = read(os.path.join(SELFFLASH, 'initramfs', 'arco-emmc-flash'))
        a = text.index('DONE=/run/arco-flashdone')
        b = text.index('\nsync\n\n# short-write guard', a)
        run = os.path.join(self.d, 'run')
        os.makedirs(run)
        seg = text[a:b].replace('/run/', run + '/')
        img = os.path.join(self.d, 'img.gz')
        with open(img, 'wb') as fh:
            fh.write(payload)
        out = os.path.join(self.d, 'emmc')
        prelude = ('del(){ rm -f "$@"; }\nsay(){ echo "SAY $*"; }\ntft_nobar(){ :; }\ntft_phase(){ :; }\n'
                   'tft_bar(){ :; }\npanic_shell(){ echo "PANIC $*"; exit 3; }\ndd_bytes(){ echo 0; }\n'
                   'img_cat(){ cat "%s"; }\nGZD=gzip; DDW=dd; TARGET="%s"; SPARSE=; DDPROG=; ARCO_IMG_RAW=0; LOGF=; C_ERR=\n'
                   % (img, out))
        r = subprocess.run(['sh', '-c', prelude + seg + '\necho WRITTEN\n'], env=self.env(),
                           capture_output=True, text=True)
        return r, out

    def data(self):
        return os.urandom(300000)

    def test_cut_stream_stops_the_write(self):
        z = gzip.compress(self.data())
        r, _ = self.run_write(z[:len(z) // 2])
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('PANIC decompressing the image failed', r.stdout)

    def test_complete_stream_goes_on(self):
        raw = self.data()
        r, out = self.run_write(gzip.compress(raw))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('WRITTEN', r.stdout)
        self.assertEqual(read_bytes(out), raw)

    def test_trailing_garbage_is_a_warning(self):
        raw = self.data()
        r, out = self.run_write(gzip.compress(raw) + b'\x01\x02\x03garbage')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read_bytes(out), raw)


# ---- S6 apply-selfflash-seed.sh: .arco-wifi.conf ----------------------------------------------------------------
RAW_KEY = 'a1b2c3d4' * 8


@unittest.skipUnless(POSIX and shutil.which('python3'), 'needs bash and python3 on a POSIX system')
class StickWifiConf(Tmp):
    def setUp(self):
        super().setUp()
        fake(self.bin, 'systemctl', 'exit 0')
        self.stick = os.path.join(self.d, 'stick')
        os.makedirs(self.stick)
        text = read(os.path.join(SELFFLASH, 'install-unbound.sh'))
        a = text.index('ARCO_WIFI_CC="${ARCO_WIFI_CC:-00}"')
        b = text.index('\nis_factory_ssid()', a)
        self.installer = text[a:b] + '\n'

    def installer_conf(self, body, cc='DE', live=''):
        """what install-unbound.sh writes to .arco-wifi.conf, from its own functions"""
        r = self.bash('ARCO_WIFI_CC="$1"\n' + self.installer + 'ARCO_WIFI_LIVE_SSID="$2"\n{ wpa_header; ' + body
                      + '; }\n', cc, live)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.encode('utf-8')

    def apply(self, conf, script=None):
        for f in os.listdir(self.stick):
            os.remove(os.path.join(self.stick, f))
        write(os.path.join(self.stick, '.arco-skip-portal'), '')
        with open(os.path.join(self.stick, '.arco-wifi.conf'), 'wb') as fh:
            fh.write(conf)
        wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        stamp = os.path.join(self.d, 'stamp')
        for f in (wpa, stamp):
            if os.path.exists(f):
                os.remove(f)
        r = subprocess.run(['bash', script or os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')],
                           env=self.env(WPA=wpa, ARCO_USB_DIRS=self.stick, ARCO_SEED_STAMP=stamp,
                                        ARCO_SKIP_STAMP=os.path.join(self.d, 'skip'), ARCO_USB_WAIT='0',
                                        ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                                        ARCO_FLASH_FORCE=os.path.join(self.d, 'force'),
                                        ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy')),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.stat(wpa).st_mode & 0o777, 0o600)
        return read_bytes(wpa), r.stderr

    def live_source(self, text):
        p = os.path.join(self.d, 'old-wpa.conf')
        write(p, text)
        return 'wpa_networks "%s"' % p

    def cases(self):
        factory = ('ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev\nupdate_config=1\n\n'
                 'network={\n\tssid="Home Net"\n\tpsk="secret pass 1"\n}\n')
        several = ('ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\n'
                   'network={\n    ssid="Cafe"\n    psk=%s\n    key_mgmt=WPA-PSK\n\n    # mine\n}\n'
                   'network={\n\tssid=486f6d65\n\tkey_mgmt=NONE\n}\n' % RAW_KEY)
        return [
            ('typed plain', self.installer_conf('wpa_net "MyNet" "password123"')),
            ('typed quote and backslash', self.installer_conf("wpa_net 'Net\"q' 'pa\\ss\"word'")),
            ('typed open', self.installer_conf('wpa_net "Open" ""', cc='00')),
            ('typed raw key', self.installer_conf('wpa_net "Raw" "%s"' % RAW_KEY.upper())),
            # upper case: since audit 5 (W5-12) the installer writes no lower-case code, and the seed raises one
            ('captured from a factory system', self.installer_conf(self.live_source(factory), cc='DE')),
            ('captured several blocks', self.installer_conf(self.live_source(several))),
            ('captured the live one', self.installer_conf(self.live_source(several), live='Cafe')),
        ]

    def test_what_the_installer_writes_is_installed_byte_for_byte(self):
        for name, conf in self.cases():
            with self.subTest(name):
                got, err = self.apply(conf)
                self.assertEqual(got, conf, err)

    def test_the_same_result_as_at_base(self):
        base = base_text('scripts/apply-selfflash-seed.sh')
        if base is None:
            self.skipTest('no git history here')
        old = os.path.join(self.d, 'old-seed.sh')
        write(old, base, 0o755)
        for name, conf in self.cases():
            with self.subTest(name):
                self.assertEqual(self.apply(conf)[0], self.apply(conf, script=old)[0])

    def test_global_directives_stay_on_the_stick(self):
        conf = (b'ctrl_interface=DIR=/run/wpa_supplicant GROUP=users\nupdate_config=1\ncountry=DE\n'
                b'load_dynamic_eap=/media/x/evil.so\npkcs11_engine_path=/media/x/e.so\ndriver_param=x\n'
                b'network={\n\tssid="Home"\n\tpsk="password123"\n\tid_str="x"\n\tpriority=5\n}\n'
                b'network={\n\tssid="Corp"\n\tkey_mgmt=WPA-EAP\n\tidentity="me"\n\tpassword="p"\n}\n'
                b'network={\n\tssid="Off"\n\tpsk="password123"\n\tdisabled=1\n}\n'
                b'network={\n\tpsk="password123"\n}\n')
        got, err = self.apply(conf)
        self.assertEqual(got, b'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n'
                              b'network={\n\tssid="Home"\n\tpsk="password123"\n\tid_str="x"\n\tpriority=5\n}\n')
        for k in ('load_dynamic_eap', 'pkcs11_engine_path', 'driver_param'):
            self.assertIn(k, err)
        for k in ('id_str', 'priority'):                     # inside a block: taken as it is, nothing reported
            self.assertNotIn(k, err)
        self.assertNotIn('password123', err)
        self.assertNotIn('evil', err)

    def test_a_hidden_network_keeps_what_it_needs(self):
        """the installer copies the old system's blocks verbatim; a network that worked there works here"""
        block = (b'network={\n\tssid="Hidden"\n\tscan_ssid=1\n\tpsk="password123"\n\tpriority=3\n'
                 b'\tproto=RSN\n\tieee80211w=1\n\tbssid=aa:bb:cc:dd:ee:ff\n}\n')
        head = b'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n'
        got, err = self.apply(head + block)
        self.assertEqual(got, head + block)
        self.assertNotIn('left out', err if isinstance(err, str) else err.decode('utf-8', 'replace'))

    def test_a_bad_country_is_left_out(self):
        got, _ = self.apply(b'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=Germany\n'
                            b'network={\n\tssid="A"\n\tpsk="password123"\n}\n')
        self.assertNotIn(b'country', got)
        self.assertIn(b'\tssid="A"\n', got)


# ---- S8 wifi-portal.sh: the diagnosis describes every secret key ------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('awk'), 'needs awk on a POSIX system')
class DiagnosisHidesSecrets(Tmp):
    def describe(self, text):
        script = read(os.path.join(SCRIPTS, 'wifi-portal', 'wifi-portal.sh'))
        a = script.index("awk '", script.index('echo "--- wifi config'))
        b = script.index("' /etc/wpa_supplicant/wpa_supplicant-wlan0.conf", a)
        prog = script[a + 5:b]
        conf = os.path.join(self.d, 'wpa.conf')
        write(conf, text)
        return subprocess.run(['awk', prog, conf], capture_output=True, text=True).stdout

    def test_no_secret_value_left(self):
        out = self.describe('ctrl_interface=/run/wpa_supplicant\nnetwork={\n\tssid="Home"\n\t#psk="plain one"\n'
                            '\tpsk=%s\n}\nnetwork={\n\tssid="W3"\n\tsae_password="sae secret"\n}\n'
                            'network={\n\tssid="Corp"\n\tpassword="enterprise secret"\n\t# password=old secret\n}\n'
                            % RAW_KEY)
        for secret in ('plain one', RAW_KEY, 'sae secret', 'enterprise secret', 'old secret'):
            self.assertNotIn(secret, out)
        self.assertIn('    \tssid="Home"', out)
        self.assertIn('#psk: 9 chars, space', out)
        self.assertIn('sae_password: 10 chars, space', out)

    def test_the_psk_line_reads_as_before(self):
        out = self.describe('network={\n\tpsk="pa\\ss"\n}\n')
        self.assertIn('    psk: 5 chars, backslash\n', out)


# ---- U5 selfupdate.sh: a failed fast-forward gives the edits back ----------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class SelfupdatePutsEditsBack(Tmp):
    def test_failed_fast_forward(self):
        origin = os.path.join(self.d, 'origin')
        os.makedirs(origin)
        self.git(origin, 'init', '-q', '-b', 'main')
        write(os.path.join(origin, 'b.txt'), 'b\n')
        self.git(origin, 'add', '-A')
        self.git(origin, 'commit', '-qm', 'one')
        kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', origin, kit], env=self.env(), check=True)
        write(os.path.join(origin, 'c.txt'), 'c\n')
        self.git(origin, 'add', '-A')
        self.git(origin, 'commit', '-qm', 'two')
        write(os.path.join(kit, 'own.txt'), 'own\n')
        self.git(kit, 'add', 'own.txt')
        self.git(kit, 'commit', '-qm', 'the owner went their own way')
        write(os.path.join(kit, 'b.txt'), 'b, edited\n')
        text = read(os.path.join(SCRIPTS, 'selfupdate.sh'))
        script = ('set -uo pipefail\nKIT="$1"; cd "$KIT" || exit 9\nBRANCH=main\nafter_update(){ echo AFTER; }\n'
                  # update() notes itself in the clone-repair marker (tests/test_clone_repair.py)
                  + re.search(r'(?ms)^# >>> clone-repair >>>.*?^# <<< clone-repair <<<\n', text).group(0)
                  + shell_function(text, 'update') + shell_function(text, 'move_untracked_blockers')
                  + shell_function(text, 'put_back_untracked_blockers') + 'update\n')
        r = self.bash(script, kit)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn('AFTER', r.stdout)
        self.assertEqual(read(os.path.join(kit, 'b.txt')), 'b, edited\n')
        self.assertEqual(self.git(kit, 'stash', 'list'), '')
        # since 2026-12-14 own commits are refused before anything is stashed (only forward, decided first)
        self.assertIn('own commits?', r.stdout)
        self.assertIn('Nothing was changed', r.stdout)


# ---- U9 addon_merge.py: no merge into an emptied or cut-short AddOn.cfg ------------------------------------------
class AddonMergeRefusesDamage(unittest.TestCase):
    TPL = ('[respond]\n\n#@FEAT audit_x | test block\n[gcode_macro AUDIT_X]\ngcode:\n  M117 x\n#@ENDFEAT\n'
           '\n#@FEAT audit_y | test block\n[gcode_macro AUDIT_Y]\ngcode:\n  M117 y\n#@ENDFEAT\n')

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        spec = importlib.util.spec_from_file_location('addon_merge_small', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.cfg = os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg')
        self.tpl = os.path.join(self.d, 'AddOn.cfg.template')
        write(self.tpl, self.TPL)

    def merge(self):
        with mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', self.cfg, self.tpl]), \
                mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}), \
                mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as out:
            rc = self.mod.main()
        return rc, out.getvalue()

    def owners_file(self):
        return ('[respond]\n# my settings\n' + '# a long comment of the owner\n' * 40
                + '\n#@FEAT audit_x | test block\n[gcode_macro AUDIT_X]\ngcode:\n  M117 x\n#@ENDFEAT\n')

    def test_empty_file(self):
        write(self.cfg, '\n')
        rc, out = self.merge()
        self.assertEqual(rc, 1, out)
        self.assertEqual(read(self.cfg), '\n')
        self.assertIn('it is empty', out)
        self.assertFalse(os.path.exists(self.cfg + '.pre-merge.bak'))

    def test_file_that_lost_its_blocks(self):
        write(self.cfg + '.pre-merge.last.bak', self.owners_file())
        write(self.cfg, '[respond]\n# my settings\n')
        rc, out = self.merge()
        self.assertEqual(rc, 1, out)
        self.assertEqual(read(self.cfg), '[respond]\n# my settings\n')
        self.assertEqual(read(self.cfg + '.pre-merge.last.bak'), self.owners_file())

    def test_file_cut_to_less_than_half(self):
        write(self.cfg + '.pre-merge.bak', self.owners_file())
        cut = '#@FEAT audit_x | test block\n[gcode_macro AUDIT_X]\ngcode:\n  M117 x\n#@ENDFEAT\n'
        write(self.cfg, cut)
        rc, out = self.merge()
        self.assertEqual(rc, 1, out)
        self.assertEqual(read(self.cfg), cut)
        self.assertIn('bytes', out)

    def test_a_whole_file_still_merges(self):
        write(self.cfg + '.pre-merge.bak', self.owners_file())
        write(self.cfg, self.owners_file())
        rc, out = self.merge()
        self.assertEqual(rc, 0, out)
        self.assertIn('[gcode_macro AUDIT_Y]', read(self.cfg))


# ---- U10 / U20 settings-backup.sh ----------------------------------------------------------------------------------
SAVED_ADDON = '[gcode_macro SAVED]\ngcode:\n    M117 saved\n'


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class SettingsBackup(Tmp):
    def setUp(self):
        super().setUp()
        self.text = read(os.path.join(SCRIPTS, 'settings-backup.sh'))
        a = self.text.index('CFGDIR="$HOME/printer_data/config"')
        b = self.text.index('\n', self.text.index('FORMAT="arco-unbound-settings 1"'))
        self.head = 'set -uo pipefail\n' + self.text[a:b] + '\n'
        self.home = os.path.join(self.d, 'home')
        self.bk = os.path.join(self.home, 'arco-settings-backup')
        fake(self.bin, 'sudo', 'exit 0')

    def run_funcs(self, names, call, stdin=''):
        script = self.head + ''.join(shell_function(self.text, n) for n in names) + call + '\n'
        return subprocess.run(['bash', '-c', script], env=self.env(HOME=self.home), input=stdin,
                              capture_output=True, text=True)

    def test_restore_sets_the_feature_record_aside(self):
        write(os.path.join(self.bk, 'config', 'AddOn.cfg'), '#@FEAT a | x\n#@ENDFEAT\n')
        # since 2026-11-30 only a save Klipper could start from goes back: a printer.cfg whose includes resolve
        write(os.path.join(self.bk, 'config', 'printer.cfg'), '[include AddOn.cfg]\n')
        write(os.path.join(self.bk, 'FORMAT'), 'arco-unbound-settings 1\n')
        write(os.path.join(self.home, 'printer_data', 'config', 'AddOn.cfg'), 'now\n')
        rec = os.path.join(self.home, '.arco-unbound', 'addon-seeded-features')
        write(rec, 'a\nb\n')
        r = self.run_funcs(['_py', 'check_save_config', 'keep_ams_loaded', 'restore_config', '_restore_config_files'],
                           'RESTORED=0; restore_config', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(rec))
        aside = [f for f in os.listdir(os.path.dirname(rec)) if f.startswith('addon-seeded-features.pre-restore-')]
        self.assertEqual(len(aside), 1)
        self.assertEqual(read(os.path.join(os.path.dirname(rec), aside[0])), 'a\nb\n')

    RESTORE = ['_py', 'check_save_config', 'keep_ams_loaded', 'restore_config', '_restore_config_files']

    def restorable_save(self):
        write(os.path.join(self.bk, 'config', 'printer.cfg'), '[include AddOn.cfg]\n')
        write(os.path.join(self.bk, 'config', 'AddOn.cfg'), SAVED_ADDON)
        write(os.path.join(self.bk, 'FORMAT'), 'arco-unbound-settings 1\n')
        write(os.path.join(self.home, 'printer_data', 'config', 'AddOn.cfg'), 'now\n')

    def live_addon(self):
        return read(os.path.join(self.home, 'printer_data', 'config', 'AddOn.cfg'))

    def test_restore_stops_klipper_around_the_swap(self):
        """2026-11-30: Klipper writes printer.cfg and variables.cfg itself; a running one could write over the
        restored files before its restart"""
        self.restorable_save()
        state = os.path.join(self.d, 'klipper-state')
        write(state, 'active\n')
        fake(self.bin, 'systemctl', 'echo "systemctl $*" >> "$CALLS"\n'
             'case "$*" in\n'
             '  "is-active klipper") cat "%s";;\n'
             '  "stop klipper") echo inactive > "%s";;\n'
             '  "start klipper") echo active > "%s";;\n'
             'esac' % (state, state, state))
        fake(self.bin, 'sudo', '"$@"')
        r = self.run_funcs(self.RESTORE, 'RESTORED=0; restore_config', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = read(self.calls)
        self.assertLess(calls.index('stop klipper'), calls.index('start klipper'))
        self.assertIn('Klipper stopped for the swap', r.stdout)
        self.assertIn('Klipper started again', r.stdout)
        self.assertEqual(self.live_addon(), SAVED_ADDON)

    def test_restore_is_refused_during_a_print_or_when_klipper_will_not_stop(self):
        self.restorable_save()
        fake(self.bin, 'curl', 'echo \'{"result":{"status":{"print_stats":{"state":"printing"}}}}\'')
        r = self.run_funcs(self.RESTORE, 'RESTORED=0; restore_config', stdin='y\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('NOT put back now', r.stdout)
        self.assertEqual(self.live_addon(), 'now\n')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'systemctl', 'echo active')               # stop does not take
        fake(self.bin, 'sudo', '"$@"')
        r = self.run_funcs(self.RESTORE, 'RESTORED=0; restore_config', stdin='y\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('could not be stopped', r.stdout)
        self.assertEqual(self.live_addon(), 'now\n')

    def test_failed_copy_keeps_the_previous_backup(self):
        write(os.path.join(self.home, 'printer_data', 'config', 'printer.cfg'), 'new\n')
        write(os.path.join(self.bk, 'config', 'printer.cfg'), 'the earlier save\n')
        fake(self.bin, 'cp', 'exit 1')
        r = self.run_funcs(['capture_user_state', 'backup'], 'backup')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(self.bk, 'config', 'printer.cfg')), 'the earlier save\n')
        self.assertNotIn('Backup saved', r.stdout)

    def test_failed_database_copy_keeps_the_live_one(self):
        live = os.path.join(self.home, 'printer_data', 'database', 'moonraker-sql.db')
        write(live, 'live\n')
        write(os.path.join(self.bk, 'system', 'database', 'moonraker-sql.db'), 'saved\n')
        fake(self.bin, 'cp', 'exit 1')
        r = self.restore()
        self.assertEqual(read(live), 'live\n', r.stdout + r.stderr)
        self.assertIn('NOT restored (copy failed)', r.stdout)
        self.assertNotEqual(r.returncode, 0)

    def test_database_restore_keeps_the_previous_one_aside(self):
        live = os.path.join(self.home, 'printer_data', 'database', 'moonraker-sql.db')
        write(live, 'live\n')
        write(os.path.join(self.bk, 'system', 'database', 'moonraker-sql.db'), 'saved\n')
        r = self.restore()
        self.assertEqual(read(live), 'saved\n', r.stdout + r.stderr)
        aside = [f for f in os.listdir(os.path.join(self.home, 'printer_data')) if f.startswith('database.pre-restore-')]
        self.assertEqual(len(aside), 1)

    def restore(self):
        """restore_user_state with a Moonraker that stops: since 2026-11-30 the database is swapped only once
        systemd calls it inactive after the stop"""
        fake(self.bin, 'systemctl', 'echo inactive; exit 3')
        helpers = re.findall(r'(?m)^_(?:unit_\w+|display_ctl)\(\)\{.*\}$', self.text)
        self.assertEqual(len(helpers), 3, helpers)
        # since 2026-12-14 the web-interface and display settings are asked for each: yes to both
        return self.run_funcs(['restore_display', 'restore_user_state'],
                              '\n'.join(helpers) + '\nrestore_config(){ :; }\nrestore_user_state', stdin='y\ny\n')


# ---- U13 apply-update-manager.sh: origin: follows the clone ------------------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class UpdateManagerOrigin(Tmp):
    def test_origin_follows_the_clone(self):
        kit = os.path.join(self.d, 'arco-unbound')
        os.makedirs(kit)
        self.git(kit, 'init', '-q', '-b', 'main')
        write(os.path.join(kit, 'a.txt'), 'a\n')
        self.git(kit, 'add', '-A')
        self.git(kit, 'commit', '-qm', 'one')
        self.git(kit, 'remote', 'add', 'origin', 'https://example.invalid/new/arco-unbound.git')
        conf = os.path.join(self.d, 'moonraker.conf')
        block = ('# >>> arco-unbound: update manager entry (managed) >>>\n[update_manager arco-unbound]\n'
                 'type: git_repo\npath: %s\norigin: https://example.invalid/old/arco-unbound.git\n'
                 'primary_branch: main\nmanaged_services: klipper\n'
                 '# <<< arco-unbound: update manager entry (managed) <<<\n' % kit)
        write(conf, '[update_manager]\nenable_auto_refresh: False\n\n' + block)
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-update-manager.sh'), conf],
                           env=self.env(ARCO_KIT=kit), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(conf)
        self.assertIn('origin: https://example.invalid/new/arco-unbound.git\n', text)
        self.assertNotIn('/old/', text)
        self.assertIn('primary_branch: main\n', text)
        self.assertEqual(text.count('[update_manager arco-unbound]'), 1)


# ---- U17 support-bundle.sh: VERSION and commit ---------------------------------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class SupportBundleVersion(Tmp):
    def kit_txt(self, kit):
        text = read(os.path.join(SCRIPTS, 'support-bundle.sh'))
        a = text.index('_kver=')
        b = text.index('} > "$D/kit.txt" 2>&1', a) + len('} > "$D/kit.txt" 2>&1')
        d = os.path.join(self.d, 'out')
        os.makedirs(d, exist_ok=True)
        r = self.bash('KIT="$1"; D="$2"; CFG="$2"; HOME_DIR="$2"\n' + text[a:b] + '\n', kit, d)
        self.assertEqual(r.returncode, 0, r.stderr)
        return read(os.path.join(d, 'kit.txt'))

    def test_clone(self):
        kit = os.path.join(self.d, 'kit')
        os.makedirs(kit)
        self.git(kit, 'init', '-q', '-b', 'main')
        write(os.path.join(kit, 'VERSION'), '1.0.8\n')
        self.git(kit, 'add', '-A')
        self.git(kit, 'commit', '-qm', 'one')
        short = self.git(kit, 'rev-parse', '--short', 'HEAD')
        self.assertIn('version: 1.0.8 @ %s\n' % short, self.kit_txt(kit))

    def test_flat_copy(self):
        kit = os.path.join(self.d, 'flat')
        write(os.path.join(kit, 'VERSION'), '1.0.8\n')
        write(os.path.join(kit, '.kit-commit'), 'c34e2db0123456789\n')
        self.assertIn('version: 1.0.8 @ c34e2db0\n', self.kit_txt(kit))


# ---- U19 update-from-usb.sh ------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('tar'), 'needs bash and tar on a POSIX system')
class UsbTarballUpdate(Tmp):
    def kit(self, where, mark):
        for f in ('scripts/unbound_setup.sh', 'scripts/_arco-lib.sh', 'config/templates/AddOn.cfg.template'):
            write(os.path.join(where, f), mark + '\n')

    def test_sync_before_and_after_the_swap(self):
        kit = os.path.join(self.d, 'arco-unbound')
        self.kit(kit, 'old')
        shutil.copy(os.path.join(SCRIPTS, 'update-from-usb.sh'), os.path.join(kit, 'scripts'))
        src = os.path.join(self.d, 'src')
        self.kit(src, 'new')
        tar = os.path.join(self.d, 'kit.tar')
        subprocess.run(['tar', '-cf', tar, '-C', src, '.'], check=True)
        fake(self.bin, 'sync', 'echo sync >> "$CALLS"')
        fake(self.bin, 'mv', 'echo mv >> "$CALLS"; exec /bin/mv "$@"')
        r = subprocess.run(['bash', os.path.join(kit, 'scripts', 'update-from-usb.sh'), tar], env=self.env(),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(kit, 'scripts', '_arco-lib.sh')), 'new\n')
        self.assertEqual(self.log().split(), ['sync', 'mv', 'mv', 'sync'])

    def test_a_clone_is_sent_to_the_usb_package(self):
        kit = os.path.join(self.d, 'arco-unbound')
        self.kit(kit, 'old')
        os.makedirs(os.path.join(kit, '.git'))
        shutil.copy(os.path.join(SCRIPTS, 'update-from-usb.sh'), os.path.join(kit, 'scripts'))
        tar = os.path.join(self.d, 'kit.tar')
        write(tar, '')
        r = subprocess.run(['bash', os.path.join(kit, 'scripts', 'update-from-usb.sh'), tar],
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('UNBOUND-UPDATE', r.stdout)


# ---- H12 ----------------------------------------------------------------------------------------------------------
class Hygiene(unittest.TestCase):
    def test_gitignore(self):
        lines = read(os.path.join(ROOT, '.gitignore')).splitlines()
        for p in ('*.log', '*.bak', '*.orig', '.DS_Store'):
            self.assertIn(p, lines)

    def test_stick_installer_names_no_private_tool(self):
        self.assertNotIn('image-toolbox', read(os.path.join(SELFFLASH, 'stick-installer.sh.in')))


if __name__ == '__main__':
    unittest.main()
