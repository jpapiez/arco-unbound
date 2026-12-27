"""Audit 5, the three fixes of 2026-12-14.

  U5-1  restoring a settings save moves the marker of the one-time printer.cfg safety values aside, so the next klipper
        start migrates the restored (possibly older) printer.cfg; on a file that is already migrated it changes nothing
  F5-1  nothing on the display reboots, shuts down, restarts Klipper, updates or flashes while an MCU flash runs (this
        service's own, one in its scope after a restart, or one holding the scripts' lock); display-flash.sh refuses too
  F5-3  the "Open the toolhead" page saves stage "opening" while it is shown: a plain power-off resumes there, not at
        "switch off and on"

The shell parts need bash, python3, flock and coreutils on a POSIX system
(WSL: cd tests; python3 -m unittest test_audit5_top3)."""
import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import ownmcu, ownpanel, textfit                                 # noqa: E402
from test_audit_rest_display import Base as ScreenBase                          # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, lines                  # noqa: E402
from test_mcu_refind_maint_repair import Scoped                                 # noqa: E402
from test_mcuflash import FakeProc                                              # noqa: E402
from test_ownpanel import run, settle                                           # noqa: E402
from test_settings_restore_checks import Base as RestoreBase, fake, read, write  # noqa: E402

try:
    import fcntl
except ImportError:                      # Windows
    fcntl = None

POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
FLOCK = POSIX and bool(shutil.which('flock')) and fcntl is not None
MIGRATE_GUARD = os.path.join(ROOT, 'scripts', 'apply-addon-merge.sh')
DISPLAY_FLASH = os.path.join(ROOT, 'scripts', 'display-flash.sh')
BUSY = ownpanel.MSG['busy_mcu_b'][1]


def flat(text):
    return text.replace('\\r', ' ').replace('\r', ' ')


# ---- U5-1 the restored printer.cfg gets the safety values again -------------------------------------------------
OLD_CFG = ('[include unbound_macro.cfg]\n\n[printer]\nkinematics: corexy\n\n[extruder]\nmin_temp: -100\n\n'
           '[heater_bed]\nmin_temp: -50\n\n[verify_heater extruder]\ncheck_gain_time: 100\nheating_gain: 1\n\n'
           '[idle_timeout]\ntimeout: 3600000\n')
MACRO = '[gcode_macro _UNBOUND_IDLE_TIMEOUT]\ngcode:\n    M84\n'


