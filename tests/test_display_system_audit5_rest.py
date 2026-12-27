# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Audit 5, remaining display findings in the system, file, maintenance and settings code (2026-12-14):

* D1   a stick that is in but holds no update says what it lacks before a folder on the printer is offered; the
       folder's find comes second, behind the notice's button
* D8   a USB search that raises, hangs or takes long: a notice each time, never a silent tap
* D9   the foreign-firmware warning with the "on the printer itself" line fits its six lines with a long name
* D10c the French USB texts in the infinitive, as the rest of the display
* D13  find_tft is gone; the pause in the device's order and the cancel's Yes are tested
* P5-3 "Done" on the maintenance page before the first history read counts from that read, not from 0 h

py -3 -m pytest tests/test_display_system_audit5_rest.py"""
import asyncio
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import maint, own_hmi, ownfiles, ownpanel, ownprint, ownsystem, textfit, update   # noqa: E402
from arcoscreen import settings as settings_mod                                             # noqa: E402
from test_ownpanel import make_screen, run, settle                                          # noqa: E402
import test_print_feedback                                                                  # noqa: E402
import test_usb_update_find                                                                 # noqa: E402

LANGS = ownpanel.LANGS
FONT = textfit.DEFAULT_FONT
BODY_W, BODY_LINES = ownprint.BODY_W, ownprint.BODY_LINES
NEW = ('usb_alt', 'usb_alt_yes', 'usb_search_t', 'usb_search_b', 'usb_unread_t', 'usb_hang_t', 'usb_unread_b')
flat = test_usb_update_find.flat


def lines(text):
    return len(textfit.wrap(text, BODY_W, FONT).split('\r'))


class Usb(test_usb_update_find.Base):
    def packed_zip(self, top='USB', name='Arco-Unbound-Update-1.0.11.zip'):
        with open(os.path.join(self.gcodes, top, name), 'wb') as f:
            f.write(b'PK')

    def yes(self):
        self.s.handle('confirm:yes')
        self.wait()


# ------------------------------------------------------------------------------------------------ D1
class StickFirst(Usb):
    def test_a_packed_stick_and_an_old_folder_package(self):
        self.mounts('USB')
        self.packed_zip()
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertIsNone(self.opened())
        self.assertEqual(self.title(), 'Update still packed')
        self.assertTrue(self.body().startswith(flat('Arco-Unbound-Update-1.0.11.zip')), self.body())
        self.assertTrue(self.body().endswith(flat('There is an update in USB-NET on the printer itself: "Open" '
                                                  'shows it.').replace('"', '\\"')), self.body())
        self.assertEqual(self.text('confirm', 'b_yes'), 'Open')
        self.yes()                                           # the second choice
        self.assertEqual(self.opened(), pkg)

    def test_an_empty_stick_and_an_old_folder_package(self):
        self.mounts('USB')
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertIsNone(self.opened())
        self.assertEqual(self.title(), 'No update on the stick')
        self.assertTrue(self.body().startswith(flat(self.s.msg('usb_empty_b'))), self.body())
        self.yes()
        self.assertEqual(self.opened(), pkg)

    def test_the_second_choice_is_asked_again_at_its_yes(self):
        self.mounts('USB')
        self.package('USB-NET', '1.0.10')
        self.tap()
        self.s.state['print_stats'] = {'state': 'printing'}  # a print started meanwhile
        self.yes()
        self.assertIsNone(self.opened())
        self.assertEqual(flat(self.title()), flat(self.s.msg('busy_t')))

    def test_closing_the_notice_opens_nothing(self):
        self.mounts('USB')
        self.package('USB-NET', '1.0.10')
        self.tap()
        self.s.handle('confirm:no')
        self.wait()
        self.assertIsNone(self.opened())

    def test_without_a_folder_the_plain_notice(self):
        self.mounts('USB')
        self.tap()
        self.assertEqual(self.title(), 'No update on the stick')
        self.assertIsNone(self.s.pending)
        self.assertNotIn(flat('on the printer itself'), self.body())

    def test_no_stick_the_folder_opens_at_once(self):
        self.mounts()
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertEqual(self.opened(), pkg)


# ------------------------------------------------------------------------------------------------ D8
class SearchTrouble(Usb):
    def test_an_unreadable_folder_is_skipped(self):
        self.mounts('USB')
        path = self.tft('USB')
        os.makedirs(os.path.join(self.gcodes, 'USB-BAD'))
        real = os.listdir

        def listdir(p='.'):
            if os.path.basename(str(p)) == 'USB-BAD':
                raise PermissionError(13, 'Permission denied', p)
            return real(p)
        with mock.patch.object(ownfiles.os, 'listdir', listdir):
            self.tap()
        self.assertEqual(self.title(), 'Update the display?')
        self.assertTrue(self.body().startswith(flat(os.path.basename(path))), self.body())

    def test_a_file_gone_during_the_search_sorts_last(self):
        a, b = os.path.join(self.tmp, 'gone.tft'), os.path.join(self.tmp, 'here.tft')
        open(b, 'w').close()
        self.assertEqual(ownsystem.tft_pick([a, b]), b)
        self.assertIsNone(ownsystem.tft_pick([]))

    def test_an_error_in_the_search_says_so(self):
        self.mounts('USB')

        def find():
            raise OSError(5, 'Input/output error')
        self.s.usb_find = find
        self.tap()
        self.assertEqual(self.title(), 'Stick not readable')
        self.assertEqual(self.body(), flat(self.s.msg('usb_unread_b')))
        self.assertTrue(self.s.usb_search.done())            # the next tap searches again
        self.s.usb_find = lambda: {'why': 'nostick'}
        self.tap()
        self.assertEqual(self.title(), 'No USB stick recognised')

    def test_a_slow_search_says_it_reads_the_stick(self):
        self.mounts('USB')
        self.tft('USB')
        go = threading.Event()
        real = self.s.usb_find

        def find():
            go.wait(5)
            return real()
        self.s.usb_find = find
        with mock.patch.object(ownsystem, 'USB_FIND_QUIET', 0.05):
            self.panel.page_detected(own_hmi.PAGES['system'])
            self.s.handle('system:usb')
            run(asyncio.sleep(0.2))
            self.assertEqual(self.title(), 'Reading the stick …')
            self.s.handle('system:usb')                      # a second tap: the note again, no second search
            run(asyncio.sleep(0.05))
            self.assertEqual(self.title(), 'Reading the stick …')
            go.set()
            self.wait()
        self.assertEqual(self.title(), 'Update the display?')

    def quick_tap(self, wait=0.1):
        """a tap without waiting for every task: the hanging search's own stays open"""
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        run(asyncio.sleep(wait))

    def test_a_search_that_never_returns(self):
        self.mounts('USB')
        go, calls = threading.Event(), []

        def find():
            calls.append(1)
            go.wait(10)
            return {'why': 'nostick'}
        self.s.usb_find = find
        try:
            with mock.patch.object(ownsystem, 'USB_FIND_QUIET', 0.05), \
                    mock.patch.object(ownsystem, 'USB_FIND_LIMIT', 0.3):
                self.quick_tap(0.6)
                self.assertEqual(self.title(), 'The stick does not answer')
                self.assertEqual(self.body(), flat(self.s.msg('usb_unread_b')))
                self.s.handle('confirm:no')
                self.quick_tap()                             # the thread still hangs: said again, no new search
                self.assertEqual(self.title(), 'The stick does not answer')
                self.assertEqual(calls, [1])
                go.set()
                for _ in range(50):
                    if self.s.usb_search.done():
                        break
                    run(asyncio.sleep(0.02))
                self.tap()                                   # it came back: the next tap searches anew
                self.assertEqual(calls, [1, 1])
                self.assertEqual(self.title(), 'No USB stick recognised')
        finally:
            go.set()


