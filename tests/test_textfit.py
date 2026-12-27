"""arcoscreen/textfit.py: the host breaks texts into lines at word boundaries before the panel would tear words
apart (audit 2026-11-12).   py -m pytest tests/test_textfit.py"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from arcoscreen import own_hmi, textfit                                  # noqa: E402
from arcoscreen.panel import Panel                                       # noqa: E402

ZINFO = ('Die Wägezelle findet das Bett selbst (Berührung = Null). Der Offset ist nur eine kleine Korrektur, '
         'meist zwischen -0,05 und 0. - bringt die Düse näher ans Bett, + weiter weg. Speichern macht ihn dauerhaft.')
KINDS = {p: {n: m[1] for n, m in objs.items()} for p, objs in own_hmi.OBJECTS.items()}


def fitter(auto=None):
    return textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS, auto or {}, KINDS)


class Wrap(unittest.TestCase):
    def check(self, text, limit, font=4):
        lines = textfit.wrap(text, limit, font).split('\r')
        for line in lines:
            self.assertLessEqual(textfit.width(font, line), limit, line)
        return lines

    def test_words_stay_whole(self):
        lines = self.check(ZINFO, 490)
        words = set(ZINFO.split())
        for line in lines:
            for w in line.split():
                self.assertIn(w, words, line)                       # no "u" / "nd", no "Speich" / "ern"
        self.assertEqual(' '.join(lines), ZINFO)                    # nothing lost or added

    def test_same_break_points_as_the_panel_would_miss(self):
        """the panel broke this text after 'u' (simulator 2026-11-12); here the line ends before 'und'"""
        lines = self.check(ZINFO, 490)
        self.assertTrue(lines[1].endswith('-0,05'), lines)
        self.assertTrue(lines[2].startswith('und 0.'), lines)

    def test_file_name_breaks_at_underscore(self):
        lines = self.check('Benchy_PLA_0.2mm_1h42m', 228)
        self.assertEqual(''.join(lines), 'Benchy_PLA_0.2mm_1h42m')
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith(('_', '.')), lines)

    def test_overlong_word_gets_a_hyphen(self):
        lines = self.check('Donaudampfschifffahrtsgesellschaftskapitänsmütze', 200)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(l.endswith('-') for l in lines[:-1]), lines)
        self.assertEqual(''.join(l.rstrip('-') for l in lines), 'Donaudampfschifffahrtsgesellschaftskapitänsmütze')

    def test_chinese_breaks_between_characters(self):
        text = '称重传感器会自动找到热床（接触即为零点）。偏移只是一个很小的修正，通常在 -0.05 到 0 之间。'
        lines = self.check(text, 300)
        self.assertGreater(len(lines), 1)
        self.assertEqual(''.join(lines).replace(' ', ''), text.replace(' ', ''))

    def test_own_line_breaks_are_kept(self):
        lines = self.check('Erste Zeile\rZweite Zeile', 490)
        self.assertEqual(lines, ['Erste Zeile', 'Zweite Zeile'])


class Prepare(unittest.TestCase):
    def test_confirm_body_is_broken_into_lines(self):
        text, font = fitter().prepare('confirm', 't_body', ZINFO)
        self.assertIsNone(font)
        self.assertIn('\r', text)
        self.assertNotIn(' u\r', text)

    def test_one_line_field_is_left_alone(self):
        """a field one line high keeps its text: a break would push the line up (ycen)"""
        long = 'Verbunden mit einem sehr langen WLAN-Namen und noch mehr Text'
        self.assertEqual(fitter().prepare('ams', 't_conn', long)[0], long)

    def test_short_text_unchanged(self):
        self.assertEqual(fitter().prepare('confirm', 't_body', 'Kurz.')[0], 'Kurz.')

    def test_auto_font_takes_the_first_that_holds_the_text(self):
        f = fitter({('printing', 'b_pause'): (8, 11, 4)})
        self.assertEqual(f.prepare('printing', 'b_pause', ' \r \rPause')[1], 8)
        self.assertEqual(f.prepare('printing', 'b_pause', ' \r \r繼續列印暫停')[1], 4)

    def test_font_coverage(self):
        self.assertFalse(textfit.holds(1, '192.168.1.50 · arco.local'))     # Barlow 28 has no middle dot
        self.assertTrue(textfit.holds(4, '192.168.1.50 · arco.local'))
        self.assertTrue(textfit.holds(8, 'Schließen'))


class PanelIntegration(unittest.TestCase):
    def test_set_sends_the_broken_text_and_the_font(self):
        sent = []
        p = Panel(lambda b: None, own_hmi.OBJECTS, own_hmi.PAGES, pace=0)
        p.fitter = fitter({('view', 'b_vb'): (8, 4)})
        p._emit = sent.append
        p.current_page = 'confirm'
        p.set('confirm.t_body.txt', ZINFO)
        body = [c for c in sent if c.startswith('t_body.txt=')][0]
        self.assertIn('\\r', body)
        p.current_page = 'view'
        p.set('view.b_vb.txt', 'Schließen')
        self.assertEqual(sent[-2:], ['b_vb.font=8', 'b_vb.txt="Schließen"'])


if __name__ == '__main__':
    unittest.main()
