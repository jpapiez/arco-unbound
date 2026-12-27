"""Fix round for the diff reviews, update chain (2026-12-14 night).

  12-1  selfupdate.sh switch_branch   read-tree stopping half-way: the files are put back onto the state before (or the
                                      marker stays for the repair); "nothing was changed" only when that is true
  12-2  selfupdate.sh switch_branch   a detached HEAD is switched and so put onto a branch again (as checkout -B did);
                                      the repair knows a channel marker from a detached HEAD
  12-3  selfupdate.sh                 the daily timer waits for Moonraker early in boot; its unit waits for the network
                                      and Moonraker
  12-4  clone-repair block            a channel marker with HEAD where the switch started no longer skips the lock files
                                      and the broken refs
  12-5  update-from-usb.sh            the new kit's after-update only when its selfupdate.sh can run it on a flat copy
  12-6  selfupdate.sh                 an update run on an up-to-date kit repeats an after-update that did not finish
  11-3  _arco-lib.sh                  startup_update_check reloads the menu only when the kit moved
  11-4  display-flash.sh, _arco-lib.sh  a refusal before anything was sent has its own exit code (5), and the way back
                                      to Buster does not record it as a failed display upload
WSL: python3 -B -m unittest test_review_fixes_update"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import test_update_audit5_rest as base
import test_revert_to_buster as trb

read, write, fake = base.read, base.write, base.fake
SELFUPDATE, CHANNEL, GUARD, USBTAR, LIB = base.SELFUPDATE, base.CHANNEL, base.GUARD, base.USBTAR, base.LIB
INSTALL = base.INSTALL
MARK, BLOCK_RE, POSIX = base.MARK, base.BLOCK_RE, base.POSIX
DISPLAY_FLASH = os.path.join(base.SCRIPTS, 'display-flash.sh')

# the Repo stand-in git, plus a read-tree that writes no file past 64 kB when asked (a full disk during the switch)
GIT_WRAPPER = ('sub=""\n'
               'for a in "$@"; do case "$a" in -*|*=*) ;; *) sub="$a"; break;; esac; done\n'
               'for a in "$@"; do [ "$a" = fetch ] && echo "git fetch" >> "$CALLS"; done\n'
               'if [ "$sub" = read-tree ] && [ -n "${LIMIT_READTREE:-}" ]; then trap "" XFSZ; ulimit -f 64; fi\n'
               'if [ -n "${FAIL_SUB:-}" ] && [ "$sub" = "$FAIL_SUB" ]; then echo "forced failure" >&2; exit 1; fi\n'
               'exec "%s" "$@"')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class Channel(base.Repo):
    """main: c1 + the real channel.sh, print guard and selfupdate.sh; beta: a_first.txt and m_big.bin (300 kB)
    changed, b_only.txt new -- read-tree writes them in that order, so a 64 kB limit stops it at m_big.bin"""

    def setUp(self):
        super().setUp()
        fake(self.bin, 'git', GIT_WRAPPER % self.real_git)
        self.git(self.origin, 'reset', '-q', '--hard', self.c1)
        for name, src in (('channel.sh', CHANNEL), ('_print-guard.sh', GUARD), ('selfupdate.sh', SELFUPDATE)):
            write(os.path.join(self.origin, 'scripts', name), read(src), 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'channel')
        self.main = self.git(self.origin, 'rev-parse', 'HEAD')
        self.git(self.origin, 'checkout', '-q', '-b', 'beta')
        write(os.path.join(self.origin, 'a_first.txt'), 'beta a\n')
        write(os.path.join(self.origin, 'b_only.txt'), 'only on beta\n')
        write(os.path.join(self.origin, 'm_big.bin'), 'y' * 300000)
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
        r = subprocess.run([self.real_git, '-C', self.kit, 'symbolic-ref', '-q', '--short', 'HEAD'],
                           env=self.env(), capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None

    def mark(self, branch, frm):
        write(self.kpath(MARK), 'old=%s\nnew=%s\nbranch=%s\nkind=channel\nfrom=%s\ntime=2026-12-14T00:00:00Z\n'
              % (self.main, self.beta, branch, frm))

    def assert_on_main_as_before(self, branch='main'):
        self.assertEqual(self.branch(), branch)
        self.assertEqual(self.head(), self.main)
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertEqual(read(self.kpath('m_big.bin')), 'old big\n')
        self.assertFalse(os.path.exists(self.kpath('b_only.txt')))
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    # ---- 12-1 ------------------------------------------------------------------------------------------------------
    def test_12_1_a_switch_stopped_half_way_is_put_back(self):
        r = self.channel('beta', LIMIT_READTREE='1')
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn('stopped half-way', out)
        self.assertIn('back on main', out)
        self.assertNotIn('nothing was changed', out)
        self.assert_on_main_as_before()
        self.assertEqual(self.git(self.kit, 'branch', '--list', 'beta'), '')

    def test_12_1_a_put_back_that_fails_keeps_the_marker_and_the_repair_finishes_it(self):
        r = self.channel('beta', LIMIT_READTREE='1', FAIL_SUB='reset')
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn('could not be put back by itself', out)
        self.assertNotIn('nothing was changed', out)
        self.assertTrue(os.path.exists(self.kpath(MARK)))
        self.assertEqual(self.branch(), 'main')
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('interrupted half-way', r.stdout)
        self.assertEqual(self.branch(), 'main')
        self.assertEqual(self.head(), self.main)
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertFalse(os.path.exists(self.kpath('b_only.txt')))     # the switch's own new file: gone again
        self.assertEqual(self.git(self.kit, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_12_1_an_untracked_file_in_the_way_still_changes_nothing(self):
        write(self.kpath('b_only.txt'), 'the owner\'s own file\n')
        r = self.channel('beta')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('nothing was changed', r.stdout)
        self.assertEqual(read(self.kpath('b_only.txt')), 'the owner\'s own file\n')
        self.assertEqual(read(self.kpath('a_first.txt')), 'old a\n')
        self.assertEqual(self.branch(), 'main')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    # ---- 12-2 ------------------------------------------------------------------------------------------------------
    def test_12_2_a_detached_head_is_switched_and_attached(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        self.assertIsNone(self.branch())
        r = self.channel('beta')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.branch(), 'beta')
        self.assertEqual(self.head(), self.beta)
        self.assertEqual(read(self.kpath('b_only.txt')), 'only on beta\n')
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_12_2_a_detached_head_goes_back_to_stable(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        r = self.channel('stable')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.branch(), 'main')
        self.assertEqual(self.head(), self.main)

    def test_12_2_a_detached_switch_stopped_half_way_goes_back_to_no_branch(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        r = self.channel('beta', LIMIT_READTREE='1')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assert_on_main_as_before(branch=None)

    def test_12_2_the_repair_knows_a_channel_marker_from_no_branch(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        self.mark('beta', '')
        self.git(self.kit, 'update-ref', 'refs/heads/beta', self.beta)
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('before it changed any file', r.stdout)
        self.assertIsNone(self.branch())
        self.assertEqual(self.head(), self.main)
        self.assertFalse(os.path.exists(self.kpath(MARK)))

    def test_12_2_the_status_names_no_branch(self):
        self.git(self.kit, 'checkout', '-q', '--detach')
        r = self.channel()
        self.assertIn('on no branch (detached HEAD)', r.stdout)
        self.assertIn('channel.sh stable', r.stdout)

    # ---- 12-4 ------------------------------------------------------------------------------------------------------
    def test_12_4_a_channel_marker_does_not_skip_the_lock_files_and_refs(self):
        self.mark('beta', 'main')
        write(self.kpath('.git', 'index.lock'), '')
        write(self.kpath('.git', 'refs', 'remotes', 'origin', 'junk'), 'not a ref\n')
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('before it changed any file', r.stdout)
        self.assertIn('left-over lock files removed', r.stdout)
        self.assertFalse(os.path.exists(self.kpath('.git', 'index.lock')))
        self.assertFalse(os.path.exists(self.kpath('.git', 'refs', 'remotes', 'origin', 'junk')))
        self.assert_on_main_as_before()

    def test_12_4_files_the_switch_wrote_are_put_back(self):
        self.mark('beta', 'main')
        write(self.kpath('a_first.txt'), 'beta a\n')            # HEAD went back, the files did not
        write(self.kpath('b_only.txt'), 'only on beta\n')
        r = self.repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('interrupted half-way', r.stdout)
        self.assertNotIn('before it changed any file', r.stdout)
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')   # the switch's own versions: not kept as edits
        self.assert_on_main_as_before()

    def test_the_block_is_the_same_in_both_scripts(self):
        self.assertEqual(re.search(BLOCK_RE, read(SELFUPDATE)).group(0), re.search(BLOCK_RE, read(INSTALL)).group(0))


# ---- 12-3 -----------------------------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Timer(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.log = os.path.join(self.d, 'log')
        self.units = os.path.join(self.d, 'units')
        os.makedirs(self.units)
        write(self.log, '')
        # Moonraker answers from the third question on (no print); klipper runs all along
        fake(self.bin, 'curl', 'n=$(cat "$D/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$D/n"\n'
                               '[ $n -ge 3 ] || exit 7\n'
                               'echo \'{"result":{"status":{"print_stats":{"state":"standby"}}}}\'')
        fake(self.bin, 'systemctl', '[ "$1 $2" = "is-active klipper" ] && { echo active; exit 0; }; exit 0')
        fake(self.bin, 'sleep', 'echo "sleep $*" >> "$LOG"; exit 0')
        fake(self.bin, 'sudo', '[ "$1" = tee ] && { cat > "$UNITS/$(basename "$2")"; exit 0; }; exit 0')
        for name in ('git', 'flock'):
            fake(self.bin, name, 'echo "%s $*" >> "$LOG"; exit 1' % name)
        self.kit = os.path.join(self.d, 'arco-unbound')
        os.makedirs(os.path.join(self.kit, '.git'))
        for src in (SELFUPDATE, GUARD):
            write(os.path.join(self.kit, 'scripts', os.path.basename(src)), read(src), 0o755)

    def run_it(self, *args, **extra):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), LOG=self.log, HOME=self.d,
                 D=self.d, UNITS=self.units)
        e.pop('INVOCATION_ID', None)
        e.update(extra)
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', 'selfupdate.sh')] + list(args), env=e,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)

    def test_from_the_timer_it_waits_for_moonraker_and_goes_on(self):
        r = self.run_it('update', INVOCATION_ID='abc', ARCO_FROM_TIMER='1')
        self.assertIn('waiting for it', r.stdout, r.stdout + r.stderr)
        self.assertNotIn('cannot be told', r.stdout)
        self.assertIn('sleep 10', read(self.log))
        self.assertIn('flock', read(self.log))                      # past the guard: on to the lock

    def test_the_wait_has_an_end(self):
        fake(self.bin, 'curl', 'exit 7')
        r = self.run_it('update', INVOCATION_ID='abc', ARCO_FROM_TIMER='1', ARCO_GUARD_WAIT='30')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)      # the timer: no failed unit
        self.assertIn('cannot be told', r.stdout)
        self.assertEqual(read(self.log).count('sleep 10'), 3)
        self.assertNotIn('flock', read(self.log))

    def test_not_from_the_timer_there_is_no_wait(self):
        r = self.run_it('update', INVOCATION_ID='abc')
        self.assertIn('cannot be told', r.stdout)
        self.assertNotIn('sleep', read(self.log))

    def test_the_unit_waits_for_the_network_and_moonraker(self):
        r = self.run_it('auto', 'on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        unit = read(os.path.join(self.units, 'arco-kit-update.service'))
        self.assertIn('Wants=network-online.target', unit)
        self.assertRegex(unit, r'(?m)^After=.*network-online\.target.*moonraker\.service')
        self.assertIn('Environment=ARCO_FROM_TIMER=1', unit)
        self.assertLess(unit.index('After='), unit.index('[Service]'))


# ---- 12-5 -----------------------------------------------------------------------------------------------------------
OLD_SELFUPDATE = ('#!/bin/bash\n'                                 # as up to 1.0.11: `after` needs a clone
                  'if [ ! -d .git ]; then\n  case "${1:-check}" in\n'
                  '    *) echo "This kit is a flat copy from the image, so it has nothing to pull from yet."; exit 1;;\n'
                  '  esac\nfi\n')
NEW_SELFUPDATE = ('#!/bin/bash\n'
                  'if [ ! -d .git ]; then\n  case "${1:-check}" in\n    after) ;;\n'
                  '    *) echo "flat"; exit 1;;\n  esac\nfi\n'
                  '[ "$1" = after ] && echo "NEW AFTER-UPDATE"\nexit 0\n')


@unittest.skipUnless(POSIX and bool(shutil.which('tar')), 'needs bash and tar on a POSIX system')
class Tarball(base.TarballUpdate):
    """the inherited tests are switched off below: they run in their own module"""

    def test_12_5_an_older_kit_without_after_on_a_flat_copy_is_no_failure(self):
        r = self.run_it(self.tarball('1.0.3', after=OLD_SELFUPDATE))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('cannot run its after-update on a flat copy', r.stdout)
        self.assertNotIn('The after-update failed', r.stdout)
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.3\n')

    def test_12_5_a_kit_that_can_runs_it(self):
        r = self.run_it(self.tarball('1.0.3', after=NEW_SELFUPDATE))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('NEW AFTER-UPDATE', r.stdout)

    def test_12_5_the_real_selfupdate_is_recognised(self):
        self.assertRegex(read(SELFUPDATE), r'(?m)^[ \t]*after\)[ \t]*;;')


for _n in [n for n in dir(base.TarballUpdate) if n.startswith('test_')]:
    setattr(Tarball, _n, None)


# ---- 12-6 -----------------------------------------------------------------------------------------------------------
MERGE = 'import os, sys\nprint("merge rc", os.environ.get("MERGE_RC", "0"))\nsys.exit(int(os.environ.get("MERGE_RC", "0")))\n'


@unittest.skipUnless(POSIX and bool(shutil.which('python3')), 'needs bash, git and python3 on a POSIX system')
class PendingAfter(base.RealSelfupdate):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.origin, 'scripts', 'addon_merge.py'), MERGE)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'c3')
        self.c3 = self.git(self.origin, 'rev-parse', 'HEAD')
        self.pending = os.path.join(self.d, '.arco-unbound', 'kit-after-update-pending')

    def test_12_6_an_up_to_date_run_repeats_a_failed_after_update(self):
        r = self.selfupdate(MERGE_RC='3')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.head(), self.c3)
        self.assertIn('selfupdate.sh after', r.stdout)               # the hint in the merge-failure line
        self.assertIn('commit=%s' % self.c3, read(self.pending))
        r = self.selfupdate('check', MERGE_RC='3')
        self.assertIn('did not finish last time', r.stdout)
        r = self.selfupdate(MERGE_RC='3')                            # up to date: repeated, fails again
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('did not finish last time', r.stdout)
        self.assertIn('merge rc 3', r.stdout)
        r = self.selfupdate()                                        # the cause fixed: done, record gone
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('merge rc 0', r.stdout)
        self.assertFalse(os.path.exists(self.pending))
        r = self.selfupdate()                                        # nothing left to repeat
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('did not finish last time', r.stdout)
        self.assertNotIn('merge rc', r.stdout)

    def test_12_6_a_done_update_leaves_no_record(self):
        r = self.selfupdate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.pending))

    def test_12_6_a_record_of_another_commit_is_ignored(self):
        self.selfupdate()
        write(self.pending, 'commit=%s\n' % self.c1)
        r = self.selfupdate()
        self.assertNotIn('did not finish last time', r.stdout)


# ---- 11-3 -----------------------------------------------------------------------------------------------------------
FAKE_SU = ('#!/bin/bash\n'
           'case "$1" in\n'
           '  check) echo "Update available: 1 new commit(s)."; exit 0;;\n'
           '  update) echo "update ran"; [ -n "${MOVE:-}" ] && git -C "$(dirname "$0")/.." commit -q --allow-empty -m n;'
           ' exit "${UPD_RC:-0}";;\n'
           'esac\n')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class StartupCheck(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        fake(self.bin, 'curl', 'exit 7')
        fake(self.bin, 'sleep', 'exit 0')
        self.kit = os.path.join(self.d, 'kit')
        write(os.path.join(self.kit, 'scripts', '_arco-lib.sh'), read(LIB))
        write(os.path.join(self.kit, 'scripts', 'selfupdate.sh'), FAKE_SU, 0o755)
        self.self_script = os.path.join(self.d, 'menu.sh')
        write(self.self_script, '#!/bin/bash\necho RELOADED\n', 0o755)
        e = dict(os.environ, **base.GIT_ENV)
        subprocess.run(['git', 'init', '-q', self.kit], env=e, check=True)
        subprocess.run(['git', '-C', self.kit, 'commit', '-q', '--allow-empty', '-m', 'c'], env=e, check=True)

    def run_it(self, **extra):
        e = dict(os.environ, **base.GIT_ENV)
        e.update(PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), KIT=self.kit, SELF=self.self_script)
        e.update(extra)
        drv = 'DIR="$KIT/scripts"; . "$DIR/_arco-lib.sh"; startup_update_check "$SELF"; echo "RC=$?"'
        return subprocess.run(['bash', '-c', drv], input='y\n', env=e, capture_output=True, text=True, timeout=60)

    def test_11_3_a_refused_update_does_not_reload(self):
        r = self.run_it(UPD_RC='1')
        self.assertIn('update ran', r.stdout, r.stdout + r.stderr)
        self.assertIn('not updated', r.stdout)
        self.assertNotIn('RELOADED', r.stdout)
        self.assertIn('RC=0', r.stdout)

    def test_11_3_an_update_that_moved_the_kit_reloads(self):
        r = self.run_it(MOVE='1')
        self.assertIn('RELOADED', r.stdout, r.stdout + r.stderr)

    def test_11_3_moved_but_the_after_update_failed_still_reloads(self):
        r = self.run_it(MOVE='1', UPD_RC='3')
        self.assertIn('not every step after it worked', r.stdout)
        self.assertIn('RELOADED', r.stdout, r.stdout + r.stderr)


# ---- 11-4 -----------------------------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class DisplayFlashRefused(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.calls = os.path.join(self.d, 'calls')
        for name in ('sudo', 'systemctl', 'python3'):
            fake(self.bin, name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        fake(self.bin, 'sleep', 'exit 0')

    def test_11_4_refused_while_printing_is_5(self):
        fake(self.bin, 'curl', "echo '%s'" % base.PRINTING)
        e = dict(os.environ, CALLS=self.calls, ARCO_MCU_LOCKS=os.path.join(self.d, 'none'))
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        r = subprocess.run(['bash', DISPLAY_FLASH], env=e, capture_output=True, text=True)
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.calls) and 'arcoscreen' in read(self.calls))


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class RevertDisplayRefused(unittest.TestCase):
    setUp = trb.Menu.setUp
    menu = trb.Menu.menu
    log = trb.Menu.log
    state_of = trb.Menu.state_of

    def refused(self, rc, words):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_DISPLAY_RC=rc)
        self.assertIn(words, out)
        self.assertIn('the panel is as it was', out)
        self.assertNotIn('waits in its update mode', out)
        self.assertNotEqual(self.state_of().get('display'), 'failed', out)
        self.assertEqual(self.state_of().get('mcus'), 'done', out)
        self.assertNotIn('--arm', ' '.join(self.log()))

    def test_11_4_display_flash_refused_before_sending(self):
        self.refused('5', 'refused before anything was sent')

    def test_11_4_the_panel_busy(self):
        self.refused('2', 'nothing was sent')

    def test_11_4_a_broken_upload_is_still_failed(self):
        out = self.menu('y\nREMOVE UNBOUND\n', FAKE_DISPLAY_RC='1')
        self.assertIn('waits in its update mode', out)
        self.assertEqual(self.state_of().get('display'), 'failed')


if __name__ == '__main__':
    unittest.main()
