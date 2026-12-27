"""Flashing the MCUs from the display (ownmcu.py): versions and selection, the run driven by flash_mcus.sh's "::"
lines, the owner's hands on the help page, the state across the power-cycle, and where it is offered."""
import asyncio
import json
import os
import tempfile
import unittest

from arcoscreen import own_hmi, ownmcu       # noqa: E402
from test_ownpanel import drain, make_screen, run   # noqa: E402  (tests/conftest.py puts the repo on sys.path)

WANT = 'v0.13.0-699-gc707dd19-dirty'


class FakeStdin(object):
    def __init__(self):
        self.data = []

    def write(self, b):
        self.data.append(b)

    async def drain(self):
        return None


class FakeProc(object):
    """flash_mcus.sh --ui display: the given '::' lines; after an ask it waits for the answer on stdin"""

    def __init__(self, lines, rc=0):
        self.lines, self.rc = list(lines), rc
        self.stdin = FakeStdin()
        self.stdout = self

    async def readline(self):
        if not self.lines:
            return b''
        line = self.lines.pop(0)
        if line.startswith('::ask'):
            want = len(self.stdin.data) + 1
            self.lines.insert(0, '#wait %d' % want)
        elif line.startswith('#wait'):
            while len(self.stdin.data) < int(line.split()[1]):
                await asyncio.sleep(0.001)
            return await self.readline()
        return line.encode() + b'\n'

    async def wait(self):
        return self.rc


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)

        async def tiny(_):
            await asyncio.sleep(0.001)
        self.s.sleep = tiny
        self.versions = {'mcu': 'v0.12.0-1-gabc', 'mcu MKS_THR': '', 'mcu rpi': WANT}
        mr = self.s.mr
        mr.printer_info = {'state': 'ready', 'state_message': 'Printer is ready', 'software_version': WANT}
        orig = mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query':
                mr.calls.append((method, params))
                return {'status': {o: {'mcu_version': v} for o, v in self.versions.items() if v}}
            return await orig(method, params, timeout)
        mr.call = call
        self.s.klippy = 'ready'
        self.procs = []
        self.args = []

        async def fake_exec(*args, **kw):
            self.args.append(list(args))
            return self.procs.pop(0)
        self.s.mcu_exec = fake_exec

    def settle(self, secs=0.05):
        run(asyncio.sleep(secs))

    def start(self, coro):
        return asyncio.get_event_loop().create_task(coro)


class Versions(Base):
    def test_rows_and_what_is_ticked(self):
        run(self.s.mcu_open())
        rows = {r['id']: r['status'] for r in self.s.mcu_rows}
        self.assertEqual(rows, {'f407': 'old', 'f103': 'unknown', 'host': 'ok'})
        self.assertEqual(self.s.mcu_sel, {'f407', 'f103'})       # what does not match Klipper
        cmds = drain(self.panel)
        self.assertIn('page mcuflash', cmds)
        self.assertTrue(any('t_ver1.txt="v0.12.0-1-gabc → v0.13.0-699-gc707dd19"' in c for c in cmds), cmds)

    def test_all_matching_ticks_nothing_and_says_so(self):
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT.replace('-dirty', '')}
        run(self.s.mcu_open())
        self.assertEqual(self.s.mcu_sel, set())
        self.assertIn('v0.13.0-699-gc707dd19', self.s.mcu_info)

    def test_klipper_not_ready_names_its_message(self):
        self.s.klippy = 'error'
        self.s.mr.printer_info = {'state': 'error', 'software_version': WANT,
                                  'state_message': "mcu 'mcu': Unable to connect\nOnce the underlying issue ..."}
        run(self.s.mcu_open())
        self.assertEqual(self.s.mcu_sel, {'f407', 'f103', 'host'})
        self.assertIn('Unable to connect', self.s.mcu_info)

    def test_rows_toggle_and_nothing_selected_is_refused(self):
        run(self.s.mcu_open())
        self.s.handle('mcu:all')
        self.s.handle('mcu:all')
        self.assertEqual(self.s.mcu_sel, set())
        self.s.handle('mcu:go')
        self.assertIn('confirm', self.panel.current_page)
        self.s.handle('mcu:row 3')
        self.assertEqual(self.s.mcu_sel, {'host'})


