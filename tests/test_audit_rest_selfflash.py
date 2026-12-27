"""Audit 2026-11-26, the rest under selfflash/: the Wi-Fi block install-unbound.sh writes into .arco-wifi.conf
(wpa_net) and the status of dd in the eMMC backup of the initramfs flasher (arco-emmc-flash).

wpa_supplicant processes no escapes inside "...", so the backslashes wpa_esc put in front of a quote or a backslash
ended up IN the name or the key. Such values now go out in hex; every value without them is written byte for byte
as at BASE (the carry-over of a network that works today must not change).

The shell tests need bash, sh, od, gzip, split and python3 on a POSIX system
(WSL: python3 -m unittest tests.test_audit_rest_selfflash)."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
# the last commit before this change: the reference for "byte for byte as before"
BASE = '077828a'

# IEEE 802.11i-2004, annex H.4.1: passphrase "password", SSID "IEEE"
VECTOR = ('IEEE', 'password', 'f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e')
# values that work today: no quote, no backslash, no control character
PLAIN = [
    ('HomeNet', 'password123'),
    ('My Wi-Fi', 'two  spaces inside'),
    ('Müller-Gäste', 'Grüße äöü ß!$`*?['),
    ("it's", "single'quote's"),
    ('per%cent', '%s%d%% format'),
    ('Cafe', ''),
    # 64 hex digits are not here: at BASE they went out as psk="<64 hex>", which wpa_supplicant refuses
    # (test_64_hex_digits_are_a_finished_key_without_quotes)
    ('Lab', 'AB' * 31 + 'A'),
    ('IEEE', 'password'),
]
HARD = [
    ('Home"Net', 'pa"ss"word'),
    ('Back\\slash', 'ends with a backslash\\'),
    ('Plain', 'only the "password"'),
    ('Only"Name', 'password123'),
    ('Müller-Gäste', 'Grüße"\\ äöü ß'),
]


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def pbkdf2(ssid, psk):
    return hashlib.pbkdf2_hmac('sha1', psk.encode('utf-8'), ssid.encode('utf-8'), 4096, 32).hex()


def wpa_functions(text):
    """the helpers from wpa_esc() down to the end of wpa_net() -- everything wpa_net needs"""
    start = text.index('\nwpa_esc()') + 1
    net = text.index('\nwpa_net()', start)
    end = text.index('\n}\n', net) + 3
    return text[start:end]


def base_text(rel):
    r = subprocess.run(['git', '-c', 'safe.directory=*', '-C', ROOT, 'show', '%s:%s' % (BASE, rel)],
                       capture_output=True, text=True, encoding='utf-8')
    return r.stdout if r.returncode == 0 else None


def fields(block):
    out = {}
    for line in block.splitlines():
        line = line.strip()
        if '=' in line and not line.startswith('#') and not line.startswith('network='):
            k, v = line.split('=', 1)
            out[k] = v
    return out


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class WpaNet(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.now = wpa_functions(read(INSTALLER))

    def run_net(self, funcs, ssid, psk, path=None):
        env = dict(os.environ)
        if path:
            env['PATH'] = path + os.pathsep + env['PATH']
        r = subprocess.run(['bash', '-c', funcs + '\nwpa_net "$1" "$2"', 'wpa', ssid, psk],
                           capture_output=True, env=env)
        return r.returncode, r.stdout.decode('utf-8'), r.stderr.decode('utf-8')

    def no_python(self):
        b = os.path.join(self.d, 'nopy')
        os.makedirs(b, exist_ok=True)
        with open(os.path.join(b, 'python3'), 'w', newline='\n') as fh:
            fh.write('#!/bin/sh\nexit 127\n')
        os.chmod(os.path.join(b, 'python3'), 0o755)
        return b

    def test_plain_values_are_byte_for_byte_as_at_base(self):
        old = base_text('selfflash/install-unbound.sh')
        if old is None:
            self.skipTest('commit %s not reachable here' % BASE)
        old = wpa_functions(old)
        for ssid, psk in PLAIN:
            a = self.run_net(old, ssid, psk)
            b = self.run_net(self.now, ssid, psk)
            # scan_ssid=1 is the one line added since (2026-12-14, hidden networks); the rest is as at BASE
            self.assertIn('\tscan_ssid=1\n}\n', b[1])
            b = (b[0], b[1].replace('\tscan_ssid=1\n', '', 1), b[2])
            self.assertEqual(a, b, (ssid, psk))
            self.assertEqual(b[0], 0)
            self.assertIn('\tssid="%s"\n' % ssid, b[1])

    def test_quote_or_backslash_goes_out_in_hex(self):
        for ssid, psk in HARD:
            rc, out, err = self.run_net(self.now, ssid, psk)
            self.assertEqual(rc, 0, err)
            f = fields(out)
            plain_name = '"' not in ssid and '\\' not in ssid
            self.assertEqual(f['ssid'], '"%s"' % ssid if plain_name else ssid.encode('utf-8').hex(), (ssid, psk))
            plain_key = '"' not in psk and '\\' not in psk
            self.assertEqual(f['psk'], '"%s"' % psk if plain_key else pbkdf2(ssid, psk), (ssid, psk))
            # the installer's own checks (grep 'ssid="') still find a network in the block
            self.assertIn('ssid="', out)
            if not plain_name:
                self.assertIn('\t# ssid="%s"\n' % ssid, out)

    def test_known_vector(self):
        funcs = self.now + '\nwpa_psk_hex "$1" "$2"'
        r = subprocess.run(['bash', '-c', funcs, 'k', VECTOR[0], VECTOR[1]], capture_output=True, text=True)
        self.assertEqual(r.stdout, VECTOR[2])
        rc, out, _ = self.run_net(self.now, 'IEEE', 'pass"word')
        self.assertEqual(fields(out)['psk'], pbkdf2('IEEE', 'pass"word'))

    def test_64_hex_digits_are_a_finished_key_without_quotes(self):
        # psk="<64 hex>" is a passphrase over 63 characters: wpa_supplicant refuses the whole file
        key = 'AB' * 32
        for ssid in ('Lab', 'Back\\slash'):
            rc, out, err = self.run_net(self.now, ssid, key)
            self.assertEqual(rc, 0, err)
            self.assertIn('\tpsk=%s\n' % key.lower(), out, ssid)
            self.assertNotIn('psk="', out)
        # without python3 as well: nothing has to be computed
        rc, out, _ = self.run_net(self.now, 'Lab', key, path=self.no_python())
        self.assertIn('\tpsk=%s\n' % key.lower(), out)
        # 63 and 65 hex digits: a passphrase as before, and refused as too long
        rc, out, _ = self.run_net(self.now, 'Lab', 'a' * 63)
        self.assertIn('\tpsk="%s"\n' % ('a' * 63), out)
        rc, out, err = self.run_net(self.now, 'Lab', 'a' * 65)
        self.assertEqual((rc, out), (1, ''))

    def test_control_character_in_the_name(self):
        rc, out, _ = self.run_net(self.now, 'bad\tname', 'password123')
        self.assertEqual(rc, 0)
        self.assertEqual(fields(out)['ssid'], 'bad\tname'.encode().hex())
        self.assertNotIn('# ssid=', out)

    def test_without_python_the_old_line_and_a_warning(self):
        old = base_text('selfflash/install-unbound.sh')
        rc, out, err = self.run_net(self.now, 'Home', 'pa"ss\\word', path=self.no_python())
        self.assertEqual(rc, 0)
        self.assertIn('\tpsk="pa\\"ss\\\\word"\n', out)
        self.assertIn('display', err)
        if old is not None:
            self.assertEqual(out.replace('\tscan_ssid=1\n', '', 1),
                             self.run_net(wpa_functions(old), 'Home', 'pa"ss\\word')[1])

    def test_the_summary_shows_a_name_written_in_hex(self):
        text = read(INSTALLER)
        m = re.search(r"wifi_line=\"Wi-Fi:   \$\(sed -n '([^']*)' \"\$_wc\"", text)
        self.assertIsNotNone(m)
        conf = os.path.join(self.d, 'w.conf')
        _, out, _ = self.run_net(self.now, 'Home"Net', 'password123')
        with open(conf, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(out)
        r = subprocess.run(['sed', '-n', m.group(1), conf], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'Home"Net')
        _, out, _ = self.run_net(self.now, 'HomeNet', 'password123')
        with open(conf, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(out)
        r = subprocess.run(['sed', '-n', m.group(1), conf], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'HomeNet')


class BackupDdStatusText(unittest.TestCase):
    """the backup judges dd's exit status alongside gzip's and split's (text check, runs everywhere)"""

    def test_dd_status_is_captured_and_checked(self):
        s = read(FLASHER)
        self.assertIn('{ dd if="$TARGET" bs=4194304 2>/run/arco-backuperr; echo $? > /run/arco-ddrc; }', s)
        self.assertIn('drc=$(cat /run/arco-ddrc 2>/dev/null || echo 1)', s)
        self.assertIn('if [ "$crc" != 0 ] || [ "$grc" != 0 ] || [ "$drc" != 0 ]; then', s)
        self.assertIn('del /run/arco-gzrc /run/arco-ddrc', s)


