"""A paused print and what the display allows then (2026-11-27): the filament page loads, unloads, heats and extrudes
in a pause (a runout without the AMS sends the owner there) and asks again at the answer; refusals in a pause say
"paused, resume or cancel first"; Pause and Cancel during an AMS colour change wait for it with a notice and go out
once; a print counts only while Klipper is up.

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

py -3 -m pytest tests/test_paused_print.py"""
import asyncio
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, ownprint, textfit               # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, lines           # noqa: E402
from test_ownpanel import drain, make_screen, run, settle                 # noqa: E402

LANGS = ownpanel.LANGS
TITLE_W = own_hmi.SIZES['confirm']['t_title'][0] - 2


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.klippy = 'ready'
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def calls(self, name):
        return [m for m, _ in self.s.mr.calls if m == name]

    def get(self, page, obj):
        return self.panel.desired.get((page, obj, 'txt'), '').strip('"').replace('\\r', ' ')

    def title(self):
        return self.get('confirm', 't_title')

    def body(self):
        return self.get('confirm', 't_body')

    def flat(self, key, *args):
        return self.s.msg(key, *args).replace('\r', ' ')

    def print_state(self, state):
        self.s.state['print_stats'] = {'state': state}

    def event(self, text):
        self.s.handle(text)
        settle()


