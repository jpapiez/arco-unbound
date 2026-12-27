"""Audit 5, the remaining Wi-Fi findings (2026-12-14).

  W5-5   the setup portal limits a request body (0 < n <= 4096, else 413), closes a silent connection after
         CLIENT_TIMEOUT and serves at most MAX_CLIENTS connections at a time (the access point is open)
  W5-7   /boot/arco-wifi.txt is used once for each content (digest stamp) instead of switching its unit off; a BOM
         and blanks before a key are read like in wifi-seed.txt; optimize-boot.sh switches an older, switched-off
         unit on again with the file there now recorded as used
  W5-9   the portal replaces the Wi-Fi file atomically (0600 temp file beside it, fsync, read back, rename)
  W5-10  the portal script, left because the privacy mode came on, starts nginx again and takes its address off wlan0
  W5-11  the display takes 64 hex digits as a finished key, like every other writer
  C5-4b  a network name the panel font cannot draw (emoji) is spelled in the \\xNN form instead of an empty row
  S5-5   root writes in the owner's folders as the owner (optimize-boot.sh, arco-wifi-rearm.sh); the portal loads
         only ssidtext.py by its path and runs with python3 -I

The shell parts need bash with GNU tools (WSL: cd tests; python3 -m unittest test_wifi_audit5_rest)."""
import asyncio
import hashlib
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import ownwifi, ssidtext, textfit, wifi as wifimod             # noqa: E402
from test_portal_wpa import load_portal                                         # noqa: E402

