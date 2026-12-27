"""scripts/beacon_toggle.sh: the printer.cfg edit (run as the script runs it, with this Python), the SAVE_CONFIG
sections of the other probe, and UNBOUND_HOME_IF_NEEDED in Beacon mode. The whole script runs only on a POSIX
system with bash (fake curl / sudo / sleep, no network, no Klipper)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

try:
    import jinja2
except ImportError:                                   # pragma: no cover
    jinja2 = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')
SCRIPT = os.path.join(ROOT, 'scripts', 'beacon_toggle.sh')
TPL = os.path.join(ROOT, 'config', 'templates', 'beacon.cfg.template')
PRINTER_TPL = os.path.join(ROOT, 'config', 'templates', 'printer.cfg.template')
HEADER = '#*# <---------------------- SAVE_CONFIG ---------------------->'
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))


def block(*sections):
    out = ['', HEADER, '#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.', '#*#']
    for i, sec in enumerate(sections):
        if i:
            out.append('#*#')
        out += ['#*# ' + ln if ln else '#*#' for ln in sec]
    return '\n'.join(out) + '\n'


PROBE = ['[probe]', 'z_offset = -0.120']
MESH = ['[bed_mesh default]', 'version = 1', 'points =', '\t0.0, 0.0', '\t0.0, 0.0']
MODEL = ['[beacon model default]', 'model_coef = 1.0, 2.0', 'model_temp = 25.0']


def klipper_view(text):
    """what Klipper's configfile makes of the file: the regular part, and the sections of the SAVE_CONFIG block"""
    pos = text.find(HEADER)
    regular, auto = (text, '') if pos < 0 else (text[:pos], text[pos:])
    corrupt = '\n#*# ' in regular                     # Klipper then drops the whole block
    names = [m.group(1) for m in re.finditer(r'(?m)^#\*# \[([^\]]+)\]', auto)]
    return regular, names, corrupt