# ------------------------------------------------------------------------------------------------ D9
class LongNames(Usb):
    LONG = 'Arco_HMI_factory_firmware_for_the_x2_panel_v2.4.18_release_build_final.tft'

    def test_the_foreign_warning_keeps_its_last_sentence(self):
        self.mounts()
        self.tft('USB-NET', self.LONG)
        for lang in LANGS:
            self.s.settings.set('lang', lang)
            self.tap()
            body = self.text('confirm', 't_body').replace('\\r', '\r')
            self.assertLessEqual(lines(body), BODY_LINES, (lang, body))
            last = update.MSG['usb_foreign_b'][LANGS.index(lang)].split('\r')[-1]
            self.assertTrue(flat(body).endswith(flat(last).replace('"', '\\"')), (lang, body))
            self.assertIn('.tft', body, lang)                # the name's end stays

    def test_the_name_fit_helper(self):
        build = lambda n: n + '\r' + 'x ' * 10     # noqa: E731
        self.assertEqual(ownsystem.name_fit(build, 'short.tft'), build('short.tft'))
        cut = ownsystem.name_cut(self.LONG, 40)
        self.assertEqual(len(cut), 40)
        self.assertTrue(cut.endswith(self.LONG[-ownsystem.USB_NAME_TAIL:]))
        self.assertIn('…', cut)

    def test_a_common_name_stays_whole(self):
        self.mounts('USB')
        path = self.tft('USB')
        self.tap()
        self.assertTrue(self.body().startswith(flat(os.path.basename(path))), self.body())


# ------------------------------------------------------------------------------------------------ D13
class FindTftGone(unittest.TestCase):
    def test_no_find_tft(self):
        self.assertFalse(hasattr(ownsystem.SystemMixin, 'find_tft'))


