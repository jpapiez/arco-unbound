# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The colours of a print whose filament changes with the height, for its preview (stdlib only).

OrcaSlicer paints parts and painted models in their colours, but a filament change at a height (right click on the layer
slider) is not in its preview: the whole model has the first colour. The moves in the file say which filament is on the
outside where, so the preview is coloured by them. Seen from the preview's side (front left corner of the bed, 45 degrees
from above, see stage.py) the higher of two points on the same spot is the nearer one: every visible line is entered in
a grid, the highest stays.

Reading a big file takes a while on the printer: this file, run as a script, does it in a process of its own with the
lowest priority (look()), and the preview is shown in one colour until then. Anything that does not fit (several
filaments in one layer, a preview from another side, no colours in the file) leaves the preview as it is.
"""
import array
import asyncio
import base64
import json
import math
import os
import re
import sys
import time

UP = 0.5 ** 0.5
SHOWN = (b'Outer wall', b'Inner wall', b'Overhang wall', b'Top surface', b'Ironing', b'Gap infill',       # Orca
         b'External perimeter', b'Perimeter', b'Overhang perimeter', b'Top solid infill', b'Gap fill')    # PrusaSlicer
FLAT = (b'Top surface', b'Ironing', b'Top solid infill')
CELLS = 240                                          # of the result at most, along the longer side of the model
FINE = 0.45                                          # mm: a cell while reading, about as wide as a line
LOW, HIGH, TALL = -10.0, 320.0, 340.0                # mm: what is looked at, x and y; z
SPAN = HIGH - LOW
COLS, ROWS = int(2 * SPAN * UP / FINE) + 3, int((SPAN + TALL * UP) / FINE) + 3
TAIL = 1024 * 1024                                   # bytes of the end searched for the slicer's own notes
CHUNK = 1024 * 1024
BUDGET = 120                                         # s for one file
NONE = 255                                           # a cell nothing is in
TOP, LEFT, FRONT = 0, 1, 2                           # which way the outside looks there
SHADE = (0.93, 0.62, 0.70)                           # how light Orca shows these three; for a colour too dark to tell
DARK = 56                                            # a colour below this brightness says nothing about light and shade
RE_USED = re.compile(rb'^; filament used \[mm\] = ([^\r\n]*)', re.M)
RE_COLOUR = re.compile(rb'^; filament_colour = ([^\r\n]*)', re.M)
RE_BLOCK = re.compile(rb'^(?:;TYPE:([^\r\n]*)|;Z:([\d.]+)|T(\d+)\b)[^\n]*\n?', re.M)
RE_MOVE = re.compile(rb'^G([0-3])(?= )(?: X(-?[\d.]+))?(?: Y(-?[\d.]+))?(?: Z-?[\d.]+)?'
                     rb'(?: I(-?[\d.]+))?(?: J(-?[\d.]+))?(?: E(-?[\d.]+))?', re.M)


def tones(path):
    """[(r, g, b)] of the project's filaments when the print uses more than one of them, else []"""
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, os.path.getsize(path) - TAIL))
            tail = f.read()
        used, listed = RE_USED.search(tail), RE_COLOUR.search(tail)
        if not used or not listed or sum(1 for v in used.group(1).split(b',') if float(v) > 0) < 2:
            return []
        out = []
        for v in listed.group(1).decode('ascii', 'replace').split(';'):
            v = v.strip(' "').lstrip('#')
            out.append(tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)))
        return out
    except (OSError, ValueError):
        return []


