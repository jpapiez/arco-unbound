"""Audit 2026-11-30, three findings in the update and the settings save.

  1  scripts/unbound-install.sh    a failed after-update (selfupdate.sh after) is the installer's failure: its exit
                                   code, a [half] line, and .arco-unbound/kit-after-update-pending beside the kit
                                   until an after-update of that commit has finished
  2  scripts/settings-backup.sh    the Moonraker database is swapped only once Moonraker is stopped; a failed stop
                                   leaves the old one in place and the restore exits non-zero
  3  scripts/settings-backup.sh    the display settings (ownpanel.json, the temperature presets included) travel
                                   with the save and come back with the restore

The shell tests need bash and git on a POSIX system (WSL: python3 -m unittest tests.test_post_step_and_restore)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SCRIPTS = os.path.join(ROOT, 'scripts')
INSTALLER = os.path.join(SCRIPTS, 'unbound-install.sh')
BACKUP = os.path.join(SCRIPTS, 'settings-backup.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
GIT = POSIX and bool(shutil.which('git'))
GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
ERROR_MARK = '[unbound-install] ERROR: '
PENDING = os.path.join('.arco-unbound', 'kit-after-update-pending')


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


def fake(d, name, body):
    write(os.path.join(d, name), '#!/bin/sh\n' + body + '\n', 0o755)


def db_put(path, value):
    """a SQLite database (Moonraker's kind) holding one value: the save copies it with SQLite's online backup"""
    import sqlite3
    os.makedirs(os.path.dirname(path), exist_ok=True)
    c = sqlite3.connect(path)
    c.execute('CREATE TABLE IF NOT EXISTS kv (v TEXT)')
    c.execute('DELETE FROM kv')
    c.execute('INSERT INTO kv VALUES (?)', (value,))
    c.commit()
    c.close()


def db_get(path):
    import sqlite3
    c = sqlite3.connect(path)
    try:
        return c.execute('SELECT v FROM kv').fetchone()[0]
    finally:
        c.close()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(extra)
        return e

    def git(self, cwd, *args):
        return subprocess.run(['git', '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()


# ---- 1 the installer and its after-update ---------------------------------------------------------------------
class InstallerTexts(unittest.TestCase):
    def test_the_after_update_is_not_a_bare_pipe_any_more(self):
        """its status used to be lost in the pipe to sed, and `exit 0` followed whatever it returned"""
        text = read(INSTALLER)
        self.assertNotRegex(text, r'(?m)^bash "\$KIT/scripts/selfupdate\.sh" after .*\n(sync\n)?exit 0')
        self.assertIn('PIPESTATUS[0]', text)

    def test_the_keyword_of_a_failed_after_update_is_one_the_display_knows(self):
        from arcoscreen import update
        kws = re.findall(r'\bdie_rc \S+ "\[([a-z]+)\]"', read(INSTALLER))
        self.assertTrue(kws)
        for kw in kws:
            self.assertIn(kw, update.HOST_WHY)


@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class InstallerAfterUpdate(Tmp):
    # the package's own after-update fails while $AFTER_FAIL names an existing file, with the code 73
    AFTER = '#!/bin/bash\n[ "${1:-}" = after ] || exit 2\n[ -n "${AFTER_FAIL:-}" ] && [ -e "$AFTER_FAIL" ] && exit 73\n' \
            'echo "after-update ran"\nexit 0\n'

    def setUp(self):
        super().setUp()
        self.src = os.path.join(self.d, 'src')
        write(os.path.join(self.src, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.src, 'scripts', 'selfupdate.sh'), '#!/bin/bash\nexit 0\n', 0o755)
        subprocess.run(['git', 'init', '-q', '-b', 'main', self.src], env=self.env(), check=True)
        self.git(self.src, 'add', '-A')
        self.git(self.src, 'commit', '-qm', 'one')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.src, self.kit], env=self.env(), check=True, capture_output=True)
        self.old = self.git(self.kit, 'rev-parse', 'HEAD')
        write(os.path.join(self.src, 'VERSION'), '1.0.1\n')
        write(os.path.join(self.src, 'scripts', 'selfupdate.sh'), self.AFTER, 0o755)
        self.git(self.src, 'commit', '-qam', 'two')
        self.new = self.git(self.src, 'rev-parse', 'HEAD')
        self.bundle = os.path.join(self.d, 'kit.bundle')
        self.git(self.src, 'bundle', 'create', self.bundle, 'main')
        self.flag = os.path.join(self.d, 'after-fails')
        self.pending = os.path.join(self.d, PENDING)

    def install(self):
        return subprocess.run(['bash', INSTALLER, self.bundle], capture_output=True, text=True,
                              env=self.env(ARCO_KIT=self.kit, ARCO_LOCK_WAIT='1', AFTER_FAIL=self.flag))

    def error_line(self, r):
        marked = [l for l in r.stderr.splitlines() if l.startswith(ERROR_MARK)]
        self.assertTrue(marked, r.stdout + r.stderr)
        return marked[-1][len(ERROR_MARK):]

    def test_a_failed_after_update_fails_the_installer_with_its_code(self):
        write(self.flag, '')
        r = self.install()
        self.assertEqual(r.returncode, 73, r.stdout + r.stderr)
        line = self.error_line(r)
        self.assertTrue(line.startswith('[half] '), line)
        self.assertIn('73', line)
        # the files are the package's: what tells this kit apart from a done update is the marker beside it
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.new)
        self.assertEqual(read(os.path.join(self.kit, 'VERSION')), '1.0.1\n')
        self.assertTrue(os.path.isfile(self.pending), r.stdout + r.stderr)
        self.assertIn('commit=%s\n' % self.new, read(self.pending))
        # the clone itself is consistent: nothing for the clone repair to do
        self.assertFalse(os.path.exists(os.path.join(self.kit, '.git', 'arco-update-in-progress')))

    def test_the_same_package_again_repeats_the_after_update_and_clears_the_marker(self):
        write(self.flag, '')
        self.assertEqual(self.install().returncode, 73)
        r = self.install()                                   # still failing: still a failure, marker stays
        self.assertEqual(r.returncode, 73, r.stdout + r.stderr)
        self.assertTrue(self.error_line(r).startswith('[half] '))
        self.assertTrue(os.path.isfile(self.pending))
        os.remove(self.flag)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('already installed', r.stdout)
        self.assertIn('after-update ran', r.stdout)
        self.assertFalse(os.path.exists(self.pending))

    def test_a_good_after_update_leaves_no_marker(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('kit updated', r.stdout)
        self.assertIn('after-update ran', r.stdout)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.new)
        self.assertFalse(os.path.exists(self.pending))

    def test_a_refused_package_neither_makes_nor_drops_the_marker(self):
        self.git(self.src, 'branch', 'beta')
        beta = os.path.join(self.d, 'beta.bundle')
        self.git(self.src, 'bundle', 'create', beta, 'beta')
        self.bundle, good = beta, self.bundle
        r = self.install()                                   # another channel: refused, nothing changed
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.error_line(r).startswith('[branch] '))
        self.assertFalse(os.path.exists(self.pending))
        self.bundle = good
        write(self.flag, '')
        self.assertEqual(self.install().returncode, 73)
        self.bundle = beta
        self.assertNotEqual(self.install().returncode, 0)
        self.assertTrue(os.path.isfile(self.pending))       # the unfinished after-update is still on record


# ---- 2 + 3 the settings save: Moonraker's database and the display settings ------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Restore(Tmp):
    """restore-settings against a fake systemctl: it logs every call; `stop` of a unit named in $STOP_FAILS fails,
    `is-active` answers from the state files under $UNITS"""
    SYSTEMCTL = r'''
echo "$*" >> "$CALLS"
[ "$1" = --user ] && shift
cmd="$1"; unit="$2"
case "$cmd" in
  stop)
    case " ${STOP_FAILS:-} " in *" $unit "*) exit 1;; esac
    echo inactive > "$UNITS/$unit"; exit 0;;
  start) echo active > "$UNITS/$unit"; exit 0;;
  is-active)
    st="$(cat "$UNITS/$unit" 2>/dev/null || echo inactive)"; echo "$st"
    [ "$st" = active ] && exit 0; exit 3;;
esac
exit 0'''

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.d, 'home')
        self.calls = os.path.join(self.d, 'calls')
        self.units = os.path.join(self.d, 'units')
        os.makedirs(self.units)
        write(os.path.join(self.units, 'moonraker'), 'active\n')
        write(os.path.join(self.units, 'arcoscreen'), 'active\n')
        write(os.path.join(self.home, 'printer_data', 'config', 'printer.cfg'), '[printer]\n')
        self.db = os.path.join(self.home, 'printer_data', 'database')
        db_put(os.path.join(self.db, 'moonraker-sql.db'), 'saved')
        self.panel = os.path.join(self.home, '.config', 'arcoscreen', 'ownpanel.json')
        self.saved_panel = {'lang': 'de', 'brightness': 70, 'presets_n': [215, 245, 255], 'presets_b': [55, 85, 105]}
        write(self.panel, json.dumps(self.saved_panel))
        fake(self.bin, 'sudo', 'exec "$@"')
        fake(self.bin, 'systemctl', self.SYSTEMCTL)
        fake(self.bin, 'curl', 'exit 7')                    # no Moonraker API: SQLite's online backup

    # configuration: no; since 2026-12-14 the web-interface and the display settings are asked for each: yes, yes
    def sb(self, *args, stdin='n\ny\ny\n', **env):
        e = self.env(HOME=self.home, CALLS=self.calls, UNITS=self.units)
        e.update(env)
        return subprocess.run(['bash', BACKUP] + list(args), env=e, input=stdin, capture_output=True, text=True)

    def log(self):
        return read(self.calls) if os.path.exists(self.calls) else ''

    def change_live(self):
        db_put(os.path.join(self.db, 'moonraker-sql.db'), 'live')
        write(self.panel, json.dumps({'lang': 'en', 'brightness': 30, 'presets_n': [200, 220, 240]}))

    def asides(self, d, prefix):
        return [n for n in os.listdir(d) if n.startswith(prefix)]

    def test_a_failed_moonraker_stop_leaves_the_old_database_and_fails(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        r = self.sb('restore-settings', STOP_FAILS='moonraker')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(db_get(os.path.join(self.db, 'moonraker-sql.db')), 'live')
        self.assertEqual(self.asides(os.path.dirname(self.db), 'database.'), [])
        self.assertIn('NOT restored', r.stdout)
        self.assertNotIn('web-interface settings restored', r.stdout)
        self.assertIn('start moonraker', self.log())          # whatever the stop left behind is started again

    def test_a_moonraker_still_running_after_the_stop_counts_as_a_failed_stop(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        # stop answers 0 but the service stays up (a restart policy, another manager)
        fake(self.bin, 'systemctl', self.SYSTEMCTL.replace('echo inactive > "$UNITS/$unit"; exit 0;;',
                                                           'exit 0;;'))
        r = self.sb('restore-settings')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(db_get(os.path.join(self.db, 'moonraker-sql.db')), 'live')

    def test_a_stopped_moonraker_gets_the_saved_database_and_is_started_again(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        r = self.sb('restore-settings')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(db_get(os.path.join(self.db, 'moonraker-sql.db')), 'saved')
        self.assertEqual(len(self.asides(os.path.dirname(self.db), 'database.pre-restore-')), 1)
        calls = self.log().splitlines()
        self.assertLess(calls.index('stop moonraker'), calls.index('start moonraker'))

    def test_the_save_carries_the_display_settings_with_the_presets(self):
        r = self.sb('backup')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        saved = json.loads(read(os.path.join(self.home, 'arco-settings-backup', 'system', 'ownpanel.json')))
        self.assertEqual(saved, self.saved_panel)
        self.assertEqual(saved['presets_n'], [215, 245, 255])
        self.assertEqual(saved['presets_b'], [55, 85, 105])
        self.assertIn('display settings', r.stdout)

    def test_the_restore_puts_the_display_settings_back_with_the_display_stopped(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        r = self.sb('restore-settings')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(read(self.panel)), self.saved_panel)
        kept = self.asides(os.path.dirname(self.panel), 'ownpanel.json.pre-restore-')
        self.assertEqual(len(kept), 1, kept)
        self.assertEqual(json.loads(read(os.path.join(os.path.dirname(self.panel), kept[0])))['presets_n'],
                         [200, 220, 240])
        # the running display holds its settings in memory and writes them all at its next change: it is
        # stopped before the file is swapped and started again after
        calls = self.log().splitlines()
        self.assertLess(calls.index('--user stop arcoscreen'), calls.index('--user start arcoscreen'))
        self.assertIn('display settings restored', r.stdout)

    def test_a_display_that_does_not_stop_keeps_its_settings_and_the_restore_fails(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        r = self.sb('restore-settings', STOP_FAILS='arcoscreen')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(read(self.panel))['presets_n'], [200, 220, 240])
        self.assertEqual(self.asides(os.path.dirname(self.panel), 'ownpanel.json.'), [])
        self.assertIn('--user start arcoscreen', self.log())

    def test_a_display_not_running_is_neither_stopped_nor_started(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        self.change_live()
        write(os.path.join(self.units, 'arcoscreen'), 'inactive\n')
        r = self.sb('restore-settings')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(read(self.panel)), self.saved_panel)
        self.assertNotIn('stop arcoscreen', self.log())
        self.assertNotIn('start arcoscreen', self.log())

    def test_display_settings_gone_now_are_gone_from_the_next_save(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        os.remove(self.panel)
        self.assertEqual(self.sb('backup').returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.home, 'arco-settings-backup', 'system', 'ownpanel.json')))

    def test_a_save_without_display_settings_leaves_the_live_ones_alone(self):
        os.remove(self.panel)
        self.assertEqual(self.sb('backup').returncode, 0)
        write(self.panel, json.dumps({'lang': 'fr'}))
        r = self.sb('restore-settings')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(read(self.panel)), {'lang': 'fr'})
        self.assertNotIn('arcoscreen', self.log())


if __name__ == '__main__':
    unittest.main()