# ------------------------------------------------------------------------------------------- U1 the filament page
class FilamentInAPause(Base):
    def setUp(self):
        super().setUp()
        self.s.panel_fw = '0.6.6'                          # the temperature page of its own (filtemp)
        self.panel.page_detected(own_hmi.PAGES['filament'])
        drain(self.panel)

    def hot(self):
        self.s.state['extruder'] = {'temperature': 215.0, 'target': 220.0}

    def test_a_running_print_refuses_every_action(self):
        self.print_state('printing')
        self.hot()
        for action in ('load', 'unload', 'heat', 'cool', 'extrude', 'retract'):
            self.s.fil_event(action, '')
            settle()
            self.assertEqual(self.title(), 'Printing', action)
            self.assertEqual(self.body(), self.flat('busy_print_b'), action)
        self.assertEqual(self.scripts(), [])

    def test_load_in_a_pause_heats_and_feeds_in_place(self):
        self.print_state('paused')
        self.s.fil_event('load', '')
        settle()
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.event('filtemp:pick 1')
        self.assertEqual(len(self.scripts()), 1)
        self.assertTrue(self.scripts()[0].startswith('M109 S'), self.scripts())
        self.assertIn('G1 E60 F300', self.scripts()[0])

    def load(self):
        self.s.fil_event('load', '')
        settle()
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.event('filtemp:pick 1')
        return self.scripts()[-1]

    def test_a_load_in_a_pause_gives_the_nozzle_target_back(self):
        # the print's own target, not the load temperature: RESUME would print on with whatever is set
        self.print_state('paused')
        self.s.state['extruder'] = {'temperature': 214.0, 'target': 215.0}
        self.assertTrue(self.load().endswith('G1 E15 F150\nM104 S215'))

    def test_a_load_in_a_long_pause_leaves_the_nozzle_off_for_the_resume_to_heat(self):
        self.print_state('paused')                              # the idle timeout switched the nozzle off
        self.assertTrue(self.load().endswith('G1 E15 F150\nM104 S0'))

    def test_a_load_at_idle_leaves_the_nozzle_as_it_always_did(self):
        self.assertTrue(self.load().endswith('G1 E15 F150'))

    def heat(self, kept=None):
        if kept is not None:
            real = self.s.mr.call

            async def call(method, params=None, timeout=10):
                if method == 'printer.objects.query' and 'gcode_macro _UNBOUND_PAUSE_NOZZLE' in params['objects']:
                    return {'status': {'gcode_macro _UNBOUND_PAUSE_NOZZLE': {'target': kept}}}
                return await real(method, params, timeout)
            self.s.mr.call = call
        self.s.fil_event('heat', '')
        settle()
        return self.scripts()[-1]

    def test_heat_in_a_pause_keeps_the_temperature_of_the_print(self):
        self.print_state('paused')
        self.s.state['extruder'] = {'temperature': 190.0, 'target': 245.0}
        self.assertEqual(self.heat(), 'M104 S245')

    def test_heat_in_a_long_pause_takes_the_temperature_the_pause_kept(self):
        self.print_state('paused')                              # the idle timeout switched the nozzle off
        self.assertEqual(self.heat(kept=240.0), 'M104 S240')

    def test_heat_in_a_pause_without_a_known_temperature_and_at_idle(self):
        self.print_state('paused')
        self.assertEqual(self.heat(kept=0.0), 'M104 S220')
        self.print_state('standby')
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.assertEqual(self.heat(), 'M104 S220')

    def test_unload_heat_extrude_and_retract_in_a_pause(self):
        self.print_state('paused')
        self.s.settings.set('ams_mat', {'0': ['PLA', 230]})     # the material in the head is known: no question
        self.s.fil_event('unload', '')
        settle()
        self.s.fil_event('heat', '')
        settle()
        self.hot()
        self.s.fil_event('retract', '')
        settle()
        self.s.fil_event('extrude', '')
        settle()
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.event('filtemp:pick 1')
        self.assertEqual(self.scripts(), ['M109 S230\nM83\nG1 E5 F300\nG1 E-80 F1800\nM104 S0', 'M104 S220',
                                          'M83\nG1 E-10 F1800', 'M83\nG1 E10 F300'])

    def test_nothing_sent_in_a_pause_homes_or_moves_x_y_z(self):
        self.test_unload_heat_extrude_and_retract_in_a_pause()
        for script in self.scripts():
            self.assertNotIn('G28', script)
            self.assertIsNone(re.search(r'\b[XYZ]-?\d', script), script)

    def test_cool_stays_refused_in_a_pause(self):
        self.print_state('paused')
        self.s.fil_event('cool', '')
        settle()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), 'Print paused')
        self.assertEqual(self.body(), 'A print is paused. Resume or cancel it first.')

    def test_extrude_with_the_ams_feeding_stays_refused_in_a_pause(self):
        """ARCO_AMS_EXTRUDE refuses in any print, paused too"""
        self.print_state('paused')
        self.hot()
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'responsive': True, 'stage': 'motion'}
        self.s.fil_event('extrude', '')
        settle()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), 'Print paused')

    def test_load_answered_after_the_print_resumed_sends_nothing(self):
        self.print_state('paused')
        self.s.fil_event('load', '')
        settle()
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.print_state('printing')                       # resumed from elsewhere meanwhile
        self.event('filtemp:pick 1')
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), 'Printing')

    def test_extrude_answered_after_the_print_resumed_sends_nothing(self):
        self.print_state('paused')
        self.hot()
        self.s.fil_event('extrude', '')
        settle()
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.print_state('printing')
        self.event('filtemp:pick 2')
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), 'Printing')

    def test_unload_on_an_older_panel_rechecks_at_the_choice(self):
        """without the filtemp page the material is asked with drawn choices on the confirm page"""
        self.s.panel_fw = '0.6.5'
        self.print_state('paused')
        self.s.fil_event('unload', '')
        settle()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.print_state('printing')
        run(self.s.confirm_choices[1](0))
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), 'Printing')


