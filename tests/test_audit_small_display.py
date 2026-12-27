"""Smaller display findings of the audit 2026-11-26: dead texts, wording and characters, the panel events against
interface.json, the MCU flash's reasons and its power-cycle across a service restart, the flasher's rates and the
kit firmware from a package, the cancel / pause buttons, the file list's order of answers, a question left without
an answer, the UART after a read error, and the update package (where it lies, its types, the AMS file, the
restart afterwards).   py -m pytest tests/test_audit_small_display.py"""
import ast
import asyncio
import importlib
import inspect
import json
import os
import re
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownlist, ownmcu, ownpages, ownpanel, ownprint, ownsystem, textfit   # noqa: E402
from arcoscreen import update, updatepkg as uu                                                     # noqa: E402
from test_ownpanel import drain, fake_tft, make_screen, run, settle                               # noqa: E402
from test_mcuflash import WANT, FakeProc                                                          # noqa: E402
from test_mcuflash import Base as McuBase                                                          # noqa: E402
from test_update import MANIFEST                                                                   # noqa: E402

LANGS = ownpanel.LANGS
BODY_W, BODY_LINES = own_hmi.SIZES['confirm']['t_body'][0] - 2, own_hmi.SIZES['confirm']['t_body'][1] // 25
WIDE_W, WIDE_LINES = own_hmi.SIZES['mcuhelp']['t_wide'][0] - 2, own_hmi.SIZES['mcuhelp']['t_wide'][1] // 25


def flat(text):
    """a text as the panel got it, without the line breaks the host put in (and the spaces they replaced)"""
    return text.replace('\\r', '').replace('\r', '').replace(' ', '')


def lines(text, width):
    return len(textfit.wrap(text, width, textfit.DEFAULT_FONT).split('\r'))


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)

    def get(self, page, obj, attr='txt'):
        return self.panel.desired.get((page, obj, attr), '').strip('"').replace('\\r', '\r')

    def title(self):
        return self.get('confirm', 't_title')

    def body(self):
        return self.get('confirm', 't_body')


# ---------------------------------------------------------------------------------------------------- texts
class Texts(unittest.TestCase):
    NEW = ('mcu_unreach_t', 'mcu_fail_unreachable', 'mcu_fail_klipper-running', 'mcu_fail_nothing-selected',
           'mcu_fail_katapult-tools', 'mcu_fail_katapult-clone', 'mcu_fail_katapult-config',
           'mcu_fail_katapult-erase', 'mcu_fail_katapult-write', 'up_reboot_fail_t', 'up_reboot_fail_b',
           'up_reboot_due')

    def test_t4_dead_keys_are_gone(self):
        for key in ('c_running', 'c_zoff', 's_off_idle', 's_off_never', 's_off_always'):
            self.assertNotIn(key, ownpanel.MSG, key)
            self.assertNotIn(key, ownpages.MSG, key)

    def test_t6c_multicolour_wording(self):
        de = ownprint.MSG['mm_b'][0]
        self.assertNotIn('geslict', de)
        self.assertIn('für mehrere Farben gesliced', de)

    def test_t6d_verify_is_a_sentence(self):
        # since 2026-11-27 a next step follows on its own line (tests/test_update_host_errors.py)
        self.assertTrue(update.MSG['up_verify'][0].startswith('Die Version stimmt danach nicht.\r'))
        self.assertTrue(update.MSG['up_verify'][1].startswith('The version does not match afterwards.\r'))

    def test_t6e_typographic_characters_the_font_holds(self):
        for key in ('hmi_upd_b', 'wifi_conn_t', 'a_loading', 'sens_auto_i', 'sens_none_i'):
            for i, text in enumerate(ownpanel.MSG[key]):
                for ascii_form in ('->', '...', '"') + (() if key == 'sens_none_i' else (' - ',)):
                    self.assertNotIn(ascii_form, text, (key, LANGS[i]))     # sens_none_i: the tile's own '-'
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, text), (key, LANGS[i], text))
        self.assertIn('→', ownpanel.MSG['hmi_upd_b'][0])
        self.assertIn('2–3 min', ownpanel.MSG['a_loading'][0])
        self.assertEqual(ownpanel.MSG['wifi_conn_t'][0], 'Verbinde …')
        self.assertEqual(ownlist.MSG['sens_auto_i'][0], 'Sensor »chamber«')

    def test_new_texts_six_languages_placeholders_and_glyphs(self):
        for key in self.NEW:
            texts = ownpanel.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            marks = [re.findall(r'%[sd]', t) for t in texts]
            self.assertTrue(all(m == marks[0] for m in marks), key)
            for i, t in enumerate(texts):
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))

    def test_mcu_texts_fit_the_dialog(self):
        for key in self.NEW[1:9]:
            for i, t in enumerate(ownpanel.MSG[key]):
                self.assertLessEqual(lines(t, BODY_W), BODY_LINES, (key, LANGS[i]))

    def test_the_main_board_text_names_the_guide_and_no_buttons(self):
        for i, t in enumerate(ownmcu.MSG['mcu_fail_unreachable']):
            self.assertIn('docs/MCU-FLASH.md', t, LANGS[i])
            self.assertIn('When an MCU no longer answers', t, LANGS[i])
            for word in ('BOOT', 'RESET'):
                self.assertNotIn(word, t, LANGS[i])

    def test_titles_fit(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        for key in ('mcu_unreach_t', 'up_reboot_fail_t'):
            for i, t in enumerate(ownpanel.MSG[key]):
                font, _ = panel.fitter.font_for('confirm', 't_title', t)
                self.assertTrue(textfit.holds(font, t), (key, LANGS[i]))
                self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2,
                                     (key, LANGS[i]))


