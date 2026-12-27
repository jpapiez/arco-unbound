"""MCU flash state the scripts keep and the choices they make (audit 2026-11-30):

  * install-katapult.sh: an erased toolhead is recorded before the erase (<home>/.arco-unbound/f103-flash.state);
    any failure after it says to run the toolhead flash again the full way (ROM bootloader), never a power-cycle;
    flash_mcus.sh clears the record only after Katapult answered and the Klipper firmware was written;
  * the Katapult record (katapult-f103.done) is written only after Katapult answered, carries its answer, counts
    only while the toolhead gives that answer, and --install-katapult always installs;
  * flash_mcus.sh / set-mcu-serial.sh with two F407 boards: the configured one, or none -- never the first match;
  * arco-mcuflash-root.sh: a failed restart of the host MCU is a failed install.

The scripts run for real with stand-ins in front of PATH (tests/test_flash_guards.py's rig); nothing outside the
test's own directory is touched.   python3 -m unittest tests.test_mcu_flash_state   (POSIX only)
"""
import os
import shutil
import subprocess
import tempfile
import unittest

from test_flash_guards import POSIX, SCRIPTS, Rig, read   # noqa: E402  (tests/ is on sys.path)

# flashtool.py: -s answers like Katapult while $STATE/katapult exists; -f writes unless told to fail
PYTHON3 = r'''#!/bin/bash
echo "python3 $*" >> "$CALLS"
case " $* " in
  *" -s "*)
    [ -f "$STATE/katapult" ] || exit 1
    echo "Attempting to connect to bootloader"
    echo "Katapult Connected"
    echo "Software Version: $(cat "$STATE/katapult")"
    echo "Protocol Version: 1.1.0"
    echo "Block Size: 64 bytes"
    echo "Application Start: 0x8002000"
    echo "MCU type: stm32f103xe"
    exit 0;;
  *" -f "*) exit "${FAKE_FT_WRITE_RC:-0}";;
esac
exit 0
'''
# the ROM bootloader: -o erases, -w writes Katapult (and with -g it would then answer)
STM32FLASH = r'''#!/bin/bash
echo "stm32flash $*" >> "$CALLS"
case " $* " in
  *" -o "*) exit "${FAKE_ERASE_RC:-0}";;
  *" -w "*)
    [ "${FAKE_WRITE_RC:-0}" = 0 ] || exit "$FAKE_WRITE_RC"
    [ "${FAKE_KATAPULT_SILENT:-0}" = 1 ] || echo "${FAKE_KATAPULT_VERSION:-v0.0.1-test}" > "$STATE/katapult"
    exit 0;;
esac
exit 0
'''
KATAPULT_CONFIG = ('CONFIG_MACH_STM32F103=y\nCONFIG_STM32_CLOCK_REF_8M=y\nCONFIG_STM32_APP_START_2000=y\n'
                   'CONFIG_STM32_SERIAL_USART1=y\nCONFIG_SERIAL_BAUD=250000\nCONFIG_LAUNCH_APP_ADDRESS=0x8002000\n')


