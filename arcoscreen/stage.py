# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The print on the bed, for the design "Unbound" (display 0.7.5): the slicer's preview stands on a drawn bed (stdlib only).

OrcaSlicer looks at the plate from its front left corner, 45 degrees from above, without perspective, whatever the
model. The page shows the bed from there too, so the preview fits on it at the place and in the size it is
printed: outline of every object (EXCLUDE_OBJECT_DEFINE) and height (max_z_height) stand at the top of the file.
What stands already is solid, the rest a shade, the layer being printed has a ring around it, the head is above it.

A page is a grid of dots: a colour, or a class of the page itself (BED_MAP: card, bed, its lines, its edge and the mixes
between them), which has a colour of its own in the panel's variables. Only what changed is sent (changes()), as text
(mosaic.py). A display before 0.7.6 has no font for that and gets rectangles in steps of STEP px.
"""
import base64
import math
import re
import zlib

from . import mosaic, own_hmi, thumb

UB = own_hmi.UNBOUND
CARD = UB['stage']['card']                           # the card on the page (x, y, w, h)
SCALE = UB['stage']['scale']                         # px per mm of the bed
MID = UB['stage']['middle']                          # its middle on the page
BODY = UB['stage']['body']                           # the head's body (w, h)
BED = 300                                            # mm
STEP = 2                                             # px: the page's own drawing in the map, and all of it on an older display
X0, Y0 = CARD[0] + 2, CARD[1] + 2                    # the grid: the card without its round corners
COLS, ROWS = (CARD[2] - 4) // STEP * STEP, (CARD[3] - 4) // STEP * STEP
HEAD = -1                                            # mark: the head
FIRST = -2                                           # class k of the page is FIRST - k in the grid
CLASSES = UB['stage']['classes']                     # the panel's variables, the hot edge last
_MAP = zlib.decompress(base64.b64decode(UB['stage']['cells']))
BED_MAP = [[FIRST - _MAP[y // STEP * (COLS // STEP) + x // STEP] for x in range(COLS)] for y in range(ROWS)]
# the edge of the bed: cold class -> the same place when it is hot (pure, mixed with the card, mixed with the bed)
HOT = {FIRST - 3: FIRST - 16, FIRST - 6: FIRST - 8, FIRST - 7: FIRST - 9, FIRST - 12: FIRST - 14, FIRST - 13: FIRST - 15}
WARM = frozenset(HOT.values())
EDGES = frozenset(HOT) | WARM
UP = 0.5 ** 0.5
SMALL = 110                                          # px: a print narrower than this is shown larger, in the middle
HEAD_ROOM = 60                                       # px above the nozzle that have to stay on the card
FLAT = 6                                             # px: a print that rises less fills up from front to back instead
GHOST = 0.25                                         # how much of its colour the part not printed yet shows
HEAD_BYTES = 200000                                  # of the file, searched for outlines and height
MAX_RECTS = 1500                                     # a finer preview than this many rectangles is made coarser
MAX_OBJECTS = 64
RE_OBJECT = re.compile(r'^EXCLUDE_OBJECT_DEFINE\b.*?\bPOLYGON=\[(\[[-\d.,\[\] ]*\])\]', re.M)
RE_POINT = re.compile(r'\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]')
RE_HEIGHT = re.compile(r'^; max_z_height: ([\d.]+)', re.M)


def iso(x, y, z=0.0):
    """mm -> px from the middle of the bed, to the right and down"""
    return (x - y) * UP, -((x + y) * 0.5 + z * UP)


def hull(points):
    """convex hull, counter-clockwise"""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def read_objects(path):
    """(outlines in mm, height in mm) of a print file; ([], None) when it does not say"""
    try:
        with open(path, 'rb') as f:
            head = f.read(HEAD_BYTES).decode('ascii', 'replace')
    except OSError:
        return [], None
    out = []
    for m in RE_OBJECT.finditer(head):
        try:
            points = [(float(x), float(y)) for x, y in RE_POINT.findall(m.group(1))]
        except ValueError:
            continue
        points = hull([p for p in points if -50 <= p[0] <= BED + 50 and -50 <= p[1] <= BED + 50])
        if len(points) >= 3:
            out.append(points)
    m = RE_HEIGHT.search(head)
    try:
        height = float(m.group(1)) if m else None
    except ValueError:
        height = None
    return out[:MAX_OBJECTS], height if height and 0 < height <= 1000 else None


def box(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def spans(polygon, y):
    """(left, right) of a convex polygon on the line y, or None"""
    xs = []
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if ay == by:
            if ay == y:
                xs += [ax, bx]
        elif min(ay, by) <= y <= max(ay, by):
            xs.append(ax + (bx - ax) * (y - ay) / (by - ay))
    return (min(xs), max(xs)) if xs else None


def crop(cells, bg):
    ys = [y for y, line in enumerate(cells) if any(c != bg for c in line)]
    if not ys:
        return []
    xs = [x for line in cells for x, c in enumerate(line) if c != bg]
    return [line[min(xs):max(xs) + 1] for line in cells[ys[0]:ys[-1] + 1]]


class Part(object):
    """the preview of one print file, placed on the bed"""

    def __init__(self, png, objects, height, bed, fine=True):
        self.bed, self.objects, self.height = bed, objects, height
        step = 1 if fine else STEP                       # px of one cell of the preview
        picture = png if isinstance(png, tuple) else thumb.decode_png(png)
        first = crop(self.cells(picture, 100, 16), bed)
        self.rows = []
        if not first:
            return
        ratio = len(first[0]) / float(len(first))
        self.placed = bool(objects and height) and self.fits(ratio)
        if not self.placed:                              # another slicer, or not drawn from there: in the middle
            self.objects = []
            w = min(200.0, 145.0 * ratio)
            self.scale, self.at, self.frame = 1.0, MID, (-w / 2, 65 - w / ratio, w / 2, 65)
        x0, y0, x1, y1 = self.frame
        across = max(1, int(round((x1 - x0) / step)))
        n = max(8, min(520, int(round(100.0 * across / len(first[0])))))
        if fine:
            self.rows = mosaic.fewer(crop(self.cells(picture, n, 32), bed), bed)
        else:
            for levels, k in ((16, 1), (8, 1), (6, 1), (6, 2)):
                self.rows = crop(self.cells(picture, min(260, n), levels), bed)
                if k > 1:
                    self.rows = [[self.rows[y // k * k][x // k * k] for x in range(len(self.rows[0]))]
                                 for y in range(len(self.rows))]
                if len(thumb.rectangles(self.rows, bed)) <= MAX_RECTS:
                    break
            self.rows = [[c for c in line for _ in range(step)] for line in self.rows for _ in range(step)]
        middle = self.at[0] + (x0 + x1) / 2 - X0, self.at[1] + (y0 + y1) / 2 - Y0
        self.x = int(round((middle[0] - len(self.rows[0]) / 2.0) / step)) * step
        self.y = int(round((middle[1] - len(self.rows) / 2.0) / step)) * step
        self.shade = {}
        self.pale = [[self.ghost(c) for c in line] for line in self.rows]
        # [(from, to)] of every row: where the print is, not the bed around it
        self.there = [[(x, x + w) for x, w, _ in thumb.line_runs([c != bed for c in line], False)] for line in self.rows]
        rise = height * UP * self.scale if self.placed else 0
        self.flat = rise < FLAT                          # no height to grow by: it fills up from front to back

    def cells(self, picture, n, levels):
        return thumb.blend_background(thumb.grid(picture, n, self.bed, levels), self.bed)

    def fits(self, ratio):
        """place and size on the bed; False when the picture was not taken from the bed's side"""
        x0, y0, x1, y1 = box([p for o in self.objects for p in o])
        self.mid = mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        base = iso(mx, my)
        seen = [iso(x, y, z) for o in self.objects for x, y in o for z in (0, self.height)]
        bx0, by0, bx1, by1 = box([(u - base[0], v - base[1]) for u, v in seen])
        if by1 <= by0 or abs((bx1 - bx0) / (by1 - by0) / ratio - 1) > 0.15:
            return False
        middle = iso(BED / 2.0, BED / 2.0)
        self.scale = SCALE
        self.at = (MID[0] + (base[0] - middle[0]) * SCALE, MID[1] + (base[1] - middle[1]) * SCALE)
        if (bx1 - bx0) * SCALE < SMALL:
            self.scale, self.at = min(4.0, SMALL / (bx1 - bx0)), MID
        # all of it, and the head above its last layer, stay on the card
        room = self.at[1] - Y0
        self.scale = min(self.scale, room / -by0 if by0 < 0 else 9e9,
                         (room - HEAD_ROOM) / (self.height * UP) if room > HEAD_ROOM else 9e9)
        self.frame = tuple(v * self.scale for v in (bx0, by0, bx1, by1))
        return True

    def spot(self, x, y, z):
        """mm -> dots of the grid (not rounded)"""
        u, v = iso(x - self.mid[0], y - self.mid[1], z)
        return self.at[0] + u * self.scale - X0, self.at[1] + v * self.scale - Y0

    def ghost(self, colour):
        if colour not in self.shade:
            a, b = thumb.unpack565(colour), thumb.unpack565(self.bed)
            self.shade[colour] = thumb.rgb565(*(int(p * GHOST + q * 0.62 * (1 - GHOST)) for p, q in zip(a, b)))
        return self.shade[colour]

    def step(self, share):
        """what a share of 0..1 looks like, rounded: nothing to draw while it stays the same"""
        rise = len(self.rows) if self.flat else self.height * UP * self.scale
        return int(round(share * rise))

    def tip(self, share):
        """where the nozzle stands (dots, in steps of STEP)"""
        top = BODY[1] + 16                               # the head stays on the card, whatever stands at the back
        if self.flat:
            return even(self.x + len(self.rows[0]) // 2), even(max(top, self.y + len(self.rows) - self.step(share)))
        o = max(self.objects, key=lambda p: (box(p)[2] - box(p)[0]) * (box(p)[3] - box(p)[1]))
        x0, y0, x1, y1 = box(o)
        x, y = self.spot((x0 + x1) / 2, (y0 + y1) / 2, self.height * share)
        return even(x), even(max(top, y))

    def paint(self, grid, share, ring):
        """into the grid; ring: colour of the ring around the present layer, None = the whole part, finished"""
        n, done = self.step(share), None
        if ring is not None and not self.flat:
            now = self.height * share
            solid = [hull([self.spot(x, y, z) for x, y in o for z in (0, now)]) for o in self.objects] if n else []
            done = []
            for y in range(self.y, self.y + len(self.rows)):
                done.append([s for s in (spans(p, y + 0.5) for p in solid) if s])
        for k, line in enumerate(self.rows):
            y = self.y + k
            if not 0 <= y < ROWS:
                continue
            pale, first = self.pale[k], len(self.rows) - n
            if ring is None or self.flat and k >= first:
                pale = line
                if ring is not None and k - first < STEP:
                    pale = [ring] * len(line)
            solid = done[k] if done else ()
            if solid:
                pale = list(pale)
                for a, b in solid:                       # dots whose middle lies in a - STEP .. b + STEP
                    u = max(0, int(math.ceil(a - STEP - 0.5)) - self.x)
                    v = max(u, int(math.floor(b + STEP - 0.5)) + 1 - self.x)
                    pale[u:v] = line[u:v]
            for a, b in self.there[k]:
                a, b = max(a, -self.x), min(b, COLS - self.x)
                if a < b:
                    grid[y][self.x + a:self.x + b] = pale[a:b]
        if ring is not None and not self.flat and n:
            for o in self.objects:
                p = [self.spot(x, y, self.height * share) for x, y in o]
                for a, b in zip(p, p[1:] + p[:1]):
                    line_cells(grid, a, b, ring)


def even(v):
    return int(round(v / float(STEP))) * STEP


def line_cells(grid, a, b, colour):
    """a line three dots wide"""
    (ax, ay), (bx, by) = a, b
    n = max(1, int(max(abs(bx - ax), abs(by - ay)) + 1))
    steep = abs(by - ay) > abs(bx - ax)
    for k in range(n + 1):
        x, y = ax + (bx - ax) * k / n, ay + (by - ay) * k / n
        for d in (-1, 0, 1):
            u, v = (int(x + d), int(y)) if steep else (int(x), int(y + d))
            if 0 <= u < COLS and 0 <= v < ROWS:
                grid[v][u] = colour


def empty():
    return [list(line) for line in BED_MAP]


EDGE_X = [x for x in range(COLS) if any(line[x] in HOT for line in BED_MAP)]


def edge_end(share):
    """how far to the right the edge is hot (column of the grid)"""
    return EDGE_X[0] + int(round((EDGE_X[-1] + 1 - EDGE_X[0]) * max(0.0, min(1.0, share))))


def heat_edge(grid, share):
    """the two front edges of the bed as a bar that fills up from left to right while the bed heats"""
    end = edge_end(share)
    for line in grid:
        for x in EDGE_X:
            if x >= end:
                break
            line[x] = HOT.get(line[x], line[x])


def edge_commands(share):
    """the whole edge at once, from characters: cheaper than cell by cell when much of it changes"""
    st, end = UB['stage'], X0 + edge_end(share)
    out = list(st['edge_clear']) + [c % CLASSES[3] for c in st['edge']]
    for c in st['edge']:
        head, rest = c.split(' ', 1)
        x, y, w, tail = rest.split(',', 3)
        if int(x) < end:                                 # cut off where the warmth ends
            out.append('%s %s,%s,%d,%s' % (head, x, y, min(int(w), end - int(x)), tail % CLASSES[-1]))
    return out


def head_rects(x, y):
    """the print head with its nozzle at (x, y): (x, y, w, h, what) in dots"""
    w, h = BODY
    top, left = y - 14 - h, x - w // 2
    out = [(left, top, w, h, 'body'), (left - 2, top + 4, 2, h - 8, 'case'), (left + w, top + 4, 2, h - 8, 'case'),
           (x - 10, y - 14, 22, 6, 'collar')]
    out += [(x - 6 + 2 * k, y - 8 + 2 * k, 14 - 4 * k, 2, 'nozzle') for k in range(4)]
    return [(x - 2, 0, 4, top, 'tube')] + out if top > 0 else out


def mark_head(grid, rects):
    for x, y, w, h, _ in rects:
        for v in range(max(0, y), min(ROWS, y + h)):
            for u in range(max(0, x), min(COLS, x + w)):
                grid[v][u] = HEAD


MANY = 24                                            # so many pieces of the edge: rather all of it at once


def fresh(old, new):
    """[(x, w, colour)] of what is new in a row; the head is drawn by itself"""
    a = next(i for i, (o, n) in enumerate(zip(old, new)) if o != n)
    return thumb.line_runs([n if n != o and n != HEAD else None for o, n in zip(old[a:], new[a:])], None, a)


def changes(old, new, share=None, fine=True):
    """what turns one grid into the other: (commands, texts for mosaic.Store); share: how much of the edge is hot"""
    out, step = [], 1 if fine else STEP
    if not fine:
        old, new = [line[::STEP] for line in old[::STEP]], [line[::STEP] for line in new[::STEP]]
    part = [fresh(a, b) if a != b else [] for a, b in zip(old, new)]             # [(x, w, colour)] of every row
    if share is not None and sum(1 for line in part for r in line if r[2] in EDGES) > MANY * STEP // step:
        out = edge_commands(share)
        part = [[r for r in line if r[2] not in EDGES] for line in part]
    name = lambda c: CLASSES[FIRST - c] if c <= FIRST else c             # noqa: E731
    fills = {}
    for x, y, w, h, c in thumb.join_runs(part):
        fills.setdefault(c, []).append('fill %d,%d,%d,%d,%s' % (X0 + x * step, Y0 + y * step, w * step, h * step, name(c)))
    if not fine:
        return out + [f for c in fills.values() for f in c], []
    many = {c for c, f in fills.items() if len(f) > 3}
    texts = {}
    dots = {(u, y): c for y, line in enumerate(part) for x, w, c in line if c in many for u in range(x, x + w)}
    for c, x, y, w, h, text in mosaic.texts(dots):
        texts.setdefault(c, []).append((name(c), X0 + x, Y0 + y, w, h, text))
    items = []
    for c, f in fills.items():                           # for each colour what is shorter on the wire
        if c in texts and sum(len(t[5]) + 48 for t in texts[c]) < sum(len(v) + 3 for v in f):
            items += texts[c]
        else:
            out += f
    return out, items


def head_commands(rects, colours, body):
    """colours: {'case', 'collar', 'nozzle', 'tube'}; body(x, y): the commands for the head's body there"""
    out = []
    for x, y, w, h, what in rects:
        px, py = X0 + x, Y0 + y
        if what == 'body':
            out += body(px, py)
        else:
            out.append('fill %d,%d,%d,%d,%s' % (px, py, w, h, colours[what]))
    return out
