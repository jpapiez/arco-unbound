"""KAOS is not supported and must not be installed (2026-12-25): every document an owner reads says so, and the
installer says it before it writes. KAOS and Arco Unbound change the same parts of the printer.

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

py -3 -m pytest tests/test_kaos_notice.py"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = ('README.md', 'docs/MANUAL.md', 'docs/QUICKSTART.md', 'docs/FEATURES.md', 'docs/MACROS.md', 'docs/FAQ.md', 'docs/DISPLAY-API.md',
        'docs/TROUBLESHOOTING.md', 'docs/MCU-FLASH.md', 'docs/INSTALL-FLOW.md', 'selfflash/README.md',
        'selfflash/install-unbound.sh')


def read(name):
    with open(os.path.join(ROOT, *name.split('/')), encoding='utf-8') as f:
        return re.sub(r'[\s>*]+', ' ', f.read())


class KaosNotice(unittest.TestCase):
    def test_every_document_says_it(self):
        for name in DOCS:
            with self.subTest(name):
                t = read(name)
                self.assertRegex(t, r'(?i)KAOS.{0,120}no longer supported')
                self.assertRegex(t, r'(?i)incompatible with the new scripts and the new software')

    def test_manual_pictures_exist(self):
        with open(os.path.join(ROOT, 'docs', 'MANUAL.md'), encoding='utf-8') as f:
            t = f.read()
        pictures = re.findall(r'<img src="([^"]+)" alt="([^"]*)"', t)
        self.assertGreater(len(pictures), 25)
        for src, alt in pictures:
            self.assertTrue(alt, src)
            self.assertTrue(os.path.isfile(os.path.join(ROOT, 'docs', src)), src)
        anchors = set(re.findall(r'<a id="([^"]+)"', t))
        self.assertEqual(set(re.findall(r'\]\(#([^)]+)\)', t)) - anchors, set())


if __name__ == '__main__':
    unittest.main()
