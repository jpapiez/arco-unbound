"""No kit update, no channel switch and no Klipper restart from "AddOn features" while a print runs; the kit's
Klipper modules are copied right after an update (2026-12-14).

  U5  scripts/selfupdate.sh     update, console and adopt refuse while a print is printing or paused, before the
                                update lock, the clone repair and any git command; check, after and auto do not.
                                From the daily timer (INVOCATION_ID set, stdout not a terminal) a refusal exits 0.
      scripts/channel.sh        switch_to refuses the same way, after "Already on" and before dirty_check/fetch/checkout
  B7  scripts/addon-features.sh the file is written, but neither the question nor the RESTART comes during a print
  U4  scripts/selfupdate.sh     after_update runs apply-arco-extras.sh before the AddOn.cfg merge; its failure is a
                                warning, not a failed update

The shell tests need bash on a POSIX system (WSL: python3 -m unittest tests.test_print_guards_update)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
SELFUPDATE = os.path.join(SCRIPTS, 'selfupdate.sh')
CHANNEL = os.path.join(SCRIPTS, 'channel.sh')
FEATURES = os.path.join(SCRIPTS, 'addon-features.sh')
# (2026-12-14) only the system decides: on a POSIX system (the WSL run) the script tests are required -- a missing
# bash fails them instead of skipping them unseen. Elsewhere only the text tests above run.
POSIX = os.name == 'posix'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


def shell_function(text, name):
    m = re.search(r'(?ms)^[ \t]*%s\(\)\s*\{.*?^[ \t]*\}\n' % re.escape(name), text)
    assert m, name
    return m.group(0)


def code(text):
    """the text without its comment lines, so an index is the code's and not a comment's"""
    return '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith('#'))


def guard_block(text):
    """the selfupdate.sh dispatch case that asks the print state"""
    m = re.search(r'(?ms)^case "\$\{1:-check\}" in\n(?:(?!^esac).)*?arco_refuse_if_printing.*?^esac\n', text)
    assert m, 'no print guard in selfupdate.sh'
    return m.group(0)


# ---- U5: selfupdate.sh, by its text ------------------------------------------------------------------------------
class SelfupdateOrder(unittest.TestCase):
    def setUp(self):
        self.text = code(read(SELFUPDATE))
        self.block = guard_block(self.text)
        self.at = self.text.index(self.block)

    def test_the_guard_is_sourced_from_the_scripts_own_folder(self):
        self.assertIn('. "$DIR/_print-guard.sh"', self.block)
        self.assertIn("an update switches the kit's files under the running print", self.block)

    def test_only_update_console_and_adopt_are_guarded(self):
        labels = re.findall(r'(?m)^  ([a-z|]+)\)', self.block)
        self.assertEqual(labels, ['update|console|adopt'])

    def test_the_guard_comes_before_the_lock_the_repair_and_any_git_command(self):
        # the lock, the repair, and the flat-copy branch that adopts (adopt, console) all come after it
        for needle in ('if ! cr_lock; then', 'cr_repair || {', 'adopt) adopt; exit $?;;', 'console) adopt || exit 1;;',
                       'if [ ! -d .git ]; then', 'BRANCH="$(git rev-parse'):
            self.assertLess(self.at, self.text.index(needle), needle)
        # before it, git appears only inside function bodies (the clone-repair block defines, it does not run)
        for line in self.text[:self.at].splitlines():
            if not line.startswith((' ', '\t')):
                self.assertNotRegex(line, r'(^|[;&|]\s*|\$\(\s*)git\s', line)

    def test_a_missing_guard_file_is_said_and_not_fatal(self):
        self.assertIn('_print-guard.sh is missing', self.block)

    def test_the_timer_exits_0(self):
        self.assertRegex(self.block, r'\[ -n "\$\{INVOCATION_ID:-\}" \] && \[ ! -t 1 \]; then exit 0; fi\n\s*exit 1')


# ---- U5: channel.sh, by its text ---------------------------------------------------------------------------------
class ChannelOrder(unittest.TestCase):
    def test_switch_to_refuses_before_it_changes_anything(self):
        f = code(shell_function(read(CHANNEL), 'switch_to'))
        g = f.index('arco_refuse_if_printing')
        self.assertLess(f.index('Already on'), g)
        for needle in ('dirty_check', 'fetch ||', 'selfupdate.sh" switch'):
            self.assertLess(g, f.index(needle), needle)
        self.assertIn('. "$DIR/_print-guard.sh"', f)
        self.assertIn("switching the channel replaces the kit's files under the running print", f)
        # since 2026-12-14 the strict question (no answer from Moonraker with Klipper running proves nothing)
        self.assertRegex(f, r'arco_refuse_if_printing_strict "[^"]*" \|\| pg=\$\?')
        self.assertRegex(f, r'\[ "\$pg" = 0 \] \|\| return 1')


# ---- B7: addon-features.sh, by its text --------------------------------------------------------------------------
class FeaturesOrder(unittest.TestCase):
    def test_the_state_is_asked_after_writing_and_before_the_question(self):
        t = code(read(FEATURES))
        written = t.index('--apply')
        asked = t.index('arco_print_state')
        question = t.index('Restart Klipper now and verify?')
        restart = t.index('script=RESTART')
        self.assertLess(written, asked)
        self.assertLess(asked, question)
        self.assertLess(question, restart)
        branch = t[asked:question]
        self.assertRegex(branch, r'printing\|paused\)(?s:.*?)exit 0;;')
        self.assertIn('take effect at the', branch)


# ---- U4: after_update, by its text -------------------------------------------------------------------------------
class AfterUpdateExtras(unittest.TestCase):
    def setUp(self):
        self.f = code(shell_function(read(SELFUPDATE), 'after_update'))

    def test_the_modules_are_copied_before_the_addon_merge(self):
        self.assertIn('bash scripts/apply-arco-extras.sh', self.f)
        self.assertLess(self.f.index('apply-arco-extras.sh'), self.f.index('addon_merge.py apply'))

    def test_a_failed_copy_is_a_warning_not_a_return(self):
        part = self.f[self.f.index('apply-arco-extras.sh'):self.f.index('addon_merge.py apply')]
        self.assertNotRegex(part, r'\breturn\b|\bexit\s+[0-9$]')
        self.assertIn('next start of the klipper service', part)

    def test_the_service_restart_advice_stays(self):
        self.assertIn('sudo systemctl restart klipper', self.f)


# ---- the scripts themselves, with curl, git and flock as stand-ins -----------------------------------------------
LOG_BODY = 'echo "%s $*" >> "$ARCO_TEST_LOG"'
CURL = r'''for a in "$@"; do
  case "$a" in
    *print_stats*) printf '{"result":{"status":{"print_stats":{"state":"%s"}}}}\n' "$ARCO_TEST_STATE"; exit 0;;
    *printer/info*) printf '{"result":{"state": "ready"}}\n'; exit 0;;
    *script=*|*services/restart*) echo "curl $a" >> "$ARCO_TEST_LOG"; exit 0;;
  esac
done
exit 7'''


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Run(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.log = os.path.join(self.d, 'log')
        write(self.log, '')
        write(os.path.join(self.bin, 'curl'), '#!/bin/sh\n' + CURL + '\n', 0o755)
        for name in ('git', 'flock'):
            write(os.path.join(self.bin, name), '#!/bin/sh\n' + LOG_BODY % name + '\nexit 1\n', 0o755)
        self.kit = os.path.join(self.d, 'arco-unbound')
        os.makedirs(os.path.join(self.kit, '.git'))
        os.makedirs(os.path.join(self.kit, 'scripts'))
        for name in ('selfupdate.sh', '_print-guard.sh', 'channel.sh'):
            shutil.copy(os.path.join(SCRIPTS, name), os.path.join(self.kit, 'scripts', name))

    def env(self, state, **extra):
        e = dict(os.environ)
        e.pop('INVOCATION_ID', None)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(ARCO_TEST_LOG=self.log, ARCO_TEST_STATE=state, ARCO_LOCK_WAIT='1', HOME=self.d)
        e.update(extra)
        return e

    def run_script(self, name, *args, state='printing', **extra):
        return subprocess.run(['bash', os.path.join(self.kit, 'scripts', name)] + list(args),
                              env=self.env(state, **extra), capture_output=True, text=True, timeout=120)

    def calls(self):
        return read(self.log)

    # -- selfupdate.sh: refused --
    def test_update_console_and_adopt_refuse_while_printing_or_paused(self):
        for state in ('printing', 'paused'):
            for mode in ('update', 'console', 'adopt'):
                write(self.log, '')
                r = self.run_script('selfupdate.sh', mode, state=state)
                self.assertEqual(r.returncode, 1, (mode, state, r.stdout + r.stderr))
                self.assertIn('This printer is %s right now' % state, r.stdout)
                self.assertIn("an update switches the kit's files under the running print", r.stdout)
                self.assertEqual(self.calls(), '', (mode, state))      # no lock, no git

    def test_a_flat_copy_is_not_adopted_while_printing(self):
        os.rmdir(os.path.join(self.kit, '.git'))
        for mode in ('adopt', 'console'):
            r = self.run_script('selfupdate.sh', mode)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertEqual(self.calls(), '')
            self.assertFalse(os.path.exists(os.path.join(self.kit, '.git')))

    def test_from_the_timer_a_refusal_exits_0(self):
        r = self.run_script('selfupdate.sh', 'update', INVOCATION_ID='abc')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('This printer is printing right now', r.stdout)
        self.assertEqual(self.calls(), '')

    def test_from_the_timer_on_a_terminal_a_refusal_exits_1(self):
        # (2026-12-14) the other half of the condition: INVOCATION_ID alone (a service started by hand on a terminal)
        # is no daily timer -- the refusal stays an error. Captured output never is a terminal, so a pty here.
        import pty
        master, slave = pty.openpty()
        try:
            p = subprocess.Popen(['bash', os.path.join(self.kit, 'scripts', 'selfupdate.sh'), 'update'],
                                 env=self.env('printing', INVOCATION_ID='abc'), stdout=slave,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            os.close(slave)
            slave = None
            out = b''
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError:                      # the pty's other end closed: the script is done
                    break
                if not chunk:
                    break
                out += chunk
            code = p.wait(timeout=120)
        finally:
            if slave is not None:
                os.close(slave)
            os.close(master)
        self.assertEqual(code, 1, out)
        self.assertIn(b'This printer is printing right now', out)
        self.assertEqual(self.calls(), '')

    def test_idle_goes_on_to_the_lock(self):
        r = self.run_script('selfupdate.sh', 'update', state='standby')
        self.assertNotIn('This printer is', r.stdout)
        self.assertIn('flock', self.calls())

    def test_no_answer_is_not_a_refusal(self):
        r = self.run_script('selfupdate.sh', 'update', state='')
        self.assertNotIn('This printer is', r.stdout)
        self.assertIn('flock', self.calls())

    def test_a_missing_guard_file_is_said_and_goes_on(self):
        os.remove(os.path.join(self.kit, 'scripts', '_print-guard.sh'))
        r = self.run_script('selfupdate.sh', 'update')
        self.assertIn('_print-guard.sh is missing', r.stdout)
        self.assertIn('flock', self.calls())

    # -- selfupdate.sh: not guarded --
    def test_check_is_not_guarded(self):
        r = self.run_script('selfupdate.sh', 'check')
        self.assertNotIn('This printer is', r.stdout)
        # past the guard: its own repair check (the stand-in clone has no HEAD) or its fetch answered
        self.assertTrue('An update of the kit was interrupted' in r.stdout or 'git' in self.calls(), r.stdout)

    def test_auto_is_not_guarded(self):
        r = self.run_script('selfupdate.sh', 'auto')
        self.assertNotIn('This printer is', r.stdout)
        self.assertIn('Usage: selfupdate.sh auto on|off', r.stdout)

    # -- selfupdate.sh after: not guarded, and the modules are copied --
    def kit_extras(self, with_klipper):
        shutil.copy(os.path.join(SCRIPTS, 'apply-arco-extras.sh'), os.path.join(self.kit, 'scripts'))
        write(os.path.join(self.kit, 'klippy-extras', 'unbound_soak.py'), '# module\n')
        if with_klipper:
            os.makedirs(os.path.join(self.d, 'klipper', 'klippy', 'extras'))

    def test_after_copies_the_modules(self):
        self.kit_extras(True)
        r = self.run_script('selfupdate.sh', 'after')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('This printer is', r.stdout)
        self.assertIn('Klipper modules:', r.stdout)
        self.assertIn('    installed/updated klippy/extras/unbound_soak.py', r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.d, 'klipper', 'klippy', 'extras', 'unbound_soak.py')))
        self.assertIn('sudo systemctl restart klipper', r.stdout)

    def test_after_goes_on_when_the_copy_fails(self):
        self.kit_extras(False)
        r = self.run_script('selfupdate.sh', 'after', state='standby')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('  ERROR: ', r.stdout)
        self.assertIn('they arrive with the next start of the klipper service', r.stdout)
        self.assertIn('systemctl --user restart arcoscreen', r.stdout)     # the rest of after_update ran

    # -- channel.sh --
    def test_channel_switch_refuses_while_printing(self):
        write(os.path.join(self.bin, 'git'), '#!/bin/sh\n' + LOG_BODY % 'git' + '\n'
              'case "$*" in *abbrev-ref*) echo main;; esac\nexit 0\n', 0o755)
        for state in ('printing', 'paused'):
            write(self.log, '')
            r = self.run_script('channel.sh', 'beta', state=state)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("switching the channel replaces the kit's files under the running print", r.stdout)
            self.assertEqual([l for l in self.calls().splitlines() if 'abbrev-ref' not in l], [])

    def test_channel_already_there_says_so_first(self):
        write(os.path.join(self.bin, 'git'), '#!/bin/sh\ncase "$*" in *abbrev-ref*) echo beta;; esac\nexit 1\n',
              0o755)
        r = self.run_script('channel.sh', 'beta')
        self.assertIn('Already on beta.', r.stdout)
        self.assertNotIn('This printer is', r.stdout)

    # -- addon-features.sh --
    def features(self, state):
        shutil.copy(FEATURES, os.path.join(self.kit, 'scripts'))
        addon = os.path.join(self.d, 'AddOn.cfg')
        write(addon, '#@FEAT one\n#@ENDFEAT\n')
        write(os.path.join(self.bin, 'python3'), '#!/bin/sh\n'
              'case "$2" in --list) printf "one\\tOFF\\tthe one\\n";; --apply) ' + LOG_BODY % 'apply' + ';; esac\n',
              0o755)
        write(os.path.join(self.bin, 'whiptail'), '#!/bin/sh\n'
              'case "$*" in *--checklist*) echo one >&2; exit 0;; *--yesno*) ' + LOG_BODY % 'yesno' + '; exit 0;; '
              'esac\nexit 1\n', 0o755)
        write(os.path.join(self.bin, 'sleep'), '#!/bin/sh\nexit 0\n', 0o755)
        return self.run_script('addon-features.sh', state=state, ADDON=addon,
                               PRINTER=os.path.join(self.d, 'printer.cfg'))

    def test_features_written_but_no_question_and_no_restart_while_printing(self):
        for state in ('printing', 'paused'):
            write(self.log, '')
            r = self.features(state)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('apply', self.calls())
            self.assertNotIn('yesno', self.calls())
            self.assertNotIn('RESTART', self.calls())
            self.assertIn('A print is %s: Klipper is not restarted now.' % state, r.stdout)

    def test_features_idle_asks_and_restarts_as_before(self):
        r = self.features('standby')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.calls()
        self.assertLess(log.index('apply'), log.index('yesno'))
        self.assertIn('script=RESTART', log)
        self.assertIn('[OK] COMPLETE', r.stdout)


if __name__ == '__main__':
    unittest.main()
