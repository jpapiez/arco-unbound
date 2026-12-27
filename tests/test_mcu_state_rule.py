"""_arco-lib.sh mcu_state: the one MCU firmware rule the menu shares with the display.

  same version as the host Klipper     -> CURRENT
  another version, v0.13 or later      -> DIFFERENT (works, flashing recommended)
  older than v0.13                     -> OLD (must be flashed)
  not readable                         -> UNKNOWN

Runs bash + python3 with a stand-in for Moonraker (a sitecustomize that replaces urlopen), so it needs a
POSIX system (WSL: python3 -m unittest tests.test_mcu_state_rule)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, 'scripts', '_arco-lib.sh')
MENU = os.path.join(ROOT, 'scripts', 'unbound_setup.sh')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('python3')

HOST = 'v0.14.0-12-gabcdef01'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class McuStateRule(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def state(self, host, mcus, info_fails=False, down=False):
        srv = os.path.join(self.d, 'srv')
        info = {'result': {'software_version': host, 'state': 'ready'}}
        write(os.path.join(srv, 'info'), 'BROKEN' if info_fails else json.dumps(info))
        write(os.path.join(srv, 'list'), json.dumps({'result': {'objects': ['toolhead'] + list(mcus)}}))
        write(os.path.join(srv, 'query'),
              json.dumps({'result': {'status': {n: {'mcu_version': v} for n, v in mcus.items()}}}))
        site = os.path.join(self.d, 'site')
        write(os.path.join(site, 'sitecustomize.py'),
              'import io, os, urllib.request\n'
              'S = %r\n'
              'DOWN = %r\n'
              'def fake(url, timeout=None):\n'
              '    if DOWN:\n'
              '        raise OSError("connection refused")\n'
              '    u = url if isinstance(url, str) else url.full_url\n'
              '    name = "info" if "/printer/info" in u else ("list" if "objects/list" in u else "query")\n'
              '    return io.BytesIO(open(os.path.join(S, name), "rb").read())\n'
              'urllib.request.urlopen = fake\n' % (srv, down))
        env = dict(os.environ, PYTHONPATH=site)
        r = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1; mcu_state', '_', LIB],
                           env=env, capture_output=True, text=True, timeout=30)
        return r.stdout.strip()

    # --- CURRENT
    def test_all_on_the_host_version_is_current(self):
        self.assertEqual(self.state(HOST, {'mcu': HOST, 'mcu MKS_THR': HOST, 'mcu rpi': HOST}), 'CURRENT')

    def test_dirty_is_ignored_on_both_sides(self):
        self.assertEqual(self.state(HOST + '-dirty', {'mcu': HOST, 'mcu MKS_THR': HOST + '-dirty'}), 'CURRENT')

    # --- DIFFERENT: works, a hint
    def test_v0_13_under_a_v0_14_host_is_different_not_old(self):
        self.assertEqual(self.state(HOST, {'mcu': 'v0.13.0-699-gc707dd19', 'mcu MKS_THR': HOST}), 'DIFFERENT')

    def test_another_commit_of_the_same_release_is_different(self):
        self.assertEqual(self.state(HOST, {'mcu': 'v0.14.0-3-g1111111', 'mcu MKS_THR': HOST}), 'DIFFERENT')

    def test_newer_than_the_host_is_different(self):
        self.assertEqual(self.state('v0.13.0-699-gc707dd19', {'mcu': HOST}), 'DIFFERENT')

    # --- OLD: must flash
    def test_below_v0_13_is_old(self):
        self.assertEqual(self.state(HOST, {'mcu': 'v0.12.0-200-g1234567', 'mcu MKS_THR': HOST}), 'OLD')

    def test_one_old_mcu_is_enough(self):
        self.assertEqual(self.state(HOST, {'mcu': HOST, 'mcu MKS_THR': 'v0.11.0', 'mcu rpi': HOST}), 'OLD')

    def test_old_even_when_the_host_version_is_missing(self):
        self.assertEqual(self.state('', {'mcu': 'v0.12.0'}), 'OLD')

    # --- UNKNOWN
    def test_unreadable_mcu_version_is_unknown(self):
        self.assertEqual(self.state(HOST, {'mcu': 'custom-build', 'mcu MKS_THR': HOST}), 'UNKNOWN')

    def test_empty_mcu_version_is_unknown(self):
        self.assertEqual(self.state(HOST, {'mcu': '', 'mcu MKS_THR': HOST}), 'UNKNOWN')

    def test_no_mcu_objects_is_unknown(self):
        self.assertEqual(self.state(HOST, {}), 'UNKNOWN')

    def test_moonraker_down_is_unknown(self):
        self.assertEqual(self.state(HOST, {'mcu': HOST}, down=True), 'UNKNOWN')

    def test_host_version_unreadable_but_mcus_fine_is_unknown(self):
        self.assertEqual(self.state('', {'mcu': HOST}), 'UNKNOWN')
        self.assertEqual(self.state(HOST, {'mcu': HOST}, info_fails=True), 'UNKNOWN')


class MenuText(unittest.TestCase):
    """unbound_setup.sh shows each of the four answers, none wider than 80 columns, and no hint reads as a fault"""

    def lines(self):
        with open(MENU, encoding='utf-8') as fh:
            text = fh.read()
        block = text[text.index('case "$(mcu_state)" in'):]
        return block[:block.index('esac')].splitlines()[1:]

    def test_every_state_has_a_line(self):
        heads = [ln.strip().split(')')[0] for ln in self.lines() if ln.strip()]
        self.assertEqual(heads, ['CURRENT', 'DIFFERENT', 'OLD', '*'])

    def test_width_and_wording(self):
        import re
        for ln in self.lines():
            if 'printf' not in ln:
                continue
            shown = re.sub(r'\$\{C[A-Z0-9]\}', '', re.search(r'printf "(.*)\\n"', ln).group(1))
            self.assertLessEqual(len(shown), 80, shown)
            if ln.strip().startswith('DIFFERENT'):
                self.assertNotIn('OLD', shown.upper().replace('HOLD', ''))
                self.assertNotIn('!', shown)
                self.assertNotIn('${CR}', ln)                    # a hint, not shown as an error


if __name__ == '__main__':
    unittest.main()
