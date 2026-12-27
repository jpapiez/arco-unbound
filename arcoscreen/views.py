# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Drawings for the result page `view` (stdlib only): the host paints into the canvas with panel commands.

`fill x,y,w,h,c`, `line x1,y1,x2,y2,c`, `cirs x,y,r,c` and `xstr x,y,w,h,font,pco,bco,xcen,ycen,sta,"text"` (sta 3 =
no background) are drawn over the page and stay until the page is redrawn. Every function returns a list of
commands for a rectangle (x, y, w, h); colours are RGB565.

* heatmap(): bed mesh, one cell per probe point, blue (low) - green - red (high) around the mean, value in each cell
* graph(): curves (lists of (x, y) data points) with axes, grid labels and a vertical marker
* screws(): the bed from above, each screw a dot coloured by how far to turn it, the turn written next to it
* parse_shaper_csv(): Klipper's calibration_data_<axis>_*.csv -> frequencies, PSD, shaper responses
"""
import csv
import glob
import os

FONT = 4                                  # cjk24: every character the host writes


def rgb565(r, g, b):
    return ((int(r) >> 3) << 11) | ((int(g) >> 2) << 5) | (int(b) >> 3)


def xstr(x, y, w, h, text, colour, xcen=1, ycen=1, font=FONT):
    return 'xstr %d,%d,%d,%d,%d,%d,0,%d,%d,3,"%s"' % (x, y, w, h, font, colour, xcen, ycen,
                                                    str(text).replace('"', "'"))


def scale_colour(t):
    """t in -1..1 -> blue (-1), green (0), red (+1)"""
    t = max(-1.0, min(1.0, t))
    if t < 0:
        a = -t
        return rgb565(40 * (1 - a), 190 * (1 - a) + 110 * a, 90 * (1 - a) + 255 * a)
    return rgb565(40 + 215 * t, 190 * (1 - t) + 60 * t, 90 * (1 - t) + 40 * t)


# -- bed mesh ----------------------------------------------------------------------------------------------------
def heatmap(matrix, x, y, w, h, text_colour, gap=3):
    """matrix: rows of z values (front row first, as Klipper's probed_matrix) -> cells drawn with the back row on top"""
    rows = [list(r) for r in matrix if r]
    if not rows:
        return []
    vals = [v for r in rows for v in r]
    mean = sum(vals) / len(vals)
    span = max(abs(v - mean) for v in vals) or 1.0
    ny, nx = len(rows), max(len(r) for r in rows)
    cw, ch = w // nx, h // ny
    ox, oy = x + (w - cw * nx) // 2, y + (h - ch * ny) // 2
    cmds = []
    for j, row in enumerate(reversed(rows)):          # back of the bed at the top of the screen
        for i, v in enumerate(row):
            cx, cy = ox + i * cw, oy + j * ch
            cmds.append('fill %d,%d,%d,%d,%d' % (cx, cy, cw - gap, ch - gap, scale_colour((v - mean) / span)))
            if cw >= 48 and ch >= 26:
                cmds.append(xstr(cx, cy, cw - gap, ch - gap, '%+.2f' % v, text_colour))
    return cmds


def mesh_stats(matrix):
    vals = [v for r in matrix or () for v in r]
    if not vals:
        return None
    return min(vals), max(vals), max(vals) - min(vals)


# -- line graphs -------------------------------------------------------------------------------------------------
def graph(x, y, w, h, curves, x_range, y_max, axis_colour, label_colour, x_ticks=(), marker=None, title=None,
          step=4):
    """curves: [(points, colour)] with points [(fx, fy)]; x_range (lo, hi); y from 0 to y_max;
    x_ticks: values written under the axis; marker: (fx, colour) vertical line; title: text top left"""
    cmds = []
    lo, hi = x_range
    pad_b = 26                                         # room for the tick labels
    gh = h - pad_b
    cmds.append('line %d,%d,%d,%d,%d' % (x, y + gh, x + w, y + gh, axis_colour))

    def px(fx):
        return x + int((fx - lo) * w / float(hi - lo))

    def py(fy):
        return y + gh - int(max(0.0, min(1.0, fy / float(y_max or 1))) * (gh - 4))
    for t in x_ticks:
        tx = px(t)
        cmds.append('line %d,%d,%d,%d,%d' % (tx, y + gh, tx, y + gh + 5, axis_colour))
        cmds.append(xstr(tx - 30, y + gh + 4, 60, 22, '%g' % t, label_colour))
    if marker:
        mx = px(marker[0])
        cmds.append('line %d,%d,%d,%d,%d' % (mx, y, mx, y + gh, marker[1]))
    for points, colour in curves:
        last = None
        bucket = {}
        for fx, fy in points:                          # one point per `step` pixels: the highest in that column
            if lo <= fx <= hi:
                col = (px(fx) - x) // step
                bucket[col] = max(bucket.get(col, 0.0), fy)
        pts = [(x + col * step, py(bucket[col])) for col in sorted(bucket)]
        # flat stretches become one line: keep a point only where the height changes (or at the ends)
        keep = [pt for i, pt in enumerate(pts) if i in (0, len(pts) - 1) or not pts[i - 1][1] == pt[1] == pts[i + 1][1]]
        for pt in keep:
            if last:
                cmds.append('line %d,%d,%d,%d,%d' % (last[0], last[1], pt[0], pt[1], colour))
            last = pt
    if title:
        cmds.append(xstr(x + 6, y + 2, w - 12, 26, title, label_colour, xcen=0, ycen=0))
    return cmds


def parse_shaper_csv(path):
    """-> {'freq': [...], 'psd': [...], 'shapers': {'mzv': [...], ...}} from Klipper's calibration data file"""
    with open(path, newline='') as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError('empty calibration file')
    head = [c.strip() for c in rows[0]]
    idx = {name: i for i, name in enumerate(head)}
    psd_col = idx.get('psd_xyz', 1)
    shapers = {}
    for i, name in enumerate(head):
        if '(' in name:
            shapers[name.split('(')[0]] = i
    out = {'freq': [], 'psd': [], 'shapers': {k: [] for k in shapers}}
    for r in rows[1:]:
        try:
            out['freq'].append(float(r[0]))
            out['psd'].append(float(r[psd_col]))
            for k, i in shapers.items():
                out['shapers'][k].append(float(r[i]))
        except (ValueError, IndexError):
            continue
    return out


def newest_csv(axis, folder='/tmp'):
    files = glob.glob(os.path.join(folder, 'calibration_data_%s_*.csv' % axis))
    return max(files, key=os.path.getmtime) if files else None


def shaper_graph(data, shaper, freq, x, y, w, h, colours, title, f_range=(0, 140)):
    """PSD (accent), PSD after the recommended shaper (green) and the shaper's response (muted)"""
    psd, f = data['psd'], data['freq']
    peak = max(psd) if psd else 1.0
    resp = data['shapers'].get(shaper) or []
    curves = [(list(zip(f, psd)), colours['accent_hi'])]
    if resp and len(resp) == len(psd):
        curves.append((list(zip(f, [p * r for p, r in zip(psd, resp)])), colours['ok']))
        curves.append((list(zip(f, [r * peak for r in resp])), colours['muted']))
    return graph(x, y, w, h, curves, f_range, peak, colours['card_line'], colours['muted'],
                 x_ticks=range(f_range[0], f_range[1] + 1, 20), marker=(freq, colours['danger_hi']) if freq else None,
                 title=title)


# -- bed screws --------------------------------------------------------------------------------------------------
def screws(items, bed, x, y, w, h, colours):
    """items: [{'name', 'x', 'y', 'base', 'turn' ('CW 00:18')}]; bed: (xmin, ymin, xmax, ymax) in mm"""
    bx0, by0, bx1, by1 = bed
    s = min(w / float(bx1 - bx0), h / float(by1 - by0))
    bw, bh = int((bx1 - bx0) * s), int((by1 - by0) * s)
    ox, oy = x + (w - bw) // 2, y + (h - bh) // 2
    cmds = ['fill %d,%d,%d,%d,%d' % (ox, oy, bw, bh, colours['deep'])]
    for it in items:
        sx = ox + int((it['x'] - bx0) * s)
        sy = oy + bh - int((it['y'] - by0) * s)        # front of the bed at the bottom
        minutes = turn_minutes(it.get('turn'))
        if it.get('base'):
            col = colours['accent_hi']
        elif minutes <= 5:
            col = colours['ok']
        elif minutes <= 15:
            col = rgb565(255, 194, 61)
        else:
            col = colours['danger_hi']
        cmds.append('cirs %d,%d,%d,%d' % (sx, sy, 14, col))
        label = it.get('label') or ''
        lx = min(max(sx - 90, x), x + w - 180)
        ly = sy + 20 if sy < y + h // 2 else sy - 50
        cmds.append(xstr(lx, ly, 180, 28, label, colours['text']))
    return cmds


def turn_minutes(turn):
    """'CW 00:18' -> 18 (minutes of a full turn: 01:00 = one turn)"""
    try:
        hh, mm = turn.split()[-1].split(':')
        return int(hh) * 60 + int(mm)
    except (AttributeError, ValueError, IndexError):
        return 0