class PrintOrder(test_print_feedback.Base):
    def test_pause_in_the_devices_order(self):
        """the device: Klipper reports "paused" while the call is still out; the call returns after that"""
        self.s.state['print_stats']['state'] = 'printing'
        gate = self.hold('printer.print.pause')
        self.tap()
        self.assertEqual(self.label(), 'Pausing …')
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.merge({'print_stats': {'state': 'paused'}})           # first the state ...
        self.assertEqual(self.panel.current_page, 'printing')       # our own pause: no dialog
        gate.set()                                                   # ... then the answer
        settle()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')
        self.assertEqual(self.label(), 'Resume')
        self.assertEqual(self.status(), 'Paused')
        self.assertIsNone(self.s.pr_inflight())
        self.tap()                                                   # now a resume goes out
        self.assertEqual(self.calls('printer.print.resume'), ['printer.print.resume'])
        settle()

    def test_cancel_during_a_resume_and_its_yes(self):
        gate = self.hold('printer.print.resume')
        self.tap()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:stop')
        self.assertEqual(self.title(), 'Cancel the print?')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.calls('printer.print.cancel'), ['printer.print.cancel'])
        gate.set()
        settle()


# ------------------------------------------------------------------------------------------------ P5-3
class MaintDoneBeforeHistory(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.now = [1000000.0]
        self.m = maint.Maintenance(settings_mod.Settings(os.path.join(self.tmp, 's.json')), clock=lambda: self.now[0])

    def test_done_before_the_first_read_counts_from_that_read(self):
        self.m.done([2])                                     # right after the start: no total yet
        self.assertNotIn('base', self.m.task(2)[1])
        self.now[0] += 60
        self.m.update_total(305 * 3600)                      # the first history read
        self.assertEqual(self.m.task(2)[1]['base'], 305 * 3600)
        self.assertEqual(self.m.task(2)[1]['since'], 1000000.0)       # the day it was marked stays
        self.assertNotIn(2, self.m.due())
        self.assertEqual(self.m.used_hours(2), 0.0)
        self.m.update_total(505 * 3600)
        self.assertIn(2, self.m.due())

    def test_done_with_a_total_as_before(self):
        self.m.update_total(100 * 3600)
        self.m.update_total(400 * 3600)
        self.assertIn(0, self.m.due())
        self.m.done([0])
        self.assertEqual(self.m.task(0)[1]['base'], 400 * 3600)
        self.assertNotIn(0, self.m.due())


class MaintDonePanel(unittest.TestCase):
    def test_done_without_a_total_asks_the_history_at_once(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        s.maint.total = None
        s.mr.calls.clear()
        panel.page_detected(own_hmi.PAGES['maint'])
        s.handle('maint:done 3')
        settle()
        self.assertIn('server.history.totals', [m for m, _ in s.mr.calls])

    def test_done_with_a_total_asks_nothing(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        s.maint.update_total(10 * 3600)
        s.mr.calls.clear()
        panel.page_detected(own_hmi.PAGES['maint'])
        s.handle('maint:done 3')
        settle()
        self.assertNotIn('server.history.totals', [m for m, _ in s.mr.calls])


# ------------------------------------------------------------------------------------------------ texts
class Texts(unittest.TestCase):
    def test_six_languages_placeholders_and_the_font(self):
        import re
        for key in NEW:
            texts = ownpanel.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            marks = [re.findall(r'%[sd]', t) for t in texts]
            self.assertTrue(all(m == marks[0] for m in marks), key)
            for i, t in enumerate(texts):
                self.assertTrue(t.strip(), (key, LANGS[i]))
                self.assertTrue(textfit.holds(FONT, t), (key, LANGS[i]))
                if LANGS[i] == 'de':
                    self.assertFalse(set(t) & {'„', '“'}, key)

    def test_places(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        _, panel, _, _ = make_screen(tempfile.mkdtemp())
        for key, obj in (('usb_search_t', 't_title'), ('usb_unread_t', 't_title'), ('usb_hang_t', 't_title'),
                         ('usb_alt_yes', 'b_yes')):
            for i, t in enumerate(ownpanel.MSG[key]):
                font, _ = panel.fitter.font_for('confirm', obj, t)
                self.assertTrue(textfit.holds(font, t), (key, LANGS[i]))
                self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm'][obj][0] - 2, (key, LANGS[i]))
        zipname = ('Arco-Unbound-Update-1.0.10 (1).zip' + 'x' * 40)[:40]
        where = 'USB-NET-OLD1' + '…'
        for i in range(len(LANGS)):
            alt = '\r' + ownpanel.MSG['usb_alt'][i] % where
            for body in (ownpanel.MSG['usb_packed_b'][i] % zipname + alt, ownpanel.MSG['usb_empty_b'][i] + alt,
                         ownpanel.MSG['usb_nostick_b'][i] + alt, ownpanel.MSG['usb_search_b'][i],
                         ownpanel.MSG['usb_unread_b'][i]):
                self.assertLessEqual(lines(body), BODY_LINES, (LANGS[i], body))

    def test_french_usb_texts_in_the_infinitive(self):
        fr = LANGS.index('fr')
        for key in ('usb_nostick_b', 'usb_empty_b', 'usb_packed_b', 'usb_unread_b'):
            words = set(ownpanel.MSG[key][fr].replace(',', ' ').replace('-', ' ').lower().split())
            self.assertFalse(words & {'utilisez', 'branchez', 'attendez', 'touchez', 'décompressez', 'copiez'},
                             (key, ownpanel.MSG[key][fr]))


if __name__ == '__main__':
    unittest.main()
