# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Display changes of 2026-12-14:

1. An AMS that is connected but not answering (switched off, cable in) is no AMS for printing and loading: the job
   page, the filament page's lock, the tap on the AMS tile and the status icon ask ams_usable(); Home shows its own
   hint after HOME_MUTE_WAIT; the AMS page stays reachable and says "not answering".
2. The job page of a single-colour print names the slot it takes (the rule of arco_ams `_motion`) and its material,
   and says so when the file is sliced for another material.
3. An update package in a folder on the printer whose every component is installed can be deleted from the display:
   only that folder, never a stick, never through a link.

py -m pytest tests/test_display_audit4.py"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownams, ownpages, ownpanel, ownprint, textfit, update      # noqa: E402
from arcoscreen import updatepkg as uu                                                     # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, run, settle                       # noqa: E402

LANGS = ownpanel.LANGS
FONT = textfit.DEFAULT_FONT
COL = own_hmi.PICTURES['colours'][0]
MUTE = dict(AMS_STATE, connected=True, responsive=False)
NOTE_W = ownprint.JOB_NOTE[2] - 8
BODY_W, BODY_LINES = ownprint.BODY_W, ownprint.BODY_LINES


def fills(cmds):
    return [int(c.split(',')[-1]) for c in cmds if c.startswith('cirs ') and ',428,22,' in c]


def flat(text):
    return ' '.join(text.replace('\\r', ' ').replace('\r', ' ').split())


class Clock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.settings.set('lang', 'en')
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.s.state['print_stats'] = {'state': 'standby'}
        self.s.objects = ['extruder', 'arco_ams']
        self.s.ams_obj = 'arco_ams'
        self.s.klippy = 'ready'
        self.clock = Clock()
        patcher = mock.patch.object(ownams, 'clock', self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def text(self, page, obj):
        return self.panel.desired.get((page, obj, 'txt'), '').strip('"')


# ================================================================================ 1. a silent AMS is no AMS
class Job(Base):
    META = {'estimated_time': 600, 'filament_total': 1000.0, 'layer_height': 0.2,
            'filament_colors': ['#FF0000', '#00FF00'], 'filament_type': 'PLA;PETG'}

    def open(self, meta=None):
        self.s.open_job('two.gcode', dict(meta or self.META))
        self.panel.page_detected(own_hmi.PAGES['job'])
        self.s.handle('job:open')
        settle()
        return drain(self.panel) + self.s.job_drawing()

    def note(self, cmds):
        return ' '.join(c for c in cmds if c.startswith('xstr '))

    def test_connected_silent_ams_no_slots_no_map(self):
        self.s.state['arco_ams'] = dict(MUTE)
        cmds = self.open()
        self.assertFalse(self.s.job_multi())
        for n in (1, 2, 3, 4):
            self.assertIn('vis b_m%d,0' % n, cmds)
        self.assertIn('No AMS: prints with the loaded filament', self.note(cmds))
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts(), ['ARCO_AMS_MAP RESET=1'])          # no T<n>=<slot>
        self.assertEqual(len([1 for m, _ in self.s.mr.calls if m == 'printer.print.start']), 1)

    def test_answering_ams_as_before(self):
        self.s.state['arco_ams'] = dict(AMS_STATE)
        cmds = self.open()
        self.assertTrue(self.s.job_multi())
        self.assertIn('vis b_m1,1', cmds)
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts(), ['ARCO_AMS_MAP RESET=1 T0=1 T1=2'])


class FilamentPage(Base):
    def setUp(self):
        super().setUp()
        self.s.state['extruder'] = {'temperature': 215.0, 'target': 220.0}

    def tap(self, action):
        self.panel.page_detected(own_hmi.PAGES['filament'])
        drain(self.panel)
        self.s.handle('fil:' + action)
        settle()
        return drain(self.panel)

    def test_silent_ams_lets_load_and_unload_through(self):
        self.s.state['arco_ams'] = dict(MUTE)
        for action in ('load', 'unload'):
            cmds = self.tap(action)
            self.assertNotIn('t_title.txt="Load with the AMS"', cmds)
            self.assertIn('t_title.txt="Which material?"', cmds, action)
            self.s.handle('confirm:no')
            settle()

    def test_answering_ams_keeps_the_lock(self):
        self.s.state['arco_ams'] = dict(AMS_STATE)
        for action in ('load', 'unload'):
            self.assertIn('t_title.txt="Load with the AMS"', self.tap(action))

    def test_silent_ams_feeds_nothing_along(self):
        self.s.state['arco_ams'] = dict(MUTE)
        self.assertFalse(self.s.ams_feeds())
        self.s.state['arco_ams'] = dict(AMS_STATE)
        self.assertTrue(self.s.ams_feeds())


