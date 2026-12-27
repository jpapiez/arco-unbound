"""Audit 2026-11-26, rest (P7/S12, S9, U13), changed 2026-11-27:
  system/arcoscreen.service + arcoscreen/__main__.py   the display log rotates itself, a crash loop retries slowly
  scripts/optimize-boot.sh                              an old oversized log is cut once
  scripts/beacon_toggle.sh, scripts/sensorless_toggle.sh   printer.cfg is replaced atomically, never in place
  selfflash/install-unbound.sh                          the no-Wi-Fi question names the display, not only a phone
The printer.cfg edits run as the scripts run them (the heredoc Python, with this Python)."""
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

UNIT = os.path.join(ROOT, 'system', 'arcoscreen.service')
OPT = os.path.join(ROOT, 'scripts', 'optimize-boot.sh')
BEACON = os.path.join(ROOT, 'scripts', 'beacon_toggle.sh')
SENSORLESS = os.path.join(ROOT, 'scripts', 'sensorless_toggle.sh')
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
PRINTER_TPL = os.path.join(ROOT, 'config', 'templates', 'printer.cfg.template')
POSIX = os.name == 'posix'


def read(p):
    with open(p, encoding='utf-8', newline='') as f:
        return f.read()


def unit_sections(text):
    out, cur = {}, None
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        m = re.match(r'^\[(\w+)\]$', s)
        if m:
            cur = out.setdefault(m.group(1), {})
            continue
        k, _, v = s.partition('=')
        cur.setdefault(k, []).append(v)
    return out


class UnitFile(unittest.TestCase):
    def setUp(self):
        self.u = unit_sections(read(UNIT))

    def test_crash_loop_retries_slowly_and_never_gives_up(self):
        self.assertEqual(self.u['Unit'].get('StartLimitIntervalSec'), ['0'])   # in [Unit], where systemd reads it
        self.assertNotIn('StartLimitIntervalSec', self.u['Service'])
        self.assertEqual(self.u['Service']['Restart'], ['always'])
        self.assertGreaterEqual(int(self.u['Service']['RestartSec'][0]), 5)
        for key in ('RestartSteps', 'RestartMaxDelaySec'):                    # systemd 254+, Bookworm has 252
            self.assertNotIn(key, self.u['Service'])

    def test_no_unbounded_append_and_the_log_is_named(self):
        text = read(UNIT)
        self.assertNotIn('append:', text)
        self.assertEqual(self.u['Service']['StandardOutput'], ['journal'])
        self.assertEqual(self.u['Service']['StandardError'], ['journal'])
        self.assertIn('ARCOSCREEN_LOG=/home/mks/arcoscreen.log', self.u['Service']['Environment'])

    def test_unit_file_keeps_lf(self):
        self.assertNotIn('\r', read(UNIT))


class LogRotation(unittest.TestCase):
    def setUp(self):
        from arcoscreen import __main__ as m
        self.m = m
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'arcoscreen.log')
        root = logging.getLogger()
        self.old_level, self.old_handlers, self.old_hook = root.level, list(root.handlers), sys.excepthook

    def tearDown(self):
        root = logging.getLogger()
        for h in list(root.handlers):
            if h not in self.old_handlers:
                root.removeHandler(h)
                h.close()
        root.setLevel(self.old_level)
        sys.excepthook = self.old_hook

    def test_the_log_rotates_and_stays_bounded(self):
        h = self.m.setup_logging(False, self.path, max_bytes=2000, backups=2)
        self.assertIsNotNone(h)
        lg = logging.getLogger('arcoscreen.test')
        for i in range(400):
            lg.info('line %04d %s', i, 'x' * 40)
        h.flush()
        names = sorted(os.listdir(self.tmp))
        self.assertEqual(names, ['arcoscreen.log', 'arcoscreen.log.1', 'arcoscreen.log.2'])
        for n in names:
            self.assertLessEqual(os.path.getsize(os.path.join(self.tmp, n)), 2000)
        self.assertIn('line 0399', read(self.path))

    def test_an_old_oversized_log_is_cut_before_the_first_rollover(self):
        with open(self.path, 'w', encoding='utf-8', newline='') as f:
            for i in range(2000):
                f.write('old line %05d\n' % i)                   # 15 bytes each, 30 kB
        h = self.m.setup_logging(False, self.path, max_bytes=1000, backups=3)
        logging.getLogger('arcoscreen.test').info('new')
        h.flush()
        total = sum(os.path.getsize(os.path.join(self.tmp, n)) for n in os.listdir(self.tmp))
        self.assertLess(total, 3000)
        kept = read(self.path + '.1') if os.path.exists(self.path + '.1') else read(self.path)
        self.assertTrue(kept.startswith('old line '))           # starts on a whole line
        self.assertIn('old line 01999', kept)

    def test_a_crash_traceback_lands_in_the_file(self):
        h = self.m.setup_logging(False, self.path)
        try:
            raise RuntimeError('boom 2026')
        except RuntimeError:
            info = sys.exc_info()
        devnull = open(os.devnull, 'w')
        self.addCleanup(devnull.close)
        old_err, sys.stderr = sys.stderr, devnull
        try:
            sys.excepthook(*info)
        finally:
            sys.stderr = old_err
        h.flush()
        text = read(self.path)
        self.assertIn('arcoscreen crashed', text)
        self.assertIn('RuntimeError: boom 2026', text)

    def test_without_a_path_it_logs_to_stderr_as_before(self):
        self.assertIsNone(self.m.setup_logging(False, None))
        self.assertFalse(os.listdir(self.tmp))


