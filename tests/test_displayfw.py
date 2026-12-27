"""arcoscreen flashes the display firmware itself: on the first boot (factory HMI or none), after an interrupted
flash, and -- asked on the display -- when the kit ships a newer Unbound version."""
import asyncio
import os
import tempfile
import unittest

from arcoscreen import own_hmi                  # noqa: E402
from test_ownpanel import drain, make_screen, run   # noqa: E402  (tests/conftest.py puts the repo on sys.path)


class DisplayFirmware(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.flashed = []
        self.s, self.panel, _, _ = make_screen(self.tmp, flasher=self.flash)
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw)
        with open(os.path.join(fw, 'arco-unbound.tft'), 'wb') as f:
            f.write(b'x' * 64)
        with open(os.path.join(fw, 'VERSION'), 'w') as f:
            f.write('0.6.0\n')
        self.s.FW_DIR = fw
        self.s.FW_STATE = os.path.join(self.tmp, 'state', 'display-flash.state')
        self.answer = None
        self.confirms = []

        async def ask(expr, timeout=3.0):
            return self.answer
        self.s.ask_panel = ask
        self.s.confirm = lambda title, body, **kw: self.confirms.append((title, body))

    def flash(self, port, path, progress=None):
        self.flashed.append(path)
        if getattr(self, 'should_fail', False):
            raise RuntimeError('panel does not answer on any baud rate')
        self.answer = '0.6.0'            # restarted into the kit's firmware: it reports that version (fw_check_flashed)

    def state(self):
        with open(self.s.FW_STATE) as f:
            return f.read().split()

    def test_factory_or_silent_panel_gets_flashed_on_a_fresh_install(self):
        self.mark('first-setup')
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.state(), ['done', '0'])

    # ------------------------------------------------------------------ a firmware that is not ours (2026-11-14)
    def scripts(self):
        calls = []

        async def call(method, params=None, timeout=10):
            if method == 'printer.gcode.script':
                calls.append(params['script'])
            return {}
        self.s.mr.call = call
        return calls

    def test_later_a_foreign_firmware_is_not_overwritten_but_asked_about(self):
        calls = self.scripts()
        self.s.klippy = 'startup'
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])
        self.assertEqual(calls, [])                        # the question needs Klipper
        self.s.klippy = 'ready'
        self.s.fw_ask_soon()
        run(asyncio.sleep(0))
        self.assertEqual(len(calls), 1)
        self.assertIn('action:prompt_begin Display firmware', calls[0])
        self.assertIn('RESPOND PREFIX=arcoscreen-display MSG=flash', calls[0])
        self.assertNotIn(';', calls[0])                    # Klipper would cut the line at a ';'
        self.s.fw_ask_soon()                               # asked once per start
        run(asyncio.sleep(0))
        self.assertEqual(len(calls), 1)

    def test_install_from_the_dialog(self):
        self.scripts()
        run(self.s.display_firmware_check())
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-display flash'])     # the dialog's button
        run(asyncio.sleep(0.05))
        self.assertEqual(len(self.flashed), 1)

    def test_not_during_a_print(self):
        calls = self.scripts()
        self.s.merge({'print_stats': {'state': 'printing'}})
        self.s.display_command('flash')
        run(asyncio.sleep(0))
        self.assertEqual(self.flashed, [])
        self.assertTrue(any('not during a print' in c for c in calls))

    def test_leave_it_alone_is_remembered(self):
        self.scripts()
        self.s.display_command('keep')
        self.assertEqual(self.state()[0], 'foreign')
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])

    def test_never_ask_switches_every_automatic_flash_off(self):
        self.scripts()
        self.s.display_command('never')
        self.assertTrue(os.path.exists(self.s.fw_path(self.s.FW_NEVER)))
        self.s.fw_set_state('running', 1)                  # not even an interrupted flash of ours
        self.answer = '0.5.0'                              # and no offer of a newer Unbound version
        run(self.s.display_firmware_check())
        self.assertEqual((self.flashed, self.confirms), ([], []))

    def test_the_installer_still_flashes_when_never_is_set(self):
        self.mark(self.s.FW_NEVER)
        self.mark('display-flash.force')
        self.answer = '0.6.0'
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)

    def test_same_version_does_nothing(self):
        self.answer = '0.6.0'
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.confirms, [])

    def test_older_unbound_version_is_offered_not_forced(self):
        self.answer = '0.5.0'
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])
        self.assertEqual(len(self.confirms), 1)
        self.assertIn('0.5.0', self.confirms[0][1])

    def test_interrupted_flash_resumes(self):
        self.s.fw_set_state('running', 1)
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}   # known: no print
        self.answer = '0.6.0'                      # whatever the panel says: the last flash did not finish
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)

    def test_gives_up_after_three_failures(self):
        self.mark('first-setup')
        self.should_fail = True
        for _ in range(4):
            run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 3)
        self.assertEqual(self.state(), ['failed', '3'])

    def test_foreign_firmware_is_left_alone(self):
        self.s.fw_set_state('foreign')
        run(self.s.display_firmware_check())          # the panel does not know boot.va_ver: still no flash
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.confirms, [])
        self.answer = '0.6.0'                         # flashed back to Unbound from the menu
        run(self.s.display_firmware_check())
        self.assertEqual(self.state(), ['done', '0'])

    def test_no_firmware_in_the_kit_no_check(self):
        os.remove(os.path.join(self.s.FW_DIR, 'arco-unbound.tft'))
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])

    # ------------------------------------------------------------------ fresh install (2026-11-13)
    def mark(self, name):
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        open(self.s.fw_path(name), 'w').close()
        return self.s.fw_path(name)

    def test_same_version_writes_the_marker_the_installer_reads(self):
        self.answer = '0.6.0'
        run(self.s.display_firmware_check())
        with open(self.s.FW_MARKER) as f:
            self.assertEqual(f.read(), '0.6.0')

    def test_waits_while_the_first_start_holds_it(self):
        hold = self.mark('display-flash.hold')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}   # known: no print
        naps = []

        async def nap(secs):
            naps.append(secs)
            if naps.count(self.s.FW_HOLD_STEP) == 3 and os.path.exists(hold):   # arco-firstrun releases it
                os.remove(hold)
        self.s.sleep = nap
        drain(self.panel)
        run(self.s.display_firmware_check())
        self.assertEqual(naps.count(self.s.FW_HOLD_STEP), 3)
        self.assertEqual(len(self.flashed), 1)        # silent panel: flashed, but only after the release
        # meanwhile the old firmware's screen said what is coming (2026-11-13)
        cmds = drain(self.panel)
        self.assertTrue(any(c.startswith('cls ') for c in cmds), cmds)
        self.assertTrue(any('Preparing the display update' in c for c in cmds), cmds)
        self.assertFalse(getattr(self.s, 'fw_notice_on', False))
        self.assertFalse(self.s.fw_flashing)

    def test_no_notice_when_the_panel_already_has_this_version(self):
        self.mark('display-flash.hold')
        self.answer = '0.6.0'

        async def nap(secs):
            if secs == self.s.FW_HOLD_STEP:
                os.remove(self.s.fw_path('display-flash.hold'))
        self.s.sleep = nap
        drain(self.panel)
        run(self.s.display_firmware_check())
        self.assertEqual(self.flashed, [])
        self.assertFalse([c for c in drain(self.panel) if 'Preparing' in c or c.startswith('cls ')])

    def test_the_notice_comes_back_after_a_page_change(self):
        self.s.fw_notice()
        drain(self.panel)
        self.s.fw_notice_tick()
        self.assertEqual(drain(self.panel), [])                 # nothing changed: no flicker
        self.panel.page_detected(own_hmi.PAGES['home'])          # e.g. the boot bar went home
        self.s.fw_notice_tick()
        self.assertTrue(any('Preparing the display update' in c for c in drain(self.panel)))
        self.assertFalse(self.s.saver_due(10 ** 9))              # no screensaver over it either
        self.s.fw_notice_clear()
        self.assertIn('page 0', drain(self.panel))

    # ------------------------------------------------------------------ the first start of a fresh install (2026-12-26)
    def frame(self, kind, **kw):
        f = type('Frame', (), dict({'kind': kind, 'raw': b'', 'hex': ''}, **kw))()
        self.s.on_frame(f)

    def test_the_factory_page_6_is_not_taken_for_our_wifi_list(self):
        # the installer drew on the factory's page 6; our status pill came over its logo
        self.mark('display-flash.hold')
        self.assertTrue(self.s.fw_first_look())
        self.assertNotIn('sendme', drain(self.panel))            # nothing asks the panel for its page yet
        self.frame('page', page=6)
        self.assertEqual(drain(self.panel), [])
        self.assertIsNone(self.panel.current_page)
        self.s.fw_notice()
        cmds = drain(self.panel)
        self.assertLess(cmds.index('page 6'), cmds.index('page view'))
        self.assertLess(cmds.index('vis 255,0'), next(i for i, c in enumerate(cmds) if c.startswith('cls ')))
        self.assertNotIn('ref_stop', cmds)
        self.frame('page', page=6)                               # the page it stands on: nothing to do
        self.assertEqual(drain(self.panel), [])
        self.frame('page', page=0)                               # the old firmware went somewhere else: drawn again
        self.assertTrue(any('Preparing the display update' in c for c in drain(self.panel)))
        self.frame('ready')                                      # the panel restarted under it: the same
        self.assertTrue(any('Preparing the display update' in c for c in drain(self.panel)))

    def test_no_page_of_ours_between_the_installers_screen_and_the_notice(self):
        # test printer, 2026-12-26: the Wi-Fi list and the result page stood there for a second each
        view = own_hmi.PAGES['view']
        for version, page, wanted in (('0.7.3', view, ()), ('0.7.3', 0, ('page view',)), (None, 6, ()),
                                      (None, 0, ('page 6', 'page view')), (None, None, ('page 6', 'page view')),
                                      ('0.7.3', 6, ('page view',))):
            async def ask(expr, timeout=3.0, page=page):
                self.assertEqual(expr, 'dp')
                return page
            self.s.ask_panel = ask
            pages = run(self.s.fw_page_change(version))
            self.assertEqual(pages, wanted, (version, page))
            self.s.fw_notice(pages)
            cmds = drain(self.panel)
            self.assertEqual([c for c in cmds if c.startswith('page ')], list(wanted))
            self.assertIn('tsw 255,0', cmds)
            self.assertEqual(self.lost(cmds), 0)

    def test_a_restart_under_the_notice_changes_the_page_again(self):
        self.s.fw_notice(())
        drain(self.panel)
        self.frame('ready')
        self.assertIn('page view', drain(self.panel))

    @staticmethod
    def lost(cmds, rests=True):
        """bytes a panel would lose: 1024 bytes of input buffer, filled at 115200 baud, emptied while it draws"""
        cost = (('page ', 0.6), ('cls ', 0.3), ('fill 0,0,800,480', 0.3), ('xstr ', 0.1), ('fill ', 0.0005))
        now, free, waiting, gone = 0.0, 0.0, [], 0           # free: when the panel is done with all it holds
        for c in cmds:
            size = len(c.encode()) + 3
            now += size / 11520.0
            waiting = [(t, n) for t, n in waiting if t > now]
            if sum(n for t, n in waiting) + size > 1024:
                gone += size
                continue
            free = max(free, now) + next((s for k, s in cost if c.startswith(k)), 0.0005)
            waiting.append((free, size))
            now += getattr(c, 'rest', 0) if rests else 0
        return gone

    def test_the_notice_never_overruns_the_panels_input(self):
        # test printer, 2026-12-26: texts cut in the middle, the logo in pieces
        self.s.fw_notice()
        cmds = drain(self.panel)
        self.assertGreater(self.lost(cmds, rests=False), 1000)   # what was seen
        self.assertEqual(self.lost(cmds), 0)

    def test_drawn_again_the_waiting_drawing_is_dropped(self):
        self.s.fw_notice()
        first = drain(self.panel)
        self.s.fw_notice()
        self.assertTrue(all(c.dropped for c in first))
        self.assertFalse(any(getattr(c, 'dropped', False) for c in drain(self.panel)))

    def test_the_first_question_waits_for_the_installers_bar(self):
        from arcoscreen import ownfirmware as fw
        self.mark('display-flash.hold')
        asked = []

        async def ask(expr, timeout=3.0):
            asked.append((expr, timeout))
            return self.answer

        async def nap(secs):
            if secs == self.s.FW_HOLD_STEP:
                os.remove(self.s.fw_path('display-flash.hold'))
        self.s.ask_panel, self.s.sleep, self.answer = ask, nap, '0.6.0'
        run(self.s.display_firmware_check())
        self.assertEqual(asked[:2], [('dim', fw.FW_BUSY_MAX), ('boot.va_ver.txt', 3.0)])

    def test_without_the_hold_the_start_is_the_usual_one(self):
        self.assertFalse(self.s.fw_first_look())
        self.assertEqual(drain(self.panel), [])
        self.frame('page', page=own_hmi.PAGES['home'])
        self.assertEqual(self.panel.current_page, 'home')

    def test_a_panel_with_this_version_gets_its_usual_start(self):
        self.mark('display-flash.hold')
        self.answer = '0.6.0'

        async def nap(secs):
            if secs == self.s.FW_HOLD_STEP:
                os.remove(self.s.fw_path('display-flash.hold'))
        self.s.sleep = nap
        self.s.fw_first_look()
        run(self.s.display_firmware_check())
        self.assertFalse(self.s.fw_unknown)
        self.assertEqual(drain(self.panel).count('sendme'), 1)

    def test_the_bar_goes_on_and_the_light_stays_inside_it(self):
        from arcoscreen import ownfirmware as fw
        self.s.fw_notice()
        drain(self.panel)
        self.assertGreaterEqual(self.s.fw_bar_px(), fw.FW_BAR[2] * fw.FW_BAR_FROM // 100)
        ends = []
        for _ in range(60):
            self.s.fw_notice_since -= 20                         # twenty seconds later each time
            self.s.fw_bar_step()
            bar, light = [[int(v) for v in c[5:].split(',')] for c in drain(self.panel)]
            self.assertLessEqual(light[0] + light[2], bar[0] + bar[2])
            ends.append(bar[2])
        self.assertEqual(ends, sorted(ends))
        self.assertLess(ends[-1], fw.FW_BAR[2])                  # never full by itself

    def test_the_installers_screen_and_the_notice_are_one_picture(self):
        import re
        from arcoscreen import ownfirmware as fw
        with open(os.path.join(os.path.dirname(fw.FW_ART), 'arco-emmc-flash'), encoding='utf-8') as f:
            sh = f.read()
        for name, key in (('C_BG', 'bg'), ('C_ACC', 'fill'), ('C_TRK', 'track'), ('C_TXT', 'text'), ('C_MUT', 'muted')):
            self.assertEqual(int(re.search(r'^%s=(\d+)' % name, sh, re.M).group(1)), fw.FW_COL[key], name)
        block = sh[sh.index('tft_selfbar(){'):]
        block = block[:block.index('\n}\n')]
        self.assertIn('fill %d,%d,%d,%d,$C_TRK' % fw.FW_BAR, block)
        steps, mul, div = int(re.search(r'-le (\d+)', block).group(1)), *map(int, re.search(r'n\*(\d+)/(\d+)', block).groups())
        self.assertEqual(steps * mul // div, fw.FW_BAR[2] * fw.FW_BAR_FROM // 100)
        sent = sum(len('delay=2000') + 3 + len('fill 120,186,%d,32,19391' % (n * mul // div)) + 3
                   for n in range(1, steps + 1))
        self.assertLess(sent, 850)                               # with the texts before it under the panel's 1024 bytes
        self.assertGreater(len(self.s.fw_art()), 1000)

    def test_a_hold_nobody_releases_ends_after_the_maximum(self):
        self.mark('display-flash.hold')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}   # known: no print
        self.s.FW_HOLD_MAX = 15
        naps = []

        async def nap(secs):
            naps.append(secs)
        self.s.sleep = nap
        run(self.s.display_firmware_check())
        self.assertEqual(sum(n for n in naps if n == self.s.FW_HOLD_STEP), 15)
        self.assertEqual(len(self.flashed), 1)

    def test_the_installer_can_ask_for_the_same_version_again(self):
        force = self.mark('display-flash.force')
        self.answer = '0.6.0'
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.confirms, [])
        self.assertFalse(os.path.exists(force))       # once
        self.assertEqual(self.state(), ['done', '0'])
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)

    def test_the_installers_yes_arriving_during_the_hold_still_flashes(self):
        # arco-firstrun applies the stick marker after arcoscreen started, while the hold is still on
        self.mark('display-flash.hold')
        self.answer = '0.6.0'

        naps = []

        async def nap(secs):
            if secs != self.s.FW_HOLD_STEP:
                return
            naps.append(secs)
            if len(naps) == 1:
                self.mark('display-flash.force')
            elif len(naps) == 3:
                os.remove(self.s.fw_path('display-flash.hold'))
        self.s.sleep = nap
        drain(self.panel)
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)
        # the old firmware's screen said what is coming as soon as the yes arrived
        self.assertTrue(any('Preparing the display update' in c for c in drain(self.panel)))
        self.assertFalse(os.path.exists(self.s.fw_path('display-flash.force')))

    def test_a_failed_forced_flash_keeps_asking_for_it(self):
        force = self.mark('display-flash.force')
        self.should_fail = True
        self.answer = '0.6.0'
        run(self.s.display_firmware_check())
        self.assertTrue(os.path.exists(force))

    def test_a_different_version_on_a_fresh_install_is_flashed_without_asking(self):
        self.mark('first-setup')
        self.answer = '0.5.0'
        run(self.s.display_firmware_check())
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.confirms, [])