SCRIPTS = os.path.join(ROOT, 'scripts')
PORTAL_PY = os.path.join(SCRIPTS, 'wifi-portal', 'portal.py')
PORTAL_SH = os.path.join(SCRIPTS, 'wifi-portal', 'wifi-portal.sh')
FIRSTWIFI = os.path.join(SCRIPTS, 'arco-firstwifi')
OPT = os.path.join(SCRIPTS, 'optimize-boot.sh')
REARM = os.path.join(SCRIPTS, 'arco-wifi-rearm.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.calls = os.path.join(self.d, 'calls.log')
        open(self.calls, 'w').close()

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def env(self, **extra):
        e = dict(os.environ)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e['CALLS'] = self.calls
        e.update(extra)
        return e

    def bash(self, args, timeout=60, **extra):
        r = subprocess.run(['bash'] + list(args), env=self.env(**extra), capture_output=True, text=True,
                           encoding='utf-8', timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def log(self):
        return read(self.calls)


# ---- W5-5 the portal's limits -------------------------------------------------------------------------------------
class NoRead(io.RawIOBase):
    def read(self, *a):
        raise AssertionError('the body must not be read')

    readline = readinto = read


class PortalBody(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p.WPA_CONF = os.path.join(self.d, 'wpa.conf')
        self.p.retire_stick_wifi = lambda: None
        self.p.reboot_later = lambda: None

    def post(self, length, body=None):
        h = self.p.H.__new__(self.p.H)
        h.path = '/connect'
        h.headers = {'Content-Length': length}
        h.rfile = io.BytesIO(body) if body is not None else NoRead()
        sent = []
        h._send = lambda code, text, *a: sent.append((code, text))
        h.do_POST()
        return sent

    def test_negative_huge_and_bad_lengths_are_refused_unread(self):
        for length in ('-1', str(10 ** 9), str(self.p.MAX_BODY + 1), 'abc', '0'):
            self.assertEqual(self.post(length)[0][0], 413, length)
        self.assertFalse(os.path.exists(self.p.WPA_CONF))
        # and a normal form still works
        body = b'ssid=HomeNet&psk=password123&cc=DE'
        self.assertEqual(self.post(str(len(body)), body), [(200, 'ok')])
        self.assertIn('ssid="HomeNet"', read(self.p.WPA_CONF))

    def test_silent_connections_have_a_time_limit(self):
        self.assertEqual(self.p.H.timeout, self.p.CLIENT_TIMEOUT)
        self.assertTrue(0 < self.p.CLIENT_TIMEOUT <= 30)


class PortalServer(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()
        self.p.MAX_CLIENTS = 2
        self.timeout_as_shipped = self.p.H.timeout
        self.p.H.timeout = 0.5                              # shorter, so the test does not wait 15 s
        try:
            self.srv = self.p.PortalServer(('127.0.0.1', 0), self.p.H)
        except AttributeError:
            self.srv = self.p.ThreadingHTTPServer(('127.0.0.1', 0), self.p.H)     # before the fix
        self.port = self.srv.server_address[1]
        t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.socks = []
        self.addCleanup(lambda: [s.close() for s in self.socks])

    def connect(self):
        s = socket.create_connection(('127.0.0.1', self.port), timeout=5)
        self.socks.append(s)
        return s

    def get(self):
        s = self.connect()
        s.sendall(b'GET / HTTP/1.0\r\nHost: x\r\n\r\n')
        data = b''
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return data
            data += chunk

    def test_a_silent_connection_is_closed(self):
        self.assertEqual(self.timeout_as_shipped, 15)
        s = self.connect()
        t0 = time.monotonic()
        self.assertEqual(s.recv(1), b'')                    # closed by the server, not by this client's 5 s
        self.assertLess(time.monotonic() - t0, 4)

    def test_more_connections_than_allowed_are_closed_at_once(self):
        self.p.H.timeout = 3
        self.connect(), self.connect()                      # two silent ones take both slots
        time.sleep(0.3)
        third = self.connect()
        t0 = time.monotonic()
        self.assertEqual(third.recv(1), b'')
        self.assertLess(time.monotonic() - t0, 1.5)
        for s in self.socks[:2]:
            s.close()
        time.sleep(0.3)
        self.assertIn(b'200', self.get().split(b'\r\n', 1)[0])     # a slot is free again


# ---- W5-9 the portal writes the Wi-Fi file atomically --------------------------------------------------------------
class PortalWrite(unittest.TestCase):
    def setUp(self):
        self.p = load_portal()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p.WPA_CONF = os.path.join(self.d, 'wpa.conf')
        self.p.retire_stick_wifi = lambda: None

    def test_no_open_with_w_on_the_file(self):
        src = read(PORTAL_PY)
        self.assertNotIn("open(WPA_CONF, 'w'", src)
        self.assertIn('replace_file(WPA_CONF', src)
        # written whole, private, nothing left beside it
        self.p.write_wpa('HomeNet', 'password123', 'DE')
        text = read(self.p.WPA_CONF)
        self.assertTrue(text.startswith('ctrl_interface='), text)
        self.assertTrue(text.endswith('}\n'), text)
        self.assertEqual(os.listdir(self.d), ['wpa.conf'])               # no temp file left
        if os.name == 'posix':
            self.assertEqual(os.stat(self.p.WPA_CONF).st_mode & 0o777, 0o600)

    def test_a_failed_write_leaves_the_old_file(self):
        write(self.p.WPA_CONF, 'OLD\n')
        real = os.fsync

        def boom(fd):
            raise OSError(5, 'simulated failure')
        self.p.os.fsync = boom
        try:
            with self.assertRaises(OSError):
                self.p.write_wpa('HomeNet', 'password123', 'DE')
        finally:
            self.p.os.fsync = real
        self.assertEqual(read(self.p.WPA_CONF), 'OLD\n')
        self.assertEqual(os.listdir(self.d), ['wpa.conf'])


# ---- W5-11 a 64-hex key on the display -----------------------------------------------------------------------------
class DisplayRawKey(unittest.TestCase):
    def test_64_hex_is_the_key(self):
        self.assertEqual(wifimod.psk_hex('Home', 'AB' * 32), 'ab' * 32)
        self.assertEqual(wifimod.psk_hex('Home', 'ab' * 32), 'ab' * 32)
        # anything else is a passphrase
        for pw in ('AB' * 31 + 'AG', 'ab' * 31, 'password123'):
            self.assertEqual(wifimod.psk_hex('Home', pw),
                             hashlib.pbkdf2_hmac('sha1', pw.encode(), b'Home', 4096, 32).hex(), pw)

    def test_same_as_the_portal(self):
        p = load_portal()
        for pw in ('AB' * 32, 'password123'):
            self.assertEqual(wifimod.psk_hex('Home', pw), p.wpa_psk('Home', pw))


# ---- C5-4 b a name the panel font cannot draw ----------------------------------------------------------------------
class PanelName(unittest.TestCase):
    EMOJI = '\U0001f4f6'

    def test_emoji_only_is_spelled_out(self):
        shown = ownwifi.panel_name(self.EMOJI)
        self.assertEqual(shown, '\\xf0\\x9f\\x93\\xb6')
        for f in ownwifi.NAME_FONTS:
            self.assertTrue(textfit.holds(f, shown))

    def test_what_the_font_holds_stays(self):
        for name in ('Café', 'Müller-Gäste', '家里的WiFi', 'Home"Net', 'Back\\slash'):
            self.assertEqual(ownwifi.panel_name(name), name)

    def test_mixed(self):
        self.assertEqual(ownwifi.panel_name('Home' + self.EMOJI), 'Home\\xf0\\x9f\\x93\\xb6')

    def test_the_list_and_the_status_use_it_and_join_by_the_bytes(self):
        raw = self.EMOJI.encode('utf-8') * 2

        class Quiet(ownwifi.OwnWifi):
            def render(self):
                pass

            def render_status(self):
                pass

        async def runner(args, timeout=45):
            a = list(args)
            if a[-1] == 'scan_results':
                return 0, 'header\naa:bb:cc:dd:ee:ff\t2412\t-50\t[WPA2-PSK-CCMP][ESS]\t%s\n' % ssidtext.escaped(raw), ''
            if a[-1] == 'status':
                return 0, 'wpa_state=COMPLETED\nssid=%s\nip_address=10.0.0.2\n' % ssidtext.escaped(raw), ''
            return 0, 'OK\n', ''

        async def no_sleep(_):
            return None

        asyncio.set_event_loop(asyncio.new_event_loop())
        w = Quiet.__new__(Quiet)
        wifimod.Wifi.__init__(w, None, runner=runner, sleep=no_sleep)
        run(w.refresh_status())
        run(w.scan())
        self.assertEqual(w.networks[0]['raw'], raw)
        self.assertTrue(w.networks[0]['active'])
        for text in (w.networks[0]['ssid'], w.connected_ssid):
            self.assertTrue(text.strip())
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, text), text)
        # the base class (no panel) keeps the plain label
        self.assertEqual(wifimod.Wifi(None).shown(raw), self.EMOJI * 2)


# ---- W5-10 the portal script leaves for the privacy mode -----------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class PortalPrivacyExit(Tmp):
    def test_nginx_and_the_address_come_back_wpa_supplicant_stays(self):
        state = os.path.join(self.d, 'privacy')
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"\n'
                               'if [ "$1" = is-active ]; then case "$*" in *nginx*) exit 0 ;; esac; exit 3; fi\n'
                               '[ "$1" = is-enabled ] && exit 1; exit 0')
        for name in ('rfkill', 'iw', 'dnsmasq', 'hostapd', 'journalctl', 'dmesg'):
            self.fake(name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        addr = os.path.join(self.d, 'wlan0-addr')
        self.fake('ip', 'echo "ip $*" >> "$CALLS"\ncase "$*" in *"addr add "*) echo "$3" > "%s" ;;\n'
                        '  *"addr show"*) [ -s "%s" ] && echo "    inet $(cat "%s") scope global wlan0" ;; esac\nexit 0'
                  % (addr, addr, addr))
        self.fake('wpa_cli', 'echo "wpa_cli $*" >> "$CALLS"; exit 1')
        self.fake('pgrep', 'exit 0')
        self.fake('hostapd_cli', 'echo state=ENABLED')
        self.fake('sleep', 'exec %s 0.05' % shutil.which('sleep'))
        killed = os.path.join(self.d, 'portal-killed')
        self.fake('pkill', 'echo "pkill $*" >> "$CALLS"; [ "$1" = -f ] && : > "%s"; exit 0' % killed)
        self.fake('python3', 'case "$2" in */portal.py) echo "portal started $1" >> "$CALLS"; : > "%s"\n'
                             '  while [ ! -e "%s" ]; do %s 0.05; done; exit 0 ;; esac\nexec %s "$@"'
                  % (state, killed, shutil.which('sleep'), shutil.which('python3')))
        rc, out = self.bash([PORTAL_SH], ARCO_PRIVACY_STATE=state, ARCO_PORTAL_RUN_PARENT=self.d)
        self.assertEqual(rc, 0, out)
        c = self.log()
        self.assertIn('portal started -Iu', c)                      # S5-5: python3 -I
        self.assertIn('pkill -f python3 -Iu ', c)                   # and the watcher's pattern matches it
        after = c[c.index('portal started'):]
        self.assertIn('systemctl start nginx', after, out)
        self.assertIn('ip addr del 192.168.4.1/24 dev wlan0', after, out)
        self.assertNotIn('wpa_supplicant', after, out)              # the privacy mode keeps it stopped

    def test_source_both_privacy_exits_restore(self):
        sh = read(PORTAL_SH)
        loop = sh[sh.index('for attempt in 1 2; do'):]
        self.assertIn('restore_for_privacy', loop[:loop.index('log "bringing up AP')])
        tail = sh[sh.index('for try in 1 2 3; do'):]
        self.assertIn('restore_for_privacy', tail[:tail.index('log "portal.py exited')])


# ---- W5-7 /boot/arco-wifi.txt --------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FirstWifi(Tmp):
    def setUp(self):
        super(FirstWifi, self).setUp()
        self.src = os.path.join(self.d, 'boot', 'arco-wifi.txt')
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        self.stamp = os.path.join(self.d, 'lib', 'firstwifi-applied')
        self.online = os.path.join(self.d, 'online')
        os.makedirs(os.path.dirname(self.wpa))
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"; [ "$1" = is-active ] && exit 3; exit 0')
        self.fake('iw', 'exit 0')
        self.fake('sleep', 'exit 0')
        self.fake('ip', '[ -e "%s" ] && echo "    inet 10.0.0.9/24 scope global wlan0"; exit 0' % self.online)

    def boot(self):
        return self.bash([FIRSTWIFI], ARCO_FIRSTWIFI_SRC=self.src, ARCO_FIRSTWIFI_WPA=self.wpa,
                         ARCO_FIRSTWIFI_STAMP=self.stamp, ARCO_PRIVACY_STATE=os.path.join(self.d, 'privacy'))

    def put(self, data):
        os.makedirs(os.path.dirname(self.src), exist_ok=True)
        with open(self.src, 'wb') as fh:
            fh.write(data)

    def test_bom_crlf_and_blanks_are_read(self):
        self.put(b'\xef\xbb\xbfSSID=HomeNet\r\n  PSK=password123\r\n\tCOUNTRY=DE\r\n')
        rc, out = self.boot()
        self.assertEqual(rc, 0, out)
        text = read(self.wpa)
        self.assertIn('ssid="HomeNet"', text, out)
        self.assertIn('psk="password123"', text)
        self.assertIn('country=DE', text)

    def test_the_unit_stays_on_and_the_same_file_is_not_applied_twice(self):
        self.put(b'SSID=HomeNet\nPSK=password123\n')
        open(self.online, 'w').close()
        rc, out = self.boot()
        self.assertIn('connected to HomeNet', out)
        self.assertNotIn('systemctl disable', self.log())
        # a network chosen later on the display or in the portal
        write(self.wpa, 'network={\n    ssid="Other"\n}\n')
        rc, out = self.boot()
        self.assertEqual(rc, 0, out)
        self.assertIn('already used', out)
        self.assertEqual(read(self.wpa), 'network={\n    ssid="Other"\n}\n')

    def test_a_failed_join_is_not_written_over_a_later_network(self):
        self.put(b'SSID=HomeNet\nPSK=wrongpassword\n')
        rc, out = self.boot()                                      # no address: not connected
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        write(self.wpa, 'network={\n    ssid="FromPortal"\n}\n')
        rc, out = self.boot()
        self.assertIn('FromPortal', read(self.wpa), out)

    def test_an_edited_file_is_applied_once(self):
        self.put(b'SSID=HomeNet\nPSK=wrongpassword\n')
        self.boot()
        self.put(b'SSID=HomeNet\nPSK=rightpassword\n')
        rc, out = self.boot()
        self.assertIn('psk="rightpassword"', read(self.wpa), out)
        self.assertEqual(len(read(self.stamp).split()), 2)
        # a refused file writes nothing and is not recorded either
        self.put(b'SSID=HomeNet\nPSK=short\n')
        rc, out = self.boot()
        self.assertIn('refused', out)
        self.assertEqual(len(read(self.stamp).split()), 2)

    def test_a_used_file_comes_back_when_no_network_is_stored(self):
        # decided 2026-12-14: with no network stored the file is the way back, even in a form already used
        self.put(b'SSID=HomeNet\nPSK=password123\n')
        self.boot()
        write(self.wpa, 'ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev\nupdate_config=1\n')   # networks reset
        rc, out = self.boot()
        self.assertEqual(rc, 0, out)
        self.assertIn('no Wi-Fi network is stored', out)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertEqual(len(read(self.stamp).split()), 1)
        os.remove(self.wpa)                                                    # no file at all
        rc, out = self.boot()
        self.assertIn('ssid="HomeNet"', read(self.wpa), out)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FirstWifiUnitOnAgain(Tmp):
    """optimize-boot.sh's step 3, run on its own"""

    def run_block(self, enabled, stamp=None):
        text = read(OPT)
        block = text[text.index('# 3. /boot/arco-wifi.txt'):text.index('# 4. Nothing ever re-armed')]
        write(os.path.join(self.d, 'kit', 'arco-firstwifi'), '#!/bin/bash\n', 0o755)
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"; [ "$1" = is-enabled ] && echo %s; exit 0' % enabled)
        script = os.path.join(self.d, 'step3.sh')
        write(script, 'set -uo pipefail\nFAILS=0\nstep_failed(){ FAILS=$((FAILS+1)); }\ninstall(){ :; }\n'
                      'cmp(){ return 0; }\nSELFDIR="%s"\n%s\necho "FAILS=$FAILS"\n'
                      % (os.path.join(self.d, 'kit'), block))
        self.boot = os.path.join(self.d, 'boot')
        write(os.path.join(self.boot, 'arco-wifi.txt'), 'SSID=HomeNet\nPSK=password123\n')
        self.stamp = stamp or os.path.join(self.d, 'lib', 'firstwifi-applied')
        return self.bash([script], ARCO_BOOT_DIRS=self.boot, ARCO_FIRSTWIFI_STAMP=self.stamp)

    def test_switched_off_by_an_older_helper_on_again_with_the_file_recorded(self):
        rc, out = self.run_block('disabled')
        self.assertEqual(rc, 0, out)
        dg = hashlib.sha256(b'SSID=HomeNet\nPSK=password123\n').hexdigest()
        self.assertEqual(read(self.stamp).split(), [dg])
        self.assertIn('systemctl enable arco-base-firstwifi.service', self.log())
        self.assertIn('FAILS=0', out)
        # an enabled unit is left alone
        os.remove(self.stamp)
        open(self.calls, 'w').close()
        rc, out = self.run_block('enabled')
        self.assertNotIn('systemctl enable', self.log())
        self.assertFalse(os.path.exists(self.stamp))

    def test_no_record_no_switch_on(self):
        blocker = os.path.join(self.d, 'lib')
        write(blocker, 'a file where the folder should be\n')
        rc, out = self.run_block('disabled', stamp=os.path.join(blocker, 'firstwifi-applied'))
        self.assertNotIn('systemctl enable', self.log())
        self.assertIn('helper unit stays off', out)
        self.assertIn('FAILS=1', out)


# ---- S5-5 root writes in the owner's folders as the owner ----------------------------------------------------------
class PortalImport(unittest.TestCase):
    def test_no_package_and_no_kit_on_the_path(self):
        src = read(PORTAL_PY)
        self.assertNotIn('from arcoscreen import', src)
        self.assertNotIn('sys.path.insert', src)
        probe = ('import importlib.util, sys\n'
                 'spec = importlib.util.spec_from_file_location("portal_probe", sys.argv[1])\n'
                 'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n'
                 'print("arcoscreen" in sys.modules, sys.argv[2] in sys.path, ascii(m.ssidtext.label(b"Caf\\xc3\\xa9")))\n')
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, 'probe.py')
        write(f, probe)
        r = subprocess.run([sys.executable, '-I', f, PORTAL_PY, ROOT], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode('ascii').split(), ['False', 'False', ascii('Café')])

    def test_started_isolated(self):
        sh = read(PORTAL_SH)
        self.assertEqual(sh.count('python3 -Iu "$DIR/portal.py"'), 2)
        self.assertEqual(sh.count('pkill -f "python3 -Iu $DIR/portal[.]py"'), 2)
        self.assertNotIn('python3 -u ', sh)


class OwnerWritesSource(unittest.TestCase):
    def test_optimize_boot(self):
        text = read(OPT)
        self.assertNotIn('chown "$AUSER":"$AUSER" "$_tries_file"', text)
        self.assertNotIn('chown "$AUSER":"$AUSER" "$AHOME/printer_data/.arco-reconcile-done"', text)
        self.assertIn('| owner_write "$_tries_file"', text)
        self.assertIn('| owner_write "$AHOME/printer_data/.arco-reconcile-done"', text)
        # as the owner, from the owner's home (review 2026-12-14: root's working directory made git die)
        self.assertIn('owner_git(){ ( cd "$AHOME" 2>/dev/null || cd /; as_owner env HOME="$AHOME" git "$@" ); }', text)
        self.assertIn('owner_git config --file "$_gcfg" http.version HTTP/1.1', text)
        self.assertNotIn('chown "$AUSER:$AUSER" "$_gcfg"', text)
        block = text[text.index('_ASLOG="$AHOME/arcoscreen.log"'):text.index('_uid="$(id -u "$AUSER")"')]
        self.assertNotIn(': > "$_ASLOG"', block)
        self.assertNotIn('chown', block)

    def test_rearm(self):
        text = '\n'.join(l for l in read(REARM).splitlines() if not l.lstrip().startswith('#'))     # code only
        self.assertNotIn('chown --reference', text)
        self.assertNotIn('>> "$LOGF"', text)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class OwnerWritesRun(Tmp):
    """id answers 0 (root) and runuser only records what it is asked: the writes go through it"""

    def setUp(self):
        super(OwnerWritesRun, self).setUp()
        self.fake('id', '[ "$1" = -u ] && { echo 0; exit 0; }; exec /usr/bin/id "$@"')
        self.fake('runuser', 'echo "runuser $*" >> "$CALLS"; shift 3; exec "$@"')

    def test_optimize_boot_owner_write(self):
        text = read(OPT)
        funcs = text[text.index('as_owner(){'):text.index('\ninstall(){')]
        target = os.path.join(self.d, 'printer_data', '.arco-reconcile-done')
        os.makedirs(os.path.dirname(target))
        script = os.path.join(self.d, 's.sh')
        write(script, 'AUSER=printeruser\n%s\nprintf %%s abc | owner_write "%s"\n' % (funcs, target))
        rc, out = self.bash([script])
        self.assertEqual(rc, 0, out)
        self.assertIn('runuser -u printeruser -- tee %s' % target, self.log())
        self.assertEqual(read(target), 'abc')

    def test_rearm_log_written_by_the_home_owner(self):
        text = read(REARM)
        head = text[text.index('_KITDIR='):text.index('\n}\n', text.index('say(){')) + 3]
        kit = os.path.join(self.d, 'home', 'arco-unbound', 'scripts')
        os.makedirs(kit)
        script = os.path.join(kit, 'r.sh')
        logf = os.path.join(self.d, 'home', 'printer_data', 'logs', 'arco-wifi-rearm.log')
        self.fake('stat', 'echo homeowner')
        write(script, '%s\nsay hello\n' % head)
        rc, out = self.bash([script])
        self.assertEqual(rc, 0, out)
        self.assertIn('runuser -u homeowner -- tee -a %s' % logf, self.log())
        self.assertIn('hello', read(logf))


if __name__ == '__main__':
    unittest.main()