class OptimizeBootCutsTheOldLog(unittest.TestCase):
    def test_cut_once_in_place(self):
        text = read(OPT)
        block = text[text.index('_ASLOG="$AHOME/arcoscreen.log"'):]
        block = block[:block.index('_uid="$(id -u "$AUSER")"')]
        self.assertIn('-gt 2097152', block)
        self.assertIn('tail -c 1048576 "$_ASLOG"', block)
        self.assertIn('mv -f "$_ast" "$_ASLOG.1"', block)
        self.assertIn('as_owner truncate -s 0 "$_ASLOG"', block)  # emptied in place: an old writer appends
        self.assertIn('mktemp', block)


def heredoc(script):
    return re.search(r"<<'PYEOF'\n(.*?)\nPYEOF\n", read(script), re.S).group(1)


# Runs the heredoc program with one os function made to fail, as a full disk or an I/O error would.
WRAP = r'''
import os, sys
prog, what = sys.argv[1], sys.argv[2]
sys.argv = [prog] + sys.argv[3:]
def boom(*a, **k):
    raise OSError(5, "simulated failure")
setattr(os, what, boom)
code = open(prog, encoding="utf-8").read()
exec(compile(code, prog, "exec"), {"__name__": "__main__"})
'''


class SafeWrite(object):
    SCRIPT = None
    MODE = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.prog = os.path.join(self.tmp, 'edit.py')
        with open(self.prog, 'w', encoding='utf-8') as f:
            f.write(heredoc(self.SCRIPT))
        self.wrap = os.path.join(self.tmp, 'wrap.py')
        with open(self.wrap, 'w', encoding='utf-8') as f:
            f.write(WRAP)
        self.cfg = os.path.join(self.tmp, 'printer.cfg')
        self.orig = self.content().replace('\n', '\r\n').encode('utf-8')   # the factory config is CRLF
        with open(self.cfg, 'wb') as f:
            f.write(self.orig)
        os.chmod(self.cfg, 0o640)

    def raw(self):
        with open(self.cfg, 'rb') as f:
            return f.read()

    def leftovers(self):
        return [n for n in os.listdir(self.tmp) if n.endswith('.tmp')]

    def run_failing(self, what):
        r = subprocess.run([sys.executable, '-I', self.wrap, self.prog, what, self.cfg, self.MODE],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('simulated failure', r.stderr)
        self.assertEqual(self.raw(), self.orig)                 # the old printer.cfg is intact
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_rename_leaves_printer_cfg_intact(self):
        self.run_failing('replace')

    def test_a_failed_temp_write_leaves_printer_cfg_intact(self):
        self.run_failing('fsync')

    def test_success_keeps_line_endings_and_mode(self):
        r = subprocess.run([sys.executable, '-I', self.prog, self.cfg, self.MODE], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        new = self.raw()
        self.assertNotEqual(new, self.orig)
        self.assertEqual(new.count(b'\n'), new.count(b'\r\n'))  # still CRLF throughout
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(self.cfg).st_mode), 0o640)
        self.assertEqual(self.leftovers(), [])
        self.check_backup()

    def check_backup(self):
        pass


class BeaconSafeWrite(SafeWrite, unittest.TestCase):
    SCRIPT = BEACON
    MODE = 'on'

    def content(self):
        return read(PRINTER_TPL).replace('\r\n', '\n').rstrip('\n') + '\n'

    def check_backup(self):
        bak = self.cfg + '.beacon.bak'
        with open(bak, 'rb') as f:
            self.assertEqual(f.read(), self.orig)               # the version before the change
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(bak).st_mode), 0o640)


class SensorlessSafeWrite(SafeWrite, unittest.TestCase):
    SCRIPT = SENSORLESS
    MODE = 'off'

    def content(self):
        return ('[stepper_x]\n#:sl:endstop_pin: ^PA1\nposition_endstop: 0\n'
                '[include sensorless.cfg]   #:sl+\n')

    def check_backup(self):
        self.assertEqual(self.raw(), b'[stepper_x]\r\nendstop_pin: ^PA1\r\nposition_endstop: 0\r\n')


class TogglesWriteNoMoreInPlace(unittest.TestCase):
    def test_no_in_place_write_and_no_plain_cp_restore(self):
        for p in (BEACON, SENSORLESS):
            text = read(p)
            py = heredoc(p)
            self.assertNotRegex(py, r'open\(path, "w"')
            self.assertIn('os.replace(tmp, path)', py)
            self.assertIn('newline=""', py)
            self.assertNotRegex(text, r'\ncp[^\n]*"\$PRINTER"\n')
            self.assertNotRegex(text, r'cp -f "\$[^"]+" "\$PRINTER"')
            self.assertIn('put_cfg()', text)
            self.assertNotIn('\r', text)


class InstallerWifiQuestion(unittest.TestCase):
    def test_the_question_names_the_display(self):
        text = read(INSTALLER)
        fn = text[text.index('use_portal_or_die(){'):]
        fn = fn[:fn.index('\n}\n')]
        self.assertNotIn('on first boot from a phone instead', fn)
        q = ' '.join(re.findall(r'q="(?:\$q )?([^"]*)"', fn))
        self.assertIn("printer's display", q)
        self.assertIn('only if the display does not work', q)


if __name__ == '__main__':
    unittest.main()
