# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The names, built-in colours and ready sets of arcoscreen/lookfile.py -> web/theme-painter/look.js, for the Theme Painter.

    python tools/gen_web_look.py            (tests/test_theme_painter.py checks that the file is up to date)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arcoscreen import lookfile                                                                # noqa: E402

OUT = os.path.join(ROOT, 'web', 'theme-painter', 'look.js')


def look(o):
    return {'design': o.design, 'size': o.size, 'bars': o.bars, 'colours': o.colours,
            'tiles': {k: list(v) for k, v in o.tiles.items()}}


def design(name):
    d = lookfile.DESIGNS[name]
    return {'title': d['title'], 'file': d['file'], 'prefix': d['prefix'], 'keys': d['keys'], 'most': d['tile_colours'],
            'sizes': d['sizes'], 'bars': d['bars'], 'pairs': d['pairs'], 'tones': d['tones'],
            'notes': lookfile.notes(name), 'header': lookfile.HEADER.replace('Flexit', d['title']),
            'sets': {k: look(v) for k, v in lookfile.READY[name].items()}}


def render():
    data = {'tiles': lookfile.TILES, 'groups': lookfile.TILE_GROUPS, 'sizes': lookfile.SIZES, 'least': lookfile.LEAST, 'figures': lookfile.FIGURES,
            'bar_pairs': lookfile.BAR_PAIRS, 'designs': {n: design(n) for n in lookfile.DESIGNS}}
    return ('// written by tools/gen_web_look.py from arcoscreen/lookfile.py. Do not edit.\nwindow.ARCO_LOOK = %s;\n'
            % json.dumps(data, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    with open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        f.write(render())
    print('wrote', OUT)