# ------------------------------------------------------------------------------------------- U9 the paused wording
class PausedWording(Base):
    def test_the_refusals_say_paused_in_a_pause(self):
        self.print_state('paused')
        self.assertEqual(self.s.msg('busy_b'), 'A print is paused. Resume or cancel it first.')
        self.assertEqual(self.s.msg('busy_print_b'), 'A print is paused. Resume or cancel it first.')
        self.assertEqual(self.s.msg('busy_print_t'), 'Print paused')
        self.assertEqual(self.s.msg('f_busy_t'), 'Print paused')
        self.assertEqual(self.s.msg('busy_t'), 'Not possible right now')     # true either way

    def test_a_running_print_keeps_its_wording(self):
        self.print_state('printing')
        self.assertEqual(self.s.msg('busy_b'), 'The printer is printing.')
        self.assertEqual(self.s.msg('busy_print_t'), 'Printing')

    def test_the_calibrate_page_in_a_pause(self):
        self.print_state('paused')
        self.assertTrue(self.s.refuse_printing('calib'))
        self.assertEqual(self.title(), 'Print paused')
        self.assertEqual(self.body(), 'A print is paused. Resume or cancel it first.')
        self.assertEqual(self.s.confirm_back, 'calib')

    def test_the_mcu_flash_in_a_pause(self):
        self.print_state('paused')
        self.s.mcu_ask()
        self.assertEqual(self.body(), 'A print is paused. Resume or cancel it first.')

    def test_six_languages_the_font_holds_and_the_dialog_fits(self):
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        for key in ('busy_paused_b', 'pr_wait_pause_b', 'pr_wait_stop_b'):
            texts = ownpanel.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            for i, t in enumerate(texts):
                self.assertNotIn('%', t)
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i], t))
                self.assertLessEqual(lines(t, BODY_W), BODY_LINES, (key, LANGS[i]))
        for key in ('pr_paused_t', 'pr_wait_t'):
            texts = ownpanel.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            for i, t in enumerate(texts):
                font, _ = panel.fitter.font_for('confirm', 't_title', t)
                self.assertTrue(textfit.holds(font, t), (key, LANGS[i], t))
                self.assertLessEqual(textfit.width(font, t), TITLE_W, (key, LANGS[i]))


# ------------------------------------------------------------------------------- S6 pause / cancel in a colour change
class PauseDuringAColourChange(Base):
    def setUp(self):
        super().setUp()
        self.print_state('printing')
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.gate = asyncio.Event()
        self.waits = []
        orig = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method in ('printer.print.pause', 'printer.print.cancel'):
                self.s.mr.calls.append((method, params))
                self.waits.append(timeout)
                if timeout < 300:                          # Klipper answers after the change, minutes later
                    raise asyncio.TimeoutError()
                await self.gate.wait()
                return {}
            return await orig(method, params, timeout)
        self.s.mr.call = call
        self.s.print_response('arco_ams: change to channel 2')
        drain(self.panel)

    def test_pause_shows_the_notice_waits_and_goes_out_once(self):
        self.event('print:pause')
        self.assertEqual(self.title(), 'Colour change running')
        self.assertEqual(self.body(), self.flat('pr_wait_pause_b'))
        self.panel.page_detected(own_hmi.PAGES['printing'])        # the owner goes back and taps again
        self.event('print:pause')
        self.event('print:pause')
        self.assertEqual(self.calls('printer.print.pause'), ['printer.print.pause'])
        self.assertGreaterEqual(self.waits[0], 300)
        self.assertNotIn('Command refused', self.title())
        self.assertEqual(self.title(), 'Colour change running')     # the notice again, nothing sent
        self.s.print_response('+T:1,2')                            # the change is done, Klipper pauses
        self.s.merge({'print_stats': {'state': 'paused'}})
        settle()
        self.assertNotEqual(self.title(), self.s.msg('pr_paused_t'))   # our own pause: no pause dialog
        self.gate.set()
        settle()
        self.assertEqual(self.panel.current_page, 'printing')
        self.assertNotIn('Command refused', self.title())

    def test_cancel_shows_the_notice_and_goes_out_once(self):
        self.event('print:stop')
        self.event('confirm:yes')
        self.assertEqual(self.title(), 'Colour change running')
        self.assertEqual(self.body(), self.flat('pr_wait_stop_b'))
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.event('print:stop')                                    # no second question, no second cancel
        self.assertEqual(self.title(), 'Colour change running')
        self.event('confirm:yes')
        self.assertEqual(self.calls('printer.print.cancel'), ['printer.print.cancel'])
        self.assertGreaterEqual(self.waits[0], 300)
        self.gate.set()
        settle()
        self.assertNotIn('Command refused', self.title())

    def test_without_a_colour_change_no_notice(self):
        self.s.print_response('+T:1,2')
        self.gate.set()
        self.event('print:pause')
        self.assertEqual(self.calls('printer.print.pause'), ['printer.print.pause'])
        self.assertEqual(self.panel.current_page, 'printing')
        self.assertNotIn(('confirm', 't_title', 'txt'), self.panel.desired)

    def test_the_wait_is_long_enough(self):
        self.assertGreaterEqual(ownprint.PR_LONG_WAIT, 300)


