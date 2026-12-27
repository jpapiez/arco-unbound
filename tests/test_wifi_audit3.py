"""First-start Wi-Fi, third audit round (2026-12-14).

I4  scripts/apply-selfflash-seed.sh: a wifi-seed.txt beside the installer's .arco-wifi.conf is spent with it at the
    first start (stamped and retired), so the rescue at the next start (--wifi-seed-only) does not replace what the
    owner set since. A seed with other contents written later still applies.
I5  every writer of a typed name (setup portal, wifi-seed.txt, /boot/arco-wifi.txt) adds scan_ssid=1, the installer
    file's blocks are taken as they are, and the first start waits for a hidden network instead of giving up at once
    -- but only when the scan shows a network without a name; a typo with none in range still gives up at once.
I6  a country code is used only as exactly two letters (else 00); arco-firstwifi refuses a name or a password that
    wpa_supplicant would reject and writes its file atomically.

The shell parts need bash with GNU tools (WSL: python3 -m unittest test_wifi_audit3)."""
import hashlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
SEED = os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')
FIRSTWIFI = os.path.join(SCRIPTS, 'arco-firstwifi')
FIRSTRUN = os.path.join(SCRIPTS, 'arco-firstrun.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
OLD = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n\tssid="OldNet"\n\tpsk="oldpassword"\n}\n'
OWNER = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n\tssid="FixedOnDisplay"\n\tpsk="rightpassword"\n}\n'
INSTALLER = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\nnetwork={\n\tssid="HomeNet"\n\tpsk="wrongpassword"\n}\n'
SEED_TXT = 'SSID=HomeNet\r\nPSK=wrongpassword\r\nCOUNTRY=DE\r\n'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def load_portal():
    spec = importlib.util.spec_from_file_location('arco_portal_audit3', os.path.join(SCRIPTS, 'wifi-portal', 'portal.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.stick = os.path.join(self.d, 'stick')
        self.etc = os.path.join(self.d, 'etc')
        self.wpa = os.path.join(self.etc, 'wpa.conf')
        self.stamp = os.path.join(self.d, 'lib', 'seed-applied')
        self.calls = os.path.join(self.d, 'calls.log')
        os.makedirs(self.stick)
        open(self.calls, 'w').close()
        write(os.path.join(self.bin, 'systemctl'),
              '#!/bin/bash\necho "systemctl $*" >> "$CALLS"\ncase "$1" in is-active|is-enabled) exit 3 ;; esac\nexit 0\n',
              0o755)

    def stick_file(self, name, text=''):
        write(os.path.join(self.stick, name), text)

    def on_stick(self, name):
        return os.path.exists(os.path.join(self.stick, name))

    def env(self, **extra):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls, WPA=self.wpa,
                   ARCO_USB_DIRS=self.stick, ARCO_USB_WAIT='0', ARCO_SEED_STAMP=self.stamp,
                   ARCO_SKIP_STAMP=os.path.join(self.d, 'run', 'skip'),
                   ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                   ARCO_FLASH_FORCE=os.path.join(self.d, 'force'), ARCO_SEED_TMP=os.path.join(self.d, 'mnt'),
                   ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'))
        env.update(extra)
        return env

    def run_seed(self, *args, **extra):
        r = subprocess.run(['bash', SEED] + list(args), env=self.env(**extra), capture_output=True, text=True,
                           encoding='utf-8', timeout=60)
        return r.returncode, r.stdout + r.stderr

    def first_start_with_installer_file(self):
        write(self.wpa, OLD, 0o600)
        self.stick_file('.arco-skip-portal')
        self.stick_file('.arco-wifi.conf', INSTALLER)
        self.stick_file('wifi-seed.txt', SEED_TXT)


# ---- I4: the seed beside .arco-wifi.conf is spent with it ---------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class SeedBesideInstallerFile(Base):
    def test_first_start_stamps_and_retires_the_seed(self):
        self.first_start_with_installer_file()
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), INSTALLER)
        self.assertIn(sha(SEED_TXT), read(self.stamp).split())
        self.assertIn(sha(INSTALLER), read(self.stamp).split())
        self.assertFalse(self.on_stick('wifi-seed.txt'), out)
        applied = read(os.path.join(self.stick, 'wifi-seed.txt.applied'))
        self.assertIn('SSID=HomeNet\n', applied)
        self.assertIn('COUNTRY=DE\n', applied)
        self.assertNotIn('wrongpassword', applied)
        self.assertIn('marked as used', out)

    def test_second_start_leaves_what_the_owner_set_alone(self):
        self.first_start_with_installer_file()
        self.assertEqual(self.run_seed()[0], 0)
        write(self.wpa, OWNER, 0o600)                       # the owner corrected the password on the display
        self.stick_file('wifi-seed.txt', SEED_TXT)          # and the same seed is (still, again) on the stick
        open(self.calls, 'w').close()
        rc, out = self.run_seed('--wifi-seed-only')
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OWNER)
        self.assertNotIn('wpa_supplicant', read(self.calls))
        self.assertIn('already used', out)

    def test_a_new_seed_is_still_the_rescue(self):
        self.first_start_with_installer_file()
        self.assertEqual(self.run_seed()[0], 0)
        write(self.wpa, OWNER, 0o600)
        self.stick_file('wifi-seed.txt', 'SSID=NewPlace\r\nPSK=password123\r\nCOUNTRY=FR\r\n')
        rc, out = self.run_seed('--wifi-seed-only')
        self.assertEqual(rc, 0, out)
        self.assertIn('ssid="NewPlace"', read(self.wpa))
        self.assertIn('country=FR', read(self.wpa))
        self.assertIn('systemctl restart wpa_supplicant@wlan0', read(self.calls))

    def test_a_read_only_stick_does_not_fail_the_takeover(self):
        if os.geteuid() == 0:
            self.skipTest('root writes into a read-only directory')
        self.first_start_with_installer_file()
        os.chmod(self.stick, 0o500)
        self.addCleanup(os.chmod, self.stick, 0o700)
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), INSTALLER)
        self.assertTrue(self.on_stick('wifi-seed.txt'))     # could not be removed ...
        self.assertIn(sha(SEED_TXT), read(self.stamp).split())   # ... but the stamp holds it
        write(self.wpa, OWNER, 0o600)
        rc, out = self.run_seed('--wifi-seed-only')
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OWNER)

    def test_a_stamp_that_cannot_be_written_does_not_fail_the_takeover(self):
        self.first_start_with_installer_file()
        blocker = os.path.join(self.d, 'lib-is-a-file')
        write(blocker, '')
        rc, out = self.run_seed(ARCO_SEED_STAMP=os.path.join(blocker, 'seed-applied'))
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), INSTALLER)
        self.assertFalse(self.on_stick('wifi-seed.txt'), out)
        self.assertIn('could not record wifi-seed.txt', out)

    def test_without_the_installer_file_the_seed_is_applied_as_before(self):
        write(self.wpa, OLD, 0o600)
        self.stick_file('.arco-skip-portal')
        self.stick_file('wifi-seed.txt', 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertIn('psk="password123"', read(self.wpa))


# ---- I5: scan_ssid=1 from every writer of a typed name -----------------------------------------------------------
class PortalHidden(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p.WPA_CONF = os.path.join(self.d, 'wpa.conf')
        self.p.retire_stick_wifi = lambda: None

    def test_every_portal_block_has_scan_ssid(self):
        for ssid, psk in (('Home', 'password123'), ('Ho"me', 'pass\\word1'), ('Cafe', ''), ('Lab', 'AB' * 32)):
            self.p.write_wpa(ssid, psk, 'DE')
            text = read(self.p.WPA_CONF)
            self.assertEqual(text.count('    scan_ssid=1\n'), 1, text)
            self.assertTrue(text.endswith('    scan_ssid=1\n}\n'), text)

    def test_portal_country(self):
        for cc, want in (('D', '00'), ('deu', '00'), ('de', 'DE'), ('', '00')):
            self.p.write_wpa('Home', 'password123', cc)
            self.assertIn('country=%s\n' % want, read(self.p.WPA_CONF), cc)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class SeedHiddenAndCountry(Base):
    def seed(self, text):
        for f in os.listdir(self.stick):
            os.remove(os.path.join(self.stick, f))
        for f in (self.wpa, self.stamp):
            if os.path.exists(f):
                os.remove(f)
        self.stick_file('wifi-seed.txt', text)
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        return read(self.wpa), out

    def test_seed_block_has_scan_ssid(self):
        for text in ('SSID=Home\nPSK=password123\n', 'SSID=Ho"me\nPSK=password123\n', 'SSID=Cafe\n'):
            conf, out = self.seed(text)
            self.assertEqual(conf.count('\tscan_ssid=1\n'), 1, conf)
            self.assertTrue(conf.endswith('\tscan_ssid=1\n}\n'), conf)

    def test_open_network_still_works(self):
        conf, _ = self.seed('SSID=Cafe\nCOUNTRY=DE\n')
        self.assertIn('\tssid="Cafe"\n\tkey_mgmt=NONE\n', conf)

    def test_country(self):
        for line, want in (('COUNTRY=D\n', '00'), ('COUNTRY=deu\n', '00'), ('COUNTRY=de\n', 'DE'), ('', '00')):
            conf, out = self.seed('SSID=Home\nPSK=password123\n' + line)
            self.assertIn('country=%s\n' % want, conf, line)
            self.assertEqual('not a usable country code' in out, line in ('COUNTRY=D\n', 'COUNTRY=deu\n'), out)

    def test_a_bad_country_on_the_rescue_path_writes_a_working_file(self):
        write(self.wpa, OLD, 0o600)
        self.stick_file('wifi-seed.txt', 'SSID=Home\nPSK=password123\nCOUNTRY=D\n')
        rc, out = self.run_seed('--wifi-seed-only')
        self.assertEqual(rc, 0, out)
        self.assertIn('country=00\n', read(self.wpa))
        self.assertNotIn('country=D\n', read(self.wpa))
        self.assertNotIn('COUNTRY=D\n', read(os.path.join(self.stick, 'wifi-seed.txt.applied')))

    def test_sanitiser_keeps_a_hidden_block(self):
        portal = load_portal()
        portal.WPA_CONF = os.path.join(self.d, 'portal.conf')
        portal.retire_stick_wifi = lambda: None
        portal.write_wpa('Hidden', 'password123', 'DE')
        written = read(portal.WPA_CONF)
        write(self.wpa, OLD, 0o600)
        self.stick_file('.arco-skip-portal')
        self.stick_file('.arco-wifi.conf', written)
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertIn('    scan_ssid=1\n', read(self.wpa))
        self.assertNotIn('left out', out)


@unittest.skipUnless(POSIX and shutil.which('python3'), 'needs bash and python3 on a POSIX system')
class FirstWifi(Base):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.bin, 'iw'), '#!/bin/bash\necho "iw $*" >> "$CALLS"\n', 0o755)
        write(os.path.join(self.bin, 'ip'), '#!/bin/bash\necho "    inet 192.0.2.9/24 scope global wlan0"\n', 0o755)
        write(os.path.join(self.bin, 'sleep'), '#!/bin/bash\nexit 0\n', 0o755)
        self.src = os.path.join(self.d, 'boot', 'arco-wifi.txt')

    def run_fw(self, text):
        write(self.src, text)
        r = subprocess.run(['bash', FIRSTWIFI], env=self.env(ARCO_FIRSTWIFI_SRC=self.src, ARCO_FIRSTWIFI_WPA=self.wpa),
                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def test_a_short_password_is_refused_and_the_old_config_stays(self):
        write(self.wpa, OLD, 0o600)
        out = self.run_fw('SSID=Home\r\nPSK=short\r\nCOUNTRY=DE\r\n')
        self.assertEqual(read(self.wpa), OLD)
        self.assertIn('8 to 63', out)
        self.assertNotIn('wpa_supplicant', read(self.calls))

    def test_a_65_character_password_is_refused(self):
        write(self.wpa, OLD, 0o600)
        self.run_fw('SSID=Lab\r\nPSK=%s\r\n' % ('a' * 65))
        self.assertEqual(read(self.wpa), OLD)

    def test_a_long_ssid_is_refused_and_the_old_config_stays(self):
        write(self.wpa, OLD, 0o600)
        out = self.run_fw('SSID=%s\r\nPSK=password123\r\n' % ('x' * 40))
        self.assertEqual(read(self.wpa), OLD)
        self.assertIn('longer than 32 bytes', out)

    def test_a_valid_file_is_written_atomically(self):
        write(self.wpa, OLD, 0o600)
        self.run_fw('SSID=Home\r\nPSK=password123\r\nCOUNTRY=DE\r\n')
        conf = read(self.wpa)
        self.assertIn('    ssid="Home"\n    psk="password123"\n    scan_ssid=1\n}\n', conf)
        self.assertEqual(os.stat(self.wpa).st_mode & 0o777, 0o600)
        self.assertEqual(sorted(os.listdir(self.etc)), ['wpa.conf'])     # no temp file left beside it
        self.assertIn('systemctl restart wpa_supplicant@wlan0', read(self.calls))

    def test_an_unwritable_directory_keeps_the_old_config(self):
        if os.geteuid() == 0:
            self.skipTest('root writes into a read-only directory')
        write(self.wpa, OLD, 0o600)
        os.chmod(self.etc, 0o500)
        self.addCleanup(os.chmod, self.etc, 0o700)
        out = self.run_fw('SSID=Home\r\nPSK=password123\r\n')
        self.assertEqual(read(self.wpa), OLD)
        self.assertIn('stays as it was', out)
        self.assertNotIn('wpa_supplicant', read(self.calls))

    def test_open_network(self):
        self.run_fw('SSID=Cafe\r\nPSK=\r\n')
        self.assertIn('    ssid="Cafe"\n    key_mgmt=NONE\n    scan_ssid=1\n}\n', read(self.wpa))

    def test_country(self):
        for line, want in (('COUNTRY=D\r\n', 'country=00\n'), ('COUNTRY=deu\r\n', 'country=00\n'),
                           ('COUNTRY=de\r\n', 'country=DE\n')):
            self.run_fw('SSID=Home\r\nPSK=password123\r\n' + line)
            self.assertIn(want, read(self.wpa), line)
        self.run_fw('SSID=Home\r\nPSK=password123\r\n')
        self.assertNotIn('country=', read(self.wpa))             # no country given: none written, as before


# ---- I5: the first start waits for a hidden network ---------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class WaitOnline(unittest.TestCase):
    """wait_online from arco-firstrun.sh with wpa_cli, ip and sleep faked; the loop counter stands for seconds"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.wpa = os.path.join(self.d, 'wpa.conf')
        self.count = os.path.join(self.d, 'ip-calls')
        self.scan = os.path.join(self.d, 'scan.txt')
        write(os.path.join(self.bin, 'sleep'), '#!/bin/bash\nexit 0\n', 0o755)
        write(os.path.join(self.bin, 'wpa_cli'),
              '#!/bin/bash\ncase "$*" in\n'
              '  *scan_results*) cat "%s" ;;\n'
              '  *status*) echo "wpa_state=SCANNING" ;;\nesac\nexit 0\n' % self.scan, 0o755)

    HEAD = 'bssid / frequency / signal level / flags / ssid\n'
    NEIGHBOUR = 'aa:bb:cc:dd:ee:01\t2412\t-50\t[WPA2-PSK-CCMP][ESS]\tNeighbour\n'
    # the forms a network without a broadcast name takes in `wpa_cli scan_results`
    NAMELESS_EMPTY = 'aa:bb:cc:dd:ee:02\t2437\t-60\t[WPA2-PSK-CCMP][ESS]\t\n'
    NAMELESS_ZEROS = 'aa:bb:cc:dd:ee:03\t2462\t-55\t[WPA2-PSK-CCMP][ESS]\t\\x00\\x00\\x00\\x00\\x00\\x00\n'
    NAMELESS_NO_FIELD = 'aa:bb:cc:dd:ee:04\t5180\t-70\t[WPA2-PSK-CCMP][ESS]\n'
    HIDDEN = 'network={\n\tssid="Hidden"\n\tpsk="password123"\n\tscan_ssid=1\n}\n'

    def wait(self, conf, online_after=None, scan=None):
        write(self.wpa, conf)
        write(self.scan, self.HEAD + self.NEIGHBOUR + self.NAMELESS_EMPTY if scan is None else scan)
        n = 'X' if online_after is None else str(online_after)
        write(os.path.join(self.bin, 'ip'),
              '#!/bin/bash\nc=$(cat "%s" 2>/dev/null || echo 0); c=$((c+1)); echo $c > "%s"\n'
              '[ "%s" != X ] && [ "$c" -gt "%s" ] && echo "    inet 192.0.2.9/24 scope global wlan0"\nexit 0\n'
              % (self.count, self.count, n, n), 0o755)
        prog = ('WPA="$2"; eval "$(sed -n "/^wanted_hidden()/,/^}/p; /^wanted_ssid()/,/^}/p; '
                '/^wait_online()/,/^}/p" "$1")"; wait_online 90')
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        r = subprocess.run(['bash', '-c', prog, '_', FIRSTRUN, self.wpa], env=env, capture_output=True, text=True,
                           timeout=60)
        return r.returncode, r.stdout + r.stderr

    def test_a_visible_name_not_in_the_scan_still_goes_to_the_portal_at_once(self):
        rc, out = self.wait('network={\n\tssid="Typo"\n\tpsk="password123"\n}\n')
        self.assertEqual(rc, 1, out)
        self.assertIn('SSID-NOT-FOUND', out)
        self.assertIn('no address after 89s', out)

    def test_a_hidden_name_not_in_the_scan_is_waited_for_up_to_the_cap(self):
        rc, out = self.wait('network={\n\tssid="Hidden"\n\tpsk="password123"\n\tscan_ssid=1\n}\n')
        self.assertEqual(rc, 1, out)
        self.assertIn('SSID-NOT-SEEN-HIDDEN', out)
        self.assertNotIn('SSID-NOT-FOUND', out)
        self.assertIn('no address after 150s', out)          # a wrong name still ends in the portal, at the cap

    def test_a_hidden_network_that_joins_late_is_online(self):
        rc, out = self.wait('network={\n\tssid="Hidden"\n\tpsk="password123"\n\tscan_ssid=1\n}\n', online_after=120)
        self.assertEqual(rc, 0, out)
        self.assertIn('online after 120s', out)

    def test_scan_ssid_before_the_ssid_line_is_read_right(self):
        rc, out = self.wait('network={\n\tscan_ssid=1\n\tssid="Hidden"\n\tpsk="password123"\n}\n')
        self.assertIn('"Hidden" is not in the scan', out)
        self.assertIn('no address after 150s', out)

    def test_only_the_first_block_counts(self):
        rc, out = self.wait('network={\n\tssid="Typo"\n\tpsk="password123"\n}\n'
                            'network={\n\tssid="Other"\n\tscan_ssid=1\n\tpsk="password123"\n}\n')
        self.assertIn('SSID-NOT-FOUND', out)

    # ---- the long wait only with a nameless entry in range (2026-12-14) ----
    def test_each_nameless_form_keeps_the_long_wait(self):
        for entry in (self.NAMELESS_EMPTY, self.NAMELESS_ZEROS, self.NAMELESS_NO_FIELD):
            rc, out = self.wait(self.HIDDEN, scan=self.HEAD + self.NEIGHBOUR + entry)
            self.assertEqual(rc, 1, out)
            self.assertIn('SSID-NOT-SEEN-HIDDEN', out, repr(entry))
            self.assertNotIn('SSID-NOT-FOUND', out)
            self.assertIn('no address after 150s', out)

    def test_a_single_zero_byte_name_counts_as_nameless(self):
        rc, out = self.wait(self.HIDDEN, scan=self.HEAD + self.NEIGHBOUR +
                            'aa:bb:cc:dd:ee:05\t2412\t-40\t[WPA2-PSK-CCMP][ESS]\t\\x00\n')
        self.assertIn('SSID-NOT-SEEN-HIDDEN', out)

    def test_a_typo_with_no_nameless_entry_goes_to_the_portal_at_once(self):
        rc, out = self.wait(self.HIDDEN, scan=self.HEAD + self.NEIGHBOUR)
        self.assertEqual(rc, 1, out)
        self.assertIn('SSID-NOT-FOUND', out)
        self.assertNotIn('SSID-NOT-SEEN-HIDDEN', out)
        self.assertIn('no address after 89s', out)           # the same moment as before scan_ssid=1 came in

    def test_a_name_with_zero_bytes_and_more_is_not_nameless(self):
        rc, out = self.wait(self.HIDDEN, scan=self.HEAD + self.NEIGHBOUR +
                            'aa:bb:cc:dd:ee:06\t2412\t-40\t[ESS]\t\\x00Lab\n')
        self.assertIn('SSID-NOT-FOUND', out)
        self.assertIn('no address after 89s', out)

    def test_the_name_in_the_scan_waits_as_before(self):
        rc, out = self.wait(self.HIDDEN, scan=self.HEAD + self.NEIGHBOUR +
                            'aa:bb:cc:dd:ee:07\t2412\t-40\t[WPA2-PSK-CCMP][ESS]\tHidden\n', online_after=100)
        self.assertEqual(rc, 0, out)
        self.assertIn('"Hidden" is on the air', out)
        self.assertNotIn('may be a hidden network', out)
        self.assertIn('online after 100s', out)

    def test_without_scan_ssid_a_nameless_entry_changes_nothing(self):
        rc, out = self.wait('network={\n\tssid="Typo"\n\tpsk="password123"\n}\n',
                            scan=self.HEAD + self.NEIGHBOUR + self.NAMELESS_EMPTY + self.NAMELESS_ZEROS)
        self.assertIn('SSID-NOT-FOUND', out)
        self.assertIn('no address after 89s', out)

    def test_an_empty_scan_waits_as_before(self):
        for scan in ('', self.HEAD):
            for conf in (self.HIDDEN, 'network={\n\tssid="Typo"\n\tpsk="password123"\n}\n'):
                rc, out = self.wait(conf, scan=scan)
                self.assertEqual(rc, 1, out)
                self.assertIn('SCAN-EMPTY', out)
                self.assertNotIn('SSID-NOT', out)
                self.assertIn('no address after 150s', out)


if __name__ == '__main__':
    unittest.main()
