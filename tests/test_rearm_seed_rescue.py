"""scripts/arco-wifi-rearm.sh: the USB rescue with wifi-seed.txt works on a printer that already has a network stored.

A printer carried to a new place with a broken display has its old network in the config, so the re-arm left
everything alone -- and the documented wifi-seed.txt on the stick was never read (docs/TROUBLESHOOTING.md). Now an
unused seed is taken over at every boot through the same safe takeover as on the first start
(apply-selfflash-seed.sh --wifi-seed-only), and consumed, so it does not repeat (2026-11-30).

The script runs as a copy (wlan0 moved into a temp dir) beside the real seed script, against fakes. Needs bash on a
POSIX system (WSL: python3 -m unittest tests.test_rearm_seed_rescue)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
REARM = os.path.join(SCRIPTS, 'arco-wifi-rearm.sh')
SEED = os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')
DOC = os.path.join(ROOT, 'docs', 'TROUBLESHOOTING.md')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
WLAN_TEST = '[ -d /sys/class/net/wlan0 ]'
OLD = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n\tssid="OldNet"\n\tpsk="oldpassword"\n}\n'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


class Texts(unittest.TestCase):
    def test_rearm_calls_the_seed_only_mode(self):
        self.assertTrue('apply-selfflash-seed.sh" --wifi-seed-only' in read(REARM))
        self.assertTrue(WLAN_TEST in read(REARM))

    def test_the_doc_says_the_seed_works_with_a_stored_network(self):
        doc = read(DOC)
        self.assertIn('wifi-seed.txt', doc)
        self.assertTrue('also on a printer that already has a network stored' in doc)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Rescue(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.stick = os.path.join(self.d, 'stick')
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        self.calls = os.path.join(self.d, 'calls.log')
        os.makedirs(self.stick)
        os.makedirs(os.path.join(self.d, 'sys', 'wlan0'))
        open(self.calls, 'w').close()
        kit = os.path.join(self.d, 'home', 'arco-unbound', 'scripts')
        self.rearm = os.path.join(kit, 'arco-wifi-rearm.sh')
        write(self.rearm, read(REARM).replace(WLAN_TEST, '[ -d %s ]' % os.path.join(self.d, 'sys', 'wlan0')), 0o755)
        shutil.copy(SEED, os.path.join(kit, 'apply-selfflash-seed.sh'))
        write(os.path.join(kit, 'resize-emmc.sh'), 'echo "resize $*" >> "$CALLS"\n', 0o755)
        write(os.path.join(self.bin, 'systemctl'),
              '#!/bin/bash\necho "systemctl $*" >> "$CALLS"\n'
              'case "$1" in is-active|is-enabled) exit 3 ;; esac\nexit 0\n', 0o755)
        write(self.wpa, OLD, 0o600)

    def run_rearm(self):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls, ARCO_WPA_CONF=self.wpa,
                   ARCO_REARM_LOG=os.path.join(self.d, 'rearm.log'), ARCO_USB_DIRS=self.stick, ARCO_USB_WAIT='0',
                   ARCO_SEED_STAMP=os.path.join(self.d, 'lib', 'seed-applied'),
                   ARCO_SEED_TMP=os.path.join(self.d, 'mnt'), ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'))
        r = subprocess.run(['bash', self.rearm], env=env, capture_output=True, text=True, encoding='utf-8',
                           timeout=60)
        return r.returncode, r.stdout + r.stderr, read(self.calls)

    def test_a_new_seed_replaces_the_stored_network(self):
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=NewPlace\nPSK=password123\nCOUNTRY=DE\n')
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertIn('ssid="NewPlace"', read(self.wpa))
        self.assertNotIn('OldNet', read(self.wpa))
        self.assertIn('systemctl restart wpa_supplicant@wlan0', calls)
        self.assertFalse(os.path.exists(os.path.join(self.stick, 'wifi-seed.txt')))
        self.assertTrue(os.path.exists(os.path.join(self.stick, 'wifi-seed.txt.applied')))
        self.assertNotIn('systemctl enable arco-firstrun.service', calls)

    def test_a_used_seed_is_not_applied_again(self):
        seed = 'SSID=NewPlace\nPSK=password123\nCOUNTRY=DE\n'
        write(os.path.join(self.stick, 'wifi-seed.txt'), seed)
        self.run_rearm()
        write(self.wpa, OLD, 0o600)                        # the owner set another network since
        write(os.path.join(self.stick, 'wifi-seed.txt'), seed)   # and the same file is still (again) on the stick
        open(self.calls, 'w').close()
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertNotIn('wpa_supplicant', calls)

    def test_an_unusable_seed_leaves_the_stored_network(self):
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=NewPlace\nPSK=short\n')
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertNotIn('wpa_supplicant', calls)

    def test_installer_markers_are_not_applied_on_a_set_up_printer(self):
        write(os.path.join(self.stick, '.arco-skip-portal'), '')
        write(os.path.join(self.stick, '.arco-wifi.conf'), 'network={\n\tssid="Installer"\n\tpsk="password123"\n}\n')
        write(os.path.join(self.stick, '.arco-display-reflash'), '')
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertTrue(os.path.exists(os.path.join(self.stick, '.arco-wifi.conf')))
        self.assertTrue(os.path.exists(os.path.join(self.stick, '.arco-display-reflash')))

    def test_no_stick_no_change(self):
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.wpa), OLD)
        self.assertIn('leaving the portal alone', out)

    def test_a_pending_resize_is_retried_at_every_boot(self):
        rc, out, calls = self.run_rearm()
        self.assertEqual(rc, 0, out)
        self.assertIn('resize --if-pending', calls)


if __name__ == '__main__':
    unittest.main()
