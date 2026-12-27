"""arco_ams: no way of the head leads across the scraper at the chute. On the test printer (2026-12-23) the first load
of a print followed a bed mesh over the whole bed, which ends at the back left: after the wipe the head went back there
in one line, X200 Y322 to X10 Y290, through the back row and into the scraper. Every way is walked here, move by move.

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams_motion as m                # noqa: E402
import test_arco_ams_start_prime as prime       # noqa: E402

CHUTE_X, ROW_Y, FRONT_Y, ENTRY_X = 123., 322., 301., 138.       # the bed ends at Y 300
CORNERS = ((10., 290.), (290., 290.), (10., 10.), (290., 10.), (60., 300.), (123., 300.), (150., 150.))


def walk(scripts, start):
    """[(from, to)] of every X/Y move; the head ends each G1 where its words say"""
    at, out = tuple(start), []
    for line in '\n'.join(scripts).splitlines():
        if not line.startswith('G1 '):
            continue
        words = dict((w[0], float(w[1:])) for w in line.split()[1:] if re.match(r'[XY]-?[\d.]+$', w))
        if words:
            to = (words.get('X', at[0]), words.get('Y', at[1]))
            out.append((at, to))
            at = to
    return out


def hits(move):
    """does this move come into the back row left of the entry, other than along the row itself?"""
    (x0, y0), (x1, y1) = move
    if y0 == y1 == ROW_Y:
        return False                            # the stroke onto the chute, the kick off it
    for i in range(201):
        t = i / 200.
        if x0 + (x1 - x0) * t < ENTRY_X - 0.01 and y0 + (y1 - y0) * t > FRONT_Y:
            return True
    return False


class WayOut(unittest.TestCase):
    def rig(self, at, loaded=None):
        r = m.MotionRig()
        r.printer.extra['gcode_move'] = m.Status(gcode_position=[at[0], at[1], 0.6, 100.])
        r.printer.toolhead.get_position = lambda: [at[0], at[1], 5., 0.]
        if loaded:
            r.adc.cb(prime.FULL)
            r.ams.motion.loaded = loaded
        return r

    def check(self, moves, at, what):
        self.assertTrue(any(to == (CHUTE_X, ROW_Y) for _f, to in moves), what)          # it was at the chute
        self.assertEqual(moves[-1][1], at, what)                                        # and went back
        self.assertEqual([mv for mv in moves if hits(mv)], [], what)
        # off the chute straight along the back row to the wiper, and only from there out to the front
        last = max(i for i, (_f, to) in enumerate(moves) if to == (CHUTE_X, ROW_Y))
        way = [to for _f, to in moves[last + 1:]]
        self.assertEqual(way[:3], [(ENTRY_X, ROW_Y), (140., ROW_Y), (200., ROW_Y)], what)
        self.assertEqual(way[-3:], [(200., ROW_Y), (200., 300.), at], what)

    def test_the_walk_sees_the_way_that_hit_the_scraper(self):
        self.assertTrue(hits(((200., ROW_Y), (10., 290.))))
        self.assertFalse(hits(((200., ROW_Y), (200., 300.))))
        self.assertFalse(hits(((200., 300.), (10., 290.))))

    def test_the_first_load_of_a_print(self):
        for at in CORNERS:
            r = self.rig(at)
            r.gcode.run('T1')
            self.check(walk(r.gcode.scripts, at), at, at)

    def test_a_colour_change(self):
        for at in CORNERS:
            r = self.rig(at, loaded=1)
            r.gcode.run('T1')
            self.assertEqual(r.ams.motion.loaded, 2)
            self.check(walk(r.gcode.scripts, at), at, at)

    def test_a_start_with_the_slot_in_the_head(self):
        for at in CORNERS:
            r = prime.rig()
            r.printer.extra['gcode_move'] = m.Status(gcode_position=[at[0], at[1], 0.6, 0.])
            self.check(walk(prime.after(r), at), at, at)

    def test_without_strokes_too(self):
        r = m.MotionRig(values={'wipe_strokes': '0'})
        r.ams.motion.wipe(r.ams.motion.positions()[0])
        self.assertEqual(walk(r.gcode.scripts, (138., ROW_Y))[-1][1], (140., 300.))


if __name__ == '__main__':
    unittest.main()
