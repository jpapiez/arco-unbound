"""The installer, the flasher and the stick seed after the rest of the fifth audit (2026-12-14):

  I5-2  install-unbound.sh   Ctrl-C, a lost connection or TERM between the `yes` and the restart takes the arming
        back (params, hooks, startup image read back clean, one-shot unit, stick files) and says so.
  I5-3  install-unbound.sh   the print state is asked again after the `yes` (refused, nothing changed) and before the
        restart (no restart, the job stays armed).
  I5-4  install-unbound.sh   --disarm (the one-shot unit too) takes the run's stick files off the stick again; a stick
        that is not plugged in is said, noted, and said again at the next run.
  I5-5/W5-12  install-unbound.sh cc_norm, apply-selfflash-seed.sh sanitize_wifi_conf   a country code is two letters
        in upper case, else 00 with a warning.
  I5-6  arco-emmc-flash panic_shell   after a failed restore the text works on a system without the menu and
        without the installer on the stick.
  I5-7  arco-emmc-flash + install-unbound.sh   a flash is bound to a marker on the stick (.arco-flash-<token>):
        without it nothing is written, a stand-down spends it, --disarm takes it off before it rebuilds anything.
  W5-4  install-unbound.sh seed_declined + apply-selfflash-seed.sh   a wifi-seed.txt the installer was told not to
        use (no_wifi.txt) is not applied at the first start either.
  W5-13 apply-selfflash-seed.sh sanitize_wifi_conf   a block with a quoted psk outside 8..63 bytes or a quoted ssid
        outside 1..32 is left out instead of taking the whole file down.
  S5-5  apply-selfflash-seed.sh write_owned   files in the owner's home are written as the owner, never through a
        link left there.

POSIX only (WSL: python3 -m unittest test_installer_audit5_rest, from tests/)."""
import gzip
import hashlib
import os
import re
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_flash_integrity as fi                                           # noqa: E402
from test_selfflash_arm_readback import (OVERRIDES, POSIX, Rig, jobs_in,    # noqa: E402
                                         read, write)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, 'scripts', 'apply-selfflash-seed.sh')
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Armed(Rig):
    """arming for real (stand-ins for the tools), the stick in self.stick"""

    def setUp(self):
        super().setUp()
        self.image(sidecar=True)
        self.uinitrd()

    def seed(self, text='SSID=HomeNet\nPSK=password123\n'):
        write(os.path.join(self.stick, 'wifi-seed.txt'), text)

    def arm(self, **env):
        return self.call('arm', stdin='yes\n', args=['--no-reboot'], **env)

    def disarm(self, **env):
        return self.run_sh([self.installer(), '--disarm'], **env)

    def on_stick(self, prefix='.arco-'):
        """the run's files on the stick; the decision log is appended to, holds no password and stays"""
        return sorted(n for n in os.listdir(self.stick) if n.startswith(prefix) and n != '.arco-wifi-decision.log')

    def token(self):
        toks = [n for n in os.listdir(self.stick) if re.fullmatch(r'\.arco-flash-[0-9a-f]{16}', n)]
        self.assertEqual(len(toks), 1, os.listdir(self.stick))
        return toks[0][len('.arco-flash-'):]


# ---- I5-7: the flash is bound to a marker on the stick ------------------------------------------------------------
class FlashMarker(Armed):
    def test_arming_writes_the_marker_and_its_token(self):
        self.seed()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        tok = self.token()
        conf = read(os.path.join(self.sd, 'flash.conf'))
        self.assertIn('ARCO_FLASH_TOKEN=%s\n' % tok, conf)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': conf})
        rec = read(os.path.join(self.sd, 'stick-files'))
        self.assertIn('TOKEN=%s\n' % tok, rec)
        self.assertIn('DIR=%s\n' % self.stick, rec)

    def test_a_restore_is_bound_too(self):
        self.image(sidecar=True, name='arco-emmc-backup-unbound.img.gz')
        rc, out = self.call('arm', stdin='yes\n', args=['--no-reboot'])
        self.assertEqual(rc, 0, out)
        self.assertIn('ARCO_FLASH_TOKEN=%s\n' % self.token(), read(os.path.join(self.sd, 'flash.conf')))

    def test_an_earlier_marker_on_the_stick_is_replaced(self):
        write(os.path.join(self.stick, '.arco-flash-00000000deadbeef'), '')
        self.seed()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertNotEqual(self.token(), '00000000deadbeef')

    def test_a_failed_arming_takes_the_marker_off_again(self):
        self.seed()
        rc, out = self.arm(FAKE_UIR='nojob')
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.on_stick('.arco-flash-'), [])
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'stick-files')))