class StateRig(Rig):
    def setUp(self):
        super().setUp()
        for name, body in (('python3', PYTHON3), ('stm32flash', STM32FLASH)):
            path = os.path.join(self.stubs, name)
            with open(path, 'w', newline='\n') as f:
                f.write(body)
            os.chmod(path, 0o755)
        with open(os.path.join(self.katapult, '.config'), 'w') as f:
            f.write(KATAPULT_CONFIG)
        self.kitdir = os.path.join(self.home, '.arco-unbound')
        self.erased = os.path.join(self.kitdir, 'f103-flash.state')
        self.mark = os.path.join(self.kitdir, 'katapult-f103.done')
        self.mcu_log = os.path.join(self.home, 'printer_data', 'logs', 'arco-mcuflash.log')

    def katapult_on_board(self, version='v0.0.1-test'):
        with open(os.path.join(self.state, 'katapult'), 'w') as f:
            f.write(version + '\n')

    def run_in(self, argv, answers='', **env):
        """the script with lines on stdin: ENTER at the terminal, "yes" / "no" for the display's questions"""
        r = subprocess.run(['bash'] + argv, env=dict(self.env, **env), input=answers, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=60)
        return r.returncode, r.stdout

    def write_mark(self, text):
        os.makedirs(self.kitdir, exist_ok=True)
        with open(self.mark, 'w') as f:
            f.write(text)


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class ToolheadErased(StateRig):
    INSTALL = os.path.join(SCRIPTS, 'install-katapult.sh')
    FLASH = os.path.join(SCRIPTS, 'flash_mcus.sh')

    def test_a_write_error_after_the_erase_asks_for_the_toolhead_flash_not_a_power_cycle(self):
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n', FAKE_WRITE_RC='1')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('stm32flash -b 9600 -o', '\n'.join(self.log()))
        self.assertNotIn('switch the printer off', out)
        self.assertIn('A power-cycle does NOT help', out)
        self.assertIn('flash_mcus.sh --install-katapult f103', out)
        self.assertTrue(os.path.exists(self.erased), out)
        self.assertTrue(read(self.erased).startswith('erased'), read(self.erased))
        self.assertFalse(os.path.exists(self.mark))

    def test_a_failed_erase_also_counts_as_erased(self):
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n', FAKE_ERASE_RC='1')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('A power-cycle does NOT help', out)
        self.assertTrue(os.path.exists(self.erased))

    def test_the_erase_takes_the_old_katapult_record_along(self):
        self.write_mark('Katapult answered on another toolhead\n')
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n', FAKE_WRITE_RC='1')
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.mark))

    def test_cut_short_before_the_erase_still_says_power_cycle(self):
        """only the ROM bootloader was entered: a power-cycle brings the old firmware back"""
        rc, out = self.run_in([self.INSTALL], answers='')         # no ENTER at "Press ENTER here"
        self.assertNotEqual(rc, 0, out)
        self.assertIn('switch the printer off', out)
        self.assertFalse(os.path.exists(self.erased))

    def test_katapult_alone_keeps_the_record_until_the_firmware_is_written(self):
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n')
        self.assertEqual(rc, 0, out)
        self.assertTrue(read(self.erased).startswith('katapult'), read(self.erased))
        self.assertIn('Katapult answered', out)
        rc, out = self.run_in([self.FLASH, 'f103'], answers='\n\n')
        self.assertEqual(rc, 0, out)
        self.assertIn('firmware WRITTEN OK', out)
        self.assertFalse(os.path.exists(self.erased), out)

    def test_from_the_display_the_toolhead_flash_again_clears_it(self):
        rc, out = self.run_in([self.FLASH, '--ui', 'display', 'f103'], answers='yes\nyes\n', FAKE_WRITE_RC='1')
        self.assertIn('::fail katapult-write', out)
        self.assertIn('::result f103 fail katapult', out)
        self.assertTrue(os.path.exists(self.erased))
        self.assertIn('A power-cycle does NOT help', read(self.mcu_log))
        # the next run: the ROM path again, then the firmware
        rc, out = self.run_in([self.FLASH, '--ui', 'display', 'f103'], answers='yes\nyes\n')
        self.assertIn('::result f103 ok', out)
        self.assertFalse(os.path.exists(self.erased), read(self.mcu_log))

    def test_a_failed_firmware_write_keeps_it(self):
        rc, out = self.run_in([self.FLASH, '--install-katapult', 'f103'], answers='\n\n\n\n',
                              FAKE_FT_WRITE_RC='1')
        self.assertIn('FLASH FAILED', out)
        self.assertTrue(os.path.exists(self.erased))
        self.assertIn('A power-cycle does NOT help', out)


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class KatapultRecord(StateRig):
    INSTALL = os.path.join(SCRIPTS, 'install-katapult.sh')
    FLASH = os.path.join(SCRIPTS, 'flash_mcus.sh')

    def test_silent_katapult_writes_no_record_and_is_no_success(self):
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n', FAKE_KATAPULT_SILENT='1')
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.mark), out)
        self.assertNotIn('=== Katapult installed ===', out)

    def test_from_the_display_silent_katapult_is_a_named_failure(self):
        rc, out = self.run_in([self.FLASH, '--ui', 'display', '--install-katapult', 'f103'],
                              answers='yes\nyes\nyes\n', FAKE_KATAPULT_SILENT='1')
        self.assertIn('::fail katapult-silent', out)
        self.assertIn('::result f103 fail katapult', out)
        self.assertFalse(os.path.exists(self.mark))

    def test_the_record_holds_the_answer_of_this_toolhead(self):
        rc, out = self.run_in([self.INSTALL], answers='\n\n\n', FAKE_KATAPULT_VERSION='v0.0.1-abc')
        self.assertEqual(rc, 0, out)
        self.assertIn('Software Version: v0.0.1-abc', read(self.mark))
        self.assertIn('MCU type: stm32f103xe', read(self.mark))

    def test_install_katapult_always_installs(self):
        self.write_mark('Software Version: v0.0.1-test\nMCU type: stm32f103xe\n')
        self.katapult_on_board()
        rc, out = self.run_in([self.FLASH, '--install-katapult', 'f103'], answers='\n\n\n\n')
        self.assertEqual(rc, 0, out)
        self.assertEqual(sum(1 for c in self.log() if c.startswith('stm32flash') and ' -o ' in c), 1, self.log())

    def test_from_the_display_install_katapult_always_installs(self):
        self.write_mark('Software Version: v0.0.1-test\nMCU type: stm32f103xe\n')
        self.katapult_on_board()
        rc, out = self.run_in([self.FLASH, '--ui', 'display', '--install-katapult', 'f103'], answers='yes\nyes\n')
        self.assertIn('::ask katapult-buttons', out)
        self.assertIn('::result f103 ok', out)

    def test_a_record_from_another_toolhead_counts_as_not_done(self):
        """the toolhead was swapped: the record is still on the host, the new board has no Katapult"""
        self.write_mark('Software Version: v0.0.1-test\nMCU type: stm32f103xe\n')
        rc, out = self.run_in([self.FLASH, '--ui', 'display', 'f103'], answers='no\n')
        self.assertIn('::katapult no', out)
        self.assertIn('::ask katapult-open', out)
        self.assertIn('::result f103 needs-open', out)

    def test_a_matching_record_flashes_straight_away(self):
        self.write_mark('Software Version: v0.0.1-test\nMCU type: stm32f103xe\n')
        self.katapult_on_board()
        rc, out = self.run_in([self.FLASH, '--ui', 'display', 'f103'])
        self.assertIn('::katapult yes', out)
        self.assertIn('::result f103 ok', out)
        self.assertEqual(self.started('stm32flash'), 0)


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class TwoMainBoards(StateRig):
    FLASH = os.path.join(SCRIPTS, 'flash_mcus.sh')
    SET = os.path.join(SCRIPTS, 'set-mcu-serial.sh')

    def setUp(self):
        super().setUp()
        self.byid = os.path.join(self.tmp, 'by-id')
        os.makedirs(self.byid)
        self.first = os.path.join(self.byid, 'usb-Klipper_stm32f407xx_AAAA-if00')
        self.mine = os.path.join(self.byid, 'usb-Klipper_stm32f407xx_BBBB-if00')
        for p in (self.first, self.mine):
            open(p, 'w').close()
        self.cfg = os.path.join(self.home, 'printer_data', 'config', 'printer_MCU.cfg')
        os.makedirs(os.path.dirname(self.cfg))
        self.env['ARCO_BYID_DIR'] = self.byid

    def write_cfg(self, serial):
        with open(self.cfg, 'w') as f:
            f.write('[mcu]\nserial: %s\n\n[mcu MKS_THR]\nserial: /dev/ttyS0\n' % serial)

    def test_the_configured_board_is_flashed(self):
        self.write_cfg(self.mine)
        rc, out = self.run_in([self.FLASH, 'f407'])
        self.assertEqual(rc, 0, out)
        flash = [c for c in self.log() if c.startswith('make flash')]
        self.assertEqual(len(flash), 1, self.log())
        self.assertIn('FLASH_DEVICE=%s' % self.mine, flash[0])
        self.assertIn('serial: %s\n' % self.mine, read(self.cfg))

    def test_without_a_configured_match_it_stops(self):
        placeholder = '/dev/serial/by-id/usb-Klipper_stm32f407xx_CHANGE-your-chip-id-if00'
        self.write_cfg(placeholder)
        rc, out = self.run_in([self.FLASH, '--ui', 'display', 'f407'])
        self.assertIn('::result f407 fail ambiguous', out)
        self.assertEqual([c for c in self.log() if c.startswith('make flash')], [])
        self.assertIn('serial: %s\n' % placeholder, read(self.cfg))
        self.assertIn('2 F407 boards', read(self.mcu_log))

    def test_one_board_is_taken_as_before(self):
        os.remove(self.first)
        self.write_cfg('/dev/serial/by-id/usb-Klipper_stm32f407xx_CHANGE-your-chip-id-if00')
        rc, out = self.run_in([self.FLASH, 'f407'])
        self.assertEqual(rc, 0, out)
        self.assertIn('serial: %s\n' % self.mine, read(self.cfg))

    def test_set_mcu_serial_keeps_the_configured_one(self):
        self.write_cfg(self.mine)
        r = subprocess.run(['bash', self.SET], env=dict(self.env, ARCO_MCU_CFG=self.cfg, ARCO_SERIAL_WAIT='0'),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('already set', r.stdout)


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash')
class RootHelper(unittest.TestCase):
    """host-mcu-install with the system calls stood in: the unit is the same (cmp says so), install / mv / sync
    do nothing, systemctl fails on request. /usr/local and /etc are never written."""
    SCRIPT = os.path.join(SCRIPTS, 'arco-mcuflash-root.sh')

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-root-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, 'bin')
        home = os.path.join(self.tmp, 'home')
        os.makedirs(os.path.join(home, 'klipper', 'out'))
        os.makedirs(self.bin)
        with open(os.path.join(home, 'klipper', 'out', 'klipper.elf'), 'wb') as f:
            f.write(b'\x7fELF\x02\x01\x01' + b'\0' * 64)
        self.calls = os.path.join(self.tmp, 'calls.log')
        stubs = {
            'getent': 'echo "mks:x:1000:1000::%s:/bin/bash"' % home,
            'install': 'echo "install $*" >> "$CALLS"',
            'mv': 'echo "mv $*" >> "$CALLS"',
            'cmp': 'exit 0',
            'sync': 'exit 0',
            'systemctl': 'echo "systemctl $*" >> "$CALLS"\n'
                         'case " $* " in *" ${FAKE_FAIL:-none} "*) exit 1;; esac\nexit 0',
        }
        for name, body in stubs.items():
            with open(os.path.join(self.bin, name), 'w', newline='\n') as f:
                f.write('#!/bin/bash\n' + body + '\n')
            os.chmod(os.path.join(self.bin, name), 0o755)

    def run_helper(self, **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], CALLS=self.calls, SUDO_USER='mks')
        e.update(env)
        r = subprocess.run(['bash', self.SCRIPT, 'host-mcu-install'], env=e, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=30)
        return r.returncode, r.stdout

    def test_everything_works(self):
        rc, out = self.run_helper()
        self.assertEqual(rc, 0, out)

    def test_a_failed_restart_is_a_failure(self):
        rc, out = self.run_helper(FAKE_FAIL='restart')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('klipper-mcu', out)

    def test_a_failed_enable_is_a_failure(self):
        rc, out = self.run_helper(FAKE_FAIL='enable')
        self.assertNotEqual(rc, 0, out)


if __name__ == '__main__':
    unittest.main()