class RestoreMigratesAgain(RestoreBase):
    def setUp(self):
        super().setUp()
        self.mark = os.path.join(self.home, '.arco-unbound', 'printer-cfg-safety-migrated')
        self.pcfg = os.path.join(self.cfg, 'printer.cfg')
        write(os.path.join(self.bk, 'FORMAT'), 'arco-unbound-settings 1\n')
        write(os.path.join(self.bk, 'config', 'printer.cfg'), OLD_CFG)
        write(os.path.join(self.bk, 'config', 'unbound_macro.cfg'), MACRO)
        # the live printer as after a fresh image: migrated once (nothing to change), marker written
        write(self.pcfg, OLD_CFG.replace('-100', '-20').replace('-50', '-20'))
        write(os.path.join(self.cfg, 'unbound_macro.cfg'), MACRO)
        write(self.mark, 'nothing to change\n')

    def guard(self):
        """the klipper start's ExecStartPre (apply-addon-merge.sh), with this home"""
        e = dict(os.environ, HOME=self.home)
        return subprocess.run(['bash', MIGRATE_GUARD], env=e, capture_output=True, text=True)

    def test_the_marker_is_moved_aside_and_the_next_start_migrates_the_old_file(self):
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.pcfg), OLD_CFG)                         # the save's file, old values
        self.assertFalse(os.path.exists(self.mark))
        kept = [n for n in os.listdir(os.path.dirname(self.mark)) if n.startswith('printer-cfg-safety-migrated.pre-restore-')]
        self.assertEqual(len(kept), 1, os.listdir(os.path.dirname(self.mark)))
        self.assertIn('checked again at the next klipper start', r.stdout)
        g = self.guard()
        self.assertEqual(g.returncode, 0, g.stdout + g.stderr)
        text = read(self.pcfg)
        self.assertIn('min_temp: -20', text)
        self.assertNotIn('min_temp: -100', text)
        self.assertNotIn('min_temp: -50', text)
        self.assertIn('check_gain_time: 20\n', text)
        self.assertIn('heating_gain: 2\n', text)
        self.assertIn('timeout: 3600\ngcode:\n    _UNBOUND_IDLE_TIMEOUT', text)
        self.assertTrue(os.path.exists(self.mark))                         # done once more, then quiet again
        self.assertTrue(os.path.exists(self.pcfg + '.pre-safety.bak'))

    def test_a_save_that_is_already_migrated_stays_byte_for_byte(self):
        os.remove(self.mark)                                               # first: bring the file up to date
        g0 = self.guard()
        self.assertEqual(g0.returncode, 0, g0.stdout + g0.stderr)
        migrated = read(self.pcfg)
        write(os.path.join(self.bk, 'config', 'printer.cfg'), migrated)
        shutil.rmtree(os.path.join(self.cfg))
        write(self.pcfg, migrated)
        write(os.path.join(self.cfg, 'unbound_macro.cfg'), MACRO)
        write(self.mark, 'nothing to change\n')
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.mark))
        self.guard()
        self.assertEqual(read(self.pcfg), migrated)                        # run twice: nothing changed
        self.assertFalse(os.path.exists(self.pcfg + '.pre-safety.bak'))
        self.assertTrue(os.path.exists(self.mark))

    def test_no_marker_no_word(self):
        os.remove(self.mark)
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('safety', r.stdout)

    def test_a_restore_that_is_declined_leaves_the_marker(self):
        r = self.sb('restore-settings', stdin='n\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(self.mark))


# ---- F5-1 the lock -------------------------------------------------------------------------------------------------
@unittest.skipUnless(fcntl is not None, 'needs flock (POSIX)')
class LockHeld(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.path = os.path.join(self.d, 'arco-mcuflash.lock')

    def test_held_only_while_a_flash_holds_it(self):
        self.assertFalse(ownmcu.mcu_lock_held([self.path]))              # no file
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            self.assertFalse(ownmcu.mcu_lock_held([self.path]))          # the file alone is no flash
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)               # as `flock -n 9` in flash_mcus.sh
            self.assertTrue(ownmcu.mcu_lock_held([os.path.join(self.d, 'none'), self.path]))
            fcntl.flock(fd, fcntl.LOCK_UN)
            self.assertFalse(ownmcu.mcu_lock_held([self.path]))
        finally:
            os.close(fd)

    def test_the_paths_are_the_scripts_ones(self):
        self.assertEqual(ownmcu.MCU_LOCKS, ('/run/lock/arco-mcuflash.lock', '/tmp/arco-mcuflash.lock'))
        for name in ('flash_mcus.sh', 'install-katapult.sh'):
            with open(os.path.join(ROOT, 'scripts', name), encoding='utf-8') as f:
                # The scripts take the list from ARCO_MCU_LOCKS when a test sets it; the default is still these paths.
                paths = ' '.join(ownmcu.MCU_LOCKS)
                self.assertRegex(f.read(), r'for L in (%s|\$\{ARCO_MCU_LOCKS:-%s\}); do'
                                 % (re.escape(paths), re.escape(paths)), name)


# ---- F5-1 the display refuses --------------------------------------------------------------------------------------
class Refused(ScreenBase):
    def setUp(self):
        super().setUp()
        self.held = False
        orig = ownmcu.mcu_lock_held
        ownmcu.mcu_lock_held = lambda paths=None: self.held
        self.addCleanup(setattr, ownmcu, 'mcu_lock_held', orig)

    def methods(self):
        return [m for m, _ in self.s.mr.calls]

    def assert_refused(self):
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.title(), ownpanel.MSG['busy_t'][1])
        self.assertEqual(flat(self.body()), BUSY)

    def test_reboot_and_shutdown_while_the_display_flashes(self):
        for key, method in (('reboot', 'machine.reboot'), ('shutdown', 'machine.shutdown')):
            self.s.mcu_run = {'sel': ['f407'], 'cur': 'f407', 'step': 'flash', 'res': {}, 'cycle': False,
                              'opened': False}
            self.s.power_ask(key)
            self.assert_refused()
            self.s.mcu_run = None
            self.assertNotIn(method, self.methods())

    def test_the_yes_is_refused_when_a_flash_started_meanwhile(self):
        self.s.power_ask('reboot')
        self.assertEqual(self.title(), ownpanel.MSG['pw_reboot'][1])
        self.held = True                                     # a flash over SSH took the lock meanwhile
        self.s.handle('confirm:yes')
        settle()
        self.assert_refused()
        self.assertNotIn('machine.reboot', self.methods())
        self.held = False
        self.s.power_ask('reboot')
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('machine.reboot', self.methods())     # free again: as before

    def test_starting_and_found_after_a_restart_count_too(self):
        for flag in ('mcu_starting', 'mcu_bg'):
            setattr(self.s, flag, True)
            self.assertTrue(self.s.mcu_flash_running(), flag)
            self.assertFalse(self.s.power_free(), flag)
            setattr(self.s, flag, False)
        self.assertFalse(self.s.mcu_flash_running())
        self.assertTrue(self.s.power_free())

    def test_klipper_and_firmware_restart(self):
        self.held = True
        for key in ('klipper', 'firmware'):
            self.s.power_ask(key)
            self.assert_refused()
        self.assertFalse({'printer.restart', 'printer.firmware_restart'} & set(self.methods()))

    def test_usb_tft_and_kit_update(self):
        self.held = True
        run(self.s.usb_update())
        self.assert_refused()
        self.assertFalse(self.s.update_free())
        run(self.s.system_update())
        run(self.s.run_update(['klipper']))
        self.assertNotIn('machine.update.status', self.methods())
        self.assertNotIn('machine.update.upgrade', self.methods())
        self.s.up_comps = {}
        run(self.s.update_run(['display']))
        self.assert_refused()

    def test_the_tft_upload_itself_looks_last(self):
        """an update step comes long after its Yes: flash_tft looks once more before the UART goes away"""
        self.held = True
        before = self.s.fw_state()
        self.assertFalse(run(self.s.flash_tft(os.path.join(self.tmp, 'x.tft'))))
        self.assertEqual(self.s.uart.events, [])
        self.assertEqual(self.s.fw_state(), before)
        self.assert_refused()

    def test_an_automatic_display_flash_waits_for_the_mcu_flash(self):
        order = []

        async def sleep(_):
            order.append('wait')
            self.s.mcu_bg = False                            # the flash in its scope has ended
        self.s.sleep = sleep

        def flasher(*a, **kw):
            order.append('flash')
            raise OSError('stop here')
        self.s.flasher = flasher
        self.s.mcu_bg = True
        run(self.s.flash_firmware(os.path.join(self.tmp, 'x.tft'), 0))
        self.assertEqual(order, ['wait', 'flash'])

    def test_the_mainsail_dialog_flash_is_refused(self):
        self.held = True
        tft = os.path.join(self.tmp, 'x.tft')
        self.s.fw_expected = lambda: (tft, 'v1')
        started = []
        self.s.flash_firmware = lambda *a, **kw: started.append(a)
        self.s.display_command('flash')
        settle()
        self.assertEqual(started, [])
        scripts = [p.get('script', '') for m, p in self.s.mr.calls if m == 'printer.gcode.script']
        self.assertTrue(any('not during an MCU flash' in t for t in scripts), scripts)

    def test_no_klipper_question_under_an_ssh_flash(self):
        self.held = True
        self.s.klippy = 'error'
        self.s.mr.printer_info = {'state': 'error', 'state_message': "mcu 'mcu': Unable to connect"}
        run(self.s.klippy_trouble())
        self.assertNotEqual(self.panel.current_page, 'confirm')

    def test_power_mcu_entry_stays_open(self):
        self.held = True
        run(self.s.mcu_open())
        self.assertEqual(self.panel.current_page, 'mcuflash')

    def test_six_languages_the_font_holds_and_the_notice_fits(self):
        texts = ownpanel.MSG['busy_mcu_b']
        self.assertEqual(len(texts), len(ownpanel.LANGS))
        for lang, t in zip(ownpanel.LANGS, texts):
            self.assertNotIn('%', t)
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (lang, t))
            self.assertLessEqual(lines(t, BODY_W), BODY_LINES, lang)