# ---------------------------------------------------------------------------------------------------- T9
def handler_keys():
    """the literal `key == '...'`, `key in (...)`, `page == '...'` of OwnScreen.handle"""
    tree = ast.parse(textwrap.dedent(inspect.getsource(ownpanel.OwnScreen.handle)))
    keys, pages = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id in ('key', 'page'):
            for comp in node.comparators:
                if isinstance(comp, ast.Constant):
                    vals = [comp.value]
                elif isinstance(comp, (ast.Tuple, ast.List, ast.Set)):
                    vals = [e.value for e in comp.elts if isinstance(e, ast.Constant)]
                else:
                    vals = []
                (keys if node.left.id == 'key' else pages).update(vals)
    return keys, pages


def interface_events():
    with open(os.path.join(ROOT, 'display-interface', 'interface.json'), encoding='utf-8') as f:
        events = json.load(f)['events']
    keys = set()
    for texts in events.values():
        for text in texts if isinstance(texts, list) else [texts]:
            page, _, rest = text[1:].partition(':')
            keys.add('%s:%s' % (page, rest.partition(' ')[0]))
    return keys


class HandlerAgainstInterface(unittest.TestCase):
    # branches of handle() whose event interface.json does not describe: only the two switches of a display before
    # 0.6.4 (click, signals) -- the current panel no longer sends them. A new branch without its event in
    # interface.json, or an event added there, makes this list wrong: then correct the one or the other.
    NOT_DESCRIBED = {'settings:click', 'settings:signals'}
    # events the panel handles itself (its own page changes): handle() only logs them
    PANEL_ONLY = {'home:calib', 'home:fans', 'home:more', 'home:move', 'home:temps', 'more:open', 'nav:back',
                  'nav:home', 'setup:start'}

    def setUp(self):
        self.keys, self.pages = handler_keys()
        self.events = interface_events()

    def test_every_branch_has_its_event(self):
        missing = {k for k in self.keys if k not in self.events}
        self.assertEqual(missing, self.NOT_DESCRIBED)
        event_pages = {e.split(':')[0] for e in self.events}
        self.assertEqual({p for p in self.pages if p not in event_pages}, set())

    def test_every_event_reaches_a_branch(self):
        unhandled = {e for e in self.events if e not in self.keys and e.split(':')[0] not in self.pages}
        self.assertEqual(unhandled, self.PANEL_ONLY)

    def test_the_panel_only_events_go_to_the_log_line(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, _, _, _ = make_screen(tempfile.mkdtemp())
        for event in sorted(self.PANEL_ONLY):
            with self.assertLogs('arcoscreen', 'INFO') as logs:
                s.handle(event)
            self.assertTrue(any('nothing to do' in line for line in logs.output), (event, logs.output))


# ---------------------------------------------------------------------------------------------------- MCU flash
class McuReasons(McuBase):
    def help_text(self):
        return self.panel.desired.get(('mcuhelp', 't_wide', 'txt'), '').strip('"')

    def test_f3_unreachable_main_board_is_said_after_the_run(self):
        self.versions = {'mcu': 'v0.12.0-1-gabc', 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.procs.append(FakeProc(['::start f407', '::step f407 build', '::result f407 fail unreachable',
                                    '::finished']))
        run(self.s.mcu_flash(['f407']))
        self.assertEqual(self.panel.current_page, 'confirm')
        title = self.panel.desired[('confirm', 't_title', 'txt')].strip('"')
        self.assertEqual(title, self.s.msg('mcu_unreach_t'))
        body = self.panel.desired[('confirm', 't_body', 'txt')].strip('"')
        self.assertEqual(flat(body), flat(self.s.msg('mcu_fail_unreachable')))
        self.assertEqual(self.s.confirm_back, 'mcuflash')

    def test_f3_on_the_power_cycle_page_when_another_was_written(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 fail unreachable', '::start f103',
                                    '::step f103 flash', '::result f103 ok', '::powercycle']))
        run(self.s.mcu_flash(['f407', 'f103']))
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertIn(flat(self.s.msg('mcu_fail_unreachable')), flat(self.help_text()))

    def test_f3_f11_the_power_cycle_page_still_fits(self):
        self.s.panel.current_page = 'mcuhelp'
        for lang in LANGS:
            self.s.settings.set('lang', lang)
            for notes in (['mcu_fail_unreachable'], ['mcu_fail_katapult-write'], ['mcu_fail_katapult-erase']):
                body = '\r'.join([self.s.msg('mh_cycle_fail', self.s.msg('mcu_f407')), self.s.msg('mh_cycle_rest')]
                                 + [self.s.msg(k) for k in notes])
                n = sum(lines(part, WIDE_W) for part in body.split('\r'))
                self.assertLessEqual(n, WIDE_LINES, (lang, notes))

    def test_f11_every_reason_of_the_scripts_has_a_text(self):
        reasons = set()
        for name in ('flash_mcus.sh', 'install-katapult.sh'):
            with open(os.path.join(ROOT, 'scripts', name), encoding='utf-8') as f:
                reasons |= set(re.findall(r'ev "fail ([a-z0-9-]+)"', f.read()))
        reasons.discard('katapult-cancelled')            # the owner's own Cancel: no notice
        self.assertTrue({'katapult-erase', 'katapult-write', 'klipper-running'} <= reasons, reasons)
        for reason in reasons:
            self.assertIn('mcu_fail_' + reason, ownmcu.MSG, reason)

    def test_f11_a_katapult_failure_is_named(self):
        for reason in ('klipper-running', 'nothing-selected', 'katapult-tools', 'katapult-clone',
                       'katapult-config', 'katapult-erase', 'katapult-write'):
            with self.subTest(reason=reason):
                self.procs.append(FakeProc(['::start f103', '::fail %s' % reason], rc=1))
                run(self.s.mcu_flash(['f103']))
                body = self.panel.desired[('confirm', 't_body', 'txt')].strip('"')
                self.assertEqual(flat(body), flat(self.s.msg('mcu_fail_' + reason)))
                self.assertNotIn(reason, body)

    def test_f11_a_katapult_failure_on_the_power_cycle_page(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::start f103', '::fail katapult-write',
                                    '::result f103 fail katapult', '::powercycle']))
        run(self.s.mcu_flash(['f407', 'f103']))
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertIn(flat(self.s.msg('mcu_fail_katapult-write')), flat(self.help_text()))


