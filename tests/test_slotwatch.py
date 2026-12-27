"""Offline tests for the spool watch (arcoscreen/ownams.py): the material question when a spool goes into an AMS
slot, the slot check boxes of display 0.6.9, forgetting a slot's material when its spool is out, the load without
a question and the material on the AMS page.   py -m pytest tests/test_slotwatch.py"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownams, ownpanel, textfit    # noqa: E402
from arcoscreen.tjc import Frame                             # noqa: E402
from test_ownpanel import drain, make_screen, settle         # noqa: E402

CHECK = own_hmi.PICTURES['maint_base']                       # theme 0: + 8 unticked, + 9 ticked
COL = own_hmi.PICTURES['colours'][0]


class Base(unittest.TestCase):
    fw = '0.6.9'

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.panel_fw = self.fw
        self.s.klippy = 'ready'
        self.s.ams_obj = 'arco_ams'
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.s.state['print_stats'] = {'state': 'standby'}
        self.now = 1000.0
        patcher = mock.patch.object(ownams, 'clock', lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.ams([True, False, False, False])                 # the first view: the baseline
        settle()
        drain(self.panel)

    def ams(self, slots, **kw):
        a = {'connected': True, 'responsive': True, 'slots': slots, 'loaded': 0, 'filament_present': False}
        a.update(kw)
        self.s.merge({'arco_ams': a})

    def tick(self, dt=1.0):
        """time goes on; a temperature update is the usual status tick"""
        self.now += dt
        self.s.merge({'extruder': {'temperature': 25.0}})

    def want(self, obj, attr):
        return self.panel.desired.get(('filtemp', obj, attr))

    def title(self):
        return self.want('t_title', 'txt')

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def mats(self):
        return self.s.settings.get('ams_mat') or {}


class SpoolQuestion(Base):
    def test_baseline_asks_nothing(self):
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.s.spools()['queue'], [])
        self.tick()
        self.assertNotIn('page filtemp', drain(self.panel))

    def test_one_new_spool_asks_with_its_box_ticked(self):
        self.ams([True, True, False, False])
        cmds = drain(self.panel)
        self.assertIn('page filtemp', cmds)
        self.assertEqual(self.title(), '"New spool in slot 2 – which material?"')
        self.assertEqual(self.want('b_t2', 'txt'), '"250 °C · PETG"')
        for n in range(1, 5):
            self.assertEqual(self.want('p_c%d' % n, 'vis'), '1', n)
            self.assertEqual(self.want('t_c%d' % n, 'vis'), '1', n)
            self.assertEqual(self.want('t_c%d' % n, 'txt'), '"%d"' % n)
        self.assertEqual(self.want('p_c2', 'pic'), str(CHECK + 9))
        self.assertEqual(self.want('p_c1', 'pic'), str(CHECK + 8))    # a spool, but not a new one
        self.s.handle('filtemp:pick 2')
        settle()
        self.assertEqual(self.mats(), {'2': ['PETG', 250]})
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp2 VALUE=250'])
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.want('p_c1', 'vis'), '0')              # hidden for the next use of the page
        self.tick()
        self.assertNotIn('page filtemp', drain(self.panel))

    def test_two_at_once_tick_untick_and_the_rest(self):
        self.ams([True, True, True, False])
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.assertEqual(self.title(), '"New spool – which material?"')
        self.assertEqual(self.want('p_c2', 'pic'), str(CHECK + 9))
        self.assertEqual(self.want('p_c3', 'pic'), str(CHECK + 9))
        self.s.handle('filtemp:toggle 3')
        self.assertEqual(self.want('p_c3', 'pic'), str(CHECK + 8))
        drain(self.panel)
        self.s.handle('filtemp:pick 1')
        settle()
        self.assertEqual(self.mats(), {'2': ['PLA', 230]})
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp2 VALUE=230'])
        self.assertIn('page filtemp', drain(self.panel))             # again, for slot 3
        self.assertEqual(self.title(), '"New spool in slot 3 – which material?"')
        self.assertEqual(self.want('p_c3', 'pic'), str(CHECK + 9))
        self.assertEqual(self.want('p_c2', 'pic'), str(CHECK + 8))
        self.s.handle('filtemp:pick 3')
        settle()
        self.assertEqual(self.mats(), {'2': ['PLA', 230], '3': ['ABS · ASA · PA', 270]})
        self.assertEqual(self.panel.current_page, 'home')

    def test_nothing_ticked_a_pick_does_nothing(self):
        self.ams([True, True, False, False])
        self.s.handle('filtemp:toggle 2')
        self.s.handle('filtemp:pick 1')
        settle()
        self.assertEqual(self.mats(), {})
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.s.handle('filtemp:toggle 1')                         # any slot with a spool may be ticked
        self.s.handle('filtemp:pick 1')
        settle()
        self.assertEqual(self.mats(), {'1': ['PLA', 230]})
        self.assertIn('page filtemp', drain(self.panel))          # slot 2 is still new

    def test_empty_slot_greyed_and_not_toggleable(self):
        self.ams([True, True, False, False])
        self.assertEqual(self.want('t_c4', 'pco'), str(COL['muted']))
        self.assertEqual(self.want('t_c3', 'pco'), str(COL['muted']))
        self.assertEqual(self.want('t_c1', 'pco'), str(COL['text']))
        self.assertEqual(self.want('t_c2', 'pco'), str(COL['text']))
        self.s.handle('filtemp:toggle 4')
        self.assertEqual(self.want('p_c4', 'pic'), str(CHECK + 8))
        self.assertEqual(self.s.spools()['ticked'], {2})

    def test_cancel_puts_the_question_off_until_load(self):
        self.ams([True, True, False, False])
        self.s.handle('filtemp:cancel')
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.s.spools()['queue'], [])
        drain(self.panel)
        self.tick()
        self.assertNotIn('page filtemp', drain(self.panel))
        self.panel.page_detected(own_hmi.PAGES['ams'])
        self.s.handle('ams:load 2')                               # not known: asked at load time, as before
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.assertEqual(self.s.filtemp_mode, 'mat')
        self.assertEqual(self.title(), '"Material in slot 2?"')
        for n in range(1, 5):                                     # the slot row is no part of that question
            self.assertEqual(self.want('p_c%d' % n, 'vis'), '0', n)
            self.assertEqual(self.want('t_c%d' % n, 'vis'), '0', n)

    def test_screensaver_wakes_and_goes_back_home(self):
        self.panel.page_detected(own_hmi.PAGES['saver'])
        self.assertTrue(self.s.saver)
        drain(self.panel)
        self.ams([True, False, False, True])
        cmds = drain(self.panel)
        self.assertIn('page boot.va_back.val', cmds)
        self.assertIn('page filtemp', cmds)
        self.s.handle('filtemp:pick 1')
        settle()
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.mats(), {'4': ['PLA', 230]})

    def test_spool_put_in_while_the_question_is_up_joins_it(self):
        self.ams([True, True, False, False])
        self.ams([True, True, False, True])
        self.assertEqual(self.title(), '"New spool – which material?"')
        self.assertEqual(self.want('p_c4', 'pic'), str(CHECK + 9))
        self.assertEqual(self.want('t_c4', 'pco'), str(COL['text']))
        self.s.handle('filtemp:pick 2')
        settle()
        self.assertEqual(self.mats(), {'2': ['PETG', 250], '4': ['PETG', 250]})
        self.assertEqual(self.panel.current_page, 'home')

    def test_a_question_that_lost_its_page_cannot_block(self):
        """another question took the page (the load question): the queue stays and asks again afterwards"""
        self.ams([True, True, False, False])
        self.s.mat_ask(1, 'load')
        self.assertEqual(self.s.filtemp_mode, 'mat')
        self.assertEqual(self.want('p_c1', 'vis'), '0')
        self.tick()
        self.assertFalse(self.s.spools()['open'])
        self.assertEqual(self.s.filtemp_mode, 'mat')              # not taken over while it is up
        self.s.handle('filtemp:cancel')
        self.assertEqual(self.panel.current_page, 'ams')
        drain(self.panel)
        self.tick()
        self.assertIn('page filtemp', drain(self.panel))
        self.assertEqual(self.s.filtemp_mode, 'slot')
        self.assertEqual(self.title(), '"New spool in slot 2 – which material?"')

    def test_a_host_dialog_over_the_question_goes_back_to_it(self):
        self.ams([True, True, False, False])
        self.s.confirm('Note', 'Something', yes=False)
        self.tick()
        self.assertTrue(self.s.spools()['open'])
        self.s.handle('confirm:no')
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.s.handle('filtemp:pick 1')
        settle()
        self.assertEqual(self.mats(), {'2': ['PLA', 230]})

    def test_not_while_printing_asked_afterwards(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        self.ams([True, False, True, False])
        self.tick()
        self.assertNotIn('page filtemp', drain(self.panel))
        self.assertEqual(self.s.spools()['queue'], [3])
        self.s.state['print_stats'] = {'state': 'standby'}
        self.tick()
        self.assertIn('page filtemp', drain(self.panel))
        self.assertEqual(self.title(), '"New spool in slot 3 – which material?"')

    def test_a_paused_print_does_not_hold_the_question_back(self):
        # 2026-11-27 on the printer: a spool changed in a pause got no question until the print was over
        self.s.klippy = 'ready'
        self.s.state['print_stats'] = {'state': 'paused'}
        self.ams([True, False, True, False])
        self.tick()
        self.assertIn('page filtemp', drain(self.panel))
        self.assertEqual(self.title(), '"New spool in slot 3 – which material?"')

    def test_a_new_spool_forgets_the_material_of_the_one_before(self):
        # the old spool left while an unload ran (edges are not looked at during a job), so the slot was never
        # seen empty: its material stayed, and a load before the answer would have used it
        self.s.settings.set('ams_mat', {'3': ['PETG', 250], '1': ['PLA', 230]})
        self.s.ams_job = 'Unloading'
        self.ams([True, False, False, False])
        self.tick()
        self.s.ams_job = None
        self.tick(6)                                            # empty for long, but the edge was never seen
        self.assertEqual(self.mats(), {'3': ['PETG', 250], '1': ['PLA', 230]})
        self.ams([True, False, True, False])                    # the new spool
        self.tick()
        self.assertEqual(self.mats(), {'1': ['PLA', 230]})
        self.assertIsNone(self.s.mat_known(3))
        self.assertEqual(self.s.spools()['queue'], [3])

    def test_not_while_busy_or_klipper_away(self):
        self.s.ams_job = 'Loading'
        self.ams([True, True, False, False])                      # during a job: no new spool, baseline moves
        self.s.ams_job = None
        self.tick()
        self.assertEqual(self.s.spools()['queue'], [])
        for name, value in (('calib_job', 'mesh'), ('zt_run', True), ('fil_prog', {'kind': 'fil_load', 'phase': 'feed'})):
            setattr(self.s, name, value)
            self.ams([True, True, True, False])
            self.tick()
            self.assertNotEqual(self.panel.current_page, 'filtemp', name)
            setattr(self.s, name, None if name != 'zt_run' else False)
            self.ams([True, True, False, False])
            self.s.spools()['queue'] = []
        self.s.klippy = 'shutdown'
        self.ams([True, True, True, False])
        self.tick()
        self.assertNotEqual(self.panel.current_page, 'filtemp')
        self.s.klippy = 'ready'
        self.tick()
        self.assertEqual(self.panel.current_page, 'filtemp')


class Forget(Base):
    def test_removal_forgets_after_five_seconds(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250], '2': ['PLA · TPU', 230]})
        self.ams([False, False, False, False])
        self.tick(3)
        self.assertIn('1', self.mats())
        self.tick(2.5)
        self.assertEqual(self.mats(), {'2': ['PLA · TPU', 230]})
        settle()
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp1 VALUE=0'])
        self.tick(10)
        settle()
        self.assertEqual(len(self.scripts()), 1)                  # once

    def test_spool_changed_in_a_print_keeps_its_material(self):
        # 2026-12-08: a spool changed in a print got the question after the print; it is the same filament
        for state in ('printing', 'paused'):
            self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
            self.s.state['print_stats'] = {'state': state}
            self.ams([False, False, False, False])                # ran out / taken out
            self.tick(30)
            self.assertEqual(self.mats(), {'1': ['PETG', 250]}, state)
            self.ams([True, False, False, False])                 # the new spool
            self.tick()
            self.assertEqual(self.s.spools()['queue'], [], state)
            self.assertNotEqual(self.panel.current_page, 'filtemp', state)
            self.s.state['print_stats'] = {'state': 'complete'}
            self.tick()
            settle()
            self.assertEqual(self.mats(), {'1': ['PETG', 250]}, state)
            self.assertEqual(self.scripts(), [], state)
            self.assertEqual(self.panel.current_page, 'home', state)

    def test_slot_still_empty_when_the_print_ends_forgets_then(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        self.s.state['print_stats'] = {'state': 'printing'}
        self.ams([False, False, False, False])
        self.tick(30)
        self.assertEqual(self.mats(), {'1': ['PETG', 250]})
        self.s.state['print_stats'] = {'state': 'complete'}
        self.tick()
        settle()
        self.assertEqual(self.mats(), {})
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp1 VALUE=0'])
        self.ams([True, False, False, False])                     # put in after the print: asked
        self.assertEqual(self.panel.current_page, 'filtemp')

    def test_flicker_forgets_nothing_and_asks_nothing(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        self.ams([False, False, False, False])
        self.tick(2)
        self.ams([True, False, False, False])
        self.tick(10)
        settle()
        self.assertEqual(self.mats(), {'1': ['PETG', 250]})
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.panel.current_page, 'home')

    def test_new_spool_after_the_old_one_was_forgotten_asks(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        self.ams([False, False, False, False])
        self.tick(6)
        self.ams([True, False, False, False])
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.assertEqual(self.title(), '"New spool in slot 1 – which material?"')

    def test_queued_slot_taken_out_again_is_dropped(self):
        self.ams([True, True, False, False])
        self.ams([True, False, False, False])                     # out again while the question is up
        self.assertEqual(self.panel.current_page, 'home')         # nothing left to ask: closed
        self.tick(6)
        self.assertEqual(self.s.spools()['queue'], [])

    def test_ams_disconnect_forgets_nothing(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        for kw in ({'connected': False}, {'responsive': False}):
            self.ams([False, False, False, False], **kw)              # a lost AMS reports every slot empty
            self.tick(10)
            self.assertEqual(self.mats(), {'1': ['PETG', 250]}, kw)
            self.ams([True, True, False, False])                      # back: a new baseline, nothing is new
            self.tick()
            self.assertEqual(self.panel.current_page, 'home', kw)
        settle()
        self.assertEqual(self.scripts(), [])

    def test_ams_lost_during_the_wait_forgets_nothing(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        self.ams([False, False, False, False])
        self.tick(2)
        self.ams([False, False, False, False], connected=False)
        self.ams([False, False, False, False])
        self.tick(10)
        self.assertEqual(self.mats(), {'1': ['PETG', 250]})


class LoadAndLabels(Base):
    def setUp(self):
        super().setUp()
        self.panel.page_detected(own_hmi.PAGES['ams'])
        self.ams([True, True, False, False])
        self.s.handle('filtemp:cancel')
        self.panel.page_detected(own_hmi.PAGES['ams'])
        drain(self.panel)

    def test_load_with_known_material_runs_without_question(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250]})
        self.s.handle('ams:load 1')
        settle()
        self.assertIn('P1 T1 S250', self.scripts())
        self.assertNotEqual(self.s.filtemp_mode, 'mat')

    def test_labels_with_material(self):
        self.s.settings.set('ams_mat', {'1': ['PETG', 250], '2': ['PLA · TPU', 230], '3': ['ABS', 270]})
        self.s.state['arco_ams'].update(loaded=2, filament_present=True)
        self.s.handle('ams:open')
        cmds = drain(self.panel)
        self.assertIn('t_sl1.txt="PETG ready"', cmds)
        self.assertIn('t_sl2.txt="● PLA in head"', cmds)
        self.assertEqual(self.panel.desired[('ams', 't_sl3', 'txt')], '"empty"')   # no spool: no material
        self.assertEqual(self.panel.desired[('ams', 't_sl4', 'txt')], '"empty"')
        self.s.settings.set('ams_mat', {'1': ['PETG-CF / CPE HT', 250]})   # too wide: the plain label
        self.s.handle('ams:open')
        self.assertIn('t_sl1.txt="filament ready"', drain(self.panel))

    def test_texts_six_languages_and_fit(self):
        w = own_hmi.SIZES['filtemp']['t_title'][0]
        for key in ('a_mat_ready', 'a_mat_loaded', 'sw_new_t', 'sw_new_t1'):
            self.assertEqual(len(ownpanel.MSG[key]), 6, key)
        for i in range(6):
            for name in ('PETG', 'ABS', 'PLA', 'TPU', 'ASA', 'PA'):
                for key in ('a_mat_ready', 'a_mat_loaded'):
                    text = ownpanel.MSG[key][i] % name
                    self.assertLessEqual(textfit.width(4, text), ownams.SLOT_LABEL_W, (key, i, text))
                    self.assertTrue(textfit.holds(4, text), (key, i))
            for text in (ownpanel.MSG['sw_new_t'][i], ownpanel.MSG['sw_new_t1'][i] % 4):
                self.assertLessEqual(textfit.width(4, text), w - 2, (i, text))
                self.assertTrue(textfit.holds(4, text), (i, text))


class OlderDisplay(Base):
    fw = '0.6.8'                                              # filtemp without the slot row

    def test_one_slot_after_the_other(self):
        self.ams([True, True, True, False])
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.assertEqual(self.title(), '"New spool in slot 2 – which material?"')
        self.assertIsNone(self.want('p_c1', 'vis'))               # the row is not touched
        drain(self.panel)
        self.s.handle('filtemp:pick 2')
        settle()
        self.assertEqual(self.mats(), {'2': ['PETG', 250]})
        self.assertIn('page filtemp', drain(self.panel))
        self.assertEqual(self.title(), '"New spool in slot 3 – which material?"')
        self.s.handle('filtemp:toggle 2')                         # no row: nothing to toggle
        self.s.handle('filtemp:pick 3')
        settle()
        self.assertEqual(self.mats(), {'2': ['PETG', 250], '3': ['ABS · ASA · PA', 270]})
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp2 VALUE=250',
                                          'SAVE_VARIABLE VARIABLE=arco_ams_temp3 VALUE=270'])
        self.assertEqual(self.panel.current_page, 'home')


class NoTemperaturePage(Base):
    fw = '0.6.5'                                              # no filtemp: the buttons on the confirm page

    def tap(self, i):
        x, y, w, h = self.s.confirm_choice_boxes()[i]
        self.s.on_frame(Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()

    def test_confirm_choices_slot_by_slot(self):
        self.ams([True, True, True, False])
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.panel.desired[('confirm', 't_title', 'txt')], '"New spool in slot 2 – which material?"')
        self.tap(0)
        self.assertEqual(self.mats(), {'2': ['PLA', 230]})
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.panel.desired[('confirm', 't_title', 'txt')], '"New spool in slot 3 – which material?"')
        self.s.handle('confirm:no')                               # Cancel: put off, back home
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.s.spools()['queue'], [])
        self.tick()
        self.assertEqual(self.panel.current_page, 'home')
        self.assertEqual(self.mats(), {'2': ['PLA', 230]})


if __name__ == '__main__':
    unittest.main()
