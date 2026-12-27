"""scripts/apply-selfflash-seed.sh: the installer's "install the display firmware again" is not lost on the hand-over.

The stick's .arco-display-reflash becomes display-flash.force on the printer. The marker on the stick goes only once
that job is written, read back and synced; when it cannot be written the marker stays, the failure is said, and the
script ends non-zero. The Wi-Fi from the same stick is still applied (2026-11-30).

Needs bash on a POSIX system (WSL: python3 -m unittest tests.test_seed_reflash_job)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
SEED = os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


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
class ReflashJob(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.stick = os.path.join(self.d, 'stick')
        self.marker = os.path.join(self.stick, '.arco-display-reflash')
        self.force = os.path.join(self.d, 'home', '.arco-unbound', 'display-flash.force')
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        os.makedirs(self.bin)
        os.makedirs(self.stick)
        write(os.path.join(self.bin, 'systemctl'), '#!/bin/bash\nexit 0\n', 0o755)
        write(self.marker, '')

    def run_seed(self, force=None):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), WPA=self.wpa, ARCO_USB_DIRS=self.stick,
                   ARCO_USB_WAIT='0', ARCO_SEED_STAMP=os.path.join(self.d, 'lib', 'seed-applied'),
                   ARCO_SKIP_STAMP=os.path.join(self.d, 'run', 'skip'),
                   ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                   ARCO_FLASH_FORCE=force or self.force, ARCO_SEED_TMP=os.path.join(self.d, 'mnt'),
                   ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'))
        r = subprocess.run(['bash', SEED], env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        return r.returncode, r.stdout + r.stderr

    def test_written_job_consumes_the_marker(self):
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.isfile(self.force), out)
        self.assertIn('flash the display firmware again', read(self.force))
        self.assertFalse(os.path.exists(self.marker), out)
        self.assertNotIn('ERROR', out)

    def test_parent_that_cannot_be_made_keeps_the_marker(self):
        blocker = os.path.join(self.d, 'home-is-a-file')
        write(blocker, '')
        rc, out = self.run_seed(force=os.path.join(blocker, 'display-flash.force'))
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.marker), out)
        self.assertIn('.arco-display-reflash', out)

    def test_job_that_cannot_be_written_keeps_the_marker(self):
        os.makedirs(self.force)                       # a directory in its place: the job cannot be written
        rc, out = self.run_seed()
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.marker), out)
        self.assertNotIn('flashed at this first start', out)

    def test_wifi_from_the_same_stick_is_still_applied(self):
        os.makedirs(self.force)
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        rc, out = self.run_seed()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertTrue(os.path.exists(self.marker), out)

    def test_no_marker_is_still_a_quiet_success(self):
        os.remove(self.marker)
        rc, out = self.run_seed()
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.force))


if __name__ == '__main__':
    unittest.main()
