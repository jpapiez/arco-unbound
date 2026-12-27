"""Shell commands stay out of a print (2026-11-27).

RUN_SHELL_COMMAND holds Klipper's G-code lock until the child process ends, so a macro that runs one in a
print stops the print file from being read and the head stands still on the part. Every macro in AddOn.cfg
and in the theme macros that runs a shell command therefore refuses while a print is printing or paused, and
its Mainsail / Fluidd button is idle only.

The SSH menu's "all optional macros off" asks first, because the print start macro of the kit's slicer
profiles lives in AddOn.cfg; addon-toggle.sh off says so.

The macro tests need jinja2, the shell tests bash on a POSIX system
(WSL: python3 -m unittest tests.test_print_lock)."""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest

try:
    import jinja2
except ImportError:                                   # pragma: no cover - the test venv has it
    jinja2 = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, 'config', 'templates', 'AddOn.cfg.template')
THEME = os.path.join(ROOT, 'theme', 'mainsail', 'unbound-theme-macros.cfg')
GROUPS = os.path.join(ROOT, 'scripts', 'apply-macro-groups.py')
LIB = os.path.join(ROOT, 'scripts', '_arco-lib.sh')
TOGGLE = os.path.join(ROOT, 'scripts', 'addon-toggle.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))

LOCKED = ('UNBOUND_UPDATE_CHECK', 'UNBOUND_UPDATE', 'UNBOUND_SUPPORT', 'SWITCH_THEME')
IDLE = ('standby', 'complete', 'cancelled', 'error')


def macros(path):
    """{name: gcode template text} from the [gcode_macro ...] sections of one config file"""
    out, name, body = {}, None, None
    with open(path, encoding='utf-8') as f:
        for line in f:
            m = re.match(r'^\[gcode_macro (\S+)\]', line)
            if m or line.startswith('['):
                if name and body is not None:
                    out[name] = ''.join(body)
                name, body = (m.group(1) if m else None), None
                continue
            if name and line.startswith('gcode:'):
                body = []
            elif body is not None:
                if line.strip() and not line[0].isspace():     # the next option of the section ends the gcode
                    out[name], body = ''.join(body), None
                    name = None
                else:
                    body.append(line[4:] if line.startswith('    ') else line)
    if name and body is not None:
        out[name] = ''.join(body)
    return out


def all_macros():
    out = dict(macros(TEMPLATE))
    out.update(macros(THEME))
    return out


def shell_macros():
    return sorted(n for n, body in all_macros().items() if 'RUN_SHELL_COMMAND' in body)


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


class Inventory(unittest.TestCase):
    def test_the_shell_macros_are_the_known_ones(self):
        """a new macro that runs a shell command has to be added to LOCKED (and so get the lock)"""
        self.assertEqual(shell_macros(), sorted(LOCKED))


@unittest.skipIf(jinja2 is None, 'jinja2 missing')
class ShellMacrosRefuseInAPrint(unittest.TestCase):
    def setUp(self):
        self.env = jinja2.Environment('{%', '%}', '{', '}')
        self.m = all_macros()

    def render(self, name, state):
        printer = {'print_stats': {'state': state}}
        text = self.env.from_string(self.m[name]).render(params={}, printer=printer, action_raise_error=refuse,
                                                   action_respond_info=lambda msg: "")
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]

    def test_refuses_while_printing_and_paused(self):
        for name in shell_macros():
            for state in ('printing', 'paused'):
                with self.subTest(macro=name, state=state):
                    with self.assertRaises(Refused) as e:
                        self.render(name, state)
                    self.assertIn('%s: refusing while a print is %s.' % (name, state)
                                  if name != 'UNBOUND_SUPPORT' else
                                  '%s: refusing while a print is %s -' % (name, state), str(e.exception))
                    self.assertIn('Run it from an idle printer.', str(e.exception))

    def test_runs_when_idle(self):
        for name in shell_macros():
            for state in IDLE:
                with self.subTest(macro=name, state=state):
                    out = self.render(name, state)
                    self.assertTrue(any(ln.startswith('RUN_SHELL_COMMAND ') for ln in out), out)

    def test_the_three_named_ones(self):
        """the three that could be started from Mainsail during a print before 2026-11-27"""
        for name, cmd in (('UNBOUND_UPDATE_CHECK', 'RUN_SHELL_COMMAND CMD=arco_selfupdate PARAMS="check"'),
                          ('UNBOUND_SUPPORT', 'RUN_SHELL_COMMAND CMD=arco_support'),
                          ('SWITCH_THEME', 'RUN_SHELL_COMMAND CMD=switch_theme PARAMS=next')):
            for state in ('printing', 'paused'):
                with self.assertRaises(Refused):
                    self.render(name, state)
            self.assertIn(cmd, self.render(name, 'standby'))


