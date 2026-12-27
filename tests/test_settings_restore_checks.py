"""Audit 2026-11-30, five findings in scripts/settings-backup.sh.

  1  restore-calibration   an option of the SAVE_CONFIG block that is also set above it (printer.cfg or an include) is
                           commented out the way Klipper's SAVE_CONFIG does it; the values in effect are read as Klipper
                           reads them and reported, and one not in effect fails the restore (everything put back)
  2  import / restore      an archive is unpacked beside the active save and replaces it only when complete and every
                           [include] of its printer.cfg resolves; the config restore checks the includes as well
  3  restore-settings      the restored variables.cfg keeps the AMS slot this printer knows now (arco_ams_loaded)
  4  backup                the Moonraker database is never copied as a file while Moonraker may write it: Moonraker's
                           backup API, else SQLite's online backup, each copy checked
  5  restore-settings      WiFi goes into the file the running wpa_supplicant reads, not the path the save recorded

The shell tests need bash, python3 (sqlite3) and coreutils on a POSIX system
(WSL: python3 -m unittest tests.test_settings_restore_checks)."""
import configparser
import io
import os
import random
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.environ.get('ARCO_SETTINGS_BACKUP_UNDER_TEST') or os.path.join(ROOT, 'scripts', 'settings-backup.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
HEADER = ('#*# <---------------------- SAVE_CONFIG ---------------------->\n'
          '#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n')
# the parts of config/templates/printer.cfg.template that matter here: PID and z_offset set in the main part
MAIN = ('[include printer_MCU.cfg]\n\n[extruder]\ncontrol: pid\npid_Kp: 28.485\npid_Ki: 3.274\npid_Kd: 61.956\n\n'
        '[probe]\npin: !PB9\n# A starting value, not a measurement.\nz_offset: -0.03\nspeed: 5\n')
BLOCK = ('#*# [extruder]\n#*# control = pid\n#*# pid_kp = 25.100\n#*# pid_ki = 2.900\n#*# pid_kd = 55.300\n#*#\n'
         '#*# [probe]\n#*# z_offset = -0.123\n#*#\n#*# [bed_mesh default]\n#*# version = 1\n#*# points =\n'
         '#*# \t0.010, 0.020\n#*# \t0.030, 0.040\n')
SYSTEMCTL = r'''
echo "$*" >> "$CALLS"
[ "$1" = --user ] && shift
cmd="$1"; shift
quiet=; [ "$1" = --quiet ] && { quiet=1; shift; }
unit="$1"
case "$cmd" in
  stop) echo inactive > "$UNITS/$unit"; exit 0;;
  start) echo active > "$UNITS/$unit"; exit 0;;
  is-active|is-enabled)
    st="$(cat "$UNITS/$unit" 2>/dev/null || echo inactive)"; [ -n "$quiet" ] || echo "$st"
    [ "$st" = active ] && exit 0; exit 3;;
  list-units) cat "$UNITS/list" 2>/dev/null; exit 0;;
esac
exit 0'''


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


def make_db(path, rows, tag='live'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    c = sqlite3.connect(path)
    c.execute('CREATE TABLE IF NOT EXISTS t (n INTEGER, tag TEXT, pad TEXT)')
    c.execute('DELETE FROM t')
    c.executemany('INSERT INTO t VALUES (?, ?, ?)', [(i, tag, 'x' * 200) for i in range(rows)])
    c.commit()
    c.close()


def db_state(path):
    """(rows, tag, integrity) of a saved database; None when it is not a readable SQLite file"""
    try:
        c = sqlite3.connect(path)
        try:
            ok = c.execute('PRAGMA integrity_check').fetchone()[0]
            n, tag = c.execute('SELECT count(*), max(tag) FROM t').fetchone()
            return n, tag, ok
        finally:
            c.close()
    except sqlite3.Error:
        return None


def main_part(text):
    """what Klipper reads above the SAVE_CONFIG block, as a parser"""
    cp = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#'))
    cp.read_string(text.split('#*# <-')[0].replace('[include printer_MCU.cfg]', ''))
    return cp


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.home = os.path.join(self.d, 'home')
        self.units = os.path.join(self.d, 'units')
        self.calls = os.path.join(self.d, 'calls')
        os.makedirs(self.bin)
        os.makedirs(self.units)
        self.cfg = os.path.join(self.home, 'printer_data', 'config')
        self.bk = os.path.join(self.home, 'arco-settings-backup')
        fake(self.bin, 'sudo', 'exec "$@"')
        fake(self.bin, 'systemctl', SYSTEMCTL)
        fake(self.bin, 'curl', 'echo "curl $*" >> "$CALLS"; exit 7')
        self.state('moonraker', 'inactive')
        self.state('arcoscreen', 'inactive')

    def state(self, unit, st):
        write(os.path.join(self.units, unit), st + '\n')

    def sb(self, *args, stdin='', **env):
        e = dict(os.environ, HOME=self.home, CALLS=self.calls, UNITS=self.units)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(env)
        return subprocess.run(['bash', BACKUP] + list(args), env=e, input=stdin, capture_output=True, text=True)

    def log(self):
        return read(self.calls) if os.path.exists(self.calls) else ''


# ---- 1 restore-calibration: the values in effect ----------------------------------------------------------------
class CalibrationInEffect(Base):
    def setUp(self):
        super().setUp()
        self.cur = os.path.join(self.cfg, 'printer.cfg')
        write(self.cur, MAIN)
        write(os.path.join(self.cfg, 'printer_MCU.cfg'), '[mcu]\nserial: /dev/null\n')
        write(os.path.join(self.bk, 'config', 'printer.cfg'), MAIN + '\n' + HEADER + BLOCK)

    def test_the_restored_z_offset_and_pid_are_the_ones_in_effect(self):
        r = self.sb('restore-calibration', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.cur)
        self.assertIn(HEADER + BLOCK, text)
        cp = main_part(text)
        self.assertFalse(cp.has_option('probe', 'z_offset'), text)          # the template's -0.03 is out of the way
        self.assertFalse(cp.has_option('extruder', 'pid_kp'), text)
        self.assertIn('#z_offset: -0.03', text)                             # commented out, as SAVE_CONFIG does
        self.assertIn('restore-calibration: the SAVE_CONFIG block', text)   # with its dated note
        self.assertIn('in effect: [probe] z_offset = -0.123', r.stdout)
        self.assertIn('in effect: [extruder] pid_Kp = 25.100, pid_Ki = 2.900, pid_Kd = 55.300', r.stdout)
        self.assertEqual(cp.get('probe', 'speed'), '5')                     # the rest stays as it was

    def test_an_include_inside_the_config_folder_is_resolved_too(self):
        write(self.cur, MAIN.replace('z_offset: -0.03\n', '').replace('[include printer_MCU.cfg]\n',
                                                                     '[include printer_MCU.cfg]\n[include probe.cfg]\n'))
        write(os.path.join(self.cfg, 'probe.cfg'), '[probe]\nz_offset: -0.03\n')
        r = self.sb('restore-calibration', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('#z_offset: -0.03', read(os.path.join(self.cfg, 'probe.cfg')))
        kept = [n for n in os.listdir(self.cfg) if n.startswith('probe.cfg.pre-calrestore-')]
        self.assertEqual(len(kept), 1, os.listdir(self.cfg))
        self.assertIn('in effect: [probe] z_offset = -0.123', r.stdout)

    def test_a_value_set_outside_the_config_folder_fails_and_puts_everything_back(self):
        outside = os.path.join(self.d, 'kit', 'probe.cfg')
        write(outside, '[probe]\nz_offset: -0.03\n')
        main = MAIN.replace('z_offset: -0.03\n', '').replace('[include printer_MCU.cfg]\n',
                                                            '[include printer_MCU.cfg]\n[include %s]\n' % outside)
        write(self.cur, main)
        r = self.sb('restore-calibration', stdin='y\n')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('! [probe] z_offset: the SAVE_CONFIG block has -0.123, but -0.03 is in effect', r.stdout)
        self.assertEqual(read(self.cur), main)                              # nothing changed
        self.assertEqual(read(outside), '[probe]\nz_offset: -0.03\n')
        self.assertEqual([n for n in os.listdir(self.cfg) if 'pre-calrestore' in n], [])


# ---- 2 import and config restore: only a complete save --------------------------------------------------------
class ImportComplete(Base):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.bk, 'FORMAT'), 'arco-unbound-settings 1\n')
        write(os.path.join(self.bk, 'config', 'printer.cfg'), '[include printer_MCU.cfg]\n[printer]\nkinematics: old\n')
        write(os.path.join(self.bk, 'config', 'printer_MCU.cfg'), '[mcu]\nserial: old\n')
        write(os.path.join(self.cfg, 'printer.cfg'), '[include printer_MCU.cfg]\n[printer]\nkinematics: live\n')
        write(os.path.join(self.cfg, 'printer_MCU.cfg'), '[mcu]\nserial: live\n')

    def archive(self, files, cut=None):
        path = os.path.join(self.d, 'arco-user-settings-test.tar.gz')
        with tarfile.open(path, 'w:gz') as tf:
            for name, text in files:
                data = text.encode()
                info = tarfile.TarInfo('./' + name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        if cut:
            size = os.path.getsize(path)
            with open(path, 'r+b') as fh:
                fh.truncate(int(size * cut))
        return path

    def new_files(self, with_mcu=True):
        rnd = random.Random(7)
        big = ''.join(rnd.choice('abcdefghijklmnopqrstuvwxyz0123456789') for _ in range(400000))
        files = [('FORMAT', 'arco-unbound-settings 1\n'),
                 ('config/printer.cfg', '[include printer_MCU.cfg]\n[printer]\nkinematics: new\n')]
        if with_mcu:
            files.append(('config/printer_MCU.cfg', '[mcu]\nserial: new\n# ' + big + '\n'))
        return files

    def assert_old_save(self):
        self.assertIn('kinematics: old', read(os.path.join(self.bk, 'config', 'printer.cfg')))
        self.assertEqual(read(os.path.join(self.bk, 'config', 'printer_MCU.cfg')), '[mcu]\nserial: old\n')
        self.assertEqual([n for n in os.listdir(self.home) if n.startswith(('arco-settings-backup.', '.arco-settings-import'))],
                         [])

    def test_a_cut_off_archive_leaves_the_active_save_alone(self):
        r = self.sb('import', self.archive(self.new_files(), cut=0.6))
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assert_old_save()

    def test_an_archive_whose_printer_cfg_misses_an_include_is_refused(self):
        r = self.sb('import', self.archive(self.new_files(with_mcu=False)))
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('printer_MCU.cfg', r.stdout)
        self.assert_old_save()

    def test_a_complete_archive_replaces_the_save_and_keeps_the_old_one(self):
        r = self.sb('import', self.archive(self.new_files()))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('kinematics: new', read(os.path.join(self.bk, 'config', 'printer.cfg')))
        kept = [n for n in os.listdir(self.home) if n.startswith('arco-settings-backup.replaced-')]
        self.assertEqual(len(kept), 1)
        self.assertIn('kinematics: old', read(os.path.join(self.home, kept[0], 'config', 'printer.cfg')))

    def test_the_config_restore_refuses_a_save_with_a_missing_include(self):
        os.remove(os.path.join(self.bk, 'config', 'printer_MCU.cfg'))
        r = self.sb('restore-settings', stdin='y\n')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('kinematics: live', read(os.path.join(self.cfg, 'printer.cfg')))
        self.assertEqual(read(os.path.join(self.cfg, 'printer_MCU.cfg')), '[mcu]\nserial: live\n')
        self.assertNotIn('configuration restored', r.stdout)
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.cfg)) if n.startswith('config.pre-restore')], [])


