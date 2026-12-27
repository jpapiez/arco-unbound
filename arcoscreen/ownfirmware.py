# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Display firmware on our panel (mixin for ownpanel.OwnScreen): the panel lock, the version
check against firmware/display/VERSION, and flashing a .tft (tftflash.py).
"""
import asyncio
import logging
import math
import os
import time

from . import own_hmi
from .countries import LANGS
from .panel import Paced
from .settings import sync_dir

log = logging.getLogger('arcoscreen.ownfirmware')

# After an upload the flasher called good, the panel did not report the kit's version (fw_check_flashed). Shown on the
# panel when it answers with another version; a silent panel shows nothing, so the log and the console say it.
FW_MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'fw_other_b': ('Das Display meldet Version %s statt %s.', 'The display reports version %s instead of %s.',
                   '屏幕报告的版本为 %s，而不是 %s。', '螢幕回報的版本為 %s，而不是 %s。',
                   "L'écran indique la version %s au lieu de %s.", 'La pantalla indica la versión %s en lugar de %s.'),
    'fw_again_b': ('Beim nächsten Start wird es erneut versucht.', 'The next start tries again.',
                   '下次启动时将再次尝试。', '下次啟動時將再次嘗試。', 'Le prochain démarrage réessaiera.',
                   'El próximo arranque lo intentará de nuevo.'),
    'fw_menu_b': ('Bitte per SSH installieren: unbound → d', 'Please install it over SSH: unbound → d',
                  '请通过 SSH 安装：unbound → d', '請透過 SSH 安裝：unbound → d',
                  'Veuillez l\'installer par SSH : unbound → d', 'Instálalo por SSH: unbound → d'),
}

# Shown while a fresh install waits to flash the display (2026-11-13: "the user knows something is still
# coming"). The panel still runs its OLD firmware then -- factory, Unleashed or an older Unbound -- so only commands
# every TJC firmware knows: cls and xstr with font 0, plain ASCII (font 0 of a foreign firmware may lack umlauts).
# French and Spanish one line each, without accents for the same reason (2026-11-27: the notice can stand for up to
# FW_HOLD_MAX); the lines keep 45 px apart, the last box ends above the bottom edge.
# It goes on where the installer's last screen stood (2026-12-26: that screen stood still for three minutes and
# looked like a crash): the same logo, the same colours, the same bar in the same place, and a light that
# runs through the bar for as long as this service lives.
# last value: 0 = white, 1 = grey; only the English headline is white (2026-12-26)
FW_NOTICE = (('Preparing the display update', 126, 0),
             ('Please wait. Do not switch the printer off.', 230, 1),
             ('Display-Update wird vorbereitet', 275, 1),
             ('Bitte warten und den Drucker nicht ausschalten.', 320, 1),
             ("Mise a jour de l'ecran en preparation. Ne pas eteindre.", 365, 1),
             ('Preparando la actualizacion de la pantalla. No apagar.', 410, 1))
FW_NOTICE_H = 50                    # px of each xstr box
# colours and bar of the installer's screen (selfflash/initramfs/arco-emmc-flash: C_*, tft_bar); keep them the same
FW_COL = {'bg': 4359, 'fill': 19391, 'track': 10731, 'light': 42495, 'text': 65535, 'muted': 36119}
FW_BAR = (120, 186, 560, 32)        # x, y, w, h
FW_BAR_FROM, FW_BAR_TO = 30, 96     # percent: where the installer's bar ends on its own, and what this one never passes
FW_BAR_PACE = 70.0                  # s: the bar has done 63 % of its way after this long
FW_BAR_STEP = 0.4                   # s between two steps of the running light
FW_LIGHT = (28, 40)                 # px: step and width of the light
FW_ART = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'selfflash', 'initramfs',
                      'arco-tft-art.txt')   # the logo as `fill` commands, about 4 s at 115200 baud
# s of quiet behind the notice's slow commands. Sent without them, the panel lost whatever came while it still changed
# its page: texts cut in the middle, the logo in pieces (test printer, 2026-12-26). As in arco-emmc-flash.
FW_REST_PAGE, FW_REST_CLS, FW_REST_TEXT = 1.0, 1.0, 0.15
FW_BUSY_MAX = 45.0                  # s the installer's bar can keep the panel busy after the reboot (tft_selfbar: 40 s)
FW_FLUSH_MAX = 20.0                 # s the flash waits for drawings still on their way to the panel
UART_RETRY = 2.0                    # s between tries to open the panel UART again after an upload


def wait_panel_lock(path, sleep=None):
    """the panel lock BEFORE the UART is opened: while a flash script holds it (flashcli), arcoscreen waits instead
    of opening the port beside it -- its reader thread took the panel's answers away from the upload, and the
    writer wrote into it. -> the locked file (kept open while arcoscreen runs), None without flock"""
    import time
    try:
        import fcntl
    except ImportError:
        return None
    try:
        lock = open(path, 'a')
    except OSError as e:
        log.warning('panel lock %s: %s', path, e)
        return None
    waited = False
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if waited:
                log.warning('panel lock %s free again: taking the panel', path)
            return lock
        except BlockingIOError:
            if not waited:
                log.warning('panel lock %s is held (a display flash running?): waiting for it', path)
                waited = True
            (sleep or time.sleep)(1.0)
        except OSError as e:                         # flock not possible here: as before, go on without it
            log.warning('panel lock %s: %s', path, e)
            return lock


class FirmwareMixin:
    # The image ships the display firmware next to the code (firmware/display/arco-unbound.tft, version in VERSION).
    # On every start arcoscreen asks the panel for its HMI version (boot.va_ver). No answer means: the factory HMI
    # (it has no such variable), another firmware, a panel left in its update mode, or no panel at all.
    #   * a fresh install (first-setup) brings its display with it: flashed without asking (2026-11-10/13)
    #   * an interrupted flash of ours is resumed from the start (the state file says `running`)
    #   * otherwise the panel is NOT overwritten (2026-11-14, licence review: no silent overwrite of a
    #     firmware that is not ours): a dialog in Mainsail / Fluidd asks -- install it, leave this one alone
    #     (state `foreign`), or never ask (display-flash.never); the menu (unbound -> d) flashes it as well
    # A different Unbound version is only offered on the display, never during a print. display-flash.never stops
    # every automatic flash and every question; only the installer's display-flash.force and the menu still flash.
    FW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'firmware', 'display')
    FW_STATE = os.path.expanduser('~/.arco-unbound/display-flash.state')
    # automatic attempts in a row before it gives up (state `failed`). Every automatic start counts here: a flash
    # resumed after an interruption, a fresh install's and the installer's "install it anyway" (2026-11-30: that one
    # started from 0 each time and flashed on every start for good). A yes from the owner (the dialog, the display's
    # question) starts from 0 again.
    FW_MAX_AUTO = 3
    PANEL_LOCK = '/run/lock/arco-panel.lock'
    FW_MARKER = os.path.expanduser('~/.config/arcoscreen/display.version')   # what the panel carries (installer reads it)
    # A fresh install (2026-11-13): the image ships two markers next to the state file.
    #   display-flash.hold  the first start decides when the panel is flashed (Wi-Fi first when there is one, so SSH and
    #                       Mainsail work during the 20 minutes); arcoscreen waits until arco-firstrun removes it, at most
    #                       FW_HOLD_MAX, so a first start that hangs can never keep the display dark for good
    #   first-setup         until the first-run setup is done on the display: a different Unbound version is flashed
    #                       without asking, and once the firmware is settled the display opens the setup
    # display-flash.force comes from the installer ("matching display firmware already installed -- install anyway?"):
    # flash even when the panel reports the kit's own version.
    FW_HOLD_MAX = 1200
    FW_HOLD_STEP = 5
    # after an upload that failed (flash_tft): how long a panel that restarts needs before it answers, how long one
    # answer may take, and how often it is asked
    FW_PROBE_WAIT = 8.0
    FW_PROBE_TIMEOUT = 3.0
    FW_PROBE_TRIES = 2
    # after an upload the flasher called good (fw_check_flashed): the panel restarts into the new firmware; it is
    # asked every FW_VERIFY_STEP until it reports the kit's version, FW_VERIFY_MAX s in all at most
    FW_VERIFY_STEP = 4.0
    FW_VERIFY_MAX = 60.0
    FW_NEVER = 'display-flash.never'          # next to the state file: never flash or ask by itself
    DISPLAY_TRIGGER = 'arcoscreen-display '   # RESPOND PREFIX the dialog's buttons answer with
    FW_ASK = ('RESPOND TYPE=command MSG="action:prompt_begin Display firmware"\n'
              'RESPOND TYPE=command MSG="action:prompt_text The display does not run the Arco Unbound display firmware '
              '(another firmware, or none). It was left as it is. Install the Unbound display firmware now? '
              'It takes about 10 minutes. Do not switch the printer off meanwhile."\n'
              'RESPOND TYPE=command MSG="action:prompt_button Install it|RESPOND PREFIX=arcoscreen-display MSG=flash'
              '|primary"\n'
              'RESPOND TYPE=command MSG="action:prompt_button Leave this firmware alone|RESPOND '
              'PREFIX=arcoscreen-display MSG=keep|secondary"\n'
              'RESPOND TYPE=command MSG="action:prompt_footer_button Never ask again|RESPOND '
              'PREFIX=arcoscreen-display MSG=never|warning"\n'
              'RESPOND TYPE=command MSG="action:prompt_show"\n'
              'RESPOND MSG="arcoscreen: the display runs no Unbound firmware and was not overwritten -- install it '
              'from the dialog or with unbound -> d"')

    def fw_path(self, name):
        return os.path.join(os.path.dirname(self.FW_STATE), name)

    def take_panel_lock(self):
        """one writer on the panel UART: hold an flock for as long as arcoscreen runs (scripts take it too)"""
        if getattr(self, '_panel_lock', None) is not None:
            return                                   # taken before the UART was opened (__main__, wait_panel_lock)
        try:
            import fcntl
            self._panel_lock = open(self.PANEL_LOCK, 'a')
            fcntl.flock(self._panel_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError as e:
            log.warning('panel lock %s: %s (another writer?)', self.PANEL_LOCK, e)

    def fw_expected(self):
        tft = os.path.join(self.FW_DIR, 'arco-unbound.tft')
        try:
            with open(os.path.join(self.FW_DIR, 'VERSION')) as f:
                ver = f.read().strip()
        except OSError:
            ver = None
        return (tft, ver) if os.path.isfile(tft) and ver else (None, None)

    def fw_state(self):
        try:
            with open(self.FW_STATE) as f:
                state, _, n = f.read().strip().partition(' ')
            return state, int(n or 0)
        except (OSError, ValueError):
            return None, 0

    def fw_set_state(self, state, attempts=0):
        try:
            os.makedirs(os.path.dirname(self.FW_STATE), exist_ok=True)
            with open(self.FW_STATE, 'w') as f:
                f.write('%s %d\n' % (state, attempts))
                f.flush()
                os.fsync(f.fileno())             # `done` lost in a power cut would flash the panel once more
            sync_dir(self.FW_STATE)
        except OSError as e:
            log.warning('display flash state: %s', e)

    def fw_restore_state(self, before):
        """put back what fw_state() returned earlier (no file then: none now)"""
        state, attempts = before
        if state:
            self.fw_set_state(state, attempts)
            return
        try:
            os.remove(self.FW_STATE)
        except OSError:
            pass

    async def ask_panel(self, expr, timeout=3.0):
        """the panel's answer to `get expr`, None when none came in time (one question at a time: OwnScreen.get)"""
        fut = asyncio.get_event_loop().create_future()

        def done(value):
            if not fut.done():
                fut.set_result(value)
        q = self.get(expr, done, timeout, none=lambda: done(None))
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self.ask_cancel(q)
            return None

    async def fw_wait_hold(self):
        """the first start of a fresh install says when (display-flash.hold); never longer than FW_HOLD_MAX"""
        hold, waited = self.fw_path('display-flash.hold'), 0
        while os.path.exists(hold) and waited < self.FW_HOLD_MAX:
            if not getattr(self, 'fw_notice_on', False) and os.path.exists(self.fw_path('display-flash.force')):
                # the installer's yes just came off the stick: say what comes
                self.fw_notice(await self.fw_page_change(getattr(self, 'panel_fw', None)))
            if waited == 0:
                log.info('display firmware: waiting for the first start to release it (%s)', hold)
            await self.sleep(self.FW_HOLD_STEP)
            waited += self.FW_HOLD_STEP
        if os.path.exists(hold):
            log.warning('display firmware: still held after %d s -- going on without the first start', waited)
        elif waited:
            log.info('display firmware: released after %d s', waited)

    def fw_marker(self, version):
        self.note_panel_fw(version)                  # also right after a flash: the panel now runs this version
        try:
            os.makedirs(os.path.dirname(self.FW_MARKER), exist_ok=True)
            with open(self.FW_MARKER, 'w') as f:
                f.write(version)
        except OSError as e:
            log.warning('display version marker: %s', e)

    # ------------------------------------------------------------------ "preparing the display update"
    # On the first start of a fresh install the panel's firmware is not known yet, and the factory one numbers its
    # pages differently: its empty page 6, which the installer drew on, is our Wi-Fi list. So the usual start (init_panel:
    # loading bar, `sendme`) painted our status pill over the installer's logo (test printer, 2026-12-26).
    # Until the panel has said which firmware it runs, nothing of our pages is drawn and nothing it reports is taken
    # for a page of ours.
    fw_unknown = False

    def fw_first_look(self):
        """start of the service: True when the panel has to be asked first (display-flash.hold, a fresh image)"""
        self.fw_unknown = os.path.exists(self.fw_path('display-flash.hold'))
        if self.fw_unknown:
            for c in ('sleep=0', 'bkcmd=0'):
                self.panel.command(c)
        return self.fw_unknown

    def fw_frame(self, frame):
        """True: a frame of a panel that shows none of our pages (firmware unknown, or the notice stands) is dealt with
        here. Answers to a question go their normal way."""
        if not (self.fw_unknown or getattr(self, 'fw_notice_on', False)):
            return False
        if frame.kind in ('string', 'number', 'invalid_variable'):
            return False
        restarted = frame.kind == 'ready' or (frame.kind == 'raw' and frame.raw == b'\x00\x00\x00')
        if not getattr(self, 'fw_notice_on', False):
            return not restarted
        if restarted or (frame.kind == 'page' and frame.page not in self.fw_quiet_pages()):
            log.info('display firmware: the panel changed its page under the notice -- drawn again')
            self.fw_notice()
        return True

    @staticmethod
    def fw_quiet_pages():
        return 6, own_hmi.PAGES['view']

    async def fw_page_change(self, version):
        """what brings the panel to a page without timers: nothing when it still stands on the one the installer drew
        on. On our firmware page 6 is the Wi-Fi list, and each of the two pages stood there with its keys for a second
        between the installer's screen and the notice (test printer, 2026-12-26). version: the panel's own answer."""
        ours = isinstance(version, str) and bool(version.strip())
        page = await self.ask_panel('dp')
        if page == (own_hmi.PAGES['view'] if ours else 6):
            return ()
        return ('page view',) if ours else ('page 6', 'page view')

    def fw_notice(self, pages=('page 6', 'page view')):
        """draw the notice over whatever the old firmware shows. First a page without timers -- `page 6` on the factory
        firmware, `page view` on ours, each unknown to or left again by the other (as in arco-emmc-flash; pages: only
        what fw_page_change found necessary) -- then its components hidden, so none of them can paint over the notice,
        and its touch off. All of it ends with the next page change. Not ref_stop: whether a panel still draws after
        it is not proven (2026-12-26)."""
        if not getattr(self, 'fw_notice_on', False):
            self.fw_notice_since = time.monotonic()
            self.fw_notice_on = True
            self.spawn(self.fw_notice_run())
        self.panel.current_page = None               # none of our pages: nothing is rendered into it
        self.fw_notice_page = None
        self.fw_light = None
        x, y, w, h = FW_BAR
        cmds = ['sleep=0', 'dim=100', *(Paced(p, FW_REST_PAGE) for p in pages),
                'tm0.en=0', 'tm_w.en=0', 'tsw 255,0', 'vis 255,0', Paced('cls %d' % FW_COL['bg'], FW_REST_CLS),
                Paced('fill 0,0,800,480,%d' % FW_COL['bg'], FW_REST_CLS), 'fill 320,116,160,2,%d' % FW_COL['track'],
                'fill %d,%d,%d,%d,%d' % (x, y, w, h, FW_COL['track'])]
        for text, ty, small in FW_NOTICE:
            cmds.append(Paced('xstr 20,%d,760,%d,0,%d,%d,1,1,1,"%s"'
                              % (ty, FW_NOTICE_H, FW_COL['muted'] if small else FW_COL['text'], FW_COL['bg'], text),
                              FW_REST_TEXT))
        cmds.append(self.fw_bar_fill())
        for c in getattr(self, 'fw_notice_cmds', ()):
            c.dropped = True                         # drawn again while the last drawing still waits: only the new one
        self.fw_notice_cmds = [c if isinstance(c, Paced) else Paced(c, 0.0) for c in cmds + self.fw_art()]
        for c in self.fw_notice_cmds:
            self.panel.command(c)

    @staticmethod
    def fw_art():
        """the logo, drawn at y < 116; without the file the notice stands without them"""
        try:
            with open(FW_ART, encoding='ascii') as f:
                return [ln.strip() for ln in f if ln.startswith('fill ')]
        except (OSError, ValueError) as e:
            log.warning('logo for the notice: %s', e)
            return []

    def fw_bar_px(self):
        """the bar's length: on from where the installer's bar ended, slower and slower, never full by itself"""
        t = max(0.0, time.monotonic() - getattr(self, 'fw_notice_since', time.monotonic()))
        pct = FW_BAR_FROM + (FW_BAR_TO - FW_BAR_FROM) * (1 - math.exp(-t / FW_BAR_PACE))
        return int(FW_BAR[2] * pct / 100)

    def fw_bar_fill(self, px=None):
        return 'fill %d,%d,%d,%d,%d' % (FW_BAR[0], FW_BAR[1], self.fw_bar_px() if px is None else px, FW_BAR[3],
                                       FW_COL['fill'])

    def fw_bar_step(self):
        """one step of the light through the filled part: what it left is filled again, the light drawn further on"""
        if self.panel.queue.qsize() > 20:
            return                                   # the logo is still on its way
        px, (step, width) = self.fw_bar_px(), FW_LIGHT
        at = -step if self.fw_light is None else self.fw_light
        at = at + step if at + step + width <= px else 0
        self.fw_light = at
        self.panel.command(self.fw_bar_fill(px))
        self.panel.command('fill %d,%d,%d,%d,%d' % (FW_BAR[0] + at, FW_BAR[1], width, FW_BAR[3], FW_COL['light']))

    async def fw_notice_run(self):
        # the real clock, not self.sleep: this is an animation, no step of the update
        while True:
            await asyncio.sleep(FW_BAR_STEP)
            if not getattr(self, 'fw_notice_on', False):
                return
            self.fw_bar_step()

    def fw_notice_tick(self):
        """poll loop: a page change (the old firmware's own code, the host's boot bar) painted over it: again"""
        if getattr(self, 'fw_notice_on', False) and self.panel.current_page != self.fw_notice_page:
            self.fw_notice()

    def fw_notice_clear(self):
        if getattr(self, 'fw_notice_on', False):
            self.fw_notice_on = False
            for c in ('tsw 255,1', 'page 0'):
                self.panel.command(c)
            self.panel.forget_all()

    async def display_firmware_check(self):
        try:
            await self.display_firmware_decide()
        finally:
            self.fw_notice_clear()               # no flash after all (the panel had it): back to its own pages
            if self.fw_unknown:                  # nothing set the panel up yet (no flash, or one it did not restart after)
                self.init_panel()
            self.fw_settled = True               # flashed, not needed, or given up: the setup may follow
            self.first_setup_check()
            self.mcu_after_first_start()

    def note_panel_fw(self, answer):
        """the version the panel reported (boot.va_ver): pages added later are used only from their version on
        (OwnScreen.panel_has)"""
        if isinstance(answer, str) and answer.strip():
            before = (self.free, self.old_machine)
            self.panel_fw = answer.strip()
            if (self.free, self.old_machine) != before:      # display 0.7.5: all pages in free colours (ownlook.py)
                self.look_changed()

    FW_ASK_AGAIN = 2.0                   # s until a restarted panel that said nothing is asked for its version again
    fw_ask_round = 0

    def fw_ask_version(self, tries=5, again=None):
        """the panel started again: which version does it run now? Its first answers can be lost to its restart, so it is
        asked a few times; the next restart begins a new round"""
        if again is None:
            self.fw_ask_round += 1
        elif again != self.fw_ask_round:
            return
        turn = self.fw_ask_round

        def silent():
            if tries > 1:
                asyncio.get_event_loop().call_later(self.FW_ASK_AGAIN, self.fw_ask_version, tries - 1, turn)
        self.get('boot.va_ver.txt', self.note_panel_fw, none=silent)

    FW_PRINT_STEP = 5.0                  # s between two looks at the print state (fw_wait_no_print)

    def fw_print_known(self):
        """is it known whether a print runs? Klipper ready: once print_stats came in (subscribe); Klipper starting,
        stopped or gone: no print runs; before Moonraker's first answer (klippy None): not known"""
        klippy = getattr(self, 'klippy', None)
        if klippy == 'ready':
            return 'state' in (self.state.get('print_stats') or {})
        return klippy in ('startup', 'shutdown', 'error', 'disconnected')

    FW_UNKNOWN_LIMIT = 60.0              # s a fresh install waits for Moonraker's first answer (fw_flash_when_free)

    async def fw_wait_no_print(self, unknown_limit=None):
        """back once it is known that no print runs or is paused -- never guessed. True: known at once.
        unknown_limit (s): how long an UNKNOWN state is waited for at most. Only for a fresh install, where no
        print can have been started yet and a Moonraker that never answers must not keep the panel on another
        firmware for good; a print that is known to run is waited for without a limit, always."""
        said, unknown = False, 0.0
        while not self.fw_print_known() or self.printing:
            if not self.fw_print_known():
                if unknown_limit is not None and unknown >= unknown_limit:
                    log.warning('display flash: no print state after %d s (no answer from Moonraker) -- going on',
                                unknown)
                    return False
                unknown += self.FW_PRINT_STEP
            if not said:
                said = True
                log.warning('display flash: %s', 'waiting for the print to end' if self.printing
                            else 'waiting for the print state')
            await self.sleep(self.FW_PRINT_STEP)
        return not said

    async def fw_flash_when_free(self, tft, want, attempts, anyway=False):
        """flash_firmware, but never into a print: the panel is gone for about ten minutes. The branches for a
        fresh install and for the installer's "install it anyway" decided before Moonraker had answered. After
        a wait the panel is asked again -- flashed another way meanwhile, nothing is left to do (anyway=True:
        the installer asked for it, so it is flashed whatever the panel says)."""
        if not await self.fw_wait_no_print(self.FW_UNKNOWN_LIMIT) and not anyway:
            have = await self.ask_panel('boot.va_ver.txt')
            self.note_panel_fw(have)
            if isinstance(have, str) and have.strip() == want:
                self.fw_set_state('done')
                self.fw_marker(want)
                return
        await self.flash_firmware(tft, attempts)

    def fw_auto_spent(self, state, attempts):
        """FW_MAX_AUTO automatic attempts in a row went wrong: none more by itself, only the owner's yes or the
        menu flash it now (the one counter for every automatic start, see FW_MAX_AUTO)"""
        if state in ('failed', 'running') and attempts >= self.FW_MAX_AUTO:
            log.error('display firmware: %d automatic attempts failed -- use the menu (unbound -> d)', attempts)
            return True
        return False

    async def display_firmware_decide(self):
        tft, want = self.fw_expected()
        if not tft:
            log.info('no display firmware in %s -- nothing to check', self.FW_DIR)
            return
        force = os.path.exists(self.fw_path('display-flash.force'))
        held = os.path.exists(self.fw_path('display-flash.hold'))      # only a fresh image ships it
        if held:
            # a fresh install waits for the first start (Wi-Fi first), which can take minutes: when the panel will
            # be flashed, say so at once instead of leaving the old firmware's screen standing
            await self.sleep(2.0)
            await self.ask_panel('dim', timeout=FW_BUSY_MAX)   # any firmware answers it, once the installer's bar is done
            early = await self.ask_panel('boot.va_ver.txt')
            self.note_panel_fw(early)
            if force or not (isinstance(early, str) and early.strip() == want):
                self.fw_notice(await self.fw_page_change(early))
            elif self.fw_unknown:
                self.init_panel()                    # our own firmware, this version: the usual start, late
        await self.fw_wait_hold()
        # the installer's "install it anyway" reaches us only DURING the hold: arco-firstrun turns the stick marker
        # into display-flash.force (apply-selfflash-seed.sh) long after this service started -- look again now
        # (seen on hardware, 2026-11-15: answered yes, the panel kept its firmware and went straight to the setup)
        force = force or os.path.exists(self.fw_path('display-flash.force'))
        fresh = held or os.path.exists(self.fw_path('first-setup'))
        state, attempts = self.fw_state()
        if os.path.exists(self.fw_path(self.FW_NEVER)) and not force:
            # switched off for good: no flash, no resume, no question, no offer -- only the installer's force and
            # the menu (unbound -> d) still flash
            await self.sleep(2.0)
            have = await self.ask_panel('boot.va_ver.txt')
            self.note_panel_fw(have)
            log.info('display firmware: automatic flashing switched off (%s), panel: %s', self.FW_NEVER, have)
            if isinstance(have, str) and have.strip() == want:
                self.fw_marker(want)
            return
        if state == 'running' and attempts >= self.FW_MAX_AUTO:
            log.error('display flash interrupted %d times -- use the menu (unbound -> d)', attempts)
            self.fw_set_state('failed', attempts)
            return
        if state == 'running':
            # this branch comes before Moonraker answered: a service restarted during a print flashed the panel
            # for ten minutes in the middle of it (review 2026-11-27) -- wait for the print state, then for its end
            if not await self.fw_wait_no_print():
                state, attempts = self.fw_state()
                if state != 'running':           # flashed another way meanwhile
                    return
            log.warning('the last display flash was interrupted or not confirmed by the panel -- flashing again')
            await self.flash_firmware(tft, attempts)
            return
        await self.sleep(2.0)                       # the panel answers once init_panel went through
        have = await self.ask_panel('boot.va_ver.txt')
        self.note_panel_fw(have)
        if force and self.fw_auto_spent(state, attempts):
            # the installer's request was tried FW_MAX_AUTO times: dropped, or a flash from the menu later would be
            # followed by one more ten-minute flash on the next start. What the panel reports decides below.
            try:
                os.remove(self.fw_path('display-flash.force'))
            except OSError:
                pass
            force = False
        if force:                                   # asked for in the installer: flash, whatever the panel says
            log.warning('display firmware: flashing %s again as asked in the installer (panel: %s)', want, have)
            await self.fw_flash_when_free(tft, want, attempts, anyway=True)
            return
        if state == 'foreign':
            # the owner flashed another firmware on purpose (flashcli with a foreign .tft, e.g. the factory one
            # before going back to Buster) -- never overwrite that automatically; the menu flashes Unbound again
            if isinstance(have, str) and have.strip() == want:
                self.fw_set_state('done')
            else:
                log.warning('display: a foreign firmware was flashed on purpose -- left alone (menu unbound -> d)')
            return
        if isinstance(have, str) and have.strip():
            have = have.strip()
            if have == want:
                if state != 'done':
                    self.fw_set_state('done')
                self.fw_marker(want)
                return
            log.info('display firmware %s, the kit ships %s', have, want)
            if fresh:                               # a fresh install: the kit's own display, no question
                if self.fw_auto_spent(state, attempts):
                    return
                log.warning('display firmware %s on a fresh install -- flashing %s', have, want)
                await self.fw_flash_when_free(tft, want, attempts)
                return
            if self.printing:
                return                              # asked again on the next start
            if self.update_waiting():
                # An update left steps for after its restart (update.py, "Continue the update?"), and the display is
                # usually one of them. The confirm page holds one question: asked here as well, the later of the two
                # replaced the earlier -- the display was flashed twice, or the saved steps (dropped before their
                # question) were gone and the AMS step with them (audit 2026-11-26). That question is the one that
                # stays; this one is asked again on the next start.
                log.info('display firmware %s, the kit ships %s -- not asked: an update waits to be continued',
                         have, want)
                return
            # guard: a print started while the question stood -- the panel must not go away for ten minutes then
            self.confirm(self.msg('hmi_upd_t'), self.msg('hmi_upd_b', have, want),
                         action=lambda: self.flash_firmware(tft, 0, ask=False), worm='idea',
                         guard=self.update_free)
            return
        if self.fw_auto_spent(state, attempts):
            return
        if not fresh:
            log.warning('the panel reports no Unbound display firmware -- left as it is, asking in Mainsail / Fluidd')
            self.fw_ask_pending = tft
            self.fw_ask_soon()
            return
        log.warning('the panel reports no Unbound display firmware on a fresh install -- flashing %s (%s)', want, tft)
        await self.fw_flash_when_free(tft, want, attempts)

    # ------------------------------------------------------------------ a firmware that is not ours: ask first
    def fw_ask_soon(self):
        """the question needs Klipper (it goes out as console lines); called again on klippy ready"""
        if getattr(self, 'fw_ask_pending', None) and not getattr(self, 'fw_asked', False) \
                and getattr(self, 'klippy', None) == 'ready':
            self.fw_asked = True
            self.spawn(self.fw_console(self.FW_ASK))

    async def fw_console(self, script):
        try:
            await self.mr.call('printer.gcode.script', {'script': script}, timeout=10)
        except Exception as e:                      # noqa: BLE001 -- no Klipper: the log line is all there is
            log.info('display firmware question: %s', e)

    def display_command(self, what):
        """the dialog's answer (RESPOND PREFIX=arcoscreen-display MSG=flash|keep|never)"""
        end = 'RESPOND TYPE=command MSG="action:prompt_end"\n'
        if what == 'flash':
            tft = self.fw_expected()[0]
            if not tft:
                return
            if self.printing:
                self.spawn(self.fw_console(end + 'RESPOND MSG="arcoscreen: not during a print -- the display is '
                                                  'installed when you choose it again after the print"'))
                return
            if self.mcu_flash_running():            # (2026-12-14) the MCU flash needs the panel for its questions
                self.spawn(self.fw_console(end + 'RESPOND MSG="arcoscreen: not during an MCU flash -- the display is '
                                                  'installed when you choose it again after the flash"'))
                return
            self.fw_ask_pending = None
            log.warning('display firmware: installing as chosen in the dialog')
            self.spawn(self.fw_console(end + 'RESPOND MSG="arcoscreen: installing the display firmware (about 10 '
                                              'minutes) -- do not switch the printer off"'))
            self.spawn(self.flash_firmware(tft, 0))
        elif what == 'keep':
            self.fw_ask_pending = None
            self.fw_set_state('foreign')
            log.warning('display firmware: the panel\'s own firmware is left alone, as chosen')
            self.spawn(self.fw_console(end + 'RESPOND MSG="arcoscreen: this display firmware is left alone '
                                              '(unbound -> d installs Unbound)"'))
        elif what == 'never':
            self.fw_ask_pending = None
            try:
                os.makedirs(os.path.dirname(self.FW_STATE), exist_ok=True)
                open(self.fw_path(self.FW_NEVER), 'w').close()
            except OSError as e:
                log.warning('display firmware: %s: %s', self.FW_NEVER, e)
            log.warning('display firmware: automatic flashing switched off, as chosen')
            self.spawn(self.fw_console(end + 'RESPOND MSG="arcoscreen: the display is never flashed or asked about '
                                              'by itself any more (unbound -> d switches it back on)"'))

    async def fw_flush(self):
        waited = 0.0
        while not self.panel.queue.empty() and waited < FW_FLUSH_MAX:
            await self.sleep(0.25)
            waited += 0.25
        await self.sleep(0.5)

    async def flash_firmware(self, tft, attempts, ask=False):
        # (2026-12-14) an MCU flash goes first: the closed UART would hide its questions for ten minutes. The automatic
        # starts (a fresh install, a repair after a restart of this service) wait for it to end instead of dropping
        # the display flash; the asked ones were refused at the tap already
        said = False
        while self.mcu_flash_running():
            if not said:
                said = True
                log.warning('display flash: waiting for the MCU flash to end')
            await self.sleep(self.FW_PRINT_STEP)
        self.fw_set_state('running', attempts + 1)
        if getattr(self, 'fw_notice_on', False):
            self.fw_notice_on = False                # from here the panel shows its own download screen
            self.panel.command(self.fw_bar_fill(FW_BAR[2]))
            await self.fw_flush()                    # the notice's commands out before the UART goes away
        self.fw_flashing = True                      # no Klipper question meanwhile (ownmcu.mcu_defer)
        # every way out clears the flag and takes the UART back (S13, 2026-11-27): a failed reopen outside this
        # left fw_flashing set and the touch dead until the service restarted
        try:
            try:
                if self.uart:
                    self.uart.close()
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, self.flasher, self.port, tft,
                                           lambda pct: log.info('display flash %d%%', pct))
            except Exception as e:
                log.error('display flash failed: %s', e)
                self.fw_set_state('failed', attempts + 1)
                return
            finally:
                self.fw_uart_open()
                self.panel.forget_all()             # the panel boots and sends 0x88 -> init_panel
            # The flasher's success is not the panel's word (audit 2026-11-30): it ended with `done`, the marker and
            # the installer's request gone while the panel stayed silent. Only the kit's version, reported by the
            # restarted panel, settles it; until then the state stays `running` and the request stays.
            want = self.fw_expected()[1]
            if not want:                            # nothing to compare with (VERSION gone meanwhile): as before
                log.info('display flash finished, the panel restarts')
                self.fw_set_state('done')
                return
            log.info('display flash finished, the panel restarts -- waiting for it to report %s', want)
            have = await self.fw_check_flashed(want)
            if have == want:
                log.info('display firmware %s confirmed by the panel', want)
                self.fw_set_state('done')
                self.fw_marker(want)
                try:
                    os.remove(self.fw_path('display-flash.force'))
                except OSError:
                    pass
                return
            self.fw_not_confirmed(want, have, attempts + 1)
        finally:
            self.fw_flashing = False

    async def fw_check_flashed(self, want):
        """after an upload the flasher called good: ask the restarting panel for its version until it reports `want`,
        FW_VERIFY_MAX s at most (its first answers can be lost to its restart, which ends every open question).
        -> what it reported last, None when it said nothing"""
        await self.sleep(self.FW_PROBE_WAIT)
        waited, have = self.FW_PROBE_WAIT, None
        while True:
            answer = await self.ask_panel('boot.va_ver.txt', timeout=self.FW_PROBE_TIMEOUT)
            if isinstance(answer, str) and answer.strip():
                have = answer.strip()
                self.note_panel_fw(have)
                if have == want:
                    return have
            waited += self.FW_PROBE_TIMEOUT
            if waited + self.FW_VERIFY_STEP > self.FW_VERIFY_MAX:
                return have
            await self.sleep(self.FW_VERIFY_STEP)
            waited += self.FW_VERIFY_STEP

    def fw_not_confirmed(self, want, have, attempts):
        """the upload went through, the panel did not report `want`. Silent: most likely half a firmware -- the state
        stays `running`, so the next start flashes again by itself (within FW_MAX_AUTO). Another version: `failed`;
        the next start goes the usual way for that version. Either way display-flash.force stays."""
        last = attempts >= self.FW_MAX_AUTO
        if have is None:
            self.fw_set_state('running', attempts)
            log.error('display flash: the panel did not report %s within %d s after the upload -- %s', want,
                      self.FW_VERIFY_MAX, 'use the menu (unbound -> d)' if last else 'the next start tries again')
            text = 'the display did not report the new firmware after the upload'
        else:
            self.fw_set_state('failed', attempts)
            log.error('display flash: the panel reports %s instead of %s after the upload -- %s', have, want,
                      'use the menu (unbound -> d)' if last else 'the next start tries again')
            self.confirm(self.msg('flash_fail_t'),
                         '%s\r%s' % (self.fw_msg('fw_other_b', have, want),
                                     self.fw_msg('fw_menu_b' if last else 'fw_again_b')),
                         yes=False, worm=True)
            text = 'the display reports %s instead of %s after the upload' % (have, want)
        if getattr(self, 'klippy', None) == 'ready':      # a silent panel shows nothing: Mainsail / Fluidd say it
            self.spawn(self.fw_console('RESPOND MSG="arcoscreen: %s -- %s"' % (
                text, 'install it with unbound -> d' if last else 'the next start tries again')))

    def fw_msg(self, key, *args):
        text = FW_MSG[key][LANGS.index(self.lang)]       # OwnScreen.lang is always one of LANGS
        return text % args if args else text

    def fw_uart_open(self):
        """the panel UART back after an upload. A port that does not open (the device busy for a moment, gone after
        the panel's restart) is tried again in the background until it does -- never an exception into the caller,
        which would leave the touch dead. True when it is open now."""
        if not self.uart:
            return True
        try:
            self.uart.open()
            return True
        except Exception as e:                       # noqa: BLE001 -- pyserial's errors, OSError
            log.error('panel UART did not open again after the upload: %s -- trying again', e)
            self.spawn(self.fw_uart_retry())
            return False

    async def fw_uart_retry(self):
        tries = 0
        while True:
            await self.sleep(UART_RETRY)
            tries += 1
            try:
                self.uart.open()
            except Exception as e:                   # noqa: BLE001
                if tries % 30 == 0:                  # once a minute in the log, not every try
                    log.error('panel UART still does not open: %s', e)
                continue
            log.warning('panel UART open again after %d tries', tries)
            # the panel's 0x88 after its restart may have come while the port was shut: set it up as after a lost port
            back = getattr(self, 'uart_back', None)
            if back:
                back()
            else:
                self.panel.forget_all()
            return

    async def flash_tft(self, path, upload_baud=None):
        """upload a .tft; upload_baud None: the flasher's own rate. True when the panel took it.

        The state file says `running` for as long as the upload takes, as in flash_firmware. Without it an upload
        cut off in the middle (power failure, the printer switched off, arcoscreen restarted) left a panel with
        half a firmware that answers nothing, the next start took the silence for a firmware that is not ours and
        only asked in Mainsail -- the display stayed dead (audit 2026-11-26). Marked, display_firmware_decide
        flashes the kit's own firmware again by itself. Attempts 0: this upload was asked for, the repair keeps
        its FW_MAX_AUTO automatic attempts."""
        # (2026-12-14) not while an MCU flash runs: the closed UART hides its questions ("press the buttons", "tap
        # RESET") for ten minutes, and it waits with Klipper stopped. The callers ask at the tap and at the Yes; this
        # is the last look before the UART goes away (an update step comes long after its Yes)
        if self.mcu_flash_refused():
            return False
        before = self.fw_state()
        self.fw_set_state('running', 0)
        self.confirm(self.msg('flash_t'), self.msg('flash_b'), buttons=False, worm=True)
        await self.sleep(1.0)                      # let the page reach the panel before the UART goes away
        if self.uart:
            self.uart.close()
        loop = asyncio.get_event_loop()
        flasher = self.flasher
        if upload_baud:
            flasher = lambda *a: self.flasher(*a, upload_baud=upload_baud)      # noqa: E731
        try:
            await loop.run_in_executor(None, flasher, self.port, path,
                                       lambda pct: log.info('display update %d%%', pct))
            log.info('display update finished, the panel restarts')
        except Exception as e:
            log.error('display update failed: %s', e)
            self.fw_uart_open()
            self.panel.forget_all()
            if await self.fw_panel_answers():
                self.fw_restore_state(before)      # it kept the firmware it had: nothing to repair
            else:
                log.error('the panel does not answer after the failed update -- the next start installs the '
                          'kit\'s display firmware (the state stays `running`)')
            # an owner's sentence where tftflash's English has one (update.FLASH_WHY), else the text as before
            text = getattr(self, 'update_flash_text', lambda err: None)(e)
            self.confirm(self.msg('flash_fail_t'), (text or str(e))[:200], yes=False, worm=True)
            return False
        # `foreign` stays: the owner said to leave another firmware alone, and a .tft flashed from the stick may
        # be exactly that. When it was the kit's own, the next start sees its version and sets `done` itself.
        self.fw_set_state('foreign' if before[0] == 'foreign' else 'done')
        self.fw_uart_open()
        self.panel.forget_all()                    # the panel boots and sends 0x88 -> init_panel
        return True

    async def fw_panel_answers(self):
        """after a failed upload: does the panel still run a firmware of ours? It may be restarting, so it gets
        FW_PROBE_WAIT first; a panel left in its upload mode or with half a firmware says nothing"""
        await self.sleep(self.FW_PROBE_WAIT)
        for _ in range(self.FW_PROBE_TRIES):
            have = await self.ask_panel('boot.va_ver.txt', timeout=self.FW_PROBE_TIMEOUT)
            if isinstance(have, str) and have.strip():
                self.note_panel_fw(have)
                return True
        return False

    # ------------------------------------------------------------------ first-run setup of a fresh install
    def first_setup_pending(self):
        """a fresh install whose first-run setup is still to come"""
        return os.path.exists(self.fw_path('first-setup')) and not self.settings.get('setup_done', False)

    def first_setup_quiet(self):
        """a new install: no screensaver until the owner picks one (2026-11-14); older printers keep 5 min"""
        if self.first_setup_pending() and self.settings.get('sleep') is None:
            self.settings.set('sleep', 0)

    def first_setup_check(self):
        """a fresh install shows the first-run setup on the display, once its firmware is settled and Home is up
        (2026-11-13): also with Wi-Fi from the stick, for language, country (Wi-Fi region) and time zone;
        the Wi-Fi page then shows the network already joined. The panel itself would go to Home: its own flag
        (EEPROM 4) can still say "done" from an earlier install, so the host clears it for this start only; "Done"
        on the Wi-Fi page writes it again (@setup:done)."""
        mark = self.fw_path('first-setup')
        if not getattr(self, 'fw_settled', False) or getattr(self, 'first_setup_shown', False):
            return
        if not os.path.exists(mark):
            return
        if self.settings.get('setup_done', False):          # set up before (settings restored): nothing to ask
            self.first_setup_done()
            return
        if self.panel.current_page != 'home':
            return
        self.first_setup_shown = True
        log.info('fresh install: opening the first-run setup on the display')
        self.first_setup_quiet()
        self.panel.command('boot.va_done.val=0')
        self.panel.command('boot.va_setup.val=1')
        self.panel.goto('setup')

    def first_setup_done(self):
        try:
            os.remove(self.fw_path('first-setup'))
        except OSError:
            pass
        try:                                         # the input shaper is offered once Klipper is ready and quiet
            open(self.fw_path('shaper-offer'), 'w').close()
        except OSError as e:
            log.warning('shaper offer marker: %s', e)
        self.mcu_after_first_start(install=True)
        self.shaper_offer_soon()

    def mcu_after_first_start(self, install=False):
        """Klipper trouble waits while a fresh install's first start runs (display flash, setup): ask now. On a
        fresh install from the factory system that is the MCU flash (2026-11-13: the MCUs after the display)"""
        if self.mcu_defer():
            return
        if install:
            # the first-run setup is done: a flash request the image ships is asked now (it waits for Klipper by
            # itself); older MCUs alone ask nothing (2026-11-14). A Klipper in error gets its dialog below.
            self.mcu_request_check_soon()
        if self.klippy in ('shutdown', 'error'):
            self.klippy_seen = None
            self.spawn(self.klippy_trouble())
        elif self.klippy != 'ready':
            # the state we hold may be from long ago (Klipper was still starting when we connected): ask Moonraker
            self.spawn(self.klippy_recheck())

    async def klippy_recheck(self):
        try:
            state = (await self.mr.call('server.info')).get('klippy_state')
        except Exception as e:
            log.warning('server.info: %s', e)
            return
        if state in ('shutdown', 'error'):
            self.klippy = state
            self.klippy_seen = None
            await self.klippy_trouble()
        elif state == 'ready':
            if self.klippy != 'ready':
                self.klippy = 'ready'
                self.klippy_back()
                self.spawn(self.subscribe())
        else:
            self.spawn(self.klippy_watch())          # still starting: keep looking until it is ready or fails
