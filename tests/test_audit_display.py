"""Display service findings of the audit 2026-11-26: an own-texts file in another encoding, a lone % in an own
text, the Klipper trouble dialog's state and its restart, the heater buttons during a print, the text for
"unload all" in a pause, the AMS update marker on the disk, the panel lock before the UART, the probe rates of the
display flash, the MCU flash's new fail reasons, the Chinese labels of the confirm buttons.
py tests/test_audit_display.py"""
import asyncio
import json
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownfirmware, ownpanel, texts, tftflash, updatepkg as uu   # noqa: E402
from test_ownpanel import drain, make_screen, run, settle                                   # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def methods(self):
        return [m for m, _ in self.s.mr.calls]

    def title(self):
        return self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"')


class OwnTexts(unittest.TestCase):
    def test_a_file_in_another_encoding_does_not_stop_the_service(self):
        """cp1252 from a Windows editor: UnicodeDecodeError in OwnScreen's constructor, a restart loop"""
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, 'arcoscreen_texts.cfg'), 'wb') as f:
            f.write('[de]\npr_pause = Anhalten für kurz\n'.encode('cp1252'))
        with self.assertLogs('arcoscreen.texts', 'WARNING') as logs:
            s, _, _, _ = make_screen(tmp)
        self.assertTrue(any('UTF-8' in line for line in logs.output), logs.output)
        self.assertTrue(s.texts.get('de', 'pr_pause').startswith('Anhalten'))   # the rest of the file still counts

    def test_a_utf8_file_with_a_bom_is_read(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, 'arcoscreen_texts.cfg'), 'wb') as f:
            f.write('[de]\npr_pause = Anhalten für kurz\n'.encode('utf-8-sig'))
        s, _, _, _ = make_screen(tmp)
        self.assertEqual(s.texts.get('de', 'pr_pause'), 'Anhalten für kurz')

    def test_a_lone_percent_in_a_text_with_placeholders_is_skipped(self):
        """'%d 100% Dateien' has the placeholder %d, but formatting it raised (ValueError) inside the dialog"""
        # ("% f" in "100% fertig" counts as a placeholder and was refused already; "% D" is none)
        result, problems = texts.parse('[de]\nf_count = %d 100% Dateien\n', ownpanel.MSG, ownpanel.LANGS)
        self.assertEqual(result, {})
        self.assertTrue(problems and 'f_count' in problems[0], problems)

    def test_a_doubled_percent_is_still_fine(self):
        result, problems = texts.parse('[de]\nf_count = %d Dateien 100%% fertig\n', ownpanel.MSG, ownpanel.LANGS)
        self.assertEqual(problems, [])
        self.assertEqual(result['de']['f_count'] % 3, '3 Dateien 100% fertig')


class KlippyDialog(Base):
    def setUp(self):
        super().setUp()
        self.s.klippy = 'ready'
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)

    def shutdown(self):
        self.s.mr.klippy_state = 'shutdown'
        self.s.mr.printer_info = {'state': 'shutdown', 'state_message': "MCU 'mcu' shutdown: Timer too close"}
        self.s.on_notify('notify_klippy_shutdown', [])
        settle()
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        self.assertEqual(self.s.klippy_dialog, 'trouble')

    def test_another_dialog_over_it_clears_the_state_and_the_pill_asks_again(self):
        self.shutdown()
        self.s.confirm('Error', 'Bed mesh', yes=False)          # e.g. an error notice of a job
        self.assertIsNone(self.s.klippy_dialog)
        self.s.klippy_bar_tap()                                  # the status bar pill: asks again
        settle()
        self.assertEqual(self.title(), 'Klipper stopped')
        self.assertEqual(self.s.klippy_dialog, 'trouble')

    def test_leaving_for_another_page_clears_the_state(self):
        self.shutdown()
        self.panel.goto('home')
        self.assertIsNone(self.s.klippy_dialog)

    def test_a_moonraker_reconnect_to_a_ready_klipper_closes_the_dialog(self):
        self.shutdown()
        self.s.mr.klippy_state = 'ready'
        self.s.on_notify(ownpanel.moonraker.LOST, [])
        run(self.s.on_connect())
        settle()
        self.assertIsNone(self.s.klippy_dialog)
        self.assertNotEqual(self.panel.current_page, 'confirm')

    def test_yes_on_a_stale_dialog_sends_no_restart(self):
        """Klipper is ready again meanwhile (restarted from Mainsail): "Yes" must not reset a ready printer"""
        self.shutdown()
        self.s.klippy = 'ready'
        self.s.handle('confirm:yes')
        settle()
        self.assertNotIn('printer.firmware_restart', self.methods())
        self.assertNotIn('printer.restart', self.methods())
        self.assertIsNone(self.s.klippy_dialog)

    def test_yes_while_still_stopped_restarts(self):
        self.shutdown()
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('printer.firmware_restart', self.methods())


