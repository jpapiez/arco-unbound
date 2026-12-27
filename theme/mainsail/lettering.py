"""Lettering for the theme's logo and favicons as outlines: the SVG files carry paths, no text, so they look the
same on every device and need no installed font.

The letters are set in Barlow Black Italic (SIL Open Font License 1.1, https://github.com/jpt/barlow). The font
file is not part of the kit; give its path with ARCO_TITLE_FONT or as the generator's first argument.
Needs fontTools (pip install fonttools).

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import os
import sys

FONT_NAME = 'Barlow Black Italic'


def font_path(argv=None):
    argv = sys.argv if argv is None else argv
    p = argv[1] if len(argv) > 1 else os.environ.get('ARCO_TITLE_FONT', '')
    if not p or not os.path.isfile(p):
        sys.exit('the lettering needs Barlow-BlackItalic.ttf: pass its path as the first argument or in '
                 'ARCO_TITLE_FONT (font: https://github.com/jpt/barlow, SIL OFL 1.1)')
    return p


def outline(font_file, text, size, x, y, spacing=0.0, anchor='start'):
    """(path data, width): text set at baseline (x, y) in user units; spacing is added after every letter but the
    last, anchor 'middle' centres the ink box of the word on x (an italic word looks off when its advance box is
    centred)."""
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont

    font = TTFont(font_file)
    glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
    k = size / float(font['head'].unitsPerEm)
    names = [cmap[ord(c)] for c in text]

    def run(x0, pen_of):
        pen_x = x0
        for i, n in enumerate(names):
            glyphs[n].draw(TransformPen(pen_of, (k, 0, 0, -k, pen_x, y)))
            pen_x += glyphs[n].width * k + (spacing if i < len(names) - 1 else 0)
        return pen_x - x0

    bounds = BoundsPen(glyphs)
    width = run(0.0, bounds)
    left, _, right, _ = bounds.bounds
    x0 = x - (left + right) / 2.0 if anchor == 'middle' else x
    pen = SVGPathPen(glyphs, ntos=lambda v: ('%.2f' % v).rstrip('0').rstrip('.'))
    run(x0, pen)
    return pen.getCommands(), width
