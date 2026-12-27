# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""What the print pages say while a call is out and after it failed (2026-12-14):

* a call that runs into its time limit, or loses the connection, gets a sentence (the body was empty: str() of a
  timeout is ''), and a Pause / Resume / Cancel timeout says "No answer" instead of "Command refused"
* Pause / Resume answer the tap at once: "Resuming …" / "Pausing …" on the button and a status line until the state
  moved or the call failed; a second tap says "already on its way"
* a failed resume of one slot names the way out (another slot on the AMS page)
* the job page offers slots only with a connected AMS
* the printer's message in a dialog is fitted, not cut at 80 characters

py -3 -m pytest tests/test_print_feedback.py"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownams, ownpanel, ownprint, textfit             # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, run, settle            # noqa: E402

LANGS = ownpanel.LANGS
EN = LANGS.index('en')
BODY_W, BODY_LINES = ownprint.BODY_W, ownprint.BODY_LINES
NEW_KEYS = ('pr_resume_fail_way', 'pr_noanswer_t', 'pr_resuming', 'pr_pausing', 'pr_state_resuming',
            'pr_state_pausing', 'pr_busy_b', 'call_timeout_b', 'call_lost_b', 'call_nomsg_b')
LONG_MESSAGE = ('MCU shutdown: Timer too close while the extruder heater was being updated, check the wiring of the '
                'heater cartridge and the thermistor of the toolhead and restart the firmware afterwards before '
                'starting another print, otherwise the same error comes back during the first layer of the job')


def flat(text):
    return ' '.join(text.replace('\r', ' ').split())


def en(key):
    return ownprint.MSG[key][EN]


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.klippy = 'ready'
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = dict(AMS_STATE, fail_seq=3, fail_key='no_feed', fail_slot=2, fail_code='',
                                        fail_cmd='T1')
        self.s.state['extruder'] = {'temperature': 225.0, 'target': 230.0}
        self.s.state['print_stats'] = {'state': 'paused', 'filename': 'boat.gcode'}
        self.s.state['display_status'] = {'progress': 0.3}         # past the start: "Printing", not "Heating"
        self.s.pr_fail_seen = 3
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.error = {}                      # method -> the exception its call raises
        self.gate = {}                       # method -> an event the call waits for before it answers
        fake = self.s.mr

        async def call(method, params=None, timeout=10):
            fake.calls.append((method, params))
            if method in self.gate:
                await self.gate[method].wait()
            if method in self.error:
                raise self.error[method]
            return {}
        fake.call = call

    def calls(self, method):
        return [m for m, _ in self.s.mr.calls if m == method]

    def text(self, page, obj):
        return self.panel.desired.get((page, obj, 'txt'), '').strip('"').replace('\\r', '\r')

    def title(self):
        return self.text('confirm', 't_title')

    def body(self):
        return flat(self.text('confirm', 't_body'))

    def label(self):
        return self.text('printing', 'b_pause').strip(' \r')

    def status(self):
        return self.text('printing', 't_state')

    def tap(self, event='print:pause', wait=0.05):
        self.s.handle(event)
        run(asyncio.sleep(wait))

    def hold(self, method):
        self.gate[method] = asyncio.Event()
        return self.gate[method]


