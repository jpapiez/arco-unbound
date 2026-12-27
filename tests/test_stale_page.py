"""A page report the panel sent before it got our `page` command must not be taken for the page shown: after the first
setup the start page's spools were drawn over the dialog "Name your printer" (test printer, 2026-12-26)."""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arcoscreen import own_hmi, panel as panel_mod, tjc                       # noqa: E402
from test_ownpanel import drain, make_screen, run                         # noqa: E402

PAINTED = own_hmi.PAINTED
HOME = PAINTED['designs']['unbound']['first_page'] + PAINTED['pages'].index('home')
MOVE = PAINTED['designs']['unbound']['first_page'] + PAINTED['pages'].index('move')
CONFIRM = PAINTED['designs']['unbound']['first_page'] + PAINTED['pages'].index('confirm')


class StalePage(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.p, _, _ = make_screen(self.tmp)
        self.p.coming_max = panel_mod.COMING_MAX
        self.s.settings.set('theme', 0)
        self.s.note_panel_fw('0.7.5')
        self.assertTrue(self.s.machine)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_end_of_the_setup_draws_nothing_over_the_dialog(self):
        self.p.page_detected(own_hmi.PAGES['wifi'])
        drain(self.p)
        self.s.handle('setup:done')                      # the panel's key: this event, then `page home`
        self.assertEqual(self.p.current_page, 'confirm')
        self.p.page_detected(HOME)                       # the start page's report, sent before our `page confirm`
        self.assertEqual(self.p.current_page, 'confirm')
        cmds = drain(self.p)
        after = cmds[cmds.index('page u_confirm'):]
        self.assertEqual([c for c in after if c.startswith(('fill 516,126,', 'fill 496,278,'))], [])      # head and bed
        self.p.page_detected(CONFIRM)                    # now it is there; from here every report counts again
        self.p.page_detected(HOME)
        self.assertEqual(self.p.current_page, 'home')

    def test_the_panel_is_asked_when_our_page_is_never_reported(self):
        self.p.coming_max = 0.05
        self.p.goto('confirm')
        drain(self.p)
        self.p.page_detected(HOME)
        self.assertEqual(self.p.current_page, 'confirm')
        run(asyncio.sleep(0.15))
        self.assertEqual(drain(self.p).count('sendme'), 1)
        self.p.page_detected(HOME)                       # its answer is believed
        self.assertEqual(self.p.current_page, 'home')

    def test_lost_commands_are_sent_again(self):
        """0x24 = the panel's serial buffer ran over; the panel says so in spite of bkcmd=0"""
        frames = tjc.FrameParser().feed(b'\x24\xff\xff\xff\x66\x24\xff\xff\xff')
        self.assertEqual([f.kind for f in frames], ['overflow', 'page'])
        self.p.goto('home')
        drain(self.p)
        self.p.store.held[3] = 'a text that may not have arrived'
        self.s.on_frame(frames[0])
        self.assertEqual(self.p.store.held, {})
        self.assertTrue(any(c.startswith('home.t_noz.txt=') or 't_noz.txt=' in c for c in drain(self.p)))
        self.s.on_frame(frames[0])                       # not in a circle
        self.assertEqual(drain(self.p), [])

    def test_a_page_the_panel_names_itself_is_believed(self):
        self.p.goto('saver')
        self.p.command('page boot.va_back.val')
        self.p.page_detected(HOME)
        self.assertEqual(self.p.current_page, 'home')

    def event(self, text):
        self.s.on_frame(SimpleNamespace(kind='event', value=text))

    def test_a_page_names_itself_ahead_of_its_number(self):
        """the order on the wire: @move:open, then the page number. The head stayed off the map until the first move"""
        for pos, colour in (((150, 150), None), ((122, 322), 65056)):
            self.p.page_detected(HOME)
            self.s.state['toolhead'] = {'homed_axes': 'xyz', 'position': [*pos, 20, 0]}
            self.s.state['gcode_move'] = {'gcode_position': [*pos, 20, 0]}
            drain(self.p)
            self.event('move:open')
            self.assertEqual(self.p.current_page, 'move')
            self.p.page_detected(MOVE)
            marks = [c for c in drain(self.p) if c.startswith('cirs ')]
            self.assertEqual(len(marks), 3, marks)                               # drawn, and drawn once
            if colour:
                self.assertTrue(marks[0].endswith(',%d' % colour), marks)        # behind the bed: yellow

    def test_home_on_the_start_page_paints_it_again(self):
        """the panel paints the page anew and empty, and reports the number the host knows already (2026-12-27: no spools,
        no head, "80 80" instead of the temperatures)"""
        self.p.goto('move')
        self.p.page_detected(MOVE)
        self.p.page_detected(HOME)
        first = [c for c in drain(self.p) if c.startswith(('fill', 'xstr', 't_', 'cirs'))]
        self.p.page_detected(HOME)
        again = drain(self.p)
        self.assertGreater(len(first), 40)
        self.assertEqual([c for c in first if c not in again and 'home.' not in c], [])

    def test_an_answer_that_was_asked_for_paints_nothing(self):
        self.p.goto('home')
        self.p.page_detected(HOME)                       # the page's own report
        drain(self.p)
        self.p.command('sendme')
        self.p.page_detected(HOME)
        self.assertEqual(drain(self.p), ['sendme'])
        self.p.goto('home')                              # twice in a row: two reports
        self.p.goto('home')
        drain(self.p)
        self.p.page_detected(HOME)
        self.p.page_detected(HOME)
        self.assertEqual(drain(self.p), [])

    def test_the_print_page_goes_by_its_own_name(self):
        self.p.page_detected(HOME)
        self.event('print:open')
        self.assertEqual(self.p.current_page, 'printing')

    def test_an_open_event_from_before_our_page_changes_nothing(self):
        self.p.goto('confirm')
        self.event('move:open')
        self.assertEqual(self.p.current_page, 'confirm')


if __name__ == '__main__':
    unittest.main()
