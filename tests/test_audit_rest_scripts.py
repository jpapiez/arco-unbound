"""Audit 2026-11-26, the rest under scripts/, system/ and revert-to-buster/:

  scripts/arco-firstwifi          a quote or backslash in /boot/arco-wifi.txt goes out in hex, 64 hex digits as an
                                  unquoted key; everything else as before
  revert-to-buster/flash-buster-mcus.sh   no .bin is flashed unless SHA256SUMS.txt beside it vouches for it
  system/arco-firstrun.service    Type=exec: the first start no longer holds multi-user.target
  scripts/resize-emmc.sh          downloads nothing; without growpart the step is skipped and says so
  scripts/selfupdate.sh, scripts/unbound-install.sh   untracked files stay, a file the update brings is moved aside,
                                  the stash is named with how to get it back; a repeat install names what differs
  scripts/addon_merge.py          the first AddOn.cfg.pre-merge.bak is never overwritten
  scripts/optimize-boot.sh        the login banner shows the kit's VERSION, git describe only as an addition
  system/arco-usb-mount           arco-privacy-off.txt on a stick switches the privacy mode off
  scripts/channel.sh              names the version like the login banner
  scripts/arco-wifi-rearm.sh      says what a start of the Type=exec first start does

The shell tests need bash and git on a POSIX system (WSL: python3 -m unittest tests.test_audit_rest_scripts)."""
import hashlib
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
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
GIT = POSIX and bool(shutil.which('git'))
BASE = '077828a'          # the last commit before this change: the reference for "byte for byte as before"

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def fake(d, name, body):
    write(os.path.join(d, name), '#!/bin/bash\n' + body + '\n', 0o755)


