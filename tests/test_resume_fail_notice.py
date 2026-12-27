# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""A RESUME that arco_ams tried and that failed (2026-12-14): the notice says "Resume failed" with the translated
sentence for the driver's failure key and that the print stays paused, not "Command refused" with the driver's English
line. Without a new failure record, and for Pause and Cancel, the old notice stays.

py -3 -m pytest tests/test_resume_fail_notice.py"""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownams, ownpanel, ownprint, textfit             # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, run, settle            # noqa: E402

LANGS = ownpanel.LANGS
BODY_W, BODY_LINES = ownprint.BODY_W, ownprint.BODY_LINES
DRIVER_CUT = ('arco_ams: RESUME: the change to slot 2 failed again (the toolhead still sees filament 5 s after the '
              'cut - check the cutter) - still paused. Put filament into slot 2 and resume, or change to another '
              'slot by hand (T<n>) first')
REFUSED = ('Befehl abgelehnt', 'Command refused')


def fail_status(seq, key, slot=0, code='', cmd='RESUME'):
    return {'fail_seq': seq, 'fail_key': key, 'fail_slot': slot, 'fail_code': code, 'fail_cmd': cmd}


def wrapped_lines(text):
    return textfit.wrap(text, BODY_W, textfit.DEFAULT_FONT).split('\r')


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.klippy = 'ready'
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = dict(AMS_STATE, **fail_status(3, 'no_feed', 2, cmd='T1'))  # the pause's own
        self.s.state['extruder'] = {'temperature': 225.0, 'target': 230.0}
        self.s.state['print_stats'] = {'state': 'paused'}
        self.s.pr_fail_seen = 3
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.error = {}                      # method -> the error its call raises
        self.query = None                    # what printer.objects.query answers for arco_ams (None: nothing)
        self.now = None                      # the status Klipper holds when the call raises (merged at once)
        self.later = None                    # a status update that comes after the call's error
        fake = self.s.mr

        async def call(method, params=None, timeout=10):
            fake.calls.append((method, params))
            if method in self.error:
                if self.now:
                    self.s.merge({'arco_ams': self.now})
                if self.later:
                    asyncio.get_event_loop().call_later(0.2, self.s.merge, {'arco_ams': self.later})
                raise RuntimeError(self.error[method])
            if method == 'printer.objects.query' and self.query is not None:
                return {'status': {'arco_ams': dict(self.query)}}
            return {}
        fake.call = call

    def text(self, obj):
        return self.panel.desired.get(('confirm', obj, 'txt'), '').strip('"').replace('\\r', '\r')

    def flat(self, text):
        return ' '.join(text.replace('\r', ' ').split())

    def title(self):
        return self.text('t_title')

    def body(self):
        return self.flat(self.text('t_body'))

    def lang(self, name):
        self.s.settings.set('lang', name)

    def resume(self, wait=0.05):
        self.s.handle('print:pause')                 # the button resumes a paused print
        run(asyncio.sleep(wait))


class ResumeFailNotice(Base):
    def test_a_new_failure_shows_its_sentence_in_english(self):
        self.error['printer.print.resume'] = DRIVER_CUT
        self.query = dict(AMS_STATE, **fail_status(4, 'cut', 2))
        self.resume()
        self.assertEqual(self.title(), 'Resume failed')
        self.assertEqual(self.body(), self.flat('Slot 2: ' + ownams.MSG['af_cut'][1] + ' The print stays paused. '
                                                'Another slot can be loaded on the AMS page.'))     # 2026-12-14
        self.assertNotIn('failed again', self.body())
        self.assertEqual(self.s.confirm_back, 'printing')
        self.assertEqual(self.s.pr_fail_seen, 4)          # shown: no pause dialog says it again

    def test_a_new_failure_shows_its_sentence_in_german(self):
        self.lang('de')
        self.error['printer.print.resume'] = DRIVER_CUT
        self.now = fail_status(4, 'cut', 2)               # the update came before the error
        self.resume()
        self.assertEqual(self.title(), 'Fortsetzen fehlgeschlagen')
        self.assertEqual(self.body(), self.flat('Slot 2: ' + ownams.MSG['af_cut'][0] + ' '
                                                + ownprint.MSG['pr_resume_fail_way'][0]))           # 2026-12-14

    def test_the_status_update_after_the_error_is_waited_for(self):
        self.error['printer.print.resume'] = DRIVER_CUT
        self.later = fail_status(4, 'cut', 2)             # Klipper's answer had no fail_seq; the update follows
        self.resume(wait=0.6)
        self.assertEqual(self.title(), 'Resume failed')
        self.assertIn(self.flat(ownams.MSG['af_cut'][1]), self.body())

    def test_the_wait_is_bounded(self):
        self.assertLessEqual(ownams.FAIL_WAIT, 2.0)

    def test_without_a_new_failure_the_old_notice_stays(self):
        self.error['printer.print.resume'] = 'Klipper not ready'
        self.query = dict(AMS_STATE, **fail_status(3, 'no_feed', 2, cmd='T1'))
        self.resume()
        self.assertEqual(self.title(), 'Command refused')
        self.assertEqual(self.body(), self.flat(ownams.refusal_text(RuntimeError('Klipper not ready'))))

    def test_an_error_not_from_the_driver_does_not_wait(self):
        self.error['printer.print.resume'] = 'Klipper not ready'
        self.later = fail_status(4, 'cut', 2)             # comes later than the (unwaited) answer
        self.resume()
        self.assertEqual(self.title(), 'Command refused')

    def test_a_key_without_a_sentence_keeps_the_old_notice(self):
        for key in ('gcode', 'other', 'something_new'):
            self.error['printer.print.resume'] = DRIVER_CUT
            seq = self.s.fail_seq_now() + 1
            self.query = dict(AMS_STATE, **fail_status(seq, key, 2))
            self.panel.page_detected(own_hmi.PAGES['printing'])
            self.resume()
            self.assertEqual(self.title(), 'Command refused', key)
            self.assertEqual(self.body(), self.flat(ownams.refusal_text(RuntimeError(DRIVER_CUT))), key)
            self.s.pr_toggle_until = 0.0

    def test_an_ams_pause_names_its_code(self):
        self.error['printer.print.resume'] = ('arco_ams: RESUME: the AMS reported +PAUSE:7 while slot 2 was fed '
                                              'again - still paused')
        self.query = dict(AMS_STATE, **fail_status(4, 'ams_pause', 2, code='7'))
        self.resume()
        self.assertEqual(self.title(), 'Resume failed')
        self.assertIn(self.flat(ownams.MSG['af_pause7'][1]), self.body())

    def test_without_the_ams_the_old_notice_stays(self):
        self.s.ams_obj = None
        self.error['printer.print.resume'] = DRIVER_CUT
        self.resume()
        self.assertEqual(self.title(), 'Command refused')


class PauseAndCancelUnchanged(Base):
    def test_a_failed_pause_keeps_the_old_notice(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        self.error['printer.print.pause'] = DRIVER_CUT
        self.query = dict(AMS_STATE, **fail_status(4, 'cut', 2))
        self.resume()                                     # the button pauses a running print
        self.assertEqual(self.title(), 'Command refused')
        self.assertEqual(self.body(), self.flat(ownams.refusal_text(RuntimeError(DRIVER_CUT))))

    def test_a_failed_cancel_keeps_the_old_notice(self):
        self.error['printer.print.cancel'] = DRIVER_CUT
        self.query = dict(AMS_STATE, **fail_status(4, 'cut', 2))
        self.s.handle('print:stop')
        settle()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.title(), 'Command refused')
        self.assertEqual(self.body(), self.flat(ownams.refusal_text(RuntimeError(DRIVER_CUT))))


class Texts(unittest.TestCase):
    def test_six_languages_in_the_font(self):
        for key in ('pr_resume_fail_t', 'pr_resume_fail_b'):
            self.assertEqual(len(ownprint.MSG[key]), len(LANGS), key)
            for i, t in enumerate(ownprint.MSG[key]):
                self.assertTrue(t.strip(), (key, LANGS[i]))
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i]))
        self.assertEqual(ownprint.MSG['pr_resume_fail_t'][:2], ('Fortsetzen fehlgeschlagen', 'Resume failed'))

    def test_the_title_fits(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        _, panel, _, _ = make_screen(tempfile.mkdtemp())
        for i, t in enumerate(ownprint.MSG['pr_resume_fail_t']):
            font, _ = panel.fitter.font_for('confirm', 't_title', t)
            self.assertTrue(textfit.holds(font, t), LANGS[i])
            self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2, LANGS[i])

    def test_every_sentence_with_the_added_line_fits_or_drops_it(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, _, _, _ = make_screen(tempfile.mkdtemp())
        s.ams_obj = 'arco_ams'
        fails = [fail_status(4, k) for k in ownams.FAIL_KEYS if k != 'ams_pause']
        fails += [fail_status(4, 'ams_pause', code=c) for c in ('7', '8', 'e', 'x9')]
        dropped = []
        for lang in LANGS:
            s.settings.set('lang', lang)
            for f in fails:
                # a failure of one slot names the way out instead (2026-12-14)
                stays = s.msg('pr_resume_fail_way' if f['fail_key'] in ownprint.WAY_OUT_KEYS else 'pr_resume_fail_b')
                for slot in (0, 4):
                    f = dict(f, fail_slot=slot)
                    s.state['arco_ams'] = dict(AMS_STATE, **f)
                    body = run(s.resume_fail_body(3, RuntimeError(DRIVER_CUT)))
                    sentence = s.fail_sentence(s.fail_new(3))
                    lines = body.split('\r')
                    self.assertLessEqual(len(lines), BODY_LINES, (lang, f))
                    for line in lines:
                        self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, line), BODY_W, (lang, f))
                    self.assertNotIn(textfit.ELLIPSIS, body, (lang, f))           # the advice is never cut
                    self.assertEqual(self_flat(body).startswith(self_flat(sentence)), True, (lang, f))
                    if not self_flat(body).endswith(self_flat(stays)):
                        dropped.append((lang, f['fail_key'], slot))
                        self.assertGreater(len(wrapped_lines(sentence + '\r' + stays)), BODY_LINES)
        self.assertEqual(dropped, [])                     # today every combination has room for the line


def self_flat(text):
    """without breaks and spaces: Chinese wraps inside a run of characters, where no space was"""
    return ''.join(text.split())


if __name__ == '__main__':
    unittest.main()