# ------------------------------------------------------------------------------- 1 a call without an answer
class CallErrors(Base):
    def test_a_resume_timeout_says_no_answer(self):
        for err in (asyncio.TimeoutError(), TimeoutError()):
            self.error['printer.print.resume'] = err
            self.s.pr_toggle_until = 0.0
            self.tap()
            self.assertEqual(self.title(), 'No answer', err)
            self.assertEqual(self.body(), flat(en('pr_timeout_b')))
            self.panel.page_detected(own_hmi.PAGES['printing'])

    def test_a_pause_timeout_says_no_answer(self):
        self.s.state['print_stats']['state'] = 'printing'
        self.error['printer.print.pause'] = asyncio.TimeoutError()
        self.tap()
        self.assertEqual(self.title(), 'No answer')
        self.assertEqual(self.body(), flat(en('pr_timeout_b')))

    def test_a_cancel_timeout_says_no_answer(self):
        self.error['printer.print.cancel'] = asyncio.TimeoutError()
        self.s.handle('print:stop')
        settle()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.title(), 'No answer')
        self.assertEqual(self.body(), flat(en('pr_timeout_b')))

    def test_a_lost_connection_has_its_sentence(self):
        self.error['printer.print.resume'] = ConnectionError('moonraker disconnected')
        self.tap()
        self.assertEqual(self.title(), 'No answer')              # unsure, not refused (audit 5, 2026-12-14)
        self.assertEqual(self.body(), flat(en('call_lost_b')))

    def test_an_ordinary_error_keeps_its_text(self):
        self.error['printer.print.resume'] = RuntimeError('Klipper not ready')
        self.tap()
        self.assertEqual(self.title(), 'Command refused')
        self.assertEqual(self.body(), flat(ownams.refusal_text(RuntimeError('Klipper not ready'))))

    def test_an_error_without_a_message_says_so(self):
        for err in (RuntimeError(''), RuntimeError('   '), KeyError()):
            self.error['printer.print.resume'] = err
            self.s.pr_toggle_until = 0.0
            self.tap()
            self.assertEqual(self.title(), 'Command refused')
            self.assertEqual(self.body(), flat(en('call_nomsg_b') + ' ' + type(err).__name__))
            self.panel.page_detected(own_hmi.PAGES['printing'])

    def test_never_an_empty_body(self):
        for err in (asyncio.TimeoutError(), TimeoutError(), ConnectionError(), RuntimeError(''), OSError(), ValueError()):
            self.assertTrue(self.s.call_error_text(err).strip(), err)

    def test_the_helper_in_german_and_its_fit(self):
        self.s.settings.set('lang', 'de')
        self.assertEqual(self.s.call_error_text(asyncio.TimeoutError()),
                         textfit.wrap(ownprint.MSG['call_timeout_b'][0], BODY_W, textfit.DEFAULT_FONT))
        long = RuntimeError('x ' * 400)
        self.assertEqual(self.s.call_error_text(long), ownams.refusal_text(long))
        self.assertTrue(ownams.timed_out(asyncio.TimeoutError()) and ownams.timed_out(TimeoutError()))
        self.assertFalse(ownams.timed_out(ConnectionError()))

    def test_it_lives_on_the_ams_mixin(self):
        self.assertTrue(issubclass(ownams.AmsMixin, ownams.CallErrorMixin))
        self.assertTrue(issubclass(ownpanel.OwnScreen, ownams.CallErrorMixin))

    def test_a_job_start_timeout(self):
        self.s.state['print_stats']['state'] = 'standby'
        self.s.open_job('two.gcode', {'filament_colors': ['#FF0000']})
        self.error['printer.print.start'] = asyncio.TimeoutError()
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.body(), flat(en('call_timeout_b')))