class FirstSetup(unittest.TestCase):
    """a fresh install opens the first-run setup on the display, once the firmware is settled"""

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        self.markp = self.s.fw_path('first-setup')
        open(self.markp, 'w').close()

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        return drain(self.panel)

    def test_after_the_firmware_check_home_turns_into_the_setup(self):
        self.assertFalse(any('page setup' in c for c in self.home()))     # firmware not settled yet
        self.s.fw_settled = True
        self.s.first_setup_check()
        cmds = drain(self.panel)
        self.assertIn('boot.va_done.val=0', cmds)
        self.assertIn('boot.va_setup.val=1', cmds)
        self.assertTrue(any(c == 'page setup' for c in cmds), cmds)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertFalse(any('page setup' in c for c in drain(self.panel)))   # once per start

    def test_done_on_the_wifi_page_ends_it(self):
        self.s.fw_settled = True
        self.s.handle('setup:done')
        self.assertFalse(os.path.exists(self.markp))
        self.assertTrue(self.s.settings.get('setup_done'))

    def test_settings_from_an_earlier_setup_mean_no_setup(self):
        self.s.settings.set('setup_done', True)
        self.s.fw_settled = True
        cmds = self.home()
        self.assertFalse(any('page setup' in c for c in cmds))
        self.assertFalse(os.path.exists(self.markp))

    def test_a_fresh_install_starts_without_a_screensaver(self):
        self.home()
        self.s.fw_settled = True
        self.s.first_setup_check()
        self.assertEqual(self.s.settings.get('sleep'), 0)
        self.assertFalse(self.s.saver_due(self.s.last_touch + 10 ** 6))

    def test_a_chosen_saver_time_survives_a_fresh_install(self):
        self.s.settings.set('sleep', 60)
        self.home()
        self.s.fw_settled = True
        self.s.first_setup_check()
        self.assertEqual(self.s.settings.get('sleep'), 60)

    def test_restored_settings_keep_their_saver_time(self):
        self.s.settings.set('setup_done', True)          # an earlier install: no setup, nothing written
        self.home()
        self.s.fw_settled = True
        self.s.first_setup_check()
        self.assertIsNone(self.s.settings.get('sleep'))

    def leave_boot(self):
        self.s.klippy = 'error'                          # a fresh install from the factory system: MCUs still old
        self.panel.page_detected(own_hmi.PAGES['boot'])
        drain(self.panel)
        self.s.boot_bar = {'val': 0.0, 'target': 0.0, 'done': False, 'since': 0.0, 'host_start': 0.0, 'started': True}
        self.s.boot_bar_done()
        return drain(self.panel)

    def test_the_loading_screen_leads_to_the_setup_without_home_in_between(self):
        cmds = self.leave_boot()                         # the panel's EEPROM still says "done" from the last install
        self.assertLess(cmds.index('boot.va_done.val=0'), cmds.index('tm0.en=1'))
        self.panel.page_detected(own_hmi.PAGES['setup'])
        self.assertEqual(self.s.settings.get('sleep'), 0)
        drain(self.panel)
        self.s.fw_settled = True
        self.s.first_setup_check()                       # it is there already: nothing opens it again
        self.assertFalse(any('page ' in c for c in drain(self.panel)))

    def test_a_normal_start_keeps_the_way_home(self):
        self.s.settings.set('setup_done', True)
        self.assertNotIn('boot.va_done.val=0', self.leave_boot())
        os.remove(self.markp)
        self.s.settings.set('setup_done', False)
        self.assertNotIn('boot.va_done.val=0', self.leave_boot())

    def test_no_marker_no_setup(self):
        os.remove(self.markp)
        self.s.fw_settled = True
        self.assertFalse(any('page setup' in c for c in self.home()))


if __name__ == '__main__':
    unittest.main()
