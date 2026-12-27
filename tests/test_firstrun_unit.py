"""The first start (system/arco-firstrun.service, scripts/arco-firstrun.sh) and what relies on it being FINISHED.

These are the invariants under which the unit may stop holding multi-user.target (Type=exec instead of oneshot):
nothing in the kit is ordered after it or waits for the boot to be complete, the display learns its turn from
marker files and not from unit order, and the order Wi-Fi -> display flash -> setup on the display lives inside
the one script. Text checks only; they run everywhere."""
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def kit_texts():
    """every file that can carry a unit definition or a systemctl call: unit files and the scripts that write units"""
    paths = glob.glob(os.path.join(ROOT, 'system', '*')) + glob.glob(os.path.join(SCRIPTS, '*.sh')) \
        + glob.glob(os.path.join(SCRIPTS, 'wifi-portal', '*')) + glob.glob(os.path.join(ROOT, 'selfflash', '*.sh')) \
        + glob.glob(os.path.join(ROOT, 'arcoscreen', '*.py'))
    for p in paths:
        if os.path.isfile(p):
            try:
                yield p, read(p)
            except UnicodeDecodeError:
                continue


class FirstrunUnit(unittest.TestCase):
    def setUp(self):
        self.unit = read(os.path.join(ROOT, 'system', 'arco-firstrun.service'))

    def test_unit_runs_the_script_and_is_wanted_by_multi_user(self):
        self.assertIn('ExecStart=/bin/bash /home/mks/arco-unbound/scripts/arco-firstrun.sh', self.unit)
        self.assertRegex(self.unit, r'(?m)^WantedBy=multi-user\.target$')
        self.assertRegex(self.unit, r'(?m)^TimeoutStartSec=infinity$')

    def test_nothing_is_ordered_after_the_first_start(self):
        pat = re.compile(r'(?m)^\s*(After|Requires|Wants|BindsTo|Requisite|PartOf)=.*\barco-firstrun\b')
        hits = [p for p, text in kit_texts() if pat.search(text)]
        self.assertEqual(hits, [])

    def test_nothing_waits_for_the_boot_to_be_complete(self):
        # systemctl is-system-running is only ever asked whether the machine is STOPPING
        pat = re.compile(r'is-system-running|is-active[^\n]*multi-user\.target|--wait[^\n]*multi-user')
        for p, text in kit_texts():
            for m in pat.finditer(text):
                line = text[text.rfind('\n', 0, m.start()) + 1:text.find('\n', m.end())]
                self.assertTrue(p.endswith(os.path.join('arcoscreen', '__main__.py')), (p, line))
                self.assertIn('is-system-running', line)
        self.assertIn("return out.strip() == 'stopping'", read(os.path.join(ROOT, 'arcoscreen', '__main__.py')))


class FirstrunOrder(unittest.TestCase):
    """the order the owner asked for is sequential code in arco-firstrun.sh, not unit ordering"""

    def setUp(self):
        self.s = read(os.path.join(SCRIPTS, 'arco-firstrun.sh'))

    def pos(self, needle):
        i = self.s.find(needle)
        self.assertGreaterEqual(i, 0, needle)
        return i

    def test_wifi_then_display_flash_then_setup(self):
        seed = self.pos('bash "$DIR/apply-selfflash-seed.sh"')
        wifi = self.pos('wait_online 90 && ONLINE=1')
        release = self.pos('rm -f "$FLASH_HOLD"')
        flash_wait = self.pos('while [ "$(flash_state)" = running ]')
        setup = self.pos('[ -e "$FIRST_SETUP" ] ||')
        portal = self.pos('bash "$DIR/wifi-portal/wifi-portal.sh"')
        done = self.pos('systemctl disable arco-firstrun.service')
        self.assertLess(seed, wifi)
        self.assertLess(wifi, release)
        self.assertLess(release, flash_wait)
        self.assertLess(flash_wait, setup)
        self.assertLess(setup, portal)
        self.assertLess(portal, done)

    def test_display_takes_its_turn_from_the_markers(self):
        fw = read(os.path.join(ROOT, 'arcoscreen', 'ownfirmware.py'))
        self.assertIn("self.fw_path('display-flash.hold')", fw)
        self.assertIn("self.fw_path('first-setup')", fw)
        self.assertIn('FLASH_HOLD="$AHOME/.arco-unbound/display-flash.hold"', self.s)
        self.assertIn('FIRST_SETUP="$AHOME/.arco-unbound/first-setup"', self.s)


if __name__ == '__main__':
    unittest.main()
