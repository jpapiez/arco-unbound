"""The installer and its flasher after the third audit (2026-12-14):

  I2   selfflash/install-unbound.sh arm()   a backup of the factory system (arco-emmc-backup-stock*) is refused on
                                            Arco Unbound before anything is armed, unless the guided way back
                                            (scripts/_arco-lib.sh a_revert_to_buster) set ARCO_GUIDED_REVERT=1 on its
                                            sudo line; a backup of Arco Unbound, and a system that is not Arco
                                            Unbound, are not blocked
  I3   selfflash/initramfs/arco-emmc-flash   the failure text after the write has begun no longer promises that the
                                            old system boots; docs/TROUBLESHOOTING.md matches and names "Write FAILED"
  I12  install-unbound.sh stick_commit       an arming that fails after the `yes` takes the files this run wrote off
                                            the stick again (the Wi-Fi password among them), never wifi-seed.txt
  I14  scripts/_arco-lib.sh                  the restore menu announces the typed `yes`, not a typed target device
  I7   scripts/flash_mcus.sh                 a failed F407 download may have written part of the firmware
  I5   install-unbound.sh wpa_net            a block built from a typed or converted SSID carries scan_ssid=1

The shell tests need bash and python3 on a POSIX system
(WSL: python3 -m unittest test_installer_audit3, from tests/)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_revert_to_buster as trb                                                  # noqa: E402
from test_selfflash_arm_readback import Rig, jobs_in, read, write                    # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
LIB = os.path.join(ROOT, 'scripts', '_arco-lib.sh')
FLASH_MCUS = os.path.join(ROOT, 'scripts', 'flash_mcus.sh')
TROUBLE = os.path.join(ROOT, 'docs', 'TROUBLESHOOTING.md')
README = os.path.join(ROOT, 'selfflash', 'README.md')
START_HERE = os.path.join(ROOT, 'revert-to-buster', 'PACKAGE-START-HERE.txt')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))
HINT = 'Keep the USB stick in, switch off and on once.'


def text(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def function(src, name):
    """the body of a shell function `name(){ ... }` up to its closing brace at the start of a line"""
    a = re.search(r'(?m)^%s\s*\(\)\s*\{' % re.escape(name), src)
    assert a, name
    b = src.index('\n}\n', a.start())
    return src[a.start():b + 3]


# ---- I2: a backup of the factory system goes back the guided way only --------------------------------------------
class FactoryBackupNeedsTheGuidedWay(Rig):
    STOCK = 'arco-emmc-backup-stock.img.gz'

    def setUp(self):
        super().setUp()
        self.uinitrd()
        self.img = self.image(sidecar=True, name=self.STOCK)

    def running(self, kind):
        """the system the installer runs on, the way arco_system_kind tells it"""
        if kind == 'unbound':
            os.makedirs(os.path.join(self.home, 'arco-unbound', 'scripts'))
        elif kind == 'unleashed':
            os.makedirs(os.path.join(self.home, 'arco-unleashed', 'scripts'))

    def arm(self, image_arg=False, **env):
        args = ['--no-reboot'] + (['--image', self.env['FAKE_IMG']] if image_arg else [])
        return self.call('arm', stdin='yes\n', args=args, **env)

    def nothing_armed(self, out, before):
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)
        self.assertFalse(os.path.exists(os.path.join(self.it, 'hooks', 'arco-emmc-flash')), out)
        self.assertFalse(os.path.exists(self.unit()), out)
        self.assertNotIn('update-initramfs', read(self.calls))
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {})
        self.assertEqual(self.stick_snapshot(), before)

    def test_refused_on_unbound_before_anything_is_armed(self):
        self.running('unbound')
        before = self.stick_snapshot()
        rc, out = self.arm(image_arg=True)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('is a backup of the factory system', out)
        self.assertIn('menu unbound -> i -> b', out)
        self.assertIn('cannot drive', out)
        self.assertNotIn('RESTORE this printer', out)          # --image given: refused before anything else
        self.assertNotIn('ARMED', out)
        self.nothing_armed(out, before)

    def test_refused_after_plan_too(self):
        """without --image the name is known only after plan(): checked there as well"""
        self.running('unbound')
        before = self.stick_snapshot()
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('is a backup of the factory system', out)
        self.assertNotIn("Type 'yes'", out)
        self.nothing_armed(out, before)

    def test_the_previous_copy_is_refused_as_well(self):
        self.running('unbound')
        self.image(sidecar=True, name=self.STOCK + '.previous')
        rc, out = self.arm(image_arg=True)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('is a backup of the factory system', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)

    def test_the_guided_way_goes_on_as_before(self):
        self.running('unbound')
        rc, out = self.arm(image_arg=True, ARCO_RESTORING='1', ARCO_GUIDED_REVERT='1')
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)
        conf = read(os.path.join(self.sd, 'flash.conf'))
        self.assertIn('ARCO_IMG_NAME=%s\n' % self.STOCK, conf)
        self.assertIn('ARCO_RESTORE=1\n', conf)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': conf})

    def test_a_switch_with_another_value_does_not_count(self):
        self.running('unbound')
        rc, out = self.arm(image_arg=True, ARCO_GUIDED_REVERT='yes')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('is a backup of the factory system', out)

    def test_a_backup_of_unbound_is_not_blocked(self):
        self.running('unbound')
        self.image(sidecar=True, name='arco-emmc-backup-unbound.img.gz')
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)

    def test_the_factory_system_writing_its_own_backup_is_not_blocked(self):
        self.running('stock')
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)

    def test_the_predecessor_is_not_blocked(self):
        self.running('unleashed')
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class GuidedWaySetsTheSwitch(unittest.TestCase):
    """a_revert_to_buster hands ARCO_GUIDED_REVERT=1 to the installer's --arm through sudo, and only that call"""
    INSTALLER_STUB = r'''#!/bin/bash
echo "installer $* guided=${ARCO_GUIDED_REVERT:-0} restoring=${ARCO_RESTORING:-0}" >> "$CALLS"
case " $* " in
  *" --check "*) echo "CHECK OK image=x target=/dev/mmcblk9 raw=123"; exit 0;;
  *" --arm "*)   exit 0;;
esac
exit 2
'''

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-audit3-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        j = lambda *p: os.path.join(self.tmp, *p)
        self.kit, self.stick, self.home, self.bin = j('kit'), j('stick'), j('home'), j('bin')
        for d in (self.stick, self.home, self.bin):
            os.makedirs(d)
        os.makedirs(os.path.join(self.kit, 'scripts'))
        shutil.copy(LIB, os.path.join(self.kit, 'scripts'))
        trb.write(os.path.join(self.kit, 'scripts', 'display-flash.sh'), trb.DISPLAY, 0o755)
        trb.write(os.path.join(self.kit, 'revert-to-buster', 'flash-buster-mcus.sh'), trb.FB, 0o755)
        self.sf = os.path.join(self.kit, 'selfflash', 'install-unbound.sh')
        trb.write(self.sf, self.INSTALLER_STUB, 0o755)
        for name, body in trb.MENU_STUBS.items():
            trb.write(os.path.join(self.bin, name), body, 0o755)
        self.calls = j('calls.log')
        open(self.calls, 'w').close()
        img = os.path.join(self.stick, 'arco-emmc-backup-stock.img.gz')
        trb.write(img, 'not really gzip\n')
        trb.write(img + '.sha256', '%s  arco-emmc-backup-stock.img.gz\n' % ('0' * 64))
        trb.tft(os.path.join(self.stick, 'factory.tft'))

    def test_the_guided_arm_carries_the_switch(self):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], HOME=self.home, CALLS=self.calls,
                 KIT=self.kit, STICK=self.stick, SF=self.sf)
        e.pop('ARCO_GUIDED_REVERT', None)
        drv = 'DIR="$KIT/scripts"; . "$DIR/_arco-lib.sh"; a_revert_to_buster "$STICK" "$SF"; echo "RC=$?"'
        r = subprocess.run(['bash', '-c', drv], input='y\nREMOVE UNBOUND\n', env=e, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, encoding='utf-8', timeout=60)
        self.assertIn('RC=0', r.stdout)
        log = read(self.calls).splitlines()
        arm = [l for l in log if l.startswith('installer') and '--arm' in l]
        self.assertEqual(len(arm), 1, log)
        self.assertIn('guided=1', arm[0])
        self.assertIn('restoring=1', arm[0])
        check = [l for l in log if l.startswith('installer') and '--check' in l]
        self.assertTrue(check and all('guided=0' in l for l in check), log)
        self.assertIn('sudo ARCO_RESTORING=1 ARCO_GUIDED_REVERT=1 bash', '\n'.join(log))