class TileAndIcon(Base):
    def tile(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)
        self.s.handle('home:ams')
        return drain(self.panel)

    def test_silent_ams_tile_opens_the_filament_page_whose_back_leads_to_the_ams_page(self):
        self.s.state['arco_ams'] = dict(MUTE)
        cmds = self.tile()
        self.assertIn('page filament', cmds)
        self.assertIn('filament.va_from.val=1', cmds)
        self.assertLess(cmds.index('filament.va_from.val=1'), cmds.index('page filament'))

    def test_no_ams_tile_back_goes_home_as_before(self):
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=False, responsive=False)
        cmds = self.tile()
        self.assertIn('filament.va_from.val=0', cmds)
        self.assertIn('page filament', cmds)

    def test_answering_ams_tile_leaves_the_ams_page(self):
        self.s.state['arco_ams'] = dict(AMS_STATE)
        self.assertNotIn('page filament', self.tile())

    def test_icon(self):
        self.s.state['arco_ams'] = dict(MUTE)
        self.s.render_status(force=True)
        self.assertEqual(self.s._last_status[1], self.s.icon('ams_off'))
        self.s.state['arco_ams'] = dict(AMS_STATE)
        self.s.render_status(force=True)
        self.assertEqual(self.s._last_status[1], self.s.icon('ams_on'))


class AmsPage(Base):
    def test_reachable_and_says_not_answering(self):
        self.s.state['arco_ams'] = dict(MUTE)
        self.panel.page_detected(own_hmi.PAGES['ams'])
        self.s.handle('ams:open')
        self.assertIn('t_conn.txt="AMS connected, not answering"', drain(self.panel))
        self.assertEqual(self.panel.current_page, 'ams')

    def test_a_load_there_is_refused_with_the_reason(self):
        self.s.state['arco_ams'] = dict(MUTE)
        self.panel.page_detected(own_hmi.PAGES['ams'])
        self.s.handle('ams:load 1')
        settle()
        self.assertEqual(self.text('confirm', 't_title'), 'AMS connected, not answering')
        self.assertIn('did not answer', flat(self.text('confirm', 't_body')))
        self.assertEqual(self.scripts(), [])


