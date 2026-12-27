"""Writes unbound-wordmark.svg: ARCO UNBOUND in one line on a dark ground, the O is a filament spool with the bookworm
in it. The flasher's progress screen is made from it (selfflash/initramfs/make-tft-art.py); the logo of the web
interface comes from gen_worm.py.

  python3 gen_logo.py /path/to/Barlow-BlackItalic.ttf     (or ARCO_TITLE_FONT; see lettering.py)
  bash render-png.sh                                      (the .png files from the .svg files)

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import os

import gen_worm
import lettering

HERE = os.path.dirname(os.path.abspath(__file__))
SIZE, BASE = 100, 80             # letter size, baseline
CAP = .70 * SIZE                 # height of the capitals
SPOOL = CAP / 2 * 1.05           # radius of the O, a little taller than the letters
WHITE, BLUE = '#ffffff', '#8fb2f2'


def main():
    font = lettering.font_path()
    first, w1 = lettering.outline(font, 'ARC', SIZE, 2, BASE, 1)
    cx, cy = 2 + w1 + SPOOL + 5, BASE - CAP / 2
    x2 = cx + SPOOL + 24
    second, w2 = lettering.outline(font, 'UNBOUND', SIZE, x2, BASE, 1)
    ring, r = SPOOL * .34, SPOOL * .6
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {round(x2 + w2 + 4)} 90">
  <title>Arco Unbound</title>
  <!-- the letters are outlines of {lettering.FONT_NAME} (SIL Open Font License 1.1), no font needed to show them -->
  <path d="{first}" fill="{WHITE}"/>
  <path d="{second}" fill="{BLUE}"/>
  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{SPOOL - ring / 2:.1f}" fill="none" stroke="{WHITE}" stroke-width="{ring:.1f}"/>
  <g transform="translate({cx - r:.1f},{cy - r:.1f})">{gen_worm.head(r, r)}</g>
</svg>
'''
    with open(os.path.join(HERE, 'unbound-wordmark.svg'), 'w', encoding='utf-8', newline=chr(10)) as f:
        f.write(svg)
    print('unbound-wordmark.svg written')


if __name__ == '__main__':
    main()
