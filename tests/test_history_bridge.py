"""The history bridge: a kit clone of the replaced history moves onto a restarted one, and nothing else does.

When the kit's history is restarted (one root commit with the released content, normal commits after it), every
older clone shares no commit with any later package. scripts/unbound-install.sh (USB, from a bundle) and
scripts/selfupdate.sh (online, from origin) take such a clone across only when the new history lists the clone's
HEAD in scripts/replaced-history.txt; every other case without an ancestry relation is refused, with nothing
changed, and a failure half-way puts the old state back.

Real bash and git against throwaway repositories. They need a POSIX system
(WSL: python3 -m unittest tests.test_history_bridge)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('git')

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}

LIST = 'scripts/replaced-history.txt'
# stand-in for the kit's own after-update: only records that it ran
AFTER_STUB = '#!/bin/bash\necho "$1" >> "$AUDIT_MARK"\n'


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path) as fh:
        return fh.read()


class Base(unittest.TestCase):
    """old history o1..o3 (tag v1.0.1 on o3), new history: root r1 with o3's content plus the list, then n2"""

    after_script = AFTER_STUB

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.mark = os.path.join(self.d, 'after.log')
        self.real_git = shutil.which('git')
        # a git that fails on purpose for one subcommand (and, if given, one exact argument); else the real one
        write(os.path.join(self.bin, 'git'),
              '#!/bin/bash\n'
              'sub=""\n'
              'for a in "$@"; do case "$a" in -*) ;; *) sub="$a"; break;; esac; done\n'
              'if [ -n "${FAIL_SUB:-}" ] && [ "$sub" = "$FAIL_SUB" ]; then\n'
              '  hit=1\n'
              '  if [ -n "${FAIL_ARG:-}" ]; then hit=0; for a in "$@"; do [ "$a" = "$FAIL_ARG" ] && hit=1; done; fi\n'
              '  [ "$hit" = 1 ] && { echo "forced failure: git $*" >&2; exit 1; }\n'
              'fi\n'
              'exec "%s" "$@"\n' % self.real_git, 0o755)
        write(os.path.join(self.bin, 'curl'), '#!/bin/bash\nexit 7\n', 0o755)

        self.old = os.path.join(self.d, 'old')
        os.makedirs(self.old)
        self.git(self.old, 'init', '-q', '-b', 'main')
        write(os.path.join(self.old, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.old, 'a.txt'), 'a1\n')
        write(os.path.join(self.old, 'gone.txt'), 'removed by the new history\n')
        write(os.path.join(self.old, 'scripts', 'selfupdate.sh'), self.after_script, 0o755)
        self.git(self.old, 'add', '-A')
        self.git(self.old, 'commit', '-qm', 'o1')
        self.o1 = self.git(self.old, 'rev-parse', 'HEAD')
        write(os.path.join(self.old, 'b.txt'), 'b\n')
        self.git(self.old, 'add', '-A')
        self.git(self.old, 'commit', '-qm', 'o2')
        self.o2 = self.git(self.old, 'rev-parse', 'HEAD')
        write(os.path.join(self.old, 'VERSION'), '1.0.1\n')
        self.git(self.old, 'commit', '-qam', 'o3')
        self.git(self.old, 'tag', '-a', '-m', 'old release', 'v1.0.1')
        self.o3 = self.git(self.old, 'rev-parse', 'HEAD')
        self.old_tag = self.git(self.old, 'rev-parse', 'refs/tags/v1.0.1')

        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.old, self.kit], env=self.env(), check=True)

        self.new = os.path.join(self.d, 'new')
        self.make_new_history(self.list_text())

    # ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────
    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        for k in ('FAIL_SUB', 'FAIL_ARG'):
            e.pop(k, None)
        e.update(extra)
        return e

    def git(self, cwd, *args):
        return subprocess.run([self.real_git, '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()

    def list_text(self):
        shas = self.git(self.old, 'rev-list', '--branches', '--tags').split()
        return '# commits of the replaced history\n\n' + '\n'.join(sorted(shas)) + '\n'

    def make_new_history(self, list_text):
        """the new history: root r1 = o3's files (+ the list when given), n2 = 1.0.2 with new.txt, gone.txt removed"""
        shutil.rmtree(self.new, ignore_errors=True)
        os.makedirs(self.new)
        self.git(self.new, 'init', '-q', '-b', 'main')
        for name in self.git(self.old, 'ls-files').split('\n'):
            src = os.path.join(self.old, name)
            dst = os.path.join(self.new, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        if list_text is not None:
            write(os.path.join(self.new, LIST), list_text)
        self.git(self.new, 'add', '-A')
        self.git(self.new, 'commit', '-qm', 'r1')
        self.git(self.new, 'tag', '-a', '-m', 'restarted release', 'v1.0.1')
        self.r1 = self.git(self.new, 'rev-parse', 'HEAD')
        write(os.path.join(self.new, 'VERSION'), '1.0.2\n')
        write(os.path.join(self.new, 'new.txt'), 'brought by the new history\n')
        write(os.path.join(self.new, 'other.txt'), 'also new\n')
        self.git(self.new, 'rm', '-q', 'gone.txt')
        self.git(self.new, 'add', '-A')
        self.git(self.new, 'commit', '-qm', 'n2')
        self.git(self.new, 'tag', '-a', '-m', 'release', 'v1.0.2')
        self.n2 = self.git(self.new, 'rev-parse', 'HEAD')
        self.bundle = os.path.join(self.d, 'kit.bundle')
        if os.path.exists(self.bundle):
            os.remove(self.bundle)
        self.git(self.new, 'bundle', 'create', self.bundle, '--all')

    def install(self, bundle=None, **extra):
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'unbound-install.sh'), bundle or self.bundle],
                              env=self.env(ARCO_KIT=self.kit, AUDIT_MARK=self.mark, **extra),
                              capture_output=True, text=True)

    def state(self):
        """everything a refused or rolled-back install must leave as it was"""
        return {
            'head': self.git(self.kit, 'rev-parse', 'HEAD'),
            'branch': self.git(self.kit, 'symbolic-ref', 'HEAD'),
            'refs': self.git(self.kit, 'for-each-ref', '--format=%(refname) %(objectname)'),
            'status': self.git(self.kit, 'status', '--porcelain', '--untracked-files=all'),
            'stash': self.git(self.kit, 'stash', 'list'),
            'files': {n: read(os.path.join(self.kit, n))
                      for n in sorted(os.listdir(self.kit)) if os.path.isfile(os.path.join(self.kit, n))},
        }

    def runs_of_after(self):
        try:
            return read(self.mark).split()
        except OSError:
            return []

    def assert_bridged(self, r):
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the kit's history was restarted; this copy was moved onto the new one", r.stdout)
        self.assertIn('refs/arco/replaced-history', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.n2)
        self.assertEqual(self.git(self.kit, 'symbolic-ref', 'HEAD'), 'refs/heads/main')
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.2\n')
        self.assertTrue(os.path.isfile(os.path.join(self.kit, 'new.txt')))
        self.assertFalse(os.path.exists(os.path.join(self.kit, 'gone.txt')))
        self.assertEqual(self.runs_of_after(), ['after'])

    def assert_refused(self, r, before, words):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('[unbound-install] ERROR: ', r.stderr)
        self.assertIn(words, r.stderr)
        self.assertIn('nothing changed', r.stderr)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.runs_of_after(), [])


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class UsbBridge(Base):

    def test_bridge_from_the_old_tip(self):
        r = self.install()
        self.assert_bridged(r)
        # what the panel checks afterwards: VERSION and HEAD's commit against the manifest
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.n2)
        # origin/main was on the replaced history: it follows onto the new one
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/remotes/origin/main'), self.n2)
        # the clashing tag is taken from the package, the old one kept beside it; describe sees the new release
        self.assertEqual(self.git(self.kit, 'describe', '--tags'), 'v1.0.2')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/tags/v1.0.1^{commit}'), self.r1)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/arco/replaced-tags/v1.0.1'), self.old_tag)
        self.assertFalse(self.git(self.kit, 'for-each-ref', 'refs/arco-usb'))

    def test_bridge_from_an_older_old_commit(self):
        self.git(self.kit, 'reset', '-q', '--hard', self.o1)
        r = self.install()
        self.assert_bridged(r)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/arco/replaced-history'), self.o1)
        self.assertEqual(read(os.path.join(self.kit, 'b.txt')), 'b\n')

    def test_old_tip_stays_reachable_under_its_own_ref(self):
        self.assert_bridged(self.install())
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/arco/replaced-history'), self.o3)
        self.git(self.kit, 'reflog', 'expire', '--expire=now', '--all')
        self.git(self.kit, 'gc', '-q', '--prune=now')
        self.git(self.kit, 'cat-file', '-e', self.o3 + '^{commit}')
        self.assertEqual(self.git(self.kit, 'rev-list', '--count', 'refs/arco/replaced-history'), '3')

    def test_a_tracked_edit_survives_the_bridge(self):
        write(os.path.join(self.kit, 'a.txt'), 'a1\nowner edit\n')
        r = self.install()
        self.assert_bridged(r)
        self.assertIn('stash', r.stdout)
        self.assertIn('usb-update-', self.git(self.kit, 'stash', 'list'))
        self.git(self.kit, 'stash', 'pop', '-q')
        self.assertEqual(read(os.path.join(self.kit, 'a.txt')), 'a1\nowner edit\n')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.n2)

    def test_an_untracked_file_stays(self):
        write(os.path.join(self.kit, 'mine.cfg'), 'owner file\n')
        write(os.path.join(self.kit, 'new.txt'), 'owner file under a name the package brings\n')
        r = self.install()
        self.assert_bridged(r)
        self.assertEqual(read(os.path.join(self.kit, 'mine.cfg')), 'owner file\n')
        aside = [n for n in os.listdir(self.kit) if n.startswith('new.txt.local-')]
        self.assertEqual(len(aside), 1, os.listdir(self.kit))
        self.assertEqual(read(os.path.join(self.kit, aside[0])), 'owner file under a name the package brings\n')
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')

    def test_head_not_on_the_list_is_refused(self):
        write(os.path.join(self.kit, 'a.txt'), 'own commit\n')
        self.git(self.kit, 'commit', '-qam', 'owner commit')
        write(os.path.join(self.kit, 'mine.cfg'), 'x\n')
        before = self.state()
        self.assert_refused(self.install(), before, 'not a released state')

    def test_a_missing_list_is_refused(self):
        self.make_new_history(None)
        before = self.state()
        self.assert_refused(self.install(), before, 'names none it replaces')

    def test_a_broken_list_is_refused(self):
        full = sorted(self.git(self.old, 'rev-list', '--branches', '--tags').split())
        others = [s for s in full if s != self.o3]
        cases = {
            'garbage line': '\n'.join(full) + '\nthis is not a sha\n',
            'shortened sha': '\n'.join(others + [self.o3[:12]]) + '\n',
            'sha with junk': '\n'.join(others + [self.o3 + 'x']) + '\n',
            'upper case': '\n'.join(others + [self.o3.upper()]) + '\n',
            'only comments': '# nothing\n\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.make_new_history(text)
                before = self.state()
                r = self.install()
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.runs_of_after(), [])
                self.assertTrue('malformed' in r.stderr or 'not a released state' in r.stderr, r.stderr)

    def test_crlf_and_comments_in_the_list_are_fine(self):
        text = '# header\r\n\r\n' + '\r\n'.join(sorted(self.git(self.old, 'rev-list', '--all').split())) + '  \r\n'
        self.make_new_history(text)
        self.assert_bridged(self.install())

    def test_a_list_only_in_the_working_tree_does_not_count(self):
        self.make_new_history(None)
        write(os.path.join(self.kit, LIST), self.list_text())
        before = self.state()
        self.assert_refused(self.install(), before, 'names none it replaces')

    def test_another_branch_is_refused(self):
        self.git(self.kit, 'checkout', '-q', '-b', 'beta')
        before = self.state()
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('switch the channel', r.stderr)
        self.assertEqual(self.state(), before)

    def test_the_same_package_again_is_already_installed(self):
        self.assert_bridged(self.install())
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('already installed', r.stdout)
        self.assertNotIn('history was restarted', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.n2)
        self.assertEqual(self.runs_of_after(), ['after', 'after'])

    def test_an_old_history_package_after_the_bridge_is_refused(self):
        self.assert_bridged(self.install())
        old_bundle = os.path.join(self.d, 'old.bundle')
        self.git(self.old, 'bundle', 'create', old_bundle, '--all')
        before = self.state()
        r = self.install(old_bundle)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('names none it replaces', r.stderr)
        self.assertEqual(self.state(), before)

    def test_a_normal_fast_forward_is_unchanged(self):
        self.git(self.kit, 'reset', '-q', '--hard', self.o2)
        self.git(self.kit, 'update-ref', 'refs/remotes/origin/main', self.o2)
        write(os.path.join(self.kit, 'a.txt'), 'a1\nowner edit\n')
        old_bundle = os.path.join(self.d, 'old.bundle')
        self.git(self.old, 'bundle', 'create', old_bundle, '--all')
        r = self.install(old_bundle)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('history was restarted', r.stdout)
        self.assertIn('kit updated', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.o3)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/remotes/origin/main'), self.o3)
        self.assertEqual(self.git(self.kit, 'for-each-ref', 'refs/arco'), '')
        self.assertIn('usb-update-', self.git(self.kit, 'stash', 'list'))

    def failing(self, sub, arg=None):
        write(os.path.join(self.kit, 'a.txt'), 'a1\nowner edit\n')                 # stashed, must come back
        write(os.path.join(self.kit, 'other.txt'), 'owner blocker\n')             # moved aside, must come back
        write(os.path.join(self.kit, 'mine.cfg'), 'owner file\n')
        before = self.state()
        extra = {'FAIL_SUB': sub}
        if arg:
            extra['FAIL_ARG'] = arg
        r = self.install(**extra)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('putting the kit back to ' + self.o3[:7], r.stderr)
        self.assertIn('[unbound-install] ERROR: ', r.stderr)
        self.assertIn('the kit is unchanged at ' + self.o3[:7], r.stderr)
        self.assertEqual(self.state(), before)
        self.assertFalse(os.path.exists(os.path.join(self.kit, 'new.txt')))
        self.assertEqual(self.runs_of_after(), [])

    def test_a_failure_while_switching_the_files_leaves_the_old_state(self):
        self.failing('read-tree')

    def test_a_failure_while_moving_the_branch_leaves_the_old_state(self):
        self.failing('update-ref', 'refs/heads/main')

    def test_a_failure_while_keeping_the_old_tip_leaves_the_old_state(self):
        self.failing('update-ref', 'refs/arco/replaced-history')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class OnlineBridge(Base):
    """selfupdate.sh update against an origin whose branch now carries the restarted history"""

    after_script = read(os.path.join(SCRIPTS, 'selfupdate.sh'))

    def point_origin_at_new(self):
        self.git(self.kit, 'remote', 'set-url', 'origin', self.new)

    def update(self, *args, **extra):
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', 'selfupdate.sh')] + list(args or ['update']),
                              env=self.env(**extra), capture_output=True, text=True)

    def test_bridge_online(self):
        self.point_origin_at_new()
        write(os.path.join(self.kit, 'a.txt'), 'a1\nowner edit\n')
        write(os.path.join(self.kit, 'mine.cfg'), 'owner file\n')
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("The kit's history was restarted; this copy was moved onto the new one", r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.n2)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/arco/replaced-history'), self.o3)
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertEqual(read(os.path.join(self.kit, 'mine.cfg')), 'owner file\n')
        self.assertIn('selfupdate-', self.git(self.kit, 'stash', 'list'))
        self.assertEqual(self.git(self.kit, 'describe', '--tags'), 'v1.0.2')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/arco/replaced-tags/v1.0.1'), self.old_tag)
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('history was restarted', r.stdout)

    def test_check_names_the_restart(self):
        self.point_origin_at_new()
        r = self.update('check')
        self.assertIn('history was restarted on origin', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.o3)

    def test_own_commits_are_refused_online(self):
        write(os.path.join(self.kit, 'a.txt'), 'own commit\n')
        self.git(self.kit, 'commit', '-qam', 'owner commit')
        self.point_origin_at_new()
        self.git(self.kit, 'fetch', '-q', 'origin')         # so the snapshot already holds the fetched refs
        write(os.path.join(self.kit, 'mine.cfg'), 'x\n')
        before = self.state()
        r = self.update()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('not a released state', r.stdout)
        self.assertNotIn('pull --rebase', r.stdout)
        self.assertEqual(self.state(), before)

    def test_a_missing_list_is_refused_online(self):
        self.make_new_history(None)
        self.point_origin_at_new()
        r = self.update()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('names none it replaces', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.o3)
        self.assertEqual(self.git(self.kit, 'for-each-ref', 'refs/arco'), '')

    def test_a_failure_online_leaves_the_old_state(self):
        self.point_origin_at_new()
        self.git(self.kit, 'fetch', '-q', 'origin')         # so the snapshot already holds the fetched refs
        write(os.path.join(self.kit, 'a.txt'), 'a1\nowner edit\n')
        write(os.path.join(self.kit, 'other.txt'), 'owner blocker\n')
        before = self.state()
        r = self.update(FAIL_SUB='update-ref', FAIL_ARG='refs/heads/main')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('History bridge failed', r.stdout)
        self.assertEqual(self.state(), before)
        self.assertFalse(os.path.exists(os.path.join(self.kit, 'new.txt')))

    def test_a_normal_online_fast_forward_is_unchanged(self):
        self.git(self.kit, 'reset', '-q', '--hard', self.o2)
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('history was restarted', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.o3)
        self.assertEqual(self.git(self.kit, 'for-each-ref', 'refs/arco'), '')


if __name__ == '__main__':
    unittest.main()