class ResumeThatFeedsFirst(Base):
    """2026-12-08 on the printer: after an AMS pause RESUME fed the slot and purged for about 90 s; the display gave
    up after 30 s and said "Command refused" while the print went on"""

    def setUp(self):
        super().setUp()
        self.print_state('paused')
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.gate = asyncio.Event()
        self.waits = []
        orig = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.print.resume':
                self.s.mr.calls.append((method, params))
                self.waits.append(timeout)
                if timeout < 300:
                    raise asyncio.TimeoutError()
                await self.gate.wait()
                return {}
            return await orig(method, params, timeout)
        self.s.mr.call = call

    def test_resume_waits_and_says_nothing_wrong(self):
        self.event('print:pause')                                  # the button resumes a paused print
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        self.assertGreaterEqual(self.waits[0], 300)
        self.assertNotIn('Command refused', self.title() or '')
        self.s.print_response('arco_ams: change to channel 2')     # a colour change while it waits: no crash
        self.event('print:pause')                                  # a second tap sends nothing
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        self.gate.set()
        settle()
        self.assertNotIn('Command refused', self.title() or '')


# ------------------------------------------------------------------------------------- S7 a print needs Klipper up
class PrintNeedsKlipper(Base):
    def test_shutdown_error_disconnected_end_a_cached_print(self):
        for klippy in ('shutdown', 'error', 'disconnected', 'startup'):
            for state in ('printing', 'paused'):
                self.print_state(state)
                self.s.klippy = klippy
                self.assertFalse(self.s.printing, (klippy, state))
                self.assertFalse(self.s.print_paused, (klippy, state))
                self.assertFalse(self.s.printer_idle, (klippy, state))     # nothing else unlocked by it
                self.assertEqual(self.s.msg('busy_b'), 'The printer is printing.')

    def test_ready_and_a_lost_moonraker_keep_it(self):
        self.print_state('paused')
        for klippy in ('ready', 'offline', None):                  # Moonraker gone: Klipper may still print
            self.s.klippy = klippy
            self.assertTrue(self.s.printing, klippy)
            self.assertTrue(self.s.print_paused, klippy)

    def test_the_shutdown_notice_drops_nothing_but_counts_no_print(self):
        self.print_state('paused')
        self.s.on_notify('notify_klippy_shutdown', [])
        settle()
        self.assertFalse(self.s.printing)
        self.s.on_notify('notify_klippy_disconnected', [])
        self.assertNotIn('print_stats', self.s.state)

    def test_klipper_back_after_a_restart_has_no_paused_print(self):
        self.print_state('paused')
        self.s.state['idle_timeout'] = {'state': 'Printing'}
        self.s.klippy = 'offline'                                   # Moonraker missed the restart
        self.s.on_notify('notify_klippy_ready', [])
        self.assertFalse(self.s.printing)                           # before its first status arrives
        self.assertNotIn('idle_timeout', self.s.state)
        settle()

    def test_reconnect_to_a_starting_klipper_drops_the_old_print(self):
        self.print_state('printing')
        self.s.mr.klippy_state = 'startup'
        run(self.s.on_connect())
        settle()
        self.s.klippy = 'ready'                                     # ready before its first status
        self.assertFalse(self.s.printing)

    def test_reconnect_to_a_ready_klipper_keeps_the_print(self):
        """Moonraker came back and Klipper never stopped: the print still runs until its status says otherwise"""
        self.print_state('printing')
        self.s.klippy = 'offline'
        self.s.subscribe = lambda: asyncio.sleep(0)
        run(self.s.on_connect())
        self.assertTrue(self.s.printing)

    def test_the_display_flash_no_longer_waits_for_a_dead_print(self):
        self.print_state('printing')
        self.s.klippy = 'shutdown'
        self.assertTrue(run(asyncio.wait_for(self.s.fw_wait_no_print(), 2)))


if __name__ == '__main__':
    unittest.main()
