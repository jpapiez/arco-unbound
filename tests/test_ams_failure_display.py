"""Why the filament changer failed, on the display (2026-11-27): arco_ams reports its last failure (fail_seq, fail_key,
fail_slot, fail_code, fail_cmd) and the display says it in a translated sentence with what to do -- in the pause
dialog of a print, and as the result of a load / unload on the AMS page and of the fed extrusion on the filament
page. Also here: the plain words of the calibration save, the refusals in a pause, the USB stick from the mount
table, the cached text fitting and the slower screensaver animation.

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

py -3 -m pytest tests/test_ams_failure_display.py"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import fontmetrics, own_hmi, ownams, ownpages, ownpanel, ownprint, ownsaver, textfit   # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, lines                                         # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, run, settle                                   # noqa: E402

LANGS = ownpanel.LANGS
FR = LANGS.index('fr')
SENTENCES = [k for k in ownams.MSG if k != 'af_slot']
DRIVER_CUT = ('arco_ams: P1: the toolhead still sees filament 30 s after the cut - check the cutter')


def fail_status(seq, key, slot=0, code='', cmd='P1'):
    return {'fail_seq': seq, 'fail_key': key, 'fail_slot': slot, 'fail_code': code, 'fail_cmd': cmd}


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.klippy = 'ready'
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = dict(AMS_STATE, **fail_status(3, 'cut', 2))     # an old failure: seen before
        self.s.state['extruder'] = {'temperature': 225.0, 'target': 230.0}
        self.s.state['print_stats'] = {'state': 'standby'}
        self.query = None                    # what printer.objects.query answers for arco_ams (None: nothing)
        self.error = None                    # the error of printer.gcode.script
        self.later = None                    # a status update merged while the call is on its way back
        fake = self.s.mr

        async def call(method, params=None, timeout=10):
            fake.calls.append((method, params))
            if method == 'printer.gcode.script' and self.error:
                if self.later:
                    asyncio.get_event_loop().call_later(0.2, self.s.merge, {'arco_ams': self.later})
                raise RuntimeError(self.error)
            if method == 'printer.objects.query' and self.query is not None:
                return {'status': {'arco_ams': dict(self.query)}}
            if method == 'server.files.metadata':
                return {}
            return {}
        fake.call = call

    def text(self, page, obj):
        return self.panel.desired.get((page, obj, 'txt'), '').strip('"').replace('\\r', '\r')

    def flat(self, page, obj):
        return ' '.join(self.text(page, obj).replace('\r', ' ').split())

    def load(self, slot=1):
        run(self.s.ams_run('P1 T%d S230' % slot, self.s.msg('a_loading', slot), prog=('load', slot, 230)))


# ------------------------------------------------------------------------------------------------------ the texts
class FailureTexts(unittest.TestCase):
    def test_every_key_of_the_driver_has_a_sentence_or_the_fallback(self):
        for key in ('no_answer', 'port', 'no_feed', 'cut', 'unknown_slot', 'no_filament', 'cold', 'slot_empty',
                    'not_homed'):
            self.assertIn('af_' + key, ownams.MSG, key)
        for key in ('af_pause7', 'af_pause8', 'af_pause'):
            self.assertIn(key, ownams.MSG)
        self.assertNotIn('af_gcode', ownams.MSG)
        self.assertNotIn('af_other', ownams.MSG)
        self.assertEqual(set(ownams.MSG) - set(ownpanel.MSG), set())       # all of them reach msg()

    def test_six_languages_the_font_holds_and_the_places_fit(self):
        for key in list(ownams.MSG):
            texts = ownams.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            for i, t in enumerate(texts):
                if key == 'af_pause':
                    self.assertEqual(t.count('%s'), 1, (key, LANGS[i]))
                    t = t % 'f9'
                elif key == 'af_slot':
                    continue
                else:
                    self.assertNotIn('%', t, (key, LANGS[i]))
                full = ownams.MSG['af_slot'][i] % (16, t)
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, full), (key, LANGS[i], full))
                # the progress page's status line (three lines) and the confirm page's body
                self.assertLessEqual(len(textfit.wrap(full, ownams.PROG_W, 4).split('\r')), ownams.PROG_LINES,
                                     (key, LANGS[i]))
                self.assertLessEqual(lines(full, BODY_W), BODY_LINES, (key, LANGS[i]))
                one = ownams.one_line(full)
                self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, one), ownams.JOB_W, (key, LANGS[i]))
                self.assertNotIn('\r', one)

    def test_french_puts_a_space_before_the_colon(self):
        for key in list(ownams.MSG):
            t = ownams.MSG[key][FR]
            self.assertNotRegex(t, r'\S:', key)

    def test_the_sentences_say_what_to_do(self):
        en = LANGS.index('en')
        for key in SENTENCES:
            self.assertRegex(ownams.MSG[key][en], r'\. (Check|Load|Heat|Put|Home|Let|Unload)\b', key)

    def test_the_driver_message_loses_its_prefix_only(self):
        self.assertEqual(ownams.fail_message(DRIVER_CUT),
                         'The toolhead still sees filament 30 s after the cut - check the cutter')
        self.assertEqual(ownams.fail_message('!! arco_ams: T1: Must home axis first: 1.000 2.000'),
                         'Must home axis first: 1.000 2.000')
        self.assertEqual(ownams.fail_message('arco_ams: the AMS port is released for an update'),
                         'The AMS port is released for an update')
        self.assertEqual(ownams.fail_message('Extrude below minimum temp'), 'Extrude below minimum temp')
        self.assertTrue(ownams.from_ams(DRIVER_CUT))
        self.assertFalse(ownams.from_ams('printer.gcode.script failed'))

    def test_one_line_keeps_what_fits(self):
        self.assertEqual(ownams.one_line('Done'), 'Done')
        long = 'The AMS stopped: its buffer is full because nothing draws the filament. Check the path.'
        self.assertEqual(ownams.one_line(long, w=600), 'The AMS stopped: its buffer is full because nothing draws '
                                                        'the filament.')
        cut = ownams.one_line('x' * 200)
        self.assertTrue(cut.endswith('…'))
        self.assertLessEqual(textfit.width(4, cut), ownams.JOB_W)

    def test_the_failure_fields_are_subscribed(self):
        for f in ('fail_seq', 'fail_key', 'fail_slot', 'fail_code', 'fail_cmd'):
            self.assertIn(f, ownams.AMS_FIELDS)
        self.assertIs(ownpanel.AMS_FIELDS, ownams.AMS_FIELDS)


class Sentences(Base):
    def sentence(self, **kw):
        return self.s.fail_sentence(dict({'seq': 4, 'key': 'other', 'slot': 0, 'code': '', 'cmd': 'P1'}, **kw))

    def test_slot_and_code(self):
        self.assertEqual(self.sentence(key='no_feed', slot=3), 'Slot 3: ' + self.s.msg('af_no_feed'))
        self.assertEqual(self.sentence(key='cold'), self.s.msg('af_cold'))
        self.assertEqual(self.sentence(key='ams_pause', code='7', slot=1), 'Slot 1: ' + self.s.msg('af_pause7'))
        self.assertEqual(self.sentence(key='ams_pause', code='8'), self.s.msg('af_pause8'))
        self.assertEqual(self.sentence(key='ams_pause', code='E'), self.s.msg('af_pause_hot'))
        self.assertEqual(self.sentence(key='ams_pause', code='12'), 'The AMS stopped with code 12. Check the AMS '
                                                                    'and the filament path.')
        self.assertIsNone(self.sentence(key='gcode'))
        self.assertIsNone(self.sentence(key='other'))
        self.assertEqual(self.sentence(key='back'), self.s.msg('af_back'))      # 2026-12-14: AMS back mid-print
        self.s.settings.set('lang', 'zh_hans')
        self.assertEqual(self.sentence(key='slot_empty', slot=2), '槽位 2：在 AMS 处为空。请放入新料卷。')


# ------------------------------------------------------------------------------- (b) the AMS page and the filament page
class FailedJob(Base):
    def test_the_sentence_replaces_the_cut_message(self):
        self.error = DRIVER_CUT
        self.query = dict(self.s.state['arco_ams'], **fail_status(4, 'cut', 1))
        self.load(1)
        want = 'Slot 1: ' + self.s.msg('af_cut')
        self.assertEqual(self.s.ams_last, want)
        self.assertEqual(self.flat('confirm', 't_body'), want)            # the progress dialog of an older panel
        self.assertEqual(self.flat('ams', 't_job'), want)
        self.assertIn('Check the cutter', self.flat('ams', 't_job'))

    def test_the_progress_page_of_display_0_6_6(self):
        self.s.panel_fw = '0.6.6'
        self.error = DRIVER_CUT
        self.query = dict(self.s.state['arco_ams'], **fail_status(4, 'no_feed', 1, cmd='P1'))
        self.load(1)
        st = self.text('progress', 't_st')
        self.assertEqual(' '.join(st.replace('\r', ' ').split()), 'Slot 1: ' + self.s.msg('af_no_feed'))
        self.assertGreater(len(st.split('\r')), 1)                       # wrapped, not cut
        self.assertLessEqual(len(st.split('\r')), ownams.PROG_LINES)

    def test_a_late_status_update_is_waited_for_without_holding_the_loop(self):
        self.error = DRIVER_CUT
        self.query = {}                                                   # Klipper's answer has no fail_seq
        self.later = fail_status(4, 'cut', 1)
        ticks = []

        async def ticker():
            for _ in range(10):
                ticks.append(time.monotonic())
                await asyncio.sleep(0.03)

        async def both():
            asyncio.ensure_future(ticker())
            await self.s.ams_run('P1 T1 S230', 'load', prog=('load', 1, 230))
        t0 = time.monotonic()
        run(both())
        self.assertEqual(self.s.ams_last, 'Slot 1: ' + self.s.msg('af_cut'))
        self.assertLess(time.monotonic() - t0, ownams.FAIL_WAIT)          # it came at 0.2 s: no full wait
        self.assertGreaterEqual(len(ticks), 5)                            # the loop ran on meanwhile

    def test_no_new_failure_falls_back_to_the_whole_message_without_the_prefix(self):
        self.error = DRIVER_CUT
        self.query = dict(self.s.state['arco_ams'])                       # fail_seq 3: the old one
        with mock.patch.object(ownams, 'FAIL_WAIT', 0.2):
            self.load(1)
        msg = 'Error: The toolhead still sees filament 30 s after the cut - check the cutter'
        self.assertEqual(self.flat('confirm', 't_body'), msg)             # the advice at the end is there
        self.assertTrue(self.s.ams_last.startswith('Error: The toolhead still sees'))
        self.assertLessEqual(textfit.width(4, self.s.ams_last), ownams.JOB_W)

    def test_a_gcode_failure_shows_the_driver_message(self):
        self.error = 'Must home axis first: 0.000 300.000 10.000 [0.000]'
        self.query = dict(self.s.state['arco_ams'], **fail_status(4, 'gcode', 0, cmd='P1'))
        self.load(1)
        self.assertEqual(self.flat('confirm', 't_body'), 'Error: Must home axis first: 0.000 300.000 10.000 [0.000]')

    def test_other_errors_stay_as_they_were(self):
        self.error = 'printer.gcode.script failed'
        self.load(1)
        self.assertEqual(self.s.ams_last, 'Error: printer.gcode.script failed')
        self.assertEqual(len([m for m, _ in self.s.mr.calls if m == 'printer.objects.query']), 1)   # no wait

    def test_a_failure_in_a_paused_print_raises_nothing_and_still_shows(self):
        """arco_ams pauses a paused print again instead of raising: the call came back fine"""
        self.s.state['print_stats'] = {'state': 'paused'}
        self.query = dict(self.s.state['arco_ams'], **fail_status(4, 'no_feed', 1, cmd='P1'))
        self.load(1)
        self.assertEqual(self.s.ams_last, 'Slot 1: ' + self.s.msg('af_no_feed').split('. ')[0] + '.')
        self.assertIn('still in the tube to the head', self.flat('confirm', 't_body'))
        self.assertEqual(self.s.pr_fail_seen, 4)                          # the pause dialog will not show it again

    def test_a_job_that_went_well_stays_done(self):
        self.query = dict(self.s.state['arco_ams'])
        self.load(1)
        self.assertEqual(self.s.ams_last, 'Done')
        self.query = dict(self.s.state['arco_ams'], **fail_status(9, 'cut', 1, cmd='T1'))   # another command's
        self.load(1)
        self.assertEqual(self.s.ams_last, 'Done')

    def test_the_fed_extrusion_on_the_filament_page(self):
        self.s.panel_fw = '0.6.6'
        self.panel.page_detected(own_hmi.PAGES['filament'])
        self.error = 'arco_ams: ARCO_AMS_EXTRUDE: no filament at the toolhead sensor - load it on the AMS page first'
        self.query = dict(self.s.state['arco_ams'], **fail_status(4, 'no_filament', 0, cmd='ARCO_AMS_EXTRUDE'))
        self.s.extrude_chosen(0)
        settle()
        settle()
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('af_no_filament'))

    def test_the_fed_extrusion_without_a_report_shows_the_whole_message(self):
        self.s.panel_fw = '0.6.6'
        self.panel.page_detected(own_hmi.PAGES['filament'])
        self.error = 'arco_ams: ARCO_AMS_EXTRUDE: no filament at the toolhead sensor - load it on the AMS page first'
        self.query = dict(self.s.state['arco_ams'])
        self.s.extrude_chosen(0)
        settle()
        settle()
        self.assertEqual(self.flat('confirm', 't_body'),
                         'No filament at the toolhead sensor - load it on the AMS page first')


# --------------------------------------------------------------------------------------------- (a) the pause dialog
class PauseDialog(Base):
    def setUp(self):
        super().setUp()
        # the print starts (past its start page): fail_seq 3 is from before it
        self.s.merge({'print_stats': {'state': 'printing', 'print_duration': 100.0, 'info': {'current_layer': 3}}})
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)

    def pause(self, **ams):
        self.s.merge({'arco_ams': ams, 'print_stats': {'state': 'paused'}})
        settle()

    def buttons(self):
        return self.text('confirm', 'b_yes'), self.text('confirm', 'b_no')

    def test_a_failed_colour_change_says_why(self):
        self.pause(**fail_status(4, 'no_feed', 2, cmd='T1'))
        self.assertEqual(self.text('confirm', 't_title'), 'Print paused')
        self.assertEqual(self.flat('confirm', 't_body'), 'Slot 2: ' + self.s.msg('af_no_feed'))
        self.assertEqual(self.buttons(), ('Resume', 'Close'))

    def test_a_pause_without_a_new_failure_keeps_the_plain_text(self):
        self.pause()
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))

    def test_a_failure_is_shown_once(self):
        self.pause(**fail_status(4, 'cut', 1, cmd='T0'))
        self.s.merge({'print_stats': {'state': 'printing'}})
        self.pause()                                                       # a later pause of its own
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))

    def test_a_failure_from_before_the_print_is_not_its_reason(self):
        self.s.merge({'print_stats': {'state': 'complete'}})
        self.s.merge({'arco_ams': fail_status(7, 'cold')})                 # a load by hand failed at idle
        self.s.merge({'print_stats': {'state': 'printing'}})
        self.pause()
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))

    def test_the_ams_stop_with_an_empty_head_is_a_runout(self):
        """+PAUSE outside a sequence with the toolhead empty: the runout dialog says how to go on"""
        self.s.state['arco_ams']['filament_watch'] = {'mode': 1}
        self.pause(filament_present=False, **fail_status(4, 'ams_pause', 2, code='3', cmd='+PAUSE'))
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_runout_ams_b', 2, 2))

    def test_the_ams_stop_with_filament_in_the_head_says_why(self):
        self.pause(**fail_status(4, 'ams_pause', 2, code='7', cmd='+PAUSE'))
        self.assertEqual(self.flat('confirm', 't_body'), 'Slot 2: ' + self.s.msg('af_pause7'))

    def test_a_failed_change_wins_over_the_empty_head(self):
        self.s.state['arco_ams']['filament_watch'] = {'mode': 1}
        self.pause(filament_present=False, **fail_status(4, 'no_feed', 3, cmd='T2'))
        self.assertEqual(self.flat('confirm', 't_body'), 'Slot 3: ' + self.s.msg('af_no_feed'))

    def test_a_runout_without_a_failure_keeps_its_dialog(self):
        self.s.state['arco_ams']['filament_watch'] = {'mode': 1}
        self.pause(filament_present=False)
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_runout_ams_b', 2, 2))

    def test_a_gcode_error_in_the_change_shows_the_console_line(self):
        self.s.on_notify('notify_gcode_response', ['!! arco_ams: T1: Move out of range: 330.000 10.000 5.000'])
        self.pause(**fail_status(4, 'gcode', 0, cmd='T1'))
        self.assertEqual(self.flat('confirm', 't_body'), 'Move out of range: 330.000 10.000 5.000')

    def test_a_gcode_error_without_its_line_keeps_the_plain_text(self):
        self.s.on_notify('notify_gcode_response', ['!! arco_ams: T0: something else'])
        self.pause(**fail_status(4, 'other', 0, cmd='T1'))
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))

    def test_a_failure_reported_a_moment_later_replaces_the_plain_text(self):
        self.pause()
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))
        self.s.merge({'arco_ams': fail_status(4, 'cut', 1, cmd='T0')})
        self.assertEqual(self.flat('confirm', 't_body'), 'Slot 1: ' + self.s.msg('af_cut'))
        self.assertEqual(self.buttons(), ('Resume', 'Close'))
        self.s.merge({'arco_ams': {'slots': [True, True, True, False]}})   # no second dialog for it
        self.assertEqual(self.flat('confirm', 't_body'), 'Slot 1: ' + self.s.msg('af_cut'))

    def test_the_too_warm_wait_keeps_its_own_dialog(self):
        self.pause(hot='e', **fail_status(4, 'ams_pause', 0, code='e', cmd='+PAUSE'))
        self.assertEqual(self.text('confirm', 't_title'), self.s.msg('ah_t'))
        self.s.merge({'arco_ams': {'hot': None}, 'print_stats': {'state': 'printing'}})
        self.pause()
        self.assertEqual(self.flat('confirm', 't_body'), self.s.msg('pr_paused_b'))

    def test_chinese(self):
        self.s.settings.set('lang', 'zh_hant')
        self.pause(**fail_status(4, 'ams_pause', 1, code='8', cmd='T0'))
        body = self.flat('confirm', 't_body')
        self.assertTrue(body.startswith('槽位 1：AMS 已停止'), body)
        self.assertTrue(textfit.holds(4, body))


# -------------------------------------------------------------------------------------------- U12 the save dialogs
class SaveWording(unittest.TestCase):
    def test_plain_words_in_six_languages(self):
        for key in ('c_save_b', 'c_zsave_b', 'c_zsave_b0'):
            texts = ownpages.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            for i, t in enumerate(texts):
                if key != 'c_save_b':
                    self.assertEqual(t.count('%+.3f'), 1, (key, LANGS[i]))  # which value is saved stays in
                    t = t % -0.165
                for word in ('SAVE_CONFIG', 'Z_OFFSET_APPLY_PROBE', 'printer.cfg'):
                    self.assertNotIn(word, t, (key, LANGS[i]))
                self.assertIn('Klipper', t)
                self.assertRegex(t, r'30|half|halbe|半|demi|medio', (key, LANGS[i]))
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (key, LANGS[i], t))
                self.assertLessEqual(lines(t, BODY_W), BODY_LINES, (key, LANGS[i]))
        self.assertIn('-0.165 mm', ownpages.MSG['c_zsave_b'][LANGS.index('en')] % -0.165)


# ------------------------------------------------------------------------------------------- refusals in a pause
class PausedRefusals(Base):
    def test_restart_power_and_new_print_say_paused(self):
        self.s.state['print_stats'] = {'state': 'paused'}
        for key in ('rst_print_b', 'pw_busy_b', 'f_busy_b'):
            self.assertEqual(self.s.msg(key), 'A print is paused. Resume or cancel it first.', key)
        self.s.state['print_stats'] = {'state': 'printing'}
        self.assertEqual(self.s.msg('f_busy_b'), 'A new print can start after the current one.')
        self.assertEqual(self.s.msg('rst_print_b'), 'Restarts are only possible after the print.')

    def test_the_new_print_refusal_on_the_panel(self):
        self.s.state['print_stats'] = {'state': 'paused'}
        self.assertFalse(self.s.start_free())
        self.assertEqual(self.text('confirm', 't_title'), 'Print paused')
        self.assertEqual(self.flat('confirm', 't_body'), 'A print is paused. Resume or cancel it first.')


# --------------------------------------------------------------------------------------------- P4 the USB stick
class UsbFromTheMountTable(Base):
    def mounts(self, *points):
        path = os.path.join(self.tmp, 'mounts')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('/dev/mmcblk0p2 / ext4 rw 0 0\nproc /proc proc rw 0 0\n')
            for p in points:
                f.write('/dev/sda1 %s vfat rw 0 0\n' % p.replace(' ', '\\040'))
        self.s.mounts_file = path

    def no_reads(self):
        def refuse(*a, **k):
            raise AssertionError('the stick was read in the event loop')
        return mock.patch.multiple(os, listdir=refuse, scandir=refuse), mock.patch('glob.glob', refuse)

    def icon(self):
        return self.panel.desired.get(('home', 'p_usb', 'pic'))

    def test_the_status_icon_never_reads_the_stick(self):
        gcodes = os.path.abspath(self.s.gcodes)
        self.mounts(os.path.join(gcodes, 'USB'))
        a, b = self.no_reads()
        with a, b:
            self.s.render_status(force=True)
        self.assertEqual(self.icon(), str(self.s.icon('usb_on')))
        self.mounts()
        with a, b:
            self.s.render_status()
        self.assertEqual(self.icon(), str(self.s.icon('usb_off')))

    def test_other_mounts_do_not_count(self):
        gcodes = os.path.abspath(self.s.gcodes)
        self.mounts('/media/USB', os.path.join(gcodes, 'models'), os.path.join(gcodes, 'USB', 'deeper'))
        self.assertEqual(self.s.usb_mounts(), [])
        self.mounts(os.path.join(gcodes, 'USB stick'))                     # the kernel's escape for a space
        self.assertEqual(self.s.usb_mounts(), [os.path.join(self.s.gcodes, 'USB stick')])

    def test_the_usb_button_lists_through_moonraker(self):
        gcodes = os.path.abspath(self.s.gcodes)
        self.mounts(os.path.join(gcodes, 'USB'))
        a, b = self.no_reads()
        with a, b:
            self.s.handle('files:src usb')
            settle()
        self.assertEqual(self.s.files.path, 'USB')
        self.assertIn(('server.files.get_directory', {'path': 'gcodes/USB', 'extended': False}), self.s.mr.calls)

    def test_without_a_mount_table_the_folders_are_read_off_the_loop(self):
        os.makedirs(os.path.join(self.s.gcodes, 'USB'))
        open(os.path.join(self.s.gcodes, 'USB', 'a.gcode'), 'w').close()
        threads = []
        real = self.s.usb_dirs

        def dirs():
            import threading
            threads.append(threading.current_thread() is threading.main_thread())
            return real()
        self.s.usb_dirs = dirs
        self.s.render_status(force=True)                                   # the first look starts the scan
        settle()
        self.s.render_status()
        self.assertEqual(self.icon(), str(self.s.icon('usb_on')))
        self.assertEqual(threads, [False])


# --------------------------------------------------------------------------------------------- P5 the text fitter
def old_wrap_line(text, limit, font):
    """textfit.wrap_line before 2026-11-27 (the width summed again for every character), for the comparison"""
    width = textfit.width
    wide = textfit.wide
    lines, line, cut = [], '', None
    for ch in text:
        if width(font, line + ch) <= limit:
            if ch == ' ':
                cut = len(line) + 1
            elif ch in textfit.BREAK_AFTER or wide(ch):
                cut = len(line) + 1
            elif line and wide(line[-1]):
                cut = len(line)
            line += ch
            continue
        if ch == ' ':
            lines.append(line.rstrip())
            line, cut = '', None
            continue
        if cut:
            lines.append(line[:cut].rstrip())
            line = line[cut:].lstrip(' ') + ch
        else:
            head = line
            if head and head[-1].isalpha() and ch.isalpha():
                while head and width(font, head + '-') > limit:
                    head = head[:-1]
                rest = line[len(head):]
                lines.append(head + '-')
                line = rest + ch
            else:
                lines.append(head)
                line = ch
        cut = None
        for i, c in enumerate(line):
            if c == ' ' or c in textfit.BREAK_AFTER or wide(c):
                cut = i + 1
        while width(font, line) > limit and len(line) > 1:
            lines.append(line[:-1])
            line = line[-1]
    lines.append(line.rstrip())
    return lines


class FitterCache(unittest.TestCase):
    def test_the_same_wrapping_as_before_for_every_text_in_six_languages(self):
        texts = set()
        for row in ownpanel.MSG.values():
            for t in row:
                texts.update(p for p in t.replace('\n', '\r').split('\r') if p)
        texts.update(['Benchy_und_Kalibrierwuerfel_mit_sehr_langem_Namen.gcode', 'x' * 90,
                      'Unbound-Kit-Aktualisierungsvorgang/Unterordner/datei.tft', '   leading and trailing   '])
        fonts = sorted(set(fontmetrics.WIDTHS) & {1, 4, 14})         # Barlow, cjk24 (most host texts), a label font
        n = 0
        for font in fonts:
            for limit in (40, 156, 490):
                for t in texts:
                    self.assertEqual(textfit.wrap_line(t, limit, font), old_wrap_line(t, limit, font),
                                     (font, limit, t))
                    n += 1
        self.assertGreater(n, 3000)

    def test_an_unchanged_text_is_fitted_once(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        calls = []
        real = panel.fitter.fit

        def fit(*a, **k):
            calls.append(a[:3])
            return real(*a, **k)
        panel.fitter.fit = fit
        text = 'A print is paused. Resume or cancel it first. ' * 3
        for _ in range(5):
            panel.set('confirm.t_body.txt', text)
        self.assertEqual(len(calls), 1)
        first = panel.desired[('confirm', 't_body', 'txt')]
        panel.set('confirm.t_body.txt', 'other')
        panel.set('confirm.t_body.txt', text)
        self.assertEqual(len(calls), 2)
        self.assertEqual(panel.desired[('confirm', 't_body', 'txt')], first)

    def test_the_cache_is_bounded(self):
        fit = textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS)
        for i in range(fit.CACHE_SIZE * 3):
            fit.prepare('confirm', 't_body', 'text %d' % i)
        self.assertEqual(len(fit._cache), fit.CACHE_SIZE)

    def test_clip(self):
        self.assertEqual(textfit.clip('short', 490), 'short')
        t = textfit.clip('word ' * 200, 490, 4, 3)
        self.assertEqual(len(t.split('\r')), 3)
        self.assertTrue(t.endswith('…'))
        for line in t.split('\r'):
            self.assertLessEqual(textfit.width(4, line), 490)


# ------------------------------------------------------------------------------------------- P8 the screensaver
class SaverFrames(unittest.TestCase):
    def test_four_frames_a_second_at_the_same_speed(self):
        self.assertEqual(ownsaver.BOUNCE_FPS, 4)
        self.assertEqual(ownsaver.BOUNCE_SPEED, 18.0)                      # px per second, as at 8 frames


if __name__ == '__main__':
    unittest.main()
