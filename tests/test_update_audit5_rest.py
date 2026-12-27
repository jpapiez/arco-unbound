"""Audit 5, the rest of the update chain (2026-12-14).

  U5-2   unbound-install.sh, selfupdate.sh   a fast-forward that stops half-way (disk full, a write error) is put back
                                             onto the state before instead of being called "unchanged"
  U5-3   selfupdate.sh                       only forward: a kit further on than origin is "nothing to update" (check
                                             and update), own commits are refused before the marker, and the clone
                                             repair never takes a forward marker's "new" when it is not a descendant
  U5-4   selfupdate.sh after                 ends with the AddOn.cfg merge's exit code
  U5-5   settings-backup.sh                  no restore at all during a print; web interface and display asked for
  U5-6   _print-guard.sh                     no answer from Moonraker with the klipper service running proves nothing:
                                             the timer does nothing, the restore asks before Klipper is stopped
  U5-7/B3 unbound-install.sh, update-from-usb.sh   refuse during a print (the installer: [printing])
  U5-8   selfupdate.sh, channel.sh           the after-update of the new files runs (the new script, not the old one)
  U5-9   unbound-install.sh, selfupdate.sh   [space] before the fetch; a failed stash is said; a detached HEAD is said
  U5-10  update-from-usb.sh                  older tarball only on request; a failed swap puts the old kit back; the new
                                             kit's after-update runs
  U5-11  selfupdate.sh, _arco-lib.sh         the fetch has a time limit and comes before the update lock
  U5-12  settings-backup.sh                  the save records the kit version; a save from a newer kit is asked for

Real bash and git against throwaway repositories: they need a POSIX system
(WSL: python3 -m unittest test_update_audit5_rest, from tests/)."""
import os
import re
import shutil
import subprocess
import time
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
INSTALL = os.path.join(SCRIPTS, 'unbound-install.sh')
SELFUPDATE = os.path.join(SCRIPTS, 'selfupdate.sh')
GUARD = os.path.join(SCRIPTS, '_print-guard.sh')
CHANNEL = os.path.join(SCRIPTS, 'channel.sh')
USBTAR = os.path.join(SCRIPTS, 'update-from-usb.sh')
BACKUP = os.path.join(SCRIPTS, 'settings-backup.sh')
LIB = os.path.join(SCRIPTS, '_arco-lib.sh')
ADDON_MERGE = os.path.join(SCRIPTS, 'addon_merge.py')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('git'))
MARK = '.git/arco-update-in-progress'
BLOCK_RE = r'(?ms)^# >>> clone-repair >>>.*?^# <<< clone-repair <<<\n'
GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
PRINTING = '{"result":{"status":{"print_stats":{"state":"printing"}}}}'


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


def read(path):
    with open(path, encoding='utf-8', newline='') as fh:
        return fh.read()


def fake(d, name, body):
    write(os.path.join(d, name), '#!/bin/bash\n' + body + '\n', 0o755)


def code(text):
    return '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith('#'))


# ---- the text: what holds without running anything ----------------------------------------------------------------
class Texts(unittest.TestCase):
    def test_the_installer_names_its_new_keywords(self):
        t = read(INSTALL)
        for kw in ('[space]', '[printing]'):
            self.assertIn('#   %s' % kw, t)
            self.assertIn('die "%s"' % kw, t)

    def test_the_fast_forward_way_back_is_in_the_shared_block_of_both(self):
        for path in (INSTALL, SELFUPDATE):
            block = re.search(BLOCK_RE, read(path)).group(0)
            for fn in ('cr_ff_free(){', 'cr_ff_untouched(){', 'cr_ff_undo(){'):
                self.assertIn(fn, block, path)

    def test_the_repair_checks_the_ancestry_of_a_forward_marker(self):
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        self.assertRegex(block, r'_cr_pgit merge-base --is-ancestor "\$old" "\$new"')

    def test_update_runs_the_new_after_update(self):
        t = code(read(SELFUPDATE))
        # update(), bridge_update() and rerun_pending_after() (a repeated after-update, 2026-12-14)
        self.assertEqual(t.count('bash "$KIT/scripts/selfupdate.sh" after'), 3)

    def test_the_menu_says_it_is_checking(self):
        t = read(LIB)
        f = t[t.index('startup_update_check(){'):]
        self.assertLess(f.index('checking for a kit update'), f.index('selfupdate.sh" check'))

    def test_check_and_update_fetch_with_a_time_limit(self):
        t = code(read(SELFUPDATE))
        self.assertIn('timeout ${ARCO_CHECK_TIMEOUT:-30}', t)
        self.assertGreaterEqual(t.count('timeout ${ARCO_FETCH_TIMEOUT:-300}'), 2)