# ---- 3 the AMS slot in the toolhead is not taken from an old save ---------------------------------------------
class AmsLoadedSlot(Base):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.bk, 'FORMAT'), 'arco-unbound-settings 1\n')
        write(os.path.join(self.bk, 'config', 'printer.cfg'), '[printer]\nkinematics: corexy\n')
        write(os.path.join(self.bk, 'config', 'variables.cfg'),
              '[Variables]\narco_ams_loaded = 2\nwelcome_seen = 1\n')
        write(os.path.join(self.cfg, 'printer.cfg'), '[printer]\nkinematics: corexy\n')
        self.vars = os.path.join(self.cfg, 'variables.cfg')

    def test_the_slot_this_printer_knows_now_stays(self):
        write(self.vars, '[Variables]\narco_ams_loaded = 1\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.vars)
        self.assertIn('arco_ams_loaded = 1', text)
        self.assertNotIn('arco_ams_loaded = 2', text)
        self.assertIn('welcome_seen = 1', text)                             # the rest comes from the save
        self.assertIn('slot 1, as this printer knows it now, stays', r.stdout)

    def test_without_a_known_slot_the_save_s_one_is_not_taken_over(self):
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.vars)
        # (2026-12-01) unknown, not none: the driver looks at the toolhead sensor at its start
        self.assertIn('arco_ams_loaded = -1', text)
        self.assertNotIn('arco_ams_loaded = 2', text)
        self.assertIn('welcome_seen = 1', text)
        self.assertIn('unload by hand', r.stdout)

    def test_a_live_unknown_stays_unknown(self):
        write(self.vars, '[Variables]\narco_ams_loaded = -1\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.vars)
        self.assertIn('arco_ams_loaded = -1', text)
        self.assertNotIn('arco_ams_loaded = 2', text)

    def test_a_live_none_stays_none(self):
        write(self.vars, '[Variables]\narco_ams_loaded = 0\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.vars)
        self.assertNotIn('arco_ams_loaded', text)                           # the driver reads that as none
        self.assertIn('unload by hand', r.stdout)

    def test_a_save_that_says_unknown_is_not_taken_over_either(self):
        write(os.path.join(self.bk, 'config', 'variables.cfg'), '[Variables]\narco_ams_loaded = -1\n')
        write(self.vars, '[Variables]\narco_ams_loaded = 3\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = read(self.vars)
        self.assertIn('arco_ams_loaded = 3', text)
        self.assertNotIn('arco_ams_loaded = -1', text)


# ---- 4 the Moonraker database: never a file copy of a live database --------------------------------------------
class DatabaseCopy(Base):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.cfg, 'printer.cfg'), '[printer]\n')
        self.live = os.path.join(self.home, 'printer_data', 'database', 'moonraker-sql.db')
        make_db(self.live, 2000)
        self.saved = os.path.join(self.bk, 'system', 'database', 'moonraker-sql.db')
        self.state('moonraker', 'active')
        # a copy cut off half-way through every file of the live database (the audit's interrupted copy)
        fake(self.bin, 'cp', 'last=; for a in "$@"; do last="$a"; done\n/bin/cp "$@" || exit $?\n'
                             'case "$*" in *printer_data/database*)\n'
                             '  find "$last" -type f -name "*.db" | while read -r f; do\n'
                             '    truncate -s $(( $(stat -c %s "$f") / 2 )) "$f"; done;;\nesac\nexit 0')

    def test_a_copy_cut_off_half_way_never_reaches_the_save(self):
        r = self.sb('backup')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(db_state(self.saved), (2000, 'live', 'ok'))
        self.assertIn('online backup', r.stdout)

    def test_moonraker_s_own_backup_is_taken_when_it_answers(self):
        api = os.path.join(self.d, 'api.db')
        make_db(api, 5, tag='api')
        fake(self.bin, 'curl', 'echo "curl $*" >> "$CALLS"\n'
                               'name="$(printf "%s" "$*" | sed -n \'s/.*"filename": "\\([^"]*\\)".*/\\1/p\')"\n'
                               'dir="$HOME/printer_data/backup/database"; mkdir -p "$dir"\n'
                               '/bin/cp "$API_DB" "$dir/$name"\n'
                               'printf \'{"result": {"backup_path": "%s"}}\' "$dir/$name"')
        r = self.sb('backup', API_DB=api)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('/server/database/backup', self.log())
        self.assertEqual(db_state(self.saved), (5, 'api', 'ok'))
        self.assertIn("Moonraker's own backup", r.stdout)
        self.assertEqual(os.listdir(os.path.join(self.home, 'printer_data', 'backup', 'database')), [])

    def test_a_file_that_is_no_sqlite_is_not_copied_while_moonraker_runs(self):
        write(os.path.join(self.bk, 'system', 'database', 'data.mdb'), 'the earlier save\n')
        write(os.path.join(os.path.dirname(self.live), 'data.mdb'), 'in use\n')
        r = self.sb('backup')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(self.bk, 'system', 'database', 'data.mdb')), 'the earlier save\n')
        self.state('moonraker', 'inactive')
        r = self.sb('backup')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(self.bk, 'system', 'database', 'data.mdb')), 'in use\n')


