# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Audit 5, system area (2026-12-14):

  S5-1  klippy-extras/gcode_shell_command.py: output split inside a UTF-8 character no longer raises in the
        reactor's fd callback (that shuts Klipper down); nothing else can raise out of it either.
  S5-2  scripts/beacon_toggle.sh off: refused during a print; rolled back to Beacon mode when Klipper does not
        come up.
  S5-3  scripts/support-bundle.sh: refuses by itself during a print (RUN_SHELL_COMMAND CMD=arco_support skipped
        the macro's check); README.txt says what is not blanked (S5-4).
  S5-6  scripts/net-menu.sh: no display restart during a firmware flash; no avahi install during a print.

The S5-1 tests run anywhere. The shell tests need bash and GNU tools (WSL:
`python3 -m unittest test_system_audit5_fix` from tests/)."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
POSIX = os.name == 'posix' and shutil.which('bash')
EM_DASH = '—'.encode('utf-8')                     # three bytes


def load_shell_command():
    spec = importlib.util.spec_from_file_location(
        'gcode_shell_command_audit5', os.path.join(ROOT, 'klippy-extras', 'gcode_shell_command.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeGcode:
    def __init__(self, fail=False):
        self.out, self.fail = [], fail

    def respond_info(self, s):
        if self.fail:
            raise RuntimeError('respond_info failed')
        self.out.append(s)

    def error(self, msg):
        return RuntimeError(msg)


def bare(m, gcode):
    sc = m.ShellCommand.__new__(m.ShellCommand)
    sc.name, sc.gcode, sc.partial_output, sc.proc_fd = 'test', gcode, '', None
    if hasattr(m.ShellCommand, '_new_decoder'):           # absent in the unfixed file (the tests then fail on it)
        sc.decoder = m.ShellCommand._new_decoder()
    return sc


class ShellCommandOutput(unittest.TestCase):
    """S5-1"""

    def setUp(self):
        self.m = load_shell_command()
        self.r, self.w = os.pipe()

    def tearDown(self):
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass

    def test_character_split_across_two_reads(self):
        g = FakeGcode()
        sc = bare(self.m, g)
        sc.proc_fd = self.r
        os.write(self.w, b'abc ' + EM_DASH[:2])          # the read ends inside the dash
        sc._process_output(0.0)                          # raised UnicodeDecodeError before
        os.write(self.w, EM_DASH[2:] + b' def\n')
        sc._process_output(0.0)
        self.assertEqual(''.join(g.out), 'abc — def\n')

    def test_invalid_bytes_are_replaced(self):
        g = FakeGcode()
        sc = bare(self.m, g)
        sc.proc_fd = self.r
        os.write(self.w, b'bad \xff byte\n')
        sc._process_output(0.0)
        self.assertEqual(g.out, ['bad � byte\n'])

    def test_nothing_leaves_the_callback(self):
        sc = bare(self.m, FakeGcode(fail=True))
        sc.proc_fd = self.r
        os.write(self.w, b'line\n')
        sc._process_output(0.0)                          # respond_info raising is logged, not raised
        os.close(self.r)
        sc._process_output(0.0)                          # a closed fd (OSError) as well

    def test_whole_run_flushes_an_unfinished_character(self):
        m = self.m

        class Reactor:
            fd_cb = None

            def monotonic(self):
                return 0.0

            def register_fd(self, fd, cb):
                Reactor.fd_cb = cb
                return fd

            def unregister_fd(self, hdl):
                Reactor.fd_cb = None

            def pause(self, t):
                if Reactor.fd_cb:
                    Reactor.fd_cb(t)                     # blocking read: data first, then b'' at the end
                return t

        class Printer:
            def get_reactor(self):
                return Reactor()

        class Params(dict):
            pass

        g = FakeGcode()
        sc = bare(m, g)
        sc.printer, sc.timeout, sc.verbose = Printer(), 1e9, True
        sc.command = [sys.executable, '-c',
                      'import sys; sys.stdout.buffer.write(b"one\\ntwo \\xe2\\x80"); sys.stdout.flush()']
        sc.cmd_RUN_SHELL_COMMAND(Params())
        text = ''.join(g.out)
        self.assertIn('one\n', text)
        self.assertIn('two �', text)
        self.assertIn('Command {test} finished', text)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.calls = os.path.join(self.d, 'calls.log')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, path, text, mode=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', newline='\n') as fh:
            fh.write(text)
        if mode:
            os.chmod(path, mode)

    def read(self, path):
        with open(path) as fh:
            return fh.read()

    def fake(self, name, body):
        self.write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def fake_curl(self, print_state, klipper_state='ready'):
        # print_stats -> print_state ('' = no answer); printer/info -> klipper_state; everything else answers
        self.fake('curl', '''echo "curl $*" >> "%s"
case "$*" in
  *print_stats*) [ -n "%s" ] || exit 7; echo '{"result":{"status":{"print_stats":{"state":"%s"}}}}';;
  *printer/info*) echo '{"result":{"state":"%s","state_message":"test"}}';;
  *@-*) cat >/dev/null; echo '{}';;
  *) echo '{}';;
esac''' % (self.calls, print_state, print_state, klipper_state))

    def calls_text(self):
        return self.read(self.calls) if os.path.exists(self.calls) else ''

    def run_bash(self, args, stdin='', **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), HOME=self.d)
        e.pop('SUDO_USER', None)
        e.update(env)
        return subprocess.run(['bash'] + list(args), input=stdin, env=e, capture_output=True, text=True)


ON_STATE = '[printer]\nkinematics: corexy\n\n[include beacon.cfg]\n'


class BeaconOff(Tmp):
    """S5-2"""

    def setUp(self):
        super().setUp()
        self.cfg = os.path.join(self.d, 'config')
        self.printer = os.path.join(self.cfg, 'printer.cfg')
        self.marker = os.path.join(self.cfg, '.beacon-mode')
        self.write(self.printer, ON_STATE)
        self.write(self.marker, 'beacon mode enabled\n')
        self.fake('sudo', 'echo "sudo $*" >> "%s"' % self.calls)

    def off(self):
        return self.run_bash([os.path.join(SCRIPTS, 'beacon_toggle.sh'), 'off'], ARCO_CONFIG=self.cfg)

    def test_refused_while_printing(self):
        for st in ('printing', 'paused'):
            self.fake_curl(st)
            r = self.off()
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn('a print is running or paused', r.stdout)
            self.assertEqual(self.read(self.printer), ON_STATE)
            self.assertTrue(os.path.exists(self.marker))
            self.assertNotIn('FIRMWARE_RESTART', self.calls_text())

    def test_rolled_back_when_klipper_does_not_come_up(self):
        self.fake_curl('standby', klipper_state='error')
        r = self.off()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Rolling back to Beacon mode', r.stdout)
        self.assertEqual(self.read(self.printer), ON_STATE)
        self.assertTrue(os.path.exists(self.marker))

    def test_switches_off_when_idle(self):
        self.fake_curl('standby')
        r = self.off()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('[include beacon.cfg]', self.read(self.printer))
        self.assertFalse(os.path.exists(self.marker))


class SupportBundle(Tmp):
    """S5-3, S5-4"""

    def bundle(self):
        out = os.path.join(self.d, 'out', 'arco-support.tar.gz')
        os.makedirs(os.path.dirname(out), exist_ok=True)
        os.makedirs(os.path.join(self.d, 'printer_data', 'config'), exist_ok=True)
        r = self.run_bash([os.path.join(SCRIPTS, 'support-bundle.sh')], ARCO_SUPPORT_OUT=out,
                          ARCO_MOONRAKER='http://127.0.0.1:7125')
        return r, out

    def test_refused_while_printing(self):
        for st in ('printing', 'paused'):
            self.fake_curl(st)
            r, out = self.bundle()
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn('packing the support bundle would disturb the print', r.stdout)
            self.assertFalse(os.path.exists(out))

    def test_built_when_moonraker_does_not_answer_and_says_what_stays_in(self):
        self.fake_curl('')
        r, out = self.bundle()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(out))
        self.assertIn('Not blanked', r.stdout)
        x = os.path.join(self.d, 'x')
        os.makedirs(x)
        subprocess.run(['tar', '-xzf', out, '-C', x], check=True)
        readme = self.read(os.path.join(x, 'arco-support', 'README.txt'))
        self.assertIn('NOT blanked: the name of your Wi-Fi network', readme)
        self.assertIn('local IP addresses', readme)


class NetMenu(Tmp):
    """S5-6"""

    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.d, 'display-flash.state')
        self.lock = os.path.join(self.d, 'mcu.lock')
        # the display service answers "active"; restarts are recorded
        self.fake('systemctl', 'echo "systemctl $*" >> "%s"; exit 0' % self.calls)
        self.fake('sudo', 'echo "sudo $*" >> "%s"; shift 2; exec env "$@"' % self.calls)

    def run_menu(self, args, stdin='', pre=''):
        script = os.path.join(SCRIPTS, 'net-menu.sh')
        return self.run_bash(['-c', pre + 'bash "$0" "$@"', script] + args, stdin=stdin,
                             ARCO_DISPLAY_FLASH_STATE=self.state, ARCO_MCU_LOCKS=self.lock)

    def restarted(self):
        return 'restart arcoscreen' in self.calls_text()

    def test_name_restarts_the_display_when_nothing_flashes(self):
        self.fake_curl('standby')
        r = self.run_menu(['name', 'Test Arco'], stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.restarted(), r.stdout)

    def test_no_display_restart_during_the_display_flash(self):
        self.fake_curl('standby')
        self.write(self.state, 'running 0.6.12\n')
        r = self.run_menu(['name', 'Test Arco'], stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('the display firmware is being written', r.stdout)
        self.assertFalse(self.restarted(), self.calls_text())
        self.assertIn('server/database/item', self.calls_text())       # the name itself is stored

    def test_no_display_restart_during_an_mcu_flash(self):
        if not shutil.which('flock'):
            self.skipTest('needs flock')
        self.fake_curl('standby')
        self.write(self.lock, '')
        r = self.run_menu(['name', 'Test Arco'], stdin='y\n', pre='exec 9>"$ARCO_MCU_LOCKS"; flock -x 9; ')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('an MCU firmware flash is running', r.stdout)
        self.assertFalse(self.restarted(), self.calls_text())

    def test_avahi_install_refused_while_printing(self):
        self.fake_curl('printing')
        r = self.run_menu(['avahi', 'install'], stdin='y\n')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('A print is running or paused', r.stdout)
        self.assertNotIn('arco-mdns.sh install', self.calls_text())


class MenuSaysSo(unittest.TestCase):
    """S5-2: the menu warns before either direction when a print runs"""

    def test_a_beacon_checks_the_print(self):
        with open(os.path.join(SCRIPTS, '_arco-lib.sh'), encoding='utf-8') as fh:
            text = fh.read()
        body = text[text.index('a_beacon(){'):]
        body = body[:body.index('\n}\n')]
        self.assertIn('is_printing', body)


if __name__ == '__main__':
    unittest.main()