class McuPowerCycleAcrossRestart(McuBase):
    def setUp(self):
        super().setUp()
        self.boot = os.path.join(self.tmp, 'boot_id')
        self.set_boot('1111')
        patcher = mock.patch.object(ownsystem, 'BOOT_ID_FILE', self.boot)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_boot(self, value):
        with open(self.boot, 'w') as f:
            f.write(value + '\n')

    def written(self):
        self.procs.append(FakeProc(['::start f103', '::step f103 flash', '::result f103 ok', '::powercycle']))
        run(self.s.mcu_flash(['f103']))
        with open(self.s.mcu_state_path()) as f:
            st = json.load(f)
        self.assertEqual((st['stage'], st['boot']), ('powercycle', '1111'))

    def new_service(self):
        s2, panel2, _, _ = make_screen(self.tmp)
        s2.FW_STATE, s2.sleep, s2.mcu_exec, s2.mr.call = self.s.FW_STATE, self.s.sleep, self.s.mcu_exec, self.s.mr.call
        s2.klippy = 'ready'
        s2.fw_settled = True
        s2.mcu_resume_check()
        self.settle(0.2)
        return s2, panel2

    def test_f13_a_service_restart_does_not_take_the_check(self):
        self.written()
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        s2, panel2 = self.new_service()              # same boot: only arcoscreen was restarted
        self.assertEqual(s2.mcu_verified, {})
        self.assertTrue(os.path.exists(s2.mcu_state_path()))      # still waiting for the power-cycle
        self.assertEqual(s2.mcu_help, 'cycle')
        self.assertEqual(panel2.current_page, 'mcuhelp')

    def test_f13_after_the_power_cycle_it_checks(self):
        self.written()
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.set_boot('2222')
        s2, _ = self.new_service()
        self.assertEqual(s2.mcu_verified, {'f103': True})
        self.assertFalse(os.path.exists(s2.mcu_state_path()))

    def test_f13_a_state_without_a_boot_id_is_checked_as_before(self):
        self.s.mcu_state_save(stage='powercycle', sel=['f103'], opened=False, res={})
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        s2, _ = self.new_service()
        self.assertEqual(s2.mcu_verified, {'f103': True})


