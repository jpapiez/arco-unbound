"""scripts/arco-firstrun.sh, an offline first start: the setup stays on the display only on proof that the panel talks.

A running arcoscreen service is no such proof: it runs with no panel attached, with a panel that never answers, and
through a flash that never ends. Proof is what arcoscreen writes once the panel really answered in this boot: the
display version marker (~/.config/arcoscreen/display.version) or `done` in its flash state file. Without it, after
a bounded wait, the phone portal starts. A flash that runs within its time limit is still waited for, and a display
that works keeps the setup (2026-11-30).

The script runs as a copy with its home and Wi-Fi config moved into a temp dir, against fakes; `sleep` is a fake
clock that plays arcoscreen's part (a hook writes the state files at given seconds). Needs bash on a POSIX system
(WSL: python3 -m unittest tests.test_firstrun_display_proof)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
FIRSTRUN = os.path.join(SCRIPTS, 'arco-firstrun.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
HOME_LINE = 'AHOME=/home/$AUSER\n'
WPA_LINE = 'WPA=/etc/wpa_supplicant/wpa_supplicant-wlan0.conf\n'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


class Paths(unittest.TestCase):
    """the copy below only works while the script keeps these lines; the proof is the file arcoscreen writes"""

    def test_lines_the_harness_replaces(self):
        s = read(FIRSTRUN)
        self.assertTrue('\n' + HOME_LINE in s, HOME_LINE)
        self.assertTrue('\n' + WPA_LINE in s, WPA_LINE)

    def test_proof_is_the_marker_arcoscreen_writes(self):
        fw = read(os.path.join(ROOT, 'arcoscreen', 'ownfirmware.py'))
        self.assertIn("FW_MARKER = os.path.expanduser('~/.config/arcoscreen/display.version')", fw)
        self.assertTrue('FW_MARKER="$AHOME/.config/arcoscreen/display.version"' in read(FIRSTRUN))


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class OfflineFirstStart(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.home = os.path.join(self.d, 'home')
        self.bin = os.path.join(self.d, 'bin')
        self.kit = os.path.join(self.d, 'kit', 'scripts')
        self.calls = os.path.join(self.d, 'calls.log')
        self.clock = os.path.join(self.d, 'clock')
        self.active = os.path.join(self.d, 'arcoscreen-active')
        self.state = os.path.join(self.home, '.arco-unbound', 'display-flash.state')
        self.marker = os.path.join(self.home, '.config', 'arcoscreen', 'display.version')
        self.first = os.path.join(self.home, '.arco-unbound', 'first-setup')
        os.makedirs(self.bin)
        open(self.calls, 'w').close()
        # the image ships the hold and first-setup, and nothing else of the display's
        write(os.path.join(self.home, '.arco-unbound', 'display-flash.hold'), '')
        write(self.first, '')
        s = read(FIRSTRUN)
        s = s.replace(HOME_LINE, 'AHOME=%s\n' % self.home)
        s = s.replace(WPA_LINE, 'WPA=%s\n' % os.path.join(self.d, 'wpa.conf'))
        write(os.path.join(self.kit, 'arco-firstrun.sh'), s, 0o755)
        write(os.path.join(self.kit, 'apply-selfflash-seed.sh'), 'exit 0\n', 0o755)
        write(os.path.join(self.kit, 'wifi-portal', 'wifi-portal.sh'),
              'echo "portal at $(cat "$CLOCK")" >> "$CALLS"\n', 0o755)
        for name in ('ssh-keygen', 'udevadm', 'wpa_cli'):
            self.fake(name, 'exit 0')
        # an address on wlan0 while the file $NET exists (a hook can take the network away), none otherwise
        self.net = os.path.join(self.d, 'net-up')
        self.fake('ip', 'if [ -e "$NET" ]; then case "$*" in *wlan0*|*"scope global"*) '
                        'echo "    inet ADDR/24 scope global wlan0";; esac; fi; exit 0')
        self.fake('id', 'echo 1000')
        self.fake('runuser', '[ -e "$ACTIVE" ]')                     # systemctl --user is-active arcoscreen
        self.fake('systemctl', 'echo "systemctl $*" >> "$CALLS"; exit 0')
        # the clock: every sleep moves it on, then arcoscreen (the hook) does what it does at that second
        self.fake('sleep', 't=$(cat "$CLOCK" 2>/dev/null || echo 0); s=${1%%.*}; t=$((t + ${s:-0}))\n'
                           'echo "$t" > "$CLOCK"\nbash "$HOOK" "$t"\nexit 0')
        self.hook('')

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def hook(self, body):
        write(os.path.join(self.d, 'hook.sh'), 't=$1\n' + body + '\n')

    def run_firstrun(self, **extra):
        env = dict(os.environ)
        env.update(PATH=self.bin + os.pathsep + env.get('PATH', ''), CALLS=self.calls, CLOCK=self.clock,
                   HOOK=os.path.join(self.d, 'hook.sh'), ACTIVE=self.active, STATE=self.state,
                   MARKER=self.marker, FIRST=self.first, NET=self.net,
                   ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'),
                   ARCO_FLASH_WAIT_MAX='600', ARCO_DISPLAY_SETUP_WINDOW='300')
        env.update(extra)
        r = subprocess.run(['bash', os.path.join(self.kit, 'arco-firstrun.sh')], env=env, capture_output=True,
                           text=True, encoding='utf-8', timeout=180)
        return r.returncode, r.stdout + r.stderr, read(self.calls)

    def assertPortal(self, out, calls):
        self.assertIn('portal at', calls, out)
        self.assertNotIn('the first-run setup is on the display', out)

    def assertDisplay(self, out, calls):
        self.assertNotIn('portal at', calls, out)
        self.assertIn('the first-run setup is on the display', out)

    # ---- the audit's cases: a service that runs is not a display that works ----------------------------------------
    def test_a_flash_that_never_ends_opens_the_portal(self):
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$STATE" ] && echo "running 1" > "$STATE"; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)
        # not before the flash had its time
        self.assertGreaterEqual(int(calls.split('portal at ')[1].split()[0]), 600, out)

    def test_no_word_from_arcoscreen_opens_the_portal(self):
        open(self.active, 'w').close()
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)
        self.assertNotIn('systemctl disable arco-firstrun.service', calls)   # the portal reboots; next boot again

    def test_a_marker_from_before_this_boot_is_no_proof(self):
        open(self.active, 'w').close()
        write(self.marker, '1.0.9\n')
        write(self.state, 'done 0\n')
        os.utime(self.marker, (1000, 1000))
        os.utime(self.state, (1000, 1000))
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)

    def test_a_failed_flash_opens_the_portal(self):
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$STATE" ] && echo "running 1" > "$STATE"\n'
                  '[ "$t" -ge 60 ] && echo "failed 1" > "$STATE"; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)

    def test_proof_without_the_service_opens_the_portal(self):
        self.hook('[ "$t" -ge 5 ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
                  'echo 1.0.9 > "$MARKER"; }; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)

    # ---- what must keep working --------------------------------------------------------------------------------
    def test_a_panel_that_answers_keeps_the_setup_on_the_display(self):
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
                  'echo 1.0.9 > "$MARKER"; }\n[ "$t" -ge 100 ] && { : > "$FIRST.shown"; rm -f "$FIRST"; }; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)
        self.assertIn('setup done on the display', out)
        self.assertIn('systemctl disable arco-firstrun.service', calls)

    def test_the_marker_alone_is_proof(self):
        # the panel already runs the kit's version and the state said `done` before: only the marker is rewritten
        open(self.active, 'w').close()
        write(self.state, 'done 0\n')
        os.utime(self.state, (1000, 1000))
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$MARKER" ] && { mkdir -p "$(dirname "$MARKER")"; echo 1.0.9 > "$MARKER"; }\n'
                  '[ "$t" -ge 100 ] && { : > "$FIRST.shown"; rm -f "$FIRST"; }; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)

    def test_a_flash_within_its_time_limit_is_waited_for(self):
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$STATE" ] && echo "running 1" > "$STATE"\n'
                  '[ "$t" -ge 450 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
                  'echo 1.0.9 > "$MARKER"; }\n[ "$t" -ge 700 ] && { : > "$FIRST.shown"; rm -f "$FIRST"; }; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)
        self.assertIn('setup done on the display', out)

    def test_a_flash_that_starts_late_is_waited_for(self):
        # arcoscreen decided after the first wait was over (Moonraker slow to answer): its flash is waited for too
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 185 ] && [ ! -e "$STATE" ] && echo "running 1" > "$STATE"\n'
                  '[ "$t" -ge 600 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
                  'echo 1.0.9 > "$MARKER"; }\n[ "$t" -ge 800 ] && { : > "$FIRST.shown"; rm -f "$FIRST"; }; exit 0')
        rc, out, calls = self.run_firstrun(ARCO_DISPLAY_PROOF_WAIT='60')
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)

    # ---- reachability is checked again after the display step (2026-11-30) -------------------------------------------
    def wifi_configured(self):
        write(os.path.join(self.d, 'wpa.conf'), 'network={\n\tssid="HomeNet"\n\tpsk="password123"\n}\n')

    def test_a_network_lost_during_the_flash_is_not_taken_for_online(self):
        # online before the display step, gone during it, and the flash fails: nobody can reach the printer
        self.wifi_configured()
        open(self.net, 'w').close()
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && rm -f "$NET"\n'
                  '[ "$t" -ge 5 ] && [ ! -e "$STATE" ] && echo "running 1" > "$STATE"\n'
                  '[ "$t" -ge 60 ] && echo "failed 1" > "$STATE"; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)
        self.assertNotIn('systemctl disable arco-firstrun.service', calls)

    def test_a_network_lost_during_the_flash_goes_to_a_working_display(self):
        self.wifi_configured()
        open(self.net, 'w').close()
        open(self.active, 'w').close()
        self.hook('[ "$t" -ge 5 ] && rm -f "$NET"\n'
                  '[ "$t" -ge 5 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
                  'echo 1.0.9 > "$MARKER"; }\n[ "$t" -ge 100 ] && { : > "$FIRST.shown"; rm -f "$FIRST"; }; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)
        self.assertIn('systemctl disable arco-firstrun.service', calls)

    def test_still_online_after_the_flash_is_done(self):
        self.wifi_configured()
        open(self.net, 'w').close()
        self.hook('[ "$t" -ge 5 ] && [ ! -e "$STATE" ] && echo "failed 1" > "$STATE"; exit 0')
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertNotIn('portal at', calls, out)
        self.assertIn('systemctl disable arco-firstrun.service', calls)

    # ---- a portal that could not be raised is a failed first start ---------------------------------------------
    def test_a_failed_portal_keeps_the_first_start_and_fails_the_unit(self):
        write(os.path.join(self.kit, 'wifi-portal', 'wifi-portal.sh'),
              'echo "portal at $(cat "$CLOCK")" >> "$CALLS"\nexit 1\n', 0o755)
        rc, out, calls = self.run_firstrun()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('portal at', calls, out)
        self.assertIn('setup portal failed', out)
        self.assertNotIn('systemctl disable arco-firstrun.service', calls)

    # ---- the resize is logged, and a failed one does not hold the first start (2026-11-30) ------------------------
    def test_a_failed_resize_is_logged_and_the_first_start_still_ends(self):
        write(os.path.join(self.kit, 'resize-emmc.sh'),
              'echo "resize2fs said something went wrong"\nexit 1\n', 0o755)
        self.wifi_configured()
        open(self.net, 'w').close()
        rc, out, calls = self.run_firstrun()
        self.assertEqual(rc, 0, out)
        self.assertIn('resize2fs said something went wrong', out)
        self.assertIn('retried at every boot', out)
        self.assertIn('systemctl disable arco-firstrun.service', calls)


if __name__ == '__main__':
    unittest.main()