def pbkdf2(ssid, psk):
    return hashlib.pbkdf2_hmac('sha1', psk.encode('utf-8'), ssid.encode('utf-8'), 4096, 32).hex()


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

    def git(self, cwd, *args):
        return subprocess.run(['git', '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()


# ---- 1. arco-firstwifi ---------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('python3'), 'needs bash and python3 on a POSIX system')
class FirstWifi(Tmp):
    def setUp(self):
        super().setUp()
        fake(self.bin, 'systemctl', 'echo "systemctl $*" >> "$CALLS"; [ "$1" = is-active ] && exit 3; exit 0')
        fake(self.bin, 'iw', 'exit 0')
        fake(self.bin, 'ip', 'echo "    inet 192.0.2.9/24 scope global wlan0"')
        fake(self.bin, 'sleep', 'exit 0')
        self.src = os.path.join(self.d, 'arco-wifi.txt')

    def run_it(self, script, ssid, psk, **extra):
        write(self.src, 'SSID=%s\r\nPSK=%s\r\nCOUNTRY=DE\r\n' % (ssid, psk))
        wpa = os.path.join(self.d, 'wpa-%d.conf' % len(os.listdir(self.d)))
        r = subprocess.run(['bash', script], env=self.env(ARCO_FIRSTWIFI_SRC=self.src, ARCO_FIRSTWIFI_WPA=wpa, **extra),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return read(wpa), r.stderr

    def base_script(self):
        old = base_text('scripts/arco-firstwifi')
        if old is None:
            self.skipTest('commit %s not reachable here' % BASE)
        wpa = os.path.join(self.d, 'wpa-base.conf')
        old = old.replace('C=/boot/arco-wifi.txt;', 'C=%s;' % self.src) \
                 .replace('WPA=/etc/wpa_supplicant/wpa_supplicant-wlan0.conf', 'WPA=%s' % wpa)
        path = os.path.join(self.d, 'firstwifi-base')
        write(path, old, 0o755)
        return path, wpa

    def test_plain_values_byte_for_byte_as_at_base(self):
        script, wpa = self.base_script()
        for ssid, psk in (('HomeNet', 'password123'), ('Müller Gäste', 'Grüße äöü $`*'), ('Cafe', ''),
                          ("it's", "single'quote")):
            new, _ = self.run_it(os.path.join(SCRIPTS, 'arco-firstwifi'), ssid, psk)
            write(self.src, 'SSID=%s\r\nPSK=%s\r\nCOUNTRY=DE\r\n' % (ssid, psk))
            subprocess.run(['bash', script], env=self.env(), capture_output=True, check=True)
            # the one line added since: scan_ssid=1 for hidden networks (tests/test_wifi_audit3.py)
            self.assertEqual(new.replace('    scan_ssid=1\n', ''), read(wpa), (ssid, psk))

    def test_quote_and_backslash_in_hex(self):
        ssid, psk = 'Home"Net', 'pa"ss\\word'
        text, _ = self.run_it(os.path.join(SCRIPTS, 'arco-firstwifi'), ssid, psk)
        self.assertIn('    # ssid="Home"Net"\n', text)
        self.assertIn('    ssid=%s\n' % ssid.encode().hex(), text)
        self.assertIn('    psk=%s\n' % pbkdf2(ssid, psk), text)
        self.assertNotIn(psk, text)
        self.assertIn('GROUP=netdev', text)

    def test_without_python_the_old_line_and_a_warning(self):
        fake(self.bin, 'python3', 'exit 127')
        text, err = self.run_it(os.path.join(SCRIPTS, 'arco-firstwifi'), 'Home', 'pa"ss\\word')
        self.assertIn('    psk="pa\\"ss\\\\word"\n', text)
        self.assertIn('enter it on the display', err)

    def test_64_hex_digits_are_a_finished_key_without_quotes(self):
        # psk="<64 hex>" is a passphrase over 63 characters: wpa_supplicant refuses the whole file
        key = 'AB01' * 16
        for ssid in ('Lab', 'Home"Net'):
            text, _ = self.run_it(os.path.join(SCRIPTS, 'arco-firstwifi'), ssid, key)
            self.assertIn('    psk=%s\n' % key.lower(), text, ssid)
            self.assertNotIn('psk="', text)
        # 63 hex digits are a passphrase as before; 65 are refused since 2026-12-14 (tests/test_wifi_audit3.py)
        for p in ('a' * 63,):
            text, _ = self.run_it(os.path.join(SCRIPTS, 'arco-firstwifi'), 'Lab', p)
            self.assertIn('    psk="%s"\n' % p, text)


# ---- 3. flash-buster-mcus.sh -------------------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('sha256sum'), 'needs bash and sha256sum on a POSIX system')
class BusterSums(Tmp):
    def setUp(self):
        super().setUp()
        self.stick = os.path.join(self.d, 'stick')
        os.makedirs(self.stick)
        shutil.copy(os.path.join(ROOT, 'revert-to-buster', 'flash-buster-mcus.sh'), self.stick)
        self.f103 = os.path.join(self.stick, 'arco-f103-test.bin')
        self.f407 = os.path.join(self.stick, 'arco-f407-test.bin')
        with open(self.f103, 'wb') as fh:
            fh.write(b'f103 firmware\x00\x01')
        with open(self.f407, 'wb') as fh:
            fh.write(b'f407 firmware\x00\x02')
        self.home = os.path.join(self.d, 'home')
        write(os.path.join(self.home, 'katapult', 'scripts', 'flashtool.py'), '# stand-in\n')
        fake(self.bin, 'python3', 'echo "python3 $*" >> "$CALLS"; exit 0')
        fake(self.bin, 'dfu-util', 'echo "dfu-util $*" >> "$CALLS"; echo "File downloaded successfully"; exit 0')
        fake(self.bin, 'lsusb', 'echo "Bus 001 Device 002: ID 0483:df11 STM Device in DFU Mode"')
        fake(self.bin, 'sudo', '"$@"')
        fake(self.bin, 'systemctl', 'echo "systemctl $*" >> "$CALLS"; [ "$1" = is-active ] && exit 3; exit 0')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'sleep', 'exit 0')

    def sums(self, **override):
        lines = []
        for path in (self.f407, self.f103):
            with open(path, 'rb') as fh:
                h = hashlib.sha256(fh.read()).hexdigest()
            name = os.path.basename(path)
            lines.append('%s  %s' % (override.get(name, h), name))
        write(os.path.join(self.stick, 'SHA256SUMS.txt'), '\r\n'.join(lines) + '\r\n')

    def run_it(self, which):
        env = self.env(HOME=self.home)
        env.pop('SUDO_USER', None)
        r = subprocess.run(['bash', os.path.join(self.stick, 'flash-buster-mcus.sh'), which], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8')
        return r.returncode, r.stdout + r.stderr

    def flashed_f103(self):
        return '-f %s' % self.f103 in self.log()

    def test_matching_sums_flash(self):
        self.sums()
        rc, out = self.run_it('all')
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.flashed_f103(), self.log())
        self.assertIn('dfu-util', self.log())
        self.assertIn('checksum OK', out)

    def test_missing_sums_flash_nothing(self):
        rc, out = self.run_it('all')
        self.assertEqual(rc, 1, out)
        self.assertFalse(self.flashed_f103(), self.log())
        self.assertNotIn('dfu-util', self.log())
        self.assertIn('SHA256SUMS.txt is missing', out)

    def test_wrong_sum_flashes_nothing(self):
        self.sums(**{'arco-f103-test.bin': '0' * 64, 'arco-f407-test.bin': '1' * 64})
        rc, out = self.run_it('all')
        self.assertEqual(rc, 1, out)
        self.assertFalse(self.flashed_f103(), self.log())
        self.assertNotIn('dfu-util', self.log())
        self.assertIn('does NOT match', out)

    def test_unlisted_bin_is_not_flashed(self):
        write(os.path.join(self.stick, 'SHA256SUMS.txt'), '%s  other.bin\n' % ('0' * 64))
        rc, out = self.run_it('f103')
        self.assertEqual(rc, 1, out)
        self.assertFalse(self.flashed_f103(), self.log())
        self.assertIn('not listed', out)


# ---- 4. arco-firstrun.service --------------------------------------------------------------------------------
class FirstrunType(unittest.TestCase):
    def test_exec_not_oneshot(self):
        unit = read(os.path.join(ROOT, 'system', 'arco-firstrun.service'))
        self.assertRegex(unit, r'(?m)^Type=exec$')
        self.assertNotRegex(unit, r'(?m)^Type=oneshot')
        self.assertNotRegex(unit, r'(?m)^ExecStartPost=')
        self.assertRegex(unit, r'(?m)^RemainAfterExit=no$')


# ---- 5. resize-emmc.sh ---------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class ResizeDownloadsNothing(Tmp):
    def test_no_growpart_no_apt(self):
        for tool in ('grep', 'tail', 'cat'):
            os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        fake(self.bin, 'findmnt', 'echo /dev/mmcblk1p2')
        fake(self.bin, 'lsblk', 'echo mmcblk1')
        fake(self.bin, 'df', 'echo "/dev/mmcblk1p2  6G  4G  2G  67% /"')
        for name in ('sudo', 'apt', 'apt-get', 'resize2fs', 'logger'):
            fake(self.bin, name, 'echo "%s $*" >> "$CALLS"' % name)
        env = dict(GIT_ENV, PATH=self.bin, CALLS=self.calls)
        r = subprocess.run([shutil.which('bash'), os.path.join(SCRIPTS, 'resize-emmc.sh')], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        called = [line.split()[0] for line in self.log().splitlines()]
        self.assertEqual(called, ['logger'], self.log())      # no sudo, no apt, no resize2fs
        self.assertIn('growpart is missing', r.stderr)
        self.assertIn('logger', self.log())


# ---- 6a/6b. update chain -------------------------------------------------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class UpdateKeepsUntracked(Tmp):
    """the new version adds new.txt; the owner has an untracked new.txt, an untracked notes.txt and an edit"""

    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.d, 'origin')
        os.makedirs(self.origin)
        self.git(self.origin, 'init', '-q', '-b', 'main')
        write(os.path.join(self.origin, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.origin, 'b.txt'), 'b\n')
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), '#!/bin/bash\necho "after $1" >> "$CALLS"\n',
              0o755)
        write(os.path.join(self.origin, 'scripts', 'plain.sh'), 'echo plain\n', 0o644)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'one')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.origin, self.kit], env=self.env(), check=True)
        write(os.path.join(self.origin, 'VERSION'), '1.0.1\n')
        write(os.path.join(self.origin, 'new.txt'), 'from the kit\n')
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'two')
        self.new = self.git(self.origin, 'rev-parse', 'HEAD')
        # the owner's state
        write(os.path.join(self.kit, 'b.txt'), 'b, edited\n')
        write(os.path.join(self.kit, 'notes.txt'), 'mine\n')
        write(os.path.join(self.kit, 'new.txt'), 'my own new.txt\n')

    def check_after(self, out):
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.new)
        self.assertEqual(read(os.path.join(self.kit, 'notes.txt')), 'mine\n')          # not stashed away
        self.assertEqual(read(os.path.join(self.kit, 'new.txt')), 'from the kit\n')
        aside = [f for f in os.listdir(self.kit) if f.startswith('new.txt.local-')]
        self.assertEqual(len(aside), 1, os.listdir(self.kit))
        self.assertEqual(read(os.path.join(self.kit, aside[0])), 'my own new.txt\n')
        self.assertEqual(read(os.path.join(self.kit, 'b.txt')), 'b\n')                 # the edit is in the stash
        stash = self.git(self.kit, 'stash', 'list')
        self.assertEqual(len(stash.splitlines()), 1, stash)
        self.assertIn('stash pop', out)
        self.assertIn('stash list', out)
        self.git(self.kit, 'stash', 'pop')
        self.assertEqual(read(os.path.join(self.kit, 'b.txt')), 'b, edited\n')

    def test_selfupdate(self):
        text = read(os.path.join(SCRIPTS, 'selfupdate.sh'))
        script = ('set -uo pipefail\nKIT="$1"; cd "$KIT" || exit 9\nBRANCH=main\nafter_update(){ echo AFTER; }\n'
                  # update() notes itself in the clone-repair marker (tests/test_clone_repair.py)
                  + re.search(r'(?ms)^# >>> clone-repair >>>.*?^# <<< clone-repair <<<\n', text).group(0)
                  + shell_function(text, 'update') + shell_function(text, 'move_untracked_blockers')
                  + shell_function(text, 'put_back_untracked_blockers') + 'update\n')
        r = subprocess.run(['bash', '-c', script, 'u', self.kit], env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # since 2026-12-14 the after-update of the version just pulled runs (its own selfupdate.sh after), not the
        # function the running script holds in memory
        self.assertNotIn('AFTER', r.stdout)
        self.assertIn('after after', read(self.calls))
        self.check_after(r.stdout)

    def bundle(self):
        b = os.path.join(self.d, 'kit.bundle')
        self.git(self.origin, 'bundle', 'create', b, '--all')
        return b

    def install(self, b):
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'unbound-install.sh'), b],
                              env=self.env(ARCO_KIT=self.kit), capture_output=True, text=True)

    def test_usb_install(self):
        r = self.install(self.bundle())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.check_after(r.stdout)

    def test_repeat_install_names_what_differs(self):
        b = self.bundle()
        self.assertEqual(self.install(b).returncode, 0)
        self.git(self.kit, 'stash', 'drop')
        # a file the power loss cut short; the chmod +x of the installer itself is not reported
        with open(os.path.join(self.kit, 'VERSION'), 'wb') as fh:
            fh.write(b'1.0\x00\x00')
        r = self.install(b)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('already installed', r.stdout)
        self.assertIn('    VERSION\n', r.stdout)
        self.assertNotIn('plain.sh', r.stdout)
        self.assertIn('checkout HEAD -- <file>', r.stdout)
        self.assertEqual(self.log().count('after after'), 2)


