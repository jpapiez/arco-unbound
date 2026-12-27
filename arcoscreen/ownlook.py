# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The designs of the display and their colour files (lookfile.py); how the design "Flexit" is fed (display 0.7.0 and
newer). Unbound and Graphite, in free colours since display 0.7.5: ownpaint.py. On an older display they are pictures.

Flexit has pages of its own on the panel (c_home, c_settings, ... from page number
FLEXIT['first_page'] on) whose components are plain colours and symbols from a font. The rest of the host keeps writing
to `home`, `settings`, ... as before; Translator turns each command into what Flexit's pages need on its way to the
UART: page names, symbols instead of picture numbers, colour roles (the panel's variables c_...) instead of colour
numbers, the font of a key label by the size chosen in the file.
"""
import logging
import os
import re

from . import fontmetrics, lookfile, own_hmi, ownpaint, textfit

log = logging.getLogger('arcoscreen.ownlook')

FLEXIT = own_hmi.FLEXIT
PICS = own_hmi.PICTURES
THEME = PICS['themes'].index('flexit')
PAGES = FLEXIT['pages']
LOOK_DIR = os.path.expanduser('~/printer_data/config')      # the colour files: arcoscreen_<design>.cfg
LOOK_TRIGGER = 'arcoscreen-theme '       # RESPOND PREFIX of the UNBOUND_THEME_PAINTER macro
DESIGNS = ('unbound', 'graphite', 'flexit')                 # in the order of PICS['themes']
FREE = (0, 7, 5)                         # the display's version since which Unbound and Graphite have free colours
SYMBOL = {n: k for k, n in enumerate(FLEXIT['symbols'])}
STATUS_SYMBOL = {v: k for k, v in PICS['icons'].items()}
MARKS = {v: k for k, v in PICS['colours'][THEME].items()}     # numbers no panel colour has -> name of the colour
REAL = PICS['colours'][0]
CHOSEN = ('c_ha', 'c_sh')
DARK_PAGES = ('home', 'printing', 'view', 'console', 'job', 'kbd')
DARK_GROUNDS = ('c_zl', 'c_fe')
HOME_RIGHT = 356                         # up to display 0.7.7 the home page is light from here on
# fonts for the labels the host writes: [Latin], [Chinese], tried in this order until the text fits its key
LABEL_FONTS = {'small': ((16, 4), (17, 4)), 'normal': ((8, 16, 4), (11, 17, 4)),
               'large': ((21, 14, 8, 16, 4), (23, 12, 11, 17, 4))}
BIG_FONTS = {'small': ((8, 16, 4), (11, 17, 4)), 'normal': ((14, 8, 16, 4), (12, 11, 17, 4)),
             'large': ((15, 14, 8, 16, 4), (13, 12, 11, 17, 4))}
SYMBOL_FONTS = {'small': ((20,), (22,)), 'normal': ((18, 20), (19, 22)), 'large': ((21, 18, 20), (23, 19, 22))}
BIG_LABELS = (12, 13, 14, 15)            # a key whose own label stands in one of these gets BIG_FONTS
SYMBOL_W = 50                            # px, a symbol of two rows
BARS = (('noz', 'extruder', 350.0, 52), ('bed', 'heater_bed', 140.0, 152), ('cham', None, 100.0, 252))
BAR_X, BAR_W = 72, 276

RE_SET = re.compile(r'(?:(\w+)\.)?(\w+)\.(\w+)=(.*)$', re.S)
RE_DRAW = re.compile(r'(fill|line|cirs|xstr) (\d+)')
RE_NAME = re.compile(r'\b(%s)(?=\.\w+\.\w)' % '|'.join(PAGES))
RE_MARK = re.compile(r'(?<=,)(1000\d\d)(?=,|$)')
PAGE_NUMBER = {own_hmi.PAGES[p]: FLEXIT['first_page'] + i for i, p in enumerate(PAGES)}


def symbol(name):
    """the symbol in two rows of text (54 px high)"""
    k = 0xE000 + 2 * SYMBOL[name]
    return chr(k) + '\r' + chr(k + 1)


def small_symbol(name):
    return chr(0xE200 + SYMBOL[name])


def quote(text):
    return '"%s"' % text.replace('\\', '\\\\').replace('"', '\\"').replace('\r', '\\r')


def unquote(lit):
    """the text of a quoted literal, None for anything else"""
    if len(lit) < 2 or lit[0] != '"' or lit[-1] != '"':
        return None
    return re.sub(r'\\(.)', lambda m: '\r' if m.group(1) == 'r' else m.group(1), lit[1:-1], flags=re.S)


def label(text, icon, w, h, own_font, size):
    """(text, font) for a key the host labels: the largest font of the chosen size that holds the text and fits, with
    the key's symbol above it or beside it; a text too long for every font is cut with an ellipsis. Font None: it stays
    as the panel set it"""
    text = textfit.LEAD.sub('', text, count=1) if textfit.LEAD.match(text) else text
    chinese = any(textfit.wide(c) for c in text)
    room = w - 6

    def fits(font, t):
        lines = t.split('\r')
        return (len(lines) * fontmetrics.HEIGHTS[font] <= h
                and all(textfit.width(font, line) <= room for line in lines))
    if icon and h >= 54 and w >= 50:
        up, low = symbol(icon).split('\r')
        for font in SYMBOL_FONTS[size][chinese]:
            if not textfit.holds(font, text):
                continue
            if h >= 150:                                 # the tall keys of the home page: all on the left
                if fits(font, '  ' + text):
                    # None: the panel has set one font for all of these keys, the largest that fits them all
                    first = font == SYMBOL_FONTS[size][False][0]
                    return '  %s\r  %s\r \r \r \r   %s' % (up, low, text), None if first else font
                continue
            if h >= 100 or not text:
                if text and not fits(font, up + '\r' + low + '\r' + text):
                    continue
                # the panel centres the block by its widest line and starts every line at its left: spaces do the rest
                tw = textfit.width(font, text)
                pad = ' ' * int(round(abs(tw - SYMBOL_W) / 2.0 / textfit.char_width(font, ' ')))
                if tw > SYMBOL_W:
                    return '%s%s\r%s%s\r%s' % (pad, up, pad, low, text), font
                return ('%s\r%s\r%s%s' % (up, low, pad, text) if text else up + '\r' + low), font
            row = '%s %s' % (small_symbol(icon), text)
            if fits(font, row):
                return row, font
    fonts = (BIG_FONTS if own_font in BIG_LABELS else LABEL_FONTS)[size][chinese]
    for font in fonts:
        if textfit.holds(font, text) and fits(font, text):
            return text, font
    font = next((f for f in reversed(fonts) if textfit.holds(f, text)), textfit.DEFAULT_FONT)
    return textfit.clip(text, room, font, max(1, text.count('\r') + 1)), font


class Translator(object):
    """command for the picture pages -> the commands for Flexit's pages"""

    def __init__(self):
        self.size = 'normal'                  # of the key labels
        self.pose = None                      # bookworm of the confirm page: chosen, and shown?
        self.worm_on = False
        self.big = False                      # the start page of display 0.7.8: dark all over

    @staticmethod
    def near(page, x, y):
        """a touch at the left edge beside the four keys there: the key it is meant for"""
        objects = FLEXIT['objects'].get(page, {})
        for name, box in ownpaint.RAIL.items():
            if name in objects and objects[name][1] < 64 and ownpaint.inside(box, x, y):
                x0, y0, w, h = box[0] + 6, box[1] + 4, objects[name][1], objects[name][2]
                return None if ownpaint.inside((x0, y0, w, h), x, y) else name
        return None

    def enter(self):
        """a fresh page: no bookworm on it yet"""
        self.worm_on = False

    def __call__(self, cmd, page):
        if cmd.startswith('page '):
            name = cmd[5:].strip()
            self.enter()
            return ['page c_' + name if name in PAGES else cmd]
        if cmd.startswith('vis p_worm,') and page == 'confirm':
            self.worm_on = cmd.endswith(',1')
            return self.worm()
        if cmd.startswith('vis p_photo,') and page == 'mcuhelp':
            return ownpaint.photo(cmd.endswith(',1'), 'c_zr')
        m = RE_DRAW.match(cmd)
        if m:
            return [self.draw(cmd, m, page)] if page in PAGES else [cmd]
        m = RE_SET.match(cmd)
        if m:
            out = self.attribute(m, m.group(1) or page)
            if out is not None:
                return out
        return [self.names(cmd)]

    @staticmethod
    def names(cmd):
        """page names in front of a component, outside of texts"""
        parts = re.split(r'("(?:[^"\\]|\\.)*")', cmd)
        return ''.join(p if i % 2 else RE_NAME.sub(r'c_\1', p) for i, p in enumerate(parts))

    # ------------------------------------------------------------------ attributes
    def attribute(self, m, page):
        """the commands for `[page.]component.attribute=value`, None: only the names change"""
        obj, attr, value = m.group(2, 3, 4)
        if page not in PAGES:
            return None
        pre = ('c_%s.%s.' % (page, obj)) if m.group(1) else obj + '.'
        if (page, obj, attr) == ('kbd', 'va_pg', 'val'):
            return ['%sval=%d' % (pre, PAGE_NUMBER.get(int(value), int(value)))] if value.isdigit() else None
        if (page, obj, attr) == ('confirm', 'p_worm', 'pic'):
            self.pose = ownpaint.pose_of(int(value))
            return self.worm()
        kind, w, h, ground, ink, font, icon = FLEXIT['objects'][page].get(obj, (None, 0, 0, 'c_zr', 'c_sr', 4, None))
        if attr == 'pic':
            if kind != 'text' or not value.isdigit():
                return None                              # a photo stays a picture
            text = self.symbol_text(int(value))
            return ['%stxt=%s' % (pre, quote(text))] if text else []
        if attr == 'picc':                               # the pressed picture or the lit bulb: chosen
            return self.colours(pre, 'picc2' in value or value.isdigit(), ground, ink)
        if attr == 'pco':
            return self.ink(pre, kind, value, ground, ink)
        if kind == 'button' and page != 'kbd' and not obj.startswith('b_row') and page != 'country':
            if attr == 'font':
                return []                                # the size comes from the file
            if attr == 'txt':
                text = unquote(value)
                if text is None:
                    return None
                if obj == 'b_zv':
                    return ['%stxt=%s' % (pre, quote(text))]     # the Z offset: the large digits the page gives it
                text, font = label(text, icon, w, h, font, self.size)
                return ([] if font is None else ['%sfont=%d' % (pre, font)]) + ['%stxt=%s' % (pre, quote(text))]
        return None

    @staticmethod
    def symbol_text(number):
        name = STATUS_SYMBOL.get(number)
        if name:
            return small_symbol(name)
        box = number - PICS['maint_base']
        return symbol('chk_on' if box == 9 else 'chk_off') if box in (8, 9) else None

    @staticmethod
    def colours(pre, chosen, ground, ink):
        g, i = CHOSEN if chosen else (ground, ink)
        return ['%sbco=%s' % (pre, g), '%spco=%s' % (pre, i)]

    def ink(self, pre, kind, value, ground, ink):
        name = MARKS.get(int(value)) if value.isdigit() else None
        if name is None:
            return None
        if kind == 'button':                             # chosen keys come as a colour of the text, or as picc
            if name in ('accent_hi', 'text'):
                return self.colours(pre, name == 'accent_hi', ground, ink)
            return []
        return ['%spco=%s' % (pre, 'c_sm' if name == 'muted' and ground in DARK_GROUNDS else ink)]

    # ------------------------------------------------------------------ what the host draws
    def draw(self, cmd, m, page):
        """colour marks -> the variables that belong to the ground at that place"""
        dark = page in DARK_PAGES and not (page == 'home' and not self.big and int(m.group(2)) >= HOME_RIGHT)
        ground, ink, soft = ('c_zl', 'c_sl', 'c_sm') if dark else ('c_zr', 'c_sr', 'c_sr')
        role = {'bg': ground, 'bar': ground, 'deep': ground, 'card': 'c_fe' if dark else ground, 'tile': 'c_ka',
                'accent': 'c_ha', 'accent_hi': ink if m.group(1) == 'xstr' else 'c_ha', 'card_line': soft,
                'text': ink, 'on': 'c_sl' if page == 'home' else 'c_sh', 'muted': soft, 'icon': soft, 'dim': soft}

        def one(n):
            name = MARKS.get(int(n.group(1)))
            return n.group(1) if name is None else role.get(name) or str(REAL[name])
        parts = re.split(r'("(?:[^"\\]|\\.)*")', cmd)
        return ''.join(p if i % 2 else RE_MARK.sub(one, p) for i, p in enumerate(parts))

    # ------------------------------------------------------------------ the bookworm on the confirm page
    def worm(self):
        return ownpaint.worm(self.pose if self.worm_on else None, 'c_zl') if self.pose or not self.worm_on else []


def sizes(own):
    """own_hmi.SIZES with the boxes of Flexit's pages"""
    out = {page: dict(objs) for page, objs in own.items()}
    for page, objs in FLEXIT['objects'].items():
        out.setdefault(page, {}).update({n: tuple(o[1:3]) for n, o in objs.items()})
    return out


class LookMixin(object):
    """needs from OwnScreen: panel, settings, theme, state, chamber, spawn(), texts_reply()"""

    def init_look(self, folder=LOOK_DIR):
        self.looks = [lookfile.LookFile(os.path.join(folder, lookfile.DESIGNS[d]['file']), d) for d in DESIGNS]
        for look in self.looks:
            look.load()
        flexit = Translator()
        flexit.size = self.looks[THEME].look.size
        self.translators = [ownpaint.Painter('unbound'), ownpaint.Painter('graphite'), flexit]
        self.old_unbound = ownpaint.OldPages()
        self.panel.translator = self.to_panel
        self.panel.on_fresh = lambda: self.translate.enter()
        for i, page in enumerate(PAGES):
            self.panel.page_by_index[FLEXIT['first_page'] + i] = page
        self._bars = None
        self.init_machine()
        self.look_pages()

    @property
    def look(self):
        """the colour file of the design shown"""
        return self.looks[self.theme]

    def to_panel(self, cmd, page):
        if self.free:
            return self.translate(cmd, page)
        return self.old_unbound(cmd) if self.old_machine else [cmd]

    @property
    def old_machine(self):
        """the design Unbound on display 0.7.2 to 0.7.4: six pages of their own, as pictures"""
        return self.theme == 0 and not self.painted and self.panel_fw_at_least((0, 7, 2))

    @property
    def translate(self):
        return self.translators[self.theme]

    @property
    def flexit(self):
        return self.theme == THEME

    @property
    def painted(self):
        """Unbound or Graphite on a display that paints them in free colours"""
        return not self.flexit and self.panel_fw_at_least(FREE)

    @property
    def free(self):
        return self.flexit or self.painted

    @property
    def picset(self):
        """the set of pictures the numbers are for: symbols are looked up from the first one's"""
        return 0 if self.free else self.theme

    def pal(self):
        """the colours of the design by name: marks the translator replaces, or numbers for a display of pictures"""
        return PICS['colours'][THEME if self.free else self.theme]

    def real(self, name):
        """the number behind a colour: a name of pal() or a variable of the panel (to mix with, not to draw)"""
        if not self.free:
            return self.pal()[name]
        values = self.look.look.values()
        if name in values:
            return values[name]
        if self.flexit:
            return values[{'card': 'c_fe', 'bg': 'c_zr'}.get(name, 'c_zl')]
        return values[self.translate.colour(name)]

    def look_pages(self):
        """other pages, other sizes: nothing sent so far is on them"""
        first = ownpaint.PAINTED['designs']['unbound']['first_page']
        for i in range(len(PAGES)):
            self.panel.page_by_index.pop(first + i, None)
        for i, page in enumerate(ownpaint.OLD_PAGES if self.old_machine else PAGES):
            self.panel.page_by_index[first + i] = page
        self.panel.fitter = self.fitters[(2 if self.theme == 0 else 3) if self.painted else 1 if self.flexit else 0]
        self.translators[THEME].big = self.big
        self.panel.sent.clear()
        self.models = {}                                 # previews are mixed with the colours of the bed
        self.pr_thumb = {}

    def look_send(self):
        """all colours to the panel (they are gone after its restart)"""
        if self.flexit:
            self.translate.size = self.look.look.size
        for cmd in self.look.look.commands():
            self.panel.command(cmd)

    def look_changed(self):
        """the design was switched on the panel (or found different there, the panel started again, or it told its
        version only now)"""
        if self.free:
            if not os.path.exists(self.look.path):
                try:
                    self.look.write_set(next(iter(lookfile.READY[self.look.design])))          # something to edit
                    self.look.load()
                except OSError as e:
                    log.warning('colour file: %s', e)
            self.look_send()
        self.look_pages()
        page = self.panel.current_page
        if page in PAGES:
            self.panel.goto(page)

    def edge_touch(self, frame):
        """a finger on the rim of a key, where the panel does not answer: the host presses and releases the key"""
        page = self.panel.current_page
        if frame.pressed:
            name = self.translate.near(page, frame.x, frame.y) if self.free and not self.saver and not self.locked else None
            if self.panel.desired.get((page, name, 'vis')) == '0':
                name = None
            self._edge = (page, name) if name else None
            if name:
                self.panel.command('click %s,1' % name)
            return
        edge, self._edge = getattr(self, '_edge', None), None
        if edge and edge[0] == page and not self.locked:
            self.panel.command('click %s,0' % edge[1])

    def look_applied(self):
        """a new colour file: colours to the panel, the page shown is opened again (not a dialog or the keyboard)"""
        if not self.free:
            return
        self.look_send()
        self.models, self.pr_thumb = {}, {}
        page = self.panel.current_page
        if page in PAGES and page not in ('confirm', 'progress', 'dialog', 'kbd'):
            self.panel.goto(page)

    def look_worm(self, seq):
        if self.free and self.confirm_seq == seq and self.panel.current_page == 'confirm':
            self.panel.command('vis p_worm,0')
            self.panel.command('vis p_worm,1')

    def look_note(self, look):
        title = lookfile.DESIGNS[look.design]['title']
        name = os.path.basename(look.path)
        if look.problems:
            more = len(look.problems) - 1
            return '%s: built-in colours, %s has a mistake: %s%s' % (
                title, name, look.problems[0], ' (and %d more)' % more if more else '')
        if look is not self.look:
            return '%s: colours of %s taken over (display: Settings, Theme, %s shows them)' % (title, name, title)
        if not self.free:
            return '%s: colours of %s read; they need display firmware %d.%d.%d or newer' % ((title, name) + FREE)
        return '%s: colours of %s taken over' % (title, name)

    def look_reload(self, look=None, say=True):
        look = look or self.look
        look.load()
        if look is self.look:
            self.look_applied()
        note = self.look_note(look)
        log.info(note)
        if say:
            self.spawn(self.texts_reply(note))

    def look_poll(self):
        """a colour file was saved"""
        for look in self.looks:
            if look.changed():
                self.look_reload(look, say=look is self.look)

    def look_command(self, what):
        """from the UNBOUND_THEME_PAINTER macro: `<design> reload`, `<design> <ready colour set>` or `<design> show`
        (switch the display to it)"""
        design, _, what = what.strip().partition(' ')
        what = what.strip()
        if design not in DESIGNS:
            return
        look = self.looks[DESIGNS.index(design)]
        if what in lookfile.READY[design]:
            title = lookfile.DESIGNS[design]['title']
            try:
                kept = look.write_set(what)
            except OSError as e:
                self.spawn(self.texts_reply('%s: could not write the colour file: %s' % (title, e)))
                return
            if kept:
                self.spawn(self.texts_reply('%s: your colours before this are kept in %s' % (title, kept)))
            self.look_reload(look)
        elif what == 'reload':
            self.look_reload(look)
        elif what == 'show' and self.look is not look:
            self.settings.set('theme', DESIGNS.index(design))
            self.panel.command('boot.va_theme.val=%d' % self.theme)
            self.look_changed()

    # ------------------------------------------------------------------ home page: temperature bars
    def render_bars(self, force=False):
        if not self.flexit or self.panel.current_page != 'home':
            self._bars = None
            return
        now = {}
        for name, obj, top, _ in BARS:
            d = self.state.get(obj or getattr(self, 'chamber', None) or '', {})
            temp, target = d.get('temperature'), (d.get('target') or 0) if obj else 0
            now[name] = (max(0, min(100, int(round((temp or 0) * 100 / top)))),
                         BAR_X + int(round((BAR_W - 4) * min(1.0, target / top))) if target else None)
        old, self._bars = self._bars or {}, now
        for name, obj, _, y in BARS:
            if now[name] == old.get(name) and not force:
                continue
            val, mark = now[name]
            cmds = ['j_%s.val=%d' % (name, val)]
            if obj:
                cmds += ['k_%s.x=%d' % (name, mark), 'vis k_%s,1' % name] if mark else ['vis k_%s,0' % name]
            for cmd in cmds + ['ref l_%s' % name, 'ref t_%s' % name]:      # what stands on the bar, painted again
                self.panel.command(cmd)