# ---- I5-4 / I5-7: --disarm takes the run's files off the stick, before it rebuilds -----------------------------
class DisarmCleansTheStick(Armed):
    def armed(self):
        self.seed()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('.arco-wifi.conf', self.on_stick())
        return self.token()

    def test_disarm_takes_the_wifi_file_and_the_marker_off(self):
        self.armed()
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.on_stick(), [], out)
        self.assertTrue(os.path.exists(os.path.join(self.stick, 'wifi-seed.txt')))   # the owner's file stays
        self.assertIn('taken off the stick again', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'stick-files')))

    def test_a_marker_the_flasher_spent_still_finds_the_stick(self):
        tok = self.armed()
        os.rename(os.path.join(self.stick, '.arco-flash-' + tok), os.path.join(self.stick, '.arco-flash-%s.used' % tok))
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.on_stick(), [], out)

    def test_a_failed_rebuild_has_already_taken_the_marker_off(self):
        self.armed()
        rc, out = self.disarm(FAKE_UIR='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.on_stick(), [], out)         # the old arming finds no marker at the next start

    def test_another_stick_at_the_same_place_is_not_touched(self):
        self.armed()
        for n in self.on_stick():
            os.remove(os.path.join(self.stick, n))
        write(os.path.join(self.stick, '.arco-wifi.conf'), 'network={\n\tssid="Mine"\n}\n')   # not of that run
        rc, out = self.disarm()
        self.assertTrue(os.path.exists(os.path.join(self.stick, '.arco-wifi.conf')), out)
        self.assertIn('not plugged in', out)

    def test_a_stick_that_is_not_there_is_said_and_said_again(self):
        self.armed()
        away = self.stick + '-away'
        os.rename(self.stick, away)
        rc, out = self.disarm()
        self.assertIn('not plugged in', out)
        self.assertIn('Wi-Fi password', out)
        self.assertTrue(os.path.exists(os.path.join(self.sd, 'stick-files')))
        rc, out = self.call('stick_leftover_note')
        self.assertIn('.arco-wifi.conf (your Wi-Fi password)', out)
        os.rename(away, self.stick)
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.on_stick(), [], out)
        rc, out = self.call('stick_leftover_note')
        self.assertNotIn('Wi-Fi password', out)


# ---- I5-2: an interrupt between the `yes` and the restart takes it all back --------------------------------------
class InterruptTakesItBack(Armed):
    def setUp(self):
        super().setUp()
        self.seed()
        write(self.overrides, OVERRIDES + 'stop_display_owner(){ :; }\n')
        write(os.path.join(self.bin, 'reboot'), '#!/bin/bash\necho REBOOT >> "$CALLS"\n', 0o755)

    def assert_taken_back(self, rc, out, sig):
        self.assertNotEqual(rc, 0, out)
        self.assertIn('interrupted (%s)' % sig, out)
        self.assertIn('nothing is armed for the next start', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)
        self.assertFalse(os.path.exists(os.path.join(self.it, 'hooks', 'arco-emmc-flash')))
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {}, out)
        self.assertFalse(os.path.exists(self.unit()), out)
        self.assertEqual(self.on_stick(), [], out)
        self.assertNotIn('REBOOT', read(self.calls))

    def test_ctrl_c_during_the_rebuild(self):
        real = os.path.join(self.bin, 'update-initramfs')
        os.rename(real, real + '.real')
        write(real, '#!/bin/bash\n[ -e "$CALLS.int" ] || { : > "$CALLS.int"; kill -INT $PPID; }\n'
                    'exec "$0.real" "$@"\n', 0o755)
        rc, out = self.arm()
        self.assert_taken_back(rc, out, 'INT')

    def test_a_lost_connection_after_the_startup_image_was_armed(self):
        # the pause before the restart: the uInitrd carries the job by then
        write(os.path.join(self.bin, 'sleep'), '#!/bin/bash\nkill -HUP $PPID\n', 0o755)
        rc, out = self.call('arm', stdin='yes\n')
        self.assert_taken_back(rc, out, 'HUP')