# ---- 5 WiFi: into the file the running system reads -----------------------------------------------------------
class WifiTarget(Base):
    def setUp(self):
        super().setUp()
        write(os.path.join(self.bk, 'system', 'wpa_supplicant.conf'), 'network={\n ssid="saved"\n}\n')
        # an older save, made where the generic file was the one found
        write(os.path.join(self.bk, 'system', 'wpa_supplicant.path'), '/etc/wpa_supplicant/wpa_supplicant.conf\n')
        # root's copy is only logged here: nothing is written under /etc
        fake(self.bin, 'sudo', 'echo "sudo $*" >> "$CALLS"; exit 0')

    def copied_to(self):
        return [l.split()[-1] for l in self.log().splitlines() if l.startswith('sudo cp ')]

    def test_the_running_wlan0_instance_decides(self):
        self.state('wpa_supplicant@wlan0', 'active')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.copied_to(), ['/etc/wpa_supplicant/wpa_supplicant-wlan0.conf'])
        self.assertIn('wpa_supplicant-wlan0.conf', r.stdout)

    def test_another_active_instance_gets_its_own_file(self):
        write(os.path.join(self.units, 'list'), 'wpa_supplicant@wlan1.service loaded active running WPA\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.copied_to(), ['/etc/wpa_supplicant/wpa_supplicant-wlan1.conf'])

    def test_without_an_answer_the_kit_s_standard_file(self):
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.copied_to(), ['/etc/wpa_supplicant/wpa_supplicant-wlan0.conf'])


if __name__ == '__main__':
    unittest.main()