class ButtonsAreIdleOnly(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('apply_macro_groups', GROUPS)
        self.g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.g)

    def test_every_shell_macro_button_is_idle_only(self):
        cls = {m: c for _, members in self.g.GROUPS for m, c in members}
        for name in shell_macros():
            with self.subTest(macro=name):
                self.assertIn(name, cls)
                self.assertEqual(cls[name], self.g.I)
                self.assertEqual(self.g.FLAGS[cls[name]], (False, False))


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class AllOffAsksFirst(unittest.TestCase):
    """menu entry 4, key f: switches off only on an explicit y"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.log = os.path.join(self.d, 'calls')
        write(os.path.join(self.d, 'addon-toggle.sh'), 'echo "$*" >> "%s"\n' % self.log, 0o755)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def menu(self, answers):
        env = dict(os.environ, DIR=self.d)
        r = subprocess.run(['bash', '-c', 'source "$1"; DIR="$2"; a_addon', '_', LIB, self.d], env=env,
                           input=answers, capture_output=True, text=True, timeout=30)
        calls = read(self.log).split() if os.path.exists(self.log) else []
        return r.stdout, calls

    def test_no_answer_or_no_leaves_it_on(self):
        for answers in ('f\n\n', 'f\nn\n', 'f\nN\n', 'f\nno\n', 'F\n\n', 'f\n'):
            with self.subTest(answers=answers):
                if os.path.exists(self.log):
                    os.remove(self.log)
                out, calls = self.menu(answers)
                self.assertNotIn('off', calls)
                self.assertIn('[y/N]', out)
                self.assertIn('G30', out)
                self.assertIn('(unchanged)', out)

    def test_yes_switches_off(self):
        for answers in ('f\ny\n', 'F\nY\n'):
            with self.subTest(answers=answers):
                if os.path.exists(self.log):
                    os.remove(self.log)
                out, calls = self.menu(answers)
                self.assertEqual(calls, ['status', 'off'])

    def test_on_does_not_ask(self):
        out, calls = self.menu('o\n')
        self.assertEqual(calls, ['status', 'on'])
        self.assertNotIn('[y/N]', out)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class ToggleOffWarns(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfg = os.path.join(self.d, 'printer_data', 'config', 'printer.cfg')
        write(self.cfg, '[include unbound_macro.cfg]\n[include AddOn.cfg]\n')
        write(os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg'), '[respond]\n')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_toggle(self, arg):
        env = dict(os.environ, HOME=self.d)
        return subprocess.run(['bash', TOGGLE, arg], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def test_off_switches_off_and_warns_without_asking(self):
        r = self.run_toggle('off')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('# [include AddOn.cfg]', read(self.cfg))
        self.assertIn('AddOn.cfg: OFF', r.stdout)
        self.assertIn('WARNING: the bed mesh step', r.stdout)
        self.assertIn('G30', r.stdout)

    def test_on_and_status_do_not_warn(self):
        for arg in ('status', 'on'):
            self.assertNotIn('WARNING', self.run_toggle(arg).stdout)


if __name__ == '__main__':
    unittest.main()