# ---- I5-3: the print state, again after the `yes` and before the restart -----------------------------------------
class PrintStartedMeanwhile(Armed):
    def setUp(self):
        super().setUp()
        self.seed()
        write(self.overrides, OVERRIDES.replace('refuse_if_printing(){ :; }\n', '') + 'stop_display_owner(){ :; }\n')
        write(os.path.join(self.bin, 'reboot'), '#!/bin/bash\necho REBOOT >> "$CALLS"\n', 0o755)
        write(os.path.join(self.bin, 'sleep'), '#!/bin/bash\nexit 0\n', 0o755)
        # the n-th question to Moonraker answers "printing" from FAKE_PRINT_FROM on
        write(os.path.join(self.bin, 'curl'),
              '#!/bin/bash\nn=$(( $(cat "$CALLS.curl" 2>/dev/null || echo 0) + 1 )); echo $n > "$CALLS.curl"\n'
              's=standby; [ "$n" -ge "${FAKE_PRINT_FROM:-99}" ] && s=printing\n'
              'echo "{\\"result\\":{\\"status\\":{\\"print_stats\\":{\\"state\\":\\"$s\\"}}}}"\n', 0o755)

    def test_a_print_started_before_the_yes_is_refused_with_nothing_changed(self):
        before = self.stick_snapshot()
        rc, out = self.call('arm', stdin='yes\n', FAKE_PRINT_FROM='2')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('wait until the print has finished', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')))
        self.assertFalse(os.path.exists(self.unit()))
        self.assertEqual(self.stick_snapshot(), before)
        self.assertNotIn('REBOOT', read(self.calls))

    def test_a_print_started_during_the_rebuild_keeps_it_armed_without_a_restart(self):
        rc, out = self.call('arm', stdin='yes\n', FAKE_PRINT_FROM='3')
        self.assertEqual(rc, 0, out)
        self.assertIn('not restarting', out)
        self.assertNotIn('REBOOT', read(self.calls))
        self.assertTrue(os.path.exists(os.path.join(self.sd, 'flash.conf')))

    def test_no_print_restarts(self):
        rc, out = self.call('arm', stdin='yes\n')
        self.assertEqual(rc, 0, out)
        self.assertIn('REBOOT', read(self.calls))


# ---- I5-5 / W5-12 / W5-4 in the installer ------------------------------------------------------------------------
class InstallerWifi(Armed):
    def stick_conf(self):
        return read(os.path.join(self.stick, '.arco-wifi.conf'))

    def test_lower_case_country_goes_out_in_upper_case(self):
        self.seed('SSID=HomeNet\nPSK=password123\nCOUNTRY=de\n')
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('country=DE\n', self.stick_conf())

    def test_an_unusable_country_is_00_with_a_warning(self):
        for value in ('Germany', 'D'):
            with self.subTest(value):
                self.seed('SSID=HomeNet\nPSK=password123\nCOUNTRY=%s\n' % value)
                rc, out = self.arm()
                self.assertEqual(rc, 0, out)
                self.assertIn('country=00\n', self.stick_conf())
                self.assertIn('COUNTRY=%s is not a country code' % value, out)

    def test_00_stays_00_without_a_warning(self):
        self.seed('SSID=HomeNet\nPSK=password123\nCOUNTRY=00\n')
        rc, out = self.arm()
        self.assertIn('country=00\n', self.stick_conf())
        self.assertNotIn('is not a country code', out)

    def test_no_wifi_marks_the_seed_beside_it_as_declined(self):
        self.seed()
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertNotIn('.arco-wifi.conf', self.on_stick())
        dg = sha(read(os.path.join(self.stick, 'wifi-seed.txt'), 'rb'))
        self.assertEqual(read(os.path.join(self.stick, '.arco-seed-declined')).strip(), dg)
        rc, out = self.disarm()
        # left on the stick (review 2026-12-14): wifi-seed.txt stays there, and without the marker the system still
        # running would take over the declined network at its next start
        self.assertIn('.arco-seed-declined', self.on_stick())

    def test_a_no_leaves_no_declined_marker(self):
        self.seed()
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='no\n', args=['--no-reboot'])
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('.arco-seed-declined', self.on_stick())


