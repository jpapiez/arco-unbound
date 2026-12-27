"""Clone repair: an update cut off half-way (power loss) no longer leaves a kit clone that every later update fails on.

scripts/unbound-install.sh (USB, from a bundle) and scripts/selfupdate.sh (online) leave a marker in .git before
they change the clone and remove it once the clone is consistent again. At the start of the next run the same
clone-repair block in both scripts finds the marker, or a clone git cannot read, and puts the clone onto the state
the interrupted update was heading for (when it is complete in the clone) or the state before -- never anything
else. The owner's changed tracked files are kept first, untracked files stay, the owner's own commits are only
reported.

Real bash and git against throwaway repositories. They need a POSIX system
(WSL: python3 -m unittest tests.test_clone_repair)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
INSTALL = os.path.join(SCRIPTS, 'unbound-install.sh')
SELFUPDATE = os.path.join(SCRIPTS, 'selfupdate.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('git'))
BASE = '28c7e91'          # the last commit before the clone repair: the reference for "the same output as before"
MARK = '.git/arco-update-in-progress'
MUTEX = '.git/arco-update.mutex'
BLOCK_RE = r'(?ms)^# >>> clone-repair >>>.*?^# <<< clone-repair <<<\n'

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
AFTER_STUB = '#!/bin/bash\necho "$1" >> "$AUDIT_MARK"\n'


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path, newline='') as fh:
        return fh.read()


class SameBlock(unittest.TestCase):
    """the USB installer cannot use the printer's copy, so the block is kept twice -- and kept identical"""

    def test_the_block_is_byte_for_byte_the_same_in_both_scripts(self):
        a = re.search(BLOCK_RE, read(INSTALL))
        b = re.search(BLOCK_RE, read(SELFUPDATE))
        self.assertTrue(a and b)
        self.assertEqual(a.group(0), b.group(0))

    def test_each_script_names_its_own_voice_before_the_block(self):
        for path in (INSTALL, SELFUPDATE):
            text = read(path)
            self.assertLess(text.index('_cr_say(){'), text.index('# >>> clone-repair >>>'), path)

    @unittest.skipUnless(POSIX, 'needs bash')
    def test_both_scripts_parse(self):
        for path in (INSTALL, SELFUPDATE):
            r = subprocess.run(['bash', '-n', path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, path + r.stderr)


class Base(unittest.TestCase):
    """origin: c1 (1.0.0: a.txt, b.txt, gone.txt) -> c2 (2.0.0: a.txt changed, new.txt added, gone.txt removed);
    the kit is a clone at c1, the bundle carries c2"""

    after_script = AFTER_STUB

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.audit = os.path.join(self.d, 'after.log')
        self.seen = os.path.join(self.d, 'marker-seen.log')
        self.real_git = shutil.which('git')
        # a git that records whether the update marker is there when the clone is switched over, and that fails on
        # purpose for one subcommand when asked to; everything else goes to the real git
        write(os.path.join(self.bin, 'git'),
              '#!/bin/bash\n'
              'sub=""\n'
              'for a in "$@"; do case "$a" in -*) ;; *) sub="$a"; break;; esac; done\n'
              'case "$sub" in merge|read-tree) [ -e "%s" ] && echo "$sub" >> "%s";; esac\n'
              'if [ -n "${FAIL_SUB:-}" ] && [ "$sub" = "$FAIL_SUB" ]; then echo "forced failure" >&2; exit 1; fi\n'
              'exec "%s" "$@"\n' % (MARK, self.seen, self.real_git), 0o755)
        write(os.path.join(self.bin, 'curl'), '#!/bin/bash\nexit 7\n', 0o755)

        self.origin = os.path.join(self.d, 'origin')
        os.makedirs(self.origin)
        self.git(self.origin, 'init', '-q', '-b', 'main')
        write(os.path.join(self.origin, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.origin, 'a.txt'), 'a1\n')
        write(os.path.join(self.origin, 'b.txt'), 'b\n')
        write(os.path.join(self.origin, 'gone.txt'), 'removed in 2.0.0\n')
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), self.after_script, 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'c1')
        self.git(self.origin, 'tag', '-a', '-m', 'release', 'v1.0.0')
        self.c1 = self.git(self.origin, 'rev-parse', 'HEAD')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.origin, self.kit], env=self.env(), check=True)
        write(os.path.join(self.origin, 'VERSION'), '2.0.0\n')
        write(os.path.join(self.origin, 'a.txt'), 'a2\n')
        write(os.path.join(self.origin, 'new.txt'), 'new in 2.0.0\n')
        self.git(self.origin, 'rm', '-q', 'gone.txt')
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'c2')
        self.git(self.origin, 'tag', '-a', '-m', 'release', 'v2.0.0')
        self.c2 = self.git(self.origin, 'rev-parse', 'HEAD')
        self.bundle = os.path.join(self.d, 'kit.bundle')
        self.git(self.origin, 'bundle', 'create', self.bundle, '--all')

    # ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────
    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.pop('FAIL_SUB', None)
        e.update(extra)
        return e

    def git(self, cwd, *args, check=True):
        return subprocess.run([self.real_git, '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=check).stdout.strip()

    def kpath(self, *parts):
        return os.path.join(self.kit, *parts)

    def install(self, bundle=None, **extra):
        return subprocess.run(['bash', INSTALL, bundle or self.bundle],
                              env=self.env(ARCO_KIT=self.kit, AUDIT_MARK=self.audit, **extra),
                              capture_output=True, text=True)

    def repair(self, **extra):
        """only the clone-repair block, as both scripts carry it"""
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        script = ('set -uo pipefail\ncd "$1" || exit 9\n_cr_say(){ echo "$*"; }\n' + block
                  + 'cr_repair; rc=$?\n[ -n "$CR_WHY" ] && echo "WHY: $CR_WHY"\nexit $rc\n')
        return subprocess.run(['bash', '-c', script, 'r', self.kit], env=self.env(**extra), capture_output=True,
                              text=True)

    def mark(self, old, new, kind='forward', branch='main'):
        write(self.kpath(MARK), 'old=%s\nnew=%s\nbranch=%s\nkind=%s\ntime=2026-11-27T00:00:00Z\n'
              % (old, new, branch, kind))

    def fetch_target(self, ref='refs/arco-usb/main'):
        """what the interrupted install had already done: the package's commit in a ref of its own (loose objects)"""
        self.git(self.kit, '-c', 'fetch.unpackLimit=100000', 'fetch', '-q', '--no-tags', self.origin,
                 '+refs/heads/main:' + ref)

    def snapshot(self):
        """every byte of the clone, .git included (only the update lock file, which holds nothing, left out)"""
        out = {}
        for top, dirs, files in os.walk(self.kit):
            for n in files:
                p = os.path.join(top, n)
                rel = os.path.relpath(p, self.kit)
                if rel == os.path.normpath(MUTEX):
                    continue
                with open(p, 'rb') as fh:
                    out[rel] = fh.read()
        return out

    def head(self):
        return self.git(self.kit, 'rev-parse', 'HEAD')

    def clean(self):
        return self.git(self.kit, 'status', '--porcelain', '--untracked-files=no') == ''

    def assert_on(self, sha):
        self.assertEqual(self.head(), sha)
        self.assertEqual(self.git(self.kit, 'symbolic-ref', 'HEAD'), 'refs/heads/main')
        self.assertTrue(self.clean(), self.git(self.kit, 'status', '--porcelain'))
        self.git(self.kit, 'fsck', '--connectivity-only', '--no-dangling', sha)
        self.assertFalse(os.path.exists(self.kpath(MARK)))
        self.assertFalse(os.path.exists(self.kpath('.git', 'index.lock')))

    def assert_files_of_c2(self):
        self.assertEqual(read(self.kpath('VERSION')), '2.0.0\n')
        self.assertEqual(read(self.kpath('a.txt')), 'a2\n')
        self.assertEqual(read(self.kpath('new.txt')), 'new in 2.0.0\n')
        self.assertFalse(os.path.exists(self.kpath('gone.txt')))

    def assert_files_of_c1(self):
        self.assertEqual(read(self.kpath('VERSION')), '1.0.0\n')
        self.assertEqual(read(self.kpath('a.txt')), 'a1\n')
        self.assertEqual(read(self.kpath('gone.txt')), 'removed in 2.0.0\n')
        self.assertFalse(os.path.exists(self.kpath('new.txt')))

    def half_switched_to_c2(self):
        """power loss in the middle of the switch: some files already 2.0.0, others still 1.0.0, a lock left over"""
        write(self.kpath('a.txt'), 'a2\n')
        write(self.kpath('new.txt'), 'new in 2.0.0\n')
        write(self.kpath('.git', 'index.lock'), '')

    def loose_object(self, sha):
        return self.kpath('.git', 'objects', sha[:2], sha[2:])


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class UsbRepair(Base):

    def assert_repaired_then_installed(self, r):
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('[unbound-install] repaired the kit', r.stdout)
        self.assert_on(self.c2)
        self.assert_files_of_c2()
        self.assertEqual(read(self.audit).split(), ['after'])

    # ── leftovers of an interrupted update, with its marker ──
    def test_a_left_over_index_lock_after_a_cut_off_update(self):
        self.fetch_target()
        self.mark(self.c1, self.c2)
        write(self.kpath('.git', 'index.lock'), '')
        r = self.install()
        self.assert_repaired_then_installed(r)
        self.assertIn('lock files removed', r.stdout)
        self.assertIn('heading for', r.stdout)
        self.assertIn('already installed', r.stdout)         # the repair already reached the package's state

    def test_half_switched_files_with_a_complete_target_end_on_the_target(self):
        self.fetch_target()
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        r = self.install()
        self.assert_repaired_then_installed(r)
        # files that are byte for byte one of the two versions are the switch's own work, not the owner's
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')

    def test_half_switched_files_with_an_incomplete_target_go_back(self):
        self.fetch_target()
        blob = self.git(self.kit, 'rev-parse', self.c2 + ':new.txt')
        os.remove(self.loose_object(blob))                  # the fetch was cut off: one object of 2.0.0 missing
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('before the interrupted update', r.stdout)
        self.assert_on(self.c1)
        self.assert_files_of_c1()
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')

    def test_a_target_that_never_arrived_goes_back(self):
        self.mark(self.c1, self.c2)                          # c2 was never fetched into this clone
        self.half_switched_to_c2()
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assert_on(self.c1)
        self.assertEqual(read(self.kpath('a.txt')), 'a1\n')
        # without 2.0.0 in the clone nothing proves a file to be the switch's work: it is kept, not dropped
        self.assertIn("kept in the stash 'arco-repair-", r.stdout)
        self.git(self.kit, 'stash', 'pop', '-q')
        self.assertEqual(read(self.kpath('a.txt')), 'a2\n')
        self.assertEqual(read(self.kpath('new.txt')), 'new in 2.0.0\n')   # untracked: stays

    def test_a_cut_off_bridge_read_tree_is_finished(self):
        self.fetch_target()
        self.git(self.kit, 'read-tree', '-m', '-u', self.c1, self.c2)   # files switched, branch not moved yet
        self.mark(self.c1, self.c2, kind='bridge')
        r = self.install()
        self.assert_repaired_then_installed(r)

    def test_an_owner_edit_survives_and_is_named(self):
        self.fetch_target()
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        write(self.kpath('b.txt'), 'b\nowner edit\n')
        r = self.install()
        self.assert_repaired_then_installed(r)
        self.assertIn("kept in the stash 'arco-repair-", r.stdout)
        self.assertIn('arco-repair-', self.git(self.kit, 'stash', 'list'))
        self.assertEqual(read(self.kpath('b.txt')), 'b\n')
        self.git(self.kit, 'stash', 'pop', '-q')
        self.assertEqual(read(self.kpath('b.txt')), 'b\nowner edit\n')

    def test_without_a_stash_the_edit_is_copied_beside_the_clone(self):
        self.fetch_target()
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        write(self.kpath('b.txt'), 'b\nowner edit\n')
        r = self.repair(FAIL_SUB='stash')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        bak = [n for n in os.listdir(self.d) if n.startswith('kit-repair-')]
        self.assertEqual(len(bak), 1, os.listdir(self.d))
        self.assertIn(os.path.join(self.d, bak[0]), r.stdout)
        self.assertEqual(read(os.path.join(self.d, bak[0], 'b.txt')), 'b\nowner edit\n')
        self.assert_on(self.c2)

    def test_an_untracked_file_stays(self):
        self.fetch_target()
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        write(self.kpath('mine.cfg'), 'owner file\n')
        write(self.kpath('dir', 'notes.txt'), 'owner notes\n')
        self.assert_repaired_then_installed(self.install())
        self.assertEqual(read(self.kpath('mine.cfg')), 'owner file\n')
        self.assertEqual(read(self.kpath('dir', 'notes.txt')), 'owner notes\n')

    def test_an_owner_file_the_update_had_moved_aside_gets_its_name_back(self):
        self.fetch_target()
        os.remove(self.loose_object(self.git(self.kit, 'rev-parse', self.c2 + ':new.txt')))
        self.mark(self.c1, self.c2)                          # c2 incomplete: back to c1, where new.txt is free
        write(self.kpath('new.txt.local-20261127-010203'), 'owner file under the name 2.0.0 brings\n')
        write(self.kpath('.git', 'index.lock'), '')
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.kpath('new.txt')), 'owner file under the name 2.0.0 brings\n')
        self.assert_on(self.c1)

    # ── what is only reported ──
    def test_own_commits_with_a_marker_are_only_reported(self):
        write(self.kpath('a.txt'), 'own work\n')
        self.git(self.kit, 'commit', '-qam', 'owner commit')
        self.fetch_target()
        self.mark(self.c1, self.c2)
        write(self.kpath('.git', 'index.lock'), '')
        before = self.snapshot()
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('[unbound-install] ERROR: ', r.stderr)
        self.assertIn('own commits?', r.stderr)
        self.assertIn('nothing changed', r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_own_commit_behind_an_empty_ref_is_only_reported(self):
        write(self.kpath('a.txt'), 'own work\n')
        self.git(self.kit, 'commit', '-qam', 'owner commit')
        write(self.kpath('.git', 'refs', 'heads', 'main'), '')
        before = self.snapshot()
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('not a released kit state', r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_no_marker_and_no_readable_state_changes_nothing(self):
        write(self.kpath('.git', 'refs', 'heads', 'main'), '')
        shutil.rmtree(self.kpath('.git', 'logs'))
        if os.path.exists(self.kpath('.git', 'ORIG_HEAD')):
            os.remove(self.kpath('.git', 'ORIG_HEAD'))
        write(self.kpath('.git', 'index.lock'), '')
        before = self.snapshot()
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('[unbound-install] ERROR: ', r.stderr)
        self.assertIn('cannot be told', r.stderr)
        self.assertIn('nothing changed', r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(os.path.exists(self.audit))

    def test_another_update_holding_the_lock_is_left_alone(self):
        import fcntl
        self.mark(self.c1, self.c2)
        with open(self.kpath(MUTEX), 'a') as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            before = self.snapshot()
            r = self.install(ARCO_LOCK_WAIT='1')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('another update of the kit is running', r.stderr)
        self.assertEqual(self.snapshot(), before)

    # ── damage without a marker ──
    def test_an_empty_branch_ref(self):
        write(self.kpath('.git', 'refs', 'heads', 'main'), '')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('repaired the kit', r.stdout)
        self.assertIn('kit updated: %s -> %s' % (self.c1[:7], self.c2[:7]), r.stdout)
        self.assert_on(self.c2)
        self.assert_files_of_c2()

    def test_an_empty_head(self):
        write(self.kpath('.git', 'HEAD'), '')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('HEAD rewritten', r.stdout)
        self.assertIn('kit updated', r.stdout)
        self.assert_on(self.c2)

    def test_a_head_cut_in_the_branch_name(self):
        write(self.kpath('.git', 'HEAD'), 'ref: refs/heads/ma')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assert_on(self.c2)

    def test_an_empty_index(self):
        write(self.kpath('.git', 'index'), '')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('index rebuilt', r.stdout)
        self.assert_on(self.c2)
        self.assert_files_of_c2()

    def test_a_cut_index(self):
        with open(self.kpath('.git', 'index'), 'rb') as fh:
            data = fh.read()
        with open(self.kpath('.git', 'index'), 'wb') as fh:
            fh.write(data[:len(data) // 2])
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('index rebuilt', r.stdout)
        self.assert_on(self.c2)

    def test_an_empty_remote_ref_is_dropped_and_comes_back(self):
        write(self.kpath('.git', 'refs', 'remotes', 'origin', 'main'), '')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('refs/remotes/origin/main', r.stdout)
        self.assert_on(self.c2)

    # ── the healthy way, and the marker's own life ──
    def test_a_healthy_clone_runs_as_before(self):
        old = subprocess.run([self.real_git, '-c', 'safe.directory=*', '-C', ROOT, 'show',
                              BASE + ':scripts/unbound-install.sh'], capture_output=True, text=True)
        if old.returncode != 0:
            self.skipTest('the reference commit %s is not in this checkout' % BASE)
        twin = os.path.join(self.d, 'twin')
        shutil.copytree(self.kit, twin, symlinks=True)
        old_script = os.path.join(self.d, 'old-install.sh')
        write(old_script, old.stdout)
        r_old = subprocess.run(['bash', old_script, self.bundle],
                               env=self.env(ARCO_KIT=twin, AUDIT_MARK=self.audit + '.old'),
                               capture_output=True, text=True)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((r.stdout, r.stderr, r.returncode), (r_old.stdout, r_old.stderr, r_old.returncode))
        self.assertNotIn('repair', r.stdout + r.stderr)
        self.assert_on(self.c2)

    def test_the_forward_way_writes_the_marker_and_removes_it(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.seen).split(), ['merge'])  # the marker was there while the branch moved
        self.assert_on(self.c2)

    def test_a_refused_fast_forward_removes_the_marker(self):
        r = self.install(FAIL_SUB='merge')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('fast-forward failed', r.stderr)
        self.assertFalse(os.path.exists(self.kpath(MARK)))
        self.assertEqual(self.head(), self.c1)


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class UsbBridgeMarker(Base):
    """a restarted history: root r1 with c1's content and the list of replaced commits, then n2"""

    def test_the_bridge_writes_the_marker_and_removes_it(self):
        new = os.path.join(self.d, 'new')
        os.makedirs(new)
        self.git(new, 'init', '-q', '-b', 'main')
        for name in self.git(self.kit, 'ls-files').split('\n'):
            dst = os.path.join(new, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(self.kpath(name), dst)
        write(os.path.join(new, 'scripts', 'replaced-history.txt'), self.c1 + '\n')
        self.git(new, 'add', '-A')
        self.git(new, 'commit', '-qm', 'r1')
        write(os.path.join(new, 'VERSION'), '3.0.0\n')
        self.git(new, 'commit', '-qam', 'n2')
        n2 = self.git(new, 'rev-parse', 'HEAD')
        bundle = os.path.join(self.d, 'new.bundle')
        self.git(new, 'bundle', 'create', bundle, '--all')
        r = self.install(bundle)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("history was restarted", r.stdout)
        self.assertEqual(read(self.seen).split(), ['read-tree'])
        self.assert_on(n2)


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class OnlineRepair(Base):
    """selfupdate.sh update against origin; the kit's own selfupdate.sh is the real one"""

    after_script = read(SELFUPDATE)

    def update(self, *args, **extra):
        return subprocess.run(['bash', self.kpath('scripts', 'selfupdate.sh')] + list(args or ['update']),
                              env=self.env(**extra), capture_output=True, text=True)

    def test_a_healthy_update_writes_the_marker_and_removes_it(self):
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('repaired', r.stdout)
        self.assertEqual(read(self.seen).split(), ['merge'])
        self.assert_on(self.c2)

    def test_a_cut_off_update_is_finished_online(self):
        self.git(self.kit, '-c', 'fetch.unpackLimit=100000', 'fetch', '-q', 'origin')
        self.mark(self.c1, self.c2)
        self.half_switched_to_c2()
        write(self.kpath('b.txt'), 'b\nowner edit\n')
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('repaired the kit after an interrupted update', r.stdout)
        self.assertIn("kept in the stash 'arco-repair-", r.stdout)
        self.assert_on(self.c2)
        self.assert_files_of_c2()

    def test_an_empty_head_online(self):
        write(self.kpath('.git', 'HEAD'), '')
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('HEAD rewritten', r.stdout)
        self.assert_on(self.c2)

    def test_own_commits_online_are_only_reported(self):
        write(self.kpath('a.txt'), 'own work\n')
        self.git(self.kit, 'commit', '-qam', 'owner commit')
        self.mark(self.c1, self.c2)
        before = self.snapshot()
        r = self.update()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('Not updated: ', r.stdout)
        self.assertIn('own commits?', r.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_check_only_names_it(self):
        self.mark(self.c1, self.c2)
        write(self.kpath('.git', 'index.lock'), '')
        before = self.snapshot()
        r = self.update('check')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('was interrupted', r.stdout)
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