# ---- shared setup: an origin with c1 and c2, the kit a clone at c1 -------------------------------------------------
class Repo(unittest.TestCase):
    """origin c1 (1.0.0) -> c2 (2.0.0: a_first.txt and z_last.txt changed, m_big.bin grows to 300 kB, n_added.txt new)"""

    kit_selfupdate = '#!/bin/bash\nexit 0\n'          # the kit's scripts/selfupdate.sh at c1
    new_selfupdate = None                             # and at c2 (None: unchanged)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.log = os.path.join(self.d, 'calls')
        write(self.log, '')
        self.real_git = shutil.which('git')
        # a git that, asked to, writes no file past 64 kB during the merge (a full disk while the files are switched),
        # fails one subcommand on purpose, and logs fetches; everything else goes to the real git
        fake(self.bin, 'git',
             'sub=""\n'
             'for a in "$@"; do case "$a" in -*|*=*) ;; *) sub="$a"; break;; esac; done\n'
             'for a in "$@"; do [ "$a" = fetch ] && echo "git fetch" >> "$CALLS"; done\n'
             'if [ "$sub" = merge ] && [ -n "${LIMIT_MERGE:-}" ]; then trap "" XFSZ; ulimit -f 64; fi\n'
             'if [ -n "${FAIL_SUB:-}" ] && [ "$sub" = "$FAIL_SUB" ]; then echo "forced failure" >&2; exit 1; fi\n'
             'exec "%s" "$@"' % self.real_git)
        fake(self.bin, 'curl', 'exit 7')               # no Moonraker
        fake(self.bin, 'systemctl', 'echo inactive; exit 3')       # ... and no klipper service either
        self.origin = os.path.join(self.d, 'origin')
        os.makedirs(self.origin)
        self.git(self.origin, 'init', '-q', '-b', 'main')
        write(os.path.join(self.origin, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.origin, 'a_first.txt'), 'old a\n')
        write(os.path.join(self.origin, 'm_big.bin'), 'old big\n')
        write(os.path.join(self.origin, 'z_last.txt'), 'old z\n')
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), self.kit_selfupdate, 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'c1')
        self.c1 = self.git(self.origin, 'rev-parse', 'HEAD')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run([self.real_git, 'clone', '-q', self.origin, self.kit], env=self.env(), check=True)
        write(os.path.join(self.origin, 'VERSION'), '2.0.0\n')
        write(os.path.join(self.origin, 'a_first.txt'), 'new a\n')
        write(os.path.join(self.origin, 'm_big.bin'), 'x' * 300000)
        write(os.path.join(self.origin, 'z_last.txt'), 'new z\n')
        write(os.path.join(self.origin, 'n_added.txt'), 'brand new\n')
        if self.new_selfupdate is not None:
            write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), self.new_selfupdate, 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'c2')
        self.c2 = self.git(self.origin, 'rev-parse', 'HEAD')
        self.bundle = os.path.join(self.d, 'kit.bundle')
        self.git(self.origin, 'bundle', 'create', self.bundle, '--all')

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e.pop('INVOCATION_ID', None)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(CALLS=self.log, HOME=self.d, ARCO_LOCK_WAIT='1')
        e.update(extra)
        return e

    def git(self, cwd, *args):
        return subprocess.run([self.real_git, '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()

    def kpath(self, *parts):
        return os.path.join(self.kit, *parts)

    def head(self):
        return self.git(self.kit, 'rev-parse', 'HEAD')

    def install(self, **extra):
        return subprocess.run(['bash', INSTALL, self.bundle], env=self.env(ARCO_KIT=self.kit, **extra),
                              capture_output=True, text=True, timeout=300)

    def selfupdate(self, *args, **extra):
        return subprocess.run(['bash', self.kpath('scripts', 'selfupdate.sh')] + list(args or ['update']),
                              env=self.env(**extra), capture_output=True, text=True, timeout=300)

    def assert_on_c1_clean(self):
        self.assertEqual(self.head(), self.c1)
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=all'), '')
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertEqual(read(self.kpath('m_big.bin')), 'old big\n')
        self.assertFalse(os.path.exists(self.kpath('n_added.txt')))
        self.assertFalse(os.path.exists(self.kpath(MARK)))


class RealSelfupdate(Repo):
    kit_selfupdate = read(SELFUPDATE)


# ---- U5-2: a fast-forward that stops half-way ----------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class HalfWayUsb(Repo):
    def test_the_half_written_files_are_put_back(self):
        r = self.install(FAIL_SUB='merge')                   # refused before writing: unchanged, as before
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('fast-forward failed; the kit is unchanged', r.stderr)
        self.assert_on_c1_clean()
        r = self.install(LIMIT_MERGE='1')                    # stopped half-way: put back
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ERROR: [retry] ', r.stderr)
        self.assertIn('put back unchanged', r.stderr)
        self.assert_on_c1_clean()

    def test_the_owner_edit_comes_back_after_the_put_back(self):
        write(self.kpath('z_last.txt'), 'owner edit\n')
        r = self.install(LIMIT_MERGE='1')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.kpath('z_last.txt')), 'owner edit\n')
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')
        self.assertEqual(self.head(), self.c1)
        self.assertFalse(os.path.exists(self.kpath('n_added.txt')))

    def test_a_put_back_that_fails_keeps_the_marker_for_the_repair(self):
        r = self.install(LIMIT_MERGE='1', FAIL_SUB='reset')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ERROR: [half] ', r.stderr)
        self.assertTrue(os.path.exists(self.kpath(MARK)))
        r = self.install()                                   # the next run repairs, then installs
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), self.c2)
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class HalfWayOnline(RealSelfupdate):
    def test_the_half_written_files_are_put_back(self):
        r = self.selfupdate(LIMIT_MERGE='1')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('stopped half-way', r.stdout)
        self.assertNotIn('history diverged', r.stdout)
        self.assert_on_c1_clean()