class SwitchTexts(unittest.TestCase):
    """runs everywhere: where the switch is set, and what the README and the packaged guide say"""

    def test_set_only_on_the_guided_arm_line(self):
        lib = text(LIB)
        lines = [l for l in lib.splitlines() if 'ARCO_GUIDED_REVERT=1' in l and not l.lstrip().startswith('#')]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('sudo ARCO_RESTORING=1 ARCO_GUIDED_REVERT=1 bash "$sf" --arm --yes --image "$pick"', lines[0])
        self.assertIn(lines[0], function(lib, 'a_revert_to_buster'))
        self.assertNotIn('ARCO_GUIDED_REVERT', function(lib, 'a_image_restore'))
        for d in ('scripts', 'arcoscreen', 'selfflash', 'revert-to-buster', 'system', 'tools'):
            for base, _, files in os.walk(os.path.join(ROOT, d)):
                for f in files:
                    p = os.path.join(base, f)
                    # 2026-12-14: the by-hand way back names it in its Step 3, after Steps 1, 1b and 2 (checked below)
                    if p in (LIB, INSTALLER, START_HERE) or '__pycache__' in p:
                        continue
                    try:
                        body = text(p)
                    except (UnicodeDecodeError, OSError):
                        continue
                    self.assertNotIn('ARCO_GUIDED_REVERT=1', body, p)
        guide = text(START_HERE)
        step3 = guide.index(' STEP 3 ')
        self.assertEqual([i for i in range(len(guide)) if guide.startswith('ARCO_GUIDED_REVERT=1 bash', i)],
                         [guide.index('ARCO_GUIDED_REVERT=1 bash', step3)])
        self.assertGreater(step3, guide.index(' STEP 2 '))

    def test_the_installer_checks_before_and_after_plan(self):
        arm = function(text(INSTALLER), 'arm')
        first = arm.index('refuse_factory_backup_alone "$IMG"')
        self.assertLess(first, arm.index('refuse_if_printing'))
        self.assertLess(arm.index('\n  plan\n'), arm.rindex('refuse_factory_backup_alone "$IMG"'))
        self.assertLess(arm.rindex('refuse_factory_backup_alone "$IMG"'), arm.index('install -d "$STATE_DIR"'))

    def test_readme_names_the_two_ways(self):
        r = text(README)
        self.assertNotIn('`--image /path/to/arco-emmc-backup-stock.img.gz`', r)
        self.assertIn('--image /path/to/arco-emmc-backup-unbound.img.gz', r)
        self.assertIn('**only the guided way**, menu `unbound` → `i` → `b`', r)

    def test_the_packaged_guide_says_it(self):
        self.assertIn('arco-emmc-backup-stock.img.gz)\n     is refused by this command on Arco Unbound', text(START_HERE))


