"""The Mainsail theme's logo and tab icons carry their letters as outlines: no text, no font name, so they look
the same on every device and need no installed font (2026-11-27).

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import glob
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import xml.dom.minidom
import zlib

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THEME = os.path.join(KIT, 'theme', 'mainsail')
PNG_SIG = b'\x89PNG\r\n\x1a\n'
STRIP_TYPES = (b'tEXt', b'zTXt', b'iTXt', b'tIME', b'eXIf')


def png_chunk(ctype, body):
    return struct.pack('>I', len(body)) + ctype + body + struct.pack('>I', zlib.crc32(ctype + body))


def png_chunks(data):
    """[(type, body)] of a PNG, up to and including IEND"""
    out, i = [], len(PNG_SIG)
    while i + 8 <= len(data):
        length, ctype = struct.unpack('>I4s', data[i:i + 8])
        out.append((ctype, data[i + 8:i + 8 + length]))
        i += 12 + length
        if ctype == b'IEND':
            break
    return out


def read(path, mode='r'):
    with open(path, mode, **({} if 'b' in mode else {'encoding': 'utf-8'})) as f:
        return f.read()


class ThemeLettering(unittest.TestCase):
    def test_no_text_and_no_font_name_in_any_svg(self):
        files = glob.glob(os.path.join(THEME, '*.svg')) + glob.glob(os.path.join(THEME, 'variants', '*', '*.svg'))
        self.assertGreaterEqual(len(files), 5)
        for p in files:
            text = read(p)
            for word in ('<text', 'font-family', 'font-face', '@font'):
                self.assertNotIn(word, text, '%s: %s' % (os.path.basename(p), word))

    def test_wordmark_and_letter_marks_are_paths(self):
        for name in ('unbound-wordmark.svg', 'favicon-alt-burst.svg'):
            text = read(os.path.join(THEME, name))
            self.assertIn('<path d="M', text, name)
            self.assertIn('SIL Open Font License', text, name)

    def test_the_worm_is_what_its_generator_draws_in_both_interfaces(self):
        spec = importlib.util.spec_from_file_location('gen_worm', os.path.join(THEME, 'gen_worm.py'))
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        self.assertEqual(read(os.path.join(THEME, 'sidebar-logo.svg')), gen.spool())
        self.assertEqual(read(os.path.join(THEME, 'favicon-source.svg')), gen.tab())
        for svg in (gen.spool(), gen.tab()):
            xml.dom.minidom.parseString(svg)
        css = read(os.path.join(KIT, 'theme', 'fluidd', 'custom.css'))
        rule = css[css.index('.toolbar-logo .logo-wrapper,.toolbar-logo .app-logo{'):]
        uri = rule[rule.index('url("') + 5:rule.index('")')]
        self.assertTrue(uri.startswith('data:image/svg+xml,'))
        self.assertEqual(urllib.parse.unquote(uri.split(',', 1)[1]), gen.spool().strip())
        for c in '#<>"\n':
            self.assertNotIn(c, uri)

    def test_the_scrollbar_is_the_same_in_all_four_style_sheets(self):
        blocks = set()
        for name in ('theme/mainsail/custom.css', 'theme/mainsail/variants/voron-dark/custom.css',
                     'theme/mainsail/variants/voron-light/custom.css', 'theme/fluidd/custom.css'):
            css = read(os.path.join(KIT, *name.split('/')))
            self.assertNotIn('wormride', css)                       # the worm is in the top bar already
            self.assertEqual(css.count('{'), css.count('}'), name)
            start = css.index('/* \u2500\u2500\u2500\u2500\u2500 scrollbar')
            blocks.add(css[start:css.index('padding-box;\n}\n', start)])
        self.assertEqual(len(blocks), 1)
        block = blocks.pop()
        self.assertIn('scrollbar-color:auto!important', block)      # Mainsail's own colour switches the rest off
        self.assertNotIn('position:fixed', block)                   # nothing floats over the page

    def test_the_installation_screen_is_drawn_from_the_wordmark(self):
        tool = read(os.path.join(KIT, 'selfflash', 'initramfs', 'make-tft-art.py'))
        self.assertIn("'unbound-wordmark.png'", tool)
        data = read(os.path.join(THEME, 'unbound-wordmark.png'), 'rb')
        self.assertEqual(struct.unpack('>II', data[16:24]), (1474, 180))
        art = read(os.path.join(KIT, 'selfflash', 'initramfs', 'arco-tft-art.txt'))
        boxes = [tuple(int(v) for v in ln[5:].split(',')) for ln in art.splitlines() if ln.startswith('fill ')]
        self.assertGreater(len(boxes), 500)
        self.assertLess(sum(len(ln) + 3 for ln in art.splitlines()), 70000)     # about 6 s at 115200 baud
        self.assertLess(max(y + h for x, y, w, h, c in boxes), 116)             # the rule below the logo
        left, right = min(b[0] for b in boxes), max(b[0] + b[2] for b in boxes)
        self.assertTrue(0 <= left and right <= 800)
        self.assertLess(abs(left + right - 800), 8)                             # in the middle

    def test_copies_in_shared_are_the_same_files(self):
        for name in ('sidebar-logo.svg', 'sidebar-logo.png', 'favicon-16x16.png', 'favicon-32x32.png'):
            self.assertEqual(read(os.path.join(THEME, name), 'rb'),
                             read(os.path.join(THEME, 'variants', 'shared', name), 'rb'), name)

    def test_no_text_or_time_chunks_in_any_png(self):
        # render-png.sh runs strip_png.py; a PNG rendered without it carries the renderer's name
        files = glob.glob(os.path.join(THEME, '**', '*.png'), recursive=True)
        self.assertGreaterEqual(len(files), 9)
        for p in files:
            data = read(p, 'rb')
            self.assertTrue(data.startswith(PNG_SIG), p)
            types = [t for t, _ in png_chunks(data)]
            self.assertIn(b'IEND', types, p)
            for t in STRIP_TYPES:
                self.assertNotIn(t, types, '%s: %s' % (os.path.relpath(p, THEME), t.decode()))

    def test_strip_png_removes_only_the_metadata(self):
        sys.path.insert(0, THEME)
        try:
            import strip_png
        finally:
            sys.path.remove(THEME)
        ihdr = png_chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 0, 0, 0, 0))
        idat = png_chunk(b'IDAT', zlib.compress(b'\x00\x80'))
        keep = png_chunk(b'gAMA', struct.pack('>I', 45455))
        meta = (png_chunk(b'tEXt', b'Software\0x') + png_chunk(b'tIME', b'\x07\xea\x0b\x1b\x0c\x00\x00') +
                png_chunk(b'zTXt', b'k\0\0' + zlib.compress(b'v')) + png_chunk(b'iTXt', b'k\0\0\0\0\0v') +
                png_chunk(b'eXIf', b'MM\0*'))
        iend = png_chunk(b'IEND', b'')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'x.png')
            with open(p, 'wb') as f:
                f.write(PNG_SIG + ihdr + meta + keep + idat + iend)
            self.assertTrue(strip_png.strip_file(p))
            self.assertEqual(read(p, 'rb'), PNG_SIG + ihdr + keep + idat + iend)
            self.assertFalse(strip_png.strip_file(p))          # already clean: not rewritten
            self.assertEqual(os.listdir(d), ['x.png'])          # no temporary file left behind
            other = os.path.join(d, 'y.png')
            with open(other, 'wb') as f:
                f.write(b'not a png, tEXt')
            r = subprocess.run([sys.executable, os.path.join(THEME, 'strip_png.py'), other], capture_output=True,
                               text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('not a PNG', r.stdout)
            self.assertEqual(read(other, 'rb'), b'not a png, tEXt')
            cut = os.path.join(d, 'z.png')
            with open(cut, 'wb') as f:
                f.write(PNG_SIG + ihdr + meta)                  # no IEND: left alone
            self.assertFalse(strip_png.strip_file(cut))
            self.assertEqual(read(cut, 'rb'), PNG_SIG + ihdr + meta)

    def test_generators_say_what_they_need_without_the_font(self):
        env = dict(os.environ)
        env.pop('ARCO_TITLE_FONT', None)
        for gen in ('gen_logo.py', 'gen_fav_burst.py'):
            before = read(os.path.join(THEME, 'unbound-wordmark.svg'))
            r = subprocess.run([sys.executable, os.path.join(THEME, gen)], env=env, cwd=THEME, capture_output=True,
                               text=True)
            self.assertNotEqual(r.returncode, 0, gen)
            self.assertIn('Barlow-BlackItalic.ttf', r.stderr, gen)
            self.assertEqual(before, read(os.path.join(THEME, 'unbound-wordmark.svg')), gen)


if __name__ == '__main__':
    unittest.main()