# ------------------------------------------------------------------------------- 2 the tap is answered at once
class InFlight(Base):
    def test_resume_from_the_print_page(self):
        gate = self.hold('printer.print.resume')
        self.tap()
        self.assertEqual(self.label(), 'Resuming …')
        self.assertEqual(self.status(), en('pr_resuming'))         # no feed due: the short line (2026-12-14)
        self.s.merge({'extruder': {'temperature': 228.0}})          # a status update renders the page
        self.assertEqual(self.label(), 'Resuming …')
        self.assertEqual(self.status(), en('pr_resuming'))
        self.tap()                                                   # the second tap: a notice, nothing sent
        self.assertEqual(self.title(), 'Resuming …')
        self.assertEqual(self.body(), en('pr_busy_b'))
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        self.s.merge({'print_stats': {'state': 'printing'}})         # Klipper resumed
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Pause')
        self.assertEqual(self.status(), 'Printing')
        gate.set()
        settle()
        self.assertEqual(self.label(), 'Pause')

    def test_pause_from_the_print_page(self):
        self.s.state['print_stats']['state'] = 'printing'
        gate = self.hold('printer.print.pause')
        self.tap()
        self.assertEqual(self.label(), 'Pausing …')
        self.assertEqual(self.status(), en('pr_state_pausing'))
        self.s.merge({'extruder': {'temperature': 228.0}})
        self.assertEqual(self.label(), 'Pausing …')
        self.tap()
        self.assertEqual(self.title(), 'Pausing …')
        self.assertEqual(self.body(), en('pr_busy_b'))
        self.assertEqual(self.calls('printer.print.pause'), ['printer.print.pause'])
        gate.set()
        settle()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.merge({'print_stats': {'state': 'paused'}})           # our own pause: no dialog
        self.assertEqual(self.panel.current_page, 'printing')
        self.assertEqual(self.label(), 'Resume')
        self.assertEqual(self.status(), 'Paused')

    def test_a_failed_call_brings_the_state_back(self):
        for state, method, label, shown in (('paused', 'printer.print.resume', 'Resume', 'Paused'),
                                            ('printing', 'printer.print.pause', 'Pause', 'Printing')):
            self.s.state['print_stats']['state'] = state
            self.panel.page_detected(own_hmi.PAGES['printing'])
            gate = self.hold(method)
            self.error[method] = RuntimeError('Klipper not ready')
            self.tap()
            self.assertNotEqual(self.label(), label)
            gate.set()
            settle()
            self.assertEqual(self.title(), 'Command refused')
            self.panel.page_detected(own_hmi.PAGES['printing'])
            self.s.handle('print:open')
            self.assertEqual(self.label(), label, method)
            self.assertEqual(self.status(), shown, method)
            self.assertIsNone(self.s.pr_inflight())
            self.tap()                                               # free again: a new call goes out
            self.assertEqual(len(self.calls(method)), 2)
            self.gate.clear()
            self.error.clear()
            settle()

    def test_taken_but_the_state_never_moved(self):
        self.tap()                                                   # answered at once, still paused
        self.assertEqual(self.label(), 'Resuming …')
        self.s.pr_toggle_until = time.monotonic() - 1                # TOGGLE_HOLD is over
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Resume')
        self.assertEqual(self.status(), 'Paused')

    def test_resume_from_the_pause_dialog(self):
        self.s.state['print_stats']['state'] = 'printing'
        self.s.merge({'print_stats': {'state': 'paused'}})           # not ours: the dialog
        self.assertEqual(self.title(), 'Print paused')
        gate = self.hold('printer.print.resume')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.panel.current_page, 'printing')
        self.assertEqual(self.label(), 'Resuming …')
        self.assertEqual(self.status(), en('pr_resuming'))
        self.s.merge({'extruder': {'temperature': 228.0}})
        self.assertEqual(self.label(), 'Resuming …')
        self.tap()                                                   # the button on the print page
        self.assertEqual(self.title(), 'Resuming …')
        self.assertEqual(self.body(), en('pr_busy_b'))
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        gate.set()
        settle()

    def test_a_second_resume_from_the_dialog_sends_nothing(self):
        gate = self.hold('printer.print.resume')
        self.tap()                                                   # Resume on the print page
        self.s.pause_dialog()                                        # the dialog opened all the same
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.title(), 'Resuming …')
        self.assertEqual(self.body(), en('pr_busy_b'))
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        gate.set()
        settle()

    def test_a_pause_timeout_ends_the_flight(self):
        self.s.state['print_stats']['state'] = 'printing'
        self.error['printer.print.pause'] = asyncio.TimeoutError()
        self.tap()
        self.assertEqual(self.title(), 'No answer')
        self.assertIsNone(self.s.pr_inflight())

    def test_cancel_keeps_its_question(self):
        gate = self.hold('printer.print.resume')
        self.tap()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:stop')
        self.assertEqual(self.title(), 'Cancel the print?')
        gate.set()
        settle()


