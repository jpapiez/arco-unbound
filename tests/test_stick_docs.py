"""The quick start ships on the USB stick, next to a few other documents only: a relative link to any other file of
the kit is dead there, and the stick zip is refused (it happened twice: FAQ.md, TROUBLESHOOTING.md).

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

py -3 -m pytest tests/test_stick_docs.py"""
import os
import re
import unittest

DOCS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'docs')
# on the stick, or rewritten to the web address when the stick is built
ON_THE_STICK = {'INSTALL-FLOW.md', 'QUICKSTART.md', 'MCU-FLASH.md', 'MANUAL.md', '../README.md', '../selfflash/README.md'}


class StickDocs(unittest.TestCase):
    def test_links_lead_to_files_on_the_stick(self):
        for name in ('QUICKSTART.md', 'INSTALL-FLOW.md'):
            with open(os.path.join(DOCS, name), encoding='utf-8') as f:
                links = re.findall(r'\]\(([^)#\s]+)', f.read())
            local = {link for link in links if not re.match(r'[a-z]+:', link)}
            self.assertEqual(local - ON_THE_STICK, set(), name)


if __name__ == '__main__':
    unittest.main()
