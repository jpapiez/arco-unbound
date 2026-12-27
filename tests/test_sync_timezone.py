"""scripts/sync-timezone.sh: /etc/timezone follows the /etc/localtime link the display's setup moves"""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'sync-timezone.sh')


@unittest.skipUnless(shutil.which('sh') and os.name == 'posix', 'needs a POSIX sh')
class SyncTimezone(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.lt = os.path.join(self.d, 'localtime')
        self.tzf = os.path.join(self.d, 'timezone')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_it(self):
        env = dict(os.environ, ARCO_LOCALTIME=self.lt, ARCO_TIMEZONE_FILE=self.tzf)
        r = subprocess.run(['sh', SCRIPT], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def zone_file(self):
        with open(self.tzf) as f:
            return f.read()

    def put(self, text):
        with open(self.tzf, 'w') as f:
            f.write(text)

    def test_stale_utc_is_put_right(self):
        """test printer, 2026-11-20: localtime Europe/Berlin, the image's /etc/timezone still Etc/UTC"""
        os.symlink('../usr/share/zoneinfo/Europe/Berlin', self.lt)
        self.put('Etc/UTC\n')
        self.assertIn('Europe/Berlin', self.run_it())
        self.assertEqual(self.zone_file(), 'Europe/Berlin\n')

    def test_in_step_already_writes_nothing(self):
        os.symlink('/usr/share/zoneinfo/Europe/Berlin', self.lt)
        self.put('Europe/Berlin\n')
        before = os.stat(self.tzf).st_mtime_ns
        self.assertEqual(self.run_it(), '')
        self.assertEqual(os.stat(self.tzf).st_mtime_ns, before)

    def test_missing_file_is_created(self):
        os.symlink('/usr/share/zoneinfo/America/Argentina/Buenos_Aires', self.lt)
        self.run_it()
        self.assertEqual(self.zone_file(), 'America/Argentina/Buenos_Aires\n')

    def test_posix_prefix_is_dropped(self):
        os.symlink('/usr/share/zoneinfo/posix/Asia/Shanghai', self.lt)
        self.run_it()
        self.assertEqual(self.zone_file(), 'Asia/Shanghai\n')

    def test_a_copied_file_names_no_zone(self):
        with open(self.lt, 'wb') as f:
            f.write(b'TZif2')
        self.put('Etc/UTC\n')
        self.run_it()
        self.assertEqual(self.zone_file(), 'Etc/UTC\n')

    def test_a_link_outside_zoneinfo_is_left_alone(self):
        os.symlink('/tmp/whatever', self.lt)
        self.put('Etc/UTC\n')
        self.run_it()
        self.assertEqual(self.zone_file(), 'Etc/UTC\n')

    def test_odd_characters_are_refused(self):
        os.symlink('/usr/share/zoneinfo/Europe/Ber lin', self.lt)
        self.put('Etc/UTC\n')
        self.run_it()
        self.assertEqual(self.zone_file(), 'Etc/UTC\n')


if __name__ == '__main__':
    unittest.main()