# ---------------------------------------------------------------------------------------------------- flashcli
def flashcli_module():
    if 'arcoscreen.flashcli' not in sys.modules:
        try:
            import fcntl  # noqa: F401
        except ImportError:                          # Windows: flashcli needs it only for the panel lock
            sys.modules['fcntl'] = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_NB=4)
    return importlib.import_module('arcoscreen.flashcli')


class FlashCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cli = flashcli_module()
        self.tft = os.path.join(self.tmp, 'arco-unbound-9.9.9.tft')
        fake_tft(self.tft)

    def test_f10_no_rate_above_230400(self):
        for baud in ('460800', '921600'):
            with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
                self.cli.main(['--baud', baud, '--check', self.tft])
        for baud in ('115200', '230400'):
            with mock.patch('sys.stdout'):
                self.assertEqual(self.cli.main(['--baud', baud, '--check', self.tft]), 0)

    def flash(self, *extra):
        OwnScreen = self.cli.OwnScreen
        fake_fcntl = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_NB=4)
        with mock.patch.object(OwnScreen, 'PANEL_LOCK', os.path.join(self.tmp, 'panel.lock')), \
                mock.patch.object(OwnScreen, 'FW_STATE', os.path.join(self.tmp, 'st', 'display-flash.state')), \
                mock.patch.object(self.cli, 'fcntl', fake_fcntl), \
                mock.patch.object(self.cli.tftflash, 'flash', lambda *a, **k: 'comok 1'), \
                mock.patch('sys.stdout'):
            self.assertEqual(self.cli.main(list(extra) + [self.tft]), 0)
            return OwnScreen.__new__(OwnScreen).fw_state()[0]

    def test_u18_the_kit_firmware_from_a_package_counts_as_done(self):
        self.assertEqual(self.flash('--kit'), 'done')
        self.assertEqual(self.flash(), 'foreign')       # another .tft without --kit: as before

    def test_u18_the_package_step_says_kit(self):
        cmds = []
        with mock.patch.object(uu, '_run', lambda cmd, dry: (cmds.append(cmd), 0)[1]), mock.patch('sys.stdout'):
            uu.install_display({'file': 'd.tft', 'version': '9.9.9'}, self.tmp, True)
        flash = [c for c in cmds if 'arcoscreen.flashcli' in c]
        self.assertEqual(len(flash), 1, cmds)
        self.assertIn('--kit', flash[0])


