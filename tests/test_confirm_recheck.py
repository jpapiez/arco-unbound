"""A question can stand for minutes: what it was asked under (no print, a paused print for loading / unloading) is
asked again when "Yes" comes (confirm's guard=, ownams.ams_run), and a double tap on Start starts one print.
py tests/test_confirm_recheck.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, tjc                                        # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, settle            # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def methods(self):
        return [m for m, _ in self.s.mr.calls]

    def title(self):
        return self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"')

    def body(self):
        return self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"').replace('\\r', ' ')

    def flat(self, key):
        """a text as body() gives it back: the host breaks long lines with \\r"""
        return self.s.msg(key).replace('\r', ' ')

    def print_state(self, state):
        self.s.state['print_stats'] = {'state': state}

    def event(self, text):
        self.s.handle(text)
        settle()

    def yes(self):
        self.event('confirm:yes')


class AmsQuestions(Base):
    def setUp(self):
        super().setUp()
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = dict(AMS_STATE)            # slot 2 is in the head
        self.panel.page_detected(own_hmi.PAGES['ams'])
        drain(self.panel)

    def test_yes_after_the_print_resumed_sends_nothing(self):
        """the audit case: paused, "Unload slot 2?" opened, the print resumed, then Yes -- P1 B2 S230 went into
        the running print and cut its filament"""
        self.s.settings.set('ams_mat', {'2': ['PLA', 230]})
        self.print_state('paused')
        self.event('ams:unload 2')
        self.assertEqual(self.title(), 'Unload slot 2?')
        self.print_state('printing')                       # resumed from Mainsail meanwhile
        self.yes()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), self.s.msg('f_busy_t'))
        self.assertEqual(self.body(), self.flat('a_print_b'))      # the notice of the tap itself

    def test_yes_in_the_pause_still_unloads(self):
        self.s.settings.set('ams_mat', {'2': ['PLA', 230]})
        self.print_state('paused')
        self.event('ams:unload 2')
        self.yes()
        self.assertEqual(self.scripts(), ['P1 B2 S230'])

    def tap_choice(self, i):
        x, y, w, h = self.s.confirm_choice_boxes()[i]
        self.s.on_frame(tjc.Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()

    def test_material_answer_after_the_print_resumed_sends_nothing(self):
        """the material question is the second page in between: the job itself asks again (ams_run)"""
        self.print_state('paused')
        self.event('ams:load 1')
        self.assertEqual(self.title(), 'Material in slot 1?')
        self.print_state('printing')
        self.tap_choice(0)
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.body(), self.flat('a_print_b'))

    def test_material_answer_in_the_pause_still_loads(self):
        self.print_state('paused')
        self.event('ams:load 1')
        self.tap_choice(0)
        self.assertEqual(self.scripts(), ['P1 T1 S230'])

    def test_unload_all_is_refused_when_a_print_started(self):
        self.s.settings.set('ams_mat', {'2': ['PLA', 230]})
        self.event('ams:unall')
        self.print_state('paused')                         # unloading everything is not allowed in a pause
        self.yes()
        self.assertEqual(self.scripts(), [])
        # not "loading and unloading work while paused": this one does not (audit 2026-11-26)
        self.assertEqual(self.body(), self.flat('busy_print_b'))


class OtherQuestions(Base):
    def test_calibration(self):
        self.panel.page_detected(own_hmi.PAGES['calib'])
        self.event('calib:screws')
        self.assertEqual(self.title(), self.s.msg('c_screws_t'))
        self.print_state('printing')
        self.yes()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.title(), self.s.msg('busy_print_t'))

    def test_calibration_still_runs_when_nothing_changed(self):
        self.panel.page_detected(own_hmi.PAGES['calib'])
        self.event('calib:screws')
        self.yes()
        self.assertTrue(any('SCREWS_TILT_CALCULATE' in s for s in self.scripts()), self.scripts())

    def test_save_config_from_the_result_page(self):
        self.s.view_kind, self.s.view_back = 'mesh', 'calib'
        self.s.view_event('a', '')
        self.assertEqual(self.title(), self.s.msg('c_save_t'))
        self.print_state('paused')
        self.yes()
        self.assertNotIn('SAVE_CONFIG', self.scripts())
        self.assertEqual(self.title(), self.s.msg('busy_print_t'))

    def test_belt_tension(self):
        self.s.maint_run('belt')
        self.print_state('printing')
        self.yes()
        self.assertNotIn('BELT_TENSION', self.scripts())
        self.assertEqual(self.title(), self.s.msg('busy_print_t'))

    def test_reboot(self):
        self.s.power_ask('reboot')
        self.print_state('printing')
        self.yes()
        self.assertNotIn('machine.reboot', self.methods())
        self.assertEqual(self.body(), self.flat('pw_busy_b'))

    def test_klipper_restart(self):
        self.s.ask_restart(firmware=True)
        self.print_state('paused')
        self.yes()
        self.assertNotIn('printer.firmware_restart', self.methods())
        self.assertEqual(self.body(), self.flat('rst_print_b'))

    def test_filament_page_material_answer(self):
        """the filament page without an AMS: load asks the material on a page of its own, then heats and loads"""
        self.panel.page_detected(own_hmi.PAGES['filament'])
        self.event('fil:load')
        self.print_state('printing')
        x, y, w, h = self.s.confirm_choice_boxes()[0]
        self.s.on_frame(tjc.Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()
        self.assertEqual(self.scripts(), [])


class StartOnce(Base):
    def setUp(self):
        super().setUp()
        self.s.open_job('benchy.gcode', {})
        self.panel.page_detected(own_hmi.PAGES['job'])
        drain(self.panel)

    def starts(self):
        return [p for m, p in self.s.mr.calls if m == 'printer.print.start']

    def test_double_tap_sends_one_start(self):
        self.s.handle('job:start')
        self.s.handle('job:start')                         # the second tap before the first call went out
        settle()
        self.assertEqual(self.starts(), [{'filename': 'benchy.gcode'}])

    def test_a_tap_right_after_the_start_sends_nothing(self):
        """Moonraker answered, but its status update ("printing") is not here yet"""
        self.event('job:start')
        self.event('job:start')
        self.assertEqual(len(self.starts()), 1)

    def test_start_is_free_again_once_the_print_state_moved(self):
        """the hold ends with the first print state change: a print that ended at once can start again"""
        self.event('job:start')
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'benchy.gcode'}})
        self.s.merge({'print_stats': {'state': 'error'}})
        settle()
        self.s.open_job('benchy.gcode', {})
        self.panel.page_detected(own_hmi.PAGES['job'])
        self.event('job:start')
        self.assertEqual(len(self.starts()), 2)

    def test_a_failed_start_can_be_tried_again(self):
        self.s.mr.fail.add('printer.print.start')
        self.event('job:start')
        self.s.mr.fail.discard('printer.print.start')
        self.event('job:start')
        self.assertEqual(len(self.starts()), 2)


if __name__ == '__main__':
    unittest.main()
