"""Audit 2026-11-26, security of the shell side: USB mount options, root writing onto the stick, the support
bundle's redaction, the Wi-Fi restore target, and the first start's online test.

Real bash against temporary directories, with fakes in PATH for mount, ip, sudo and the like. Needs a POSIX
system with GNU tools (WSL: python3 -m unittest tests.test_audit_scripts_security)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
POSIX = os.name == 'posix' and shutil.which('bash')


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path) as fh:
        return fh.read()


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def run_bash(self, args, stdin='', **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        e.update(env)
        return subprocess.run(['bash'] + list(args), input=stdin, env=e, capture_output=True, text=True)


class UsbMountOptions(Tmp):
    """system/arco-usb-mount: the fallback mount (ext4 and the like) is nosuid,nodev,noexec as well"""

    def test_both_tries_carry_the_options(self):
        log = os.path.join(self.d, 'mount.log')
        # the first try (FAT options) fails, as it does on ext4
        self.fake('mount', 'echo "$*" >> "%s"; [ "$(wc -l < "%s")" -ge 2 ]' % (log, log))
        self.fake('mountpoint', 'exit 1')
        self.fake('mkdir', 'exit 0')
        self.fake('logger', 'exit 0')
        r = self.run_bash([os.path.join(ROOT, 'system', 'arco-usb-mount'), 'add', 'sdb1'])
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = read(log).splitlines()
        self.assertEqual(len(calls), 2, calls)
        for c in calls:
            for opt in ('nosuid', 'nodev', 'noexec'):
                self.assertIn(opt, c)


class WriteIpNoSymlinks(Tmp):
    """scripts/arco-write-ip.sh: root does not write through links planted on the stick"""

    def test_planted_links_are_not_followed(self):
        home = os.path.join(self.d, 'home')
        kit = os.path.join(home, 'arco-unbound', 'scripts')
        os.makedirs(kit)
        shutil.copy(os.path.join(SCRIPTS, 'arco-write-ip.sh'), kit)
        usb = os.path.join(home, 'printer_data', 'gcodes', 'USB')
        os.makedirs(usb)
        victim = os.path.join(self.d, 'victim')
        victim2 = os.path.join(self.d, 'victim2')
        write(victim, 'precious\n')
        write(victim2, 'precious too\n')
        os.symlink(victim, os.path.join(usb, '.ip.txt.tmp'))
        os.symlink(victim2, os.path.join(usb, 'ip.txt'))
        self.fake('ip', 'echo "2: eth0    inet 192.168.1.50/24 brd 192.168.1.255 scope global eth0"')
        self.fake('mountpoint', '[ "$2" = "%s" ]' % usb)
        self.fake('hostname', 'echo unbound')
        self.fake('chown', 'exit 0')
        r = self.run_bash([os.path.join(kit, 'arco-write-ip.sh')])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(victim), 'precious\n')
        self.assertEqual(read(victim2), 'precious too\n')
        ip_txt = os.path.join(usb, 'ip.txt')
        self.assertFalse(os.path.islink(ip_txt))
        self.assertIn('192.168.1.50', read(ip_txt))
        self.assertEqual([f for f in os.listdir(usb) if f.startswith('.ip.txt.') and f != '.ip.txt.tmp'], [])

    def test_plain_stick_still_gets_its_note(self):
        home = os.path.join(self.d, 'home')
        kit = os.path.join(home, 'arco-unbound', 'scripts')
        os.makedirs(kit)
        shutil.copy(os.path.join(SCRIPTS, 'arco-write-ip.sh'), kit)
        usb = os.path.join(home, 'printer_data', 'gcodes', 'USB')
        os.makedirs(usb)
        self.fake('ip', 'echo "2: wlan0    inet 10.0.0.7/24 brd 10.0.0.255 scope global wlan0"')
        self.fake('mountpoint', '[ "$2" = "%s" ]' % usb)
        self.fake('hostname', 'echo unbound')
        self.fake('chown', 'exit 0')
        self.assertEqual(self.run_bash([os.path.join(kit, 'arco-write-ip.sh')]).returncode, 0)
        self.assertIn('http://10.0.0.7/', read(os.path.join(usb, 'ip.txt')))
        self.assertEqual(os.listdir(usb), ['ip.txt'])


class SeedTempNotOnStick(Tmp):
    """scripts/apply-selfflash-seed.sh: the Wi-Fi config is not staged under a fixed name on the stick"""

    def test_planted_link_is_not_followed(self):
        stick = os.path.join(self.d, 'stick')
        os.makedirs(stick)
        write(os.path.join(stick, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        victim = os.path.join(self.d, 'victim')
        write(victim, 'precious\n')
        os.symlink(victim, os.path.join(stick, '.arco-seed.tmp'))
        wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        self.fake('systemctl', 'exit 0')
        r = self.run_bash([os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')],
                          WPA=wpa, ARCO_USB_DIRS=stick, ARCO_SEED_STAMP=os.path.join(self.d, 'stamp'),
                          ARCO_SKIP_STAMP=os.path.join(self.d, 'skip'), ARCO_USB_WAIT='0',
                          ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                          ARCO_FLASH_FORCE=os.path.join(self.d, 'force'))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(victim), 'precious\n')
        self.assertIn('ssid="HomeNet"', read(wpa))
        self.assertEqual(os.stat(wpa).st_mode & 0o777, 0o600)


class SupportBundleRedaction(Tmp):
    """scripts/support-bundle.sh: tokens without a keyword in front are blanked as well"""

    SAMPLE = [
        ('url: tgram://123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/987654', '123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw'),
        ('url: https://discord.com/api/webhooks/123456789012345678/abcDEF-ghi_jklMNOpqr', 'abcDEF-ghi_jklMNOpqr'),
        ('url: https://hooks.slack.com/services/T0001/B0002/XXXXXXXXXXXXXXXXXXXXXXXX', 'XXXXXXXXXXXXXXXXXXXXXXXX'),
        ('header: Authorization Bearer abcdefghijkl0123456789', 'abcdefghijkl0123456789'),
        ('slack xoxb-1234567890-abcdefghijkl', 'xoxb-1234567890-abcdefghijkl'),
        ('remote https://example.org/hook?token=s3cr3tvalue&x=1', 's3cr3tvalue'),
        ('ghp_abcdefghijklmnopqrstuvwxyz0123456789', 'ghp_abcdefghijklmnopqrstuvwxyz0123456789'),
    ]
    KEEP = ['Stats 1234.5: gcodein=0 mcu: mcu_awake=0.003', 'Klipper state: Ready', '[printer]',
            'kinematics: corexy']

    def test_tokens_are_blanked_and_ordinary_lines_stay(self):
        f = os.path.join(self.d, 'sample.log')
        write(f, '\n'.join([s for s, _ in self.SAMPLE] + self.KEEP) + '\n')
        script = os.path.join(SCRIPTS, 'support-bundle.sh')
        r = self.run_bash(['-c', 'source <(sed -n "/^SECRETS=/,/^}/p" "$1"); redact_file "$2"; echo "$HITS"',
                           '_', script, f])
        self.assertEqual(r.returncode, 0, r.stderr)
        out = read(f)
        for line, secret in self.SAMPLE:
            self.assertNotIn(secret, out, line)
        for line in self.KEEP:
            self.assertIn(line, out)
        self.assertGreaterEqual(int(r.stdout.strip().splitlines()[-1]), len(self.SAMPLE))


class WifiRestoreTarget(Tmp):
    """scripts/settings-backup.sh restore-settings: the Wi-Fi target from the archive is not trusted"""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.d, 'home')
        self.sys = os.path.join(self.home, 'arco-settings-backup', 'system')
        os.makedirs(self.sys)
        self.log = os.path.join(self.d, 'sudo.log')
        self.fake('sudo', 'echo "$*" >> "%s"' % self.log)
        self.fake('systemctl', 'exit 3')       # no wpa_supplicant@<iface> answers: the kit's standard file

    def restore(self):
        r = self.run_bash([os.path.join(SCRIPTS, 'settings-backup.sh'), 'restore-settings'], stdin='y\n',
                          HOME=self.home)
        return r, (read(self.log) if os.path.exists(self.log) else '')

    def test_unexpected_path_falls_back_to_the_standard_file(self):
        write(os.path.join(self.sys, 'wpa_supplicant.conf'), 'network={}\n')
        write(os.path.join(self.sys, 'wpa_supplicant.path'), os.path.join(self.d, 'evil') + '\n')
        r, calls = self.restore()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('evil', calls)
        self.assertIn('/etc/wpa_supplicant/wpa_supplicant-wlan0.conf', calls)

    def test_a_recorded_generic_path_does_not_decide(self):
        """since 2026-11-30 the running system names the file (an older save recorded the generic one, which
        wpa_supplicant@wlan0 never reads); tests/test_settings_restore_checks.py covers the instances"""
        write(os.path.join(self.sys, 'wpa_supplicant.conf'), 'network={}\n')
        write(os.path.join(self.sys, 'wpa_supplicant.path'), '/etc/wpa_supplicant/wpa_supplicant.conf\n')
        _, calls = self.restore()
        self.assertIn('cp -f %s /etc/wpa_supplicant/wpa_supplicant-wlan0.conf'
                      % os.path.join(self.sys, 'wpa_supplicant.conf'), calls)
        self.assertNotIn(' /etc/wpa_supplicant/wpa_supplicant.conf', calls)

    def test_a_linked_config_is_not_copied(self):
        target = os.path.join(self.d, 'elsewhere')
        write(target, 'not a wifi file\n')
        os.symlink(target, os.path.join(self.sys, 'wpa_supplicant.conf'))
        _, calls = self.restore()
        self.assertNotIn('cp -f', calls)


class FirstrunOnline(Tmp):
    """scripts/arco-firstrun.sh online(): an address on Ethernet counts, not only one on wlan0"""

    def online(self, ip_body):
        self.fake('ip', ip_body)
        script = os.path.join(SCRIPTS, 'arco-firstrun.sh')
        r = self.run_bash(['-c', 'eval "$(grep -E "^online\\(\\)" "$1")"; online', '_', script])
        return r.returncode

    def test_ethernet_counts(self):
        body = ('case "$*" in *wlan0*) exit 0;; *"scope global"*) '
                'echo "2: eth0    inet 192.168.1.9/24 brd 192.168.1.255 scope global eth0";; esac')
        self.assertEqual(self.online(body), 0)

    def test_wlan_still_counts(self):
        body = ('case "$*" in *wlan0*|*"scope global"*) '
                'echo "3: wlan0    inet 10.0.0.7/24 brd 10.0.0.255 scope global dynamic wlan0";; esac')
        self.assertEqual(self.online(body), 0)

    def test_nothing_is_offline(self):
        self.assertEqual(self.online('exit 0'), 1)


class WpaConfigMode(unittest.TestCase):
    """scripts/optimize-boot.sh: wpa_supplicant writes its config (save_config) with umask 077, and a file
    already left at 0644 is put to 0600"""

    def test_dropin_sets_umask_and_existing_files_are_tightened(self):
        with open(os.path.join(SCRIPTS, 'optimize-boot.sh'), encoding='utf-8') as fh:
            src = fh.read()
        start = src.index('10-arco-netdev.conf" <<')
        dropin = src[start:src.index('\nEOF\n', start)]
        self.assertIn('\nUMask=0077\n', dropin)
        tail = src[start:src.index('ctrl-interface group netdev', start)]
        self.assertIn('chmod 600 "$_wc"', tail)
        self.assertIn('/etc/wpa_supplicant/wpa_supplicant-wlan0.conf', tail)


if __name__ == '__main__':
    unittest.main()
