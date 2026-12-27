# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Screensaver and standby (mixin for ownpanel.OwnScreen): the saver page (clock, worm, logo,
bounce), its settings buttons, the screen lock and the backlight off after a while.
"""
import asyncio
import logging
import time

from . import own_hmi, ownlook, views

log = logging.getLogger('arcoscreen.ownsaver')

PICS = own_hmi.PICTURES
SAVER_PAGES = ('home', 'settings', 'system', 'lang', 'theme')     # quiet pages the screensaver may cover
SAVER_DIM = 12                      # backlight while the screensaver shows (0-100)
SAVER_OFF_AFTER = 600               # s on the saver before the backlight goes off (not while printing)
SAVER_MOVE = 60                     # s between moves of clock and worm (no burn-in)
SAVER_TIMES = (60, 300, 1800, 0)    # the settings buttons b_sl<secs>
# screensaver kinds (2026-11-10); the settings page cycles them (SAVER_PICK, a host-drawn pill)
SAVER_KINDS = ('worm', 'clock', 'logo', 'bounce')
SAVER_SPRITES = {'logo': (468, 270, 130), 'bounce': (469, 138, 170)}  # picture id, w, h (display 0.5.1)
LOGO_BEFORE_071 = (468, 320, 92)       # display firmware up to 0.7.0 holds another logo of another size there
SAVER_BG = 2180                     # #081020 in RGB565: the saver page background, the same in every theme
# 4 frames per second (2026-11-27, was 8): the animation runs without end, also during a print, and every frame is
# panel traffic; the step per frame follows BOUNCE_SPEED, so the drift keeps its speed in px per second
BOUNCE_FPS = 4
BOUNCE_SPEED = 18.0                 # px per second: a slow drift (2026-11-14; was 6/4 px per frame = 58 px/s)
SCREEN_W, SCREEN_H = 800, 480
SAVER_CLOCK = tuple(own_hmi.SIZES.get('saver', {}).get('t_clock', (300, 120)))
SAVER_INFO = tuple(own_hmi.SIZES.get('saver', {}).get('t_info', (500, 40)))
SAVER_INFO_GAP = 10
# (worm x, y), (clock x, y), (info x, y): worm 340x280, clock 300x120, info 400x40 on 800x480
SAVER_LAYOUTS = [((40, 170), (440, 150), (400, 280)), ((430, 40), (90, 90), (40, 220)),
                 ((420, 190), (80, 200), (40, 330)), ((60, 20), (440, 250), (400, 380))]


def overlap(a, b):
    """two boxes (x, y, w, h) share a pixel"""
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def bounce_step(fx, fy, vx, vy, w, h, obstacle=None):
    """the speed for the next frame of a w x h sprite at (fx, fy): reversed on the axis that would leave the screen
    or run into the obstacle box (the clock); a sprite that already overlaps it (the clock just moved onto it) passes"""
    if not 0 <= fx + vx <= SCREEN_W - w:
        vx = -vx
    if not 0 <= fy + vy <= SCREEN_H - h:
        vy = -vy
    if obstacle and not overlap((round(fx), round(fy), w, h), obstacle):
        if overlap((round(fx + vx), round(fy), w, h), obstacle):
            vx = -vx
        if overlap((round(fx), round(fy + vy), w, h), obstacle):
            vy = -vy
        if overlap((round(fx + vx), round(fy + vy), w, h), obstacle):     # corner on
            vx, vy = -vx, -vy
    return vx, vy


def hms(seconds):
    """time left on the saver, always h:mm (ownprint.hms writes "5 min" below an hour)"""
    seconds = max(0, int(seconds))
    return '%d:%02d h' % (seconds // 3600, seconds // 60 % 60)


class SaverMixin:
    SAVER_PICK = (80, 400, 452, 56)       # theme page, the free strip left of Next (2026-11-10: the settings
                                          # card had no room -- its title row carries "lock while printing")

    SAVER_PICK_FLEXIT = (80, 386, 460, 86)

    def render_saver_times(self):
        """the saver time chosen stands out (2026-11-09): since the audit of 2026-11-12 as a lit button
        (mark_chosen) instead of an accent label and a bar, which read as a greyed-out button"""
        if self.panel.current_page != 'settings':
            return
        cur = self.settings.get('sleep', 300)
        for secs in SAVER_TIMES:
            self.mark_chosen('settings', 'b_sl%d' % secs, secs == cur)
        if self.panel.exists('settings', 'b_off'):     # the standby button (HMI from 2026-11-09 evening)
            mode, secs = self.standby_choice()
            label = self.msg('s_off_t_never') if mode == 'never' else self.msg('s_off_t_' + mode, secs // 60)
            self.panel.set('settings.b_off.txt', label)
            self.panel.set('settings.b_off.pco', self.colour('text'))    # grey read as disabled (audit 2026-11-12)

    def saver_kind(self):
        kind = self.settings.get('saver_kind', 'worm')
        return kind if kind in SAVER_KINDS else 'worm'

    def render_saver_pick(self):
        if self.panel.current_page != 'theme':
            return
        c = self.colour
        x, y, w, h = self.SAVER_PICK
        if self.flexit:                                      # a key like the others
            x, y, w, h = self.SAVER_PICK_FLEXIT
            text, font = ownlook.label(self.msg('sv_pick', self.msg('sv_' + self.saver_kind())), None, w - 44, h, 4,
                                       self.look.look.size)
            ax, ay = x + w - 24, y + h // 2
            cmds = ['fill %d,%d,%d,%d,c_ka' % (x, y, w, h),
                    'xstr %d,%d,%d,%d,%d,c_sk,0,0,1,3,"%s"' % (x + 14, y, w - 44, h, font, text)]
            for d in (-1, 0, 1):
                cmds += ['line %d,%d,%d,%d,c_sk' % (ax - 4, ay - 8 + d, ax + 4, ay + d),
                         'line %d,%d,%d,%d,c_sk' % (ax + 4, ay + d, ax - 4, ay + 8 + d)]
            for cmd in cmds:
                self.panel.command(cmd)
            return
        r = h // 2
        cmds = []
        for rr, col, dy in ((r, c('accent_hi'), 0), (r - 2, c('deep'), 2)):
            cmds += ['cirs %d,%d,%d,%d' % (x + r, y + r, rr, col), 'cirs %d,%d,%d,%d' % (x + w - r, y + r, rr, col),
                     'fill %d,%d,%d,%d,%d' % (x + r, y + dy, w - 2 * r, h - 2 * dy, col)]
        label = self.msg('sv_pick', self.msg('sv_' + self.saver_kind()))
        cmds.append(views.xstr(x + 14, y, w - 44, h, label, c('text'), xcen=0))
        ax, ay = x + w - 24, y + h // 2                      # a small arrow: tap for the next one
        for d in (-1, 0, 1):
            cmds += ['line %d,%d,%d,%d,%d' % (ax - 4, ay - 8 + d, ax + 4, ay + d, c('accent_hi')),
                     'line %d,%d,%d,%d,%d' % (ax + 4, ay + d, ax - 4, ay + 8 + d, c('accent_hi'))]
        for cmd in cmds:
            self.panel.command(cmd)

    def saver_pick_hit(self, x, y):
        bx, by, w, h = self.SAVER_PICK_FLEXIT if self.flexit else self.SAVER_PICK
        return bx - 6 <= x <= bx + w + 6 and by - 6 <= y <= by + h + 6

    def standby_choice(self):
        """(mode, seconds) of the standby setting; an old 'always'/'idle' without a time counts as 10 minutes"""
        mode = self.settings.get('screen_off', 'idle')
        secs = 0 if mode == 'never' else int(self.settings.get('off_after', SAVER_OFF_AFTER))
        return mode, secs

    def saver_due(self, now):
        delay = self.settings.get('sleep', 300)
        if getattr(self, 'fw_notice_on', False):        # "preparing the display update": nothing goes over it
            return False
        if not delay or self.saver or self.panel.current_page not in SAVER_PAGES:
            return False
        return now - self.last_touch >= delay

    def enter_saver(self):
        """the screensaver; during a print with "lock while printing" on (settings 'lock') it is locked: only a 2 s
        hold takes it away (see lock_screen)"""
        p = self.panel
        p.command('boot.va_back.val=dp')
        p.command('boot.va_dim.val=dim')
        p.goto('saver')
        p.command('dim=%d' % SAVER_DIM)
        if self.printing and self.settings.get('lock', False):
            p.command('va_lock.val=1')
            self.locked = True
        self.saver = True
        self.saver_since = self.saver_moved = time.monotonic()
        self.render_saver(move=False)

    def lock_screen(self):
        """the screensaver page as a screen lock while printing: full brightness, progress and clock; the panel
        wakes only after a 2 s hold (tm_u), a short tap shows how. Pause, error and the end of a print unlock"""
        p = self.panel
        if self.saver:
            return
        p.command('boot.va_back.val=dp')
        p.command('boot.va_dim.val=dim')
        p.goto('saver')
        p.command('va_lock.val=1')
        self.saver = self.locked = True
        self.saver_since = self.saver_moved = time.monotonic()
        self.render_saver(move=False)

    def wake_saver(self):
        self.locked = False
        if not self.saver:
            return
        if self.asleep:
            self.panel.command('sleep=0')
            self.asleep = False
        self.panel.command('dim=boot.va_dim.val')
        self.panel.command('page boot.va_back.val')
        self.saver = False
        self.last_touch = time.monotonic()

    def render_saver(self, move=False):
        p = self.panel
        kind = 'worm' if self.locked else self.saver_kind()      # the screen lock always shows the progress
        p.vis('saver', 'p_worm', kind == 'worm')
        p.vis('saver', 't_clock', True)                 # the clock on every kind (2026-11-14)
        p.vis('saver', 't_info', True)
        if kind in SAVER_SPRITES:
            p.set('saver.va_mode.val', 0)                       # the panel's timer leaves p_worm alone
            if move or getattr(self, '_clock_box', None) is None:
                self.place_saver_clock()
            self.saver_texts()
            if not getattr(self, '_bouncing', False):
                self._bouncing = True
                self.spawn(self.bounce(kind))
            return
        self._clock_box = None
        if move:
            self.saver_layout = (self.saver_layout + 1) % len(SAVER_LAYOUTS)
        (wx, wy), (cx, cy), (ix, iy) = SAVER_LAYOUTS[self.saver_layout]
        for name, x, y in (('p_worm', wx, wy), ('t_clock', cx, cy), ('t_info', ix, iy)):
            p.set('saver.%s.x' % name, x)
            p.set('saver.%s.y' % name, y)
        # the worm sleeps while the printer is idle and works while a print runs or is paused (2026-11-09);
        # the screen lock is this page too
        working = self.printing and 'work' in PICS['saver']
        if working:                           # the panel's timer sweeps the head; the height follows the progress
            sv = PICS['saver']
            prog = self.state.get('display_status', {}).get('progress') or 0
            level = sv['work_heights'] - 1 if prog >= 0.99 else min(sv['work_heights'] - 2,
                                                                     int(prog * (sv['work_heights'] - 1)))
            base = sv['work'] + level * sv['work_heads']
            p.set('saver.va_wb.val', base)
            p.set('saver.va_mode.val', 2)
            # display 0.7.0: the timer draws only the part that moves, over the full picture
            p.set('saver.p_worm.pic', sv['work_full'] if self.panel_fw_at_least((0, 7, 0)) else base)
        else:
            p.set('saver.va_mode.val', 1)
            # the same pictures in every theme: theme 0's (display 0.6.3 has blanks in the other block; the
            # pictures were identical before, so older displays show the same)
            p.set('saver.p_worm.pic', PICS['saver']['sleep'])
        if kind == 'clock':
            p.set('saver.va_mode.val', 0)
        self.saver_texts()

    def saver_texts(self):
        p = self.panel
        p.set('saver.t_clock.txt', time.strftime('%H:%M'))
        ps = self.state.get('print_stats', {})
        prog = self.pr_progress()
        info = ''
        if ps.get('state') == 'printing':
            # the same estimate as the print page (slicer time when the file has one); the saver used its own
            # and showed "1:08 h" next to the print page's "1:25 h" (audit 2026-11-12)
            left = self.pr_remaining() or 0
            info = self.msg('saver_print', round(prog * 100), hms(left) if left else '-')
        elif ps.get('state') == 'paused':
            info = self.msg('saver_paused', round(prog * 100))
        p.set('saver.t_info.txt', info)

    def place_saver_clock(self):
        """with a drifting sprite: the clock (and the print line under it) at a random free spot, moved every
        SAVER_MOVE s (no burn-in); the sprite bounces off this box, so it never covers the clock"""
        import random
        cw, ch = SAVER_CLOCK
        iw, ih = SAVER_INFO
        bw, bh = max(cw, iw), ch + SAVER_INFO_GAP + ih
        sprite = getattr(self, '_sprite_box', None)
        for _ in range(30):
            bx, by = random.randint(0, SCREEN_W - bw), random.randint(0, SCREEN_H - bh)
            if not sprite or not overlap((bx, by, bw, bh), sprite):
                break
        self._clock_box = (bx, by, bw, bh)
        p = self.panel
        p.set('saver.t_clock.x', bx + (bw - cw) // 2)
        p.set('saver.t_clock.y', by)
        p.set('saver.t_info.x', bx + (bw - iw) // 2)
        p.set('saver.t_info.y', by + ch + SAVER_INFO_GAP)

    async def bounce(self, kind):
        """a sprite that drifts slowly in a random direction (like a rock in an old arcade game, 2026-11-14)
        and bounces off the screen edges and off the clock: `pic` at the new spot, `fill` for the strips it left"""
        import math
        import random
        pid, w, h = SAVER_SPRITES[kind]
        if kind == 'logo' and not self.panel_fw_at_least((0, 7, 1)):
            pid, w, h = LOGO_BEFORE_071
        angle = random.uniform(0.35, 1.22) + random.choice((0, 0.5, 1, 1.5)) * math.pi     # never along an axis
        step = BOUNCE_SPEED / BOUNCE_FPS
        vx, vy = step * math.cos(angle), step * math.sin(angle)
        fx, fy = random.uniform(0, SCREEN_W - w), random.uniform(0, SCREEN_H - h)
        clock = getattr(self, '_clock_box', None)
        for _ in range(30):                                  # start clear of the clock
            if not clock or not overlap((int(fx), int(fy), w, h), clock):
                break
            fx, fy = random.uniform(0, SCREEN_W - w), random.uniform(0, SCREEN_H - h)
        prev = None
        try:
            while (self.saver and self.panel.current_page == 'saver' and not self.locked
                   and self.saver_kind() == kind):
                if not self.asleep:
                    x, y = int(round(fx)), int(round(fy))
                    self._sprite_box = (x, y, w, h)
                    cmds = []
                    if prev:
                        ox, oy = prev
                        dx, dy = x - ox, y - oy
                        if dx > 0:
                            cmds.append('fill %d,%d,%d,%d,%d' % (ox, oy, dx, h, SAVER_BG))
                        elif dx < 0:
                            cmds.append('fill %d,%d,%d,%d,%d' % (x + w, oy, -dx, h, SAVER_BG))
                        if dy > 0:
                            cmds.append('fill %d,%d,%d,%d,%d' % (ox, oy, w, dy, SAVER_BG))
                        elif dy < 0:
                            cmds.append('fill %d,%d,%d,%d,%d' % (ox, y + h, w, -dy, SAVER_BG))
                    if (x, y) != prev:
                        cmds.append('pic %d,%d,%d' % (x, y, pid))
                    for c in cmds:
                        self.panel.command(c)
                    prev = (x, y)
                    vx, vy = bounce_step(fx, fy, vx, vy, w, h, getattr(self, '_clock_box', None))
                    fx, fy = fx + vx, fy + vy
                await asyncio.sleep(1.0 / BOUNCE_FPS)     # real time: an animation (tests inject a sleep that returns at once)
        finally:
            self._bouncing = False
            self._sprite_box = None

    def saver_tick(self, now):
        if self.saver_due(now):
            self.enter_saver()
            return
        if not self.saver or self.panel.current_page != 'saver':
            return
        move = now - self.saver_moved >= SAVER_MOVE
        if move:
            self.saver_moved = now
        self.render_saver(move=move)
        off, off_after = self.standby_choice()            # never / idle (not while printing) / always, seconds
        if (not self.asleep and not self.locked and off != 'never' and (off == 'always' or not self.printing)
                and now - self.saver_since >= off_after):
            self.panel.command('sleep=1')
            self.asleep = True
