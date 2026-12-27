# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The designs Unbound and Graphite in free colours (display 0.7.5 and newer).

Their pages are no pictures any more: the panel paints them itself, in the colours of its variables (n_... Unbound,
g_... Graphite, lookfile.py). A key is a round shape painted by the page, with a component inside it that holds only
the label. The rest of the host goes on as before; Painter turns each command into what these pages need on its way to
the UART: the page's name, a colour mark -> the variable, a picture number -> the symbol painted in its place, a key
chosen or not -> the key painted again. A key is never drawn as a square, not for a moment: its component is smaller
than the round shape, and the shape is painted before it.

The painting code of a page stands in one of its hotspots (`hot`); the variable c_fk says what to paint: k = key k at
rest, 100 + k chosen, 200 + k / 300 + k what stands on it (symbols), once its component was drawn.
"""
import re

from . import own_hmi

PAINTED = own_hmi.PAINTED
PICS = own_hmi.PICTURES
PAGES = PAINTED['pages']
MARKS = {v: k for k, v in PICS['colours'][2].items()}        # numbers no panel colour has -> name of the colour
ROLE = {'bg': 'bg', 'bar': 'bb', 'card': 'cc', 'card_line': 'cl', 'tile': 'dd', 'deep': 'dd', 'accent': 'aa',
        'accent_hi': 'ah', 'text': 'tx', 'muted': 'mu', 'icon': 'ic', 'dim': 'di', 'ok': 'ok', 'on': 'on'}
FIXED = ('danger', 'danger_hi', 'ok')                        # red and green mean something: the same in every look
SYMBOL = {v: k for k, v in PICS['icons'].items()}
SYMBOL.update({v: k for k, v in PICS['eye'].items()})
SYMBOL.update({PICS['maint_base'] + 8: 'check_off', PICS['maint_base'] + 9: 'check_on'})
ROUND_FONT = 28                                              # its characters are the corners of the round shapes
CORNER = 16                                                  # px, the cell of one corner

RE_SET = re.compile(r'(?:(\w+)\.)?(\w+)\.(\w+)=(.*)$', re.S)
RE_VIS = re.compile(r'vis (\w+),([01])$')
RE_REF = re.compile(r'ref (\w+)$')
RE_DRAW = re.compile(r'(fill|line|cirs|xstr) ')
RE_MARK = re.compile(r'(?<=,)(1000\d\d)(?=,|$)')
RE_NAME = re.compile(r'(?<![\w.])(%s)(?=\.\w)' % '|'.join(PAGES))
RE_TEXT = re.compile(r'("(?:[^"\\]|\\.)*")')
RE_PLACE = re.compile(r'(fill|xstr|cirs|pic|xpic) (\d+),(\d+)')


# The keys at the left edge: a finger that comes in from the frame counts too. (x, y, width, height), without gaps
RAIL = {'b_back': (0, 48, 64, 107), 'b_home': (0, 155, 64, 107), 'b_estop': (0, 262, 64, 107), 'b_light': (0, 369, 64, 111)}


def inside(box, x, y):
    return box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


def outside_texts(cmd, change):
    return ''.join(p if i % 2 else change(p) for i, p in enumerate(RE_TEXT.split(cmd)))


def moved(cmds, dx, dy):
    """drawing commands at another place"""
    return [RE_PLACE.sub(lambda m: '%s %d,%d' % (m.group(1), int(m.group(2)) + dx, int(m.group(3)) + dy), c, count=1)
            for c in cmds]


def pose_of(number):
    """picture number of the bookworm -> its name in the font"""
    for name, base, count in (('work', PICS['worker_base'], 1), ('think', PICS['think_base'], 1),
                              ('idea', PICS['idea_base'], 1), ('level', PICS['level_base'], 5)):
        if base <= number < base + count:
            return name + (str(number - base) if count > 1 else '')
    return None


def worm(pose, ground):
    """its place cleared, then one character per colour on top of each other; no pose: only cleared"""
    w = own_hmi.FLEXIT['worm']
    x, y, width, h = w['box']
    out = ['fill %d,%d,%d,%d,%s' % (x, y, width, h, ground)]
    if pose:
        out += ['xstr %d,%d,%d,%d,%d,%d,0,0,0,3,"%s"' % (x, y, width, h, w['font'], colour, chr(cp))
                for cp, colour in w['poses'][pose]]
    return out


def photo(on, ground):
    """the photo of the button page shown or not: a hidden picture leaves a black field on a page that is no picture
    itself, and the title moves to its place. So all above the keys gets the ground, the texts come after it."""
    return ['vis p_photo,%d' % on, 'fill 36,36,732,322,%s' % ground]


class Painter(object):
    """command for the picture pages -> the commands for the painted pages of one design"""

    def __init__(self, name):
        self.design = PAINTED['designs'][name]
        self.pre, self.var = self.design['prefix'], self.design['var']
        self.number = {own_hmi.PAGES[p]: self.design['first_page'] + i if self.pre else own_hmi.PAGES[p]
                       for i, p in enumerate(PAGES)}
        self.pose = None                      # bookworm of the confirm page: chosen, and shown?
        self.worm_on = False
        self.enter()

    def enter(self):
        """a fresh page: nothing on it differs from what its own code painted"""
        self.keys = {}                        # {key: chosen?}
        self.gone = {}                        # {component: hidden?}
        self.symbol = {}                      # {place: symbol}

    def __call__(self, cmd, page):
        if cmd.startswith('page '):
            name = cmd[5:].strip()
            self.worm_on = False
            self.enter()
            return ['page ' + self.pre + name if name in PAGES else cmd]
        here = self.design['pages'].get(page)
        if here:
            m = RE_VIS.match(cmd)
            if m:
                return self.vis(here, m.group(1), m.group(2) == '1', page)
            m = RE_REF.match(cmd)
            if m and m.group(1) in here['spots']:
                return self.spot(here, m.group(1))
            if RE_DRAW.match(cmd):
                return [outside_texts(cmd, lambda p: RE_MARK.sub(self.mark, p))]
        m = RE_SET.match(cmd)
        if m:
            out = self.attribute(m, m.group(1) or page, page)
            if out is not None:
                return out
        return [self.names(cmd)]

    def names(self, cmd):
        """page names in front of a component, outside of texts"""
        return outside_texts(cmd, lambda p: RE_NAME.sub(self.pre + r'\1', p)) if self.pre else cmd

    def colour(self, name):
        """the panel's variable for a colour name of the host; red stays a number"""
        if name in FIXED:
            return str(PICS['colours'][1 if self.var == 'g_' else 0][name])
        return self.var + ROLE[name]

    def mark(self, m):
        name = MARKS.get(int(m.group(1)))
        return m.group(1) if name is None else self.colour(name)

    # ------------------------------------------------------------------ keys
    def paint(self, here, key, what):
        return ['c_fk=%d' % (what + here['keys'][key][0]), 'click %s,1' % here['hot']]

    def on_top(self, here, key):
        """what stands on a key besides its label, again: a new label painted over it"""
        k = here['keys'][key]
        return ['doevents'] + self.paint(here, key, 300 if self.keys.get(key) is True else 200) if k[2] else []

    def key(self, here, name, chosen):
        """a key at rest or chosen for good (as if under a finger)"""
        k = here['keys'][name]
        self.keys[name] = chosen
        out = ['%s.bco=%s' % (name, k[5 if chosen else 3]), '%s.pco=%s' % (name, k[6 if chosen else 4])]
        if self.gone.get(name, k[17]):
            return out
        return out + (self.paint(here, name, 100 if chosen else 0) if k[1] else []) + ['ref ' + name] + self.on_top(here, name)

    def vis(self, here, name, on, page):
        if name == 'p_worm' and page == 'confirm':
            self.worm_on = on
            return worm(self.pose if on else None, self.colour('bar')) if self.pose or not on else []
        if name == 'p_photo':
            return photo(on, self.colour('card'))
        if name in here['spots']:
            if self.gone.get(name, here['spots'][name][5]) == (not on):
                return []
            self.gone[name] = not on
            # a check box the page hides is hidden for the finger too: painted alone it did not take a tap (2026-12-27)
            touch = ['vis %s,%d' % (name, on)] if 'check_off' in here['spots'][name][6:7] else []
            return touch + self.spot(here, name)
        k = here['keys'].get(name)
        if k:
            before = self.gone.get(name, k[17])
            self.gone[name] = not on
            if before == (not on):
                return []
            if not on:
                return ['vis %s,0' % name] + (['fill %d,%d,%d,%d,%s' % (tuple(k[11:15]) + (k[15],))] if k[1] else [])
            chosen = self.keys.get(name)
            return ((self.paint(here, name, 100 if chosen is True else 0) if k[1] else []) + ['vis %s,1' % name]
                    + self.on_top(here, name))
        t = here['texts'].get(name)
        if t:
            before, self.gone[name] = self.gone.get(name, t[5]), not on
            if before == (not on):
                return []                                    # its box may lie over something that shows
        if t and not on:
            return ['vis %s,0' % name, 'fill %d,%d,%d,%d,%s' % (tuple(t[1:5]) + (t[0],))]
        return ['vis %s,%d' % (name, on)]

    def near(self, page, x, y):
        """the key whose painted shape was touched beside its component. The component is up to 7 px smaller on every
        side, so that its square corners never show, and the panel only answers inside it (2026-12-27)"""
        here = self.design['pages'].get(page)
        if not here or page == 'kbd':                        # the keyboard answers for itself
            return None
        keys = {n: k for n, k in here['keys'].items() if k[1] and not self.gone.get(n, k[17])}
        if any(inside(k[7:11], x, y) for k in keys.values()):
            return None                                      # the panel does it
        for name, k in keys.items():
            if inside(RAIL[name] if name in RAIL and k[11] < 64 else k[11:15], x, y):
                return name
        return None

    # ------------------------------------------------------------------ small pictures
    def spot(self, here, name):
        """the symbol that belongs there now, or its ground"""
        x, y, w, h, ground = here['spots'][name][:5]
        what = self.symbol.get(name) or (list(here['spots'][name]) + [None])[6]
        # over a text the panel paints that text late, on top of the symbol: let it finish first
        late = ['doevents'] if any(x < t[1] + t[3] and t[1] < x + w and y < t[2] + t[4] and t[2] < y + h
                                   for t in here['texts'].values()) else []
        if self.gone.get(name, here['spots'][name][5]) or not what:
            return late + ['fill %d,%d,%d,%d,%s' % (x, y, w, h, ground)]
        return late + moved([c.replace('%G', ground) for c in self.design['spots'][what]], x, y)

    # ------------------------------------------------------------------ attributes
    def attribute(self, m, page, now):
        """the commands for `[page.]component.attribute=value`, None: only the names change"""
        name, attr, value = m.group(2, 3, 4)
        there = self.design['pages'].get(page)
        if not there:
            return None
        pre = '%s%s.%s.' % (self.pre, page, name) if m.group(1) else name + '.'
        if (page, name, attr) == ('kbd', 'va_pg', 'val'):
            return ['%sval=%d' % (pre, self.number.get(int(value), int(value)))] if value.isdigit() else None
        if attr == 'pic' and value.isdigit():
            if (page, name) == ('confirm', 'p_worm'):
                self.pose = pose_of(int(value))
                return worm(self.pose, self.colour('bar')) if self.worm_on and page == now else []
            if name not in there['spots']:
                return None                                  # a photo stays a picture
            if page != now:
                return []
            self.symbol[name] = SYMBOL.get(int(value))
            return [] if self.gone.get(name, there['spots'][name][5]) else self.spot(there, name)
        k = there['keys'].get(name)
        if not k:
            if attr in ('pco', 'bco') and value.isdigit() and int(value) in MARKS:
                return [pre + '%s=%s' % (attr, self.colour(MARKS[int(value)]))]
            return None
        if attr == 'picc':                                   # the pressed picture or the lit bulb: chosen
            chosen = 'picc2' in value or value.isdigit()
            if page != now:
                return [pre + 'bco=' + k[5 if chosen else 3], pre + 'pco=' + k[6 if chosen else 4]]
            return self.key(there, name, chosen) if self.keys.get(name) != chosen else []
        if attr == 'pco' and value.isdigit():
            colour = MARKS.get(int(value))
            if colour == 'text':                             # at rest its own colour: a key can have one
                return [pre + 'pco=' + k[6 if self.keys.get(name) else 4]]
            if colour:
                return [pre + 'pco=' + self.colour(colour)]
            return None
        if attr == 'txt' and page == now and not self.gone.get(name, k[17]):
            return [self.names(m.group(0))] + self.on_top(there, name)
        return None

    # ------------------------------------------------------------------ for what the host draws itself
    def round_box(self, x, y, w, h, colour, radius=None):
        """a filled shape with the round corners of this design, on the ground that is there"""
        radii = dict(self.design['round'])
        chars = radii[radius if radius in radii else max(r for r in radii if 2 * r <= min(w, h))]
        out = ['fill %d,%d,%d,%d,%s' % (x + CORNER, y, w - 2 * CORNER, h, colour)]
        if h > 2 * CORNER:
            out += ['fill %d,%d,%d,%d,%s' % (u, y + CORNER, CORNER, h - 2 * CORNER, colour) for u in (x, x + w - CORNER)]
        return out + ['xstr %d,%d,%d,%d,%d,%s,0,0,0,3,"%s"' % (
            x + (w - CORNER) * (i & 1), y + (h - CORNER) * (i >> 1), CORNER, CORNER, ROUND_FONT, colour, c)
            for i, c in enumerate(chars)]


OLD_PAGES = ('home', 'printing', 'job', 'temps', 'ams', 'move')
RE_OLD = re.compile(r'(?<![\w.])(%s)(?=\.\w|$)' % '|'.join(OLD_PAGES))


class OldPages(object):
    """display 0.7.2 to 0.7.4: only the names of its six pages change. What moves on them is not drawn; the host asks
    for the display update that belongs to it anyway"""

    def __call__(self, cmd):
        return [outside_texts(cmd, lambda p: RE_OLD.sub(r'u_\1', p))]


def sizes(own, name):
    """own_hmi.SIZES with the room the labels have on the painted keys"""
    out = {page: dict(objs) for page, objs in own.items()}
    for page, p in PAINTED['designs'][name]['pages'].items():
        there = out.setdefault(page, {})
        there.update({n: (k[9], k[10]) for n, k in p['keys'].items()})
        there.update({n: (t[3], t[4]) for n, t in p['texts'].items()})
    return out