# ------------------------------------------------------------------------------- 3 the way out after a failed resume
class WayOut(Base):
    def body_for(self, key, slot=2, lang='en'):
        self.s.settings.set('lang', lang)
        self.s.state['arco_ams'] = dict(AMS_STATE, fail_seq=4, fail_key=key, fail_slot=slot, fail_code='',
                                        fail_cmd='RESUME')
        return run(self.s.resume_fail_body(3, RuntimeError('arco_ams: RESUME: failed')))

    def test_one_slot_failed_names_the_ams_page(self):
        for key in ('cut', 'no_feed', 'slot_empty'):
            for lang in LANGS:
                body = self.body_for(key, lang=lang)
                way = ownprint.MSG['pr_resume_fail_way'][LANGS.index(lang)]
                self.assertTrue(''.join(body.split()).endswith(''.join(way.split())), (key, lang, body))

    def test_other_failures_keep_the_short_line(self):
        for key in ('cold', 'not_homed', 'no_answer', 'port'):
            body = self.body_for(key)
            self.assertTrue(flat(body).endswith(en('pr_resume_fail_b')), (key, body))
            self.assertNotIn('AMS page', body)

    def test_too_long_falls_back_to_the_short_line_then_the_sentence(self):
        sentence = self.s.fail_sentence({'key': 'cut', 'slot': 2})
        n = len(textfit.wrap(sentence, BODY_W, textfit.DEFAULT_FONT).split('\r'))
        with mock.patch.object(ownprint, 'BODY_LINES', n + 1):
            body = self.body_for('cut')
            self.assertEqual(flat(body), flat(sentence + ' ' + en('pr_resume_fail_b')))
        with mock.patch.object(ownprint, 'BODY_LINES', n):
            self.assertEqual(flat(self.body_for('cut')), flat(sentence))

    def test_the_ams_page_is_reachable_in_a_pause(self):
        """the way the line points to: Home -> AMS tile, where loading a slot is allowed while paused"""
        self.assertTrue(self.s.ams_connected())
        self.assertTrue(self.s.ams_ready(paused_ok=True))


# ------------------------------------------------------------------------------- 4 the job page needs a connected AMS
class JobPage(Base):
    def open(self, obj, connected):
        self.s.state['print_stats']['state'] = 'standby'
        self.s.ams_obj = 'arco_ams' if obj else None
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=connected)
        meta = {'filament_colors': ['#FF0000', '#00FF00'], 'filament_type': 'PLA;PETG'}
        self.s.open_job('two.gcode', meta)
        self.panel.page_detected(own_hmi.PAGES['job'])
        self.s.handle('job:open')
        settle()
        cmds = drain(self.panel)
        notes = [c for c in self.s.job_drawing() if c.startswith('xstr ')]
        self.s.handle('job:start')
        settle()
        scripts = [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']
        return cmds, notes, scripts

    def test_object_present_but_not_connected(self):
        cmds, notes, scripts = self.open(True, False)
        self.assertFalse(self.s.job_multi())
        self.assertIn('vis b_m1,0', cmds)
        self.assertIn('vis b_m2,0', cmds)
        self.assertTrue(any('No AMS: prints with the loaded filament' in c for c in notes), notes)
        self.assertEqual(scripts, ['ARCO_AMS_MAP RESET=1'])         # clears an old map, talks to no AMS
        self.assertEqual(len(self.calls('printer.print.start')), 1)

    def test_connected(self):
        cmds, notes, scripts = self.open(True, True)
        self.assertTrue(self.s.job_multi())
        self.assertIn('b_m1.txt="T1 PLA → slot 1"', cmds)
        self.assertEqual(notes, [])
        self.assertEqual(scripts, ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])

    def test_without_the_object(self):
        cmds, notes, scripts = self.open(False, False)
        self.assertIn('vis b_m1,0', cmds)
        self.assertTrue(any('No AMS: prints with the loaded filament' in c for c in notes), notes)
        self.assertEqual(scripts, [])