# ---- F5-7 display-flash.sh -----------------------------------------------------------------------------------------
@unittest.skipUnless(FLOCK, 'needs bash, flock and python3 on a POSIX system')
class DisplayFlashScript(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.calls = os.path.join(self.d, 'calls')
        self.lock = os.path.join(self.d, 'arco-mcuflash.lock')
        os.makedirs(self.bin)
        for name in ('sudo', 'systemctl', 'python3'):
            fake(self.bin, name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        fake(self.bin, 'curl', 'exit 7')                    # Moonraker does not answer: no refusal (_print-guard.sh)
        fake(self.bin, 'sleep', 'exit 0')
        open(self.lock, 'w').close()

    def flash(self):
        e = dict(os.environ, CALLS=self.calls, ARCO_MCU_LOCKS=os.path.join(self.d, 'none') + ' ' + self.lock)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        return subprocess.run(['bash', DISPLAY_FLASH], env=e, capture_output=True, text=True)

    def log(self):
        return read(self.calls) if os.path.exists(self.calls) else ''

    def test_refused_while_an_mcu_flash_holds_the_lock(self):
        fd = os.open(self.lock, os.O_RDONLY)                 # read-only, as the MCU scripts open a foreign one
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = self.flash()
        finally:
            os.close(fd)
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)  # refused before anything was sent (2026-12-14)
        self.assertIn('An MCU firmware flash is running', r.stdout)
        self.assertNotIn('arcoscreen', self.log())           # the display service was not touched

    def test_goes_on_without_one(self):
        r = self.flash()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('stop arcoscreen', self.log())
        self.assertIn('arcoscreen.flashcli', self.log())
        self.assertIn('start arcoscreen', self.log())


# ---- F5-3 the "Open the toolhead" page -------------------------------------------------------------------------------
# after "already open": the run goes on and stops at its next question, so the stage between the two can be looked at
GOES_ON = ('::start f103', '::ask katapult-buttons', '::fail katapult-cancelled', '::result f103 fail katapult')


class OpenPage(Scoped):
    def ask_open(self, later=('::result f103 needs-open', '::finished')):
        self.procs.append(FakeProc(['::step f103 probe', '::katapult no', '::ask katapult-open'] + list(later)))
        task = asyncio.get_event_loop().create_task(self.s.mcu_flash(['f407', 'f103']))
        settle()
        self.assertEqual(self.s.mcu_help, 'open')
        return task

    def test_the_stage_is_opening_while_the_page_is_shown(self):
        task = self.ask_open()
        self.assertEqual(self.state(), {'stage': 'opening', 'sel': ['f407', 'f103']})
        self.s.handle('mcuhelp:no')                          # "Later": as before
        settle()
        run(task)
        self.assertEqual(self.state(), {'stage': 'opening', 'sel': ['f407', 'f103']})

    def test_a_plain_power_off_resumes_at_the_opened_toolhead(self):
        task = self.ask_open()
        task.cancel()                                        # the power goes: nothing after this point runs
        try:
            run(task)
        except asyncio.CancelledError:
            pass
        self.s.mcu_run, self.s.mcu_help_fut, self.s.mcu_help = None, None, None
        self.active[0] = False                               # a new boot: no scope
        self.start_again()
        run(asyncio.sleep(0.1))
        self.assertNotEqual(self.title(), ownmcu.MSG['mh_cycle_t'][1])
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.assertTrue(self.s.mcu_katapult_ok)
        self.assertEqual(self.s.mcu_sel, {'f407', 'f103'})
        self.assertEqual(self.s.mcu_info, ownmcu.MSG['mcu_opened'][1])
        self.assertEqual(self.state(), {})                   # asked once, as after "Later"
        self.procs.append(FakeProc(['::finished']))
        run(self.s.mcu_flash(['f407', 'f103']))
        self.assertIn('--install-katapult', self.args[-1])

    def test_already_open_goes_back_to_running(self):
        task = self.ask_open(GOES_ON)
        self.s.handle('mcuhelp:yes')
        settle()
        self.assertEqual(self.s.mcu_help, 'buttons')         # the run went on to the next question
        st = self.state()
        self.assertEqual((st.get('stage'), st.get('opened')), ('running', True))
        self.s.handle('mcuhelp:no')
        settle()
        run(task)

    def test_without_the_scope_already_open_leaves_no_stage(self):
        async def runner(args, timeout=45):
            self.runner.cmds.append(list(args))
            if args[0] == 'systemd-run':
                return 1, '', 'Failed to connect to bus: No medium found'
            return 0, '', ''
        self.s.cmd = runner
        task = self.ask_open(GOES_ON)
        self.assertEqual(self.state(), {'stage': 'opening', 'sel': ['f407', 'f103']})   # a power-off resumes too
        self.s.handle('mcuhelp:yes')
        settle()
        self.assertEqual(self.s.mcu_help, 'buttons')
        self.assertEqual(self.state(), {})
        self.s.handle('mcuhelp:no')
        settle()
        run(task)


if __name__ == '__main__':
    unittest.main()