class HeatersDuringAPrint(Base):
    def print_state(self, state):
        self.s.state['print_stats'] = {'state': state}

    def test_all_off_cool_and_heat_wait_for_the_end_of_the_print(self):
        for state in ('printing', 'paused'):
            self.print_state(state)
            self.s.temps_event('alloff', '')
            self.s.fil_event('cool', '')
            if state == 'printing':
                self.s.fil_event('heat', '')
            settle()
            self.assertEqual(self.scripts(), [], state)
            self.assertEqual(self.title(), self.s.msg('busy_print_t'))

    def test_heat_works_in_a_paused_print(self):
        """2026-11-27: a runout pause sends the owner to the filament page, which must heat for the new filament"""
        self.print_state('paused')
        self.s.fil_event('heat', '')
        settle()
        self.assertEqual(self.scripts(), ['M104 S220'])

    def test_a_single_target_during_the_print_stays_settable(self):
        self.print_state('printing')
        self.s.temps_event('set', 'n 215')
        settle()
        self.assertEqual(self.scripts(), ['SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215'])

    def test_without_a_print_they_work_as_before(self):
        self.print_state('standby')
        self.s.temps_event('alloff', '')
        self.s.fil_event('cool', '')
        self.s.fil_event('heat', '')
        settle()
        self.assertEqual(self.scripts(), ['TURN_OFF_HEATERS', 'M104 S0', 'M104 S%d' % ownpanel.ownpages.LOAD_TEMP])


class HeatForTheLoadedFilament(Base):
    """2026-12-08: Heat on the filament page always heated to 220 C, with PETG or ABS in the head too"""

    def setUp(self):
        super().setUp()
        self.s.state['print_stats'] = {'state': 'standby'}

    def ams(self, loaded, present=True):
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'loaded': loaded, 'filament_present': present}

    def heat(self):
        self.s.fil_event('heat', '')
        settle()
        return self.scripts()

    def test_the_ams_slot_in_the_head_heats_to_its_saved_temperature(self):
        self.ams(3)
        real = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and 'save_variables' in params['objects']:
                self.s.mr.calls.append((method, params))
                return {'status': {'save_variables': {'variables': {'arco_ams_temp3': 260.0}}}}
            return await real(method, params, timeout)
        self.s.mr.call = call
        self.assertEqual(self.heat(), ['M104 S260'])

    def test_without_a_saved_one_the_remembered_material_counts(self):
        self.ams(2)
        self.s.settings.set('ams_mat', {'2': ['PETG', 250]})
        self.assertEqual(self.heat(), ['M104 S250'])

    def test_without_an_ams_the_filament_page_material_counts(self):
        self.s.settings.set('ams_mat', {'0': ['ABS', 270]})
        self.assertEqual(self.heat(), ['M104 S270'])

    def test_nothing_in_the_head_or_nothing_known_stays_at_the_load_temperature(self):
        self.ams(2, present=False)                        # the AMS knows a slot, but the head is empty
        self.s.settings.set('ams_mat', {'2': ['PETG', 250]})
        self.assertEqual(self.heat(), ['M104 S%d' % ownpanel.ownpages.LOAD_TEMP])
        self.s.mr.calls.clear()
        self.ams(1)                                       # loaded, but its material was never asked
        self.assertEqual(self.heat(), ['M104 S%d' % ownpanel.ownpages.LOAD_TEMP])


class UnloadAllInAPause(Base):
    def test_the_refusal_does_not_say_it_works_while_paused(self):
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'responsive': True}
        self.s.state['print_stats'] = {'state': 'paused'}
        self.s.ams_event('unall', '')
        self.assertEqual(self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"'),
                         self.s.msg('busy_print_b'))