class Flashing(Base):
    def test_all_three_with_katapult_buttons_then_power_cycle(self):
        run(self.s.mcu_open())
        self.s.mcu_sel = {'f407', 'f103', 'host'}
        self.procs.append(FakeProc([
            '::start f407', '::step f407 flash', '::result f407 ok',
            '::start f103', '::ask katapult-buttons', '::step f103 katapult-erase', '::step f103 flash',
            '::result f103 ok', '::start host', '::result host ok', '::powercycle']))
        task = self.start(self.s.mcu_flash(['f407', 'f103', 'host']))
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuhelp')
        self.assertEqual(self.s.mcu_help, 'buttons')
        cmds = drain(self.panel)
        self.assertIn('vis p_photo,1', cmds)
        self.assertIn('vis t_wide,0', cmds)               # it would cover the photo
        self.assertTrue(any(c.startswith('mcuhelp.p_photo.pic=48') or c.startswith('p_photo.pic=48') for c in cmds),
                        cmds)
        self.s.handle('mcuhelp:yes')                  # done: BOOT held, RESET tapped, BOOT let go
        self.settle()
        run(task)
        self.assertEqual(self.args[0][-3:], ['f407', 'f103', 'host'])
        self.assertNotIn('--install-katapult', self.args[0])
        self.assertEqual(self.s.mcu_help, 'cycle')       # the power-cycle page stays up
        with open(self.s.mcu_state_path()) as f:
            st = json.load(f)
        self.assertEqual(st['stage'], 'powercycle')
        self.assertEqual(st['sel'], ['f407', 'f103', 'host'])
        self.assertTrue(st['opened'])                    # the toolhead was opened: close it on the way

    def test_the_answer_reaches_the_script(self):
        proc = FakeProc(['::start f103', '::ask reset-once', '::result f103 fail write'])
        self.procs.append(proc)
        task = self.start(self.s.mcu_flash(['f103']))
        self.settle()
        self.assertEqual(self.s.mcu_help, 'reset')
        self.s.handle('mcuhelp:no')
        self.settle()
        run(task)
        self.assertEqual(proc.stdin.data, [b'no\n'])

    def test_toolhead_not_open_yet_resumes_after_the_power_on(self):
        self.procs.append(FakeProc(['::step f103 probe', '::katapult no', '::ask katapult-open',
                                    '::result f103 needs-open', '::finished']))
        task = self.start(self.s.mcu_flash(['f407', 'f103']))
        self.settle()
        self.assertEqual(self.s.mcu_help, 'open')
        self.s.handle('mcuhelp:no')                   # "later": switch off and open it first
        self.settle()
        run(task)
        with open(self.s.mcu_state_path()) as f:
            st = json.load(f)
        self.assertEqual(st, {'stage': 'opening', 'sel': ['f407', 'f103']})
        # the next start: Home offers the flash again, with Katapult on the way
        s2, panel2, _, _ = make_screen(self.tmp)
        s2.FW_STATE, s2.sleep, s2.mcu_exec, s2.mr.call = self.s.FW_STATE, self.s.sleep, self.s.mcu_exec, self.s.mr.call
        s2.klippy = 'ready'
        s2.fw_settled = True
        s2.mcu_resume_check()
        self.settle()
        self.assertEqual(panel2.current_page, 'mcuflash')
        self.assertTrue(s2.mcu_katapult_ok)
        self.assertEqual(s2.mcu_sel, {'f407', 'f103'})
        self.assertFalse(os.path.exists(s2.mcu_state_path()))      # asked once
        self.procs.append(FakeProc(['::finished']))
        run(s2.mcu_flash(['f407', 'f103']))
        self.assertIn('--install-katapult', self.args[-1])

    def test_after_the_power_cycle_every_mcu_is_checked(self):
        self.s.mcu_state_save(stage='powercycle', sel=['f407', 'f103'], opened=True, res={})
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.s.mcu_verified, {'f407': True, 'f103': True})
        self.assertIn('v0.13.0-699-gc707dd19', self.s.mcu_info)
        self.assertFalse(os.path.exists(self.s.mcu_state_path()))

    def test_a_failed_check_says_so(self):
        self.s.mcu_state_save(stage='powercycle', sel=['f103'], opened=False, res={})
        self.versions = {'mcu': WANT, 'mcu MKS_THR': 'v0.12.0-1-gabc', 'mcu rpi': WANT}
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.s.mcu_verified, {'f103': False})
        self.assertIn('arco-mcuflash.log', self.s.mcu_info)

    def test_the_script_giving_up_is_shown(self):
        self.procs.append(FakeProc(['::fail root-helper'], rc=1))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertIsNone(self.s.mcu_run)

    def test_only_the_host_mcu_needs_no_power_cycle(self):
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.procs.append(FakeProc(['::start host', '::step host flash', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.s.mcu_verified, {'host': True})
        self.assertFalse(os.path.exists(self.s.mcu_state_path()))

    def test_not_while_printing(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        run(self.s.mcu_open())
        self.s.mcu_sel = {'host'}
        self.s.handle('mcu:go')
        self.assertEqual(self.args, [])
        self.assertEqual(self.panel.current_page, 'confirm')


class Offered(Base):
    def trouble(self, message):
        self.s.klippy = 'error'
        self.s.mr.printer_info = {'state': 'error', 'state_message': message, 'software_version': WANT}
        run(self.s.klippy_trouble())
        return drain(self.panel)

    def test_an_mcu_message_offers_the_flash(self):
        cmds = self.trouble("mcu 'mcu': Unable to connect")
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertTrue(any('b_yes.txt="Go to flashing"' in c for c in cmds), cmds)
        self.s.handle('confirm:yes')
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuflash')

    def test_no_second_question_beside_the_flash_page_after_the_toolhead_was_opened(self):
        """power off at "Open the toolhead", power on: the flash page comes by itself, on the boards' old firmware"""
        self.s.mcu_state_save(stage='opening', sel=['f407', 'f103'])
        self.assertFalse(any('Go to flashing' in c for c in self.trouble("mcu 'mcu': Unable to connect")))
        self.assertIsNone(self.s.klippy_seen)
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.assertTrue(self.s.mcu_katapult_ok)                  # "Open the toolhead" is not asked again
        self.trouble("mcu 'mcu': Unable to connect")             # Klipper gives up only now
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.trouble('Option \'foo\' is not valid in section \'printer\'')     # another trouble is still told
        self.assertEqual(self.panel.current_page, 'confirm')

    def test_the_power_cycle_page_shows_no_empty_button(self):
        def fills():
            return [c for c in drain(self.panel) if c.startswith('fill 394,370,184,76,')]
        self.s.mcu_help_show('open')
        self.assertEqual(fills(), [])
        self.s.mcu_help_show('cycle')
        self.assertTrue(fills())

    def test_a_config_error_keeps_the_restart(self):
        cmds = self.trouble('Option \'foo\' is not valid in section \'printer\'')
        self.assertFalse(any('Go to flashing' in c or 'Zum Flashen' in c for c in cmds))

    def test_not_during_a_fresh_install_first_start(self):
        open(self.s.fw_path('first-setup'), 'w').close()
        self.trouble("mcu 'mcu': Unable to connect")
        self.assertNotEqual(self.panel.current_page, 'confirm')
        os.remove(self.s.fw_path('first-setup'))      # the setup is done: now it asks
        self.s.first_setup_done()
        self.settle()
        self.assertEqual(self.panel.current_page, 'confirm')

    def test_power_list_has_the_entry(self):
        from arcoscreen import ownlist
        self.assertIn('mcu', ownlist.POWER)
        self.s.power_ask('mcu')
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuflash')

    def test_the_page_preinit_renders(self):
        run(self.s.mcu_open())
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.panel.page_detected(own_hmi.PAGES['mcuflash'])
        drain(self.panel)                             # the preinit wiped the texts; they come back on @mcuflash:open
        self.s.handle('mcuflash:open')
        self.assertIn('Main board', self.panel.desired[('mcuflash', 't_nm1', 'txt')])

    def test_pages_exist(self):
        self.assertIn('mcuflash', own_hmi.PAGES)
        self.assertIn('mcuhelp', own_hmi.PAGES)
        self.assertEqual(ownmcu.base_version(WANT), 'v0.13.0-699-gc707dd19')


class OlderWhileReady(Base):
    """Klipper ready, MCUs on an older compatible version (test printer, 2026-11-13): asked only when the kit asks
    for it (firmware/mcu/FLASH-REQUEST), once per request (2026-11-14: only on request)"""
    OLD = 'v0.13.0-600-gaaaaaaa'

    def setUp(self):
        super().setUp()
        self.versions = {'mcu': self.OLD, 'mcu MKS_THR': self.OLD, 'mcu rpi': WANT}
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)
        self.req = os.path.join(self.tmp, 'FLASH-REQUEST')
        self._orig = ownmcu.REQUEST_FILE
        ownmcu.REQUEST_FILE = self.req

    def tearDown(self):
        ownmcu.REQUEST_FILE = self._orig

    def request(self, text):
        with open(self.req, 'w', encoding='utf-8') as f:
            f.write('# the kit asks the printers to flash their MCUs\n%s\n' % text)

    def ready(self):
        """what Klipper's ready does: look for a kit request"""
        self.s.mcu_request_check_soon()
        self.settle(0.3)
        return drain(self.panel)

    def test_never_on_its_own(self):
        self.assertFalse(any('update recommended' in c for c in self.ready()))
        self.assertNotEqual(self.panel.current_page, 'confirm')

    def test_a_kit_request_asks_once(self):
        self.request('2026-11-13 Klipper v0.13.0-827')
        cmds = self.ready()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertTrue(any('MCU update recommended' in c for c in cmds), cmds)
        self.assertTrue(any('b_no.txt="Later"' in c for c in cmds), cmds)
        self.s.handle('confirm:no')
        self.settle()
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertFalse(any('update recommended' in c for c in self.ready()))     # answered: not again
        self.request('2026-12-01 Klipper v0.13.0-900')                           # the next release asks again
        self.ready()
        self.assertEqual(self.panel.current_page, 'confirm')

    def test_yes_opens_the_page_with_the_old_ones(self):
        self.request('r1')
        self.ready()
        self.s.handle('confirm:yes')
        self.settle()
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.assertEqual(self.s.mcu_sel, {'f407', 'f103'})        # the host MCU already matches

    def test_not_after_the_first_run_setup_without_a_request(self):
        self.s.first_setup_done()
        self.settle(0.3)
        self.assertFalse(any('update recommended' in c for c in drain(self.panel)))

    def test_after_the_first_run_setup_when_the_image_asks(self):
        self.request('shipped-with-the-image')
        self.s.shaper_offer_soon = lambda: None          # only the MCU question here (ShaperOffer below)
        self.s.first_setup_done()
        self.settle(0.3)
        self.assertEqual(self.panel.current_page, 'confirm')
        self.s.handle('confirm:no')
        self.settle()
        drain(self.panel)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertFalse(any('update recommended' in c for c in self.ready()))     # the image's request is answered

    def test_a_request_with_matching_mcus_is_answered_silently(self):
        self.versions = {'mcu': WANT.replace('-dirty', ''), 'mcu MKS_THR': '', 'mcu rpi': WANT}
        self.request('r2')
        self.ready()
        self.assertNotEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.s.settings.get('mcu_request_seen'), 'r2')

    def test_not_while_printing(self):
        self.request('r3')
        self.s.state['print_stats'] = {'state': 'printing'}
        self.ready()
        self.assertNotEqual(self.panel.current_page, 'confirm')


class ShaperOffer(Base):
    """end of the first-run setup: the input shaper is offered once, it is needed before the first print
    (2026-11-14); after an MCU flash's power-cycle on the next quiet ready"""

    def setUp(self):
        super().setUp()
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.freqs = (0.0, 0.0)
        mr = self.s.mr
        inner = mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and 'configfile' in (params or {}).get('objects', {}):
                x, y = self.freqs
                return {'status': {'configfile': {'settings': {'input_shaper': {'shaper_freq_x': x,
                                                                                 'shaper_freq_y': y}}}}}
            return await inner(method, params, timeout)
        mr.call = call
        self.gcodes = []

        async def gcode(script, timeout=10):
            self.gcodes.append(script)
        self.s.gcode = gcode
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)

    def setup_done(self):
        self.s.first_setup_done()
        self.settle(0.3)
        return drain(self.panel)

    def test_offered_once_after_the_setup_and_starts_without_a_second_question(self):
        cmds = self.setup_done()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertTrue(any('Calibrate the input shaper' in c for c in cmds), cmds)
        self.assertTrue(any('before the first print' in c for c in cmds), cmds)
        self.s.handle('confirm:yes')
        self.settle(0.3)
        self.assertIn(self.panel.current_page, ('calib', 'view'))   # the fake run ends at once: the result page
        self.assertTrue(any('SHAPER_CALIBRATE' in g or 'CALIBRATE_SHAPER' in g for g in self.gcodes), self.gcodes)
        self.assertFalse(os.path.exists(self.s.fw_path('shaper-offer')))

    def test_later_leaves_a_note_and_does_not_ask_again(self):
        self.setup_done()
        self.s.handle('confirm:no')
        self.settle(0.5)
        self.assertTrue(any('before the first print' in c for c in drain(self.panel)))
        self.s.shaper_offer_soon()
        self.settle(0.3)
        self.assertFalse(any('Calibrate the input shaper' in c for c in drain(self.panel)))

    def test_nothing_when_the_shaper_is_calibrated(self):
        self.freqs = (56.2, 39.4)
        self.setup_done()
        self.assertNotEqual(self.panel.current_page, 'confirm')
        self.assertFalse(os.path.exists(self.s.fw_path('shaper-offer')))

    def test_waits_for_klipper_and_survives_a_restart(self):
        self.s.klippy = 'error'                         # the MCUs come first (their flash and power-cycle)
        self.setup_done()
        self.assertTrue(os.path.exists(self.s.fw_path('shaper-offer')))
        self.s.klippy = 'ready'                         # after the power-cycle: the next ready offers it
        self.s.shaper_offer_soon()
        self.settle(0.3)
        self.assertEqual(self.panel.current_page, 'confirm')

    def finale(self):
        self.s.setup_finale_due = True                  # the name dialog was answered
        self.s.spawn(self.s.setup_finale())
        self.settle(0.8)
        return drain(self.panel)

    def test_setup_end_asks_the_shaper_as_the_one_question(self):
        open(self.s.fw_path('shaper-offer'), 'w').close()
        cmds = self.finale()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertTrue(any('Calibrate the input shaper' in c for c in cmds), cmds)
        self.assertFalse(any('All set' in c for c in cmds), cmds)
        self.s.handle('confirm:yes')
        self.settle(0.3)
        self.assertTrue(any('SHAPER_CALIBRATE' in g or 'CALIBRATE_SHAPER' in g for g in self.gcodes), self.gcodes)

    def test_setup_end_offers_no_calibration_while_klipper_is_not_ready(self):
        # a fresh install from the factory system: the MCU flash comes first (2026-11-19)
        open(self.s.fw_path('shaper-offer'), 'w').close()
        self.s.klippy = 'error'
        cmds = self.finale()
        self.assertFalse(any('Calibrate' in c or 'calibrate' in c for c in cmds), cmds)
        self.assertNotEqual(self.panel.current_page, 'confirm')
        self.assertTrue(os.path.exists(self.s.fw_path('shaper-offer')))   # asked after the flash
        self.assertFalse(self.s.setup_finale_due)

    def test_setup_end_offers_no_calibration_while_an_mcu_flash_is_due(self):
        open(self.s.fw_path('shaper-offer'), 'w').close()
        self.s.mcu_request = lambda: 'kit-1'
        cmds = self.finale()
        self.assertFalse(any('Calibrate' in c or 'calibrate' in c for c in cmds), cmds)
        self.assertTrue(os.path.exists(self.s.fw_path('shaper-offer')))

    def test_no_offer_without_a_fresh_install(self):
        self.s.shaper_offer_soon()
        self.settle(0.3)
        self.assertNotEqual(self.panel.current_page, 'confirm')


