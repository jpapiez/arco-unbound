# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Pictures as text: the panel cannot load a picture, but it draws characters fast (stdlib only).

Display 0.7.6 has a font whose characters are 3 px high: every pattern of 2 x 3 dots, solid runs and gaps. One colour of a
picture is one text over the whole width of the picture, without a background; the panel breaks the lines at its right
edge. That is a fifth of the bytes `fill` needs for the same dots, so a picture can have every dot of the screen.
"""
from . import thumb

SINCE = (0, 7, 6)                                    # the display version that has the font and the store
TILE_W, TILE_H = 2, 3
FONT = 36                                            # number of the font in the panel
SLOTS, ROOM = 64, 600                                # texts the panel keeps (boot.va_p0 ...), characters each
KEEP = 40                                            # a shorter text is not worth a place in the store
COLOURS = 24                                         # of a picture: more are hardly seen and cost time
GAPS = (64, 48, 32, 24, 16, 12, 8, 7, 6, 5, 4, 3, 2, 1)          # tiles nothing is drawn on
SOLID = (24, 16, 12, 8, 6, 4, 3, 2)                  # tiles that are full
FULL = 63
CHARS = [chr(c) for c in range(0x21, 0x7F) if chr(c) not in '"\\|']      # no quote, no escape, no separator
TILE = {p: CHARS[p - 1] for p in range(1, 64)}       # bit k = dot k of the tile: left to right, then down
GAP = {n: CHARS[63 + i] for i, n in enumerate(GAPS)}
RUN = {n: CHARS[63 + len(GAPS) + i] for i, n in enumerate(SOLID)}


def glyphs():
    """{character: (width in px, dots line by line)} for the font of the display project"""
    out = {}
    for p, c in TILE.items():
        out[c] = (TILE_W, [p >> k & 1 for k in range(TILE_W * TILE_H)])
    for table, dot in ((GAP, 0), (RUN, 1)):
        for n, c in table.items():
            out[c] = (n * TILE_W, [dot] * (n * TILE_W * TILE_H))
    return out


def runs(n, sizes, table):
    out = []
    for s in sizes:
        while n >= s:
            out.append(table[s])
            n -= s
    return ''.join(out)


def split(dots):
    """{colour: {(tile x, tile y): pattern}} of {(x, y): colour}"""
    out = {}
    for (x, y), c in dots.items():
        tiles = out.setdefault(c, {})
        at = x // TILE_W, y // TILE_H
        tiles[at] = tiles.get(at, 0) | 1 << (x % TILE_W + y % TILE_H * TILE_W)
    return out


def line(row, x0, wide):
    """the characters of one row of tiles {x: pattern}, exactly `wide` tiles from x0 on"""
    out, x = [], x0
    for u in sorted(row):
        if u < x:
            continue                                     # part of a solid run already
        out.append(runs(u - x, GAPS, GAP))
        n = 1
        if row[u] == FULL:
            while row.get(u + n) == FULL:
                n += 1
        out.append(runs(n, SOLID, RUN) if n > 1 else '')
        used = n
        if n > 1:
            rest = n
            for s in SOLID:
                rest %= s
            used = n - rest
        if n == 1 or used < n:
            out.append(TILE[row[u]])
        x = u + n
    out.append(runs(x0 + wide - x, GAPS, GAP))
    return ''.join(out)


def texts(dots, room=ROOM):
    """[(colour, x, y, w, h, text)] in px: {(x, y): colour} as texts of at most `room` characters"""
    out = []
    for colour, tiles in split(dots).items():
        x0, x1 = min(x for x, _ in tiles), max(x for x, _ in tiles) + 1
        rows = {}
        for (x, y), p in tiles.items():
            rows.setdefault(y, {})[x] = p
        y0, text, y = min(rows), '', min(rows)
        for y in range(min(rows), max(rows) + 1):
            part = line(rows.get(y, {}), x0, x1 - x0)
            if text and len(text) + len(part) > room:
                out.append((colour, x0 * TILE_W, y0 * TILE_H, (x1 - x0) * TILE_W, (y - y0) * TILE_H, text))
                y0, text = y, ''
            text += part
        out.append((colour, x0 * TILE_W, y0 * TILE_H, (x1 - x0) * TILE_W, (y + 1 - y0) * TILE_H, text))
    return out


def picture(png, x, y, size, bg):
    """texts() of a preview in the square (x, y, size) on the colour bg, dot by dot"""
    cells = fewer(thumb.blend_background(thumb.grid(png, size, bg, 32), bg), bg)
    dots = {(u, v): c for v, row in enumerate(cells) for u, c in enumerate(row) if c != bg}
    return [(c, x + u, y + v, w, h, text) for c, u, v, w, h, text in texts(dots)]


def fewer(cells, bg, n=COLOURS):
    """the picture in its n most important colours: the frequent ones and those far from all others"""
    count = {}
    for row in cells:
        for c in row:
            count[c] = count.get(c, 0) + 1
    count.pop(bg, None)
    if len(count) <= n:
        return cells
    rgb = {c: thumb.unpack565(c) for c in count}
    near, to = dict.fromkeys(count, 1 << 30), {bg: bg}
    for _ in range(n):
        new = max(count, key=lambda c: count[c] * near[c])
        r, g, b = rgb[new]
        for c, (u, v, w) in rgb.items():
            d = (u - r) ** 2 + (v - g) ** 2 + (w - b) ** 2
            if d < near[c]:
                near[c], to[c] = d, new
    return [[to[c] for c in row] for row in cells]


class Put(str):
    """the command that writes a text into the store"""
    slot = text = None


class Store(object):
    """the texts the panel keeps: a picture shown before is drawn again without being sent again"""

    def __init__(self):
        self.held = {}                               # {slot: text} written to the panel
        self.used, self.clock = [0] * SLOTS, 0

    def wrote(self, cmd):
        self.held[cmd.slot] = cmd.text

    def forget(self):
        self.held.clear()

    def commands(self, items):
        """the commands that draw texts(); what the panel does not have yet is written first"""
        out, places = [], {t: k for k, t in self.held.items()}
        self.clock += 1
        for item in items:
            k = places.get(item[5])
            if k is not None:
                self.used[k] = self.clock
        for colour, x, y, w, h, text in items:
            k = places.get(text)
            if k is None and len(text) >= KEEP:
                k = min(range(SLOTS), key=lambda i: self.used[i])
                if self.used[k] == self.clock:
                    k = None                         # all of them in this very picture
                else:
                    self.used[k] = self.clock
                    self.held.pop(k, None)           # not known again before it is written
                    put = Put('boot.va_p%d.txt="%s"' % (k, text))
                    put.slot, put.text = k, text
                    out.append(put)
            out.append('xstr %d,%d,%d,%d,%d,%s,0,0,0,3,%s' % (
                x, y, w, h, FONT, colour, '"%s"' % text if k is None else 'boot.va_p%d.txt' % k))
        return out


def draw(items, put):
    """what the panel makes of texts(): put(x, y, colour) for every dot (tests, simulator)"""
    G = glyphs()
    for colour, x, y, w, h, text in items:
        u, v = 0, 0
        for c in text:
            gw, dots = G[c]
            if u + gw > w:
                u, v = 0, v + TILE_H
            assert u + gw <= w and v + TILE_H <= h, 'a character past the edge'
            for k, on in enumerate(dots):
                if on:
                    put(x + u + k % gw, y + v + k // gw, colour)
            u += gw