class EditPrinter(unittest.TestCase):
    """the Python part of the script, which does all of the printer.cfg surgery"""

    @classmethod
    def setUpClass(cls):
        with open(SCRIPT, encoding='utf-8') as f:
            src = f.read()
        cls.py = re.search(r"<<'PYEOF'\n(.*?)\nPYEOF\n", src, re.S).group(1)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.prog = os.path.join(self.tmp, 'edit.py')
        with open(self.prog, 'w', encoding='utf-8') as f:
            f.write(self.py)
        self.cfg = os.path.join(self.tmp, 'printer.cfg')
        with open(PRINTER_TPL, encoding='utf-8') as f:
            self.base = f.read().rstrip('\n') + '\n'

    def write(self, text):
        with open(self.cfg, 'w', encoding='utf-8', newline='') as f:
            f.write(text)

    def read(self):
        with open(self.cfg, encoding='utf-8', newline='') as f:
            return f.read()

    def run_edit(self, mode):
        r = subprocess.run([sys.executable, '-I', self.prog, self.cfg, mode], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_saved_probe_offset_is_held_while_beacon_is_on(self):
        orig = self.base + block(PROBE, MESH)
        self.write(orig)
        self.run_edit('on')
        regular, names, corrupt = klipper_view(self.read())
        self.assertFalse(corrupt)
        self.assertNotIn('probe', names)                  # Klipper would build [probe] without a pin from it
        self.assertIn('bed_mesh default', names)
        self.assertIn('[include beacon.cfg]', regular)
        self.assertIn('z_offset = -0.120', regular)       # kept, as a comment outside the block
        self.run_edit('off')
        self.assertEqual(self.read(), orig)

    def test_probe_as_the_last_saved_section(self):
        orig = self.base + block(MESH, PROBE)
        self.write(orig)
        self.run_edit('on')
        self.assertNotIn('probe', klipper_view(self.read())[1])
        self.run_edit('off')
        self.assertEqual(self.read(), orig)

    def test_crlf_file_round_trip(self):
        orig = (self.base + block(PROBE, MESH)).replace('\n', '\r\n')
        self.write(orig)
        self.run_edit('on')
        self.assertNotIn('probe', klipper_view(self.read().replace('\r\n', '\n'))[1])
        self.run_edit('off')
        self.assertEqual(self.read(), orig)

    def test_beacon_sections_are_parked_while_the_piezo_probe_is_on(self):
        self.write(self.base + block(PROBE, MESH))
        self.run_edit('on')
        on = self.read()
        # Beacon calibrated meanwhile: SAVE_CONFIG wrote its model into the block
        on = on.rstrip('\n') + '\n' + '\n'.join('#*#' if not ln else '#*# ' + ln for ln in [''] + MODEL) + '\n'
        self.write(on)
        self.run_edit('off')
        regular, names, corrupt = klipper_view(self.read())
        self.assertFalse(corrupt)
        self.assertNotIn('beacon model default', names)   # no [beacon] for it to belong to any more
        self.assertIn('probe', names)
        self.run_edit('on')
        self.assertEqual(self.read(), on)                 # back where it was, the piezo [probe] held again

    def test_a_newer_saved_value_wins(self):
        self.write(self.base + block(PROBE, MESH))
        self.run_edit('on')
        text = self.read().replace('#*# [bed_mesh default]', '#*# [probe]\n#*# z_offset = -0.300\n#*#\n'
                                   '#*# [bed_mesh default]')
        self.write(text)
        self.run_edit('off')
        out = self.read()
        self.assertIn('z_offset = -0.300', out)
        self.assertNotIn('z_offset = -0.120', out)
        self.assertEqual(klipper_view(out)[1].count('probe'), 1)

    def test_no_save_config_block_is_left_alone(self):
        self.write(self.base)
        self.run_edit('on')
        self.assertNotIn(HEADER, self.read())
        self.run_edit('off')
        self.assertEqual(self.read(), self.base)


class Template(unittest.TestCase):
    def setUp(self):
        with open(TPL, encoding='utf-8') as f:
            self.text = f.read()

    def test_home_macro_is_defined_in_beacon_mode(self):
        m = re.search(r'(?ms)^# >>> home-if-needed >>>.*?^# <<< home-if-needed <<<$', self.text)
        self.assertIsNotNone(m)
        self.assertIn('[gcode_macro UNBOUND_HOME_IF_NEEDED]', m.group(0))
        self.assertIn('[gcode_macro ARCO_HOME_IF_NEEDED]', m.group(0))

    def test_beacon_macros_refuse_in_a_print(self):
        for name in ('BEACON_CAL', 'BEACON_MESH'):
            body = self.text.split('[gcode_macro %s]' % name, 1)[1].split('gcode:', 1)[1]
            first = next(ln.split(';')[0].strip() for ln in body.splitlines()
                         if ln.strip() and not ln.strip().startswith(('#', '{%')))
            self.assertEqual(first, '_UNBOUND_NOT_IN_PRINT NAME=%s' % name)

    def test_credit_is_neutral(self):
        self.assertIn('Based on a community configuration shared with this project', self.text)

    @unittest.skipIf(jinja2 is None, 'jinja2 missing')
    def test_home_macro_refuses_a_z_home_in_a_pause(self):
        body = self.text.split('[gcode_macro UNBOUND_HOME_IF_NEEDED]', 1)[1].split('gcode:', 1)[1]
        body = body.split('\n[', 1)[0].split('\n# ', 1)[0]
        env = jinja2.Environment('{%', '%}', '{', '}')

        def refuse(msg):
            raise RuntimeError(msg)

        def run(homed, paused):
            out = env.from_string(body).render(printer={'toolhead': {'homed_axes': homed},
                                                        'pause_resume': {'is_paused': paused}},
                                               action_raise_error=refuse)
            return [ln.strip() for ln in out.splitlines() if ln.strip()]
        self.assertEqual(run('', False), ['G28'])
        self.assertEqual(run('z', False), ['G28 X Y'])
        self.assertEqual(run('xz', True), ['G28  Y'])         # X/Y may home in a pause
        self.assertTrue(run('xyz', True)[0].startswith('RESPOND'))
        with self.assertRaises(RuntimeError):
            run('xy', True)


FAKES = {
    'curl': '#!/bin/bash\necho \'{"result":{"state":"ready"}}\'\n',
    'sudo': '#!/bin/bash\nexit 0\n',
    'sleep': '#!/bin/bash\nexit 0\n',
}


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash and python3')
class WholeScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        d = {k: os.path.join(self.tmp, k) for k in ('home', 'cfg', 'bin')}
        for p in d.values():
            os.makedirs(p)
        extras = os.path.join(self.tmp, 'klipper', 'klippy', 'extras')
        os.makedirs(extras)
        open(os.path.join(extras, 'beacon.py'), 'w').close()
        for name, body in FAKES.items():
            p = os.path.join(d['bin'], name)
            with open(p, 'w') as f:
                f.write(body)
            os.chmod(p, 0o755)
        self.cfg = d['cfg']
        self.env = dict(os.environ, HOME=d['home'], ARCO_CONFIG=d['cfg'],
                        KLIPPER_DIR=os.path.join(self.tmp, 'klipper'),
                        BEACON_SERIAL='/dev/serial/by-id/usb-Beacon_test',
                        PATH=d['bin'] + os.pathsep + os.environ['PATH'])
        with open(PRINTER_TPL, encoding='utf-8') as f:
            self.orig = f.read().rstrip('\n') + '\n' + block(PROBE, MESH)
        with open(os.path.join(self.cfg, 'printer.cfg'), 'w', encoding='utf-8') as f:
            f.write(self.orig)
        with open(os.path.join(self.cfg, '.beacon-mode'), 'w') as f:
            f.write('beacon mode enabled\n')                # reapply: `on` without its questions

    def sh(self, *args):
        r = subprocess.run(['bash', SCRIPT] + list(args), env=self.env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def read(self, name):
        with open(os.path.join(self.cfg, name), encoding='utf-8') as f:
            return f.read()

    def test_on_and_off_round_trip(self):
        self.sh('reapply')
        self.assertNotIn('probe', klipper_view(self.read('printer.cfg'))[1])
        self.assertIn('[gcode_macro UNBOUND_HOME_IF_NEEDED]', self.read('beacon.cfg'))
        self.sh('off')
        self.assertEqual(self.read('printer.cfg'), self.orig)

    def test_an_older_beacon_cfg_gets_the_home_macro_once(self):
        with open(TPL, encoding='utf-8') as f:
            old = f.read().split('# >>> home-if-needed >>>')[0]
        with open(os.path.join(self.cfg, 'beacon.cfg'), 'w', encoding='utf-8') as f:
            f.write(old)
        self.sh('reapply')
        self.assertEqual(self.read('beacon.cfg').count('[gcode_macro UNBOUND_HOME_IF_NEEDED]'), 1)
        self.sh('off')
        with open(os.path.join(self.cfg, '.beacon-mode'), 'w') as f:
            f.write('again\n')
        self.sh('reapply')
        self.assertEqual(self.read('beacon.cfg').count('[gcode_macro UNBOUND_HOME_IF_NEEDED]'), 1)


if __name__ == '__main__':
    unittest.main()
