"""Wi-Fi configs written by the setup portal and by the stick seed: ssid=<hex> and psk=<64 hex>, never a quoted
string with escapes (wpa_supplicant processes none, so a password with a quote or a backslash never connected).

The portal half runs everywhere. The shell half (scripts/apply-selfflash-seed.sh, scripts/arco-firstrun.sh) needs
bash with GNU tools and python3 (WSL: python3 -m unittest tests.test_portal_wpa)."""
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('python3')

# IEEE 802.11i-2004, annex H.4.1: passphrase "password", SSID "IEEE"
VECTOR = ('IEEE', 'password', 'f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e')
# (SSID, passphrase): quotes, backslashes, spaces, umlauts -- in the name as well as in the password
HARD = [
    ('Home"Net', 'pa"ss"word'),
    ('Back\\slash', 'ends with a backslash\\'),
    ('My Wi-Fi', '  spaces  around  '),
    ('Müller-Gäste', 'Grüße"\\ äöü ß'),
    ('x', '"\\"\\"\\"\\'),
]


def pbkdf2(ssid, psk):
    return hashlib.pbkdf2_hmac('sha1', psk.encode('utf-8'), ssid.encode('utf-8'), 4096, 32).hex()


def special(value):
    """what wpa_supplicant's quoted form cannot carry: a double quote, a backslash, a control character"""
    return any(c in '"' + chr(92) or ord(c) < 32 for c in value)


def expected(ssid, psk):
    """the network block under the conservative rule: quoted wherever quoting can carry the value (the form every
    existing installation runs with), hex only for the values the quoted form got wrong"""
    if special(ssid) or special(psk):
        return {'ssid': ssid.encode('utf-8').hex(), 'psk': pbkdf2(ssid, psk)}
    return {'ssid': '"%s"' % ssid, 'psk': '"%s"' % psk}


def network_block(text):
    m = re.search(r'network=\{\n(.*?)\n\}', text, re.S)
    assert m, text
    out = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            k, v = line.split('=', 1)
            out[k] = v
    # every block written from a typed name carries scan_ssid=1 for hidden networks (tests/test_wifi_audit3.py)
    assert out.pop('scan_ssid', None) == '1', text
    return out