# ---- U5-3: only forward -------------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class Ahead(RealSelfupdate):
    """the kit is further on than origin, as after a USB package of a state not yet on GitHub"""

    def setUp(self):
        super().setUp()
        self.git(self.origin, 'reset', '-q', '--hard', self.c1)         # origin back at c1 ...
        self.git(self.kit, 'fetch', '-q', self.bundle, '+refs/heads/main:refs/arco-test/main')
        self.git(self.kit, 'reset', '-q', '--hard', self.c2)            # ... the kit at c2

    def test_check_offers_nothing(self):
        r = self.selfupdate('check')
        self.assertNotIn('Update available', r.stdout)
        self.assertIn('further on than origin', r.stdout)

    def test_update_changes_nothing(self):
        write(self.kpath('a_first.txt'), 'owner edit\n')
        r = self.selfupdate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('further on than origin', r.stdout)
        self.assertNotIn('Updated to', r.stdout)
        self.assertEqual(self.head(), self.c2)
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')
        self.assertEqual(read(self.kpath('a_first.txt')), 'owner edit\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_the_repair_never_takes_a_backward_forward_marker(self):
        """a marker as update() wrote it before 2026-12-14: old = HEAD (newer), new = origin (older)"""
        self.git(self.kit, 'fetch', '-q', 'origin')
        write(self.kpath(MARK), 'old=%s\nnew=%s\nbranch=main\nkind=forward\ntime=2026-12-14T00:00:00Z\n'
              % (self.c2, self.c1))
        write(self.kpath('.git', 'index.lock'), '')
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        script = ('set -uo pipefail\ncd "$1" || exit 9\n_cr_say(){ echo "$*"; }\n' + block
                  + 'cr_repair; rc=$?\n[ -n "$CR_WHY" ] && echo "WHY: $CR_WHY"\nexit $rc\n')
        r = subprocess.run(['bash', '-c', script, 'r', self.kit], env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), self.c2)
        self.assertEqual(read(self.kpath('VERSION')), '2.0.0\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class OwnCommits(RealSelfupdate):
    def test_own_commits_are_refused_without_a_marker_or_a_stash(self):
        write(self.kpath('mine.txt'), 'own\n')
        self.git(self.kit, 'add', 'mine.txt')
        self.git(self.kit, 'commit', '-qm', 'own work')
        own = self.head()
        write(self.kpath('a_first.txt'), 'owner edit\n')
        r = self.selfupdate(FAIL_SUB='stash')                # a stash attempt would show as a failure
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('own commits?', r.stdout)
        self.assertNotIn('forced failure', r.stderr)
        self.assertEqual(self.head(), own)
        self.assertEqual(read(self.kpath('a_first.txt')), 'owner edit\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))


# ---- U5-4: the after-update ends with the merge's code ----------------------------------------------------------
@unittest.skipUnless(POSIX and bool(shutil.which('python3')), 'needs bash and python3 on a POSIX system')
class AfterExitCode(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        fake(self.bin, 'curl', 'exit 7')
        self.kit = os.path.join(self.d, 'arco-unbound')
        for src in (SELFUPDATE, ADDON_MERGE):
            write(os.path.join(self.kit, 'scripts', os.path.basename(src)), read(src), 0o755)
        write(os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg'), '[gcode_macro X]\ngcode:\n')

    def after(self, git=True):
        if git:
            subprocess.run(['git', 'init', '-q', self.kit], env=dict(os.environ, **GIT_ENV), check=True)
        e = dict(os.environ, **GIT_ENV)
        e.update(HOME=self.d, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', 'selfupdate.sh'), 'after'], env=e,
                              capture_output=True, text=True, timeout=120)

    def test_a_merge_that_refuses_fails_the_after_update(self):
        write(os.path.join(self.kit, 'config', 'templates', 'AddOn.cfg.template'), '# no feature blocks\n')
        r = self.after()
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('refusing to guess', r.stdout)
        self.assertIn('AddOn.cfg merge failed', r.stdout)
        self.assertIn('systemctl --user restart arcoscreen', r.stdout)      # the rest still ran
        # a merge that works ends with 0
        write(os.path.join(self.kit, 'config', 'templates', 'AddOn.cfg.template'),
              '#@FEAT audit_a | a block\n[gcode_macro AUDIT_A]\ngcode:\n#@ENDFEAT\n')
        r = self.after(git=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('merge failed', r.stdout)

    def test_a_flat_copy_runs_the_after_update(self):
        """update-from-usb.sh runs it on the flat copy it swapped in; it used to end with "nothing to pull from" """
        write(os.path.join(self.kit, 'config', 'templates', 'AddOn.cfg.template'),
              '#@FEAT audit_a | a block\n[gcode_macro AUDIT_A]\ngcode:\n#@ENDFEAT\n')
        r = self.after(git=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Config features:', r.stdout)
        self.assertNotIn('flat copy', r.stdout)


# ---- U5-6: the strict print question -------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class StrictGuard(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        fake(self.bin, 'systemctl', '[ "$1 $2" = "is-active klipper" ] && { echo "${KLIPPER:-inactive}"; '
                                    '[ "${KLIPPER:-}" = active ] && exit 0; exit 3; }; exit 0')

    def guard(self, curl, klipper):
        fake(self.bin, 'curl', curl)
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), KLIPPER=klipper)
        return subprocess.run(['bash', '-c', '. "$1"; arco_refuse_if_printing_strict "it does a thing"; echo "rc=$?"',
                               'g', GUARD], env=e, capture_output=True, text=True)

    def test_no_answer_with_klipper_running_cannot_be_told(self):
        r = self.guard('exit 7', 'active')
        self.assertIn('rc=2', r.stdout)
        self.assertIn('cannot be told', r.stdout)

    def test_no_answer_with_klipper_down_is_no_print(self):
        self.assertIn('rc=0', self.guard('exit 7', 'inactive').stdout)

    def test_an_answer_without_a_state_is_no_print(self):
        """Moonraker answers, Klipper not ready (error, starting): no print can run"""
        r = self.guard('echo \'{"error":{"code":503,"message":"Klippy Host not connected"}}\'', 'active')
        self.assertIn('rc=0', r.stdout)

    def test_printing_is_refused(self):
        r = self.guard("echo '%s'" % PRINTING, 'active')
        self.assertIn('rc=1', r.stdout)
        self.assertIn('This printer is printing right now', r.stdout)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class TimerWithoutAnswer(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.log = os.path.join(self.d, 'log')
        write(self.log, '')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'systemctl', '[ "$1 $2" = "is-active klipper" ] && { echo active; exit 0; }; exit 0')
        for name in ('git', 'flock'):
            fake(self.bin, name, 'echo "%s $*" >> "$LOG"; exit 1' % name)
        self.kit = os.path.join(self.d, 'arco-unbound')
        os.makedirs(os.path.join(self.kit, '.git'))
        for src in (SELFUPDATE, GUARD):
            write(os.path.join(self.kit, 'scripts', os.path.basename(src)), read(src), 0o755)

    def run_update(self, **extra):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), LOG=self.log, HOME=self.d)
        e.pop('INVOCATION_ID', None)
        e.update(extra)
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', 'selfupdate.sh'), 'update'], env=e,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)

    def test_the_timer_does_nothing_today(self):
        r = self.run_update(INVOCATION_ID='abc')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('cannot be told', r.stdout)
        self.assertEqual(read(self.log), '')                    # no lock, no git

    def test_without_a_terminal_it_is_refused(self):
        r = self.run_update()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(read(self.log), '')


# ---- U5-5, U5-6, U5-12: the settings restore -----------------------------------------------------------------------
@unittest.skipUnless(POSIX and bool(shutil.which('python3')), 'needs bash and python3 on a POSIX system')
class Restore(unittest.TestCase):
    SYSTEMCTL = r'''
echo "$*" >> "$CALLS"
[ "$1" = --user ] && shift
cmd="$1"; unit="$2"
case "$cmd" in
  stop) echo inactive > "$UNITS/$unit"; exit 0;;
  start) echo active > "$UNITS/$unit"; exit 0;;
  is-active)
    st="$(cat "$UNITS/$unit" 2>/dev/null || echo inactive)"; echo "$st"
    [ "$st" = active ] && exit 0; exit 3;;
esac
exit 0'''

    def setUp(self):
        import json
        import sqlite3
        self.json = json
        self.sqlite3 = sqlite3
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.home = os.path.join(self.d, 'home')
        self.calls = os.path.join(self.d, 'calls')
        self.units = os.path.join(self.d, 'units')
        os.makedirs(self.units)
        write(os.path.join(self.units, 'moonraker'), 'active\n')
        write(os.path.join(self.units, 'arcoscreen'), 'active\n')
        self.printer_cfg = os.path.join(self.home, 'printer_data', 'config', 'printer.cfg')
        write(self.printer_cfg, '[printer]\n# saved\n')
        self.db = os.path.join(self.home, 'printer_data', 'database', 'moonraker-sql.db')
        self.db_put('saved')
        self.panel = os.path.join(self.home, '.config', 'arcoscreen', 'ownpanel.json')
        write(self.panel, json.dumps({'lang': 'de'}))
        fake(self.bin, 'sudo', 'exec "$@"')
        fake(self.bin, 'systemctl', self.SYSTEMCTL)
        fake(self.bin, 'curl', 'exit 7')
        self.sqlite3 = sqlite3
        self.assertEqual(self.sb('backup').returncode, 0)
        # what is live now differs from the save
        write(self.printer_cfg, '[printer]\n# live\n')
        self.db_put('live')
        write(self.panel, json.dumps({'lang': 'en'}))

    def db_put(self, value):
        os.makedirs(os.path.dirname(self.db), exist_ok=True)
        c = self.sqlite3.connect(self.db)
        c.execute('CREATE TABLE IF NOT EXISTS kv (v TEXT)')
        c.execute('DELETE FROM kv')
        c.execute('INSERT INTO kv VALUES (?)', (value,))
        c.commit()
        c.close()

    def db_get(self):
        c = self.sqlite3.connect(self.db)
        try:
            return c.execute('SELECT v FROM kv').fetchone()[0]
        finally:
            c.close()

    def sb(self, *args, stdin='', **env):
        e = dict(os.environ, **GIT_ENV)
        e.update(PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), HOME=self.home, CALLS=self.calls,
                 UNITS=self.units)
        e.update(env)
        return subprocess.run(['bash', BACKUP] + list(args), env=e, input=stdin, capture_output=True, text=True,
                              timeout=120)

    def log(self):
        return read(self.calls) if os.path.exists(self.calls) else ''

    def lang(self):
        return self.json.loads(read(self.panel))['lang']

    # U5-5
    def test_nothing_at_all_during_a_print(self):
        fake(self.bin, 'curl', "echo '%s'" % PRINTING)
        write(self.calls, '')
        r = self.sb('restore-settings', stdin='y\ny\ny\ny\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('This printer is printing right now', r.stdout)
        self.assertNotIn('stop', self.log())
        self.assertEqual(self.db_get(), 'live')
        self.assertEqual(self.lang(), 'en')
        self.assertIn('# live', read(self.printer_cfg))

    def test_no_to_each_part_keeps_each_part(self):
        write(self.calls, '')
        r = self.sb('restore-settings', stdin='n\nn\nn\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('web-interface settings left as they are', r.stdout)
        self.assertIn('display settings left as they are', r.stdout)
        self.assertEqual(self.db_get(), 'live')
        self.assertEqual(self.lang(), 'en')
        self.assertNotIn('stop', self.log())
        # and yes to each puts each back
        r = self.sb('restore-settings', stdin='y\ny\ny\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('# saved', read(self.printer_cfg))
        self.assertEqual(self.db_get(), 'saved')
        self.assertEqual(self.lang(), 'de')

    # U5-6
    def test_no_answer_with_klipper_running_is_asked_before_anything_stops(self):
        write(os.path.join(self.units, 'klipper'), 'active\n')
        write(self.calls, '')
        r = self.sb('restore-settings', stdin='n\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('cannot be told', r.stdout)
        self.assertNotIn('stop', self.log())
        self.assertIn('# live', read(self.printer_cfg))
        # confirmed once (go on; configuration yes; the rest no), the Klipper stop follows without a second question
        r = self.sb('restore-settings', stdin='y\ny\nn\nn\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.log().splitlines()
        self.assertLess(calls.index('stop klipper'), calls.index('start klipper'))
        self.assertIn('# saved', read(self.printer_cfg))

    # U5-12
    def kit_version(self):
        with open(os.path.join(ROOT, 'VERSION'), encoding='utf-8') as fh:
            return fh.readline().strip()

    def test_the_save_records_the_kit_version(self):
        rec = read(os.path.join(self.home, 'arco-settings-backup', 'KIT-VERSION'))
        self.assertIn('version=%s\n' % self.kit_version(), rec)
        self.assertRegex(rec, r'commit=[0-9a-f]*\n')

    def test_a_save_from_a_newer_kit_is_asked_for(self):
        write(os.path.join(self.home, 'arco-settings-backup', 'KIT-VERSION'), 'version=99.0.0\ncommit=\n')
        r = self.sb('restore-settings', stdin='n\nn\nn\n')
        self.assertIn('NEWER kit (99.0.0)', r.stdout)
        self.assertIn('# live', read(self.printer_cfg))
        r = self.sb('restore-settings', stdin='y\ny\nn\nn\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('# saved', read(self.printer_cfg))
        # a record older than FORMAT (an older kit saved again since) is not believed: no question
        write(self.printer_cfg, '[printer]\n# live\n')
        rec = os.path.join(self.home, 'arco-settings-backup', 'KIT-VERSION')
        st = os.stat(os.path.join(self.home, 'arco-settings-backup', 'FORMAT'))
        os.utime(rec, (st.st_atime - 100, st.st_mtime - 100))
        r = self.sb('restore-settings', stdin='y\nn\nn\n')
        self.assertNotIn('NEWER kit', r.stdout)
        self.assertIn('# saved', read(self.printer_cfg))


# ---- U5-7 / B3: no update from the stick during a print ------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class InstallerPrintGuard(Repo):
    def test_refused_while_printing(self):
        fake(self.bin, 'curl', "echo '%s'" % PRINTING)
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ERROR: [printing] ', r.stderr)
        self.assertEqual(self.head(), self.c1)
        self.assertFalse(os.path.exists(self.kpath(MARK)))
        # the display may say that it asked already
        r = self.install(ARCO_PRINT_CHECKED='1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), self.c2)

    # U5-9 (a)
    def test_too_little_space_is_said_before_the_fetch(self):
        fake(self.bin, 'df', 'echo "Filesystem 1024-blocks Used Available Capacity Mounted"; '
                             'echo "/dev/x 7000000 6990000 1000 99% /"')
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ERROR: [space] ', r.stderr)
        self.assertNotIn('[damaged]', r.stderr)
        self.assertEqual(self.head(), self.c1)
        self.assertNotIn('git fetch', read(self.log))


@unittest.skipUnless(POSIX and bool(shutil.which('tar')), 'needs bash and tar on a POSIX system')
class TarballUpdate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'systemctl', 'echo inactive; exit 3')
        self.kit = os.path.join(self.d, 'arco-unbound')
        self.flat(self.kit, '1.0.2', 'old')
        write(os.path.join(self.kit, 'scripts', 'update-from-usb.sh'), read(USBTAR), 0o755)
        write(os.path.join(self.kit, 'scripts', '_print-guard.sh'), read(GUARD), 0o755)

    def flat(self, where, version, mark, after=None):
        for f in ('scripts/unbound_setup.sh', 'scripts/_arco-lib.sh', 'config/templates/AddOn.cfg.template'):
            write(os.path.join(where, f), mark + '\n')
        write(os.path.join(where, 'VERSION'), version + '\n')
        if after is not None:
            write(os.path.join(where, 'scripts', 'selfupdate.sh'), after, 0o755)

    def tarball(self, version, after=None):
        src = os.path.join(self.d, 'src-' + version)
        self.flat(src, version, 'new', after)
        tar = os.path.join(self.d, 'kit-%s.tar' % version)
        subprocess.run(['tar', '-cf', tar, '-C', src, '.'], check=True)
        return tar

    def run_it(self, tar):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), HOME=self.d)
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', 'update-from-usb.sh'), tar], env=e,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)

    def asides(self):
        return [n for n in os.listdir(self.d) if '.replaced-' in n or '.incoming-' in n]

    # B3 / U5-7
    def test_refused_while_printing(self):
        fake(self.bin, 'curl', "echo '%s'" % PRINTING)
        r = self.run_it(self.tarball('1.0.3'))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('This printer is printing right now', r.stdout)
        self.assertEqual(read(os.path.join(self.kit, 'scripts', '_arco-lib.sh')), 'old\n')
        self.assertEqual(self.asides(), [])

    # U5-10 (a)
    def test_an_older_tarball_is_not_put_in_without_a_question(self):
        r = self.run_it(self.tarball('1.0.1'))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('OLDER than the installed kit', r.stdout)
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.2\n')
        self.assertEqual(self.asides(), [])

    # U5-10 (b)
    def test_a_failed_second_rename_puts_the_old_kit_back(self):
        fake(self.bin, 'mv', 'case "$1" in *.incoming-*) exit 1;; esac\nexec /bin/mv "$@"')
        r = self.run_it(self.tarball('1.0.3'))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('the installed kit is back where it was', r.stdout)
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.2\n')
        self.assertFalse([n for n in os.listdir(self.d) if '.replaced-' in n])

    # U5-10 (c)
    def test_the_new_kit_s_after_update_runs(self):
        # the new kit's selfupdate.sh runs `after` on a flat copy (its `after) ;;` case): only then is it run (2026-12-14)
        r = self.run_it(self.tarball('1.0.3', after='#!/bin/bash\ncase "$1" in\n  after) ;;\nesac\n'
                                                    '[ "$1" = after ] && echo "NEW AFTER-UPDATE"\n'))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('NEW AFTER-UPDATE', r.stdout)
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.3\n')


# ---- U5-8: the new after-update ----------------------------------------------------------------------------------
NEW_AFTER = '#!/bin/bash\n[ "${1:-}" = after ] && echo "NEW AFTER-UPDATE RAN"\nexit 0\n'


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class NewAfterOnline(RealSelfupdate):
    new_selfupdate = NEW_AFTER

    def test_the_pulled_version_s_after_update_runs(self):
        r = self.selfupdate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Updated to main', r.stdout)
        self.assertIn('NEW AFTER-UPDATE RAN', r.stdout)
        self.assertEqual(self.head(), self.c2)


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class ChannelAfter(Repo):
    def setUp(self):
        super().setUp()
        # main carries the real channel.sh and print guard; beta adds its own after-update on top
        self.git(self.origin, 'reset', '-q', '--hard', self.c1)
        write(os.path.join(self.origin, 'scripts', 'channel.sh'), read(CHANNEL), 0o755)
        write(os.path.join(self.origin, 'scripts', '_print-guard.sh'), read(GUARD), 0o755)
        # the switch itself runs in selfupdate.sh (under the update lock, 2026-12-14): main carries the real one
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), read(SELFUPDATE), 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'channel')
        self.git(self.origin, 'checkout', '-q', '-b', 'beta')
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), NEW_AFTER.replace('NEW', 'BETA'), 0o755)
        self.git(self.origin, 'commit', '-qam', 'beta')
        self.git(self.origin, 'checkout', '-q', 'main')
        self.git(self.kit, 'pull', '-q', 'origin', 'main')

    def test_the_switch_runs_the_new_channel_s_after_update(self):
        r = subprocess.run(['bash', self.kpath('scripts', 'channel.sh'), 'beta'], env=self.env(),
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(self.git(self.kit, 'symbolic-ref', '--short', 'HEAD'), 'beta', r.stdout + r.stderr)
        self.assertIn('BETA AFTER-UPDATE RAN', r.stdout)


# ---- channel switch under the update lock and with the marker (2026-12-14, rest of audit 3) -----------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class ChannelLockAndMarker(Repo):
    """main: c1 + the real channel.sh, print guard and selfupdate.sh; beta: one more commit (a_first.txt, b_only.txt)"""

    def setUp(self):
        super().setUp()
        self.git(self.origin, 'reset', '-q', '--hard', self.c1)
        for name, src in (('channel.sh', CHANNEL), ('_print-guard.sh', GUARD), ('selfupdate.sh', SELFUPDATE)):
            write(os.path.join(self.origin, 'scripts', name), read(src), 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'channel')
        self.main = self.git(self.origin, 'rev-parse', 'HEAD')
        self.git(self.origin, 'checkout', '-q', '-b', 'beta')
        write(os.path.join(self.origin, 'a_first.txt'), 'beta a\n')
        write(os.path.join(self.origin, 'b_only.txt'), 'only on beta\n')
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'beta')
        self.beta = self.git(self.origin, 'rev-parse', 'HEAD')
        self.git(self.origin, 'checkout', '-q', 'main')
        self.git(self.kit, 'fetch', '-q', 'origin')
        self.git(self.kit, 'reset', '-q', '--hard', 'origin/main')

    def channel(self, *args, **extra):
        return subprocess.run(['bash', self.kpath('scripts', 'channel.sh')] + list(args), env=self.env(**extra),
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)

    def repair(self):
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        script = ('set -uo pipefail\ncd "$1" || exit 9\n_cr_say(){ echo "$*"; }\n' + block
                  + 'cr_repair; rc=$?\n[ -n "$CR_WHY" ] && echo "WHY: $CR_WHY"\nexit $rc\n')
        return subprocess.run(['bash', '-c', script, 'r', self.kit], env=self.env(), capture_output=True, text=True)

    def branch(self):
        return self.git(self.kit, 'symbolic-ref', '--short', 'HEAD')

    def test_a_switch_waits_for_a_running_update(self):
        mutex = self.kpath('.git', 'arco-update.mutex')
        holder = subprocess.Popen(['flock', mutex, 'sleep', '20'])
        self.addCleanup(holder.kill)
        for _ in range(50):
            if os.path.exists(mutex):
                break
            time.sleep(0.1)
        r = self.channel('beta')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Another update of the kit is running', r.stdout)
        self.assertEqual(self.branch(), 'main')
        self.assertEqual(self.head(), self.main)
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_a_switch_moves_branch_and_files_and_leaves_no_marker(self):
        r = self.channel('beta')
        self.assertEqual(self.branch(), 'beta', r.stdout + r.stderr)
        self.assertEqual(self.head(), self.beta)
        self.assertEqual(read(self.kpath('b_only.txt')), 'only on beta\n')
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertEqual(self.git(self.kit, 'rev-parse', '--abbrev-ref', 'beta@{upstream}'), 'origin/beta')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_an_untracked_file_in_the_way_stops_it_before_anything_changes(self):
        write(self.kpath('b_only.txt'), 'the owner\'s own file\n')
        r = self.channel('beta')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('nothing was changed', r.stdout)
        self.assertEqual(self.branch(), 'main')
        self.assertEqual(self.head(), self.main)
        self.assertEqual(read(self.kpath('b_only.txt')), 'the owner\'s own file\n')
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertEqual(self.git(self.kit, 'branch', '--list', 'beta'), '')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def mark(self, branch, frm):
        write(self.kpath(MARK), 'old=%s\nnew=%s\nbranch=%s\nkind=channel\nfrom=%s\ntime=2026-12-14T00:00:00Z\n'
              % (self.main, self.beta, branch, frm))

    def test_cut_before_head_moved_changes_nothing(self):
        self.git(self.kit, 'fetch', '-q', 'origin')
        self.mark('beta', 'main')
        self.git(self.kit, 'update-ref', 'refs/heads/beta', self.beta)    # the new branch's ref was already set
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('before it changed any file', r.stdout)
        self.assertEqual(self.branch(), 'main')
        self.assertEqual(self.head(), self.main)
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_cut_after_head_moved_finishes_the_switch(self):
        self.git(self.kit, 'fetch', '-q', 'origin')
        self.mark('beta', 'main')
        self.git(self.kit, 'update-ref', 'refs/heads/beta', self.beta)
        self.git(self.kit, 'symbolic-ref', 'HEAD', 'refs/heads/beta')
        write(self.kpath('a_first.txt'), 'beta a\n')                      # half of the files switched
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.branch(), 'beta')
        self.assertEqual(self.head(), self.beta)
        self.assertEqual(read(self.kpath('b_only.txt')), 'only on beta\n')
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertFalse(os.path.exists(self.kpath(MARK)))
        # the branch left behind is untouched: main is not moved onto beta's state
        self.assertEqual(self.git(self.kit, 'rev-parse', 'refs/heads/main'), self.main)

    def test_the_block_names_the_branch_left(self):
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        self.assertIn('from=%s', block)
        self.assertEqual(block, re.search(BLOCK_RE, read(INSTALL)).group(0))


