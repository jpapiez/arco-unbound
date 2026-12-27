"""docs/FEATURES.md: every picture and every link target exists, and no picture lies around unused.

Copyright (C) 2026  Arco Unbound contributors -- AGPL-3.0.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, 'docs')


class FeatureGuide(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(DOCS, 'FEATURES.md'), encoding='utf-8') as f:
            self.text = f.read()

    def test_pictures(self):
        used = re.findall(r'<img src="\.\./assets/((?:features|themes)/[^"]+)" alt="[^"]+"', self.text)
        self.assertEqual(self.text.count('<img ') - 1, len(used))          # each one with a text for screen readers; 1 = the logo on top
        for src in used:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, 'assets', src)), src)
        used = [s[9:] for s in used if s.startswith('features/')]
        self.assertEqual(sorted(used), sorted(os.listdir(os.path.join(ROOT, 'assets', 'features'))))

    def test_links(self):
        for link in re.findall(r'\]\(([^)\s]+)\)', self.text):
            if link.startswith('https://'):
                continue
            path, _, anchor = link.partition('#')
            if path:
                self.assertTrue(os.path.exists(os.path.join(DOCS, path)), link)
            else:
                self.assertIn('<a id="%s"></a>' % anchor, self.text)


if __name__ == '__main__':
    unittest.main()