# ---------------------------------------------------------------------------------------------------- print page
class PrintButtons(Base):
    def setUp(self):
        super().setUp()
        self.s.state['print_stats'] = {'state': 'standby'}
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'print_duration': 60}})
        settle()
        drain(self.panel)

    def calls(self, name):
        return [m for m, _ in self.s.mr.calls if m == name]

    def test_dh6_the_end_summary_stays_when_the_cancel_answer_comes_late(self):
        gate = asyncio.Event()
        orig = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.print.cancel':
                self.s.mr.calls.append((method, params))
                await gate.wait()
                return {}
            return await orig(method, params, timeout)
        self.s.mr.call = call
        self.s.handle('print:stop')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.calls('printer.print.cancel'), ['printer.print.cancel'])
        self.s.merge({'print_stats': {'state': 'cancelled'}})      # the end arrives before the RPC answer
        settle()
        summary = self.title()
        self.assertEqual(self.panel.current_page, 'confirm')
        gate.set()
        settle()
        self.assertEqual(self.panel.current_page, 'confirm')         # not sent back to `printing`
        self.assertEqual(self.title(), summary)

    def test_dh6_without_a_summary_it_still_goes_back(self):
        self.s.handle('print:stop')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.panel.current_page, 'printing')

    def test_dh7_a_double_tap_pauses_once(self):
        self.s.handle('print:pause')
        self.s.handle('print:pause')                   # the second tap before the answer
        settle()
        self.s.handle('print:pause')                   # answered, the state not updated yet
        settle()
        self.assertEqual(len(self.calls('printer.print.pause')), 1)
        self.assertEqual(self.calls('printer.print.resume'), [])
        self.s.merge({'print_stats': {'state': 'paused'}})
        self.s.handle('print:pause')
        self.s.handle('print:pause')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 1)
        self.assertNotIn('Command refused', self.title())

    def test_dh7_a_failed_call_does_not_hold_the_button(self):
        self.s.mr.fail = {'printer.print.pause'}
        self.s.handle('print:pause')
        settle()
        self.s.mr.fail = set()
        self.s.handle('print:pause')
        settle()
        self.assertEqual(len(self.calls('printer.print.pause')), 2)

    def test_dh7_the_hold_ends_by_itself(self):
        self.s.handle('print:pause')
        settle()
        real = time.monotonic
        with mock.patch.object(ownprint.time, 'monotonic', lambda: real() + ownprint.TOGGLE_HOLD + 1):
            self.s.handle('print:pause')
            settle()
        self.assertEqual(len(self.calls('printer.print.pause')), 2)


