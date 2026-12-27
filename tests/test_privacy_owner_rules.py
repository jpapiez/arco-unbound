"""Two rules the privacy mode has to keep, whatever else changes around it.

1. A fresh install never has the privacy mode on, so the first start and its phone portal are never held
   back by it. The mode is switched on in exactly one place, the button on the display; everything else in
   the kit only reads the state file, and without that file every setup path runs as if the mode did not
   exist.
2. An update from a USB stick keeps working while the mode is on. The mode takes the network links down and
   nothing else: the stick is still mounted, the update is read from the bundle on the stick, and the
   services the update talks to (over localhost) are not held.

The contract tests read the sources and run everywhere; the shell tests need bash on a POSIX system
(WSL: python3 -m unittest tests.test_privacy_owner_rules)."""
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_privacy_blocks_setup as blocks                     # noqa: E402

read, write = blocks.read, blocks.write
STATE = blocks.STATE
SHELL_DIRS = ('scripts', 'selfflash', 'system', 'revert-to-buster')
HELPER_NAME = 'arco-privacy.sh'


def shell_files():
    for top in SHELL_DIRS:
        for folder, _, names in os.walk(os.path.join(ROOT, top)):
            for name in names:
                path = os.path.join(folder, name)
                try:
                    text = read(path)
                except (UnicodeDecodeError, OSError):
                    continue                                    # a binary
                yield os.path.relpath(path, ROOT).replace(os.sep, '/'), text


def code_lines(text):
    for no, line in enumerate(text.split('\n'), 1):
        if line.strip() and not line.lstrip().startswith('#'):
            yield no, line


class FreshInstall(unittest.TestCase):
    """rule 1, from the sources"""

    def test_only_the_helper_writes_the_state_file(self):
        allowed = re.compile(r'^\s*(PRIVACY_STATE=|if \[ -e |privacy_on\(\)\{ \[ -e |\[ -e |echo |say |log )')
        for rel, text in shell_files():
            if rel.endswith('/' + HELPER_NAME):
                continue
            for no, line in code_lines(text):
                if 'PRIVACY_STATE' in line or STATE in line:
                    self.assertRegex(line, allowed, '%s:%d does more than look at the state file' % (rel, no))
                    self.assertNotRegex(line, r'>>?\s*"?(\$\{?PRIVACY_STATE|%s)' % re.escape(STATE),
                                        '%s:%d writes the state file' % (rel, no))

    def test_nothing_switches_the_mode_on_by_itself(self):
        """the one call outside the display applies the mode again with a newer helper, and only while the
        state file is already there"""
        calls = []
        for rel, text in shell_files():
            if rel.endswith('/' + HELPER_NAME):
                continue
            lines = text.split('\n')
            for no, line in code_lines(text):
                if re.search(r'arco-privacy(\.sh)?"?\s+on\b', line) and 'NOPASSWD' not in line:
                    calls.append(rel)
                    before = '\n'.join(lines[max(0, no - 4):no - 1])
                    self.assertIn('[ -e %s ]' % STATE, before, '%s:%d switches on without the state file' % (rel, no))
        self.assertEqual(calls, ['scripts/optimize-boot.sh'])

    def test_the_installer_and_the_image_scripts_do_not_know_the_mode(self):
        for rel, text in shell_files():
            if rel.startswith('selfflash/') or rel.startswith('revert-to-buster/'):
                self.assertNotIn('arco-privacy', text, rel)
                self.assertNotIn(STATE, text, rel)

    def test_the_display_asks_before_it_switches_on(self):
        src = read(os.path.join(ROOT, 'arcoscreen', 'ownpages.py'))
        ask = src[src.index('def privacy_ask'):src.index('async def run_privacy')]
        self.assertIn('self.confirm(', ask)                      # a question first, never on its own
        start = src[src.index('def privacy_start'):src.index('async def privacy_actual')]
        self.assertNotIn('run_privacy', start)                   # the start only reads the state


