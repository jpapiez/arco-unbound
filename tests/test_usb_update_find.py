# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""System -> USB finds the update (2026-12-14): real sticks from the mount table first, then the gcodes/USB* folders
that are no mount point (with a note that the find is on the printer itself); the newest of several packages; a
notice for each cause when nothing is found; the stick is read off the event loop, once per search.

py -3 -m pytest tests/test_usb_update_find.py"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, ownprint, textfit                  # noqa: E402
from arcoscreen import updatepkg as uu                                       # noqa: E402
from test_ownpanel import fake_tft, make_screen, run                         # noqa: E402

LANGS = ownpanel.LANGS
BODY_W, BODY_LINES = ownprint.BODY_W, ownprint.BODY_LINES
FONT = textfit.DEFAULT_FONT
NEW = ('usb_nostick_t', 'usb_nostick_b', 'usb_empty_t', 'usb_empty_b', 'usb_packed_t', 'usb_packed_b', 'usb_local')


def manifest(version):
    return {'components': [{'id': 'unbound', 'name': 'Unbound kit', 'version': version,
                            'file': 'unbound-%s.tar.gz' % version}]}


def flat(text):
    return ''.join(text.replace('\\r', '').replace('\r', '').split())


def lines(text, width=BODY_W):
    return len(textfit.wrap(text, width, FONT).split('\r'))


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.settings.set('lang', 'en')
        self.gcodes = os.path.abspath(self.s.gcodes)
        os.makedirs(self.gcodes, exist_ok=True)
        patcher = mock.patch.object(uu, 'installed_versions', lambda mock_=None: {'unbound': '1.0.8'})
        patcher.start()
        self.addCleanup(patcher.stop)

    # ------------------------------------------------------------------ the rig
    def mounts(self, *names):
        """a mount table with these gcodes/USB* mount points (and none at all: the table without one)"""
        path = os.path.join(self.tmp, 'mounts')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('/dev/mmcblk0p2 / ext4 rw 0 0\nproc /proc proc rw 0 0\n')
            for name in names:
                point = os.path.join(self.gcodes, name)
                os.makedirs(point, exist_ok=True)
                f.write('/dev/sda1 %s vfat rw 0 0\n' % point.replace(' ', '\\040'))
        self.s.mounts_file = path

    def package(self, top, version):
        pkg = os.path.join(self.gcodes, top, uu.PKG_SUBDIR)
        os.makedirs(pkg, exist_ok=True)
        with open(os.path.join(pkg, 'manifest.json'), 'w') as f:
            json.dump(manifest(version), f)
        with open(os.path.join(pkg, 'unbound-%s.tar.gz' % version), 'wb') as f:
            f.write(b'x')
        return pkg

    def tft(self, top, name='arco-unbound-display-0.6.12.tft'):
        os.makedirs(os.path.join(self.gcodes, top), exist_ok=True)
        path = os.path.join(self.gcodes, top, name)
        fake_tft(path)
        return path

    def wait(self):
        async def idle():
            for _ in range(40):
                busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
                if not busy:
                    return
                await asyncio.wait(busy, timeout=0.25)
            self.fail('still busy: %r' % busy)
        run(idle())

    def tap(self):
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()

    def text(self, page, obj):
        return self.panel.desired.get((page, obj, 'txt'), '').strip('"')

    def title(self):
        return self.text('confirm', 't_title')

    def body(self):
        return flat(self.text('confirm', 't_body'))

    def step(self):
        self.s.handle('update:open')                 # the page's preinit
        self.wait()
        return flat(self.text('update', 't_step'))

    def opened(self):
        return self.s.up_dir if self.panel.current_page == 'update' else None