class AmsMarker(unittest.TestCase):
    def test_marker_and_copy_reach_the_disk_before_the_update(self):
        tmp = tempfile.mkdtemp()
        state = os.path.join(tmp, 'state')
        src = os.path.join(tmp, 'ams.bin')
        with open(src, 'wb') as f:
            f.write(b'\x01' * 64)
        synced = []
        real_fsync = os.fsync
        with mock.patch.object(uu, 'AMS_STATE_DIR', state), \
                mock.patch.object(uu, 'AMS_PENDING', os.path.join(state, 'ams-update.json')), \
                mock.patch.object(uu, 'AMS_COPY', os.path.join(state, 'ams-firmware.bin')), \
                mock.patch.object(uu.os, 'fsync', lambda fd: (synced.append(fd), real_fsync(fd))):
            uu.remember_ams(src, 25400, '/dev/serial/by-id/ams-unit-1', (18, 18))
            self.assertEqual(len(synced), 2)                          # the copy and the marker
            self.assertEqual(sorted(os.listdir(state)), ['ams-firmware.bin', 'ams-update.json'])   # no .tmp left
            with open(uu.AMS_PENDING) as f:
                self.assertEqual(json.load(f)['port'], '/dev/serial/by-id/ams-unit-1')
            self.assertEqual(uu.ams_pending()['version'], '25400')


class PanelLock(unittest.TestCase):
    def fake_fcntl(self, busy):
        calls = {'n': 0}

        def flock(f, how):
            calls['n'] += 1
            if calls['n'] <= busy:
                raise BlockingIOError('held')
        return types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=flock), calls

    def test_waits_while_a_flash_holds_it(self):
        fcntl, calls = self.fake_fcntl(busy=2)
        slept = []
        path = os.path.join(tempfile.mkdtemp(), 'arco-panel.lock')
        with mock.patch.dict(sys.modules, {'fcntl': fcntl}):
            lock = ownfirmware.wait_panel_lock(path, sleep=slept.append)
        self.assertIsNotNone(lock)
        self.assertEqual(calls['n'], 3)
        self.assertEqual(len(slept), 2)
        lock.close()

    def test_the_screen_keeps_the_lock_taken_before_the_uart(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        s, _, _, _ = make_screen(tmp)
        s.PANEL_LOCK = os.path.join(tmp, 'arco-panel.lock')
        held = object()
        s._panel_lock = held
        fcntl, calls = self.fake_fcntl(busy=0)
        with mock.patch.dict(sys.modules, {'fcntl': fcntl}):
            s.take_panel_lock()                               # a second flock of its own would fail (held)
        self.assertIs(s._panel_lock, held)
        self.assertEqual(calls['n'], 0)

    def test_main_takes_the_lock_before_it_opens_the_uart(self):
        from arcoscreen import __main__ as entry
        order = []

        def uart(*args):
            order.append('uart')
            raise SystemExit(0)                               # stop main() here: only the order counts
        with mock.patch.object(entry, 'wait_panel_lock', lambda path: order.append('lock')), \
                mock.patch.object(entry, 'SerialLink', uart):
            with self.assertRaises(SystemExit):
                entry.main(['--port', 'nowhere'])
        self.assertEqual(order, ['lock', 'uart'])


class DisplayFlashProbe(unittest.TestCase):
    def test_the_upload_rates_in_use_are_probed_before_the_old_fast_ones(self):
        bauds = tftflash.PROBE_BAUDS
        self.assertEqual(sorted(bauds), [9600, 115200, 230400, 460800, 921600])
        self.assertLess(bauds.index(tftflash.FAST_BAUD), bauds.index(921600))
        self.assertLess(bauds.index(tftflash.FAST_BAUD), bauds.index(460800))


class McuFlashFails(Base):
    def test_printing_and_aborted_have_texts_of_their_own(self):
        with open(os.path.join(ROOT, 'scripts', 'flash_mcus.sh'), encoding='utf-8') as f:
            script = f.read()
        sent = set(re.findall(r'ev "fail ([a-z-]+)"', script))
        for reason in ('printing', 'aborted'):
            self.assertIn(reason, sent)                       # the script sends them
            self.assertIn('mcu_fail_' + reason, ownpanel.MSG)  # and the panel has words for them
            self.assertNotIn('%', self.s.msg('mcu_fail_' + reason))


class ConfirmButtonsInChinese(Base):
    def test_the_buttons_get_a_font_that_holds_chinese(self):
        self.s.settings.set('lang', 'zh_hans')
        self.s.confirm('t', 'b', action=None)
        for name in ('b_yes', 'b_no'):
            font = int(self.panel.desired[('confirm', name, 'font')])
            text = self.panel.desired[('confirm', name, 'txt')].strip('"')
            self.assertTrue(ownpanel.textfit.holds(font, text), (name, font, text))

    def test_latin_keeps_the_font_of_the_page(self):
        self.s.settings.set('lang', 'de')
        self.s.confirm('t', 'b', action=None)
        self.assertEqual(self.panel.desired[('confirm', 'b_yes', 'font')], str(own_hmi.FONTS['confirm']['b_yes']))


if __name__ == '__main__':
    unittest.main()