@unittest.skipUnless(blocks.POSIX, 'needs bash and python3 on a POSIX system')
class FreshInstallScripts(blocks.Scripts):
    """rule 1, by running the setup scripts without a state file"""

    def test_firstwifi_brings_the_wifi_up(self):
        self.fake('iw', 'echo "iw $*" >> "$CALLS"')
        src = os.path.join(self.d, 'arco-wifi.txt')
        write(src, 'SSID=HomeNet\r\nPSK=password123\r\nCOUNTRY=DE\r\n')
        wpa = os.path.join(self.d, 'wpa.conf')
        rc, out = self.run_script(blocks.FIRSTWIFI, ARCO_FIRSTWIFI_SRC=src, ARCO_FIRSTWIFI_WPA=wpa)
        self.assertEqual(rc, 0, out)
        self.assertNotIn('privacy', out)
        self.assertIn('ssid="HomeNet"', read(wpa))
        self.assertIn('systemctl restart wpa_supplicant@wlan0', self.log())

    def test_rearm_is_not_held(self):
        wpa = os.path.join(self.d, 'wpa.conf')
        write(wpa, 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\n')
        rc, out = self.run_script(blocks.REARM, ARCO_WPA_CONF=wpa, ARCO_REARM_LOG=os.path.join(self.d, 'rearm.log'))
        self.assertEqual(rc, 0, out)
        self.assertNotIn('privacy', out)

    def head_of(self, script, marker):
        """the script up to the end of its privacy check, then one line that tells whether it got past it"""
        text = read(script)
        at = text.index('if [ -e "$PRIVACY_STATE" ]; then')
        end = text.index('\nfi\n', at) + len('\nfi\n')
        self.assertNotIn(marker, text)
        copy = os.path.join(self.d, 'kit', 'scripts', os.path.basename(script))
        write(copy, text[:end] + 'echo %s\nexit 0\n' % marker, 0o755)
        return copy

    def test_the_first_start_goes_past_the_check(self):
        copy = self.head_of(blocks.FIRSTRUN, 'PAST-THE-CHECK')
        rc, out = self.run_script(copy, timeout=30)
        self.assertEqual(rc, 0, out)
        self.assertIn('PAST-THE-CHECK', out)
        self.assertNotIn('privacy', out)
        self.on()
        rc, out = self.run_script(copy, timeout=30)
        self.assertNotIn('PAST-THE-CHECK', out)                  # the check itself still works

    def test_the_portal_starts(self):
        """without the state file the portal comes up; the inherited fake then switches the mode on to end it"""
        self.portal_fakes()
        self.keep_tmp()
        rc, out = self.run_script(blocks.PORTAL, timeout=60, ARCO_PORTAL_RUN_PARENT=self.d)   # its run directory: /run is root's
        self.assertEqual(rc, 0, out)
        self.assertIn('portal started', self.log())
        self.assertIn('hostapd', self.log())


for _name in dir(blocks.Scripts):                                # the inherited cases run in their own module
    if _name.startswith('test_'):
        setattr(FreshInstallScripts, _name, None)

class UsbUpdate(unittest.TestCase):
    """rule 2, from the sources"""

    def setUp(self):
        self.helper = read(os.path.join(ROOT, 'scripts', HELPER_NAME))

    def held(self):
        units = []
        for line in self.helper.split('\n'):
            m = re.match(r'HOLD_UNITS="(.*)"$', line)
            if m:
                units += m.group(1).replace('$HOLD_UNITS', '').split()
        return units

    def test_only_network_units_are_held(self):
        held = self.held()
        self.assertTrue(held)
        network = {'wpa_supplicant@.service', 'wpa_supplicant.service', 'NetworkManager.service', 'hostapd.service',
                   'systemd-networkd-wait-online.service', 'arco-firstrun.service', 'arco-wifi-rearm.service',
                   'arco-base-firstwifi.service'}
        self.assertEqual(set(held) - network, set(), 'a unit outside the network setup is held')
        for unit in held:
            for part in ('klipper', 'moonraker', 'arcoscreen', 'usb', 'update', 'mcu'):
                self.assertNotIn(part, unit)

    def test_localhost_stays(self):
        """the display reaches Moonraker over localhost, and the update restarts services through it"""
        self.assertIn('[Match]\nType=!loopback can\n', self.helper)
        self.assertIn('[ "$n" = lo ] && continue', self.helper)
        self.assertNotRegex(self.helper, r'systemctl (stop|mask|disable) [^\n]*(klipper|moonraker|arcoscreen)')

    def test_the_stick_is_mounted_whatever_the_mode(self):
        src = read(os.path.join(ROOT, 'system', 'arco-usb-mount'))
        self.assertNotIn(STATE, src)                             # mounting does not look at the mode
        for no, line in code_lines(src):
            if 'PRIVACY_HELPER' in line and re.search(r'\b(on|off|status)\b', line.split('PRIVACY_HELPER')[-1]):
                self.assertNotRegex(line, r'PRIVACY_HELPER"?\s+on\b', 'line %d' % no)   # the stick only switches off

    def test_the_update_reads_the_bundle_only(self):
        src = read(os.path.join(ROOT, 'scripts', 'unbound-install.sh'))
        fetches = [line for _, line in code_lines(src) if re.search(r'\bgit fetch\b', line)]
        self.assertTrue(fetches)
        for line in fetches:
            self.assertIn('"$BUNDLE"', line)
        # One exception (2026-12-14): the installer asks Moonraker on this printer whether a print runs. That
        # is a curl to 127.0.0.1 / localhost only, which privacy mode allows; any other address stays refused.
        local = re.compile(r'https?://(127\.0\.0\.1|localhost)(:\d+)?(/|\b)')
        for _, line in code_lines(src):
            urls = re.findall(r'https?://\S+', line)
            if re.search(r'\bcurl\b', line) and urls and all(local.match(u) for u in urls):
                self.assertNotRegex(line, r'\b(wget|apt-get|ping|git (pull|clone))\b')
                continue
            self.assertNotRegex(line, r'^\s*(sudo )?(git (pull|clone)|curl|wget|apt-get|apt|ping)\b')
            self.assertNotRegex(line, r'[|;&(]\s*(git (pull|clone)|curl|wget|apt-get|ping)\b')
            self.assertNotRegex(line, r'https?://')

    def test_the_display_side_of_the_update_does_not_ask_for_a_network(self):
        for name in ('update.py', 'updatepkg.py'):
            src = read(os.path.join(ROOT, 'arcoscreen', name))
            self.assertNotIn('privacy', src, name)
            self.assertNotRegex(src, r'connected_ssid|is_online|urlopen\(.https?://(?!127\.0\.0\.1|localhost)', name)

    def test_the_root_step_after_an_update_leaves_the_mode_on(self):
        src = read(os.path.join(ROOT, 'scripts', 'optimize-boot.sh'))
        for no, line in code_lines(src):
            if 'NOPASSWD' in line:
                continue                                         # the sudoers rule names the three calls
            self.assertNotRegex(line, r'arco-privacy(\.sh)?"?\s+off\b', 'optimize-boot.sh:%d' % no)
            self.assertNotRegex(line, r'rfkill unblock', 'optimize-boot.sh:%d' % no)
            self.assertNotRegex(line, r'systemctl (re)?start [^\n]*(wpa_supplicant|NetworkManager|hostapd)',
                                'optimize-boot.sh:%d' % no)
        for name in ('root-hook.sh', 'unbound-install.sh'):
            for no, line in code_lines(read(os.path.join(ROOT, 'scripts', name))):
                self.assertNotRegex(line, r'rfkill unblock|arco-privacy', '%s:%d' % (name, no))


class RescueReachesInstalledPrinters(unittest.TestCase):
    """The way out of the privacy mode without a display is in the USB mount helper. The first start installs
    that helper once; a printer installed before only gets the newer one when the root-side run after an update
    replaces it (found on a printer: the helper was still the one of the install day)."""

    def setUp(self):
        src = read(os.path.join(ROOT, 'scripts', 'optimize-boot.sh'))
        a = src.index('USB automount: the installed copies follow the kit')
        self.block = src[a:src.index('Privacy mode from the display', a)]
        self.installer = read(os.path.join(ROOT, 'system', 'install-usb-automount.sh'))

    def test_the_helper_carries_the_rescue(self):
        self.assertIn('arco-privacy-off.txt', read(os.path.join(ROOT, 'system', 'arco-usb-mount')))

    def test_all_three_files_follow_the_kit_at_the_installers_paths(self):
        for name, dest in (('arco-usb-mount', '/usr/local/bin/arco-usb-mount'),
                           ('arco-usb-mount@.service', 'arco-usb-mount@.service'),
                           ('99-arco-usb-automount.rules', '/etc/udev/rules.d/99-arco-usb-automount.rules')):
            self.assertIn('cmp -s "$_UM_SRC/%s"' % name, self.block)
            self.assertIn(dest, self.block)
            self.assertIn(dest, self.installer)

    def test_only_where_the_automount_is_installed_and_a_mounted_stick_stays(self):
        code = '\n'.join(line for _, line in code_lines(self.block))
        self.assertIn('[ -f /etc/udev/rules.d/99-arco-usb-automount.rules ]', code)
        for word in ('umount', 'udevadm trigger', 'systemctl restart', 'systemctl stop'):
            self.assertNotIn(word, code)


@unittest.skipUnless(blocks.POSIX, 'needs bash and python3 on a POSIX system')
class UsbUpdateSyntax(unittest.TestCase):
    def test_scripts_parse(self):
        for name in ('arco-privacy.sh', 'unbound-install.sh', 'optimize-boot.sh'):
            r = subprocess.run(['bash', '-n', os.path.join(ROOT, 'scripts', name)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name + ': ' + r.stderr)


if __name__ == '__main__':
    unittest.main()