# ---------------------------------------------------------------------------------------------- real sticks first
class RealSticksFirst(Base):
    def test_the_sticks_tft_before_an_old_package_in_a_folder(self):
        self.mounts('USB')
        path = self.tft('USB')
        self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertIsNone(self.opened())
        self.assertEqual(self.title(), 'Update the display?')
        self.assertTrue(self.body().startswith(flat(os.path.basename(path))), self.body())
        self.assertEqual(self.s.pending is not None, True)

    def test_no_stick_the_folders_package_opens_with_the_note(self):
        self.mounts()
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertEqual(self.opened(), pkg)
        self.assertEqual(self.step(), flat('In USB-NET on the printer itself, not on a USB stick.'))
        self.s.handle('update:row 1')                # the first tap: the step line counts the ticks again
        self.assertTrue(self.text('update', 't_step').endswith('selected · installed one after the other'))

    def test_a_folders_tft_says_where_it_is(self):
        self.mounts('USB')                           # a stick with print files only
        open(os.path.join(self.gcodes, 'USB', 'a.gcode'), 'w').close()
        self.tft('USB-NET')
        self.tap()
        # (2026-12-14, audit 5 D1) the stick holds no update: that first, the folder's .tft behind the button
        self.assertEqual(self.title(), 'No update on the stick')
        self.s.handle('confirm:yes')
        self.wait()
        self.assertEqual(self.title(), 'Update the display?')
        self.assertTrue(self.body().startswith(flat('In USB-NET on the printer itself')), self.body())

    def test_the_sticks_package_even_when_the_folders_is_newer(self):
        self.mounts('USB')
        pkg = self.package('USB', '1.0.9')
        self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertEqual(self.opened(), pkg)
        self.assertTrue(self.step().startswith(flat('1 selected')), self.step())     # no note: it is a stick

    def test_two_sticks_the_newer_package(self):
        self.mounts('USB', 'USB2')
        self.package('USB', '1.0.9')
        newer = self.package('USB2', '1.0.10')        # 1.0.10 > 1.0.9: compared as versions, not as text
        self.tap()
        self.assertEqual(self.opened(), newer)

    def test_two_sticks_equal_versions_the_first_in_sorted_order(self):
        self.mounts('USB', 'USB2')
        first = self.package('USB', '1.0.10')
        self.package('USB2', '1.0.10')
        self.assertEqual(self.s.find_update_package([os.path.join(self.gcodes, n) for n in ('USB2', 'USB')]),
                         first)

    def test_a_stick_package_one_folder_deeper_still_counts(self):
        self.mounts('USB')
        pkg = self.package(os.path.join('USB', 'Arco-Unbound-Update-1.0.10'), '1.0.10')
        self.tap()
        self.assertEqual(self.opened(), pkg)


# ---------------------------------------------------------------------------------------------- nothing found
class NothingFound(Base):
    def test_no_stick_and_no_folder(self):
        self.mounts()
        self.tap()
        self.assertEqual(self.title(), 'No USB stick recognised')
        self.assertEqual(self.body(), flat('Use a FAT32 stick, plug it in and wait a few seconds, then tap USB again.'))
        self.assertIsNone(self.s.pending)

    def test_a_folder_with_print_files_is_no_stick(self):
        self.mounts()
        os.makedirs(os.path.join(self.gcodes, 'USB-NET'))
        open(os.path.join(self.gcodes, 'USB-NET', 'a.gcode'), 'w').close()
        self.tap()
        self.assertEqual(self.title(), 'No USB stick recognised')

    def test_an_empty_stick(self):
        self.mounts('USB')
        self.tap()
        self.assertEqual(self.title(), 'No update on the stick')
        self.assertEqual(self.body(),
                         flat('Unpack the zip so that the folder UNBOUND-UPDATE is at the top of the stick.'))

    def test_the_packed_zip_is_named(self):
        self.mounts('USB')
        with open(os.path.join(self.gcodes, 'USB', 'Arco-Unbound-Update-1.0.10 (1).zip'), 'wb') as f:
            f.write(b'PK')
        open(os.path.join(self.gcodes, 'USB', 'other.zip'), 'w').close()
        self.tap()
        self.assertEqual(self.title(), 'Update still packed')
        self.assertEqual(self.body(), flat('Arco-Unbound-Update-1.0.10 (1).zip\rUnpack it on a computer and copy '
                                           'the folder UNBOUND-UPDATE to the stick.'))

    def test_the_packed_zip_on_the_stick_before_an_old_package_in_a_folder(self):
        """(2026-12-14) the stick brought the new update, still packed; an old package lies in a folder on the printer:
        the notice about the zip, not the old package"""
        self.mounts('USB')
        with open(os.path.join(self.gcodes, 'USB', 'Arco-Unbound-Update-1.0.11.zip'), 'wb') as f:
            f.write(b'PK')
        self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertIsNone(self.opened())
        self.assertEqual(self.title(), 'Update still packed')

    def test_an_empty_stick_offers_the_folders_package_second(self):
        """(2026-12-14, audit 5 D1) the stick's own notice first, the folder's package behind its button"""
        self.mounts('USB')
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertIsNone(self.opened())
        self.assertEqual(self.title(), 'No update on the stick')
        self.s.handle('confirm:yes')
        self.wait()
        self.assertEqual(self.opened(), pkg)

    def test_any_other_zip_is_not_the_update(self):
        self.mounts('USB')
        open(os.path.join(self.gcodes, 'USB', 'models.zip'), 'w').close()
        self.tap()
        self.assertEqual(self.title(), 'No update on the stick')


