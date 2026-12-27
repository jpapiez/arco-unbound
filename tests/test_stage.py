"""The print on the drawn bed of the design Unbound (arcoscreen/stage.py)."""
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arcoscreen import mosaic, stage                                          # noqa: E402
from test_ownprint import make_png                                    # noqa: E402

BED, HOT, BLUE = 0x1234, 0xFD20, (40, 90, 220, 255)


def cube(size, height, at=(150, 150)):
    """(preview, outlines, height) of a block as the slicer draws it: seen from the front left corner"""
    x0, y0 = at[0] - size / 2.0, at[1] - size / 2.0
    corners = [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)]
    seen = stage.hull([stage.iso(x, y, z) for x, y in corners for z in (0, height)])
    a, b, c, d = stage.box(seen)
    k = 100.0 / max(c - a, d - b)

    def pixel(x, y):
        s = stage.spans(seen, b + (y - 10 + 0.5) / k)
        return BLUE if s and s[0] <= a + (x - 10 + 0.5) / k <= s[1] else (0, 0, 0, 0)
    return make_png(120, 120, pixel), [corners], height


def drawn(grid, made):
    """the grid after the commands and the texts"""
    grid, (cmds, items) = [list(line) for line in grid], made
    index = lambda c: stage.FIRST - stage.CLASSES.index(c) if c in stage.CLASSES else int(c)         # noqa: E731
    for c in cmds:
        x, y, w, h, colour = c[5:].split(',')
        x, y, w, h = (int(v) for v in (x, y, w, h))
        for v in range(y - stage.Y0, y - stage.Y0 + h):
            grid[v][x - stage.X0:x - stage.X0 + w] = [index(colour)] * w

    def put(x, y, colour):
        grid[y - stage.Y0][x - stage.X0] = index(colour)
    mosaic.draw(items, put)
    return grid


class PartTest(unittest.TestCase):
    def test_it_stands_where_it_is_printed(self):
        spots = {}
        for at in ((80, 80), (220, 80), (150, 150), (80, 220), (220, 220)):
            p = stage.Part(*cube(120, 40, at), bed=BED)
            self.assertTrue(p.placed)
            spots[at] = p.tip(0)
        self.assertLess(spots[(80, 220)][0], spots[(150, 150)][0])            # left on the bed's picture = left corner
        self.assertGreater(spots[(220, 80)][0], spots[(150, 150)][0])
        self.assertGreater(spots[(80, 80)][1], spots[(150, 150)][1])          # the front corner is at the bottom
        self.assertLess(spots[(220, 220)][1], spots[(150, 150)][1])

    def test_it_grows_and_the_nozzle_rises_with_it(self):
        p = stage.Part(*cube(100, 80), bed=BED)
        y = [p.tip(s / 10.0)[1] for s in range(11)]
        self.assertEqual(y, sorted(y, reverse=True))
        self.assertGreater(y[0] - y[-1], 20)
        solid = []
        for s in (0.1, 0.5, 1.0):
            grid = stage.empty()
            p.paint(grid, s, HOT)
            blue = max((c for line in p.rows for c in line if c != BED), key=lambda c: sum(line.count(c) for line in p.rows))
            solid.append(sum(line.count(blue) for line in grid))
        self.assertEqual(solid, sorted(solid))
        self.assertGreater(solid[-1], solid[0])

    def test_a_thin_plate_fills_up_from_front_to_back(self):
        p = stage.Part(*cube(120, 2), bed=BED)
        self.assertTrue(p.flat)
        self.assertLess(p.tip(1.0)[1], p.tip(0.0)[1])
        self.assertGreater(p.step(1.0), 20)

    def test_a_small_print_is_shown_larger_in_the_middle(self):
        small, large = stage.Part(*cube(10, 10, (40, 40)), bed=BED), stage.Part(*cube(150, 40), bed=BED)
        self.assertGreaterEqual(len(small.rows[0]), 50)       # 10 mm = 14 px across at the scale of the bed
        self.assertGreater(small.scale, large.scale)

    def test_everything_stays_on_the_card(self):
        for size, height, at in ((280, 300, (150, 150)), (60, 300, (260, 260)), (20, 300, (30, 270)), (290, 5, (150, 150))):
            p = stage.Part(*cube(size, height, at), bed=BED)
            for s in (0, 0.5, 1):
                x, y = p.tip(s)
                rects = stage.head_rects(x, y)
                self.assertTrue(0 <= x < stage.COLS and 0 <= y < stage.ROWS, (size, height, at))
                self.assertTrue(all(ry >= 0 and ry + rh <= stage.ROWS for _, ry, _, rh, _ in rects), (size, height, at))
            self.assertGreaterEqual(p.y, -1)

    def test_a_picture_from_another_side_stands_in_the_middle(self):
        png = make_png(100, 40, lambda x, y: BLUE if 5 < x < 95 and 5 < y < 35 else (0, 0, 0, 0))
        p = stage.Part(png, *cube(100, 100)[1:], bed=BED)
        self.assertFalse(p.placed)
        self.assertTrue(p.flat)
        self.assertTrue(p.rows)
        self.assertTrue(stage.Part(png, [], None, bed=BED).rows)

    def test_an_empty_picture(self):
        self.assertEqual(stage.Part(make_png(8, 8, lambda x, y: (0, 0, 0, 0)), [], None, bed=BED).rows, [])


