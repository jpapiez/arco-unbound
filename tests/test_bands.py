"""The preview in the colours a print changes to with its height (arcoscreen/bands.py) and how the pages show it."""
import asyncio
import base64
import functools
import math
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arcoscreen import bands, stage, thumb                             # noqa: E402
from test_ownpanel import drain, make_screen, settle                   # noqa: E402
from test_ownprint import make_png                                     # noqa: E402

WHITE, RED, GREEN = (255, 255, 255), (200, 0, 0), (0, 160, 0)
SIZE, HEIGHT, LAYER = 40.0, 20.0, 0.25


def square(x0, y0, x1, y1):
    return ['G1 X%g Y%g F9000' % (x0, y0)] + ['G1 X%g Y%g E.5' % p for p in ((x1, y0), (x1, y1), (x0, y1), (x0, y0))]


def block(change=((0, 0),), used='100,100', colours='#FFFFFF;#C80000', extra=(), picture=None, wall='Outer wall'):
    """the G-code of a block 40 x 40 x 20 mm in the middle of the bed; change: (from this height on, filament)"""
    a, b = 150 - SIZE / 2, 150 + SIZE / 2
    out, tool = list(picture or ()), None
    out += ['; max_z_height: %g' % HEIGHT,
            'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[%g,%g],[%g,%g],[%g,%g],[%g,%g]]' % (a, a, b, a, b, b, a, b), 'G90', 'M83']
    n = int(HEIGHT / LAYER)
    for k in range(n):
        z = (k + 1) * LAYER
        out += [';LAYER_CHANGE', ';Z:%g' % z, ';HEIGHT:%g' % LAYER]
        now = [t for h, t in change if z > h][-1]
        if now != tool:
            out += ['UNBOUND_SPOOLCHANGE FLUSH=35 TOOL=%d' % now, 'T%d' % now]
            tool = now
        out += [';TYPE:Prime tower'] + square(10, 250, 40, 280)       # not part of the model
        out += [';TYPE:' + wall] + square(a, a, b, b) + list(extra)
    out += [';TYPE:Top surface'] + ['G1 X%g Y%g F9000\nG1 X%g Y%g E.5' % (a, a + i * .4, b, a + i * .4) for i in range(101)]
    out += ['; filament used [mm] = ' + used, '; filament_colour = ' + colours]
    return '\n'.join(out) + '\n'


def seen_png(colour_of, w=120):
    """the block as the slicer draws it; colour_of(z) for its walls, the top lighter"""
    a, b = 150 - SIZE / 2, 150 + SIZE / 2
    corners = [(a, a), (b, a), (b, b), (a, b)]
    hull = stage.hull([stage.iso(x, y, z) for x, y in corners for z in (0, HEIGHT)])
    top = stage.hull([stage.iso(x, y, HEIGHT) for x, y in corners])
    x0, y0, x1, y1 = stage.box(hull)
    k = (w - 20) / max(x1 - x0, y1 - y0)

    def pixel(x, y):
        u, v = x0 + (x - 10 + .5) / k, y0 + (y - 10 + .5) / k
        s = stage.spans(hull, v)
        if not s or not s[0] <= u <= s[1]:
            return 0, 0, 0, 0
        t = stage.spans(top, v)
        if t and t[0] <= u <= t[1]:
            return tuple(int(c * .93) for c in colour_of(HEIGHT)) + (255,)
        low = -a - abs(u) * stage.UP                                     # the foot of the wall there
        return tuple(int(c * .65) for c in colour_of((low - v) / stage.UP)) + (255,)
    return make_png(w, w, pixel)