# -- the preview -----------------------------------------------------------------------------------------------------
async def look(path):
    """read() in a process of its own; {} when it says nothing"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, '-I', os.path.abspath(__file__), path, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), BUDGET + 30)
        return json.loads(out.decode('ascii') or '{}')
    except (asyncio.TimeoutError, ValueError):
        return {}
    finally:
        if proc.returncode is None:                      # too long, or nobody wants it any more
            proc.kill()


def light(rgb):
    return 0.30 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2]


def middle(pixels):
    return tuple(sorted(p[k] for p in pixels)[len(pixels) // 2] for k in range(3))


def miss(seen, colour):
    """how badly a colour explains a pixel, whatever the light on it"""
    s = max(0.5, min(1.1, light(seen) / max(1.0, light(colour))))
    return sum(abs(a - b * s) for a, b in zip(seen, colour))


def colour(picture, found, colours):
    """the decoded preview (thumb.decode_png) in the colours the file prints; as it is when they do not belong together"""
    w, h, rows = picture
    if not found or not colours:
        return picture
    cells, cw, ch = base64.b64decode(found['cells']), found['w'], found['h']
    ys = [y for y, line in enumerate(rows) if any(p[3] > 127 for p in line)]
    xs = [x for line in rows for x, p in enumerate(line) if p[3] > 127]
    if not ys:
        return picture
    x0, y0, x1, y1 = min(xs), ys[0], max(xs) + 1, ys[-1] + 1
    if abs((x1 - x0) / float(y1 - y0) / (found['wide'] / found['tall']) - 1) > 0.1:
        return picture                                   # taken from another side, or something else is in it
    filled = spread(cells, cw, ch)
    fx, fy = found['wide'] / (x1 - x0), found['tall'] / (y1 - y0)
    code = {}
    for y in range(y0, y1):
        line = rows[y]
        at = min(ch - 1, int((y - y0 + 0.5) * fy)) * cw
        for x in range(x0, x1):
            if line[x][3] > 0:
                code[x, y] = filled[at + min(cw - 1, int((x - x0 + 0.5) * fx))]
    groups = {}
    for (x, y), c in code.items():
        if c != NONE and rows[y][x][3] > 200:
            groups.setdefault(c >> 2, []).append(rows[y][x])
    groups = {t: middle(p) for t, p in groups.items() if t < len(colours)}
    if len(groups) < 2:
        return picture
    base = min((colours[t] for t in sorted(groups)), key=lambda c: sum(miss(m, c) for m in groups.values()))
    if all(miss(m, colours[t]) + 12 < miss(m, base) for t, m in groups.items() if colours[t] != base):
        return picture                                   # every filament is in the picture already
    out = [list(line) for line in rows]
    for (x, y), c in code.items():
        if c == NONE or c >> 2 >= len(colours):
            continue
        p, new = rows[y][x], colours[c >> 2]
        if new == base:
            continue
        s = SHADE[c & 3] if light(base) < DARK else min(1.1, light(p) / light(base))
        # a little of the light itself as well, or a black part would be a flat patch
        out[y][x] = tuple(min(255, int(v * s + 16 * s)) for v in new) + (p[3],)
    return w, h, out


def spread(cells, w, h):
    """the empty cells between lines get what is next to them"""
    cells = bytearray(cells)
    for _ in range(4):
        new = bytearray(cells)
        for k, c in enumerate(cells):
            if c == NONE:
                for n in (k - w, k - 1 if k % w else -1, k + 1 if (k + 1) % w else -1, k + w):
                    if 0 <= n < w * h and cells[n] != NONE:
                        new[k] = cells[n]
                        break
        cells = new
    return cells


# -- the reading process ---------------------------------------------------------------------------------------------
class Mixed(Exception):
    """several filaments in one layer: the slicer coloured this one itself"""


def lines(path, clock=time.monotonic, budget=BUDGET):
    """(z, tool, flat, [(x0, y0, x1, y1)]) for every stretch of visible lines"""
    end_at = clock() + budget
    z, tool, kind, x, y = 0.0, 0, None, 0.0, 0.0
    rest = b''
    with open(path, 'rb') as f:
        while True:
            data = f.read(CHUNK)
            last = not data
            data = rest + data
            cut = len(data) if last else data.rfind(b'\n') + 1
            rest, data = data[cut:], data[:cut]
            marks = list(RE_BLOCK.finditer(data))
            for m, stop in zip([None] + marks, [m.start() for m in marks] + [len(data)]):
                start = m.end() if m else 0
                if m:
                    if m.group(1) is not None:
                        kind = m.group(1).strip()
                    elif m.group(2):
                        z = float(m.group(2))
                    else:
                        tool = int(m.group(3))
                if kind not in SHOWN:                    # only where the nozzle goes on from counts
                    for g in RE_MOVE.findall(data, max(start, stop - 2000), stop):
                        x, y = float(g[1] or x), float(g[2] or y)
                    continue
                out = []
                for g, gx, gy, i, j, e in RE_MOVE.findall(data, start, stop):
                    nx, ny = float(gx or x), float(gy or y)
                    if e and e[:1] != b'-' and (gx or gy):
                        if g in b'01':
                            out.append((x, y, nx, ny))
                        else:
                            out += arc(x, y, nx, ny, float(i or 0), float(j or 0), g == b'2')
                    x, y = nx, ny
                if out:
                    yield z, tool, kind in FLAT, out
            if last:
                return
            if clock() > end_at:
                raise TimeoutError('too long')


def arc(x0, y0, x1, y1, i, j, clockwise):
    cx, cy, r = x0 + i, y0 + j, math.hypot(i, j)
    a, b = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    if clockwise and b >= a:
        b -= 2 * math.pi
    elif not clockwise and b <= a:
        b += 2 * math.pi
    n = max(1, min(64, int(abs(b - a) * r / 1.0), int(abs(b - a) / 0.5)))
    pts = [(x0, y0)] + [(cx + r * math.cos(a + (b - a) * k / n), cy + r * math.sin(a + (b - a) * k / n))
                        for k in range(1, n)] + [(x1, y1)]
    return [p + q for p, q in zip(pts, pts[1:])]


def read(path, budget=BUDGET):
    """what is on the outside where, as a dict for json: w, h, cells (tool * 4 + direction, NONE); {} = one filament"""
    layer = {}
    # the whole bed at once instead of a list of all lines: a big file has millions, more than the printer's memory likes
    cells, high = bytearray([NONE]) * (COLS * ROWS), array.array('f', [-1.0]) * (COLS * ROWS)
    for z, tool, flat, segments in lines(path, budget=budget):
        if layer.setdefault(z, tool) != tool:
            raise Mixed('several filaments at %.2f mm' % z)
        if not 0 <= z <= TALL or tool > 60:
            raise Mixed('not a print for this printer')
        lift = (z - TALL) * UP / FINE
        for x0, y0, x1, y1 in segments:
            if not (LOW <= x0 <= HIGH and LOW <= y0 <= HIGH and LOW <= x1 <= HIGH and LOW <= y1 <= HIGH):
                continue
            code = tool * 4 + (TOP if flat else LEFT if abs(y1 - y0) > abs(x1 - x0) else FRONT)
            a, b = (x0 - y0 + SPAN) * UP / FINE, (HIGH - (x0 + y0) * 0.5) / FINE - lift
            c, d = (x1 - y1 + SPAN) * UP / FINE, (HIGH - (x1 + y1) * 0.5) / FINE - lift
            n = int(max(abs(c - a), abs(d - b))) + 1
            c, d = (c - a) / n, (d - b) / n
            for _ in range(n + 1):
                k = int(b) * COLS + int(a)
                if z >= high[k]:
                    high[k], cells[k] = z, code
                if z >= high[k + 1]:                     # a line is wider than a cell: no gap to what lies below
                    high[k + 1], cells[k + 1] = z, code
                a, b = a + c, b + d
    if len(set(layer.values())) < 2:
        return {}
    return cut_out(cells, high)


def cut_out(cells, high):
    """the model without the empty bed around it, not finer than a preview needs"""
    rows = [cells[y * COLS:(y + 1) * COLS] for y in range(ROWS)]
    used = [y for y, line in enumerate(rows) if line.count(NONE) < COLS]
    if not used:
        return {}
    y0, y1 = used[0], used[-1] + 1
    x0 = min(COLS - len(line.lstrip(b'\xff')) for line in rows[y0:y1] if line.count(NONE) < COLS)
    x1 = max(len(line.rstrip(b'\xff')) for line in rows[y0:y1])
    step = max(1, -(-max(x1 - x0, y1 - y0) // CELLS))
    w, h = -(-(x1 - x0) // step), -(-(y1 - y0) // step)
    out = bytearray()
    for y in range(h):
        for x in range(w):
            best, code = -1.0, NONE
            for v in range(y0 + y * step, min(y1, y0 + (y + 1) * step)):
                for k in range(v * COLS + x0 + x * step, v * COLS + min(x1, x0 + (x + 1) * step)):
                    if high[k] > best:
                        best, code = high[k], cells[k]
            out.append(code)
    return {'w': w, 'h': h, 'wide': (x1 - x0) / step, 'tall': (y1 - y0) / step,
            'cells': base64.b64encode(bytes(out)).decode('ascii')}


def main(path):
    if hasattr(os, 'nice'):
        os.nice(19)
    try:
        print(json.dumps(read(path)))
    except Mixed:
        print('{}')


if __name__ == '__main__':
    main(sys.argv[1])
