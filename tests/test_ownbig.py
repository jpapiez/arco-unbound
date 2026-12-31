"""The start page and the print page of Flexit since display 0.7.8 (arcoscreen/ownbig.py): what is drawn, that only what
changed is sent, that everything stays on its field and in the fonts the panel has."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_ownlook import Base, own_hmi, ownlook                                     # noqa: E402
from arcoscreen import fontmetrics, lookfile, ownbig, ownpanel, textfit              # noqa: E402

XSTR = re.compile(r'xstr (\d+),(\d+),(\d+),(\d+),(\d+),(\w+),0,(\d),1,3,"(.*)"$', re.S)
FILL = re.compile(r'fill (\d+),(\d+),(\d+),(\d+),(\w+)$')


class Canvas(object):
    """the colour of every fourth pixel after the fills, to compare a page built bit by bit with one drawn at once"""
    N = 2

    def __init__(self):
        self.px = {}

    def draw(self, cmds):
        for c in cmds:
            m = FILL.match(c)
            if m:
                x, y, w, h = (int(v) for v in m.groups()[:4])
                for u in range(x + x % self.N, x + w, self.N):
                    for v in range(y + y % self.N, y + h, self.N):
                        self.px[u, v] = m.group(5)
        return self


class BigTest(Base):
    def screen(self, **kw):
        s = super().screen(**kw)
        s.panel_fw = '0.7.8'
        s.look_pages()
        s.klippy, s.ams_obj, s.objects = 'ready', True, ['arco_ams']
        s.chamber = 'temperature_sensor chamber'
        s.state.update({'extruder': {'temperature': 175.0, 'target': 350}, 'heater_bed': {'temperature': 70.0, 'target': 0},
                        s.chamber: {'temperature': 34.0},
                        'arco_ams': {'connected': True, 'responsive': True, 'slots': [True, True, False, True], 'loaded': 2}})
        return s

    def page(self, s, name):
        s.panel.goto(name)
        self.out(s)
        s.panel.page_detected(own_hmi.PAGES[name])
        return self.out(s)

    def texts(self, cmds):
        return [m.group(8) for m in map(XSTR.match, cmds) if m]

    def test_start_page(self):
        s = self.screen()
        s.mach = {}
        s.panel.goto('home')
        self.out(s)
        s.mach = {}
        s.render_home()
        s.render_ams_lights()
        got = self.out(s)
        self.assertFalse([c for c in got if re.search(r'\b[ltjk]_(noz|bed|cham|noams)', c)])
        for word in ('175°', '70°', '34°', 'Nozzle', 'to 350°', 'off', 'Chamber', 'loaded', 'ready', 'empty'):
            self.assertIn(word, self.texts(got))
        self.assertIn('fill 72,52,360,124,c_b1', got)                      # half of 350 degrees, half of the field
        self.assertIn('fill 253,284,177,68,c_ha', got)                     # the loaded spool
        s.render_home()
        s.render_ams_lights()
        self.assertEqual(self.out(s), [])                                  # nothing new, nothing sent

    def test_a_field_built_bit_by_bit_is_the_field_drawn_at_once(self):
        for name, _, top, tick, field, digits, font in ownbig.TEMPS:
            goal = None if name == 'cham' else 60
            words = lambda t: (int(round(field[2] * t / top)), '%d°' % t, goal, 'to 60°' if goal else '', 'x')   # noqa: E731
            empty = ['fill %d,%d,%d,%d,c_fe' % field]
            step, old = Canvas().draw(empty), None
            for t in (20, 21, 40, 39, 75, 60, 22):
                new = words(t)
                step.draw(ownbig.BigMixin.temp_field(name, top, tick, field, digits, font, new, old))
                old = new
                once = Canvas().draw(empty + ownbig.BigMixin.temp_field(name, top, tick, field, digits, font, new, None))
                self.assertEqual(step.px, once.px, (name, t))

    def test_what_lies_under_a_text_is_painted_before_it_is_written_again(self):
        for name, _, top, tick, field, digits, font in ownbig.TEMPS:
            for a, b in ((20, 21), (60, 90), (90, 60)):
                at = [(int(round(field[2] * t / top)), '%d°' % t, None, '', 'Name') for t in (a, b)]
                cmds = ownbig.BigMixin.temp_field(name, top, tick, field, digits, font, at[1], at[0])
                clear = Canvas().draw(cmds).px
                for m in filter(None, map(XSTR.match, cmds)):
                    x, y, w, h = (int(v) for v in m.groups()[:4])
                    self.assertIn((x + x % 2, y + y % 2), clear)
                    self.assertIn(((x + w - 1) // 2 * 2, (y + h - 1) // 2 * 2), clear)

    def test_the_wall(self):
        s = self.screen()
        empty = ['fill %d,%d,%d,%d,c_fe' % ownbig.FIELD]
        for steps in ((0, .01, .02, .3, .31, .52, .99, 1), (.6, .1, .2)):
            s.mach, step = {}, Canvas().draw(empty)
            for share in steps:
                step.draw(s.wall(share, '%d%%' % int(share * 100)))
                self.assertEqual(s.wall(share, '%d%%' % int(share * 100)), [])
                s2 = s.mach
                s.mach = {}
                once = Canvas().draw(empty + s.wall(share, '%d%%' % int(share * 100)))
                s.mach = s2
                self.assertEqual(step.px, once.px, share)
        x, y, w, h = ownbig.FIELD
        self.assertTrue(all(x <= u < x + w and y <= v < y + h for u, v in step.px))

    def test_print_page(self):
        s = self.screen()
        s.state.update(print_stats={'state': 'printing', 'filename': 'tower.gcode', 'print_duration': 600,
                                    'info': {'current_layer': 7, 'total_layer': 70}},
                       display_status={'progress': .5}, virtual_sdcard={'progress': .5})
        s.panel.goto('printing')
        self.out(s)
        s.mach = {}
        s.render_printing()
        got = self.out(s)
        for word in ('50%', 'tower', 'Layer 7 / 70', '175/350°'):
            self.assertIn(word, self.texts(got))
        self.assertFalse([c for c in got if re.search(r'\bt_(i\d|pct|file|state)\b', c)])
        s.render_printing()
        self.assertEqual(self.out(s), [])
        self.assertEqual(s.thumb_place('printing'), ownbig.MODEL)
        self.assertEqual(s.thumb_place('job'), own_hmi.PICTURES['thumb_box'])

    def test_speed_and_acceleration_beside_the_name(self):
        s = self.screen()
        s.state.update(print_stats={'state': 'printing', 'filename': 'a_very_long_name_of_a_file_that_goes_on.gcode'},
                       motion_report={'live_velocity': 1000}, toolhead={'max_accel': 40000})
        self.page(s, 'printing')
        s.mach = {}
        s.render_printing()
        line = [c for c in self.out(s) if 'mm/s' in c]
        self.assertEqual(len(line), 1)
        self.assertIn(',c_sl,c_fe,2,1,1,"1000 mm/s · 40 000 mm/s²"', line[0])      # its ground in the same command
        self.assertLessEqual(textfit.width(4, '1000 mm/s · 40 000 mm/s²'), ownbig.MOTION[2])
        self.assertLessEqual(ownbig.FILE[0] + ownbig.FILE[2], ownbig.MOTION[0])
        s.pr_moved = (0.0, None)
        s.state['motion_report'] = {'live_velocity': 60}
        s.render_printing()
        self.assertEqual(len(self.out(s)), 1)                                       # nothing else is drawn again

    def test_an_older_display_keeps_its_pages(self):
        s = self.screen()
        s.panel_fw = '0.7.7'
        s.look_pages()
        self.assertFalse(s.big)
        s.panel.goto('home')
        self.assertIn('j_noz.val=50', self.out(s))
        self.assertEqual(s.thumb_place('printing'), own_hmi.PICTURES['thumb_box'])

    def test_every_word_fits_in_every_language(self):
        s = self.screen()
        say = ownpanel.MSG
        for k in range(6):
            t = lambda key, *a: (say[key][k] % a) if a else say[key][k]                                      # noqa: E731
            places = [(ownbig.LEFT[2], t('pr_left', '123:59 h')), (ownbig.ETA[2], t('pr_eta', '23:59')),
                      (ownbig.LAYER[2], t('pr_layer', 1234, 1234)), (88, t('m_noz')), (88, t('m_bed')), (94, '350/350°'),
                      (146, t('m_to', 350)), (146, t('m_off')), (146, t('m_cham')), (97, t('m_loaded')),
                      (97, t('m_ready')), (97, t('a_empty'))]
            for room, text in places:
                cmd = ownbig.write((0, 0, room, 40), text, 'c_sl')[0]
                self.assertEqual(XSTR.match(cmd).group(8), text, (k, text))
            for key in ('no_ams', 'no_ams_mute', 'm_fil_out'):
                cmd = ownbig.write((0, 0, 620, 60), t(key), 'c_sl')[0]
                self.assertEqual(XSTR.match(cmd).group(8), t(key))
        del s

    def test_figures_are_in_their_fonts(self):
        self.assertTrue(textfit.holds(ownbig.LARGE, '0123456789%°–'))
        self.assertTrue(textfit.holds(ownbig.FLEX, '0123456789°–ABCNn'))
        for box, font, text in ((ownbig.TEMPS[0][5], ownbig.LARGE, '350°'), (ownbig.TEMPS[1][5], ownbig.FLEX, '140°'),
                                (ownbig.PERCENT, ownbig.LARGE, '100%')):
            self.assertLessEqual(textfit.width(font, text), box[2])
            self.assertEqual(fontmetrics.HEIGHTS[font], box[3])

    def test_the_wall_leaves_the_percentage_readable(self):
        for name, look in lookfile.SETS.items():
            n = look.values()
            rgb = lambda v: '#%02x%02x%02x' % ((v >> 11) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31)   # noqa: E731
            self.assertGreaterEqual(lookfile.contrast(rgb(n['c_sl']), rgb(n['c_wb'])), lookfile.FIGURES - .25, name)
            self.assertNotEqual(n['c_wb'], n['c_fe'], name)


if __name__ == '__main__':
    unittest.main()
