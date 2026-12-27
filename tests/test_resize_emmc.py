"""scripts/resize-emmc.sh: a resize that did not happen is a failure, and it is retried until it did.

growpart's "NOCHANGE" (exit 1 with that word) is "already at its full size"; any other failure of growpart or
resize2fs used to read as done as well. Now the result is measured: the partition must end near the end of the
disk, the filesystem must fill the partition (16 MiB tolerance each). A mismatch or a failed step ends non-zero and
leaves a "resize pending" marker; --if-pending (arco-wifi-rearm.sh, at every boot) retries only then, and a
verified resize removes the marker. arco-firstrun.sh logs the output and is not held up by it (2026-11-30).

Runs the real script against fakes (sysfs in a temp dir); needs bash on a POSIX system
(WSL: python3 -m unittest tests.test_resize_emmc)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
RESIZE = os.path.join(SCRIPTS, 'resize-emmc.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
DISK = 61071360          # sectors of a 32 GB module
START = 1056768          # where the root partition starts
SMALL = 12582912         # the image's partition (6 GiB)
FULL = DISK - START - 2048


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


class Callers(unittest.TestCase):
    def test_firstrun_logs_the_output(self):
        s = read(os.path.join(SCRIPTS, 'arco-firstrun.sh'))
        self.assertFalse('bash "$DIR/resize-emmc.sh" >/dev/null 2>&1' in s)
        self.assertTrue('bash "$DIR/resize-emmc.sh" 2>&1' in s)

    def test_rearm_retries_a_pending_resize(self):
        self.assertTrue('resize-emmc.sh" --if-pending' in read(os.path.join(SCRIPTS, 'arco-wifi-rearm.sh')))


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Resize(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.sys = os.path.join(self.d, 'sys')
        self.calls = os.path.join(self.d, 'calls.log')
        self.pending = os.path.join(self.d, 'lib', 'resize-pending')
        open(self.calls, 'w').close()
        write(os.path.join(self.sys, 'mmcblk1', 'size'), '%d\n' % DISK)
        write(os.path.join(self.sys, 'mmcblk1p2', 'start'), '%d\n' % START)
        self.part(SMALL)
        self.fs(SMALL)
        self.fake('findmnt', 'echo /dev/mmcblk1p2')
        self.fake('lsblk', 'echo mmcblk1')
        self.fake('df', 'echo "/dev/mmcblk1p2  6G  4G  2G  67% /"')
        self.fake('sudo', 'exec "$@"')
        self.fake('logger', 'echo "logger $*" >> "$CALLS"')
        # growpart grows the partition in sysfs; resize2fs grows the filesystem to the partition
        self.growpart('echo "CHANGED: partition=2"; echo %d > "$SYS/mmcblk1p2/size"; exit 0' % FULL)
        self.resize2fs('cat "$SYS/mmcblk1p2/size" > "$SYS/fs-sectors"; exit 0')
        self.fake('dumpe2fs', 'echo "Block count:              $(( $(cat "$SYS/fs-sectors") / 8 ))"\n'
                              'echo "Block size:               4096"')

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def growpart(self, body):
        self.fake('growpart', 'echo "growpart $*" >> "$CALLS"\n' + body)

    def resize2fs(self, body):
        self.fake('resize2fs', 'echo "resize2fs $*" >> "$CALLS"\n' + body)

    def part(self, sectors):
        write(os.path.join(self.sys, 'mmcblk1p2', 'size'), '%d\n' % sectors)

    def fs(self, sectors):
        write(os.path.join(self.sys, 'fs-sectors'), '%d\n' % sectors)

    def run_resize(self, *args):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls, SYS=self.sys,
                   ARCO_SYS_BLOCK=self.sys, ARCO_RESIZE_PENDING=self.pending)
        r = subprocess.run(['bash', RESIZE] + list(args), env=env, capture_output=True, text=True,
                           encoding='utf-8', timeout=60)
        return r.returncode, r.stdout + r.stderr

    # ---- what used to read as done ---------------------------------------------------------------------------
    def test_a_growpart_failure_is_not_nochange(self):
        self.growpart('echo "FAILED: failed to resize partition" >&2; exit 1')
        rc, out = self.run_resize()
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.pending), out)
        self.assertNotIn('Done.', out)

    def test_a_resize2fs_failure_fails(self):
        self.resize2fs('exit 1')
        rc, out = self.run_resize()
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.pending), out)

    def test_a_partition_that_did_not_grow_fails(self):
        self.growpart('echo "CHANGED: partition=2"; exit 0')                     # says so, the kernel disagrees
        rc, out = self.run_resize()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('partition', out)
        self.assertTrue(os.path.exists(self.pending), out)

    def test_a_filesystem_that_did_not_grow_fails(self):
        self.resize2fs('exit 0')
        rc, out = self.run_resize()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('filesystem', out)
        self.assertTrue(os.path.exists(self.pending), out)

    # ---- what has to keep working ------------------------------------------------------------------------------
    def test_a_resize_that_worked_clears_the_marker(self):
        write(self.pending, '')
        rc, out = self.run_resize()
        self.assertEqual(rc, 0, out)
        self.assertIn('Done.', out)
        self.assertFalse(os.path.exists(self.pending), out)

    def test_nochange_on_a_full_card_is_done(self):
        self.part(FULL)
        self.fs(FULL)
        self.growpart('echo "NOCHANGE: partition 2 is size %d. it cannot be grown"; exit 1' % FULL)
        rc, out = self.run_resize()
        self.assertEqual(rc, 0, out)
        self.assertIn('already', out)
        self.assertFalse(os.path.exists(self.pending), out)

    def test_nochange_with_a_small_filesystem_still_grows_it(self):
        self.part(FULL)
        self.growpart('echo "NOCHANGE: partition 2 is size %d. it cannot be grown"; exit 1' % FULL)
        rc, out = self.run_resize()
        self.assertEqual(rc, 0, out)
        self.assertIn('resize2fs', read(self.calls))

    def test_if_pending_does_nothing_without_the_marker(self):
        rc, out = self.run_resize('--if-pending')
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.calls), '')

    def test_if_pending_retries_with_the_marker(self):
        write(self.pending, '')
        rc, out = self.run_resize('--if-pending')
        self.assertEqual(rc, 0, out)
        self.assertIn('growpart', read(self.calls))
        self.assertFalse(os.path.exists(self.pending), out)


if __name__ == '__main__':
    unittest.main()