# ---- I3: what the flasher says once the write has begun -----------------------------------------------------------
class FlasherFailureText(unittest.TestCase):
    def setUp(self):
        self.src = text(FLASHER)
        self.panic = function(self.src, 'panic_shell')

    def test_every_caller_is_past_the_point_of_no_return(self):
        start = self.src.index('# --- POINT OF NO RETURN ---')
        calls = [m.start() for m in re.finditer(r'(?m)^\s*panic_shell "', self.src)]
        self.assertEqual(len(calls), 5)
        self.assertTrue(all(c > start for c in calls), calls)

    def test_the_old_promise_is_gone(self):
        for old in ('stands down and the old system boots normally', 'PULL THE USB STICK', 'path B'):
            self.assertNotIn(old, self.panic)
        self.assertNotIn('Pull the USB stick and power-cycle', self.src)

    def test_the_new_text(self):
        for new in ('the old system on the eMMC is overwritten and does not come back',
                    'Leave the USB stick in and switch the printer off and on ONCE',
                    'If Arco Unbound starts: install again at once, so that a verified image is on the eMMC',
                    'cd ~/printer_data/gcodes/USB && sudo sh install-unbound.sh  (choice 3, Install)',
                    'write the image again at once. On Arco Unbound: menu unbound -> i -> r',   # audit 5, I5-6
                    'If nothing starts: take the eMMC out and write the image on a PC'):
            self.assertIn(new, self.panic)
        self.assertEqual(self.src.count('"%s"' % HINT), 5)
        self.assertLessEqual(len(HINT), 70)                  # the panel's hint box cuts at about 74

    def test_log_lines_stay_short(self):
        for line in re.findall(r'(?m)^\s*say "(.*)"$', self.panic):
            self.assertLessEqual(len(line.replace('$ARCO_IMG_NAME', '')), 100, line)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('sh'), 'needs sh')
    def test_it_parses_and_says_it(self):
        r = subprocess.run(['sh', '-n', FLASHER], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for job, want in (('0', 'choice 3, Install'), ('1', '--arm --image b.img.gz')):        # I5-6: the stick's folder
            script = ('say(){ echo "$*"; }\numount(){ :; }\nsync(){ :; }\n' + self.panic.replace('/bin/sh', ':')
                      + 'RESTORE_JOB=%s; ARCO_IMG_NAME=b.img.gz; panic_shell "dd failed"\n' % job)
            r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn('ABORT: dd failed', r.stdout)
            self.assertIn(want, r.stdout)
            self.assertIn('is overwritten', r.stdout)


class TroubleshootingText(unittest.TestCase):
    def test_matches_the_flasher(self):
        t = text(TROUBLE)
        self.assertNotIn('a check misfired', t)
        self.assertIn('**The display says "Write FAILED", "Write incomplete" or "Verify FAILED"**', t)
        self.assertIn('the old system on the eMMC is overwritten', t)
        self.assertIn('`cd ~/printer_data/gcodes/USB && sudo sh install-unbound.sh`, choice 3 (Install)', t)
        self.assertIn('**Nothing starts** → the eMMC has to come out and be written on a PC.', t)


# ---- I12: a failed arming takes this run's files off the stick ----------------------------------------------------
class FailedArmCleansTheStick(Rig):
    OURS = ('.arco-wifi.conf', '.arco-skip-portal', '.arco-display-reflash')
    SEED = 'SSID=HomeNet\nPSK=password123\n'

    def setUp(self):
        super().setUp()
        self.uinitrd()
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'wifi-seed.txt'), self.SEED)
        # the panel has the image's display firmware: asked, and answered yes -> .arco-display-reflash
        write(self.env['FAKE_IMG'] + '.display-version', '0.6.11\n')
        write(os.path.join(self.home, '.config', 'arcoscreen', 'display.version'), '0.6.11\n')

    def arm(self, **env):
        return self.call('arm', stdin='y\nyes\n', args=['--no-reboot'], **env)

    def assert_cleaned(self, out):
        for name in self.OURS:
            self.assertFalse(os.path.exists(os.path.join(self.stick, name)), name + '\n' + out)
        self.assertEqual(read(os.path.join(self.stick, 'wifi-seed.txt')), self.SEED)
        self.assertIn('removed from the stick again', out)

    def test_a_failed_rebuild(self):
        rc, out = self.arm(FAKE_UIR='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('arming the flash failed', out)
        self.assert_cleaned(out)

    def test_a_failed_read_back(self):
        rc, out = self.arm(FAKE_UIR='nojob')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assert_cleaned(out)

    def test_a_stick_write_that_stops_half_way(self):
        os.makedirs(os.path.join(self.stick, '.arco-skip-portal'))      # cannot be written as a file
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('nothing was armed', out)
        self.assertFalse(os.path.exists(os.path.join(self.stick, '.arco-wifi.conf')), out)
        self.assertEqual(read(os.path.join(self.stick, 'wifi-seed.txt')), self.SEED)

    def test_a_good_arming_keeps_them(self):
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        for name in self.OURS:
            self.assertTrue(os.path.exists(os.path.join(self.stick, name)), name)
        self.assertNotIn('removed from the stick again', out)

    # ---- I5: the block built from wifi-seed.txt finds a hidden network too
    def test_the_written_block_carries_scan_ssid(self):
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        conf = read(os.path.join(self.stick, '.arco-wifi.conf'))
        self.assertIn('network={\n\tssid="HomeNet"\n\tpsk="password123"\n\tscan_ssid=1\n}\n', conf)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class ScanSsid(unittest.TestCase):
    """wpa_net (typed or converted) adds scan_ssid=1; wpa_networks (copied from the running system) does not"""

    def run_fn(self, call, *args):
        src = text(INSTALLER)
        start = src.index('\nwpa_esc()') + 1
        end = src.index('\n}\n', src.index('\nwpa_networks()')) + 3
        r = subprocess.run(['bash', '-c', src[start:end] + '\n' + call] + ['x'] + list(args),
                           capture_output=True, text=True, encoding='utf-8')
        return r.returncode, r.stdout

    def test_typed_values(self):
        for ssid, psk in (('HomeNet', 'password123'), ('Open', ''), ('Home"Net', 'pa"ssword'), ('Lab', 'ab' * 32)):
            rc, out = self.run_fn('wpa_net "$1" "$2"', ssid, psk)
            self.assertEqual(rc, 0, (ssid, out))
            self.assertEqual(out.count('\tscan_ssid=1\n'), 1, (ssid, out))
            self.assertTrue(out.endswith('\tscan_ssid=1\n}\n'), out)

    def test_copied_blocks_stay_as_they_are(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, 'wpa.conf')
        block = 'network={\n\tssid="Home"\n\tpsk="password123"\n}\n'
        with open(p, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('ctrl_interface=/run/wpa_supplicant\n' + block)
        rc, out = self.run_fn('wpa_networks "$1" 2>/dev/null', p)
        self.assertEqual(out, block)


# ---- I14 and I7: texts ----------------------------------------------------------------------------------------------
class MenuAndMcuTexts(unittest.TestCase):
    def test_the_restore_menu_announces_the_typed_yes(self):
        lib = text(LIB)
        self.assertNotIn('type the target device', lib)
        self.assertNotIn('target device typed out in full', lib)
        restore = function(lib, 'a_image_restore')
        self.assertIn('ask you to type yes', restore)
        self.assertIn("Type 'yes' to restore this printer now", text(INSTALLER))

    def test_the_installer_menu_comment(self):
        self.assertNotIn('same typed-out\n# target device', text(INSTALLER))

    def test_a_failed_f407_download_may_be_partly_written(self):
        s = text(FLASH_MCUS)
        f407 = function(s, 'flash_f407')
        self.assertNotIn('firmware was NOT written', f407)
        for want in ("[F407] FLASH FAILED — no 'File downloaded successfully' above. The firmware may be PARTLY written.",
                     'Do NOT switch the printer off',
                     'Run the flash again right now, while the board still waits in DFU mode',
                     'bash $SELF_DIR/flash_mcus.sh f407'):
            self.assertIn(want, f407)
        # the run it names writes a board that waits in DFU directly
        self.assertIn('already in DFU (0483:df11) -> flashing directly', f407)

    @unittest.skipUnless(POSIX, 'needs bash')
    def test_scripts_parse(self):
        for p in (INSTALLER, LIB, FLASH_MCUS):
            r = subprocess.run(['bash', '-n', p], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (p, r.stderr))


if __name__ == '__main__':
    unittest.main()
