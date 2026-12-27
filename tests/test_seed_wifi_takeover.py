"""scripts/apply-selfflash-seed.sh: Wi-Fi from the stick replaces the printer's config only by a safe takeover.

The config on the printer stays until a new file with at least one network block has been written, read back and
moved into place in one rename. A source that leaves no network after the filter is "nothing usable here": the
next source (wifi-seed.txt) is tried and the printer's config is not touched. The stick's source is consumed only
after a takeover that worked; a write that fails keeps it, says so and ends the script non-zero (2026-11-30).

Needs bash on a POSIX system (WSL: python3 -m unittest tests.test_seed_wifi_takeover)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, 'scripts', 'apply-selfflash-seed.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
OLD = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n\tssid="OldNet"\n\tpsk="oldpassword"\n}\n'
EAP_ONLY = 'network={\n\tssid="Office"\n\tkey_mgmt=WPA-EAP\n\tidentity="me"\n}\n'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Takeover(unittest.TestCase):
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
        write(os.path.join(self.bin, 'systemctl'), '#!/bin/bash\necho "systemctl $*" >> "$CALLS"\nexit 0\n', 0o755)
        write(self.wpa, OLD, 0o600)

    def stick_file(self, name, text=''):
        write(os.path.join(self.stick, name), text)

    def on_stick(self, name):
        return os.path.exists(os.path.join(self.stick, name))

    def run_seed(self, wpa=None):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls, WPA=wpa or self.wpa,
                   ARCO_USB_DIRS=self.stick, ARCO_USB_WAIT='0', ARCO_SEED_STAMP=self.stamp,
                   ARCO_SKIP_STAMP=os.path.join(self.d, 'run', 'skip'),
                   ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                   ARCO_FLASH_FORCE=os.path.join(self.d, 'force'), ARCO_SEED_TMP=os.path.join(self.d, 'mnt'),
                   ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'))
        r = subprocess.run(['bash', SEED], env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        return r.returncode, r.stdout + r.stderr

    def stamped(self):
        return os.path.exists(self.stamp) and read(self.stamp).strip() != ''

    # ---- nothing usable from one source: the printer's config stays, the next source is tried ------------------
    def test_a_filtered_out_installer_file_falls_through_to_the_seed(self):
        self.stick_file('.arco-skip-portal')
        self.stick_file('.arco-wifi.conf', EAP_ONLY)
        self.stick_file('wifi-seed.txt', 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertFalse(self.on_stick('wifi-seed.txt'), out)

    def test_a_filtered_out_installer_file_alone_leaves_the_config(self):
        self.stick_file('.arco-skip-portal')
        self.stick_file('.arco-wifi.conf', EAP_ONLY)
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertTrue(self.on_stick('.arco-wifi.conf'), out)          # not consumed: nothing was taken over
        self.assertNotIn('systemctl restart wpa_supplicant@wlan0', read(self.calls) if os.path.exists(self.calls) else '')

    # ---- a write that fails keeps everything as it was and says so ---------------------------------------------
    def broken_wpa(self):
        blocker = os.path.join(self.d, 'etc-is-a-file')
        write(blocker, '')
        return os.path.join(blocker, 'wpa.conf')

    def test_installer_file_kept_when_the_config_cannot_be_written(self):
        self.stick_file('.arco-skip-portal')
        self.stick_file('.arco-wifi.conf', 'network={\n\tssid="HomeNet"\n\tpsk="password123"\n}\n')
        rc, out = self.run_seed(wpa=self.broken_wpa())
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(self.on_stick('.arco-wifi.conf'), out)
        self.assertTrue(self.on_stick('.arco-skip-portal'), out)
        self.assertFalse(self.stamped(), out)

    def test_seed_kept_when_the_config_cannot_be_written(self):
        self.stick_file('wifi-seed.txt', 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        rc, out = self.run_seed(wpa=self.broken_wpa())
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(self.on_stick('wifi-seed.txt'), out)
        self.assertFalse(self.on_stick('wifi-seed.txt.applied'), out)
        self.assertFalse(self.stamped(), out)
        self.assertNotIn('wifi-seed.txt applied', out)

    def test_existing_config_untouched_when_the_new_file_cannot_be_moved_in(self):
        # the directory can be read but not written: no temp file there, so nothing may replace the old config
        if os.geteuid() == 0:
            self.skipTest('root writes into a read-only directory')
        self.stick_file('wifi-seed.txt', 'SSID=HomeNet\nPSK=password123\n')
        os.chmod(self.etc, 0o500)
        self.addCleanup(os.chmod, self.etc, 0o700)
        rc, out = self.run_seed()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertTrue(self.on_stick('wifi-seed.txt'), out)

    # ---- the takeover that works ---------------------------------------------------------------------------------
    def test_takeover_leaves_one_file_with_mode_0600(self):
        self.stick_file('wifi-seed.txt', 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertEqual(os.listdir(self.etc), ['wpa.conf'])               # no temp file left beside it
        self.assertEqual(os.stat(self.wpa).st_mode & 0o777, 0o600)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertTrue(self.stamped())
        self.assertTrue(self.on_stick('wifi-seed.txt.applied'))


if __name__ == '__main__':
    unittest.main()