# ------------------------------------------------------------------------------- 5 the printer's message, fitted
class Message(Base):
    def check(self, body, message):
        lines = body.split('\r')
        self.assertLessEqual(len(lines), BODY_LINES)
        for line in lines:
            self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, line), BODY_W)
        self.assertTrue(flat(body).endswith(textfit.ELLIPSIS), body)
        cut = flat(body)[:-1].split()[-1]
        self.assertIn(' %s ' % cut, ' %s ' % message)               # whole words up to the ellipsis

    def test_a_long_error_at_the_end_of_a_print(self):
        self.s.state['print_stats'] = {'state': 'printing', 'filename': 'boat.gcode'}
        self.s.merge({'print_stats': {'state': 'error', 'message': LONG_MESSAGE, 'print_duration': 60}})
        self.assertEqual(self.title(), 'Print ended with an error')
        self.check(self.text('confirm', 't_body'), LONG_MESSAGE)

    def test_a_short_error_stays_whole(self):
        self.s.state['print_stats'] = {'state': 'printing', 'filename': 'boat.gcode'}
        self.s.merge({'print_stats': {'state': 'error', 'message': 'Heater extruder not heating at expected rate',
                                      'print_duration': 60}})
        self.assertTrue(self.body().endswith('Heater extruder not heating at expected rate'), self.body())
        self.assertNotIn(textfit.ELLIPSIS, self.body())

    def test_chinese_is_cut_after_any_character(self):
        body = ownprint.fit_body('喷嘴温度太低' * 60)
        self.assertEqual(len(body.split('\r')), BODY_LINES)
        self.assertTrue(body.endswith(textfit.ELLIPSIS))
        self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, body.split('\r')[-1]), BODY_W)

    def test_a_long_message_in_the_pause_dialog(self):
        self.s.state['print_stats'] = {'state': 'printing', 'filename': 'boat.gcode'}
        self.s.merge({'print_stats': {'state': 'paused', 'message': LONG_MESSAGE}})
        self.assertEqual(self.title(), 'Print paused')
        body = self.text('confirm', 't_body')
        self.assertTrue(flat(body).startswith(en('pr_paused_b')))
        self.check(body, LONG_MESSAGE)


# ------------------------------------------------------------------------------- the new texts in their places
class Texts(unittest.TestCase):
    def setUp(self):
        self.fit = textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS, ownpanel.AUTO_FONTS)

    def fits(self, page, obj, text, lines=1):
        font, _ = self.fit.font_for(page, obj, text)
        self.assertTrue(textfit.holds(font, text), (page, obj, text))
        wrapped = textfit.wrap(text, own_hmi.SIZES[page][obj][0] - 2, font).split('\r')
        self.assertLessEqual(len(wrapped), lines, (page, obj, text))

    def test_six_languages_in_the_font(self):
        for key in NEW_KEYS:
            self.assertEqual(len(ownprint.MSG[key]), len(LANGS), key)
            for i, t in enumerate(ownprint.MSG[key]):
                self.assertTrue(t.strip(), (key, LANGS[i]))
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))
                self.assertIs(ownpanel.MSG[key], ownprint.MSG[key])

    def test_each_text_fits_its_place(self):
        for i in range(len(LANGS)):
            for key in ('pr_noanswer_t', 'pr_resuming', 'pr_pausing'):           # titles of notices
                self.fits('confirm', 't_title', ownprint.MSG[key][i])
            for key in ('pr_resuming', 'pr_pausing'):                            # the button label
                self.fits('printing', 'b_pause', ownprint.MSG[key][i])
            for key in ('pr_state_resuming', 'pr_state_pausing'):                # the one-line status
                self.fits('printing', 't_state', ownprint.MSG[key][i])
            for key in ('pr_busy_b', 'call_timeout_b', 'pr_timeout_b', 'call_lost_b', 'pr_resume_fail_way'):
                self.fits('confirm', 't_body', ownprint.MSG[key][i], BODY_LINES)
            nomsg = ownprint.MSG['call_nomsg_b'][i] + '\rConnectionResetError'
            self.fits('confirm', 't_body', nomsg, BODY_LINES)


if __name__ == '__main__':
    unittest.main()
