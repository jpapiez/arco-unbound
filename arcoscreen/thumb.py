# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Model preview on the panel without picture upload (stdlib only).

The panel (TJC X2) cannot load pictures at runtime (`twfile` / external pictures are X3/X5 only), so the host
draws the slicer's thumbnail as a mosaic of `fill` rectangles: decode the PNG, average it down to a grid of cells,
reduce the colours a little so neighbouring cells match, merge equal runs into rectangles (rows, then rows of the
same run below), skip the background, and send one `fill x,y,w,h,colour` per rectangle.

Sources, in this order: Moonraker's extracted thumbnails (`server.files.metadata` -> `thumbnails[].relative_path`,
next to the G-code file) or the PNG embedded in the G-code header (`; thumbnail begin WxH len` ... base64).
"""
import base64
import itertools
import os
import struct
import zlib

GCODE_HEAD = 600000                      # bytes of the G-code header searched for an embedded thumbnail
# pixels a thumbnail may have to be decoded at all (the decoder is pure Python: a 2048 x 2048 one held the service
# for seconds); 512 x 512 is about five times the 220 px preview square. Bigger ones: no preview, as without one.
MAX_PIXELS = 512 * 512


def pick(sizes, need):
    """index of the thumbnail to use from [(width, height)]: the smallest whose longer side covers `need` px (the
    square it is fitted into), else the largest one; none above MAX_PIXELS. None when there is nothing to use."""
    ok = [(w * h, i) for i, (w, h) in enumerate(sizes) if 0 < w * h <= MAX_PIXELS]
    big = [(n, i) for n, i in ok if max(sizes[i]) >= need]
    if big:
        return min(big)[1]
    return max(ok)[1] if ok else None


# -- PNG -------------------------------------------------------------------------------------------------------
def decode_png(data):
    """-> (width, height, rows) with rows as lists of (r, g, b, a); 8-bit grey, grey+alpha, RGB, RGBA, palette"""
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('not a PNG')
    pos, idat, plte, trns = 8, [], None, None
    w = h = depth = ctype = interlace = None
    while pos < len(data):
        length, kind = struct.unpack('>I4s', data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b'IHDR':
            w, h, depth, ctype, _, _, interlace = struct.unpack('>IIBBBBB', chunk)
            if w * h > MAX_PIXELS:
                raise ValueError('PNG too large (%d x %d)' % (w, h))
        elif kind == b'PLTE':
            plte = [tuple(chunk[i:i + 3]) for i in range(0, len(chunk), 3)]
        elif kind == b'tRNS':
            trns = chunk
        elif kind == b'IDAT':
            idat.append(chunk)
        elif kind == b'IEND':
            break
    if w is None or depth != 8 or interlace:
        raise ValueError('unsupported PNG (depth %s, interlace %s)' % (depth, interlace))
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw = zlib.decompress(b''.join(idat))
    stride = w * bpp
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(h):
        ftype, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if ftype == 1:
                line[x] = (line[x] + a) & 255
            elif ftype == 2:
                line[x] = (line[x] + b) & 255
            elif ftype == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        if ctype == 6:
            px = [tuple(line[k:k + 4]) for k in range(0, stride, 4)]
        elif ctype == 2:
            px = [tuple(line[k:k + 3]) + (255,) for k in range(0, stride, 3)]
        elif ctype == 0:
            px = [(v, v, v, 255) for v in line]
        elif ctype == 4:
            px = [(line[k], line[k], line[k], line[k + 1]) for k in range(0, stride, 2)]
        else:
            px = [plte[v] + ((trns[v] if trns and v < len(trns) else 255),) for v in line]
        rows.append(px)
    return w, h, rows


# -- sources ---------------------------------------------------------------------------------------------------
def from_metadata(gcodes_root, filename, meta, need=0):
    """the Moonraker thumbnail to use (pick) as PNG bytes, or None"""
    thumbs = [t for t in meta.get('thumbnails') or () if t.get('relative_path')]
    sizes = [(int(t.get('width') or 0), int(t.get('height') or t.get('width') or 0)) for t in thumbs]
    i = pick(sizes, need)
    if i is None:
        return None
    best = thumbs[i]
    path = os.path.join(gcodes_root, os.path.dirname(filename), best['relative_path'])
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return None


def from_gcode(path, need=0):
    """the PNG embedded in the G-code header (PrusaSlicer / Orca / Cura style) to use (pick), or None"""
    try:
        with open(path, 'rb') as f:
            head = f.read(GCODE_HEAD).decode('ascii', 'replace')
    except OSError:
        return None
    bodies, sizes = [], []
    pos = 0
    while True:
        start = head.find('; thumbnail begin ', pos)
        if start < 0:
            break
        end = head.find('; thumbnail end', start)
        if end < 0:
            break
        first = head[start:head.find('\n', start)].split()
        try:
            w, h = (int(v) for v in first[3].split('x'))
        except (IndexError, ValueError):
            w = h = 0
        bodies.append(''.join(line.lstrip('; ').strip() for line in head[start:end].splitlines()[1:]))
        sizes.append((w, h))
        pos = end + 1
    i = pick(sizes, need)
    best = bodies[i] if i is not None else None
    if not best:
        return None
    try:
        return base64.b64decode(best)
    except ValueError:
        return None


# -- mosaic ----------------------------------------------------------------------------------------------------
def rgb565(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def unpack565(c):
    return ((c >> 11) & 31) << 3, ((c >> 5) & 63) << 2, (c & 31) << 3


def grid(png, cells, bg, levels=24):
    """cells x cells colours (RGB565) of the thumbnail fitted into a square, alpha over bg (RGB565);
    `levels` steps per channel make neighbouring cells equal more often (fewer rectangles)"""
    w, h, rows = png if isinstance(png, tuple) else decode_png(png)
    br, bgg, bb = unpack565(bg)
    side = max(w, h)
    ox, oy = (side - w) / 2.0, (side - h) / 2.0
    q = 255.0 / (levels - 1)
    out = []
    for cy in range(cells):
        line = []
        y0, y1 = int(cy * side / cells - oy), int((cy + 1) * side / cells - oy)
        for cx in range(cells):
            x0, x1 = int(cx * side / cells - ox), int((cx + 1) * side / cells - ox)
            r = g = b = n = 0
            alpha = 0.0
            for y in range(max(0, y0), min(h, max(y1, y0 + 1))):
                row = rows[y]
                for x in range(max(0, x0), min(w, max(x1, x0 + 1))):
                    pr, pg, pb, pa = row[x]
                    a = pa / 255.0
                    r += pr * a + br * (1 - a)
                    g += pg * a + bgg * (1 - a)
                    b += pb * a + bb * (1 - a)
                    alpha += a
                    n += 1
            if not n or alpha / n < 0.5:
                line.append(bg)              # outside the picture, or mostly transparent: the card, exactly
                continue
            r, g, b = (int(round(round(v / n / q) * q)) for v in (r, g, b))
            line.append(rgb565(min(r, 255), min(g, 255), min(b, 255)))
        out.append(line)
    return out


LIFT_NEAR = 48                       # summed RGB distance below which a model cell counts as "card coloured"
LIFT_BY = 40                         # ... and is moved this much away from the card (lighter on a dark card)


def lift(c, bg):
    """a model colour too close to the card, moved away from it so it shows (lighter on a dark card, darker on a
    light one); any other colour unchanged"""
    r, g, b = unpack565(c)
    cr, cg, cb = unpack565(bg)
    if abs(r - cr) + abs(g - cg) + abs(b - cb) > LIFT_NEAR:
        return c
    d = LIFT_BY if (cr + cg + cb) < 384 else -LIFT_BY
    return rgb565(*(max(0, min(255, v + d)) for v in (r, g, b)))


def blend_background(cells, bg, tol=40):
    """slicers paint their own background into the thumbnail: the most common border colour and everything
    close to it becomes the card colour (looks embedded, and those cells are not drawn at all)"""
    border = cells[0] + cells[-1] + [line[0] for line in cells] + [line[-1] for line in cells]
    counts = {}
    for c in border:
        counts[c] = counts.get(c, 0) + 1
    ref = max(counts, key=counts.get)
    if ref == bg:
        # a transparent thumbnail (OrcaSlicer): grid() already made the transparent cells the card, so there is no
        # painted background to blend. Blending everything "close to the card" wiped the model itself when it was
        # about as dark as the card -- a dark grey PETG cube on the Graphite theme came out as no preview at all,
        # then as half a cube (test printer, 2026-11-19). Instead the model's cells that are hard to tell from the card are
        # lifted a little, so the whole outline shows.
        return [[c if c == bg else lift(c, bg) for c in line] for line in cells]
    rr, rg, rb = unpack565(ref)

    def near(c):
        r, g, b = unpack565(c)
        return abs(r - rr) + abs(g - rg) + abs(b - rb) <= tol
    return [[bg if near(c) else c for c in line] for line in cells]


def rectangles(cells, bg):
    """[(x, y, w, h, colour)] in cell units: horizontal runs, extended downwards while the row below has the
    same run; background cells are skipped (the page already shows that colour)"""
    return join_runs(line_runs(line, bg) for line in cells)


def line_runs(line, bg, x=0):
    """[(x, w, colour)] of the cells in a row that begins at x"""
    out = []
    for c, same in itertools.groupby(line):
        w = sum(1 for _ in same)
        if c != bg:
            out.append((x, w, c))
        x += w
    return out


def join_runs(rows):
    """rectangles from the runs of one row after the other"""
    open_runs = {}                         # (x, w, colour) -> [x, y, w, h, colour]
    done = []
    for y, runs in enumerate(rows):
        nxt = {}
        for key in runs:
            rect = open_runs.pop(key, None)
            if rect:
                rect[3] += 1
            else:
                rect = [key[0], y, key[1], 1, key[2]]
            nxt[key] = rect
        done.extend(open_runs.values())
        open_runs = nxt
    done.extend(open_runs.values())
    return [tuple(r) for r in sorted(done, key=lambda r: (r[1], r[0]))]


def commands(png, x, y, size, cells=55, bg=0, levels=16):
    """fill commands that draw the thumbnail into the square (x, y, size); the background is not drawn"""
    cell = size // cells
    off = (size - cell * cells) // 2
    cmds = []
    for cx, cy, w, h, c in rectangles(blend_background(grid(png, cells, bg, levels), bg), bg):
        cmds.append('fill %d,%d,%d,%d,%d' % (x + off + cx * cell, y + off + cy * cell, w * cell, h * cell, c))
    return cmds