class ChangesTest(unittest.TestCase):
    def test_piece_by_piece_ends_like_all_at_once(self):
        """what the page shows after many small steps is what a fresh page would show"""
        for fine in (True, False):
            self.steps(fine)

    def steps(self, fine):
        p, rnd = stage.Part(*cube(110, 90), bed=BED, fine=fine), random.Random(5)
        screen = old = stage.empty()
        for s in sorted(rnd.random() for _ in range(8)) + [1.0]:
            grid = stage.empty()
            p.paint(grid, s, HOT)
            stage.mark_head(grid, stage.head_rects(*p.tip(s)))
            screen, old = drawn(screen, stage.changes(old, grid, None, fine)), grid
            for y in range(0, stage.ROWS, 1 if fine else 2):      # an older display shows every second dot, twice as wide
                for x in range(0, stage.COLS, 1 if fine else 2):
                    if grid[y][x] != stage.HEAD:
                        self.assertEqual(screen[y][x], grid[y][x], (s, x, y))

    def test_what_an_older_display_gets(self):
        """rectangles on even places only, no text: it has no font for that"""
        p = stage.Part(*cube(110, 90), bed=BED, fine=False)
        grid = stage.empty()
        p.paint(grid, 0.5, HOT)
        cmds, items = stage.changes(stage.empty(), grid, None, False)
        self.assertEqual(items, [])
        for c in cmds:
            x, y, w, h = (int(v) for v in c[5:].split(',')[:4])
            self.assertEqual([(x - stage.X0) % 2, (y - stage.Y0) % 2, w % 2, h % 2], [0, 0, 0, 0])

    def test_the_finer_picture_is_shorter_on_the_wire(self):
        size = {}
        for fine in (True, False):
            p, grid = stage.Part(*cube(110, 90), bed=BED, fine=fine), stage.empty()
            p.paint(grid, 0.5, HOT)
            cmds, items = stage.changes(stage.empty(), grid, None, fine)
            size[fine] = sum(len(c) + 3 for c in cmds) + sum(len(t[5]) + 60 for t in items)
        self.assertLess(size[True], size[False])

    def test_nothing_new_nothing_sent(self):
        self.assertEqual(stage.changes(stage.empty(), stage.empty()), ([], []))

    def test_the_edge_of_the_bed_is_a_bar(self):
        ends = [stage.edge_end(s / 10.0) for s in range(11)]
        self.assertEqual(ends, sorted(ends))
        cold, hot = stage.empty(), stage.empty()
        stage.heat_edge(hot, 1.0)
        self.assertNotEqual(cold, hot)
        self.assertFalse([c for line in hot for c in line if c in stage.HOT])
        half = stage.empty()
        stage.heat_edge(half, 0.5)
        warm = [x for line in half for x, c in enumerate(line) if c in stage.WARM]
        still = [x for line in half for x, c in enumerate(line) if c in stage.HOT]
        self.assertLess(max(warm), min(still))


class FileTest(unittest.TestCase):
    def read(self, text):
        path = os.path.join(tempfile.mkdtemp(), 'a.gcode')
        with open(path, 'w') as f:
            f.write(text)
        return stage.read_objects(path)

    def test_outlines_and_height(self):
        objects, height = self.read('; max_z_height: 42.50\n'
                                    'EXCLUDE_OBJECT_DEFINE NAME=a CENTER=10,10 POLYGON=[[0,0],[20,0],[20,20],[0,20],[10,10]]\n')
        self.assertEqual(height, 42.5)
        self.assertEqual(sorted(objects[0]), [(0, 0), (0, 20), (20, 0), (20, 20)])

    def test_files_that_do_not_say_or_lie(self):
        self.assertEqual(self.read('G28\n'), ([], None))
        self.assertEqual(self.read('; max_z_height: 0\nEXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[1,1],[2,2]]\n'), ([], None))
        self.assertEqual(self.read('; max_z_height: 9.9.9\nEXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[9999,9999],[1..2,2],[3,3]]\n'),
                         ([], None))
        self.assertEqual(stage.read_objects('/not/there'), ([], None))
        many = 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[0,0],[20,0],[20,20]]\n' * 500
        self.assertLessEqual(len(self.read(many)[0]), stage.MAX_OBJECTS)


if __name__ == '__main__':
    unittest.main()
