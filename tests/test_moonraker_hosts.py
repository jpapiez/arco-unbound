"""apply-update-manager.sh: the names a home router gives the printer are in cors_domains, for Moonraker's check of the
address bar (after 0.11.0: "Unauthorized Host domain")."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'apply-update-manager.sh')
BASE = ('[server]\nhost: 0.0.0.0\n\n[authorization]\ntrusted_clients:\n    192.168.0.0/16\n%s\n[octoprint_compat]\n\n'
        '[update_manager]\nenable_auto_refresh: False\n')
CORS = 'cors_domains:\n    *.lan\n    *.local\n    *://my.mainsail.xyz\n'


def domains(text):
    """the option as Moonraker reads it: comment lines out, one value per line"""
    out, on = [], False
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        if re.match(r'cors_domains\s*[:=]', line):
            on = True
            out.append(line.split(':', 1)[1].strip())
        elif on and line[:1] in (' ', '\t'):
            out.append(line.strip())
        else:
            on = False
    return [d for d in out if d]


def allowed(text, origin):
    """authorization.py, _try_match_site"""
    for d in domains(text):
        m = re.match(d.replace('.', '\\.').replace('*', '.*'), origin)
        if m and m.group() == origin:
            return True
    return False


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'needs bash on a POSIX system')
class RouterNames(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.conf = os.path.join(self.d, 'moonraker.conf')

    def run_on(self, text):
        with open(self.conf, 'w', newline='\n') as f:
            f.write(text)
        return self.again()

    def again(self):
        r = subprocess.run(['bash', SCRIPT, self.conf], env=dict(os.environ, ARCO_KIT=self.d, HOME=self.d),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.conf, encoding='utf-8') as f:
            return f.read()

    def check(self, text):
        for host in ('unbound.fritz.box', 'unbound.lan', 'unbound.home', 'unbound.home.arpa', 'unbound.speedport.ip',
                     'unbound.localdomain', 'my-arco.local'):
            for port in ('', ':8808', ':81'):
                self.assertTrue(allowed(text, 'http://' + host + port), host + port)
        for bad in ('http://evil.example', 'http://unbound.lan.evil.example', 'http://fritz.box.evil.example:8808'):
            self.assertFalse(allowed(text, bad), bad)
        for d in domains(text):                                  # Moonraker refuses a wildcard in the last part
            self.assertIsNone(re.search(r'^.+\.[^:]*\*', d), d)

    def test_added_to_the_list_that_is_there(self):
        text = self.run_on(BASE % CORS)
        self.check(text)
        self.assertIn('*://my.mainsail.xyz', domains(text))
        self.assertEqual(text.count('cors_domains'), 1)
        self.assertEqual(self.again(), text)                     # a second start changes nothing

    def test_no_list_yet(self):
        text = self.run_on(BASE % '')
        self.check(text)
        self.assertEqual(text.count('cors_domains'), 1)
        self.assertIn('trusted_clients:\n    192.168.0.0/16\n', text)

    def test_first_value_on_the_line_of_the_option(self):
        text = self.run_on(BASE % 'cors_domains: *.example.org\n')
        self.check(text)
        self.assertIn('*.example.org', domains(text))

    def test_what_the_owner_takes_out_stays_out(self):
        text = self.run_on(BASE % CORS).replace('    *.fritz.box\n', '')
        self.assertEqual(self.run_on(text), text)

    def test_no_authorization_section(self):
        text = '[server]\nhost: 0.0.0.0\n\n[update_manager]\nenable_auto_refresh: False\n'
        self.assertEqual(self.run_on(text), text)


if __name__ == '__main__':
    unittest.main()
