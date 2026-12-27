# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Klipper's state on the panel (mixin for ownpanel.OwnScreen): the hint in the status bar and the
trouble dialog after a shutdown or a config error, with the restart.
"""
import logging

from . import own_hmi, views

log = logging.getLogger('arcoscreen.ownklipper')

PICS = own_hmi.PICTURES
STATUS_PAGES = [p for p, objs in own_hmi.OBJECTS.items() if 'p_wifi' in objs]
KLIPPY_WATCH_TRIES, KLIPPY_WATCH_STEP = 20, 3.0   # after a disconnect: check the state every 3 s for a minute,
KLIPPY_WATCH_SLOW, KLIPPY_WATCH_SLOW_TRIES = 15.0, 40   # then every 15 s for 10 more minutes


class KlipperMixin:
    # While Klipper is not ready nothing on the panel works, and a page left open said nothing about it
    # (2026-11-09). A pill in the top bar, left of the status icons, says why: Klipper starting (restart, boot),
    # stopped or in error (also after the dialog was answered with "No" -- a tap on the pill asks again), or
    # Moonraker gone. Drawn by the host (no component on 25 pages); the bar is a flat colour, so a fill clears it.
    KLIPPY_BAR_W = 236
    KLIPPY_BAR_STATES = {'startup': ('kb_start', 'accent_hi', 'accent_hi'),
                         'disconnected': ('kb_start', 'accent_hi', 'accent_hi'),
                         'shutdown': ('k_shut_t', 'danger_hi', 'danger'),
                         'error': ('k_err_t', 'danger_hi', 'danger'),
                         'offline': ('kb_off', 'muted', 'card_line')}

    def klippy_bar_box(self, page):
        right = 508 if page == 'printing' else 592              # the printing page has the lock button there
        return right - self.KLIPPY_BAR_W, 7, self.KLIPPY_BAR_W, 30

    def klippy_bar_hit(self, x, y):
        bx, by, bw, bh = self.klippy_bar_box(self._kbar[0])
        return bx - 10 <= x <= bx + bw + 10 and y <= by + bh + 10

    def klippy_bar_tap(self):
        if self.klippy in ('shutdown', 'error') and not self.klippy_dialog:
            self.klippy_seen = None
            self.spawn(self.klippy_trouble())

    def klippy_bar_area(self, page):
        """what the hint covers: its pill and the privacy text below it; on the Wi-Fi page the whole chip"""
        x, y, w, h = self.klippy_bar_box(page)
        if page == 'wifi':
            cx, cy, cw, ch = self.WIFI_CHIP
            return cx, min(y, cy) - 1, x + w + 8 - cx, max(h, ch) + 2
        return x - 8, y - 1, w + 16, h + 2

    def render_klippy_bar(self, page=None):
        page = page or self.panel.current_page
        if page not in STATUS_PAGES:
            self._kbar = None
            return
        state = self.KLIPPY_BAR_STATES.get(self.klippy)
        text = self.msg(state[0]) if state else None
        if self._kbar == (page, text):
            return
        col = self.pal()
        x, y, w, h = self.klippy_bar_box(page)
        if not text:
            if self._kbar:                                          # clear, then what lives in that spot
                self._kbar = None
                self.panel.command('fill %d,%d,%d,%d,%d' % (self.klippy_bar_area(page) + (col['bar'],)))
                self.render_privacy(page)
                if page == 'wifi':
                    self.render_wifi_chip()
            return
        self._kbar = (page, text)
        r = h // 2
        latin = not self.lang.startswith('zh')
        font = self.WIFI_CHIP_FONT['lat' if latin else 'cjk'][0]
        _, dot, edge = state
        cmds = ['fill %d,%d,%d,%d,%d' % (self.klippy_bar_area(page) + (col['bar'],))]   # privacy text / chip
        for rr, c, dy in ((r, col[edge], 0), (r - 2, col['deep'], 2)):
            cmds += ['cirs %d,%d,%d,%d' % (x + r, y + r, rr, c), 'cirs %d,%d,%d,%d' % (x + w - r, y + r, rr, c),
                     'fill %d,%d,%d,%d,%d' % (x + r, y + dy, w - 2 * r, h - 2 * dy, c)]
        cmds += ['cirs %d,%d,%d,%d' % (x + r + 2, y + r, 6, col[dot]),
                 views.xstr(x + r + 14, y, w - 2 * r - 14, h, text, col['text'], xcen=0, font=font)]
        for c in cmds:
            self.panel.command(c)

    def top_bar_again(self, page):
        """a title just written reaches below the hint and the privacy text (pages `view` and `list`) and paints its
        ground over them: both once more"""
        if page != self.panel.current_page or not (self.klippy in self.KLIPPY_BAR_STATES or self.settings.get('privacy', False)):
            return
        self.panel.command('doevents')                    # the title first
        self._kbar = None
        self.render_klippy_bar(page)
        if not self._kbar:
            self.render_privacy(page)

    async def klippy_watch(self):
        """after a disconnect (restart, crash) or while Klipper starts, Moonraker reports a config error by no event
        of its own: look. Not only for a minute: an MCU that never answers (a factory MCU after a fresh install from
        Buster) fails only after Klipper's 90 s connect timeout, and without this the panel showed "Klipper
        starting" for good and never offered the MCU flash (2026-11-13)"""
        if self.klippy_watching:
            return
        self.klippy_watching = True
        try:
            for n in range(1, KLIPPY_WATCH_TRIES + KLIPPY_WATCH_SLOW_TRIES + 1):
                await self.sleep(KLIPPY_WATCH_STEP if n <= KLIPPY_WATCH_TRIES else KLIPPY_WATCH_SLOW)
                if self.klippy in ('ready', 'offline'):  # ready; or Moonraker gone -- its reconnect looks again
                    return
                if n == KLIPPY_WATCH_TRIES + 1 and self.klippy_dialog == 'restarting':
                    self.klippy_back()                   # no answer for a minute: do not hold the panel
                try:
                    state = (await self.mr.call('server.info')).get('klippy_state')
                except Exception:
                    continue
                if state == 'ready':                     # seen before Moonraker's ready event: same thing
                    self.klippy_back()
                    return
                if state in ('shutdown', 'error'):
                    self.klippy = state
                    self.klippy_watching = False
                    await self.klippy_trouble()
                    return
        finally:
            self.klippy_watching = False

    async def klippy_trouble(self):
        try:
            info = await self.mr.call('printer.info')
        except Exception as e:
            log.warning('printer.info: %s', e)
            return
        state = info.get('state')
        message = (info.get('state_message') or '').strip()
        if state not in ('shutdown', 'error'):
            return
        if self.klippy_dialog == 'trouble' or message == self.klippy_seen:
            return
        # our own MCU flash stops Klipper on purpose, and after its power-cycle the flash page checks the MCUs
        # itself; a fresh install's first start (display flash, then the setup) comes before any of this --
        # klippy_seen stays unset, so mcu_after_first_start asks once it is through
        # (2026-12-14) any MCU flash, also one started over SSH: its Klipper stop is no trouble either
        if self.mcu_flash_running() or self.mcu_state_load().get('stage') == 'powercycle' or self.mcu_defer():
            return
        # (2026-12-27) after the power-on with the toolhead opened, the flash page comes by itself (mcu_resume) and is
        # the cure for just this: no second question over it or before it
        if self.mcu_trouble(message) and (self.mcu_state_load().get('stage') == 'opening'
                                          or self.panel.current_page in ('mcuflash', 'mcuhelp')):
            return
        self.klippy_seen = message
        self.save_abort()                                # a SAVE_CONFIG restart that ended in trouble
        self.wake_saver()
        first = message.splitlines()[0] if message else ''
        if len(first) > 110:
            first = first[:108] + '..'
        # an error state can still need the firmware reset: Klipper says so ("Can not update MCU 'mcu' config as it
        # is shutdown ... use the FIRMWARE_RESTART command", 2026-11-09) -- a plain restart would only fail again
        firmware = state == 'shutdown' or 'FIRMWARE_RESTART' in message
        method = 'printer.firmware_restart' if firmware else 'printer.restart'
        log.warning('klipper %s: %s', state, first)

        async def restart():
            self.confirm(self.msg('k_rst_t'), self.msg('k_rst_b'), buttons=False, worm=True)
            self.klippy_dialog = 'restarting'                # after confirm(), which clears it
            try:
                await self.mr.call(method)
            except Exception as e:
                log.warning('%s: %s', method, e)
            self.klippy_seen = None                          # the same failure after the restart asks again
            self.spawn(self.klippy_watch())

        def later():
            self.klippy_dialog = None

        def still_down():
            # the question can outlive the trouble (a Moonraker reconnect, a restart from Mainsail): a restart
            # command goes out only while Klipper is still stopped (audit 2026-11-26), and never under an MCU flash
            # started meanwhile (2026-12-14)
            return self.klippy in ('shutdown', 'error') and not self.mcu_flash_refused()

        if self.panel.current_page == 'confirm' or not self.panel.current_page:
            self.confirm_back = 'home'
        self.setup_finale_due = False                    # this question replaces the setup's name dialog: the
        self.signal('error')                             # shaper is asked later on a quiet Klipper (shaper_offer)
        if self.mcu_trouble(message):                    # the MCU firmware does not fit: the flash is the cure
            def flash():
                self.klippy_dialog = None
                return self.mcu_open()
            self.confirm(self.msg('mcu_need_t'), '%s\r%s' % (first, self.msg('mcu_need_q')), action=flash,
                         no=later, worm=True, yes_label=self.msg('mcu_go'))
        else:
            self.confirm(self.msg('k_shut_t' if firmware else 'k_err_t'),
                         '%s\r%s' % (first, self.msg('k_shut_q' if firmware else 'k_err_q')),
                         action=restart, no=later, worm=True, guard=still_down)
        # set after confirm(), which clears it: the state says what stands on the panel -- another dialog or page
        # that replaces this one clears it again (confirm, on_page_enter), and the pill in the status bar asks anew
        self.klippy_dialog = 'trouble'

    def klippy_back(self):
        """Klipper is ready again: our dialog (question or 'restarting') goes away by itself"""
        self.boot_bar_done()
        self.klippy_seen = None
        if self.klippy_dialog and self.panel.current_page == 'confirm':
            self.pending = self.pending_no = None
            self.panel.goto(self.confirm_back if self.confirm_back != 'confirm' else 'home')
        self.klippy_dialog = None
        self.save_finish()                               # after a SAVE_CONFIG: "Saved." and back by itself
