# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Desired-state renderer for the panel (components and pages as the panel firmware defines them).

The bridge never "draws". It declares what a component should show (`set`, `vis`), and `Panel`
decides when the command can actually reach the panel:

* global components (vscope global) can be written from any page, any time
* page-local components only exist while their page is shown; writes for another page are kept
  and flushed when that page appears (the panel re-initialises local components on every page entry,
  so the cache for them is dropped on each entry)
* identical values are never sent twice (the UART is the bottleneck: 115200 baud ~ 11 KB/s)

The current page is learned from `sendme` answers (0x66) and from our own `page` commands.
"""
import asyncio
import time
import logging
import re

from . import mosaic, tjc

log = logging.getLogger('arcoscreen.panel')
LOST_REST = 10.0         # s: a page is not drawn again more often than this for lost commands
DRAW = ('fill ', 'line ', 'cirs ', 'xstr ', 'ref ')     # host drawings (model preview, graphs): sent without the pace pause
LINE = 11520.0               # bytes a second the panel takes (115200 baud)
AHEAD = 0.012                # s of commands handed to the serial port ahead of the line
COMING_MAX = 1.5             # s the panel has to report a page the host opened; other reports until then are older


class Raw(str):
    """a value sent as it is, not quoted: another attribute or a picture of the page, e.g. Raw('b_st2.picc2')"""


class Tracked(str):
    """a command whose sender wants to know when it goes out: the writer calls on_send() right before it writes it
    (a `get`: its answer can only come after that); dropped=True before then and it is never written (a question
    given up while it still waited in the queue)"""
    on_send = None
    dropped = False


class Paced(str):
    """a command the panel is busy with for a while (a page change, a full-screen fill, a text): the writer waits
    `rest` seconds behind it. Its input buffer holds 4 KB, 0.36 s at 115200 baud, and what does not fit is lost.
    Sent as it is, never translated. dropped=True before it goes out: never written"""
    rest = 0.0
    dropped = False

    def __new__(cls, cmd, rest):
        self = super().__new__(cls, cmd)
        self.rest = rest
        return self


class Packed(str):
    """a command pack() has placed already"""


RE_CHOICE = re.compile(r'(c_fk|c_dr)=(\d+)$')
RE_CLICK = re.compile(r'click (m_\w+),1$')
RE_SET = re.compile(r'(\w+\.)?\w+\.\w+=')
MORE = {'c_fk': 'c_f%d', 'c_dr': 'c_d%d'}     # where the panel looks for the next drawing of the same click
AT_ONCE = 8


def pack(cmds):
    """Several stored drawings with one click (display 0.7.7 and newer). A click whose code draws waits for the next
    picture of the panel, 16.7 ms: eight of them on the start page and the filament page came up one after the other.
    Grounds of keys go together, then the components on them, then their symbols; values pass, a drawing of any other kind
    keeps its place between what came before and what comes after it."""
    out, hot, grounds, comps, tops, wait = [], None, [], [], [], False

    def clicks(var, spot, codes):
        for i in range(0, len(codes), AT_ONCE):
            first, more = codes[i], codes[i + 1:i + AT_ONCE]
            out.extend(Packed('%s=%d' % (MORE[var] % (k + 1), n)) for k, n in enumerate(more))
            out.extend((Packed('%s=%d' % (var, first)), Packed('click %s,1' % spot)))

    def flush():
        nonlocal hot, grounds, comps, tops, wait
        if hot:
            clicks(*hot, grounds)
            out.extend(comps)
            if wait:
                out.append('doevents')
            clicks(*hot, tops)
        hot, grounds, comps, tops, wait = None, [], [], [], False

    i = 0
    while i < len(cmds):
        cmd = cmds[i]
        plain = type(cmd) is str
        a = plain and RE_CHOICE.match(cmd)
        b = a and i + 1 < len(cmds) and type(cmds[i + 1]) is str and RE_CLICK.match(cmds[i + 1])
        if b:
            here = (a.group(1), b.group(1))
            if hot and hot != here:
                flush()
            hot = here
            n = int(a.group(2))
            (tops if here[0] == 'c_fk' and 200 <= n < 400 else grounds).append(n)
            i += 2
            continue
        i += 1
        if hot and plain and (cmd.startswith('ref ') or cmd.startswith('vis ') and cmd.endswith(',1')):
            if cmd in comps:
                comps.remove(cmd)
            comps.append(cmd)
        elif hot and cmd == 'doevents':
            wait = True
        elif hot and plain and RE_SET.match(cmd):
            out.append(cmd)
        else:
            flush()
            out.append(cmd)
    flush()
    return out


class Panel(object):
    packs = None             # callable: does the display take several drawings with one click?
    coming_max = COMING_MAX

    def __init__(self, write, objects, pages, pace=0.002):
        """write: callable(bytes) that sends to the UART (may block briefly)
        objects: {page: {obj: (id, type[, 'global'])}}  pages: {page: index}"""
        self._write = write
        self.objects = objects
        self.pages = pages
        self.page_by_index = {v: k for k, v in pages.items()}
        self.pace = pace
        self.current_page = None
        self.coming = None       # (page, until): commanded by the host, not reported by the panel yet
        self.store = mosaic.Store()                  # texts of pictures the panel keeps
        self.lost_at = -LOST_REST
        self.due = 0             # reports of the page shown that are on their way and say nothing new
        self.desired = {}        # (page, obj, attr) -> literal       attr 'vis' for visibility
        self.sent = {}           # same key -> literal last sent and still valid on the panel
        self.queue = asyncio.Queue()
        self.sent_count = 0
        self._asked = None
        self.unknown = set()
        self.on_enter = None     # callback(page) after a page change was detected or commanded
        self.fitter = None       # textfit.Fitter: line breaks and font for texts (our own panel)
        self.on_fresh = None     # callback() before the values of a page are sent: it shows what its own code painted
        self.translator = None   # callable(command, page) -> [commands]: a design with pages of its own (ownlook)

    # ------------------------------------------------------------------ helpers
    def is_global(self, page, obj):
        meta = self.objects.get(page, {}).get(obj)
        return bool(meta and len(meta) > 2 and meta[2] == 'global')

    def exists(self, page, obj):
        return obj in self.objects.get(page, {})

    @staticmethod
    def literal(value):
        if isinstance(value, bool):
            return '1' if value else '0'
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return str(int(round(value)))
        if isinstance(value, Raw):
            return str(value)
        return tjc.quote(value)

    def _deliverable(self, page, obj, attr):
        if attr == 'vis':
            return page == self.current_page
        return self.is_global(page, obj) or page == self.current_page

    def _command(self, page, obj, attr, lit):
        if attr == 'vis':
            return 'vis %s,%s' % (obj, lit)
        if self.is_global(page, obj) or page != self.current_page:
            return '%s.%s.%s=%s' % (page, obj, attr, lit)
        return '%s.%s=%s' % (obj, attr, lit)

    def _emit(self, cmd):
        if self.translator and not isinstance(cmd, (Tracked, Paced)):       # a Tracked one: when it is written, see run_writer
            cmds = self.translator(cmd, self.current_page)
        else:
            cmds = [cmd]
        for cmd in cmds:
            log.debug('panel <- %s', cmd)
            self.queue.put_nowait(cmd)

    def _push(self, key):
        lit = self.desired[key]
        if self.sent.get(key) == lit:
            return
        page, obj, attr = key
        if not self._deliverable(page, obj, attr):
            return
        self.sent[key] = lit
        self._emit(self._command(page, obj, attr, lit))

    # ------------------------------------------------------------------ public API
    def set(self, target, value):
        """target 'page.obj.attr'. Value int/str. Unknown components are refused once and logged."""
        page, obj, attr = target.split('.', 2)
        if not self.exists(page, obj):
            if target not in self.unknown:
                self.unknown.add(target)
                log.warning('component %s.%s not in the panel firmware - ignored', page, obj)
            return
        if attr == 'txt' and self.fitter and isinstance(value, str) and not isinstance(value, Raw):
            cur = self.desired.get((page, obj, 'font'))
            value, font = self.fitter.prepare(page, obj, value, int(cur) if cur and cur.isdigit() else None)
            if font is not None:
                self.desired[(page, obj, 'font')] = str(font)
                self._push((page, obj, 'font'))
        key = (page, obj, attr)
        self.desired[key] = self.literal(value)
        self._push(key)

    def forget(self, target):
        """stop holding a value ('page.obj.attr'): from the next page entry on the panel shows its own again (what
        the page's preinit sets). For a text the fitted font goes too. A value only overwritten by set() would be
        pushed again on every entry -- the "running" label of a calibrate tile stayed after the job (2026-11-18)"""
        page, obj, attr = target.split('.', 2)
        for key in [(page, obj, attr)] + ([(page, obj, 'font')] if attr == 'txt' else []):
            self.desired.pop(key, None)
            self.sent.pop(key, None)

    def vis(self, page, obj, on):
        if not self.exists(page, obj):
            return
        key = (page, obj, 'vis')
        self.desired[key] = '1' if on else '0'
        self._push(key)

    def command(self, cmd):
        """raw command (no state tracking), e.g. 'sendme', 'bkcmd=0'"""
        if cmd.startswith('page '):
            self.coming = None               # a page the panel itself names: whatever it reports now is right
        elif cmd == 'sendme':
            self.due += 1
        elif isinstance(cmd, mosaic.Put):
            self.store.wrote(cmd)
        self._emit(cmd)

    def send_now(self, cmd):
        """write one command at once, past the queue -- for the last words at shutdown, when the writer task is
        about to be cancelled and anything still queued would never reach the panel"""
        log.debug('panel <- %s (now)', cmd)
        try:
            for c in self.translator(cmd, self.current_page) if self.translator else [cmd]:
                self._write(tjc.encode(c))
        except Exception as e:
            log.error('write failed (%s): %s', e, cmd)

    def goto(self, page):
        if page not in self.pages:
            log.warning('page %s not in the panel firmware', page)
            return
        self._emit('page %s' % page)
        self.coming = (page, time.monotonic() + self.coming_max)
        self.due = self.due + 1 if page == self.current_page else 1
        self._entered(page)

    def page_detected(self, index):
        page = self.page_by_index.get(index)
        if page is None:
            log.debug('unknown page index %s', index)
            return
        if self.coming and page != self.coming[0] and time.monotonic() < self.coming[1]:
            self.stale_page(page)
            return
        self.coming = None
        if page == self.current_page and self.due:
            self.due -= 1
        elif page != self.current_page or page != 'kbd':
            # the page shown reports although nobody asked: a key opened it once more (Home on the start page), and the
            # panel painted it empty. The keyboard does so for each of its layers and keeps its text
            self.due = 0
            self._entered(page)

    def page_named(self, page):
        """an event only this page sends when it opens (@move:open). It arrives ahead of the page's own number, which
        page_detected waits for: what a page draws when it opens was skipped, because the host still took the page
        before it for the one shown (no head on the map of the Move page until the first move, 2026-12-27)"""
        if self.coming and page != self.coming[0] and time.monotonic() < self.coming[1]:
            return                           # opened before our `page` command: not the one shown for long
        if page in self.pages:
            self.coming = None
            if page != self.current_page or not self.due:
                self.due = 1
                self._entered(page)

    def stale_page(self, page):
        """the panel reported a page it was on before it got our `page` command (a key of its own opened it, and its
        event came ahead of its page report). Taken for true, the host drew the start page's spools over the dialog it
        had just opened (test printer, 2026-12-26). Should the report of our page never come, the panel is asked."""
        log.info('page report %s from before page %s: ignored', page, self.coming[0])
        coming = self.coming
        if coming == self._asked:
            return
        self._asked = coming

        def ask():
            if self.coming == coming:
                self.coming = None
                self.command('sendme')
        asyncio.get_event_loop().call_later(max(0.0, coming[1] - time.monotonic()), ask)

    def _entered(self, page):
        log.info('page -> %s', page)
        self.current_page = page
        if self.on_fresh:                    # most pages the panel opens itself: no `page` command tells the design
            self.on_fresh()
        # the panel re-initialises page-local components on entry: forget what we sent for them
        # A global one keeps its values -- but not those the page's own code sets when it opens: the size of the large
        # numbers, and on `tune` the texts, which it empties (speed, flow and fan were blank from the second visit on)
        for key in [k for k in self.sent if k[0] == page and (k[2] in ('vis', 'font') or not self.is_global(k[0], k[1])
                                                              or (page == 'tune' and k[2] == 'txt'))]:
            del self.sent[key]
        for key in [k for k in self.desired if k[0] == page]:
            self._push(key)
        if self.on_enter:
            self.on_enter(page)

    def drop(self, page):
        """forget what we want on a page (a host dialog was answered: the panel's own use of that page must not get
        our old texts flushed into it)"""
        for key in [k for k in self.desired if k[0] == page]:
            del self.desired[key]
        for key in [k for k in self.sent if k[0] == page]:
            del self.sent[key]

    def lost(self):
        """the panel's serial buffer ran over: commands are missing, and nobody knows which. The page gets all of its
        values and drawings once more, a picture in the store is written anew"""
        now = time.monotonic()
        log.warning('the display lost commands (its serial buffer was full)')
        self.sent.clear()
        self.store.forget()
        if self.current_page and now - self.lost_at > LOST_REST:
            self.lost_at = now
            self._entered(self.current_page)

    def forget_all(self):
        """panel rebooted / reconnected: nothing we sent is known to be there any more"""
        self.sent.clear()
        self.store.forget()
        self.current_page = None
        self.coming = None
        self.due = 0

    # ------------------------------------------------------------------ writer task
    async def run_writer(self):
        loop = asyncio.get_event_loop()
        free = 0.0                       # when the line is through with everything written so far
        while True:
            cmd = await self.queue.get()
            if getattr(cmd, 'dropped', False):
                continue
            if type(cmd) is str and RE_CHOICE.match(cmd) and self.packs and self.packs():
                # what one refresh of a page sends lies in the queue as a whole: look at all of it
                burst = [cmd]
                while not self.queue.empty():
                    burst.append(self.queue.get_nowait())
                burst = pack(burst)
                cmd = burst[0]
                for c in burst[1:]:
                    self.queue.put_nowait(c)
            data = b''
            on_send = getattr(cmd, 'on_send', None)
            if on_send:
                try:
                    on_send()
                except Exception as e:
                    log.error('on_send failed (%s): %s', e, cmd)
            # encode inside the try (2026-12-14): anything it raises costs this one command, never the writer task
            # -- the writer shares one gather with Moonraker and the poll loop, and its end was the service's end
            try:
                if self.translator and isinstance(cmd, Tracked):      # a question: only names change in it
                    data = tjc.encode(self.translator(cmd, self.current_page)[0])
                else:
                    data = tjc.encode(cmd)
                self._write(data)        # into the port's own buffer (4 KB), which AHEAD keeps nearly empty: no wait
                self.sent_count += 1
            except Exception as e:          # serial gone: keep running, the transport reconnects
                log.error('write failed (%s): %s', e, cmd)
            if getattr(cmd, 'rest', 0):
                await asyncio.sleep(cmd.rest)
            elif self.pace:
                # The line is kept busy without a gap: a rest behind every single command cost the printer 1.3 to 3.9 ms
                # each, on some pages longer than the transfer itself (2026-12-27). A value still gets its `pace` at least,
                # drawing commands are cheap for the panel and take only their time on the line.
                now = loop.time()
                free = max(free, now) + max(len(data) / LINE, 0.0 if cmd.startswith(DRAW) else self.pace)
                if free - now > AHEAD:
                    await asyncio.sleep(free - now - AHEAD / 2)