# ---- the seed on the printer: W5-4, W5-12, W5-13, S5-5 ------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class SeedOnThePrinter(unittest.TestCase):
    def setUp(self):
        import tempfile
        import shutil
        self.d = tempfile.mkdtemp(prefix='arco-seed-')
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.stick = os.path.join(self.d, 'stick')
        os.makedirs(self.stick)
        write(os.path.join(self.bin, 'systemctl'), '#!/bin/sh\nexit 0\n', 0o755)
        self.wpa = os.path.join(self.d, 'etc', 'wpa.conf')

    def run_seed(self, **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], WPA=self.wpa,
                 ARCO_USB_DIRS=self.stick, ARCO_SEED_STAMP=os.path.join(self.d, 'stamp'),
                 ARCO_SKIP_STAMP=os.path.join(self.d, 'skip'), ARCO_USB_WAIT='0',
                 ARCO_WIFI_DECISION_DST=os.path.join(self.d, 'logs', 'decision.log'),
                 ARCO_FLASH_FORCE=os.path.join(self.d, 'home', 'force'),
                 ARCO_PRIVACY_STATE=os.path.join(self.d, 'no-privacy'))
        e.update(env)
        return subprocess.run(['bash', SEED], env=e, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def put(self, name, data):
        write(os.path.join(self.stick, name), data)

    def stick_conf(self, conf):
        self.put('.arco-skip-portal', '')
        self.put('.arco-wifi.conf', conf)

    # W5-4
    def test_a_declined_seed_is_not_applied(self):
        seed = 'SSID=Declined\nPSK=password123\n'
        self.put('wifi-seed.txt', seed)
        self.put('.arco-seed-declined', sha(seed.encode()) + '\n')
        r = self.run_seed()
        self.assertFalse(os.path.exists(self.wpa), r.stdout + r.stderr)
        self.assertIn('not to be used', r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.stick, 'wifi-seed.txt')))

    def test_a_seed_changed_since_applies_and_the_marker_goes(self):
        self.put('wifi-seed.txt', 'SSID=Corrected\nPSK=password456\n')
        self.put('.arco-seed-declined', sha(b'SSID=Declined\nPSK=password123\n') + '\n')
        r = self.run_seed()
        self.assertIn('ssid="Corrected"', read(self.wpa), r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.stick, '.arco-seed-declined')))

    # W5-12
    def test_the_stick_conf_country_comes_out_in_upper_case(self):
        self.stick_conf('ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=de\n'
                        'network={\n\tssid="Home"\n\tpsk="password123"\n}\n')
        r = self.run_seed()
        self.assertIn('country=DE\n', read(self.wpa), r.stdout + r.stderr)

    # W5-13
    def test_a_hand_written_block_with_a_short_password_is_left_out(self):
        self.stick_conf('country=DE\nnetwork={\n\tssid="Short"\n\tpsk="12345"\n}\n'
                        'network={\n\tssid="Good"\n\tpsk="password123"\n}\n')
        r = self.run_seed()
        got = read(self.wpa)
        self.assertNotIn('Short', got)
        self.assertIn('ssid="Good"', got)
        self.assertIn('a password of 5 bytes', r.stderr)
        self.assertNotIn('12345', r.stderr)

    def test_lengths_are_bytes(self):
        name = 'ä' * 17                                   # 17 characters, 34 bytes
        self.stick_conf('network={\n\tssid="%s"\n\tpsk="password123"\n}\n' % name)
        r = self.run_seed()
        self.assertFalse(os.path.exists(self.wpa), r.stdout + r.stderr)
        self.assertIn('a network name of 34 bytes', r.stderr)

    def test_long_password_and_open_quote(self):
        for line, why in (('psk="%s"' % ('x' * 64), 'a password of 64 bytes'),
                          ('psk="password123', 'psk= without its closing quote')):
            with self.subTest(why):
                for f in os.listdir(self.stick):
                    os.remove(os.path.join(self.stick, f))
                self.stick_conf('network={\n\tssid="Home"\n\t%s\n}\n' % line)
                r = self.run_seed()
                self.assertFalse(os.path.exists(self.wpa), r.stdout + r.stderr)
                self.assertIn(why, r.stderr)

    def test_hex_forms_and_good_blocks_are_untouched(self):
        conf = ('ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=DE\n'
                'network={\n\tssid=486f6d65\n\tpsk=%s\n}\n'
                'network={\n\tssid="%s"\n\tpsk="%s"\n}\n' % ('ab' * 32, 'n' * 32, 'p' * 63))
        self.stick_conf(conf)
        r = self.run_seed()
        self.assertEqual(read(self.wpa), conf, r.stdout + r.stderr)

    # S5-5
    def test_the_display_request_is_not_written_through_a_link(self):
        home = os.path.join(self.d, 'home')
        os.makedirs(home)
        victim = os.path.join(self.d, 'victim')
        write(victim, 'precious\n')
        os.symlink(victim, os.path.join(home, 'force'))
        self.put('.arco-display-reflash', '')
        r = self.run_seed()
        self.assertEqual(read(victim), 'precious\n', r.stdout + r.stderr)
        force = os.path.join(home, 'force')
        self.assertFalse(os.path.islink(force))
        self.assertIn('flash the display firmware again', read(force))

    def test_the_decision_log_is_not_written_through_a_link(self):
        logs = os.path.join(self.d, 'logs')
        os.makedirs(logs)
        victim = os.path.join(self.d, 'victim')
        write(victim, 'precious\n')
        os.symlink(victim, os.path.join(logs, 'decision.log'))
        self.put('.arco-wifi-decision.log', 'route: no_wifi\n')
        r = self.run_seed()
        self.assertEqual(read(victim), 'precious\n', r.stdout + r.stderr)
        self.assertEqual(read(os.path.join(logs, 'decision.log')), 'route: no_wifi\n')

    def test_no_root_chown_into_the_home_is_left(self):
        src = read(SEED)
        code = '\n'.join(l for l in src.splitlines() if not l.lstrip().startswith('#'))
        self.assertNotIn('chown 1000:1000 "$FLASH_FORCE"', code)
        self.assertNotIn('chown --reference', code)
        self.assertIn('runuser -u "$own"', code)