# ---------------------------------------------------------------------------------------------- no mount table
class WithoutAMountTable(Base):
    """make_screen points mounts_file at a file that is not there: every USB* folder is a stick, as before"""

    def test_a_folders_package_opens_without_the_note(self):
        pkg = self.package('USB-NET', '1.0.10')
        self.tap()
        self.assertEqual(self.opened(), pkg)
        self.assertTrue(self.step().startswith(flat('1 selected')), self.step())

    def test_a_folders_tft_without_the_note(self):
        path = self.tft('USB')
        self.tap()
        self.assertTrue(self.body().startswith(flat(os.path.basename(path))), self.body())

    def test_nothing_found_the_old_notice(self):
        self.tap()
        self.assertEqual(self.title(), 'No update found')
        self.assertEqual(self.body(), flat('There is no .tft file on the USB stick.'))


# ---------------------------------------------------------------------------------------------- off the loop, once
class OffTheLoop(Base):
    def test_the_search_runs_in_a_worker_thread(self):
        self.mounts('USB')
        self.tft('USB')
        threads = []
        real = self.s.usb_find

        def find():
            threads.append(threading.current_thread() is threading.main_thread())
            return real()
        self.s.usb_find = find
        self.tap()
        self.assertEqual(threads, [False])
        self.assertEqual(self.title(), 'Update the display?')

    def test_a_second_tap_while_searching_does_nothing(self):
        self.mounts('USB')
        self.tft('USB')
        go, calls, shown = threading.Event(), [], []
        real_find, real_confirm = self.s.usb_find, self.s.confirm

        def find():
            calls.append(1)
            go.wait(5)
            return real_find()

        def confirm(*a, **k):
            shown.append(a[0])
            return real_confirm(*a, **k)
        self.s.usb_find, self.s.confirm = find, confirm
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        run(asyncio.sleep(0.05))
        self.s.handle('system:usb')                  # the stick is still being read
        run(asyncio.sleep(0.05))
        go.set()
        self.wait()
        self.assertEqual(calls, [1])
        self.assertEqual(shown, ['Update the display?'])
        self.s.handle('system:usb')                  # done: the next tap searches again
        self.wait()
        self.assertEqual(len(calls), 2)

    def test_a_print_is_asked_about_before_any_search(self):
        self.mounts('USB')
        self.s.state['print_stats'] = {'state': 'printing'}
        self.s.usb_find = lambda: self.fail('searched during a print')
        self.tap()
        self.assertEqual(flat(self.title()), flat(self.s.msg('busy_t')))


# ---------------------------------------------------------------------------------------------- texts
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
        self.assertEqual(ownpanel.MSG['usb_local'][:2], ('In %s auf dem Drucker selbst, nicht auf einem USB-Stick.',
                                                         'In %s on the printer itself, not on a USB stick.'))

    def test_titles_fit(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        _, panel, _, _ = make_screen(tempfile.mkdtemp())
        for key in ('usb_nostick_t', 'usb_empty_t', 'usb_packed_t'):
            for i, t in enumerate(ownpanel.MSG[key]):
                font, _ = panel.fitter.font_for('confirm', 't_title', t)
                self.assertTrue(textfit.holds(font, t), (key, LANGS[i]))
                self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2,
                                     (key, LANGS[i]))

    def test_bodies_fit(self):
        zipname = ('Arco-Unbound-Update-1.0.10 (1).zip' + 'x' * 40)[:40]
        tft = 'arco-unbound-display-0.6.12.tft'
        for i in range(len(LANGS)):
            for key in ('usb_nostick_b', 'usb_empty_b'):
                self.assertLessEqual(lines(ownpanel.MSG[key][i]), BODY_LINES, (key, LANGS[i]))
            self.assertLessEqual(lines(ownpanel.MSG['usb_packed_b'][i] % zipname), BODY_LINES, LANGS[i])
            note = ownpanel.MSG['usb_local'][i] % ('USB-NET-OLD1' + '…') + '\r'
            found = note + ownpanel.MSG['usb_found_b'][i] % (tft, 3.5)
            self.assertLessEqual(lines(found), BODY_LINES, (LANGS[i], found))
            foreign = note + ownpanel.MSG['usb_foreign_b'][i] % 'Arco_HMI_factory_firmware.tft'
            self.assertLessEqual(lines(foreign), BODY_LINES, (LANGS[i], foreign))

    def test_the_note_fits_the_step_line(self):
        w, h = own_hmi.SIZES['update']['t_step']
        font = own_hmi.FONTS['update']['t_step']
        for i, t in enumerate(ownpanel.MSG['usb_local']):
            line = t % ('USB-NET-OLD1' + '…')         # the longest folder name usb_find passes
            self.assertTrue(textfit.holds(font, line), LANGS[i])
            self.assertLessEqual(textfit.width(font, line), w - 2, LANGS[i])


if __name__ == '__main__':
    unittest.main()
