"""scripts/wifi-portal/wifi-portal.sh: the hotspot counts as ready only when a phone can really use it.

Ready means: the access point is up, the DHCP server runs with the hotspot address bound, and the portal page
answers over HTTP. A DHCP server that did not start used to be a warning only -- the phone saw a network it could
not join. And when the portal would not stay up, nginx and the normal Wi-Fi stayed stopped and the script still
reported its hotspot. Now a final failure puts nginx and wpa_supplicant back and ends non-zero; the first start
then stays enabled (tests/test_firstrun_display_proof.py) (2026-11-30).

Runs the real script against fakes; needs bash and python3 on a POSIX system
(WSL: python3 -m unittest tests.test_portal_readiness)."""
import os
import shutil
import socket
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTAL = os.path.join(ROOT, 'scripts', 'wifi-portal', 'wifi-portal.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
TMP_FILES = ['/tmp/arco-wifi-networks.json', '/tmp/arco-hostapd.conf', '/tmp/arco-dnsmasq.conf',
             '/tmp/arco-hostapd.log']


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def free_port():
    s = socket.socket()
    s.bind(('localhost', 0))
    port = s.getsockname()[1]
    s.close()
    return port


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class Readiness(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        new = [n for n in TMP_FILES if not os.path.exists(n)]
        self.addCleanup(lambda: [os.remove(n) for n in new if os.path.exists(n)])
        self.bin = os.path.join(self.d, 'bin')
        self.calls = os.path.join(self.d, 'calls.log')
        self.privacy = os.path.join(self.d, 'privacy')
        self.port = free_port()
        open(self.calls, 'w').close()
        real_sleep, real_py = shutil.which('sleep'), shutil.which('python3')
        for name in ('rfkill', 'iw', 'journalctl', 'dmesg', 'hostapd'):
            self.fake(name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        self.fake('wpa_cli', 'exit 1')
        self.fake('hostapd_cli', 'echo state=ENABLED')
        self.fake('sleep', 'exec %s 0.1' % real_sleep)
        # nginx and wpa_supplicant run when the portal starts
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"; exit 0')
        # the address the script puts on wlan0 is what `ip addr show` reports afterwards
        addr = os.path.join(self.d, 'wlan0-addr')
        self.fake('ip', 'echo "ip $*" >> "$CALLS"\ncase "$*" in\n'
                        '  *"addr add "*) echo "$3" > %s ;;\n'
                        '  *"addr flush"*|*"addr del"*) rm -f %s ;;\n'
                        '  *"addr show"*) [ -s %s ] && echo "    inet $(cat %s) scope global wlan0" ;;\n'
                        'esac\nexit 0' % (addr, addr, addr, addr))
        self.dnsmasq_up = os.path.join(self.d, 'dnsmasq-up')
        self.fake('pgrep', 'case "$*" in *dnsmasq*) [ -e %s ];; *) exit 0;; esac' % self.dnsmasq_up)
        self.fake('pkill', 'echo "pkill $*" >> "$CALLS"; case "$*" in *dnsmasq*) rm -f %s;; esac; exit 0'
                  % self.dnsmasq_up)
        self.dnsmasq_ok()
        self.portal('exit 1')
        self.real_py, self.real_sleep = real_py, real_sleep

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def dnsmasq_ok(self):
        self.fake('dnsmasq', 'echo "dnsmasq $*" >> "$CALLS"; : > %s; exit 0' % self.dnsmasq_up)

    def portal(self, body):
        """what portal.py does in this test; everything else python3 is asked goes to the real one"""
        self.fake('python3', 'case "$2" in */portal.py) echo "portal started" >> "$CALLS"\n%s\n;; esac\n'
                             'exec %s "$@"' % (body, shutil.which('python3')))

    def run_portal(self):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls,
                   ARCO_PRIVACY_STATE=self.privacy, ARCO_PORTAL_URL='http://localhost:%d/' % self.port,
                   ARCO_PORTAL_RUN_PARENT=self.d)             # its private run directory (2026-12-14); /run is root's
        r = subprocess.run(['bash', PORTAL], env=env, capture_output=True, text=True, encoding='utf-8', timeout=120)
        with open(self.calls, encoding='utf-8') as fh:
            return r.returncode, r.stdout + r.stderr, fh.read()

    def assertRestored(self, calls):
        tail = calls[calls.rindex('portal started') if 'portal started' in calls else 0:]
        self.assertRegex(tail, r'systemctl (re)?start wpa_supplicant@wlan0')

    # ---- DHCP ---------------------------------------------------------------------------------------------------
    def test_no_dhcp_server_is_no_hotspot(self):
        self.fake('dnsmasq', 'echo "dnsmasq $*" >> "$CALLS"; exit 1')
        rc, out, calls = self.run_portal()
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('portal started', calls, out)
        self.assertNotIn('connect a phone', out)
        self.assertRegex(calls, r'systemctl (re)?start wpa_supplicant@wlan0')

    def test_a_dhcp_server_that_died_is_no_hotspot(self):
        self.fake('dnsmasq', 'echo "dnsmasq $*" >> "$CALLS"; exit 0')         # started, but not running after
        rc, out, calls = self.run_portal()
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('portal started', calls, out)

    # ---- the portal page -----------------------------------------------------------------------------------------
    def test_a_portal_that_will_not_stay_up_puts_the_services_back(self):
        rc, out, calls = self.run_portal()                                     # portal.py exits at once, 3 times
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(calls.count('portal started'), 3, out)
        self.assertIn('systemctl start nginx', calls)
        self.assertRestored(calls)
        self.assertNotIn('the portal answers', out)

    def test_a_portal_that_never_answers_is_restarted_then_given_up(self):
        killed = os.path.join(self.d, 'killed')
        self.fake('pkill', 'echo "pkill $*" >> "$CALLS"; case "$*" in *dnsmasq*) rm -f %s;; esac\n'
                           '[ "$1" = -f ] && : > %s; exit 0' % (self.dnsmasq_up, killed))
        self.portal('rm -f %s; while [ ! -e %s ]; do %s 0.05; done; rm -f %s; exit 0'
                    % (killed, killed, self.real_sleep, killed))
        rc, out, calls = self.run_portal()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(calls.count('portal started'), 3, out)
        self.assertIn('does not answer', out)
        self.assertIn('systemctl start nginx', calls)
        self.assertRestored(calls)

    def test_a_portal_that_answers_is_reported_ready(self):
        # it serves for a while, then the owner switches the privacy mode on: the script ends quietly
        self.portal('%s -m http.server %d --bind localhost >/dev/null 2>&1 & srv=$!\n'
                    '%s 4; kill $srv; : > %s; exit 0' % (self.real_py, self.port, self.real_sleep, self.privacy))
        rc, out, calls = self.run_portal()
        self.assertEqual(rc, 0, out)
        self.assertIn('the portal answers', out)
        self.assertEqual(calls.count('portal started'), 1, out)


if __name__ == '__main__':
    unittest.main()