class Home(Base):
    def home(self):
        self.panel.page_detected(own_hmi.PAGES['settings'])
        drain(self.panel)
        self.panel.page_detected(own_hmi.PAGES['home'])
        return drain(self.panel)

    HINT = 'AMS not answering – switched off? Printing works without it.'

    def hint(self):
        """the hint as shown, its host line breaks taken out; '' while hidden"""
        if self.panel.desired.get(('home', 't_noams', 'vis')) != '1':
            return ''
        return flat(self.text('home', 't_noams'))

    def test_hint_only_after_the_wait_and_circles_again_once_it_answers(self):
        self.s.state['arco_ams'] = dict(AMS_STATE, slots=[True, False, True, False], loaded=None)
        self.home()
        self.s.merge({'arco_ams': {'responsive': False}})                  # silent from now on
        cmds = drain(self.panel)
        self.assertNotIn('vis t_noams,1', cmds)
        self.assertEqual(fills(cmds), [COL['dim']] * 4)
        self.clock.t += ownpages.HOME_MUTE_WAIT - 1
        self.s.render_ams_lights(force=False)                             # the poll loop's call on Home
        self.assertNotIn('vis t_noams,1', drain(self.panel))
        self.clock.t += 1
        self.s.render_ams_lights(force=False)
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,1', cmds)
        self.assertEqual(self.hint(), self.HINT)
        self.assertEqual(fills(cmds), [])
        self.assertEqual(self.s.home_ams_look(), 'mute')
        self.s.merge({'arco_ams': {'responsive': True}})
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,0', cmds)
        self.assertEqual(fills(cmds), [COL['ok'], COL['danger'], COL['ok'], COL['danger']])

    def test_the_count_runs_on_another_page_and_restarts_with_klipper(self):
        self.s.state['arco_ams'] = dict(AMS_STATE)
        self.panel.page_detected(own_hmi.PAGES['settings'])
        self.s.merge({'arco_ams': {'responsive': False}})
        self.clock.t += ownpages.HOME_MUTE_WAIT
        self.home()
        self.assertEqual(self.hint(), self.HINT)                           # opened late: at once
        self.s.klippy = 'startup'                                          # a Klipper restart
        self.s.ams_mute_for()
        self.s.klippy = 'ready'
        self.assertEqual(self.s.home_ams_look(), 'unknown')                # counts again from here
        cmds = self.home()
        self.assertEqual(self.hint(), '')
        self.assertEqual(fills(cmds), [COL['dim']] * 4)

    def test_no_cable_says_no_ams_at_once(self):
        self.s.state['arco_ams'] = dict(AMS_STATE, connected=False, responsive=False)
        cmds = self.home()
        self.assertIn('t_noams.txt="No AMS – single-colour printing"', cmds)

    def test_hint_fits_in_six_languages(self):
        w, h = own_hmi.SIZES['home']['t_noams']
        for i, t in enumerate(ownpages.MSG['no_ams_mute']):
            self.assertTrue(textfit.holds(FONT, t), (LANGS[i], t))
            self.assertNotIn(' - ', t)
            self.assertLessEqual(len(textfit.wrap(t, w - 2, FONT).split('\r')), h // 25, LANGS[i])
        self.assertEqual(len(ownpages.MSG['no_ams_mute']), len(LANGS))


# ================================================================================ 2. single colour: slot and material
class Single(Base):
    def open(self, ams, ftype='PETG', mats=None):
        self.s.state['arco_ams'] = dict(AMS_STATE, **ams)
        self.s.settings.set('ams_mat', mats or {})
        meta = {'estimated_time': 600, 'filament_total': 1000.0, 'filament_colors': ['#FF0000']}
        if ftype is not None:
            meta['filament_type'] = ftype
        self.s.open_job('one.gcode', meta)
        return self.s.job_note()

    def test_head_with_known_material(self):
        note = self.open({'loaded': 3, 'filament_present': True}, mats={'3': ['PETG', 250]})
        self.assertEqual(note, 'Single colour: prints with slot 3 (PETG)')
        self.assertEqual(self.s.job_single_slot(), ('head', 3))

    def test_head_without_known_material(self):
        self.assertEqual(self.open({'loaded': 3, 'filament_present': True}),
                         'Single colour: prints with slot 3')

    def test_empty_head_the_slot_on_record_has_filament(self):
        note = self.open({'loaded': 3, 'filament_present': False, 'slots': [True, False, True, False]},
                         mats={'3': ['PETG', 250]})
        self.assertEqual(note, 'Single colour: loads slot 3 (PETG)')

    def test_empty_head_the_slot_on_record_is_empty_slot_1(self):
        note = self.open({'loaded': 3, 'filament_present': False, 'slots': [True, False, False, False]},
                         mats={'1': ['PLA · TPU', 230]}, ftype='PLA')
        self.assertEqual(note, 'Single colour: loads slot 1 (PLA)')
        self.assertEqual(self.open({'loaded': None, 'filament_present': False, 'slots': [False] * 4}),
                         'Single colour: loads slot 1')

    def test_unknown_head_content(self):
        note = self.open({'loaded': None, 'loaded_unknown': True, 'filament_present': True},
                         mats={'1': ['PLA', 230]}, ftype='ABS')
        self.assertEqual(self.s.job_single_slot(), ('unknown', 0))
        self.assertIn('unknown slot', note)
        self.assertNotIn('sliced for', note)

    def test_head_sensor_not_known(self):
        self.assertEqual(self.open({'loaded': 2, 'filament_present': None}),
                         'Single colour: prints with the loaded filament')

    def test_mismatch_line(self):
        note = self.open({'loaded': 3, 'filament_present': True}, mats={'3': ['PLA · TPU', 230]}, ftype='PETG')
        self.assertEqual(note, 'Single colour: prints with slot 3 (PLA)\r'
                               'The file is sliced for PETG – check the loaded filament.')

    def test_no_mismatch_when_the_slot_names_it_or_case_differs(self):
        note = self.open({'loaded': 1, 'filament_present': True}, mats={'1': ['ABS · ASA · PA', 270]}, ftype='asa')
        self.assertEqual(note, 'Single colour: prints with slot 1 (ABS)')

    def test_unknown_sides_are_no_guess(self):
        for mats, ftype in (({}, 'PETG'),                                   # slot material not known
                            ({'3': ['PLA', 230]}, None),                     # the file names none
                            ({'3': ['PLA', 230]}, ''),
                            ({'3': ['PLA', 230]}, 'PLA-CF'),                 # no class for it on the buttons
                            ({'3': ['PLA', 0]}, 'PETG')):                    # answered with no temperature
            note = self.open({'loaded': 3, 'filament_present': True}, mats=mats, ftype=ftype)
            self.assertNotIn('sliced for', note, (mats, ftype))

    def test_silent_ams_keeps_the_no_ams_note(self):
        self.assertEqual(self.open({'responsive': False, 'loaded': 3, 'filament_present': True},
                                   mats={'3': ['PLA', 230]}),
                         'No AMS: prints with the loaded filament')

    def test_drawn_in_the_note_place(self):
        self.open({'loaded': 3, 'filament_present': True}, mats={'3': ['PLA', 230]})
        self.panel.page_detected(own_hmi.PAGES['job'])
        cmds = self.s.job_drawing()
        self.assertTrue(any('prints with slot 3 (PLA)' in c for c in cmds if c.startswith('xstr ')))
        self.assertTrue(any('sliced for PETG' in c for c in cmds if c.startswith('xstr ')))

    def test_texts_six_languages_and_fit(self):
        keys = ('j_s_head', 'j_s_load', 'j_s_unknown', 'j_s_diff')
        for key in keys:
            texts = ownprint.MSG[key]
            self.assertEqual(len(texts), len(LANGS), key)
            for i, t in enumerate(texts):
                self.assertTrue(textfit.holds(FONT, t), (key, LANGS[i]))
                self.assertNotIn(' - ', t)
        lim = ownprint.JOB_NOTE_LINES
        for i in range(len(LANGS)):
            m = ownprint.MSG
            for key in ('j_s_head', 'j_s_load'):
                first = m[key][i] % '4 (ABS)'
                both = first + '\r' + m['j_s_diff'][i] % 'PETG'
                self.assertLessEqual(len(textfit.wrap(both, NOTE_W, FONT).split('\r')), lim, (key, LANGS[i]))
            self.assertLessEqual(len(textfit.wrap(m['j_s_unknown'][i], NOTE_W, FONT).split('\r')), lim, LANGS[i])

    def test_a_long_material_gives_way_in_every_language(self):
        """the owner's buttons allow 24 characters: the note keeps to its lines, the bracket goes first"""
        long_name = 'PLAPLUSSILKMATTEGLOWWOOD'
        for lang in LANGS:
            self.s.settings.set('lang', lang)
            note = self.open({'loaded': 3, 'filament_present': True}, mats={'3': [long_name, 230]}, ftype='PETG')
            self.assertLessEqual(len(textfit.wrap(note, NOTE_W, FONT).split('\r')), ownprint.JOB_NOTE_LINES, lang)


# ================================================================================ 3. a package left on the printer
def manifest(version):
    return {'components': [{'id': 'unbound', 'name': 'Unbound kit', 'version': version,
                            'file': 'unbound-%s.tar.gz' % version}]}


class LeftPackage(Base):
    def setUp(self):
        super().setUp()
        self.gcodes = os.path.abspath(self.s.gcodes)
        os.makedirs(self.gcodes, exist_ok=True)
        self.mounts()
        patcher = mock.patch.object(uu, 'installed_versions', lambda mock_=None: {'unbound': '1.0.8'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def mounts(self, *names):
        path = os.path.join(self.tmp, 'mounts')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('/dev/mmcblk0p2 / ext4 rw 0 0\n')
            for name in names:
                point = os.path.join(self.gcodes, name)
                os.makedirs(point, exist_ok=True)
                f.write('/dev/sda1 %s vfat rw 0 0\n' % point)
        self.s.mounts_file = path

    def package(self, top, version='1.0.8', sub=uu.PKG_SUBDIR):
        pkg = os.path.join(self.gcodes, top, sub)
        os.makedirs(pkg, exist_ok=True)
        with open(os.path.join(pkg, 'manifest.json'), 'w') as f:
            json.dump(manifest(version), f)
        with open(os.path.join(pkg, 'unbound-%s.tar.gz' % version), 'wb') as f:
            f.write(b'x')
        return pkg

    def wait(self):
        async def idle():
            for _ in range(40):
                busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
                if not busy:
                    return
                await asyncio.wait(busy, timeout=0.25)
        run(idle())

    def tap(self):
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()

    def title(self):
        return self.text('confirm', 't_title')

    def yes(self):
        self.s.handle('confirm:yes')
        self.wait()

    def test_asked_for_a_folder_and_yes_deletes_exactly_that_folder(self):
        pkg = self.package('USB-NET')
        keep = os.path.join(self.gcodes, 'USB-NET', 'boat.gcode')
        with open(keep, 'w') as f:
            f.write('G28\n')
        self.tap()
        self.assertEqual(self.title(), 'Delete the old package?')
        self.assertIn('USB-NET/UNBOUND-UPDATE', flat(self.text('confirm', 't_body')))
        self.assertEqual(self.text('confirm', 'b_yes'), 'Delete')
        self.yes()
        self.assertFalse(os.path.exists(pkg))
        self.assertTrue(os.path.isfile(keep))                    # the folder around it is not empty: it stays
        self.assertEqual(self.title(), 'Package deleted')

    def test_an_empty_usb_folder_left_goes_too(self):
        self.package('USB-NET')
        self.tap()
        self.yes()
        self.assertFalse(os.path.exists(os.path.join(self.gcodes, 'USB-NET')))
        self.assertTrue(os.path.isdir(self.gcodes))

    def test_no_tap_deletes_nothing(self):
        pkg = self.package('USB-NET')
        self.tap()
        self.assertEqual(self.title(), 'Delete the old package?')
        self.s.handle('confirm:no')
        self.wait()
        self.assertTrue(os.path.isfile(os.path.join(pkg, 'manifest.json')))
        self.assertEqual(self.panel.current_page, 'update')

    def test_not_asked_when_something_is_newer(self):
        self.package('USB-NET', '1.0.9')
        self.tap()
        self.assertEqual(self.panel.current_page, 'update')
        self.assertNotEqual(self.title(), 'Delete the old package?')

    def test_never_for_a_stick(self):
        self.mounts('USB')
        pkg = self.package('USB')
        self.tap()
        self.assertEqual(self.panel.current_page, 'update')
        self.assertNotEqual(self.title(), 'Delete the old package?')
        with self.assertRaises(update.PkgRefused):
            self.s.update_local_check(pkg)
        with self.assertRaises(update.PkgRefused):
            self.s.update_local_remove(pkg)
        self.assertTrue(os.path.isdir(pkg))

    def test_the_usb_folder_itself_and_places_outside_are_refused(self):
        top = os.path.join(self.gcodes, 'USB-NET')
        self.package('USB-NET', sub='.')
        outside = os.path.join(self.gcodes, 'other', 'UNBOUND-UPDATE')
        os.makedirs(outside)
        with open(os.path.join(outside, 'manifest.json'), 'w') as f:
            f.write('{}')
        for path in (top, outside, self.gcodes, os.path.join(self.gcodes, 'USB-NET', '..', 'other', 'UNBOUND-UPDATE')):
            with self.assertRaises(update.PkgRefused, msg=path):
                self.s.update_local_check(path)
        self.assertTrue(os.path.isdir(outside))

    def test_a_mount_point_on_the_way_is_refused(self):
        pkg = self.package('USB-NET')
        real = os.path.ismount
        with mock.patch.object(os.path, 'ismount', lambda p: p.endswith('UNBOUND-UPDATE') or real(p)):
            with self.assertRaises(update.PkgRefused):
                self.s.update_local_remove(pkg)
        self.assertTrue(os.path.isdir(pkg))

    def test_a_symbolic_link_out_of_the_gcodes_folder_is_refused(self):
        elsewhere = os.path.join(self.tmp, 'elsewhere', 'UNBOUND-UPDATE')
        os.makedirs(elsewhere)
        with open(os.path.join(elsewhere, 'manifest.json'), 'w') as f:
            json.dump(manifest('1.0.8'), f)
        os.makedirs(os.path.join(self.gcodes, 'USB-NET'))
        link = os.path.join(self.gcodes, 'USB-NET', 'UNBOUND-UPDATE')
        try:
            os.symlink(elsewhere, link, target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            self.skipTest('no symbolic links here: %s' % e)
        with self.assertRaises(update.PkgRefused):
            self.s.update_local_check(link)
        with self.assertRaises(update.PkgRefused):
            self.s.update_local_remove(link)
        self.assertTrue(os.path.isfile(os.path.join(elsewhere, 'manifest.json')))

    def test_a_failure_shows_the_reason(self):
        pkg = self.package('USB-NET')
        self.tap()

        def boom(path, *a, **kw):
            raise PermissionError(13, 'Permission denied', path)
        with mock.patch.object(update.shutil, 'rmtree', boom):
            self.yes()
        self.assertEqual(self.title(), 'Not deleted')
        self.assertIn('Permission denied', flat(self.text('confirm', 't_body')))
        self.assertTrue(os.path.isdir(pkg))

    def test_a_link_made_after_the_question_is_refused_with_its_text(self):
        pkg = self.package('USB-NET')
        self.tap()
        with mock.patch.object(update.UpdateMixin, 'update_local_check',
                               side_effect=update.PkgRefused('now a link')):
            self.yes()
        self.assertEqual(self.title(), 'Not deleted')
        self.assertIn('not deleted', flat(self.text('confirm', 't_body')))
        self.assertTrue(os.path.isdir(pkg))

    def test_texts_six_languages_and_fit(self):
        fit = self.panel.fitter
        for key in ('up_del_t', 'up_del_done_t', 'up_del_fail_t'):
            for i, t in enumerate(update.MSG[key]):
                font, _ = fit.font_for('confirm', 't_title', t)
                self.assertTrue(textfit.holds(font, t), (key, LANGS[i]))
                self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2,
                                     (key, LANGS[i]))
        for i, t in enumerate(update.MSG['up_del_yes']):
            font, _ = fit.font_for('confirm', 'b_yes', t)
            self.assertTrue(textfit.holds(font, t), LANGS[i])
            self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['b_yes'][0] - 2, LANGS[i])
        name = self.s.update_local_name(os.path.join(self.gcodes, 'USB-NETWORK-COPY', 'UNBOUND-UPDATE-1.0.10'))
        for key in ('up_del_b', 'up_del_no_b'):
            self.assertEqual(len(update.MSG[key]), len(LANGS))
            for i, t in enumerate(update.MSG[key]):
                body = t % name if '%s' in t else t
                self.assertTrue(textfit.holds(FONT, body), (key, LANGS[i]))
                self.assertLessEqual(len(textfit.wrap(body, BODY_W, FONT).split('\r')), BODY_LINES, (key, LANGS[i]))

    def test_a_long_folder_name_keeps_to_one_line(self):
        name = self.s.update_local_name(os.path.join(self.gcodes, 'USB-' + 'X' * 60, 'UNBOUND-UPDATE'))
        self.assertTrue(name.startswith('…'))
        self.assertTrue(name.endswith('/UNBOUND-UPDATE'))
        self.assertLessEqual(textfit.width(FONT, name), BODY_W)


if __name__ == '__main__':
    unittest.main()
