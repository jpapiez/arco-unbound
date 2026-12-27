# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Boot bar on the loading screen and the start-up beep at 100 % (mixin for ownpanel.OwnScreen).
"""
import logging
import time

from . import own_hmi

log = logging.getLogger('arcoscreen.ownboot')

# boot bar (percent): host up, Moonraker reachable, Klipper starting, the pace's ceiling, where tm0 takes over;
# tick in s; expected = s from our start to Klipper ready (learned per printer, settings 'boot_secs');
# finish_ms = tm0's interval for the last step: the HMI's tm0 runs at 1200 ms (2026-11-09: a cold power-on now
# crawls like a reboot instead of filling in 2.5 s and leaving for home long before the host is up)
BOOT_BAR = {'host': 10, 'moonraker': 50, 'klippy': 60, 'cap': 92, 'handover': 98, 'tick': 0.25,
            'expected': 30.0, 'finish_ms': 50}

# Klipper states after which the boot bar has nothing left to wait for. Not only 'ready': a fresh install from the factory system
# Buster keeps the old MCU firmware, Klipper stops with "MCU Protocol error", and a bar that waited for 'ready' held
# the loading screen for good -- the setup and the MCU flash that cures the error never came (test printer, 2026-11-16).
# Leaving the page lets the first-run setup run; the MCU flash is asked after it (mcu_after_first_start).
KLIPPY_SETTLED = ('ready', 'shutdown', 'error')

# s since this service started: a bar still waiting for Moonraker after this leaves the loading screen anyway (it
# stood at the cap for good and the display looked frozen); the status bar says there is no contact, and a Moonraker
# that comes later is taken as after a normal start
BOOT_WAIT_MAX = 120.0

# s since the bar started: a bar whose Moonraker is up but whose Klipper never settles (klipper.service does not run,
# Moonraker says `disconnected`; or `startup` for good) leaves the loading screen too (2026-12-14). It stood at the
# cap for good: no menu, no USB update, and on a fresh install no first-run setup -- while the first start took the
# answering panel for a working display and opened no phone portal either. Longer than Klipper's own MCU connect
# timeout (90 s, after which it reports an error and the bar leaves anyway) and than a slow learned start-up.
KLIPPY_WAIT_MAX = 180.0
KLIPPY_WAIT_PACE = 2.0          # ... or this many times the learned start-up time, whichever is longer


class BootMixin:
    # The start-up beep says "the printer is usable", so it sounds when the loading screen is full and gone
    # (2026-11-12), not on a fixed delay after Klipper's ready that drifts against the screen. It is the
    # printer's beeper, played by Klipper's _ARCO_STARTUP_BEEP (AddOn.cfg); that macro sounds once per Klipper
    # start, and its own delayed_gcode is only the fallback for a printer whose display never got that far.
    BOOT_BEEP = '_ARCO_STARTUP_BEEP'

    # The boot page's own timer (tm0) fills the bar in about 3 s and then leaves for home (or the first-run setup) --
    # long before the printer is ready (2026-11-09). After a system boot the host stops tm0 and moves the
    # bar itself along the real start-up: host running, Moonraker reachable, Klipper starting (then a slow creep, never
    # past BOOT_BAR['cap']); when Klipper is ready it sets the bar just short of full and lets tm0 run again, which
    # finishes it and leaves the page by the panel's own rule (home, or the setup when that was never done).
    def boot_bar_start(self):
        """ask the panel where it is: still on the boot page (left there by our shutdown, the bar creeping on by
        itself) -> take over at its current value; anywhere else -> start the boot page over"""
        now = time.monotonic()
        old = getattr(self, 'boot_bar', None)
        if old and not old['done']:
            old['done'] = True                      # a second start (the panel reports its restart twice): its loop ends
        self.boot_bar = {'val': 0.0, 'target': float(BOOT_BAR['host']), 'done': False, 'since': now,
                         'host_start': now, 'started': False}
        self.get('dp', self.boot_bar_page)
        self.spawn(self.boot_bar_fallback())

    async def boot_bar_fallback(self):
        await self.sleep(1.5)                       # the panel did not answer: start over
        if not self.boot_bar['started']:
            self.boot_bar_from(None)

    def boot_bar_page(self, dp):
        if self.boot_bar['started']:
            return
        if dp == own_hmi.PAGES['boot']:
            self.panel.page_detected(dp)
            self.panel.command('tm0.en=0')
            self.get('j0.val', self.boot_bar_from)
        else:
            self.boot_bar_from(None)

    def boot_bar_from(self, value):
        bar = self.boot_bar
        if bar['started']:
            return
        bar['started'] = True
        if bar['done']:                             # Klipper was ready before the panel answered
            if isinstance(value, int):
                self.boot_beep = True
                self.boot_bar_leave()
            return
        if isinstance(value, int) and 0 <= value <= 100:
            v = float(min(value, BOOT_BAR['cap']))
        else:
            self.panel.goto('boot')
            self.panel.command('tm0.en=0')
            self.panel.command('j0.val=0')
            v = 0.0
        bar['val'] = v
        # continue the pace from where the bar stands
        expected = max(5.0, float(self.settings.get('boot_secs', BOOT_BAR['expected'])))
        done = max(0.0, (v - BOOT_BAR['host']) / (BOOT_BAR['cap'] - BOOT_BAR['host']))
        bar['since'] = time.monotonic() - done * expected
        if self.klippy in KLIPPY_SETTLED:           # only the panel restarted: nothing left to wait for
            self.boot_bar_done()
            return
        self.spawn(self.boot_bar_loop())

    def boot_bar_stage(self, pct):
        bar = getattr(self, 'boot_bar', None)
        if bar and not bar['done']:
            bar['target'] = max(bar['target'], float(pct))

    def boot_bar_done(self):
        bar = getattr(self, 'boot_bar', None)
        if not bar or bar['done']:
            return
        bar['done'] = True
        took = time.monotonic() - bar.get('host_start', bar['since'])
        if self.klippy == 'ready' and 3.0 < took < 600.0:   # learn how long this printer takes (next boot's pace)
            old = self.settings.get('boot_secs', BOOT_BAR['expected'])
            self.settings.set('boot_secs', round(0.5 * old + 0.5 * took, 1))
        if self.panel.current_page == 'boot':
            self.boot_beep = True                   # sounds when tm0 has filled the bar and left the page
            self.boot_bar_leave()

    def boot_bar_leave(self):
        """let the panel's own timer fill the last step and leave the loading screen: home, or the first-run setup. The
        panel remembers "setup done" (EEPROM 4) over a new installation and then showed Home for a moment before the
        host opened the setup (2026-12-26): on a fresh install it forgets that for this start and goes there itself"""
        if self.first_setup_pending():
            self.panel.command('boot.va_done.val=0')
        self.panel.command('j0.val=%d' % BOOT_BAR['handover'])
        self.panel.command('tm0.tim=%d' % BOOT_BAR['finish_ms'])
        self.panel.command('tm0.en=1')

    def moonraker_up(self):
        ev = getattr(self.mr, 'connected', None)
        return bool(ev is not None and ev.is_set())

    def boot_bar_overdue(self):
        """BOOT_WAIT_MAX gone without Moonraker -- but never while the display flash owns the screen (its notice,
        the upload itself)"""
        if getattr(self, 'fw_notice_on', False) or getattr(self, 'fw_flashing', False) or self.moonraker_up():
            return False
        return time.monotonic() - getattr(self, 'service_start', time.monotonic()) > BOOT_WAIT_MAX

    def boot_bar_klippy_overdue(self):
        """Moonraker is up, Klipper has not settled within KLIPPY_WAIT_MAX (or KLIPPY_WAIT_PACE x the learned start-up)
        since the bar started -- never while the display flash owns the screen"""
        if getattr(self, 'fw_notice_on', False) or getattr(self, 'fw_flashing', False) or not self.moonraker_up():
            return False
        if self.klippy in KLIPPY_SETTLED:
            return False
        bar = self.boot_bar
        expected = max(5.0, float(self.settings.get('boot_secs', BOOT_BAR['expected'])))
        wait = max(KLIPPY_WAIT_MAX, KLIPPY_WAIT_PACE * expected)
        return time.monotonic() - bar.get('host_start', bar['since']) > wait

    def boot_bar_timeout(self, why='no Moonraker after %d s' % BOOT_WAIT_MAX):
        """leave the loading screen without Moonraker or Klipper, the panel's own way (tm0: home, or its setup). No
        beep now -- the printer is not usable yet; the chime comes once when Klipper is (subscribe), the macro sounds
        once per Klipper start. Nothing is learned for the pace."""
        bar = self.boot_bar
        if bar['done']:
            return
        bar['done'] = True
        log.warning('%s: leaving the loading screen', why)
        self.restart_chime = True
        self.boot_bar_leave()

    def startup_beep(self):
        self.boot_beep = False
        if 'gcode_macro %s' % self.BOOT_BEEP not in (getattr(self, 'objects', None) or ()):
            return
        if not self.startup_beep_allowed():           # switched off in the sound popup (0.6.4)
            return
        self.spawn(self.startup_beep_send())

    async def startup_beep_send(self):
        try:
            await self.mr.call('printer.gcode.script', {'script': self.BOOT_BEEP}, timeout=10)
        except Exception as e:
            log.info('startup beep: %s', e)

    def boot_bar_pace(self, elapsed):
        """where the bar should be after `elapsed` s: steady over the expected start-up time (the last boot's,
        learned), never past the cap, never below the stage reached"""
        expected = max(5.0, float(self.settings.get('boot_secs', BOOT_BAR['expected'])))
        by_time = BOOT_BAR['host'] + (BOOT_BAR['cap'] - BOOT_BAR['host']) * min(1.0, elapsed / expected)
        return max(self.boot_bar['target'], min(BOOT_BAR['cap'], by_time))

    async def boot_bar_loop(self):
        bar = self.boot_bar
        while not bar['done'] and self.panel.current_page == 'boot':
            if self.klippy in ('shutdown', 'error'):     # Klipper stopped while the bar ran: do not hold the panel
                self.boot_bar_done()
                return
            if self.boot_bar_overdue():
                self.boot_bar_timeout()
                return
            if self.boot_bar_klippy_overdue():
                # Home shows the Klipper pill, System (USB update, console) and the first-run setup work without it
                self.boot_bar_timeout('Klipper not ready (%s) although Moonraker answers' % self.klippy)
                return
            goal = self.boot_bar_pace(time.monotonic() - bar['since'])
            if bar['val'] < goal:
                bar['val'] = min(goal, bar['val'] + max(0.5, (goal - bar['val']) / 3))
            self.panel.set('boot.j0.val', int(bar['val']))
            await self.sleep(BOOT_BAR['tick'])
