"""Writes the bookworm marks: sidebar-logo.svg (the worm in a filament spool, top bar of Mainsail; copy in
variants/shared), favicon-source.svg (its head alone, browser tab), and the same spool into ../fluidd/custom.css.

  python3 gen_worm.py         (no font needed)
  bash render-png.sh          (the .png files from the .svg files)

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE. The mascot itself is not under the AGPL,
see NOTICE.
"""
import os
import re
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
WORM, NAVY, WHITE = '#5f92e6', '#17245c', '#ffffff'
FLUIDD = os.path.join(HERE, '..', 'fluidd', 'custom.css')


def head(c, r):
    """the head with its round glasses, middle at (c, c), radius r"""
    n = lambda v: ('%.1f' % v).rstrip('0').rstrip('.')
    eye_y, lens, off = c - r * .08, r * .43, r * .45
    o = ['<circle cx="%s" cy="%s" r="%s" fill="%s"/>' % (n(c), n(c), n(r), WORM)]
    for x in (c - off, c + off):
        o.append('<circle cx="%s" cy="%s" r="%s" fill="%s" stroke="%s" stroke-width="%s"/>'
                 % (n(x), n(eye_y), n(lens), WHITE, NAVY, n(r * .13)))
        o.append('<circle cx="%s" cy="%s" r="%s" fill="%s"/>' % (n(x), n(eye_y + lens * .135), n(lens * .42), NAVY))
    o.append('<path d="M%s,%s Q%s,%s %s,%s" fill="none" stroke="%s" stroke-width="%s" stroke-linecap="round"/>'
             % (n(c - r * .2), n(c + r * .56), n(c), n(c + r * .78), n(c + r * .2), n(c + r * .56), NAVY, n(r * .09)))
    return ''.join(o)


def spool():
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 72 72"><title>Arco Unbound</title>'
            '<circle cx="36" cy="36" r="30.6" fill="none" stroke="%s" stroke-width="8.8"/>%s</svg>\n'
            % (WHITE, head(36, 23.5)))


def tab():
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><title>Arco Unbound</title>%s</svg>\n'
            % head(32, 32))


def data_uri(svg):
    return 'data:image/svg+xml,' + quote(svg.strip(), safe=" =/:,.'()-")


def main():
    for rel, svg in (('sidebar-logo.svg', spool()), (os.path.join('variants', 'shared', 'sidebar-logo.svg'), spool()),
                     ('favicon-source.svg', tab())):
        with open(os.path.join(HERE, rel), 'w', encoding='utf-8', newline='\n') as f:
            f.write(svg)
        print(rel, 'written')
    with open(FLUIDD, encoding='utf-8', newline='') as f:
        css = f.read()
    css, n = re.subn(r'(\.app-logo\{[^}]*?)url\("data:image/svg\+xml,[^"]*"\)',
                     lambda m: '%surl("%s")' % (m.group(1), data_uri(spool())), css)
    if n != 1:
        raise SystemExit('fluidd/custom.css: expected one logo, found %d' % n)
    with open(FLUIDD, 'w', encoding='utf-8', newline='') as f:
        f.write(css)
    print('fluidd/custom.css written')


if __name__ == '__main__':
    main()
