# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The start page and the print page of the design Flexit since display 0.7.8: large figures on fields that fill with the
temperature, a spool per AMS slot, and a wall that grows layer by layer with the print, the nozzle on top of it.

The page itself paints only the empty fields; everything on them is drawn here, in the colours of the file (the panel's
variables c_...). self.mach remembers what is drawn on the page shown, so only what changed is sent. An older display
keeps the pages it has: ownlook.render_bars and ownprint.render_printing.
"""
import time

from . import ownprint, textfit

BIG = (0, 7, 8)                          # the display's version since which these two pages are as described here
FLEX, LARGE = 37, 27                     # fonts: digits 64 px high, spools and nozzle; digits 100 px high
TEXT_FONTS = (8, 11, 16, 17, 4)
TIME_FONTS = (15, 13, 14, 12) + TEXT_FONTS
# start page: name, object, full at, degrees between two ticks, field, digits (box, font), where the texts on the right end
TEMPS = (('noz', 'extruder', 350.0, 50, (72, 52, 720, 124), (88, 64, 300, 100), LARGE),
         ('bed', 'heater_bed', 140.0, 20, (72, 184, 356, 92), (88, 198, 180, 64), FLEX),
         ('cham', None, 100.0, 20, (436, 184, 356, 92), (452, 198, 180, 64), FLEX))
BAR = {'noz': 'c_b1', 'bed': 'c_b2', 'cham': 'c_b3'}
SLOTS = [(72 + 181 * k, 284, 177, 68) for k in range(4)]
NO_AMS = (72, 284, 720, 68)
# print page
FIELD = (72, 52, 512, 192)
WALL = (84, 100, 488)                    # left, top, width at 100 %
ROWS, ROW, GAP = 10, 14, 2               # layers of the wall, px from one to the next, px between them
STEP = 3                                 # px a layer is behind the one below it
PERCENT = (92, 120, 252, 100)
LEFT, ETA, FILE = (88, 258, 250, 40), (88, 298, 250, 26), (88, 324, 206, 26)
MOTION = (302, 324, 270, 26)
STATE, LAYER = (340, 264, 232, 28), (340, 298, 232, 26)
MODEL = (600, 60, 184)
HEATS = (('noz', 'extruder', 350.0, (592, 260, 200, 42)), ('bed', 'heater_bed', 140.0, (592, 310, 200, 42)))

MSG = {
    'pr_left': ('noch %s', '%s left', '剩余 %s', '剩餘 %s', 'reste %s', 'faltan %s'),
}


def fill(x, y, w, h, colour):
    return ['fill %d,%d,%d,%d,%s' % (x, y, w, h, colour)] if w > 0 and h > 0 else []


def write(box, text, colour, fonts=TEXT_FONTS, xcen=0):
    """one line in the largest of the fonts it fits in, else cut with an ellipsis; without a ground of its own"""
    x, y, w, h = box
    fits = [f for f in fonts if textfit.holds(f, text)] or [textfit.DEFAULT_FONT]
    font = next((f for f in fits if textfit.width(f, text) <= w), fits[-1])
    return glyphs(box, textfit.clip(text, w, font), font, colour, xcen)


def glyphs(box, text, font, colour, xcen=0, ground=None):
    """with a ground the box is filled in the same go: for what changes often, nothing is empty in between"""
    quoted = text.replace('\\', '\\\\').replace('"', '\\"')
    return ['xstr %d,%d,%d,%d,%d,%s,%s,%d,1,%d,"%s"' % (tuple(box) + (font, colour, ground or 0, xcen,
                                                                    1 if ground else 3, quoted))]


def meet(a, b):
    """what two boxes have in common, or None"""
    x, y = max(a[0], b[0]), max(a[1], b[1])
    w, h = min(a[0] + a[2], b[0] + b[2]) - x, min(a[1] + a[3], b[1] + b[3]) - y
    return (x, y, w, h) if w > 0 and h > 0 else None


class BigMixin(object):
    """in front of the other mixins of OwnScreen, as MachineMixin is for the design Unbound"""

    @property
    def big(self):
        return self.flexit and self.panel_fw_at_least(BIG)

    # ------------------------------------------------------------------ start page: temperatures
    def big_home(self):
        if self.panel.current_page != 'home':
            return
        for name, obj, top, tick, field, digits, font in TEMPS:
            d = self.state.get(obj or getattr(self, 'chamber', None) or '', {})
            goal = round(d.get('target') or 0) if obj else None
            now = d.get('temperature')
            share = max(0.0, min(1.0, (now or 0) / top))
            word = self.degrees(obj or getattr(self, 'chamber', None))
            goal_word = '' if goal is None else self.msg('m_to', goal) if goal else self.msg('m_off')
            new = (int(round(field[2] * share)), word, goal, goal_word, self.msg('m_' + name))
            old = self.mach.get('t_' + name)
            if new == old:
                continue
            self.mach['t_' + name] = new
            self.draw(*self.temp_field(name, top, tick, field, digits, font, new, old))

    @staticmethod
    def temp_field(name, top, tick, field, digits, font, new, old):
        """the commands from what is there (None: the empty field) to what shall be there"""
        x, y, w, h = field
        upto, word, goal, goal_word, label = new
        right = x + w - 12
        texts = [(digits, word, lambda b, t: glyphs(b, t, font, 'c_sl')),
                 ((right - 146, y + 8, 146, 30), label, lambda b, t: write(b, t, 'c_sl', xcen=2)),
                 ((right - 146, y + h - 38, 146, 28), goal_word, lambda b, t: write(b, t, 'c_sl', xcen=2))]
        if old is None or old[2:] != new[2:]:
            parts, again = [field], [True] * 3
        else:
            a, b = sorted((old[0], upto))
            parts = [(x + a, y, b - a, h)] if a != b else []
            again = [bool(parts and meet(parts[0], t[0])) or (k == 0 and old[1] != word) for k, t in enumerate(texts)]
            parts += [t[0] for t, on in zip(texts, again) if on]
        marks = [(x + int(round(w * t / top)) - 1, y + h - 8, 2, 8, 'c_zl') for t in range(tick, int(top), tick)]
        if goal:
            marks.append((min(right + 8, x + int(round(w * goal / top)) - 2), y, 4, h, 'c_zs'))
        out = []
        for part in parts:
            for box, colour in (((x, y, upto, h), BAR[name]), ((x + upto, y, w - upto, h), 'c_fe')):
                if not (old is None and colour == 'c_fe'):       # the page came with empty fields
                    out += fill(*((meet(part, box) or (0, 0, 0, 0)) + (colour,)))
            for m in marks:
                out += fill(*((meet(part, m[:4]) or (0, 0, 0, 0)) + (m[4],)))
        for (box, text, put), on in zip(texts, again):
            if on and text:
                out += put(box, text)
        return out

    # ------------------------------------------------------------------ start page: the spools
    def render_noams(self):
        if not self.big:
            return super().render_noams()

    def render_ams_lights(self, force=True):
        """a spool per slot: wound = filament ready, bare = empty; the one that feeds the nozzle on the main colour"""
        if not self.big:
            return super().render_ams_lights(force)
        if self.panel.current_page != 'home':
            return
        look = self.home_ams_look()
        if look in ('none', 'mute'):
            there = self.sensor_state() if look == 'none' else None
            word = self.msg('no_ams_mute' if look == 'mute' else 'm_fil_out' if there is False else 'no_ams')
            new = [('one', there, word)]
        else:
            full, on = self.home_slots(look)
            new = []
            for k in range(4):
                state = ('on' if on == k + 1 else 'ok' if full >> k & 1 else 'empty') if look == 'slots' else '?'
                word = {'on': 'm_loaded', 'ok': 'm_ready', 'empty': 'a_empty'}.get(state)
                name = self.slot_mat_name(k + 1) if state in ('on', 'ok') else ''
                new.append((state, name or '', self.msg(word) if word else ''))
        old = self.mach.get('spools')
        if new == old:
            return
        self.mach['spools'] = new
        cmds = []
        if old and len(old) != len(new):                     # another arrangement: the ground between the fields too
            cmds += fill(*(NO_AMS + ('c_zl',)))
            old = None
        if len(new) == 1:
            x, y, w, h = NO_AMS
            _, there, word = new[0]
            cmds += fill(x, y, w, h, 'c_fe') + self.spool(x + 12, y + 2, 'empty' if there is False else 'ok')
            cmds += write((x + 88, y + 4, w - 100, 60), word, 'c_sl')
        else:
            for k, (box, item) in enumerate(zip(SLOTS, new)):
                if not old or old[k] != item:
                    cmds += self.slot_field(k + 1, box, *item)
        self.draw(*cmds)

    def slot_field(self, k, box, state, name, word):
        x, y, w, h = box
        ink = 'c_sh' if state == 'on' else 'c_sl' if state == 'ok' else 'c_sm'
        out = fill(x, y, w, h, 'c_ha' if state == 'on' else 'c_fe') + self.spool(x + 8, y + 2, state)
        out += write((x + 76, y + 2, 24, 38), str(k), ink, TIME_FONTS)
        if name:
            out += write((x + 100, y + 8, w - 104, 28), name, ink)
        return out + (write((x + 76, y + 37, w - 80, 28), word, ink) if word else [])

    @staticmethod
    def spool(x, y, state):
        box = (x, y, 60, 64)
        ink = 'c_sh' if state == 'on' else 'c_sl' if state == 'ok' else 'c_sm'
        wound = {'on': 'c_sh', 'ok': 'c_ha'}.get(state)
        out = glyphs(box, 'B', FLEX, wound) if wound else glyphs(box, 'C', FLEX, ink) if state == 'empty' else []
        return out + glyphs(box, 'A', FLEX, ink)

    # ------------------------------------------------------------------ print page
    def render_printing(self):
        if not self.big:
            return super().render_printing()
        if self.panel.current_page != 'printing':
            return
        prog, rem = self.pr_progress(), self.pr_remaining()
        cmds = self.wall(max(0.0, min(1.0, prog)), '%d%%' % int(prog * 100))
        cur, total = self.pr_layers()
        eta = time.strftime('%H:%M', time.localtime(time.time() + rem)) if rem is not None else '–'
        for key, box, text, colour, fonts, xcen in (
                ('left', LEFT, self.msg('pr_left', ownprint.hms(rem)), 'c_sl', TIME_FONTS, 0),
                ('eta', ETA, self.msg('pr_eta', eta), 'c_sl', TEXT_FONTS, 0),
                ('state', STATE, self.pr_state_line(), 'c_sm', TEXT_FONTS, 2),
                ('layer', LAYER, self.msg('pr_layer', '–' if cur is None else cur, '–' if total is None else total),
                 'c_sl', TEXT_FONTS, 2),
                ('file', FILE, self.pr_name(), 'c_sm', (4,), 0)):
            old = self.mach.get(key)
            if old != text:
                self.mach[key] = text
                cmds += (fill(*(box + ('c_fe',))) if old is not None else []) + write(box, text, colour, fonts, xcen)
        motion = self.pr_motion_line()
        if self.mach.get('motion') != motion:
            self.mach['motion'] = motion
            cmds += glyphs(MOTION, motion, 4, 'c_sl', 2, 'c_fe')
        for name, obj, top, box in HEATS:
            now = (self.state.get(obj) or {}).get('temperature') or 0
            new = (int(round(box[2] * max(0.0, min(1.0, now / top)))), self.temp_short(obj), self.msg('m_' + name))
            if self.mach.get('h_' + name) != new:
                self.mach['h_' + name] = new
                x, y, w, h = box
                cmds += fill(x, y, new[0], h, BAR[name]) + fill(x + new[0], y, w - new[0], h, 'c_fe')
                cmds += write((x + 10, y, 88, h), new[2], 'c_sl') + write((x + 98, y, 94, h), new[1], 'c_sl', xcen=2)
        self.draw(*cmds)
        self.panel.set('printing.b_pause.txt', ownprint.PAUSE_LABEL + self.msg(self.pr_pause_label()))

    def wall(self, share, percent):
        """the wall as far as the print is, the nozzle where it grows, the percentage in front of it"""
        x0, y0, width = WALL
        edge = x0 + int(round(width * share))
        new, old = (edge, percent), self.mach.get('wall')
        if new == old:
            return []
        self.mach['wall'] = new

        def ends(e):
            return [min(x0 + width, e + STEP * k) if e > x0 else x0 for k in range(ROWS)]

        def rows(a, b):
            """the layers between two lists of ends"""
            return [c for k in range(ROWS) for c in fill(a[k], y0 + ROW * k, b[k] - a[k], ROW - GAP, 'c_wb')]
        out = []
        if old and edge < old[0]:                            # another print
            out += fill(*(FIELD + ('c_fe',)))
            old = None
        out += rows(ends(old[0]) if old else [x0] * ROWS, ends(edge))
        x, y, w, h = PERCENT
        again = old and (old[1] != percent or old[0] < x + w)
        if again:
            out += fill(x, y, w, h, 'c_fe')
            for k, e in enumerate(ends(edge)):               # the pieces of the layers behind the figures
                top, low = max(y, y0 + ROW * k), min(y + h, y0 + ROW * k + ROW - GAP)
                out += fill(x, top, min(e, x + w) - x, low - top, 'c_wb')
        if again or not old:
            out += glyphs(PERCENT, percent, LARGE, 'c_sl')
        if old:
            out += fill(FIELD[0], FIELD[1], FIELD[2], y0 - FIELD[1], 'c_fe')
        at = (max(FIELD[0] + 2, min(FIELD[0] + FIELD[2] - 50, edge - 24)), y0 - 44, 48, 64)
        return out + glyphs(at, 'N', FLEX, 'c_sm') + glyphs(at, 'n', FLEX, 'c_ha')

    def thumb_place(self, page):
        return MODEL if self.big and page == 'printing' else super().thumb_place(page)
