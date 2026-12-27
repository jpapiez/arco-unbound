# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Host-side line breaking and font choice for texts on our own panel.

The panel breaks a text that does not fit its component after whatever character reaches the edge: German came out
as "u / nd" and "Speich / ern", a file name as "1h42 / m" (2026-11-12). It breaks only when a line is wider
than the component (simulator-checked: 492 px of cjk24 fit the 492 px t_body, 493 do not), so a text that arrives
already broken into lines that fit is shown exactly as sent. `Fitter.prepare` does that on the way out of
Panel.set:

* only texts in components that hold two lines or more; a one-line field keeps its text (a line break there would
  push the first line up)
* breaks at spaces; inside a word after '-', '_', '/', '.' (file names, "Z-Offset"); Chinese between any two
  characters; a word longer than the line is cut, with a hyphen when it is made of letters
* own line breaks (\\r) are kept

AUTO components get the first of their fonts that holds every character of the text: the host-written labels and
titles in Barlow SemiBold like the labels drawn into the pictures, Chinese (or anything else) in cjk24, which holds
almost everything. A font that lacks a character shows nothing for it (the "·" on the System page).
A choice may be a pair (font, lead): a label under an icon sits below blank lines (" \\r \\r label"), and in a
font with another line height those lines end elsewhere, so with that font the blank lines in front of the text
become `lead` (2026-11-26: the Chinese Print label on Home). A choice None is the component's own font from the
page: it is set again only after another choice replaced it, so a text it holds goes out as before, without a font
command.
"""
import bisect
import collections
import re

from . import fontmetrics

DEFAULT_FONT = 4                     # cjk24, the font of host texts unless the page code says otherwise
BREAK_AFTER = '-_/.'
LEAD = re.compile(r'(?: *\r)+')   # blank lines in front of a label


def holds(font, text):
    ranges = fontmetrics.CHARS.get(font)
    if ranges is None:
        return False
    starts = [r[0] for r in ranges]
    for ch in text:
        if ch in '\r\n':
            continue
        cp = ord(ch)
        i = bisect.bisect_right(starts, cp) - 1
        if i < 0 or cp > ranges[i][1]:
            return False
    return True


def char_width(font, ch):
    common, other = fontmetrics.WIDTHS.get(font, fontmetrics.WIDTHS[DEFAULT_FONT])
    return other.get(ord(ch), common)


def width(font, text):
    return sum(char_width(font, c) for c in text)


def wide(ch):
    return ord(ch) >= 0x2E80


def wrap_line(text, limit, font):
    """one paragraph -> lines no wider than `limit` px. The width of the line is carried along (lw) instead of summed
    again for every character, which made a long line quadratic (2026-11-27: the console page re-wrapped eight lines
    of 52 characters for every new line). The sums run in the order width() adds, so every comparison is the same."""
    lines, line, cut, lw = [], '', None, 0   # cut: index in `line` after which a break may go; lw: width of `line`
    for ch in text:
        cw = char_width(font, ch)
        if lw + cw <= limit:
            if ch == ' ':
                cut = len(line) + 1
            elif ch in BREAK_AFTER or wide(ch):
                cut = len(line) + 1
            elif line and wide(line[-1]):
                cut = len(line)
            line += ch
            lw += cw
            continue
        if ch == ' ':                        # the space itself overflows: break here, drop it
            lines.append(line.rstrip())
            line, cut, lw = '', None, 0
            continue
        if cut:
            lines.append(line[:cut].rstrip())
            line = line[cut:].lstrip(' ') + ch
        else:                                # one word wider than the line: cut it
            head = line
            if head and head[-1].isalpha() and ch.isalpha():
                while head and width(font, head + '-') > limit:
                    head = head[:-1]
                rest = line[len(head):]
                lines.append(head + '-')
                line = rest + ch
            else:
                lines.append(head)
                line = ch
        cut = None
        for i, c in enumerate(line):         # break chances left in the carried-over part
            if c == ' ' or c in BREAK_AFTER or wide(c):
                cut = i + 1
        lw = width(font, line)               # the carried-over part only
        while lw > limit and len(line) > 1:  # still too wide (a carried part): cut again
            lines.append(line[:-1])
            line = line[-1]
            lw = width(font, line)
    lines.append(line.rstrip())
    return lines


def wrap(text, limit, font=DEFAULT_FONT):
    return '\r'.join(l for para in text.replace('\n', '\r').split('\r') for l in wrap_line(para, limit, font))


ELLIPSIS = '…'


def clip(text, limit, font=DEFAULT_FONT, max_lines=1):
    """the text wrapped into at most `max_lines` lines of `limit` px; when more would be needed, the last line ends
    with an ellipsis -- for a place of fixed size that a long message (the AMS driver's own) would overflow"""
    lines = wrap(text, limit, font).split('\r')
    if len(lines) <= max_lines:
        return '\r'.join(lines)
    last = lines[max_lines - 1].rstrip()
    while last and width(font, last + ELLIPSIS) > limit:
        last = last[:-1].rstrip()
    return '\r'.join(lines[:max_lines - 1] + [last + ELLIPSIS])


class Fitter(object):
    """sizes {page: {obj: (w, h)}}, fonts {page: {obj: font}} (own_hmi.SIZES / FONTS), auto {(page, obj): fonts}"""

    def __init__(self, sizes, fonts, auto=None, kinds=None):
        self.sizes, self.fonts, self.auto, self.kinds = sizes, fonts, auto or {}, kinds or {}
        self._cache = collections.OrderedDict()     # (page, obj, text, desired font) -> prepare()'s answer

    def pick(self, page, obj, text):
        """AUTO choice for the text: (font, lead or None, own), None for a component without choices"""
        builtin = self.fonts.get(page, {}).get(obj, DEFAULT_FONT)
        choices = [c if isinstance(c, tuple) else (c, None) for c in self.auto.get((page, obj)) or ()]
        choices = [(builtin if f is None else f, lead, f is None) for f, lead in choices]
        for choice in choices:
            if holds(choice[0], text):
                return choice
        return choices[-1] if choices else None

    def font_for(self, page, obj, text, desired_font=None):
        """(font to use, font to set or None)"""
        choice = self.pick(page, obj, text)
        if choice:
            font, _, own = choice
            if own and desired_font in (None, font):     # the panel shows its own font: nothing to send
                return font, None
            return font, font
        if desired_font is not None:
            return desired_font, None
        return self.fonts.get(page, {}).get(obj, DEFAULT_FONT), None

    def prepare(self, page, obj, text, desired_font=None):
        """-> (text with line breaks, font to set or None). Kept for the last CACHE_SIZE texts: Panel.set fits every
        text before its duplicate check, so an unchanged text was wrapped again on every update (2026-11-27)"""
        key = (page, obj, text, desired_font)
        cache = self._cache
        hit = cache.get(key)
        if hit is not None:
            cache.move_to_end(key)
            return hit
        hit = cache[key] = self.fit(page, obj, text, desired_font)
        if len(cache) > self.CACHE_SIZE:
            cache.popitem(last=False)
        return hit

    CACHE_SIZE = 256

    def fit(self, page, obj, text, desired_font=None):
        """prepare() without the cache"""
        font, setfont = self.font_for(page, obj, text, desired_font)
        lead = (self.pick(page, obj, text) or (None, None, None))[1]
        m = LEAD.match(text)
        if lead is not None and m:
            text = lead + text[m.end():]
        size = self.sizes.get(page, {}).get(obj)
        if size and self.kinds.get(page, {}).get(obj) == 'text':
            w, h = size
            if h >= 2 * fontmetrics.HEIGHTS.get(font, 25) and width(font, text.replace('\r', '')) > w - 2:
                text = wrap(text, w - 2, font)
        return text, setfont
