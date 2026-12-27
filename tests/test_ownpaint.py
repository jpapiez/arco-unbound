"""The painted pages of the designs Unbound and Graphite (arcoscreen/ownpaint.py, display 0.7.5)."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arcoscreen import lookfile, own_hmi, ownpaint                    # noqa: E402
from arcoscreen.ownpaint import PAINTED, PICS, OldPages, Painter       # noqa: E402

DESIGNS = ('unbound', 'graphite')


def key_of(design, page='settings'):
    """(name, record) of a key painted as a round shape that shows when the page opens"""
    return next((n, k) for n, k in PAINTED['designs'][design]['pages'][page]['keys'].items() if k[1] and not k[17])


class Data(unittest.TestCase):
    def test_the_component_lies_inside_the_round_shape(self):
        """a component is a rectangle: drawn as large as its key it would be square for a moment"""
        for design in DESIGNS:
            for page, p in PAINTED['designs'][design]['pages'].items():
                for name, k in p['keys'].items():
                    if not k[1]:
                        continue
                    x, y, w, h = k[11:15]
                    cx, cy, cw, ch = k[7], k[8], k[9], k[10]
                    self.assertTrue(x <= cx and y <= cy and cx + cw <= x + w and cy + ch <= y + h, (design, page, name))
                    self.assertTrue(cw < w and ch < h, (design, page, name))

    def test_every_variable_has_a_colour(self):
        for design in DESIGNS:
            have = set(next(iter(lookfile.READY[design].values())).values())
            text = repr(PAINTED['designs'][design]) + (repr(own_hmi.UNBOUND['drawings']) if design == 'unbound' else '')
            var = PAINTED['designs'][design]['var']
            used = set(re.findall(r"(?<![\w.])%s[a-z][a-z0-9]*" % var, text))
            self.assertFalse(used - have, design)

    def test_every_key_the_host_knows_is_there(self):
        for design in DESIGNS:
            for page, p in PAINTED['designs'][design]['pages'].items():
                buttons = {n for n, o in own_hmi.OBJECTS.get(page, {}).items() if o[1] == 'button'}
                self.assertFalse(buttons - set(p['keys']), (design, page))


class Translate(unittest.TestCase):
    def test_a_hidden_photo_leaves_the_ground_not_a_black_field(self):
        for design, ground in (('unbound', 'n_cc'), ('graphite', 'g_cc')):
            for on in (0, 1):
                self.assertEqual(Painter(design)('vis p_photo,%d' % on, 'mcuhelp'), ['vis p_photo,%d' % on, 'fill 36,36,732,322,' + ground])

    def test_page_names(self):
        p = Painter('unbound')
        first = PAINTED['designs']['unbound']['first_page']
        self.assertEqual(p('page home', 'more'), ['page u_home'])
        self.assertEqual(p('page boot', 'home'), ['page boot'])
        self.assertEqual(p('page boot.va_back.val', 'saver'), ['page boot.va_back.val'])
        self.assertEqual(p('temps.t_tn.txt="see home.b_print"', 'home'), ['u_temps.t_tn.txt="see home.b_print"'])
        self.assertEqual(p('kbd.va_cmp.val=temps.t_nv.id', 'temps'), ['u_kbd.va_cmp.val=u_temps.t_nv.id'])
        self.assertEqual(p('kbd.va_pg.val=%d' % own_hmi.PAGES['temps'], 'temps'),
                         ['u_kbd.va_pg.val=%d' % (first + PAINTED['pages'].index('temps'))])
        self.assertEqual(p('boot.va_theme.val=1', 'home'), ['boot.va_theme.val=1'])
        g = Painter('graphite')
        self.assertEqual(g('page home', 'more'), ['page home'])
        self.assertEqual(g('kbd.va_pg.val=%d' % own_hmi.PAGES['temps'], 'temps'),
                         ['kbd.va_pg.val=%d' % own_hmi.PAGES['temps']])

    def test_a_chosen_key_is_painted_before_its_component(self):
        for design in DESIGNS:
            p, (name, k) = Painter(design), key_of(design)
            hot = PAINTED['designs'][design]['pages']['settings']['hot']
            out = p('%s.picc=settings.picc2' % name, 'settings')
            self.assertEqual(out[:2], ['%s.bco=%s' % (name, k[5]), '%s.pco=%s' % (name, k[6])])
            self.assertEqual(out[2:5], ['c_fk=%d' % (100 + k[0]), 'click %s,1' % hot, 'ref ' + name])
            self.assertEqual(p('%s.picc=settings.picc2' % name, 'settings'), [])        # chosen already
            back = p('%s.picc=settings.pic' % name, 'settings')
            self.assertIn('%s.bco=%s' % (name, k[3]), back)
            self.assertIn('c_fk=%d' % k[0], back)

    def test_a_key_that_comes_back(self):
        for design in DESIGNS:
            p, (name, k) = Painter(design), key_of(design)
            self.assertEqual(p('vis %s,1' % name, 'settings'), [])                       # it shows already
            out = p('vis %s,0' % name, 'settings')
            self.assertEqual(out[0], 'vis %s,0' % name)
            self.assertEqual(out[1], 'fill %d,%d,%d,%d,%s' % (tuple(k[11:15]) + (k[15],)))
            self.assertEqual(p('vis %s,0' % name, 'settings'), [])
            out = p('vis %s,1' % name, 'settings')
            self.assertLess(out.index('c_fk=%d' % k[0]), out.index('vis %s,1' % name))   # never the bare rectangle

    def test_a_key_of_another_page_only_gets_its_colours(self):
        p, (name, k) = Painter('unbound'), key_of('unbound')
        self.assertEqual(p('settings.%s.picc=settings.picc2' % name, 'home'),
                         ['u_settings.%s.bco=%s' % (name, k[5]), 'u_settings.%s.pco=%s' % (name, k[6])])

    def test_marks_become_variables_but_not_in_texts(self):
        p, mark = Painter('graphite'), PICS['colours'][2]
        self.assertEqual(p('fill 1,2,3,4,%d' % mark['card'], 'home'), ['fill 1,2,3,4,g_cc'])
        self.assertEqual(p('xstr 1,2,3,4,7,%d,0,0,0,3,"a,%d"' % (mark['text'], mark['card']), 'home'),
                         ['xstr 1,2,3,4,7,g_tx,0,0,0,3,"a,%d"' % mark['card']])
        self.assertEqual(p('fill 1,2,3,4,%d' % mark['danger'], 'home'),
                         ['fill 1,2,3,4,%d' % PICS['colours'][1]['danger']])             # red stays red

    def test_the_worm_of_the_dialog(self):
        p = Painter('unbound')
        self.assertEqual(p('confirm.p_worm.pic=%d' % PICS['think_base'], 'confirm'), [])
        out = p('vis p_worm,1', 'confirm')
        self.assertTrue(out[0].startswith('fill ') and out[0].endswith(',n_bb'))
        self.assertGreater(len(out), 2)
        self.assertEqual(len(p('vis p_worm,0', 'confirm')), 1)

    def test_a_round_box_has_its_corners_from_the_font(self):
        out = Painter('graphite').round_box(100, 50, 80, 60, 'g_dd')
        self.assertEqual(sum(c.startswith('xstr') for c in out), 4)
        for c in out:
            x, y, w, h = (int(v) for v in c.split(' ')[1].split(',')[:4])
            self.assertTrue(100 <= x and 50 <= y and x + w <= 180 and y + h <= 110, c)
            if c.startswith('fill'):                      # no rectangle covers a corner
                self.assertFalse(x < 116 and y < 66 or x + w > 164 and y + h > 94, c)

    def test_a_hidden_check_box_comes_back_for_the_finger_too(self):
        """painted alone it showed and took no tap (2026-12-27)"""
        for design in DESIGNS:
            for page, name in (('confirm', 'p_opt'), ('files', 'p_chk1'), ('filtemp', 'p_c1'), ('update', 'p_chk1'), ('mcuflash', 'p_chk1')):
                p = Painter(design)
                out = p('vis %s,1' % name, page)
                self.assertEqual(out[0], 'vis %s,1' % name)
                self.assertGreater(len(out), 1)
                self.assertEqual(p('vis %s,0' % name, page)[0], 'vis %s,0' % name)

    def test_a_check_box_over_a_text_waits_for_it(self):
        """the panel paints a refreshed text late: over the box of the question, which flashed and was gone"""
        for design in DESIGNS:
            p = Painter(design)
            self.assertEqual(p('vis p_opt,1', 'confirm')[1], 'doevents')
            self.assertEqual(p('ref p_opt', 'confirm')[0], 'doevents')
            self.assertNotIn('doevents', p('vis p_chk1,1', 'files'))

    def test_the_rim_of_a_key_belongs_to_it(self):
        for design in DESIGNS:
            for page, r in PAINTED['designs'][design]['pages'].items():
                p = Painter(design)
                for name, k in r['keys'].items():
                    if not k[1] or k[17] or page == 'kbd':
                        continue
                    x, y, w, h = k[11:15]
                    cx, cy, cw, ch = k[7:11]
                    self.assertIsNone(p.near(page, cx + cw // 2, cy + ch // 2))         # the panel answers itself
                    for u, v in ((x + 1, y + h // 2), (x + w - 2, y + h // 2), (x + w // 2, y + 1), (x + w // 2, y + h - 2)):
                        self.assertEqual(p.near(page, u, v), name, (design, page, name))
            p = Painter(design)
            for y, name in ((100, 'b_back'), (156, 'b_home'), (300, 'b_estop'), (479, 'b_light')):
                self.assertEqual(p.near('settings', 0, y), name)                       # in from the frame
            self.assertIsNone(p.near('settings', 66, 100))
            self.assertIsNone(p.near('settings', 3, 20))
            p('vis %s,0' % 'b_home', 'settings')
            self.assertIsNone(p.near('settings', 0, 200))

    def test_the_display_before(self):
        p = OldPages()
        self.assertEqual(p('page home'), ['page u_home'])
        self.assertEqual(p('page settings'), ['page settings'])
        self.assertEqual(p('temps.t_tn.txt="home.x"'), ['u_temps.t_tn.txt="home.x"'])


if __name__ == '__main__':
    unittest.main()
