"""Offline tests for the USB update package on the panel (arcoscreen/update.py, page `update`) and the plan it gets
from arcoscreen/updatepkg.py.   py tests/test_update.py"""
import asyncio
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, update                                   # noqa: E402
from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_ownpanel import drain, fake_tft, make_screen, run              # noqa: E402

CHECK = own_hmi.PICTURES['maint_base']       # theme 0: check box off +8, on +9

MANIFEST = {'package': '2026.11', 'components': [
    {'id': 'unbound', 'name': 'Unbound (Host)', 'version': '1.4.0', 'file': 'unbound-1.4.0.tar.gz', 'order': 1,
     'requires': {}},
    {'id': 'display', 'name': 'Display', 'version': '2.3.0', 'file': 'arco-unbound-2.3.0.tft', 'order': 2,
     'requires': {'unbound': '>=1.4.0'}},
    {'id': 'ams', 'name': 'AMS', 'version': '25400', 'file': 'USER:FW_Arco-AMS_*.bin', 'order': 3,
     'requires': {'unbound': '>=1.3.0', 'display': '>=2.0.0'}}]}


class Base(unittest.TestCase):
    INSTALLED = {'unbound': '1.4.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.flashed = []
        self.bauds = []
        self.s, self.panel, _, self.uart = make_screen(
            self.tmp, flasher=lambda port, path, prog, upload_baud=None: (self.flashed.append(path),
                                                                          self.bauds.append(upload_baud)))
        self.s.settings.set('lang', 'de')
        self.pkg = os.path.join(self.tmp, 'gcodes', 'USB', uu.PKG_SUBDIR)
        os.makedirs(self.pkg)
        self.write_manifest(MANIFEST)
        fake_tft(os.path.join(self.pkg, 'arco-unbound-2.3.0.tft'))
        for name in ('unbound-1.4.0.tar.gz', 'unbound-install.sh', 'FW_Arco-AMS_test.bin'):
            with open(os.path.join(self.pkg, name), 'wb') as f:
                f.write(b'x')
        self.ran = []                        # (component, dry) of every installer call
        self.rc = {}                         # component -> return code of its installer
        self.seen = {}                       # component -> what the page showed while its installer ran
        self.verified = []
        self.pending = []
        self.marker = os.path.join(self.tmp, 'display.version')
        self.ams_why = None                  # what updatepkg.ams_check finds (None: tool and firmware fine)

        def installer(cid):
            def install(c, pkgdir, dry):
                self.ran.append((cid, dry))
                self.seen[cid] = self.snapshot()
                self.seen[cid]['notice'] = self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"')
                return self.rc.get(cid, 0)
            return install
        for target, attr, new in (
                (uu, 'installed_versions', lambda mock_=None: dict(self.INSTALLED)),
                (uu, 'INSTALL', {cid: installer(cid) for cid in ('unbound', 'display', 'ams')}),
                (uu, 'verify_component', lambda cid, want: (self.verified.append(cid), True)[1]),
                (uu, 'save_pending', lambda pkgdir, rest, dry: self.pending.append(list(rest))),
                (uu, 'DISPLAY_MARKER', self.marker),
                (uu, 'ams_check', lambda path, version, resume=False: self.ams_why),
                (uu, 'AMS_PENDING', os.path.join(self.tmp, 'ams-update.json')),
                # a run drops the steps saved for after a restart (update_run): never the real file in ~
                (uu, 'PENDING', os.path.join(self.tmp, 'pending.json')),
                (update, 'PANEL_BOOT', 0)):      # no waiting for a panel that is not there
            patcher = mock.patch.object(target, attr, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_manifest(self, manifest):
        with open(os.path.join(self.pkg, 'manifest.json'), 'w') as f:
            json.dump(manifest, f)

    def wait(self):
        async def idle():                    # executor round trips: wait for what the event started, not a fixed time
            for _ in range(40):
                busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
                if not busy:
                    return
                await asyncio.wait(busy, timeout=0.25)
            self.fail('still busy: %r' % busy)
        run(idle())

    def open(self):
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()
        self.s.handle('update:open')         # the page's preinit
        self.wait()

    def get(self, obj, attr='txt', page='update'):
        return self.panel.desired[(page, obj, attr)].strip('"').replace('\\r', '\r')      # sent as \r

    def ticked(self, n):
        return {CHECK + 8: False, CHECK + 9: True}[int(self.get('p_chk%d' % n, 'pic'))]

    def colour(self, obj):
        want = int(self.get(obj, 'pco'))
        return [k for k in ('text', 'muted', 'ok', 'accent_hi') if self.s.colour(k) == want][0]

    def snapshot(self):
        keys = ['t_step', 't_pct'] + ['t_st%d' % n for n in (1, 2, 3)]
        out = {k: self.get(k) for k in keys}
        out.update(page=self.panel.current_page, bar=self.get('j_prog', 'val'), bar_vis=self.get('j_prog', 'vis'),
                   buttons=(self.get('b_all', 'vis'), self.get('b_go', 'vis')),
                   ticks=[self.ticked(n) for n in (1, 2, 3)])
        return out

    def body(self):
        return self.get('t_body', page='confirm')

    def title(self):
        return self.get('t_title', page='confirm')

    def go(self):
        self.s.handle('update:go')
        self.wait()

    def tap(self, *rows):
        for n in rows:
            self.s.handle('update:row %d' % n)
        self.wait()

    def yes(self):
        self.s.handle('confirm:yes')
        self.wait()


class Page(Base):
    def test_rows_show_versions_state_and_what_has_an_update_is_ticked(self):
        self.open()
        self.assertEqual(self.panel.current_page, 'update')
        self.assertEqual([self.get('t_nm%d' % n) for n in (1, 2, 3)], ['Unbound (Host)', 'Display', 'AMS'])
        self.assertEqual([self.get('t_ver%d' % n) for n in (1, 2, 3)],
                         ['1.4.0 → 1.4.0', '2.0.0 → 2.3.0', '25328 → 25400'])
        self.assertEqual([self.get('t_st%d' % n) for n in (1, 2, 3)],
                         ['aktuell', 'Update verfügbar', 'Update verfügbar'])
        self.assertEqual([self.colour('t_st%d' % n) for n in (1, 2, 3)], ['ok', 'accent_hi', 'accent_hi'])
        self.assertEqual([self.ticked(n) for n in (1, 2, 3)], [False, True, True])
        self.assertEqual(self.s.up_sel, {'display', 'ams'})
        self.assertEqual(self.get('t_step'), '2 ausgewählt · wird nacheinander installiert')
        self.assertEqual(self.get('t_nm1', 'font'), '8')              # the Latin label font

    def test_unused_row_progress_bar_and_buttons(self):
        self.open()
        self.assertEqual([self.get('p_chk%d' % n, 'vis') for n in (1, 2, 3, 4)], ['1', '1', '1', '0'])
        self.assertEqual([self.get('t_%s4' % k) for k in ('nm', 'ver', 'st')], ['', '', ''])
        self.assertEqual(self.get('j_prog', 'vis'), '0')
        self.assertEqual((self.get('b_all', 'vis'), self.get('b_go', 'vis')), ('1', '1'))
        self.assertEqual(self.get('t_pct'), '')

    def test_tap_toggles_a_row(self):
        self.open()
        self.tap(3)
        self.assertEqual([self.ticked(n) for n in (1, 2, 3)], [False, True, False])
        self.assertEqual(self.get('t_step'), '1 ausgewählt · wird nacheinander installiert')
        self.tap(1)
        self.assertEqual(self.s.up_sel, {'unbound', 'display'})
        self.tap(4, 9)                       # an empty row, a row that is not there
        self.assertEqual(self.s.up_sel, {'unbound', 'display'})

    def test_all_and_none(self):
        self.open()
        self.tap(3)
        self.s.handle('update:all')
        self.assertEqual([self.ticked(n) for n in (1, 2, 3)], [False, True, True])     # the kit is up to date
        self.s.handle('update:all')
        self.assertEqual(self.s.up_sel, set())
        self.assertEqual(self.get('t_step'), '0 ausgewählt · wird nacheinander installiert')
        self.tap(1)                                          # a row ticked by hand: "all" ticks what it ticks
        self.s.handle('update:all')
        self.assertEqual(self.s.up_sel, {'display', 'ams'})

    def test_all_leaves_an_older_kit_and_an_up_to_date_row_alone(self):
        """2026-11-27: "all" ticked every row with a file; an older kit always failed and nothing after it ran"""
        self.INSTALLED = {'unbound': '1.5.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25328'}
        self.open()
        self.assertEqual([self.get('t_st%d' % n) for n in (1, 2, 3)],
                         ['Paket ist älter', 'aktuell', 'Update verfügbar'])
        self.assertEqual(self.s.up_sel, {'ams'})
        self.s.handle('update:all')
        self.assertEqual(self.s.up_sel, set())               # all that it ticks was ticked: none
        self.s.handle('update:all')
        self.assertEqual(self.s.up_sel, {'ams'})
        self.assertEqual([self.ticked(n) for n in (1, 2, 3)], [False, False, True])

    def test_an_older_kit_cannot_be_ticked_the_others_can(self):
        self.INSTALLED = {'unbound': '1.5.0', 'display': '2.5.0', 'ams': 'V-H18-I18-F25400'}
        self.open()
        self.assertEqual(self.s.up_sel, set())
        self.tap(1)
        self.assertEqual(self.s.up_sel, set())               # an older kit: the installer refuses it anyway
        self.assertFalse(self.ticked(1))
        self.assertEqual(self.colour('t_nm1'), 'muted')
        self.tap(2, 3)                                       # an older display, an AMS at its version: by hand
        self.assertEqual(self.s.up_sel, {'display', 'ams'})
        self.assertEqual(self.colour('t_nm2'), 'text')

    def test_the_same_kit_can_still_be_ticked_by_hand(self):
        self.open()                                          # 1.4.0 installed, 1.4.0 in the package
        self.tap(1)
        self.assertIn('unbound', self.s.up_sel)

    def test_missing_file_is_shown_and_cannot_be_ticked(self):
        os.remove(os.path.join(self.pkg, 'FW_Arco-AMS_test.bin'))     # the user's own AMS firmware is not there
        self.open()
        self.assertFalse(self.ticked(3))
        self.assertEqual(self.get('t_st3'), 'eigene Datei nötig:\rFW_Arco-AMS_*.bin')
        self.assertEqual((self.colour('t_st3'), self.colour('t_nm3'), self.colour('t_nm2')),
                         ('muted', 'muted', 'text'))
        self.tap(3)
        self.assertEqual(self.s.up_sel, {'display'})
        self.s.handle('update:all')
        self.s.handle('update:all')
        self.assertEqual(self.s.up_sel, {'display'})

    def test_a_missing_user_file_names_the_file_to_add(self):
        """the AMS firmware is the owner's own and never in a package: not "file missing" (2026-11-27)"""
        os.remove(os.path.join(self.pkg, 'FW_Arco-AMS_test.bin'))
        for lang, want in (('de', 'eigene Datei nötig:\rFW_Arco-AMS_*.bin'),
                           ('en', 'own file needed:\rFW_Arco-AMS_*.bin')):
            self.s.settings.set('lang', lang)
            self.open()
            self.assertEqual(self.get('t_st3'), want)
            self.assertEqual(self.colour('t_st3'), 'muted')
        os.remove(os.path.join(self.pkg, 'arco-unbound-2.3.0.tft'))       # a package file keeps its own text
        self.open()
        self.assertEqual(self.get('t_st2'), 'file missing on the stick')

    def test_name_in_another_script_gets_the_general_font(self):
        m = json.loads(json.dumps(MANIFEST))
        m['components'][1]['name'] = '显示屏'
        self.write_manifest(m)
        self.open()
        self.assertEqual((self.get('t_nm1', 'font'), self.get('t_nm2', 'font')), ('8', '4'))

    def test_back_goes_to_the_system_page(self):
        self.open()
        drain(self.panel)
        self.s.handle('update:back')
        self.assertIn('page system', drain(self.panel))

    def test_the_page_coming_back_is_filled_again(self):
        self.open()
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.panel.page_detected(own_hmi.PAGES['update'])
        drain(self.panel)                    # the panel's preinit wiped the texts; they were pushed on entry
        self.s.handle('update:open')
        self.assertEqual(self.get('t_nm2'), 'Display')
        self.assertEqual(self.s.up_sel, {'display', 'ams'})           # the selection is kept

    def test_bad_manifest_is_refused(self):
        with open(os.path.join(self.pkg, 'manifest.json'), 'w') as f:
            f.write('{"components": [{"id": "display"}]}')
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()
        self.assertEqual(self.title(), 'Update-Paket unbrauchbar')
        self.assertIsNone(self.s.pending)

    def test_without_a_package_the_single_tft_way_stays(self):
        os.remove(os.path.join(self.pkg, 'manifest.json'))
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()
        self.assertEqual(self.title(), 'Display aktualisieren?')
        self.assertIn('arco-unbound-2.3.0.tft', self.body())


class SingleTft(Base):
    """System -> USB without a package: one .tft. Only the kit's own display firmware gets the plain question; any
    other (the factory one, which fits format and resolution too) a warning (2026-11-27)"""

    def setUp(self):
        super().setUp()
        self.usb = os.path.dirname(self.pkg)
        for name in os.listdir(self.pkg):
            os.remove(os.path.join(self.pkg, name))
        os.rmdir(self.pkg)
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw)
        self.kit = os.path.join(fw, 'arco-unbound.tft')
        fake_tft(self.kit, size=8192)
        with open(self.kit, 'r+b') as f:                     # content of its own, beyond the header
            f.seek(100)
            f.write(b'kit display firmware')
        self.s.FW_DIR = fw

    def put(self, name, like_kit=False):
        path = os.path.join(self.usb, name)
        if like_kit:
            with open(self.kit, 'rb') as src, open(path, 'wb') as dst:
                dst.write(src.read())
        else:
            fake_tft(path, size=8192)
        return path

    def usb_tap(self):
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.s.handle('system:usb')
        self.wait()

    def test_a_foreign_tft_gets_the_warning_and_no_flashes_nothing(self):
        self.put('Arco_HMI_factory.tft')
        self.usb_tap()
        self.assertEqual(self.title(), 'Fremde Display-Firmware')
        self.assertTrue(self.body().startswith('Arco_HMI_factory.tft\rDas ist nicht die Display-Firmware'))
        self.assertEqual(self.get('p_worm', 'vis', page='confirm'), '1')
        self.assertEqual(self.get('b_yes', page='confirm'), 'Trotzdem flashen')
        self.assertEqual(self.get('b_no', page='confirm'), 'Abbrechen')
        self.s.handle('confirm:no')
        self.wait()
        self.assertEqual(self.flashed, [])
        self.assertIsNone(self.s.pending)

    def test_a_foreign_tft_can_still_be_flashed_on_purpose(self):
        path = self.put('Arco_HMI_factory.tft')
        self.usb_tap()
        self.yes()
        self.assertEqual(self.flashed, [path])

    def test_the_kits_own_file_under_another_name_gets_the_question(self):
        path = self.put('display.tft', like_kit=True)
        self.usb_tap()
        self.assertEqual(self.title(), 'Display aktualisieren?')
        self.yes()
        self.assertEqual(self.flashed, [path])

    def test_a_package_display_file_gets_the_question(self):
        self.put('arco-unbound-display-0.6.10.tft')
        self.usb_tap()
        self.assertEqual(self.title(), 'Display aktualisieren?')
        self.assertIn('arco-unbound-display-0.6.10.tft', self.body())

    def test_the_kits_name_comes_before_any_other_arco_file(self):
        newer = self.put('Arco_factory.tft')
        ours = self.put('arco-unbound-display-0.6.10.tft')
        os.utime(ours, (1, 1))                               # older than the factory file
        os.utime(newer, None)
        self.assertEqual(self.s.usb_find()['tft'], ours)


class Plan(Base):
    def test_nothing_selected(self):
        self.open()
        self.tap(2, 3)
        self.go()
        self.assertEqual(self.title(), 'Nichts ausgewählt')
        self.assertIsNone(self.s.pending)

    def test_ams_is_on_by_default(self):
        """on for everyone since 2026-11-14 (after the abort test on a real AMS)"""
        self.assertTrue(update.AMS_DEFAULT)
        self.open()
        self.go()
        self.assertEqual(self.title(), 'Nacheinander installieren?')

    def test_ams_can_be_switched_off(self):
        self.s.settings.set(update.AMS_SETTING, False)
        self.open()
        self.go()
        self.assertEqual(self.title(), 'AMS-Update ausgeschaltet')
        self.assertIsNone(self.s.pending)
        self.assertEqual((self.ran, self.flashed), ([], []))

    def test_one_component_is_a_plain_question(self):
        self.open()
        self.tap(3)                          # AMS off: only the display is left
        self.go()
        self.assertEqual(self.title(), 'Installieren?')
        self.assertEqual(self.body(), '1. Display  2.0.0 → 2.3.0')

    def test_several_are_always_one_after_the_other_and_what_is_needed_comes_along(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.open()
        self.tap(3, 1)                       # AMS off; host off: the display needs it and brings it back
        self.assertEqual(self.s.up_sel, {'display'})
        self.go()
        self.assertEqual(self.title(), 'Nacheinander installieren?')
        self.assertEqual(self.body().split('\r'), ['1. Unbound (Host)  1.2.0 → 1.4.0 *', '2. Display  2.0.0 → 2.3.0',
                                                   '* wird dafür benötigt'])
        self.assertIsNotNone(self.s.pending)

    def test_no_goes_back_to_the_update_page_with_the_selection(self):
        self.open()
        self.tap(3)
        self.go()
        drain(self.panel)
        self.s.handle('confirm:no')
        self.assertIn('page update', drain(self.panel))
        self.s.handle('update:open')
        self.assertEqual([self.ticked(n) for n in (1, 2, 3)], [False, True, False])

    def test_blocked_plan_names_what_is_missing(self):
        m = json.loads(json.dumps(MANIFEST))
        m['components'][1]['requires'] = {'unbound': '>=9.0.0'}
        self.write_manifest(m)
        self.open()
        self.tap(3)
        self.go()
        self.assertEqual(self.title(), 'So nicht möglich')
        self.assertIn('Display braucht Unbound (Host) >=9.0.0.', self.body())
        self.assertIsNone(self.s.pending)

    def test_refused_while_printing(self):
        self.open()
        self.tap(3)
        self.s.state['print_stats'] = {'state': 'printing'}
        self.go()
        self.assertEqual(self.title(), 'Gerade nicht möglich')


class Install(Base):
    def test_display_only(self):
        self.open()
        self.tap(3)                          # AMS off
        self.go()
        self.yes()
        self.assertEqual(self.flashed, [os.path.join(self.pkg, 'arco-unbound-2.3.0.tft')])
        self.assertEqual(self.bauds, [None])             # the flasher's own choice: 230400, falling back to 115200
        self.assertEqual(self.uart.events, ['close', 'open'])
        with open(self.marker) as f:
            self.assertEqual(f.read(), '2.3.0')
        self.assertEqual(self.ran, [])       # the display step is arcoscreen's own flasher, not the command line's
        self.assertEqual(self.title(), 'Update abgeschlossen')
        self.assertEqual(self.s.confirm_back, 'system')
        self.assertIsNone(self.s.up_run)

    def test_the_page_shows_the_running_step(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.s.settings.set(update.AMS_SETTING, True)
        m = json.loads(json.dumps(MANIFEST))
        m['components'][0]['reboot'] = False             # no restart in between here: three steps in one go
        self.write_manifest(m)
        self.open()
        self.go()
        drain(self.panel)
        self.yes()
        first, last = self.seen['unbound'], self.seen['ams']
        self.assertEqual(first['page'], 'update')
        self.assertEqual((first['t_step'], first['t_pct'], first['bar'], first['bar_vis']),
                         ('1 / 3 · Unbound (Host)', '0 %', '0', '1'))
        self.assertEqual([first['t_st%d' % n] for n in (1, 2, 3)], ['wird installiert …', 'wartet', 'wartet'])
        self.assertEqual(first['buttons'], ('0', '0'))
        self.assertEqual(first['ticks'], [True, True, True])
        self.assertEqual((last['t_step'], last['t_pct'], last['bar']), ('3 / 3 · AMS', '60 %', '60'))   # 2 of 3: 66 %
        self.assertEqual([last['t_st%d' % n] for n in (1, 2, 3)], ['fertig', 'fertig', 'wird installiert …'])
        out = drain(self.panel)
        bg = self.s.colour('bg')             # the hidden buttons' shapes are painted over
        self.assertIn('fill 70,410,174,64,%d' % bg, out)
        self.assertIn('fill 520,410,274,64,%d' % bg, out)
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_nothing_can_be_changed_while_it_runs(self):
        self.open()
        self.s.up_run = {'ordered': ['display'], 'done': 0}
        drain(self.panel)
        self.tap(2)
        self.s.handle('update:all')
        self.s.handle('update:back')
        self.s.handle('update:go')
        self.assertEqual(self.s.up_sel, {'display', 'ams'})
        self.assertFalse([c for c in drain(self.panel) if c.startswith('page ')])

    def test_host_first_then_restart_question_and_the_rest_is_saved(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        m = json.loads(json.dumps(MANIFEST))
        m['components'][0]['reboot'] = True
        self.write_manifest(m)
        self.open()
        self.tap(3)
        self.assertEqual(self.s.up_sel, {'unbound', 'display'})
        self.go()
        self.yes()
        self.assertEqual(self.ran, [('unbound', False)])
        self.assertEqual(self.verified, ['unbound'])
        self.assertEqual(self.pending, [['display']])
        self.assertEqual(self.flashed, [])   # not before the restart
        self.assertEqual(self.title(), 'Neustart nötig')
        self.yes()
        self.assertIn('machine.reboot', [m for m, _ in self.s.mr.calls])

    def test_a_failed_step_stops_everything_after_it(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.rc['unbound'] = 1
        self.open()
        self.tap(3)
        self.go()
        self.yes()
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Unbound (Host)', self.body())
        self.assertEqual((self.flashed, self.pending, self.verified), ([], [], []))
        self.assertIsNone(self.s.up_run)

    def test_failed_display_flash_writes_no_marker(self):
        def broken(port, path, prog, upload_baud=None):
            raise RuntimeError('no answer from the panel')
        self.s.flasher = broken
        self.open()
        self.tap(3)
        self.go()
        self.yes()
        self.assertEqual(self.title(), 'Display-Update fehlgeschlagen')
        self.assertFalse(os.path.exists(self.marker))

    def test_ams_runs_last_once_it_is_unlocked(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.open()
        self.go()
        self.assertEqual(self.title(), 'Nacheinander installieren?')
        self.assertEqual(self.body().split('\r')[:2], ['1. Display  2.0.0 → 2.3.0', '2. AMS  25328 → 25400'])
        self.yes()
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.ran, [('ams', False)])
        self.assertEqual(self.verified, ['ams'])
        self.assertEqual((self.seen['ams']['t_step'], self.seen['ams']['t_pct']), ('2 / 2 · AMS', '40 %'))
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_the_ams_step_says_not_to_switch_off(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.open()
        self.go()
        self.yes()
        self.assertEqual(self.seen['ams']['notice'], 'AMS wird aktualisiert')
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_an_unknown_ams_firmware_is_refused_before_the_ams_is_touched(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.ams_why = 'unknown'
        self.open()
        self.go()
        self.yes()
        self.assertNotIn(('ams', False), self.ran)
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Unbekannte AMS-Firmware-Datei.', self.body())

    def test_a_changed_updater_is_refused(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.ams_why = 'tool'
        self.open()
        self.go()
        self.yes()
        self.assertNotIn(('ams', False), self.ran)
        self.assertIn('AMS-Updater fehlt oder ist verändert.', self.body())

    def test_host_alone_still_asks_for_the_restart(self):
        """the new kit only works after a restart (guards, Klipper extras, arcoscreen itself), also as the last step"""
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25400'}
        self.open()
        self.assertEqual(self.s.up_sel, {'unbound'})
        self.go()
        self.yes()
        self.assertEqual((self.ran, self.verified, self.pending), ([('unbound', False)], ['unbound'], []))
        self.assertEqual(self.title(), 'Neustart nötig')
        self.assertIn('wirksam', self.body())
        self.yes()
        self.assertIn('machine.reboot', [m for m, _ in self.s.mr.calls])


class Resume(Base):
    """after the restart: arcoscreen offers the saved steps itself, once, on the first Home"""

    def setUp(self):
        super().setUp()
        self.pend = os.path.join(self.tmp, 'pending.json')
        for target, attr, new in ((uu, 'PENDING', self.pend), (update, 'RESUME_WAIT', 0)):
            patcher = mock.patch.object(target, attr, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, package, remaining):
        with open(self.pend, 'w') as f:
            json.dump({'package': package, 'remaining': remaining}, f)

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.wait()

    def test_the_rest_is_offered_and_installed(self):
        self.save(self.pkg, ['display'])
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Display  2.0.0 → 2.3.0')
        self.assertTrue(os.path.exists(self.pend))           # kept until the owner has answered (2026-11-27)
        self.yes()
        self.assertFalse(os.path.exists(self.pend))
        self.assertEqual(len(self.flashed), 1)
        with open(self.marker) as f:
            self.assertEqual(f.read(), '2.3.0')
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_kept_when_another_dialog_replaces_the_question_and_asked_at_the_next_start(self):
        """Klipper reporting a problem right after the restart put its own dialog over the question; the steps were
        dropped before it was asked and lost for good (2026-11-27)"""
        self.save(self.pkg, ['display'])
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.s.confirm('Klipper', 'MCU error', yes=False, worm=True)       # replaces the question
        self.assertTrue(os.path.exists(self.pend))
        self.panel.page_detected(own_hmi.PAGES['system'])                  # the owner leaves the notice
        self.home()
        self.assertTrue(os.path.exists(self.pend))
        self.assertEqual(self.flashed, [])
        s, panel, _, _ = make_screen(self.tmp, flasher=lambda port, path, prog, upload_baud=None:
                                     self.flashed.append(path))           # the next start of the service
        s.settings = self.s.settings
        self.s, self.panel = s, panel
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Display  2.0.0 → 2.3.0')
        self.yes()
        self.assertEqual(len(self.flashed), 1)
        self.assertFalse(os.path.exists(self.pend))

    def test_no_drops_the_steps(self):
        self.save(self.pkg, ['display'])
        self.home()
        self.assertTrue(os.path.exists(self.pend))
        self.s.handle('confirm:no')
        self.wait()
        self.assertFalse(os.path.exists(self.pend))
        self.assertEqual(self.flashed, [])

    def test_yes_while_printing_keeps_the_steps(self):
        self.save(self.pkg, ['display'])
        self.home()
        self.s.state['print_stats'] = {'state': 'printing'}
        self.yes()
        self.assertTrue(os.path.exists(self.pend))           # nothing ran: asked again at the next start
        self.assertEqual(self.flashed, [])

    def test_a_second_host_step_saves_what_is_left_again(self):
        """the run drops the old file first; a host step inside it saves its own rest (save_pending)"""
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        m = json.loads(json.dumps(MANIFEST))
        m['components'][0]['reboot'] = True
        self.write_manifest(m)
        self.save(self.pkg, ['unbound', 'display'])
        self.home()
        self.yes()
        self.assertFalse(os.path.exists(self.pend))
        self.assertEqual(self.pending, [['display']])
        self.assertEqual(self.title(), 'Neustart nötig')

    def test_no_stick_says_so_and_forgets_the_steps(self):
        self.save(os.path.join(self.tmp, 'gone', uu.PKG_SUBDIR), ['display'])
        self.home()
        self.assertEqual(self.title(), 'Update nicht fortgesetzt')
        self.assertFalse(os.path.exists(self.pend))
        self.assertEqual(self.flashed, [])

    def test_only_on_the_first_home_and_only_with_saved_steps(self):
        self.home()                                            # nothing saved: nothing happens
        self.save(self.pkg, ['display'])
        self.panel.page_detected(own_hmi.PAGES['system'])
        self.home()                                            # saved later: not this start's business
        self.assertTrue(os.path.exists(self.pend))
        self.assertEqual(self.flashed, [])

    def test_the_ams_lock_holds_after_the_restart_too(self):
        self.s.settings.set(update.AMS_SETTING, False)
        self.save(self.pkg, ['ams'])
        self.home()
        self.yes()
        self.assertEqual(self.ran, [])
        self.assertEqual(self.title(), 'Update fehlgeschlagen')


class AmsResume(Base):
    """an AMS update that did not finish: the AMS waits in its update mode, the display offers to repeat it"""

    def setUp(self):
        super().setUp()
        self.fw = os.path.join(self.tmp, 'ams-firmware.bin')
        with open(self.fw, 'wb') as f:
            f.write(b'x')
        self.resumed = []
        patcher = mock.patch.object(uu, 'resume_ams', lambda dry=False: (self.resumed.append(dry), self.rc_ams)[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rc_ams = 0

    def interrupted(self):
        with open(uu.AMS_PENDING, 'w') as f:
            json.dump({'version': '25328', 'firmware': self.fw, 'port': 'p', 'expect': [18, 18]}, f)

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.wait()

    def test_offered_on_the_first_home_and_repeated(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.interrupted()
        self.home()
        self.assertEqual(self.title(), 'AMS-Update nicht abgeschlossen')
        notices = []
        uu.resume_ams = lambda dry=False: (notices.append(self.body()), self.resumed.append(dry), 0)[2]
        self.yes()
        self.assertEqual(self.resumed, [False])
        self.assertIn('AMS einmal aus- und einschalten.', notices[0])     # the resume notice says what helps
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_a_failed_ams_step_offers_the_repeat_at_once(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.rc['ams'] = 1
        self.interrupted()                                 # what the failed step left behind
        self.open()
        self.go()
        self.yes()
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Update jetzt wiederholen?', self.body())       # the AMS's own question (up_amsre_b)
        self.assertNotIn('rc=', self.body())
        self.yes()
        self.assertEqual(self.resumed, [False])
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_an_unfinished_update_comes_before_a_new_one(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.ams_why = 'pending'
        self.interrupted()
        self.open()
        self.go()
        self.yes()
        self.assertNotIn(('ams', False), self.ran)
        self.assertEqual(self.title(), 'AMS-Update nicht abgeschlossen')
        self.ams_why = None                                # the resume's own check (from the marker) passes
        self.yes()
        self.assertEqual(self.resumed, [False])

    def test_another_model_is_refused(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.ams_why = 'model'
        self.open()
        self.go()
        self.yes()
        self.assertNotIn(('ams', False), self.ran)
        self.assertIn('anderes Modell', self.body())

    def test_a_failed_repeat_says_so(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.interrupted()
        self.rc_ams = 1
        self.home()
        self.yes()
        self.assertEqual(self.title(), 'Update fehlgeschlagen')

    def test_not_offered_while_the_ams_step_is_switched_off(self):
        self.s.settings.set(update.AMS_SETTING, False)
        self.interrupted()
        self.home()
        self.assertNotEqual(self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"'),
                            'AMS-Update nicht abgeschlossen')
        self.assertEqual(self.resumed, [])

    def test_nothing_without_the_kept_firmware(self):
        self.s.settings.set(update.AMS_SETTING, True)
        self.interrupted()
        os.remove(self.fw)
        self.home()
        self.assertEqual(self.resumed, [])


class HostVersion(unittest.TestCase):
    def test_the_version_file_comes_first(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, 'VERSION'), 'w') as f:
            f.write('1.5.0\n')
        with mock.patch.object(uu, 'UNBOUND_REPO', tmp):
            self.assertEqual(uu.detect_unbound(), '1.5.0')

    def test_the_kit_carries_a_version(self):
        with open(os.path.join(ROOT, 'VERSION')) as f:
            self.assertIsNotNone(uu.parse_ver('semver', f.read().strip()))


class Texts(unittest.TestCase):
    def test_six_languages_and_matching_placeholders(self):
        import re
        for key, texts in update.MSG.items():
            self.assertEqual(len(texts), 6, key)
            marks = [re.findall(r'%[sd]', t) for t in texts]
            self.assertTrue(all(m == marks[0] for m in marks), key)

    def test_new_texts_fit_where_they_are_shown(self):
        """2026-11-27: the restart question names the stick, a USER: row names its file, the foreign .tft warning"""
        import re
        from arcoscreen import ownpanel, textfit
        from test_audit_small_display import BODY_LINES, BODY_W, lines
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        langs = ownpanel.LANGS
        font = textfit.DEFAULT_FONT
        stick = ('USB-Stick', 'USB stick', 'U 盘', '隨身碟', 'clé USB', 'memoria USB')
        for i, t in enumerate(update.MSG['up_reboot_b']):
            self.assertIn(stick[i], t, langs[i])
            self.assertTrue(textfit.holds(font, t), langs[i])
            self.assertLessEqual(lines(t, BODY_W), BODY_LINES, langs[i])
        st_w, st_h = own_hmi.SIZES['update']['t_st3']
        st_font = own_hmi.FONTS['update']['t_st3']
        for i, t in enumerate(update.MSG['up_userfile']):
            self.assertEqual(re.findall(r'%[sd]', t), ['%s'], langs[i])
            row = t % 'FW_Arco-AMS_*.bin'
            self.assertTrue(textfit.holds(st_font, row), langs[i])
            self.assertLessEqual(lines(row, st_w - 2), st_h // 25, (langs[i], row))     # two lines at most
            body = 'AMS\r' + row                                                         # the plan's notice
            self.assertLessEqual(lines(body, BODY_W), BODY_LINES, langs[i])
        for i, t in enumerate(update.MSG['usb_foreign_b']):
            self.assertNotIn('"', t)
            body = t % 'PHROZEN-ARCO-HMI-Factory-Firmware-V1.2.tft'[:40]
            self.assertTrue(textfit.holds(font, body), langs[i])
            self.assertLessEqual(lines(body, BODY_W), BODY_LINES, (langs[i], body))
        for key, obj in (('usb_foreign_t', 't_title'), ('usb_foreign_yes', 'b_yes')):
            for i, t in enumerate(update.MSG[key]):
                f, _ = panel.fitter.font_for('confirm', obj, t)
                self.assertTrue(textfit.holds(f, t), (key, langs[i]))
                self.assertLessEqual(textfit.width(f, t), own_hmi.SIZES['confirm'][obj][0] - 2, (key, langs[i]))
        fr = langs.index('fr')
        self.assertIn('requis :\r%s', update.MSG['up_userfile'][fr])        # a space before the colon in French

    def test_every_character_is_in_the_panel_font(self):
        """against the character set the display build exports with the glyph widths (fontmetrics.CHARS); it
        read a file of the display build that is not in this repository and was skipped on every run"""
        from arcoscreen import textfit
        font = textfit.DEFAULT_FONT
        missing = {(key, ch) for key, texts in update.MSG.items() for t in texts for ch in t
                   if ch not in '\r ' and not textfit.holds(font, ch)}
        self.assertEqual(missing, set(), 'not in the general UI font (cjk24)')
        self.assertTrue(textfit.holds(font, '→·'))


if __name__ == '__main__':
    unittest.main()
