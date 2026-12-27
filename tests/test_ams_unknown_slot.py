"""Loading a slot while the head sensor sees filament whose slot arco_ams does not know: the display asks once
whether it comes from that slot (ownams.ams_ask_head). Yes names the slot to arco_ams first (ARCO_AMS_SET_LOADED:
while the slot is unknown the driver refuses every load and change, 2026-12-01) and then loads as before, No points to
"Unload all" and sends nothing; a known slot, an empty head and no AMS behave as before. Unloading a slot asks the
same question.
py tests/test_ams_unknown_slot.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, textfit, tjc                               # noqa: E402
from arcoscreen.ownpanel import MSG                                        # noqa: E402
from test_ownpanel import AMS_STATE, drain, make_screen, settle            # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.s.ams_obj = 'arco_ams'
        # filament in the head, its slot unknown; slots 1 and 2 hold a spool
        self.s.state['arco_ams'] = dict(AMS_STATE, loaded=None, filament_present=True)
        self.s.settings.set('ams_mat', {'1': ['PLA', 230], '2': ['PETG', 250]})
        self.panel.page_detected(own_hmi.PAGES['ams'])
        drain(self.panel)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def txt(self, name):
        return self.panel.desired.get(('confirm', name, 'txt'), '').strip('"').replace('\\r', ' ').replace('\\"', '"')

    def flat(self, key, *args):
        text = self.s.msg(key, *args) if args else self.s.msg(key)
        return text.replace('\r', ' ')

    def event(self, text):
        self.s.handle(text)
        settle()

    def asked(self):
        return self.panel.current_page == 'confirm' and self.txt('t_title') == self.flat('a_hq_t')


class Question(Base):
    def test_unknown_slot_asks_before_anything_is_sent(self):
        self.event('ams:load 1')
        self.assertTrue(self.asked())
        self.assertEqual(self.txt('t_body'), self.flat('a_hq_b', 1))
        self.assertEqual(self.txt('b_yes'), self.flat('a_hq_yes', 1))
        self.assertEqual(self.txt('b_no'), self.flat('a_hq_no'))
        self.assertEqual(self.scripts(), [])

    def test_loaded_zero_counts_as_unknown(self):
        self.s.state['arco_ams']['loaded'] = 0
        self.event('ams:load 2')
        self.assertTrue(self.asked())
        self.assertEqual(self.txt('t_body'), self.flat('a_hq_b', 2))

    def test_yes_loads_the_slot(self):
        self.event('ams:load 1')
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=1', 'P1 T1 S230'])

    def test_yes_with_the_material_unknown_asks_for_it_then_loads(self):
        self.s.settings.set('ams_mat', {})
        self.s.panel_has = lambda page: False          # the host-drawn material question on the confirm page
        self.event('ams:load 1')
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=1'])     # named at once, loaded after the answer
        self.assertEqual(self.txt('t_title'), self.flat('l_material', 1))
        x, y, w, h = self.s.confirm_choice_boxes()[0]
        self.s.on_frame(tjc.Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()
        t = self.s.mat_choices[0][0]
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=1', 'P1 T1 S%d' % t])

    def test_no_sends_nothing_and_points_to_unload_all(self):
        self.event('ams:load 1')
        self.event('confirm:no')
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.txt('t_title'), self.flat('a_hq_other_t'))
        self.assertEqual(self.txt('t_body'), self.flat('a_hq_other_b'))
        self.assertEqual(self.s.confirm_back, 'ams')
        self.event('confirm:no')                       # Close: back to the AMS page, still nothing sent
        self.assertEqual(self.panel.current_page, 'ams')
        self.assertEqual(self.scripts(), [])

    def test_yes_after_a_print_started_sends_nothing(self):
        self.event('ams:load 1')
        self.s.state['print_stats'] = {'state': 'printing'}
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.txt('t_title'), self.flat('f_busy_t'))

    def test_asked_in_a_pause_too_and_yes_loads(self):
        self.s.state['print_stats'] = {'state': 'paused'}
        self.event('ams:load 2')
        self.assertTrue(self.asked())
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=2', 'P1 T2 S250'])

    def test_naming_the_slot_failed_loads_nothing_and_says_why(self):
        self.s.mr.fail.add('printer.gcode.script')
        self.event('ams:load 1')
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=1'])
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.txt('t_title'), self.flat('a_hq_t'))
        self.assertTrue(self.txt('t_body').startswith(self.flat('a_fail', '')))


class Unload(Base):
    def test_unload_of_a_slot_asks_the_same_question(self):
        self.event('ams:unload 1')
        self.assertTrue(self.asked())
        self.assertEqual(self.txt('t_body'), self.flat('a_hq_b', 1))
        self.assertEqual(self.scripts(), [])

    def test_yes_names_the_slot_then_unloads_it(self):
        self.event('ams:unload 1')
        self.event('confirm:yes')
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_LOADED SLOT=1', 'P1 B1 S230'])

    def test_no_sends_nothing_and_points_to_unload_all(self):
        self.event('ams:unload 2')
        self.event('confirm:no')
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.txt('t_title'), self.flat('a_hq_other_t'))
        self.assertEqual(self.txt('t_body'), self.flat('a_hq_other_ub'))

    def test_an_empty_head_unloads_without_a_question(self):
        self.s.state['arco_ams']['filament_present'] = False
        self.event('ams:unload 1')
        self.assertFalse(self.asked())
        self.assertEqual(self.scripts(), ['P1 B1 S230'])


class HeadLine(Base):
    def head(self):
        return self.panel.desired.get(('ams', 't_head', 'txt'), '').strip('"')

    def test_the_unknown_slot_is_said_on_the_ams_page(self):
        self.s.state['arco_ams']['loaded_unknown'] = True
        self.s.render_ams()
        self.assertEqual(self.head(), self.flat('a_head_unknown'))

    def test_filament_without_a_slot_is_unknown_too(self):
        self.s.render_ams()
        self.assertEqual(self.head(), self.flat('a_head_unknown'))

    def test_a_known_slot_and_an_empty_head_as_before(self):
        self.s.state['arco_ams']['loaded'] = 2
        self.s.render_ams()
        self.assertEqual(self.head(), self.flat('a_head_slot', 2))
        self.s.state['arco_ams']['filament_present'] = False
        self.s.render_ams()
        self.assertEqual(self.head(), self.flat('a_head_no'))

    def test_the_status_field_is_asked_for(self):
        from arcoscreen import ownams
        self.assertIn('loaded_unknown', ownams.AMS_FIELDS)


class AsBefore(Base):
    def test_known_slot_loads_without_a_question(self):
        self.s.state['arco_ams']['loaded'] = 1
        self.event('ams:load 1')
        self.assertFalse(self.asked())
        self.assertEqual(self.scripts(), ['P1 T1 S230'])

    def test_known_other_slot_changes_without_a_question(self):
        self.s.state['arco_ams']['loaded'] = 2
        self.event('ams:load 1')
        self.assertFalse(self.asked())
        self.assertEqual(self.scripts(), ['P1 T1 S230'])

    def test_empty_head_loads_without_a_question(self):
        self.s.state['arco_ams']['filament_present'] = False
        self.event('ams:load 1')
        self.assertFalse(self.asked())
        self.assertEqual(self.scripts(), ['P1 T1 S230'])

    def test_no_ams_is_refused_as_before(self):
        self.s.state['arco_ams']['connected'] = False
        self.event('ams:load 1')
        self.assertFalse(self.asked())
        self.assertEqual(self.txt('t_title'), self.flat('a_off_t'))
        self.assertEqual(self.scripts(), [])

    def test_empty_slot_is_refused_as_before(self):
        self.event('ams:load 3')
        self.assertFalse(self.asked())
        self.assertEqual(self.txt('t_title'), self.flat('a_empty_t', 3))


class Texts(unittest.TestCase):
    TITLE_W, BUTTON_W = 492, 234                       # own_hmi sizes of confirm.t_title and confirm.b_yes / b_no

    def test_six_languages(self):
        for key in ('a_hq_t', 'a_hq_b', 'a_hq_yes', 'a_hq_no', 'a_hq_other_t', 'a_hq_other_b', 'a_hq_other_ub',
                    'a_head_unknown'):
            self.assertEqual(len(MSG[key]), 6, key)
            for text in MSG[key]:
                self.assertTrue(text.strip(), key)

    def test_the_head_line_and_the_unload_hint_are_in_the_font_and_fit(self):
        head_w = own_hmi.SIZES['ams']['t_head'][0] - 2
        for i, line in enumerate(MSG['a_head_unknown']):
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, line), line)
            self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, line), head_w, line)
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, MSG['a_hq_other_ub'][i]), MSG['a_hq_other_ub'][i])

    def test_title_and_buttons_fit(self):
        for i, (title, yes, no) in enumerate(zip(MSG['a_hq_t'], MSG['a_hq_yes'], MSG['a_hq_no'])):
            font = 12 if i in (2, 3) else 14            # Chinese in the bold font that holds it
            self.assertLessEqual(textfit.width(font, title), self.TITLE_W, title)
            self.assertLessEqual(textfit.width(font, MSG['a_hq_other_t'][i]), self.TITLE_W)
            self.assertLessEqual(textfit.width(font, yes % 4), self.BUTTON_W, yes)
            self.assertLessEqual(textfit.width(font, no), self.BUTTON_W, no)


if __name__ == '__main__':
    unittest.main()
