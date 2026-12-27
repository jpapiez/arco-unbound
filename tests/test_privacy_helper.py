"""scripts/arco-privacy.sh, the root helper behind the display's privacy mode.

The helper has fixed paths and a fixed PATH (it runs as root through sudo without a password), so the test runs a
COPY with exactly those lines pointed at a temporary tree and at fakes for systemctl, rfkill, ip, networkctl, pgrep,
curl and id. The installed helper has no such switch. Needs bash with GNU tools and flock
(WSL: python3 -m unittest tests.test_privacy_helper)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'arco-privacy.sh')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('flock')

FIXED = {
    'PATH': 'PATH=/usr/sbin:/usr/bin:/sbin:/bin',
    'STATE': 'STATE=/var/lib/arco-unbound/privacy',
    'NET_FILE': 'NET_FILE=/etc/systemd/network/00-arco-privacy.network',
    'UNIT_DIR': 'UNIT_DIR=/etc/systemd/system',
    'SYS_NET': 'SYS_NET=/sys/class/net',
    'LOCK': 'LOCK=/run/arco-privacy.lock',
}


# the kit's own units that bring a network up: the first start runs the phone setup portal, the re-arm enables
# and starts the first start, the base image's unit runs scripts/arco-firstwifi
KIT_SETUP_DROPINS = ['arco-firstrun.service.d/50-arco-privacy.conf', 'arco-wifi-rearm.service.d/50-arco-privacy.conf',
                     'arco-base-firstwifi.service.d/50-arco-privacy.conf']


def src():
    with open(SCRIPT, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def read(path):
    with open(path) as fh:
        return fh.read()


class Contract(unittest.TestCase):
    """what the display calls and what optimize-boot.sh installs agree with the helper"""

    def test_display_calls_the_installed_path(self):
        with open(os.path.join(ROOT, 'arcoscreen', 'ownpages.py'), encoding='utf-8') as fh:
            pages = fh.read()
        m = re.search(r"^PRIVACY_HELPER = \['sudo', '-n', '([^']+)'\]", pages, re.M)
        self.assertTrue(m)
        self.assertEqual(m.group(1), '/usr/local/sbin/arco-privacy')
        # the two words it appends
        self.assertIn("self.run_privacy('off' if on else 'on')", pages)

    def test_optimize_boot_installs_it_with_a_narrow_sudoers_rule(self):
        with open(os.path.join(ROOT, 'scripts', 'optimize-boot.sh'), encoding='utf-8') as fh:
            ob = fh.read()
        self.assertIn('_PV_SRC="$SELFDIR/arco-privacy.sh"', ob)
        self.assertIn('install -o root -g root -m 755 "$_PV_SRC" /usr/local/sbin/arco-privacy', ob)
        rule = re.search(r'_pv_rule="([^"]+)"', ob).group(1)
        self.assertEqual(rule, '$AUSER ALL=(root) NOPASSWD: /usr/local/sbin/arco-privacy on, '
                               '/usr/local/sbin/arco-privacy off, /usr/local/sbin/arco-privacy status, '
                               '/usr/local/sbin/arco-privacy wifi-reset')   # the factory reset (2026-12-14)
        self.assertIn('visudo -cqf "$_pv_tmp"', ob)

    def test_fixed_paths_and_no_environment(self):
        s = src()
        for line in FIXED.values():
            self.assertEqual(len(re.findall('^' + re.escape(line) + '$', s, re.M)), 1, line)
        self.assertIn('\nset -u\n', s)
        self.assertNotRegex(s, r'\$\{?(ARCO_|HOME|USER|SUDO_)')


@unittest.skipUnless(POSIX, 'needs bash and flock on a POSIX system')
class Helper(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        self.active = os.path.join(self.d, 'active')       # one empty file per active unit
        self.net = os.path.join(self.d, 'sys', 'class', 'net')
        self.log = os.path.join(self.d, 'calls.log')
        self.rf = os.path.join(self.d, 'rfkill')
        self.state = os.path.join(self.d, 'var', 'privacy')
        self.netfile = os.path.join(self.d, 'network', '00-arco-privacy.network')
        self.units = os.path.join(self.d, 'units')
        os.makedirs(self.bin)
        os.makedirs(self.active)
        for u in ('wpa_supplicant@wlan0.service', 'systemd-networkd.service'):
            write(os.path.join(self.active, u), '')
        for name, typ, flags in (('lo', 772, '0x9'), ('eth0', 1, '0x1003'), ('wlan0', 1, '0x1003'),
                                 ('can0', 280, '0xc1'), ('enx001122', 1, '0x1002')):
            write(os.path.join(self.net, name, 'type'), '%d\n' % typ)
            write(os.path.join(self.net, name, 'flags'), flags + '\n')
        write(self.rf, 'no\n')
        self.fake('id', 'echo 0')
        self.fake('systemctl', r'''
echo "systemctl $*" >> "{log}"
A="{active}"
case "$1" in
  is-active) [ "$2" = --quiet ] && shift; [ -e "$A/$2" ] ;;
  list-units) for f in "$A"/*; do n=${{f##*/}}; case "$n" in wpa_supplicant*|NetworkManager.service|hostapd.service)
                echo "$n loaded active running $n";; esac; done ;;
  stop) rm -f "$A/$2" ;;
  start) : > "$A/$2" ;;
  *) : ;;
esac'''.format(log=self.log, active=self.active))
        self.fake('rfkill', r'''
echo "rfkill $*" >> "{log}"
case "$1" in
  list) [ -e /dev/null ] && printf '0: phy0: Wireless LAN\n\tSoft blocked: %s\n\tHard blocked: no\n' "$(cat "{rf}")" ;;
  block) echo yes > "{rf}" ;;
  unblock) echo no > "{rf}" ;;
esac'''.format(log=self.log, rf=self.rf))
        self.fake('ip', r'''
echo "ip $*" >> "{log}"
if [ "$1 $2" = "link set" ]; then
  f="{net}/$4/flags"; [ -e "$f" ] || exit 1
  case "$5" in down) echo 0x1002 > "$f" ;; up) echo 0x1003 > "$f" ;; esac
fi'''.format(log=self.log, net=self.net))
        self.fake('networkctl', 'echo "networkctl $*" >> "%s"' % self.log)
        self.fake('pgrep', 'exit 1')
        self.fake('curl', 'exit 7')
        s = src()
        repl = {
            'PATH': 'PATH=%s:/usr/sbin:/usr/bin:/sbin:/bin' % self.bin,
            'STATE': 'STATE=%s' % self.state,
            'NET_FILE': 'NET_FILE=%s' % self.netfile,
            'UNIT_DIR': 'UNIT_DIR=%s' % self.units,
            'SYS_NET': 'SYS_NET=%s' % self.net,
            'LOCK': 'LOCK=%s' % os.path.join(self.d, 'lock'),
        }
        for k, line in FIXED.items():
            self.assertEqual(s.count(line), 1, line)
            s = s.replace(line, repl[k])
        self.copy = os.path.join(self.d, 'arco-privacy')
        write(self.copy, s, 0o755)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body.strip('\n') + '\n', 0o755)

    def run_helper(self, *args):
        # a useless PATH must not matter: the helper sets its own (BASH_ENV and the like sudo removes)
        env = {'PATH': '/nonexistent', 'IFS': 'x'}
        return subprocess.run(['/bin/bash', self.copy] + list(args), env=env, capture_output=True, text=True)

    def flags(self, iface):
        return read(os.path.join(self.net, iface, 'flags')).strip()

    def calls(self):
        return read(self.log) if os.path.exists(self.log) else ''

    def dropins(self):
        out = []
        for root, _, files in os.walk(self.units):
            out += [os.path.relpath(os.path.join(root, f), self.units) for f in files]
        return sorted(out)

    def test_on_switches_everything_off_and_remembers(self):
        r = self.run_helper('on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], 'on')
        st = read(self.state)
        self.assertIn('services=wpa_supplicant@wlan0.service\n', st)
        self.assertIn('up=eth0 wlan0\n', st)
        self.assertIn('wlan_soft_blocked=no\n', st)
        self.assertEqual(self.flags('eth0'), '0x1002')
        self.assertEqual(self.flags('wlan0'), '0x1002')
        self.assertEqual(self.flags('can0'), '0xc1')            # CAN stays: Klipper may print over it
        self.assertNotIn('dev lo', self.calls())
        self.assertNotIn('dev can0', self.calls())
        self.assertEqual(read(self.rf).strip(), 'yes')
        self.assertFalse(os.path.exists(os.path.join(self.active, 'wpa_supplicant@wlan0.service')))
        self.assertTrue(os.path.exists(os.path.join(self.active, 'systemd-networkd.service')))
        # what holds at boot and for a USB adapter plugged in later
        net = read(self.netfile)
        self.assertIn('ActivationPolicy=always-down', net)
        self.assertIn('Type=!loopback can', net)
        self.assertEqual(self.dropins(), sorted([
            'NetworkManager.service.d/50-arco-privacy.conf', 'hostapd.service.d/50-arco-privacy.conf',
            'systemd-networkd-wait-online.service.d/50-arco-privacy.conf',
            'systemd-networkd.service.d/50-arco-privacy.conf', 'wpa_supplicant.service.d/50-arco-privacy.conf',
            'wpa_supplicant@.service.d/50-arco-privacy.conf'] + KIT_SETUP_DROPINS))
        self.assertIn('ConditionPathExists=!%s' % self.state,
                      read(os.path.join(self.units, 'wpa_supplicant@.service.d', '50-arco-privacy.conf')))
        self.assertIn('rfkill block wlan',
                      read(os.path.join(self.units, 'systemd-networkd.service.d', '50-arco-privacy.conf')))
        self.assertIn('systemctl daemon-reload', self.calls())
        self.assertIn('networkctl reload', self.calls())
        self.assertEqual(self.run_helper('status').stdout, 'on\n')

    def test_off_restores_exactly_what_was_there(self):
        self.assertEqual(self.run_helper('on').returncode, 0)
        r = self.run_helper('off')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], 'off')
        self.assertEqual(self.flags('eth0'), '0x1003')
        self.assertEqual(self.flags('wlan0'), '0x1003')
        self.assertEqual(self.flags('enx001122'), '0x1002')     # was down before, stays down
        self.assertEqual(read(self.rf).strip(), 'no')
        self.assertTrue(os.path.exists(os.path.join(self.active, 'wpa_supplicant@wlan0.service')))
        self.assertFalse(os.path.exists(self.state))
        self.assertFalse(os.path.exists(self.netfile))
        self.assertEqual(self.dropins(), [])
        self.assertIn('networkctl reconfigure eth0', self.calls())
        self.assertEqual(self.run_helper('status').stdout, 'off\n')

    def test_radio_blocked_before_stays_blocked(self):
        write(self.rf, 'yes\n')
        self.assertEqual(self.run_helper('on').returncode, 0)
        self.assertIn('wlan_soft_blocked=yes\n', read(self.state))
        self.assertEqual(self.run_helper('off').returncode, 0)
        self.assertEqual(read(self.rf).strip(), 'yes')
        self.assertNotIn('rfkill unblock', self.calls())

    def test_second_on_keeps_the_first_record(self):
        self.assertEqual(self.run_helper('on').returncode, 0)
        first = read(self.state)
        r = self.run_helper('on')                                 # e.g. after a restart
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(read(self.state), first)
        self.run_helper('off')
        self.assertTrue(os.path.exists(os.path.join(self.active, 'wpa_supplicant@wlan0.service')))

    def test_off_when_not_on(self):
        r = self.run_helper('off')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], 'off')
        self.assertNotIn('systemctl start', self.calls())
        self.assertEqual(self.flags('eth0'), '0x1003')

    def test_status_off_changes_nothing(self):
        r = self.run_helper('status')
        self.assertEqual((r.returncode, r.stdout), (0, 'off\n'))
        self.assertEqual(self.calls(), '')

    def test_wrong_arguments_are_refused(self):
        for args in ([], ['ON'], ['on', 'off'], ['--help'], ['on '], ['status', 'x'], ['../on'], ['']):
            r = self.run_helper(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn('usage', r.stderr)
        self.assertFalse(os.path.exists(self.state))
        self.assertEqual(self.calls(), '')

    def test_refused_while_an_update_downloads(self):
        write(os.path.join(self.active, 'arco-kit-update.service'), '')
        r = self.run_helper('on')
        self.assertEqual(r.returncode, 3)
        self.assertIn('update', r.stderr)
        self.assertFalse(os.path.exists(self.state))
        self.assertEqual(self.flags('wlan0'), '0x1003')
        os.remove(os.path.join(self.active, 'arco-kit-update.service'))
        self.fake('curl', 'echo \'{"result": {"busy": true, "version_info": {}}}\'')
        self.assertEqual(self.run_helper('on').returncode, 3)
        self.fake('curl', 'echo \'{"result": {"busy": false, "version_info": {}}}\'')
        self.assertEqual(self.run_helper('on').returncode, 0)

    def test_off_never_refused_for_an_update(self):
        self.assertEqual(self.run_helper('on').returncode, 0)
        self.fake('pgrep', 'exit 0')                              # "apt is running"
        self.assertEqual(self.run_helper('off').returncode, 0)
        self.assertEqual(self.flags('wlan0'), '0x1003')

    def test_tampered_state_starts_nothing_foreign(self):
        self.assertEqual(self.run_helper('on').returncode, 0)
        write(self.state, 'services=evil.service wpa_supplicant@wlan0.service;touch$IFS/tmp/x\n'
                          'up=eth0 ../../x $(id)\n')
        self.assertEqual(self.run_helper('off').returncode, 0)
        c = self.calls()
        self.assertNotIn('evil', c)
        self.assertNotIn('../../x', c)
        self.assertNotIn('$(id)', c)
        self.assertIn('ip link set dev eth0 up', c)

    def test_kit_setup_units_are_held_and_released(self):
        """the first start (phone portal), the portal re-arm and the /boot/arco-wifi.txt helper do not start
        while privacy is on; "off" removes their holds and starts none of them"""
        self.assertEqual(self.run_helper('on').returncode, 0)
        for rel in KIT_SETUP_DROPINS:
            text = read(os.path.join(self.units, rel))
            self.assertIn('[Unit]\nConditionPathExists=!%s\n' % self.state, text, rel)
        self.assertEqual(self.run_helper('off').returncode, 0)
        self.assertEqual(self.dropins(), [])
        c = self.calls()
        for unit in ('arco-firstrun', 'arco-wifi-rearm', 'arco-base-firstwifi'):
            self.assertNotIn('start %s' % unit, c)

    def test_runs_only_as_root(self):
        self.fake('id', 'echo 1000')
        self.assertEqual(self.run_helper('on').returncode, 1)
        self.assertFalse(os.path.exists(self.state))


if __name__ == '__main__':
    unittest.main()
