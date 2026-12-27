"""Every line the installer draws on the display fits its width (800 px) in the wider of the two fonts a panel may have:
font 0 of the display firmware of this kit. What does not fit is cut off without a sign (seen 2026-12-26)."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arcoscreen import textfit            # noqa: E402

LIMIT = 790


def lines():
    """the texts of tft_phase, of the time estimate and of xstr, with the longest values put in"""
    with open(os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash'), encoding='utf-8') as f:
        src = re.sub(r'\\\n\s*', ' ', f.read())
    found = []
    for line in src.split('\n'):
        if line.lstrip().startswith('#') or not re.search(r'\btft_phase "|^\s*ETA=|\bxstr ', line):
            continue
        for text in re.findall(r'"((?:[^"\\]|\\.)*)"', line):
            text = re.sub(r'\$\(\(.*?\)\)', '128', text.split('1,1,1,\\"')[-1].replace('\\"', '')).replace('${pct}', '100')
            if not re.match(r'\$\w+$', text):
                found.append(text)
    return found


class InstallerLinesTest(unittest.TestCase):
    def test_every_line_fits(self):
        got = lines()
        self.assertGreater(len(got), 60)
        self.assertTrue(any('It restarts by itself' in t for t in got))
        for text in got:
            self.assertNotIn('$', text)
            self.assertTrue(textfit.holds(0, text), text)
            self.assertLessEqual(textfit.width(0, text), LIMIT, text)

    def test_the_notice_before_the_display_update_fits(self):
        from arcoscreen.ownfirmware import FW_NOTICE
        for text, _y, _small in FW_NOTICE:
            self.assertLessEqual(textfit.width(0, text), 750, text)       # its boxes are 760 px wide


if __name__ == '__main__':
    unittest.main()