# ---------------------------------------------------------------------------------------------------- files
class FileListOrder(Base):
    def test_dh12_a_late_answer_for_the_old_folder_is_dropped(self):
        gate = asyncio.Event()
        listing = {'gcodes/old': {'dirs': [], 'files': [{'filename': 'old.gcode', 'size': 1, 'modified': 1}]},
                   'gcodes/new': {'dirs': [], 'files': [{'filename': 'new.gcode', 'size': 1, 'modified': 1}]}}

        async def call(method, params=None, timeout=10):
            if method == 'server.files.get_directory':
                if params['path'] == 'gcodes/old':
                    await gate.wait()
                return listing[params['path']]
            return {}
        self.s.mr.call = call
        self.s.files.path = 'old'
        slow = asyncio.get_event_loop().create_task(self.s.files_load())
        settle()
        self.s.files.path = 'new'
        run(self.s.files_load())
        gate.set()
        run(slow)
        self.assertEqual([e.name for e in self.s.files.files_here], ['new.gcode'])
        self.assertEqual(self.s.files.path, 'new')


# ---------------------------------------------------------------------------------------------------- confirm
class ConfirmLeft(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(ownpanel, 'CONFIRM_LEFT', 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.panel.page_detected(own_hmi.PAGES['home'])

    def ask(self):
        async def act():
            return None
        self.s.confirm('Title', 'Body', action=act, no=lambda: None)
        self.assertIsNotNone(self.s.pending)

    def test_dh13_leaving_without_an_answer_drops_the_question(self):
        self.ask()
        self.panel.page_detected(own_hmi.PAGES['home'])       # Home on the dialog, no Yes / No
        settle()
        self.assertIsNone(self.s.pending)
        self.assertIsNone(self.s.pending_no)

    def test_dh13_the_maintenance_reminder_comes_again(self):
        self.ask()
        self.panel.page_detected(own_hmi.PAGES['home'])
        settle()
        with mock.patch.object(self.s.maint, 'due', lambda: [0]),                 mock.patch.object(type(self.s), 'printer_idle', property(lambda _: True)):
            self.assertTrue(self.s.maint_reminder())

    def test_dh13_a_page_frame_from_before_the_dialog_keeps_it(self):
        self.ask()
        self.panel.page_detected(own_hmi.PAGES['home'])       # still on its way when the dialog opened
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        settle()
        self.assertIsNotNone(self.s.pending)

    def test_dh13_the_screensaver_over_it_keeps_it(self):
        self.ask()
        self.panel.page_detected(own_hmi.PAGES['saver'])
        settle()
        self.assertIsNotNone(self.s.pending)


# ---------------------------------------------------------------------------------------------------- UART
class FakeSerial(object):
    made = []

    def __init__(self, port, baud, timeout=None):
        self.n = len(FakeSerial.made)
        FakeSerial.made.append(self)
        self.closed = False
        self.data = b'\x88\xff\xff\xff'

    def read(self, n):
        if self.closed:
            raise OSError('closed')
        if self.n == 0:
            raise OSError('device reports readiness to read but returned no data')
        if self.data:
            out, self.data = self.data[:n], self.data[n:]
            return out
        time.sleep(0.005)
        return b''

    @property
    def in_waiting(self):
        return len(self.data)

    def close(self):
        self.closed = True

    def write(self, data):
        pass


class SerialReopen(unittest.TestCase):
    def test_dh14_a_read_error_opens_the_port_again(self):
        from arcoscreen import __main__ as amain
        FakeSerial.made = []
        loop = asyncio.new_event_loop()
        got = []
        with mock.patch.dict(sys.modules, {'serial': types.SimpleNamespace(Serial=FakeSerial)}), \
                mock.patch.object(amain, 'REOPEN_DELAY', 0.01):
            link = amain.SerialLink('/dev/null', 115200, got.append, loop)
            loop.run_until_complete(asyncio.sleep(0.3))
            self.assertEqual(len(FakeSerial.made), 2)
            self.assertTrue(FakeSerial.made[0].closed)
            self.assertEqual(got, [b'\x88\xff\xff\xff'])          # the touch works again
            link.close()                                         # handed over (display update): stays closed
            link._reopen()
            self.assertEqual(len(FakeSerial.made), 2)
        loop.run_until_complete(asyncio.sleep(0.05))
        loop.close()
        self.assertFalse(any(t.name == 'tjc-reader' and t.is_alive() for t in threading.enumerate()))


# ---------------------------------------------------------------------------------------------------- package
class PackagePlaces(Base):
    def write(self, *parts, data=None):
        path = os.path.join(self.tmp, 'gcodes', *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            json.dump(MANIFEST if data is None else data, f)
        return path

    def test_u12_the_canonical_place_first(self):
        want = self.write('USB', 'UNBOUND-UPDATE', 'manifest.json')
        self.write('USB', 'manifest.json')
        self.assertEqual(self.s.find_update_package(), os.path.dirname(want))

    def test_u12_a_package_without_its_folder(self):
        self.write('USB', 'manifest.json')
        self.assertEqual(self.s.find_update_package(), os.path.join(self.tmp, 'gcodes', 'USB'))

    def test_u12_one_folder_deeper_beside_a_tft(self):
        path = self.write('USB', 'arco-unbound-1.0.8', 'manifest.json')
        fake_tft(os.path.join(os.path.dirname(path), 'arco-unbound-2.3.0.tft'))
        self.assertEqual(self.s.find_update_package(), os.path.dirname(path))

    def test_u12_an_unpacked_zip_with_the_folder_inside(self):
        path = self.write('USB', 'Unbound-1.0.8', 'UNBOUND-UPDATE', 'manifest.json')
        self.assertEqual(self.s.find_update_package(), os.path.dirname(path))

    def test_u12_another_programs_manifest_is_not_a_package(self):
        self.write('USB', 'webapp', 'manifest.json', data={'name': 'app', 'icons': []})
        fake_tft(os.path.join(self.tmp, 'gcodes', 'USB', 'webapp', 'arco.tft'))
        self.assertIsNone(self.s.find_update_package())

    def test_u18_the_command_line_looks_in_gcodes_usb(self):
        want = self.write('USB', 'UNBOUND-UPDATE', 'manifest.json')
        with mock.patch.object(uu, 'GCODES_USB', os.path.join(self.tmp, 'gcodes', 'USB*')):
            self.assertEqual(uu.find_package(), want)

    def test_u18_no_swd_banner(self):
        self.assertNotIn('SWD', inspect.getsource(uu.cmd_apply))


class ManifestTypes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def read(self, m):
        path = os.path.join(self.tmp, 'manifest.json')
        with open(path, 'w') as f:
            json.dump(m, f)
        return uu.read_manifest(path)

    def bad(self, change):
        m = json.loads(json.dumps(MANIFEST))
        change(m)
        with self.assertRaises(ValueError):
            self.read(m)

    def test_u16_wrong_types_are_refused_at_once(self):
        self.bad(lambda m: m['components'][1].__setitem__('name', ['Display']))
        self.bad(lambda m: m['components'][1].__setitem__('file', 7))
        self.bad(lambda m: m['components'][1].__setitem__('requires', ['unbound']))
        self.bad(lambda m: m['components'][1].__setitem__('requires', {'unbound': 1}))
        self.bad(lambda m: m['components'][1].__setitem__('order', '2'))
        self.bad(lambda m: m['components'][0].__setitem__('reboot', 'yes'))
        self.bad(lambda m: m['components'][0].__setitem__('install', ['x.sh']))
        self.bad(lambda m: m.__setitem__('components', {'id': 'display'}))
        self.bad(lambda m: m['components'].__setitem__(0, 'unbound'))
        with self.assertRaises(ValueError):
            self.read(['not', 'an', 'object'])

    def test_u16_the_sample_and_a_number_version_still_read(self):
        _, comps = self.read(MANIFEST)
        self.assertEqual(set(comps), {'unbound', 'display', 'ams'})
        m = json.loads(json.dumps(MANIFEST))
        m['components'][2]['version'] = 25400
        _, comps = self.read(m)
        self.assertEqual(comps['ams']['version'], '25400')

    def test_u16_the_checked_firmware_file_is_taken(self):
        for name, data in (('FW_Arco-AMS_a.bin', b'unknown'), ('FW_Arco-AMS_b.bin', b'checked')):
            with open(os.path.join(self.tmp, name), 'wb') as f:
                f.write(data)
        known = os.path.join(self.tmp, 'known.json')
        with open(known, 'w') as f:
            json.dump({'firmware': [{'sha256': uu.file_sha256(os.path.join(self.tmp, 'FW_Arco-AMS_b.bin'))}]}, f)
        with mock.patch.object(uu, 'AMS_KNOWN', known):
            got = uu.user_file({'file': 'USER:FW_Arco-AMS_*.bin'}, self.tmp)
        self.assertEqual(os.path.basename(got), 'FW_Arco-AMS_b.bin')
        with mock.patch.object(uu, 'AMS_KNOWN', os.path.join(self.tmp, 'none.json')):
            got = uu.user_file({'file': 'USER:FW_Arco-AMS_*.bin'}, self.tmp)
        self.assertEqual(os.path.basename(got), 'FW_Arco-AMS_a.bin')      # none checked: the first, named later


# ---------------------------------------------------------------------------------------------------- restart
class UpdateRestart(Base):
    def setUp(self):
        super().setUp()
        self.boot = os.path.join(self.tmp, 'boot_id')
        self.set_boot('1111')
        patcher = mock.patch.object(ownsystem, 'BOOT_ID_FILE', self.boot)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_boot(self, value):
        with open(self.boot, 'w') as f:
            f.write(value + '\n')

    def test_u14_a_refused_restart_is_said(self):
        self.s.mr.fail = {'machine.reboot'}
        run(self.s.update_reboot())
        self.assertEqual(self.title(), self.s.msg('up_reboot_fail_t'))
        self.assertIn(self.s.msg('up_reboot_fail_b'), self.body())

    def test_u14_the_dropped_connection_is_no_failure(self):
        async def call(method, params=None, timeout=10):
            raise ConnectionError('moonraker disconnected')
        self.s.mr.call = call
        run(self.s.update_reboot())
        self.assertEqual(self.title(), self.s.msg('pw_down_t'))

    def kit_line(self):
        run(self.s.system_info())
        return self.get('system', 't_v2')

    def test_u14_the_system_page_says_restart_pending(self):
        self.s.settings.set(update.REBOOT_DUE, '1111')
        self.assertIn(self.s.msg('up_reboot_due'), self.kit_line())
        self.set_boot('2222')                          # restarted since
        self.assertNotIn(self.s.msg('up_reboot_due'), self.kit_line())
        self.assertIsNone(self.s.settings.get(update.REBOOT_DUE))

    def test_u14_the_note_fits_the_value_field(self):
        w = own_hmi.SIZES['system']['t_v2'][0] - 2
        for lang in LANGS:
            text = '%s  (%s)' % ('v1.0.10-12-gabcdef0', ownpanel.MSG['up_reboot_due'][LANGS.index(lang)])
            font, _ = self.panel.fitter.font_for('system', 't_v2', text)
            self.assertTrue(textfit.holds(font, text), lang)
            self.assertLessEqual(textfit.width(font, text), w, lang)


class UpdateRestartMark(unittest.TestCase):
    """the host step that asks for the restart leaves the mark (test_update's package and fakes)"""

    def test_u14_the_restart_question_leaves_the_mark(self):
        import test_update
        case = test_update.Base('run')
        case.setUp()
        try:
            boot = os.path.join(case.tmp, 'boot_id')
            with open(boot, 'w') as f:
                f.write('1111\n')
            case.INSTALLED = {'unbound': '1.2.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25400'}
            with mock.patch.object(ownsystem, 'BOOT_ID_FILE', boot):
                case.open()
                case.go()
                case.yes()
                self.assertEqual(case.title(), 'Neustart nötig')
                self.assertEqual(case.s.settings.get(update.REBOOT_DUE), '1111')
                case.s.handle('confirm:no')                   # "No": the System page keeps saying it
                self.assertTrue(case.s.update_reboot_due())
        finally:
            case.doCleanups()


if __name__ == '__main__':
    unittest.main()