def header(png):
    data = base64.b64encode(png).decode()
    return ['; thumbnail begin 120x120 %d' % len(data)] + ['; ' + data[i:i + 78] for i in range(0, len(data), 78)] + ['; thumbnail end']


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def file(self, text, name='a.gcode'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', newline='\n') as f:
            f.write(text)
        return path

    def column(self, found):
        """the filaments down the middle of the model's front edge, from the top"""
        cells = base64.b64decode(found['cells'])
        line = [cells[y * found['w'] + found['w'] // 2] for y in range(found['h'])]
        return [c >> 2 for c in line if c != bands.NONE]


class Reading(Files):
    def test_the_filament_on_the_outside_by_height(self):
        found = bands.read(self.file(block(((0, 0), (10, 1)))))
        self.assertAlmostEqual(found['wide'] / found['tall'], 40 * 2 ** .5 / (40 + 20 * stage.UP), delta=0.05)
        col = self.column(found)
        self.assertEqual(col, sorted(col, reverse=True))                 # the second one above, the first below
        self.assertAlmostEqual(col.count(0) / len(col), 10 * stage.UP / (40 + 20 * stage.UP), delta=0.04)

    def test_one_filament_or_several_in_a_layer_say_nothing(self):
        self.assertEqual(bands.read(self.file(block())), {})
        painted = block(extra=['T1'] + square(145, 145, 155, 155) + ['T0'])
        with self.assertRaises(bands.Mixed):
            bands.read(self.file(painted))
        out = subprocess.run([sys.executable, '-I', bands.__file__, self.file(painted)], capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, '{}'))

    def test_as_a_process_of_its_own(self):
        path = self.file(block(((0, 0), (10, 1))))
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        self.assertEqual(loop.run_until_complete(bands.look(path)), bands.read(path))
        self.assertEqual(loop.run_until_complete(bands.look(path + 'x')), {})

    def test_another_slicer_s_names(self):
        found = bands.read(self.file(block(((0, 0), (10, 1)), wall='External perimeter')))
        self.assertEqual(set(self.column(found)), {0, 1})

    def test_lines_across_the_read_chunks(self):
        path, whole = self.file(block(((0, 0), (10, 1)))), None
        chunk = bands.CHUNK
        self.addCleanup(setattr, bands, 'CHUNK', chunk)
        for size in (chunk, 4096, 997):
            bands.CHUNK = size
            found = bands.read(path)
            whole = whole or found
            self.assertEqual(found, whole, size)

    def test_an_arc_stays_on_its_circle(self):
        got = bands.arc(10, 0, 0, 10, -10, 0, False)
        self.assertGreater(len(got), 2)
        for x0, y0, x1, y1 in got:
            self.assertAlmostEqual(math.hypot(x1, y1), 10)
            self.assertTrue(x1 > -1e-6 and y1 > -1e-6)
        self.assertLess(min(x for *_, x, _ in bands.arc(10, 0, 0, 10, -10, 0, True)), -9)       # the long way round

    def test_moves_off_the_bed_do_no_harm(self):
        text = block(((0, 0), (10, 1)), extra=square(-500, -500, 900, 900))
        self.assertEqual(set(self.column(bands.read(self.file(text)))), {0, 1})

    def test_colours_only_with_several_filaments_in_use(self):
        self.assertEqual(bands.tones(self.file(block())), [WHITE, RED])
        self.assertEqual(bands.tones(self.file(block(used='100,0'))), [])
        self.assertEqual(bands.tones(self.file(block(used='100'))), [])
        self.assertEqual(bands.tones(self.file(block(colours='red;blue'))), [])
        self.assertEqual(bands.tones(self.file('G28\n')), [])
        self.assertEqual(bands.tones(os.path.join(self.tmp, 'none')), [])


class Colouring(Files):
    def setUp(self):
        super().setUp()
        self.found = bands.read(self.file(block(((0, 0), (10, 1)))))

    def at(self, picture, z):
        """the pixel on the front edge at a height"""
        w, h, rows = picture
        tall = 40 + HEIGHT * stage.UP
        k = 100 / max(40 * 2 ** .5, tall)
        return rows[int(10 + (tall - z * stage.UP) * k)][w // 2 - 2][:3]

    def test_every_height_has_its_colour_and_its_light(self):
        picture = thumb.decode_png(seen_png(lambda z: WHITE))
        got = bands.colour(picture, self.found, [WHITE, RED])
        self.assertEqual(self.at(got, 4), self.at(picture, 4))
        r, g, b = self.at(got, 16)
        self.assertGreater(r, 100)
        self.assertLess(max(g, b), 20)
        top = got[2][30][60]
        self.assertGreater(top[0], r)                                    # the top stays lighter than the wall
        self.assertEqual([p[3] for line in got[2] for p in line], [p[3] for line in picture[2] for p in line])

    def test_a_black_first_filament(self):
        picture = thumb.decode_png(seen_png(lambda z: (6, 6, 6)))
        got = bands.colour(picture, self.found, [(6, 6, 6), GREEN])
        self.assertGreater(self.at(got, 16)[1], 80)
        self.assertGreater(got[2][30][60][1], self.at(got, 16)[1])
        self.assertLess(max(self.at(got, 4)), 20)

    def test_a_preview_that_has_its_colours_is_left_alone(self):
        for first, second in ((WHITE, RED), ((6, 6, 6), WHITE), (GREEN, (90, 90, 90))):
            picture = thumb.decode_png(seen_png(lambda z: first if z < 10 else second))
            self.assertIs(bands.colour(picture, self.found, [first, second]), picture, (first, second))

    def test_a_preview_from_another_side_is_left_alone(self):
        picture = thumb.decode_png(make_png(120, 120, lambda x, y: WHITE + (255,) if 10 < x < 110 and 50 < y < 80 else (0,) * 4))
        self.assertIs(bands.colour(picture, self.found, [WHITE, RED]), picture)
        self.assertIs(bands.colour(picture, {}, [WHITE, RED]), picture)
        empty = thumb.decode_png(make_png(20, 20, lambda x, y: (0, 0, 0, 0)))
        self.assertIs(bands.colour(empty, self.found, [WHITE, RED]), empty)


class Pages(Files):
    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close)
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.gcodes = self.tmp
        self.s.settings.set('lang', 'en')
        self.s.klippy = 'ready'
        self.file(block(((0, 0), (10, 1)), picture=header(seen_png(lambda z: WHITE))))
        self.reads = []

        async def look(path):
            self.reads.append(path)
            await self.gate.wait()
            return bands.read(path)
        orig, bands.look = bands.look, look
        self.addCleanup(setattr, bands, 'look', orig)
        self.gate = asyncio.Event()

    def open(self, theme, page):
        self.s.settings.set('theme', theme)
        self.s.note_panel_fw('0.7.5')
        self.s.look_changed()
        drain(self.panel)
        self.s.pr_meta, self.s.pr_meta_file = {'layer_count': 80}, 'a.gcode'
        self.s.state['print_stats'] = {'state': 'printing' if page == 'printing' else 'standby', 'filename': '',
                                       'info': {'current_layer': 80, 'total_layer': 80}}
        if page == 'job':
            self.s.open_job('a.gcode', self.s.pr_meta)
        else:
            self.s.state['print_stats']['filename'] = 'a.gcode'
            self.panel.goto(page)
        self.s.handle({'job': 'job', 'printing': 'print'}[page] + ':open')        # the page says so itself
        return self.quiet()

    def quiet(self):
        out = []
        for _ in range(400):                                             # until nothing more is on its way
            self.loop.run_until_complete(asyncio.sleep(0.005))
            out += drain(self.panel)
            busy = [t for t in (self.s.pr_thumb_task, self.s.pr_bands_task, getattr(self.s, 'mach_task', None)) if t and not t.done()]
            if not busy or (busy == [self.s.pr_bands_task] and not self.gate.is_set()):
                break
        settle()
        return out + drain(self.panel)

    def reds(self, cmds):
        out = 0
        for c in cmds:
            if c.startswith('fill ') and c.rsplit(',', 1)[1].isdigit():
                r, g, b = thumb.unpack565(int(c.rsplit(',', 1)[1]))
                out += r > 90 and g < 30 and b < 30
        return out

    def test_one_colour_first_then_the_colours_on_the_open_page(self):
        for theme in (0, 1, 2):
            for page in ('printing', 'job'):
                self.gate.clear()
                self.s.pr_bands, self.s.pr_thumb, self.s.models = {}, {}, {}
                first = self.open(theme, page)
                self.assertTrue(any(c.startswith('fill') for c in first), (theme, page))
                plain = self.reds(first)
                self.gate.set()
                later = self.quiet()
                self.assertGreater(self.reds(later), plain, (theme, page))
                big = [c for c in later if c.startswith('fill') and int(c.split(',')[2]) * int(c.split(',')[3]) > 20000]
                self.assertEqual(big, [], (theme, page))                 # nothing wiped first: no flicker
                self.panel.goto('home')
                self.quiet()

    def test_a_file_is_read_once_and_again_when_it_changed(self):
        self.gate.set()
        self.open(1, 'job')
        self.panel.goto('home')
        self.quiet()
        self.s.pr_thumb = {}
        self.assertGreater(self.reds(self.open(1, 'job')), 0)            # coloured from the start
        self.assertEqual(len(self.reads), 1)
        with open(os.path.join(self.tmp, 'a.gcode'), 'a') as f:
            f.write('; sliced again\n')
        self.s.pr_thumb = {}
        self.open(1, 'job')
        self.assertEqual(len(self.reads), 2)

    def test_the_page_was_left_meanwhile(self):
        for theme in (0, 1):
            self.gate.clear()
            self.s.pr_bands, self.s.pr_thumb, self.s.models = {}, {}, {}
            self.open(theme, 'job')
            self.panel.goto('home')
            self.quiet()
            self.gate.set()
            self.assertEqual([c for c in self.quiet() if c.startswith('fill')], [])

    def test_one_filament_starts_no_reading(self):
        self.gate.set()
        self.file(block(used='100,0', picture=header(seen_png(lambda z: WHITE))))
        for theme in (0, 1):
            self.assertTrue(any(c.startswith('fill') for c in self.open(theme, 'job')))
        self.assertEqual(self.reads, [])

    def test_a_reading_that_fails_leaves_the_preview(self):
        async def broken(path):
            raise OSError('no process')
        bands.look = broken
        self.assertTrue(any(c.startswith('fill') for c in self.open(1, 'job')))
        self.assertEqual([v[0] for v in self.s.pr_bands.values()], [{}])


if __name__ == '__main__':
    unittest.main()