# ---- the flasher: I5-7 and I5-6 -----------------------------------------------------------------------------------
@unittest.skipUnless(fi.POSIX, 'needs sh, gzip, dd, sha256sum on a POSIX system')
class FlasherMarker(fi.Sh):
    NAME = 'Arco-Unbound-x.img.gz'
    TOK = '.arco-flash-0123456789abcdef'

    def setUp(self):
        super().setUp()
        self.good = gzip.compress(os.urandom(100000), 1)

    def stick(self, n, data, token=True):
        d = os.path.join(self.d, 'stick%d' % n)
        os.makedirs(d)
        write(os.path.join(d, self.NAME), data)
        if token:
            write(os.path.join(d, self.TOK), '')
        return d

    def search(self, sticks):
        seg = fi.region(self.src, 'mkdir -p /arco_usb\n', '\n# "Step 1 of 3" counts')
        seg = seg.replace('[ -b "$part" ] || continue', ':').replace('mkdir -p /arco_usb', ':')
        self.fake('blkid', '\n'.join('echo "%s"' % s for s in sticks))
        self.fake('ls', 'exit 0')
        pre = self.prelude(JOB='flash', TARGET='/dev/emmc-under-test', ARCO_IMG_NAME=self.NAME, FTOK=self.TOK,
                           LOGF='', AGAIN='AGAIN-TEXT')
        return self.sh(pre + self.localise(seg) + '\necho "CANDS=$CANDS"\n')

    def test_a_stick_without_this_runs_marker_is_not_written_from(self):
        old = self.stick(1, self.good, token=False)
        r = self.search([old])
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        self.assertIn("not this run's marker", r.stdout)
        self.assertIn('AGAIN-TEXT', r.stdout)

    def test_the_stick_with_the_marker_is_the_candidate(self):
        other = self.stick(1, self.good, token=False)
        right = self.stick(2, self.good)
        r = self.search([other, right])
        self.assertIn('CANDS=' + right + '\n', r.stdout, r.stdout + r.stderr)
        self.assertNotIn('NORMAL_BOOT', r.stdout)

    def test_a_checksum_stand_down_spends_the_marker(self):
        bad = self.stick(1, gzip.compress(b'another image', 1))
        seg = fi.region(self.src, '# --- verify sha256 BEFORE writing', '# --- make ABSOLUTELY sure')
        pre = self.prelude(CANDS=bad, ARCO_IMG_NAME=self.NAME, ARCO_IMG_PARTS=0, ARCO_IMG_SHA=sha(self.good),
                           AGAIN='AGAIN-TEXT', LOGF='', FTOK=self.TOK)
        pre += fi.region(self.src, 'img_cat(){', '\n# --- one backup set') + '\n'
        r = self.sh(pre + self.localise(seg))
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(bad, self.TOK)))
        self.assertTrue(os.path.exists(os.path.join(bad, self.TOK + '.used')))

    def test_every_stand_down_spends_the_marker_on_the_mounted_stick(self):
        normal_boot = re.search(r'(?m)^normal_boot\(\)\{.*\}$', self.src).group(0)
        self.assertIn('spend_token', normal_boot)
        os.makedirs(self.usb)
        write(os.path.join(self.usb, self.TOK), '')
        r = self.sh(self.prelude(FTOK=self.TOK) + 'spend_token\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(self.usb)), [self.TOK + '.used'])

    def test_a_backup_has_no_marker_to_spend(self):
        os.makedirs(self.usb)
        r = self.sh(self.prelude(FTOK='') + 'spend_token; ls -a "%s"\n' % self.usb)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.usb), [])

    def test_a_finished_write_deletes_the_marker(self):
        tail = self.src[self.src.index('# --- verify after write'):]
        i = tail.index('del "/arco_usb/$FTOK"')
        self.assertLess(i, tail.index('reboot -f'))
        self.assertLess(tail.index('VLINE="verify OK'), i)

    def test_the_conf_token_names_the_marker(self):
        self.assertIn('FTOK=".arco-flash-${ARCO_FLASH_TOKEN:-none}"', self.src)


