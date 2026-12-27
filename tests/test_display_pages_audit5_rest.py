# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The print, AMS and calibration pages after the remaining findings of audit 5 (2026-12-14):

* the manual colour change (M600) resumes through the button's flight: "Resuming" at once, a second tap is told
* a tap while a Pause / Resume call is still open, the state already moved, says "already on its way"
* the "already on its way" and the failure notices of Pause / Resume go by themselves once they are over
* an exception in the failure path of a print call does not leave Pause / Resume dead
* a resume past its time limit keeps "Resuming" while Klipper works; no connection: said after a few seconds
* the timeout sentence is neutral outside the print page, SAVE_CONFIG fits it instead of cutting at 120 characters
* the long "heats, feeds" line only when the resume heats or feeds
* the AMS page refuses a load while a resume is on its way
* Home keeps "No AMS" while Klipper is not ready
* the start chime preview never goes into a running print as G-code

py -3 -m pytest tests/test_display_pages_audit5_rest.py"""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownams, ownpanel, ownprint, textfit             # noqa: E402
from test_ownpanel import AMS_STATE, drain, run, settle                         # noqa: E402
from test_print_feedback import Base, en, flat                                  # noqa: E402

LANGS = ownpanel.LANGS
RESUME, PAUSE = 'printer.print.resume', 'printer.print.pause'


class Pages(Base):
    def busy_notice(self, title):
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.title(), title)
        self.assertEqual(self.body(), en('pr_busy_b'))


# ------------------------------------------------------------------------------- D2 the manual colour change
class ManualChange(Pages):
    def m600(self, stage):
        self.s.state['gcode_macro M600'] = {'filament_change': 1, 'stage': stage}

    def test_load_says_resuming_and_a_second_tap_is_told(self):
        self.m600(0)
        self.s.m600_view()
        self.assertEqual(self.title(), en('m6_t'))
        gate = self.hold(RESUME)
        self.s.handle('confirm:yes')                     # "Load"
        settle()
        self.assertEqual(self.panel.current_page, 'printing')
        self.assertEqual(self.label(), 'Resuming …')
        self.assertEqual(self.status(), en('pr_state_resuming'))     # it heats and loads: the long line
        self.tap()                                       # Resume on the print page while the load runs
        self.busy_notice('Resuming …')
        self.assertEqual(self.calls(RESUME), [RESUME])
        # the load step is done: paused again at the next step, the notice goes and the step's question comes
        self.m600(1)
        gate.set()
        settle()
        self.assertEqual(self.title(), en('m6_t'))
        self.assertEqual(self.body(), flat(en('m6_check_b')))
        # its Continue is a new resume, not a second tap (the hold after the load call does not block it)
        self.gate.clear()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.calls(RESUME), [RESUME, RESUME])


# ------------------------------------------------------------------------------- D3 / D4 the window and the notices
class Window(Pages):
    def test_a_tap_after_the_pause_arrived_but_before_the_call_returned(self):
        self.s.state['print_stats']['state'] = 'printing'
        gate = self.hold(PAUSE)
        self.tap()
        self.s.merge({'print_stats': {'state': 'paused'}})           # Klipper says paused, the macro still parks
        self.assertEqual(self.label(), 'Resume')
        self.tap()
        self.busy_notice('Pausing …')
        self.assertEqual(self.calls(RESUME), [])
        gate.set()
        settle()
        self.assertEqual(self.panel.current_page, 'printing')        # over: the notice went by itself

    def test_the_busy_notice_goes_when_the_resume_is_over(self):
        gate = self.hold(RESUME)
        self.tap()
        self.tap()
        self.busy_notice('Resuming …')
        self.s.merge({'print_stats': {'state': 'printing'}})         # running again, the call still open
        gate.set()
        settle()
        self.assertEqual(self.panel.current_page, 'printing')

    def test_the_failure_notice_goes_when_the_print_resumes_elsewhere(self):
        gate = self.hold(RESUME)
        self.error[RESUME] = RuntimeError('arco_ams: RESUME: slot 2 did not feed')
        self.tap()
        self.s.state['arco_ams'].update(fail_seq=4, fail_key='no_feed', fail_slot=2, fail_cmd='RESUME')
        gate.set()
        run(asyncio.sleep(0.3))
        self.assertEqual(self.title(), en('pr_resume_fail_t'))
        self.s.merge({'print_stats': {'state': 'printing'}})         # resumed from the web page
        self.assertEqual(self.panel.current_page, 'printing')

    def test_a_refusal_notice_stays_while_the_state_stays(self):
        self.error[RESUME] = RuntimeError('Klipper not ready')
        self.tap()
        self.assertEqual(self.title(), 'Command refused')
        self.s.merge({'extruder': {'temperature': 226.0}})
        self.assertEqual(self.panel.current_page, 'confirm')
        self.s.merge({'print_stats': {'state': 'printing'}})         # resumed elsewhere: over
        self.assertEqual(self.panel.current_page, 'printing')


# ------------------------------------------------------------------------------- D5 an exception in the failure path
class FailurePath(Pages):
    def test_pause_and_resume_stay_alive(self):
        self.error[RESUME] = RuntimeError('Klipper not ready')
        with mock.patch.object(type(self.s), 'call_error_text', side_effect=ValueError('broken')):
            self.tap()
        self.assertFalse(self.s.pr_toggle_busy())
        self.assertIsNone(self.s.pr_inflight())
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Resume')
        self.error.clear()
        self.tap()                                       # a new tap sends again
        self.assertEqual(len(self.calls(RESUME)), 2)


# ------------------------------------------------------------------------------- D6 long resumes, no connection
class LongResume(Pages):
    def test_past_its_time_limit_it_still_says_resuming_while_klipper_works(self):
        self.s.state['idle_timeout'] = {'state': 'Printing'}
        self.error[RESUME] = asyncio.TimeoutError()
        self.tap()
        self.assertEqual(self.title(), 'No answer')
        self.assertEqual(self.body(), flat(en('pr_timeout_b')))
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Resuming …')
        self.tap()                                       # no second RESUME behind the first
        self.busy_notice('Resuming …')
        self.assertEqual(len(self.calls(RESUME)), 1)
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.merge({'idle_timeout': {'state': 'Ready'}})           # Klipper idle, still paused: it is over
        self.assertEqual(self.label(), 'Resume')
        # a Pause past its time limit keeps no hold: in a print Klipper is always busy, and the button stayed dead
        self.s.state['print_stats']['state'] = 'printing'
        self.s.state['idle_timeout'] = {'state': 'Printing'}
        self.error[PAUSE] = asyncio.TimeoutError()
        self.tap()
        self.assertIsNone(self.s.pr_inflight())

    def test_no_connection_is_said_after_a_few_seconds_and_nothing_is_sent(self):
        self.s.mr.connected = asyncio.Event()
        with mock.patch.object(ownprint, 'PR_CONNECT_WAIT', 0.05):
            self.tap(wait=0.3)
        self.assertEqual(self.title(), 'No answer')
        self.assertEqual(self.body(), flat(en('call_lost_b')))
        self.assertEqual(self.calls(RESUME), [])
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Resume')


# ------------------------------------------------------------------------------- D7 the timeout sentence
class TimeoutSentence(Pages):
    def test_neutral_outside_the_print_page(self):
        self.assertNotIn('print page', en('call_timeout_b'))
        self.assertIn('print page', en('pr_timeout_b'))
        for i in range(len(LANGS)):
            self.assertNotEqual(ownprint.MSG['call_timeout_b'][i], ownprint.MSG['pr_timeout_b'][i])

    def test_save_config_fits_it_whole(self):
        self.s.state['print_stats'] = {'state': 'standby'}
        self.error['printer.gcode.script'] = asyncio.TimeoutError()
        for lang in ('de', 'fr', 'en'):
            self.s.settings.set('lang', lang)
            run(self.s.save_config('calib'))
            page = ('progress', 't_st') if self.s.panel_has('progress') else ('confirm', 't_body')
            shown = flat(self.text(*page))
            whole = flat(self.s.msg('sv_fail', self.s.msg('call_timeout_b')))
            self.assertTrue(shown == whole or (shown.endswith(textfit.ELLIPSIS)
                                               and whole.startswith(shown[:-1].rstrip())), (lang, shown))
            self.assertTrue(shown == whole, (lang, shown))       # it fits its three lines


# ------------------------------------------------------------------------------- D10 the long line only when it is long
class ResumeLine(Pages):
    def resume_line(self):
        self.s.pr_toggle_until = 0.0                     # the hold of the last one is over
        self.panel.page_detected(own_hmi.PAGES['printing'])
        gate = self.hold(RESUME)
        self.tap()
        line = self.status()
        gate.set()
        settle()
        return line

    def test_the_line_by_what_the_resume_does(self):
        self.assertEqual(self.resume_line(), en('pr_resuming'))                # a plain pause
        self.s.state['arco_ams'].update(filament_present=False, filament_watch={'mode': 1})
        self.assertEqual(self.resume_line(), en('pr_state_resuming'))          # the AMS feeds the head again
        self.s.state['arco_ams'].update(filament_present=True)
        self.s.state['extruder'] = {'temperature': 60.0, 'target': 0.0}
        self.assertEqual(self.resume_line(), en('pr_state_resuming'))          # the nozzle cooled down

    def test_french_and_spanish_say_a_few(self):
        self.assertIn('qq.', ownprint.MSG['pr_state_resuming'][LANGS.index('fr')])
        self.assertIn('unos', ownprint.MSG['pr_state_resuming'][LANGS.index('es')])


# ------------------------------------------------------------------------------- D11 the AMS page during a resume
class AmsDuringResume(Pages):
    def test_a_load_waits_for_the_resume(self):
        self.assertTrue(self.s.ams_ready(paused_ok=True))
        gate = self.hold(RESUME)
        self.tap()
        self.assertFalse(self.s.ams_ready(paused_ok=True))
        self.busy_notice('Resuming …')
        gate.set()
        settle()


# ------------------------------------------------------------------------------- D12 Home while Klipper is not ready
class HomeNotReady(Pages):
    def test_no_ams_stays(self):
        self.s.objects = ['extruder', 'arco_ams']
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=False, responsive=False, slots=[False] * 4)
        self.assertEqual(self.s.home_ams_look(), 'none')
        for state in ('startup', 'error', 'shutdown'):
            self.s.klippy = state
            self.assertEqual(self.s.home_ams_look(), 'none', state)
            self.panel.page_detected(own_hmi.PAGES['settings'])
            drain(self.panel)
            self.panel.page_detected(own_hmi.PAGES['home'])
            self.assertIn('vis t_noams,1', drain(self.panel))
        # an AMS seen before stays "not known": its stale slots are not shown
        self.s.klippy = 'ready'
        self.s.state['arco_ams'] = dict(AMS_STATE)
        self.assertEqual(self.s.home_ams_look(), 'slots')
        self.s.klippy = 'error'
        self.assertEqual(self.s.home_ams_look(), 'unknown')


# ------------------------------------------------------------------------------- the file's materials, every shape
class FileMaterials(Pages):
    SHAPES = (['PETG', '', 'PLA', 'PETG'],                       # a real list
              '["PETG","","PLA","PETG"]',                         # current slicer / Moonraker: a JSON array string
              'PETG;;PLA;PETG',                                   # older files: ';'-separated
              ' [ "PETG" , "" , "PLA" , "PETG" ] ')                # the JSON string with spaces

    def test_three_shapes_one_list(self):
        for shape in self.SHAPES:
            self.assertEqual(ownprint.meta_list(shape), ['PETG', '', 'PLA', 'PETG'], shape)
        self.assertEqual(ownprint.meta_list('["PETG", "PLA"'), ['PETG', 'PLA'])          # broken JSON
        self.assertEqual(ownprint.meta_list(None), [])
        self.assertEqual(ownprint.meta_list(''), [])
        self.assertEqual(ownprint.meta_list('["JAYO PETG HF @ARCO ID=3","PLA"]'), ['JAYO PETG HF @ARCO ID=3', 'PLA'])

    def test_the_job_page_names_each_slot(self):
        self.s.state['print_stats']['state'] = 'standby'
        for shape in self.SHAPES:
            meta = {'filament_colors': ['#FF0000', '#00FF00', '#0000FF', '#FFFFFF'], 'filament_type': shape}
            self.s.open_job('four.gcode', meta)
            self.assertEqual(self.s.job['types'], ['PETG', '', 'PLA', 'PETG'], shape)
            self.panel.page_detected(own_hmi.PAGES['job'])
            self.s.render_job()
            self.assertEqual(self.text('job', 'b_m1'), 'T1 PETG → slot 1', shape)
            self.assertEqual(self.text('job', 'b_m3'), 'T3 PLA → slot 3', shape)
            self.assertEqual(self.s.job_file_material(), 'PETG')


# ------------------------------------------------------------------------------- P5-5 the start chime preview
class ChimePreview(Pages):
    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_in_a_print_the_panel_plays_it(self):
        self.s.objects = ['extruder', 'pwm_cycle_time beeper']
        self.s.state['print_stats']['state'] = 'printing'
        drain(self.panel)
        run(self.s.startup_sample())
        self.assertEqual(self.scripts(), [])
        self.assertIn('beep 25', drain(self.panel))
        # without a print Klipper plays it on the mainboard buzzer, as before
        self.s.state['print_stats']['state'] = 'standby'
        self.s.state['idle_timeout'] = {'state': 'Ready'}
        run(self.s.startup_sample())
        self.assertEqual(len(self.scripts()), 1)


if __name__ == '__main__':
    unittest.main()
