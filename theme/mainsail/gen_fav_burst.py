"""Writes favicon-alt-burst.svg, a letter mark for the browser tab (burst with A), the letter as an outline. The active
tab icon is the bookworm from gen_worm.py.

  python3 gen_fav_burst.py /path/to/Barlow-BlackItalic.ttf     (or ARCO_TITLE_FONT; see lettering.py)
  bash render-png.sh                                           (the .png files from the .svg files)

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import math
import os
import random

import lettering

HERE = os.path.dirname(os.path.abspath(__file__))
CX, CY = 32, 32
SIZE = 38                 # letter size
OUTLINE = 6               # width of the dark outline (a tab icon is 16 px: it needs the weight)


def burst(ro, ri, n, jit, seed):
    random.seed(seed)
    pts = []
    for i in range(2 * n):
        ang = math.pi * i / n - math.pi / 2
        r = ro if i % 2 == 0 else ri
        f = 1 + random.uniform(-jit, jit)
        pts.append(f"{CX + r*f*math.cos(ang):.1f},{CY + r*f*math.sin(ang):.1f}")
    return " ".join(pts)


def mark(font, letter, fname):
    b1 = burst(31, 22, 15, 0.12, 5)
    b2 = burst(27, 18, 15, 0.12, 5)
    b3 = burst(21, 14, 11, 0.10, 2)
    d, _ = lettering.outline(font, letter, SIZE, CX, 45.5, 0, 'middle')
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <title>{letter}</title>
  <rect x="1" y="1" width="62" height="62" rx="14" fill="#0e2247"/>
  <polygon points="{b1}" fill="#eaf2ff"/>
  <polygon points="{b2}" fill="#2e74f2"/>
  <polygon points="{b3}" fill="#5b97ff" opacity="0.7"/>
  <!-- the letter is an outline of {lettering.FONT_NAME} (SIL Open Font License 1.1), no font needed to show it -->
  <path d="{d}" fill="none" stroke="#08152e" stroke-width="{OUTLINE}" stroke-linejoin="round"/>
  <path d="{d}" fill="#ffffff"/>
</svg>
'''
    with open(os.path.join(HERE, fname), 'w', encoding='utf-8', newline=chr(10)) as f:
        f.write(svg)
    print(fname, 'written')


def main():
    font = lettering.font_path()
    mark(font, 'A', 'favicon-alt-burst.svg')


if __name__ == '__main__':
    main()
