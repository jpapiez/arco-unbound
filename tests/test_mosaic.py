"""Pictures as text (arcoscreen/mosaic.py): every dot arrives, and the panel is told a text only once."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arcoscreen import mosaic, thumb                           # noqa: E402


def noise(seed, w=61, h=40, colours=5):
    """areas with ragged edges, single dots and gaps"""
    rnd, dots = random.Random(seed), {}
    for _ in range(14):
        c, x, y = rnd.randrange(colours), rnd.randrange(w), rnd.randrange(h)
        for v in range(y, min(h, y + rnd.randrange(1, 15))):
            for u in range(x, min(w, x + rnd.randrange(1, 40))):
                dots[u, v] = c
    for _ in range(80):
        dots[rnd.randrange(w), rnd.randrange(h)] = rnd.randrange(colours)
    return dots


class Texts(unittest.TestCase):
    def test_every_dot_arrives_and_no_other(self):
        for seed in range(12):
            for room in (80, 600):
                dots, seen = noise(seed), {}
                items = mosaic.texts(dots, room)
                mosaic.draw(items, lambda x, y, c: seen.__setitem__((x, y), c))
                self.assertEqual(seen, dots)
                self.assertTrue(all(len(t[5]) <= room for t in items))

    def test_characters_the_panel_can_take(self):
        self.assertEqual(len(mosaic.glyphs()), 63 + len(mosaic.GAPS) + len(mosaic.SOLID))
        self.assertFalse(set(mosaic.glyphs()) & set('"\\\r\n\xff'))

    def test_fewer_colours_keep_the_important_ones(self):
        red, blue = thumb.rgb565(255, 0, 0), thumb.rgb565(0, 0, 255)
        cells = [[thumb.rgb565(8 * k, 255 - 8 * k, 100) for k in range(32)] for _ in range(20)] + [[red] * 16 + [blue] * 16] * 10
        few = mosaic.fewer(cells, 1, 8)
        self.assertEqual(len({c for row in few for c in row}), 8)
        self.assertTrue({red, blue} <= {c for row in few for c in row})
        self.assertEqual(mosaic.fewer([[1, red]], 1), [[1, red]])


class Keeping(unittest.TestCase):
    def setUp(self):
        self.store = mosaic.Store()

    def send(self, cmds):
        for c in cmds:
            if isinstance(c, mosaic.Put):
                self.store.wrote(c)
        return cmds

    def test_the_second_time_no_text_is_sent(self):
        items = mosaic.texts(noise(3, 200, 150))
        first, again = self.send(self.store.commands(items)), self.send(self.store.commands(items))
        self.assertTrue([c for c in first if isinstance(c, mosaic.Put)])
        self.assertFalse([c for c in again if isinstance(c, mosaic.Put)])
        self.assertEqual([c for c in first if not isinstance(c, mosaic.Put)], again)
        self.assertLess(sum(map(len, again)), sum(map(len, first)) / 3)

    def test_a_text_that_was_never_sent_is_not_counted_on(self):
        items = mosaic.texts(noise(3, 200, 150))
        self.store.commands(items)                       # the page changed before they went out
        self.assertTrue([c for c in self.store.commands(items) if isinstance(c, mosaic.Put)])
        self.send(self.store.commands(items))
        self.store.forget()                              # the panel restarted
        self.assertTrue([c for c in self.store.commands(items) if isinstance(c, mosaic.Put)])

    def test_a_full_store_never_draws_a_wrong_text(self):
        """what the panel holds, followed command by command, is what every xstr means"""
        held, rnd = {}, random.Random(1)
        pictures = [[(k, 0, 0, 60, 90, ''.join(rnd.choice(mosaic.CHARS[:63]) for _ in range(rnd.choice((10, 50, 90)))))
                     for k in range(n)] for n in (30, 50, 90, 5)]
        for turn in range(40):
            items = rnd.choice(pictures)
            cmds, shown = self.send(self.store.commands(items)), []
            for c in cmds:
                if isinstance(c, mosaic.Put):
                    held[c.split('.txt=')[0]] = c.split('=', 1)[1].strip('"')
                else:
                    text = c.split(',', 10)[10]
                    shown.append(text.strip('"') if text[0] == '"' else held[text[:-len('.txt')]])
            self.assertEqual(shown, [t[5] for t in items])


if __name__ == '__main__':
    unittest.main()
