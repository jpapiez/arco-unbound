"""While the display's privacy mode is on, no Wi-Fi setup path brings a network up.

The privacy helper (scripts/arco-privacy.sh) holds the system units, but the kit's own setup paths went past it:
the phone portal unblocks the radio and runs a hostapd of its own, the re-arm enables and starts the first start,
/boot/arco-wifi.txt restarts wpa_supplicant, a stick seed restarts it as well. Each of them now looks at the state
file itself (and the helper holds their units too, tests/test_privacy_helper.py):

  scripts/wifi-portal/wifi-portal.sh   exits 0 before touching anything; takes the access point down when the mode
                                       is switched on while it is up
  scripts/arco-wifi-rearm.sh           exits 0, arms nothing
  scripts/arco-firstwifi               exits 0, writes nothing
  scripts/arco-firstrun.sh             exits 0 at once, stays enabled for the boot after the mode is off
  scripts/apply-selfflash-seed.sh      writes the Wi-Fi config, starts nothing

The shell tests run the scripts against fakes and need bash and python3 on a POSIX system
(WSL: python3 -m unittest tests.test_privacy_blocks_setup)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
PORTAL = os.path.join(SCRIPTS, 'wifi-portal', 'wifi-portal.sh')
REARM = os.path.join(SCRIPTS, 'arco-wifi-rearm.sh')
FIRSTWIFI = os.path.join(SCRIPTS, 'arco-firstwifi')
FIRSTRUN = os.path.join(SCRIPTS, 'arco-firstrun.sh')
SEED = os.path.join(SCRIPTS, 'apply-selfflash-seed.sh')
HELPER = os.path.join(SCRIPTS, 'arco-privacy.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
STATE = '/var/lib/arco-unbound/privacy'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


class Contract(unittest.TestCase):
    """the scripts look at the helper's own state file, and the helper holds their units"""

    def test_same_state_file_everywhere(self):
        self.assertIn('\nSTATE=%s\n' % STATE, read(HELPER))
        for path in (PORTAL, REARM, FIRSTWIFI, FIRSTRUN, SEED):
            self.assertRegex(read(path), r'\nPRIVACY_STATE="?\$\{ARCO_PRIVACY_STATE:-%s\}"?\n' % re.escape(STATE), path)

    def test_helper_holds_the_kit_setup_units(self):
        h = read(HELPER)
        units = ' '.join(re.findall(r'^HOLD_UNITS="([^"]*)"$', h, re.M))
        for unit in ('arco-firstrun.service', 'arco-wifi-rearm.service', 'arco-base-firstwifi.service',
                     'hostapd.service', 'wpa_supplicant@.service'):
            self.assertIn(unit, units.replace('$HOLD_UNITS', '').split())
        # and those are the names the units really have
        self.assertTrue(os.path.exists(os.path.join(ROOT, 'system', 'arco-firstrun.service')))
        self.assertIn('"$SD/arco-wifi-rearm.service"', read(os.path.join(SCRIPTS, 'optimize-boot.sh')))
        # the helper stays enabled since 2026-12-14 (audit 5 W5-7); its unit name is the one optimize-boot.sh enables
        self.assertIn('systemctl enable arco-base-firstwifi.service', read(os.path.join(SCRIPTS, 'optimize-boot.sh')))

    def test_checked_before_anything_is_touched(self):
        for path, first in ((PORTAL, 'systemctl stop hostapd'), (PORTAL, 'rfkill unblock'),
                            (REARM, 'systemctl '), (FIRSTWIFI, 'C=${ARCO_FIRSTWIFI_SRC'),
                            (FIRSTRUN, 'ssh-keygen -A')):
            text = read(path)
            self.assertLess(text.index('if [ -e "$PRIVACY_STATE" ]') if 'if [ -e "$PRIVACY_STATE" ]' in text
                            else text.index('if privacy_on; then'), text.index(first), (path, first))

    def test_the_portal_watches_while_the_access_point_is_up(self):
        text = read(PORTAL)
        watch = text.index('PRIVACY_WATCH=$!')
        self.assertLess(text.index('dump_diag "AP UP'), watch)
        self.assertLess(watch, text.index('python3 -Iu "$DIR/portal.py"'))
        # the one EXIT trap (cleanup, 2026-12-14) takes the watcher down along with the run directory
        self.assertIn('[ -n "$PRIVACY_WATCH" ] && kill "$PRIVACY_WATCH" 2>/dev/null', text)
        self.assertIn('trap cleanup EXIT', text)


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class Scripts(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.calls = os.path.join(self.d, 'calls.log')
        open(self.calls, 'w').close()
        self.state = os.path.join(self.d, 'privacy')
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"; [ "$1" = is-active ] && exit 3; '
                               '[ "$1" = is-enabled ] && exit 1; exit 0')

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def env(self, **extra):
        e = dict(os.environ)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e['CALLS'] = self.calls
        e['ARCO_PRIVACY_STATE'] = self.state
        e.update(extra)
        return e

    def on(self):
        write(self.state, 'version=1\nservices=wpa_supplicant@wlan0.service\nup=wlan0\nwlan_soft_blocked=no\n')

    def run_script(self, script, timeout=60, **extra):
        r = subprocess.run(['bash', script], env=self.env(**extra), capture_output=True, text=True,
                           encoding='utf-8', timeout=timeout)
        return r.returncode, r.stdout + r.stderr

    def log(self):
        return read(self.calls)

    # ---- the phone portal -------------------------------------------------------------------------------------
    def portal_fakes(self):
        for name in ('rfkill', 'iw', 'dnsmasq', 'hostapd', 'journalctl', 'dmesg'):
            self.fake(name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        # the hotspot address the script puts on wlan0 is reported back: its DHCP check looks for it
        addr = os.path.join(self.d, 'wlan0-addr')
        self.fake('ip', 'echo "ip $*" >> "$CALLS"\ncase "$*" in *"addr add "*) echo "$3" > "%s" ;;\n'
                        '  *"addr show"*) [ -s "%s" ] && echo "    inet $(cat "%s") scope global wlan0" ;; esac\nexit 0'
                  % (addr, addr, addr))
        self.fake('wpa_cli', 'echo "wpa_cli $*" >> "$CALLS"; exit 1')
        self.fake('pgrep', 'echo "pgrep $*" >> "$CALLS"; exit 0')
        self.fake('hostapd_cli', 'echo state=ENABLED')
        self.fake('sleep', 'exec %s 0.05' % shutil.which('sleep'))
        self.killed = os.path.join(self.d, 'portal-killed')
        # pkill -f is the watcher taking the portal down
        self.fake('pkill', 'echo "pkill $*" >> "$CALLS"; [ "$1" = -f ] && : > "%s"; exit 0' % self.killed)
        # the portal itself: the owner switches the privacy mode on on the display while it waits for a phone
        self.fake('python3', 'case "$2" in */portal.py) echo "portal started" >> "$CALLS"; : > "%s"\n'
                             '  while [ ! -e "%s" ]; do %s 0.05; done; exit 0 ;; esac\nexec %s "$@"'
                  % (self.state, self.killed, shutil.which('sleep'), shutil.which('python3')))

    def keep_tmp(self):
        names = ['/tmp/arco-wifi-networks.json', '/tmp/arco-hostapd.conf', '/tmp/arco-dnsmasq.conf',
                 '/tmp/arco-hostapd.log']
        new = [n for n in names if not os.path.exists(n)]
        self.addCleanup(lambda: [os.remove(n) for n in new if os.path.exists(n)])

    def test_portal_touches_nothing_while_privacy_is_on(self):
        self.portal_fakes()
        self.on()
        rc, out = self.run_script(PORTAL)
        self.assertEqual(rc, 0, out)
        self.assertIn('privacy mode is on', out)
        self.assertEqual(self.log(), '')                    # no rfkill, no hostapd, not even a systemctl stop

    def test_portal_goes_down_when_privacy_is_switched_on(self):
        self.portal_fakes()
        self.keep_tmp()
        # its private run directory (2026-12-14): under the test directory, /run is root's
        rc, out = self.run_script(PORTAL, timeout=60, ARCO_PORTAL_RUN_PARENT=self.d)
        self.assertEqual(rc, 0, out)
        self.assertIn('taking the setup access point down', out)
        self.assertIn('the setup portal stays down', out)
        c = self.log()
        self.assertEqual(c.count('portal started'), 1)         # no retry
        self.assertEqual(c.count('pkill -f'), 1)
        after = c[c.index('portal started'):]
        self.assertIn('pkill -x hostapd', after)
        self.assertIn('pkill -x dnsmasq', after)

    # ---- the re-arm, /boot/arco-wifi.txt, the first start -----------------------------------------------------
    def test_rearm_arms_nothing(self):
        self.on()
        wpa = os.path.join(self.d, 'wpa.conf')
        write(wpa, 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\n')
        logf = os.path.join(self.d, 'rearm.log')
        rc, out = self.run_script(REARM, ARCO_WPA_CONF=wpa, ARCO_REARM_LOG=logf)
        self.assertEqual(rc, 0, out)
        self.assertIn('privacy mode is on', out)
        self.assertIn('privacy mode is on', read(logf))
        self.assertEqual(self.log(), '')

    def test_firstwifi_writes_and_starts_nothing(self):
        self.on()
        self.fake('iw', 'echo "iw $*" >> "$CALLS"')
        src = os.path.join(self.d, 'arco-wifi.txt')
        write(src, 'SSID=HomeNet\r\nPSK=password123\r\nCOUNTRY=DE\r\n')
        wpa = os.path.join(self.d, 'wpa.conf')
        rc, out = self.run_script(FIRSTWIFI, ARCO_FIRSTWIFI_SRC=src, ARCO_FIRSTWIFI_WPA=wpa)
        self.assertEqual(rc, 0, out)
        self.assertIn('privacy mode is on', out)
        self.assertFalse(os.path.exists(wpa))
        self.assertEqual(self.log(), '')                    # not disabled either: it runs after the mode is off
        self.assertTrue(os.path.exists(src))

    def test_firstrun_does_not_run(self):
        self.on()
        # a copy, so that a broken check could not reach the real resize, guards or portal next to it
        copy = os.path.join(self.d, 'kit', 'scripts', 'arco-firstrun.sh')
        write(copy, read(FIRSTRUN), 0o755)
        for name in ('ssh-keygen', 'udevadm', 'ip', 'wpa_cli', 'runuser', 'sleep'):
            self.fake(name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        rc, out = self.run_script(copy, timeout=30, ARCO_FLASH_WAIT_START='0', ARCO_DISPLAY_SETUP_WINDOW='0')
        self.assertEqual(rc, 0, out)
        self.assertIn('privacy mode is on', out)
        self.assertEqual(self.log(), '')                    # not disabled: it runs at the first boot after

    # ---- a seed on the stick ------------------------------------------------------------------------------------
    def seed_env(self):
        self.mp = os.path.join(self.d, 'stick')
        os.makedirs(self.mp)
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')
        return dict(WPA=self.wpa, ARCO_SKIP_STAMP=os.path.join(self.d, 'run', 'skip'),
                    ARCO_SEED_STAMP=os.path.join(self.d, 'lib', 'seed-applied'),
                    ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                    ARCO_FLASH_FORCE=os.path.join(self.d, 'force'), ARCO_USB_DIRS=self.mp, ARCO_USB_WAIT='0')

    def test_seed_is_written_but_not_started(self):
        env = self.seed_env()
        write(os.path.join(self.mp, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\nCOUNTRY=DE\n')
        self.on()
        rc, out = self.run_script(SEED, **env)
        self.assertEqual(rc, 0, out)
        self.assertIn('\tssid="HomeNet"\n\tpsk="password123"\n', read(self.wpa))
        self.assertIn('privacy mode is on', out)
        self.assertNotIn('wpa_supplicant', self.log())

    def test_installer_wifi_is_written_but_not_started(self):
        env = self.seed_env()
        write(os.path.join(self.mp, '.arco-skip-portal'), '')
        write(os.path.join(self.mp, '.arco-wifi.conf'), 'network={\n\tssid="HomeNet"\n\tpsk="password123"\n}\n')
        self.on()
        rc, out = self.run_script(SEED, **env)
        self.assertEqual(rc, 0, out)
        self.assertIn('ssid="HomeNet"', read(self.wpa))
        self.assertIn('privacy mode is on', out)
        self.assertNotIn('wpa_supplicant', self.log())

    def test_seed_without_privacy_still_starts_the_wifi(self):
        env = self.seed_env()
        write(os.path.join(self.mp, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\n')
        rc, out = self.run_script(SEED, **env)
        self.assertEqual(rc, 0, out)
        self.assertIn('systemctl restart wpa_supplicant@wlan0', self.log())
        self.assertNotIn('privacy', out)


if __name__ == '__main__':
    unittest.main()
