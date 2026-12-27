"""The Chinese label of the Home Print tile: its font 8 holds no Chinese, so in zh-Hans / zh-Hant the host sets font
11 and, for its smaller line height, one blank line more in front of the label; Latin labels go out as before.
py tests/test_home_print_label.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import fontmetrics, own_hmi, ownpanel, ownprint, textfit   # noqa: E402
from test_ownpanel import drain, make_screen                               # noqa: E402

H = fontmetrics.HEIGHTS


def label_centre(font, lead_lines):
    """px from the top of the tile text (top-aligned) to the middle of the label line"""
    return lead_lines * H[font] + H[font] / 2.0


def set_state(screen, printing, progress):
    """print state straight into the screen state (a merge would open the print start page)"""
    screen.state['print_stats'] = {'state': 'printing' if printing else 'standby'}
    screen.state['display_status'] = {'progress': progress}


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.s, self.panel, _, _ = make_screen(tempfile.mkdtemp())
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)

    def tile(self, lang, printing=False, progress=0.0):
        self.s.settings.set('lang', lang)
        set_state(self.s, printing, progress)
        self.s.render_print_tile()
        return drain(self.panel)


class ChineseLabel(Base):
    def test_the_tile_gets_a_font_that_holds_the_text(self):
        for lang, word in (('zh_hans', '打印'), ('zh_hant', '列印')):
            self.tile(lang)
            font = int(self.panel.desired[('home', 'b_print', 'font')])
            text = self.panel.desired[('home', 'b_print', 'txt')].strip('"')
            self.assertFalse(textfit.holds(own_hmi.FONTS['home']['b_print'], word))
            self.assertEqual(font, 11)
            self.assertTrue(textfit.holds(font, text), (lang, font, text))
            self.assertEqual(text, '\\r'.join([' '] * 6) + '\\r' + word)

    def test_the_label_stays_within_6_5_px_of_the_latin_one(self):
        old = label_centre(8, 5)                          # 143.0: font 8, 5 blank lines
        new = label_centre(11, 6)                         # 149.5: font 11, 6 blank lines
        self.assertEqual(new - old, 6.5)
        self.assertEqual(label_centre(11, 5) - old, -16.5)   # without the extra line: 16.5 px too high
        best = min(range(10), key=lambda k: abs(label_centre(11, k) - old))
        self.assertEqual(best, 6)
        self.assertLessEqual(7 * H[11], own_hmi.SIZES['home']['b_print'][1])     # 161 px of the 206 px tile

    def test_back_to_german_sets_the_tile_font_again(self):
        self.tile('zh_hans')
        cmds = self.tile('de')
        self.assertIn('b_print.font=8', cmds)
        self.assertIn('b_print.txt="%sDrucken"' % ownprint.PCT_LABEL.replace('\r', '\\r'), cmds)

    def test_the_percentage_keeps_font_8(self):
        self.tile('zh_hans')
        cmds = self.tile('zh_hans', printing=True, progress=0.42)
        self.assertIn('b_print.font=8', cmds)
        self.assertIn('b_print.txt=" \\r \\r \\r \\r \\r42 %"', cmds)


class LatinUnchanged(unittest.TestCase):
    def home(self, lang, printing, progress, old):
        """everything the Home page entry sends; old: without the Home Print entry, as it went out before"""
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        if old:
            auto = dict(ownpanel.AUTO_FONTS)
            del auto[('home', 'b_print')]
            panel.fitter = textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS, auto, panel.fitter.kinds)
        s.settings.set('lang', lang)
        set_state(s, printing, progress)
        panel.page_detected(own_hmi.PAGES['home'])
        s.render_print_tile()
        return drain(panel)

    def test_latin_languages_go_out_byte_for_byte_as_before(self):
        for lang in ('de', 'en', 'fr', 'es'):
            for printing, progress in ((False, 0.0), (True, 0.42)):
                new = self.home(lang, printing, progress, old=False)
                self.assertEqual(new, self.home(lang, printing, progress, old=True), (lang, printing))
                self.assertTrue(any('b_print.txt=' in c for c in new), new)
                self.assertFalse(any('b_print.font' in c for c in new), new)


class OtherIconLabels(unittest.TestCase):
    """the other host labels under an icon already show Chinese: their fonts stay"""

    def test_pause_and_calibrate_labels_hold_chinese(self):
        fit = textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS, ownpanel.AUTO_FONTS)
        for page, obj, texts in (('printing', 'b_pause', ownprint.MSG['pr_pause'] + ownprint.MSG['pr_resume']),
                                 ('calib', 'b_mesh', ownpanel.ownpages.MSG['c_busy'])):
            for text in texts:
                font, _ = fit.font_for(page, obj, text)
                self.assertTrue(textfit.holds(font, text), (page, obj, text, font))


if __name__ == '__main__':
    unittest.main()