@unittest.skipUnless(os.name == 'posix' and shutil.which('sh') and shutil.which('gzip') and shutil.which('split'),
                     'needs sh, gzip and split on a POSIX system')
class BackupDdStatus(unittest.TestCase):
    """the backup pipeline itself, under sh: a dd that stops early is seen, a clean one is not"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        s = read(FLASHER)
        start = s.index('( { dd if="$TARGET"')
        end = s.index('echo $? > "$CDONE" )', start) + len('echo $? > "$CDONE" )')
        self.pipe = s[start:end].replace('/run/', self.d + '/')
        self.target = os.path.join(self.d, 'emmc')
        with open(self.target, 'wb') as fh:
            fh.write(os.urandom(300000))

    def run_pipe(self, failing_dd):
        env = dict(os.environ, TARGET=self.target, GZBIN='gzip', SPBIN='split', GZL='1', SPLITSZ='100000000',
                   OUT=os.path.join(self.d, 'b.img.gz'), NEW=os.path.join(self.d, 'b.img.gz.new'),
                   CDONE=os.path.join(self.d, 'done'))
        if failing_dd:
            b = os.path.join(self.d, 'bin')
            os.makedirs(b, exist_ok=True)
            with open(os.path.join(b, 'dd'), 'w', newline='\n') as fh:
                fh.write('#!/bin/sh\nhead -c 1000 "$TARGET"\necho "dd: error reading: Input/output error" >&2\nexit 1\n')
            os.chmod(os.path.join(b, 'dd'), 0o755)
            env['PATH'] = b + os.pathsep + env['PATH']
        r = subprocess.run(['sh', '-c', self.pipe], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        rc = {}
        for name in ('ddrc', 'gzrc', 'done'):
            rc[name] = read(os.path.join(self.d, 'arco-' + name if name != 'done' else name)).strip()
        return rc

    def test_read_error_is_seen(self):
        rc = self.run_pipe(failing_dd=True)
        self.assertNotEqual(rc['ddrc'], '0')
        self.assertEqual(rc['gzrc'], '0')            # gzip and split alone would call this a good backup
        self.assertEqual(rc['done'], '0')

    def test_clean_read(self):
        self.assertEqual(self.run_pipe(failing_dd=False), {'ddrc': '0', 'gzrc': '0', 'done': '0'})


if __name__ == '__main__':
    unittest.main()