# ---- 6c. addon_merge.py --------------------------------------------------------------------------------------
class AddonMergeKeepsTheFirstBackup(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        spec = importlib.util.spec_from_file_location('addon_merge_rest', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.cfg = os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg')
        self.tpl = os.path.join(self.d, 'AddOn.cfg.template')
        write(self.cfg, '[respond]\n# the owner\'s own file\n')

    def merge(self, *feats):
        text = '[respond]\n'
        for f in feats:
            text += '\n#@FEAT %s | test block\n[gcode_macro %s]\ngcode:\n  M117 %s\n#@ENDFEAT\n' % (f, f.upper(), f)
        write(self.tpl, text)
        with mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', self.cfg, self.tpl]), \
                mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}):
            self.assertEqual(self.mod.main(), 0)

    def test_second_merge_keeps_the_first_backup(self):
        original = read(self.cfg)
        self.merge('audit_x')
        self.assertEqual(read(self.cfg + '.pre-merge.bak'), original)
        before_second = read(self.cfg)
        self.merge('audit_x', 'audit_y')
        self.assertEqual(read(self.cfg + '.pre-merge.bak'), original)
        self.assertEqual(read(self.cfg + '.pre-merge.last.bak'), before_second)
        self.assertIn('[gcode_macro AUDIT_Y]', read(self.cfg))
        before_third = read(self.cfg)
        self.merge('audit_x', 'audit_y', 'audit_z')
        self.assertEqual(read(self.cfg + '.pre-merge.bak'), original)
        self.assertEqual(read(self.cfg + '.pre-merge.last.bak'), before_third)


# ---- 7. login banner -----------------------------------------------------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class BannerVersion(Tmp):
    def version_of(self, kitdir):
        text = read(os.path.join(SCRIPTS, 'optimize-boot.sh'))
        start = text.index('\n_ver=') + 1
        end = text.index('install -Dm644 /dev/stdin /etc/arco-unbound.motd', start)
        r = subprocess.run(['bash', '-c', 'KITDIR="$1"\n' + text[start:end] + 'printf "%s" "$_ver"', 'b', kitdir],
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def kit(self, version, tag_last=False):
        k = os.path.join(self.d, 'kit')
        os.makedirs(k)
        self.git(k, 'init', '-q', '-b', 'main')
        write(os.path.join(k, 'VERSION'), '1.0.6\n')
        self.git(k, 'add', '-A')
        self.git(k, 'commit', '-qm', 'one')
        self.git(k, 'tag', 'v1.0.6')
        if version is None:
            os.remove(os.path.join(k, 'VERSION'))
        else:
            write(os.path.join(k, 'VERSION'), version + '\n')
        self.git(k, 'add', '-A')
        self.git(k, 'commit', '-qm', 'two')
        if tag_last:
            self.git(k, 'tag', 'v' + version)
        return k

    def test_version_file_first_describe_as_addition(self):
        v = self.version_of(self.kit('1.0.8'))
        self.assertTrue(v.startswith('1.0.8 (v1.0.6-1-g'), v)

    def test_tagged_release_shows_the_version_once(self):
        self.assertEqual(self.version_of(self.kit('1.0.8', tag_last=True)), '1.0.8')

    def test_without_version_file_the_tag_as_before(self):
        self.assertEqual(self.version_of(self.kit(None)), 'v1.0.6')


# ---- 8. privacy mode off from a USB stick --------------------------------------------------------------------
class UsbPrivacyText(unittest.TestCase):
    def test_called_after_the_mount_and_never_fatal(self):
        s = read(os.path.join(ROOT, 'system', 'arco-usb-mount'))
        add = s[s.index('  add)'):s.index('  remove)')]
        self.assertIn('if mountpoint -q "$mnt"; then ( privacy_rescue ) || true; fi', add)
        self.assertLess(add.index('mount -o'), add.index('privacy_rescue'))
        self.assertIn('PRIVACY_HELPER=/usr/local/sbin/arco-privacy', s)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class UsbPrivacy(Tmp):
    def setUp(self):
        super().setUp()
        self.stick = os.path.join(self.d, 'stick')
        os.makedirs(self.stick)
        fake(self.bin, 'logger', 'echo "logger $*" >> "$CALLS"')
        self.helper = os.path.join(self.d, 'arco-privacy')
        self.set_helper(0)
        self.func = shell_function(read(os.path.join(ROOT, 'system', 'arco-usb-mount')), 'privacy_rescue')

    def set_helper(self, rc):
        fake(self.d, 'arco-privacy', 'echo "helper $*" >> "$CALLS"; echo off; exit %d' % rc)

    def rescue(self, helper=None):
        script = 'mnt="$1"; PRIVACY_HELPER="$2"\n' + self.func + 'privacy_rescue; echo "rc=$?"\n'
        r = subprocess.run(['bash', '-c', script, 'r', self.stick, helper or self.helper], env=self.env(),
                           capture_output=True, text=True)
        self.assertIn('rc=0', r.stdout, r.stderr)
        return r

    def trigger(self):
        return os.path.join(self.stick, 'arco-privacy-off.txt')

    def test_switches_off_and_renames(self):
        write(self.trigger(), 'please\n')
        self.rescue()
        self.assertIn('helper off', self.log())
        self.assertFalse(os.path.exists(self.trigger()))
        self.assertEqual(read(self.trigger() + '.done'), 'please\n')
        self.assertIn('switched OFF from the USB stick', self.log())

    def test_nothing_without_the_file(self):
        self.rescue()
        self.assertEqual(self.log(), '')

    def test_a_link_is_not_followed(self):
        target = os.path.join(self.d, 'elsewhere')
        write(target, 'precious\n')
        os.symlink(target, self.trigger())
        self.rescue()
        self.assertNotIn('helper', self.log())
        self.assertTrue(os.path.islink(self.trigger()))
        self.assertEqual(read(target), 'precious\n')
        self.assertIn('not a plain file', self.log())

    def test_a_link_under_the_done_name_is_replaced_not_written_through(self):
        target = os.path.join(self.d, 'elsewhere')
        write(target, 'precious\n')
        os.symlink(target, self.trigger() + '.done')
        write(self.trigger(), 'please\n')
        self.rescue()
        self.assertEqual(read(target), 'precious\n')
        self.assertFalse(os.path.islink(self.trigger() + '.done'))
        self.assertEqual(read(self.trigger() + '.done'), 'please\n')

    def test_without_the_helper_nothing_happens(self):
        write(self.trigger(), 'please\n')
        self.rescue(helper=os.path.join(self.d, 'missing'))
        self.assertTrue(os.path.exists(self.trigger()))
        self.assertIn('not installed', self.log())

    def test_a_failed_switch_keeps_the_file_for_the_next_try(self):
        self.set_helper(1)
        write(self.trigger(), 'please\n')
        self.rescue()
        self.assertTrue(os.path.exists(self.trigger()))
        self.assertFalse(os.path.exists(self.trigger() + '.done'))
        self.assertIn('failed (rc=1)', self.log())


# ---- 9. channel.sh names the version like the login banner -------------------------------------------------
class ChannelVersionText(unittest.TestCase):
    def test_both_lines_use_the_version_file(self):
        text = read(os.path.join(SCRIPTS, 'channel.sh'))
        self.assertIn('echo "   Version: $(kit_version)"', text)
        self.assertIn('echo "${CG}   Now on $target — $(kit_version)${C0}"', text)
        self.assertEqual(text.count('git describe --tags'), 1)   # only inside kit_version


@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class ChannelVersion(BannerVersion):
    def version_of(self, kitdir):
        func = shell_function(read(os.path.join(SCRIPTS, 'channel.sh')), 'kit_version')
        r = subprocess.run(['bash', '-c', func + 'cd "$1" && kit_version', 'c', kitdir],
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_without_version_file_the_tag_as_before(self):
        # as before in channel.sh: the full describe, not only the last tag
        self.assertTrue(self.version_of(self.kit(None)).startswith('v1.0.6-1-g'))

    def test_no_tag_no_file(self):
        k = os.path.join(self.d, 'bare')
        os.makedirs(k)
        self.git(k, 'init', '-q', '-b', 'main')
        self.assertEqual(self.version_of(k), '?')


# ---- 10. the re-arm says what a start of the Type=exec first start does ---------------------------------------
class RearmStartsExec(unittest.TestCase):
    def test_comment_matches_the_unit(self):
        unit = read(os.path.join(ROOT, 'system', 'arco-firstrun.service'))
        self.assertIn('\nType=exec\n', unit)
        text = read(os.path.join(SCRIPTS, 'arco-wifi-rearm.sh'))
        self.assertNotIn('firstrun is a oneshot', text)
        self.assertIn('arco-firstrun.service is Type=exec', text)
        # nothing after the start waits for it: the start is the last call
        tail = text[text.index('systemctl start arco-firstrun.service'):]
        self.assertEqual(tail.split('\n', 1)[1].strip(), 'exit 0')


if __name__ == '__main__':
    unittest.main()