def load_portal():
    spec = importlib.util.spec_from_file_location('arco_portal_under_test',
                                                  os.path.join(SCRIPTS, 'wifi-portal', 'portal.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PortalKey(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()

    def test_known_vector(self):
        ssid, psk, key = VECTOR
        self.assertEqual(self.p.wpa_psk(ssid, psk), key)

    def test_hard_passphrases_are_the_plain_pbkdf2(self):
        for ssid, psk in HARD:
            self.assertEqual(self.p.wpa_psk(ssid, psk), pbkdf2(ssid, psk), (ssid, psk))

    def test_same_key_as_the_display(self):
        try:
            from arcoscreen import wifi
        except Exception as e:                        # pragma: no cover - only without the display package
            self.skipTest('arcoscreen not importable: %s' % e)
        for ssid, psk in HARD + [VECTOR[:2]]:
            self.assertEqual(self.p.wpa_psk(ssid, psk), wifi.psk_hex(ssid, psk))

    def test_64_hex_is_a_finished_key(self):
        raw = 'AB' * 32
        self.assertEqual(self.p.wpa_psk('whatever', raw), raw.lower())
        self.assertNotEqual(self.p.wpa_psk('whatever', 'AB' * 31 + 'AG'), ('AB' * 31 + 'AG').lower())

    def test_ssid_hex(self):
        self.assertEqual(self.p.wpa_ssid('IEEE'), '49454545')
        self.assertEqual(bytes.fromhex(self.p.wpa_ssid('Müller"\\')).decode('utf-8'), 'Müller"\\')


class PortalWritesHex(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()
        self.d = tempfile.mkdtemp()
        self.p.WPA_CONF = os.path.join(self.d, 'wpa.conf')
        self.p.retire_stick_wifi = lambda: None       # the stick side has its own tests

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def written(self, ssid, psk, cc='DE'):
        self.p.write_wpa(ssid, psk, cc)
        with open(self.p.WPA_CONF, encoding='utf-8') as fh:
            return fh.read()

    def test_hard_passphrases(self):
        for ssid, psk in HARD:
            text = self.written(ssid, psk)
            self.assertEqual(network_block(text), expected(ssid, psk), (ssid, psk))
            if special(ssid) or special(psk):
                self.assertNotIn(psk, text)            # hex form: the passphrase itself is not in the file

    def test_plain_values_are_written_as_before(self):
        """byte for byte the file every existing installation runs with"""
        self.assertEqual(self.written('IEEE', 'password'),
                         'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n'
                         '    ssid="IEEE"\n    psk="password"\n    scan_ssid=1\n}\n')

    def test_known_vector_on_the_hex_path(self):
        self.assertEqual(self.p.wpa_psk(*VECTOR[:2]), VECTOR[2])
        net = network_block(self.written('IEEE', 'pass"word'))
        self.assertEqual(net, {'ssid': '49454545', 'psk': pbkdf2('IEEE', 'pass"word')})

    def test_a_finished_key_is_never_quoted(self):
        self.assertEqual(network_block(self.written('Lab', 'AB' * 32)), {'ssid': '"Lab"', 'psk': 'ab' * 32})

    def test_open_network(self):
        self.assertEqual(network_block(self.written('Cafe', '')), {'ssid': '"Cafe"', 'key_mgmt': 'NONE'})
        self.assertEqual(network_block(self.written('Ca"fe', '')),
                         {'ssid': 'Ca"fe'.encode().hex(), 'key_mgmt': 'NONE'})

    def test_label_comment_only_on_the_hex_path(self):
        self.assertNotIn('# ssid=', self.written('Home Net', 'password123'))
        self.assertIn('# ssid="Home"Net"', self.written('Home"Net', 'password123'))
        text = self.written('bad\nname', 'password123')
        self.assertNotIn('# ssid=', text)
        self.assertEqual(network_block(text)['ssid'], 'bad\nname'.encode().hex())
        self.assertIn('country=DE', text)

def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class SeedWritesHex(unittest.TestCase):
    """scripts/apply-selfflash-seed.sh: wifi-seed.txt -> hex config; the .applied copy keeps no password"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        write(os.path.join(self.bin, 'systemctl'), '#!/bin/bash\nexit 0\n', 0o755)
        self.stick = os.path.join(self.d, 'stick')
        os.makedirs(self.stick)
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def seed(self, ssid, psk, country='DE'):
        lines = ['SSID=' + ssid]
        if psk is not None:
            lines.append('PSK=' + psk)
        if country:
            lines.append('COUNTRY=' + country)
        write(os.path.join(self.stick, 'wifi-seed.txt'), '\r\n'.join(lines) + '\r\n')

    def run_seed(self):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''),
                   WPA=self.wpa, ARCO_USB_DIRS=self.stick, ARCO_SEED_STAMP=os.path.join(self.d, 'stamp'),
                   ARCO_SKIP_STAMP=os.path.join(self.d, 'skip'), ARCO_USB_WAIT='0',
                   ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                   ARCO_FLASH_FORCE=os.path.join(self.d, 'force'))
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')], env=env,
                              capture_output=True, text=True)

    def reset(self):
        for f in (self.wpa, os.path.join(self.d, 'stamp')):
            if os.path.exists(f):
                os.remove(f)
        for f in os.listdir(self.stick):
            os.remove(os.path.join(self.stick, f))

    def test_plain_values_are_written_as_before(self):
        self.seed('IEEE', 'password')
        r = self.run_seed()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.wpa),
                         'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n\nnetwork={\n'
                         '\tssid="IEEE"\n\tpsk="password"\n\tscan_ssid=1\n}\n')
        self.assertEqual(os.stat(self.wpa).st_mode & 0o777, 0o600)

    def test_known_vector_on_the_hex_path(self):
        self.seed('IEEE', 'pass"word')
        r = self.run_seed()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(network_block(read(self.wpa)), {'ssid': '49454545', 'psk': pbkdf2('IEEE', 'pass"word')})

    def test_hard_passphrases(self):
        for ssid, psk in HARD:
            self.reset()
            self.seed(ssid, psk)
            r = self.run_seed()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(network_block(read(self.wpa)), expected(ssid, psk), (ssid, psk))
            self.assertIn('country=DE', read(self.wpa))

    def test_raw_key_and_open_network(self):
        self.seed('Lab', 'AB' * 32)
        self.assertEqual(self.run_seed().returncode, 0)
        self.assertEqual(network_block(read(self.wpa)), {'ssid': '"Lab"', 'psk': 'ab' * 32})
        self.reset()
        self.seed('Cafe', None)
        self.assertEqual(self.run_seed().returncode, 0)
        self.assertEqual(network_block(read(self.wpa)), {'ssid': '"Cafe"', 'key_mgmt': 'NONE'})

    def test_applied_copy_has_no_password(self):
        self.seed('Home"Net', 'secret"pass\\word')
        r = self.run_seed()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.stick, 'wifi-seed.txt')))
        applied = read(os.path.join(self.stick, 'wifi-seed.txt.applied'))
        self.assertNotIn('secret', applied)
        self.assertIn('SSID=Home"Net\n', applied)
        self.assertIn('COUNTRY=DE\n', applied)
        psk = re.search(r'^PSK=(.*)$', applied, re.M).group(1)
        self.assertGreater(len(psk.encode()), 63)     # never a usable passphrase if it is re-armed unchanged
        # re-armed WITHOUT the password: refused, the config written before stays
        before = read(self.wpa)
        os.rename(os.path.join(self.stick, 'wifi-seed.txt.applied'), os.path.join(self.stick, 'wifi-seed.txt'))
        r = self.run_seed()
        self.assertIn('password was taken out', r.stderr)
        self.assertEqual(read(self.wpa), before)
        # with the password typed in again: applied
        text = read(os.path.join(self.stick, 'wifi-seed.txt')).replace(psk, 'new password!')
        write(os.path.join(self.stick, 'wifi-seed.txt'), text)
        self.assertEqual(self.run_seed().returncode, 0)
        self.assertEqual(network_block(read(self.wpa))['psk'], pbkdf2('Home"Net', 'new password!'))

    def test_open_network_copy_has_no_psk_line(self):
        self.seed('Cafe', None, country='')
        self.assertEqual(self.run_seed().returncode, 0)
        applied = read(os.path.join(self.stick, 'wifi-seed.txt.applied'))
        self.assertIn('SSID=Cafe\n', applied)
        self.assertNotRegex(applied, r'(?m)^PSK=')

    def test_applied_link_is_not_followed(self):
        victim = os.path.join(self.d, 'victim')
        write(victim, 'precious\n')
        os.symlink(victim, os.path.join(self.stick, 'wifi-seed.txt.applied'))
        self.seed('HomeNet', 'password123')
        r = self.run_seed()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(victim), 'precious\n')
        applied = os.path.join(self.stick, 'wifi-seed.txt.applied')
        self.assertFalse(os.path.islink(applied))
        self.assertNotIn('password123', read(applied))

    def test_linked_seed_is_ignored(self):
        target = os.path.join(self.d, 'elsewhere')
        write(target, 'SSID=Evil\nPSK=password123\n')
        os.symlink(target, os.path.join(self.stick, 'wifi-seed.txt'))
        self.run_seed()
        self.assertFalse(os.path.exists(self.wpa))
        self.assertEqual(read(target), 'SSID=Evil\nPSK=password123\n')


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FirstrunReadsHex(unittest.TestCase):
    """scripts/arco-firstrun.sh: a hex ssid= counts as a configured network, and its name is compared with the
    scan in wpa_cli's own spelling"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.wpa = os.path.join(self.d, 'wpa.conf')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def call(self, fn, conf):
        write(self.wpa, conf)
        script = os.path.join(SCRIPTS, 'arco-firstrun.sh')
        prog = ('WPA="$2"; eval "$(sed -n "/^has_wifi_config()/p; /^wanted_ssid()/,/^}/p" "$1")"; %s' % fn)
        return subprocess.run(['bash', '-c', prog, '_', script, self.wpa], capture_output=True, text=True)

    def test_has_wifi_config(self):
        for conf, want in [('network={\n\tssid=49454545\n\tpsk=%s\n}\n' % VECTOR[2], 0),
                           ('network={\n    ssid="Home"\n    psk="x"\n}\n', 0),
                           ('network={\n\t# ssid="Home" (a comment)\n}\n', 1),
                           ('ctrl_interface=/run/wpa_supplicant\n', 1)]:
            self.assertEqual(self.call('has_wifi_config', conf).returncode, want, conf)

    def test_wanted_ssid_matches_wpa_cli_spelling(self):
        cases = [('IEEE', 'IEEE'), ('Home"Net', 'Home\\"Net'), ('Back\\slash', 'Back\\\\slash'),
                 ('Müller', 'M\\xc3\\xbcller'), ('My Wi-Fi', 'My Wi-Fi')]
        for name, spelled in cases:
            hexconf = 'network={\n\tssid=%s\n}\n' % name.encode('utf-8').hex()
            self.assertEqual(self.call('wanted_ssid', hexconf).stdout, spelled, name)
        self.assertEqual(self.call('wanted_ssid', 'network={\n\tssid="Home Net"\n}\n').stdout, 'Home Net')


if __name__ == '__main__':
    unittest.main()