# ---- U5-9 (b), (c): the reasons said -------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class Reasons(RealSelfupdate):
    def test_a_failed_stash_is_said_and_changes_nothing(self):
        write(self.kpath('a_first.txt'), 'owner edit\n')
        r = self.selfupdate(FAIL_SUB='stash')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Could not stash the local changes', r.stdout)
        self.assertNotIn('diverged', r.stdout)
        self.assertEqual(self.head(), self.c1)
        self.assertEqual(read(self.kpath('a_first.txt')), 'owner edit\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_a_detached_head_is_said(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        r = self.selfupdate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('detached HEAD', r.stdout)
        self.assertNotIn('is the disk full', r.stdout)
        self.assertFalse(os.path.exists(self.kpath(MARK)))
        r = self.selfupdate('check')
        self.assertIn('detached HEAD', r.stdout)


# ---- U5-11: the fetch, its time limit and the lock ----------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class FetchFirst(RealSelfupdate):
    def setUp(self):
        super().setUp()
        fake(self.bin, 'flock', 'echo flock >> "$CALLS"; exit 0')
        fake(self.bin, 'timeout', 'echo "timeout $1" >> "$CALLS"; shift; exec "$@"')

    def test_update_fetches_before_the_lock_with_a_time_limit(self):
        r = self.selfupdate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = read(self.log).splitlines()
        self.assertIn('timeout 300', calls)
        self.assertLess(calls.index('git fetch'), calls.index('flock'))
        self.assertEqual(calls.count('git fetch'), 1)            # not a second time under the lock

    def test_check_has_a_time_limit(self):
        self.selfupdate('check')
        self.assertIn('timeout 30', read(self.log).splitlines())


if __name__ == '__main__':
    unittest.main()
