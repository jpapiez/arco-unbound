# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Start:  python3 -m arcoscreen [--port /dev/ttyS1] [--baud 115200] [--moonraker ~/printer_data/comms/moonraker.sock]
        python3 -m arcoscreen --dry-run      (no UART: prints every panel command instead)

Only ONE process may own the panel UART (the systemd user service `arcoscreen` does).
"""
import argparse
import asyncio
import logging
import logging.handlers
import os
import sys
import threading

from . import own_hmi, tjc             # noqa: E402
from .light import Light               # noqa: E402
from .moonraker import Moonraker       # noqa: E402
from .ownfirmware import wait_panel_lock   # noqa: E402
from .ownpanel import OwnScreen        # noqa: E402
from .panel import Panel               # noqa: E402

log = logging.getLogger('arcoscreen')


REOPEN_DELAY = 2.0          # s after a read error before the UART is opened again (and between further tries)


class SerialLink(object):
    """the panel UART; close() / open() hand it over for a display update (tftflash) and take it back. A read error
    closes it and opens it again after REOPEN_DELAY: the reader thread ended for good and the touch was dead until
    the service restarted (audit 2026-11-26). Not while it is handed over (close())."""

    def __init__(self, port, baud, on_bytes, loop):
        self.port, self.baud, self.on_bytes, self.loop = port, baud, on_bytes, loop
        self.ser = None
        self.wanted = False        # True between open() and close(): a lost port is opened again
        self.on_reopen = None      # called after a lost port is open again: what was written meanwhile is gone
        self.open()

    def open(self):
        import serial   # pyserial (present in the klippy / moonraker envs)
        ser = serial.Serial(self.port, self.baud, timeout=0.1)
        self.ser = ser
        self.wanted = True
        threading.Thread(target=self._reader, args=(ser,), name='tjc-reader', daemon=True).start()

    def _reader(self, ser):
        while self.ser is ser:
            try:
                # the first byte ends the wait, then what came with it. read(256) sat out its 0.1 s on every message of
                # the panel: each key and each page that opened was answered up to 0.1 s late (2026-12-27)
                data = ser.read(1)
                if data:
                    data += ser.read(ser.in_waiting)
            except Exception as e:
                if self.ser is ser:
                    log.error('serial read failed: %s -- opening the port again', e)
                    self.loop.call_soon_threadsafe(self._lost, ser)
                return
            if data:
                self.loop.call_soon_threadsafe(self.on_bytes, data)

    def _lost(self, ser):
        if self.ser is not ser:                  # handed over or opened again meanwhile
            return
        self.ser = None
        try:
            ser.close()
        except Exception:
            pass
        self.loop.call_later(REOPEN_DELAY, self._reopen)

    def _reopen(self):
        if self.ser is not None or not self.wanted:
            return
        try:
            self.open()
            log.warning('serial port %s open again', self.port)
        except Exception as e:
            log.error('serial port %s: %s -- trying again', self.port, e)
            self.loop.call_later(REOPEN_DELAY, self._reopen)
            return
        if self.on_reopen:
            # write() dropped what came while the port was shut, but the panel model took it as sent (values, a
            # page change): the host forgets that and asks the panel which page it shows (review 2026-11-27)
            try:
                self.on_reopen()
            except Exception as e:
                log.error('serial port %s: after opening again: %r', self.port, e)

    def close(self):
        self.wanted = False
        ser, self.ser = self.ser, None
        if ser:
            ser.close()

    def write(self, data):
        if self.ser is not None:
            self.ser.write(data)


def open_serial(port, baud, on_bytes, loop):
    return SerialLink(port, baud, on_bytes, loop).write


BOOT_TIMER_MS = 1200        # the boot page's tm0 adds 2 % per tick: 60 s to full while no host is there


def system_stopping():
        """True while systemd shuts the machine down (reboot, power off), not when only arcoscreen is restarted"""
        import subprocess
        try:
            out = subprocess.run(['systemctl', 'is-system-running'], capture_output=True, text=True, timeout=2).stdout
        except Exception:
            return False
        return out.strip() == 'stopping'


LOG_ENV = 'ARCOSCREEN_LOG'   # set by system/arcoscreen.service: the log file this process rotates itself
LOG_MAX_BYTES = 1024 * 1024  # live file; with LOG_BACKUPS old ones at most about 4 MB on the eMMC in all
LOG_BACKUPS = 3
LOG_FORMAT = '%(asctime)s %(name)s %(levelname)s %(message)s'


def cut_oversized(path, keep):
    """keep only the last `keep` bytes of a log that grew without bound before the rotation existed (up to
    2026-11-27 the unit appended stdout and stderr to it). Without this the first rollover would move the whole
    old file to .1, where it would stay for three more rotations."""
    try:
        if os.path.getsize(path) <= 2 * keep:
            return
        with open(path, 'rb') as f:
            f.seek(-keep, os.SEEK_END)
            tail = f.read()
        nl = tail.find(b'\n')
        if 0 <= nl < len(tail) - 1:
            tail = tail[nl + 1:]                       # start on a whole line
        with open(path, 'r+b') as f:
            f.write(tail)
            f.truncate()
    except OSError:
        pass


def setup_logging(verbose=False, path=None, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUPS):
    """the log goes to a file that rotates itself when `path` is given (the service), else to stderr. In the
    service stdout and stderr go to the journal: a traceback from before this point (an import error) and
    anything written straight to stderr land there, bounded by journald, never in an unbounded file
    (2026-11-27: a crash loop wrote a traceback every few seconds to the eMMC, without end)."""
    level = logging.DEBUG if verbose else logging.INFO
    if not path:
        logging.basicConfig(level=level, format=LOG_FORMAT)
        return None
    cut_oversized(path, max_bytes)
    try:
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups,
                                                       encoding='utf-8')
    except OSError as e:
        logging.basicConfig(level=level, format=LOG_FORMAT)
        log.error('log file %s: %s -- logging to stderr', path, e)
        return None
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(level)
    previous = sys.excepthook

    def excepthook(kind, value, tb):
        # the traceback of a crash goes into the log file as well, beside what led up to it
        if not issubclass(kind, KeyboardInterrupt):
            log.critical('arcoscreen crashed', exc_info=(kind, value, tb))
        previous(kind, value, tb)
    sys.excepthook = excepthook
    return handler


def main(argv=None):
    ap = argparse.ArgumentParser(prog='arcoscreen')
    ap.add_argument('--port', default='/dev/ttyS1')
    ap.add_argument('--baud', type=int, default=115200)
    ap.add_argument('--moonraker', default=os.path.expanduser('~/printer_data/comms/moonraker.sock'))
    ap.add_argument('--dry-run', action='store_true', help='do not open the UART or GPIO, print commands')
    ap.add_argument('--own', action='store_true', help=argparse.SUPPRESS)   # the only mode now; kept for old units
    ap.add_argument('-v', '--verbose', action='store_true')
    a = ap.parse_args(argv)
    setup_logging(a.verbose, None if a.dry_run else os.environ.get(LOG_ENV))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    parser = tjc.FrameParser()
    holder = {}

    def on_bytes(data):
        for f in parser.feed(data):
            log.debug('panel -> %s', f.hex)
            holder['app'].on_frame(f)

    link = lock = None
    if a.dry_run:
        write = lambda b: print('panel <-', b[:-3].decode('utf-8', 'replace'), flush=True)   # noqa: E731
    else:
        lock = wait_panel_lock(OwnScreen.PANEL_LOCK)   # first the lock, then the UART (a flash may hold it)
        link = SerialLink(a.port, a.baud, on_bytes, loop)
        write = link.write
    factory = lambda n, c: Moonraker(a.moonraker, n, c)   # noqa: E731
    panel = Panel(write, own_hmi.OBJECTS, own_hmi.PAGES)
    app = OwnScreen(panel, factory, Light(dry_run=True) if a.dry_run else None, uart=link, port=a.port)
    if link is not None:
        link.on_reopen = app.uart_back
    if lock is not None:
        app._panel_lock = lock                          # run() -> take_panel_lock keeps this one
    log.info('arcoscreen: own panel, %d pages', len(own_hmi.PAGES))
    holder['app'] = app
    main_task = loop.create_task(app.run())

    def shutdown():
        # hand the panel back awake, bright and without coordinate frames. Written at once, not queued: the writer
        # task is cancelled right after, and queued commands never reached the panel (2026-11-09: a panel left
        # asleep stayed black). While the whole system goes down (reboot, power off) the panel keeps its power and
        # would freeze on the last page, so it shows the boot animation instead (2026-11-09).
        if getattr(app, 'mdns', None):
            app.mdns.stop()                            # no avahi-publish left behind with an old address
        cmds = ['sleep=0', 'sendxy=0', 'dim=100']
        if system_stopping():
            # the boot page with its own timer slowed down: the bar creeps on by itself while the system restarts
            # (2 % every 1.2 s) and the next arcoscreen takes over where it stands; should none come, the panel
            # fills it within a minute and goes home by itself
            cmds += ['page boot', 'j0.val=0', 'tm0.tim=%d' % BOOT_TIMER_MS, 'tm0.en=1']
        for c in cmds:
            panel.send_now(c)
        main_task.cancel()

    try:
        import signal
        loop.add_signal_handler(signal.SIGTERM, shutdown)
    except (ImportError, NotImplementedError, AttributeError):
        pass                                    # Windows: no signal handlers on the event loop
    try:
        loop.run_until_complete(main_task)
    except KeyboardInterrupt:
        shutdown()
    except asyncio.CancelledError:
        pass
    log.info('arcoscreen: stopped')


if __name__ == '__main__':
    main()