@unittest.skipUnless(fi.POSIX, 'needs sh')
class FlasherRestoreText(unittest.TestCase):
    def test_a_failed_restore_says_what_works_without_the_menu(self):
        src = read(FLASHER)
        a = src.index('panic_shell(){')
        panic = src[a:src.index('\n}\n', a) + 3]
        script = ('say(){ echo "$*"; }\numount(){ :; }\nsync(){ :; }\n' + panic.replace('/bin/sh', ':')
                  + 'RESTORE_JOB=1; ARCO_IMG_NAME=b.img.gz; panic_shell "dd failed"\n')
        r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
        out = r.stdout
        self.assertIn('On Arco Unbound: menu unbound -> i -> r', out)
        self.assertIn("in the stick's folder, sudo sh install-unbound.sh --arm --image b.img.gz", out)
        self.assertIn('copy it there from Arco-Unbound-USB.zip first', out)
        self.assertIn('only this eMMC step is repeated', out)
        for line in re.findall(r'(?m)^\s*say "(.*)"$', panic):
            self.assertLessEqual(len(line.replace('$ARCO_IMG_NAME', '')), 100, line)


@unittest.skipUnless(POSIX, 'needs bash')
class Syntax(unittest.TestCase):
    def test_scripts_parse(self):
        for cmd in (['bash', '-n', INSTALLER], ['bash', '-n', SEED], ['sh', '-n', FLASHER]):
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