class VersionsOfStoppedKlipper(unittest.TestCase):
    TEXT = ('MCU Protocol error\n\nThis is frequently caused by running an older version of the\nfirmware on the MCU(s). Fix '
            'by recompiling and flashing the\nfirmware.\n\nYour Klipper version is: v0.14.0-7-ge6c3e65f-dirty\n'
            'MCU(s) which should be updated:\nmcu: Current version v0.11.0-122-ge6ef48cd-dirty-20230330_062524-mkspi\n'
            'MKS_THR: Current version v0.11.0-122-ge6ef48cd-dirty-20261127_191709-unbound\n'
            'rpi: Current version v0.14.0-7-ge6c3e65f\nUp-to-date MCU(s):\n<none>\n\nOnce the underlying issue is '
            "corrected, use the \"RESTART\"\ncommand to reload the config and restart the host software.\n\nmcu 'MKS_THR': "
            'Command format mismatch: query_adxl345 oid=%c rest_ticks=%u vs query_adxl345 oid=%c clock=%u rest_ticks=%u')

    def test_the_boards_klipper_named_are_not_called_unreachable(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        s.klippy = 'error'
        s.mr.printer_info = {'state': 'error', 'state_message': self.TEXT,
                             'software_version': 'v0.14.0-7-ge6c3e65f-dirty'}
        run(s.mcu_read())
        self.assertEqual([(r['id'], r['status']) for r in s.mcu_rows], [('f407', 'old'), ('f103', 'old'), ('host', 'ok')])
        self.assertEqual(s.mcu_sel, {'f407', 'f103'})             # the host MCU already fits

    def test_a_board_klipper_could_not_reach_stays_unknown(self):
        self.assertEqual(ownmcu.versions_in("mcu 'mcu': Unable to connect"), {})
        self.assertEqual(ownmcu.versions_in(''), {})


if __name__ == '__main__':
    unittest.main()
