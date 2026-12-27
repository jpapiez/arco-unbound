# arco_ams/link.py -- Arco Unbound
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE).
#
# Non-blocking serial link to one AMS unit, driven by Klipper's reactor.
#
# Design rule: nothing in here may block. The port is opened O_NONBLOCK, reads happen in a reactor fd callback,
# writes that do not go out at once are queued and flushed from a reactor timer. Opening, re-opening after a
# USB re-plug and closing all happen from a reactor timer as well -- re-initialising the port and dwelling
# inside the G-code command would stall the print and bump the print surface.
import errno
import logging
import os

from . import frames

try:
    import termios
    # termios.error derives from Exception, not OSError: tcgetattr/tcsetattr on a port that is vanishing
    # or is not a TTY raises it. It must not escape into the reactor timer (Klipper would shut down).
    TERMIOS_ERRORS = (termios.error,)
except ImportError:                     # no termios (Windows test runs)
    TERMIOS_ERRORS = ()

# what opening a port may raise; any of these leaves the port closed until the next RETRY
OPEN_ERRORS = (OSError, IOError, ValueError) + TERMIOS_ERRORS

log = logging.getLogger('arco_ams')

BAUD = 19200


class PosixPort(object):
    """/dev/ttyACM* opened raw, 8N1, non-blocking. Only used on the printer (needs termios)."""

    def __init__(self, path, baud=BAUD):
        import termios
        import tty
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(self.fd)
            attrs = termios.tcgetattr(self.fd)
            speed = getattr(termios, 'B%d' % baud)
            attrs[4] = attrs[5] = speed                    # ispeed, ospeed
            attrs[2] &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE | getattr(termios, 'CRTSCTS', 0))
            attrs[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except Exception:
            os.close(self.fd)
            raise

    def fileno(self):
        return self.fd

    def read(self, n):
        return os.read(self.fd, n)

    def write(self, data):
        return os.write(self.fd, data)

    def close(self):
        os.close(self.fd)


class SerialLink(object):
    """
    One AMS unit on one port. Callbacks:
      on_report(link, report, eventtime)   every decoded frame (frames.StreamParser dicts)
      on_state(link, is_open, reason)      port opened / closed
    """
    RETRY = 2.0          # seconds between "is the device there?" checks
    IDLE = 0.05          # quiet time that ends an unterminated line (frames.StreamParser.flush_idle)
    READ_SIZE = 4096

    def __init__(self, reactor, path, unit=0, baud=BAUD, on_report=None, on_state=None,
                 opener=PosixPort, exists=os.path.exists):
        self.reactor = reactor
        self.path = path
        self.unit = unit
        self.baud = baud
        self.on_report = on_report
        self.on_state = on_state
        self.opener = opener
        self.exists = exists
        self.parser = frames.StreamParser()
        self.port = None
        self.fd_handle = None
        self.enabled = False
        self.pending = bytearray()
        self.last_rx = None
        self.rx_bytes = self.tx_bytes = 0
        self.open_errors = 0
        self._timer = reactor.register_timer(self._tick)
        self._flush_timer = reactor.register_timer(self._flush)
        self._idle_timer = reactor.register_timer(self._idle)

    # -- lifecycle ---------------------------------------------------------------------------------------------
    @property
    def is_open(self):
        return self.port is not None

    def enable(self):
        """keep the port open from now on (re-opened after a re-plug)"""
        self.enabled = True
        self.reactor.update_timer(self._timer, self.reactor.NOW)

    def disable(self):
        self.enabled = False
        self.reactor.update_timer(self._timer, self.reactor.NEVER)
        self.close('disabled')

    def _tick(self, eventtime):
        if not self.enabled:
            return self.reactor.NEVER
        if self.port is None and self.exists(self.path):
            self._open()
        elif self.port is not None and not self.exists(self.path):
            self.close('device gone')
        return eventtime + self.RETRY

    def _open(self):
        try:
            self.port = self.opener(self.path, self.baud)
        except OPEN_ERRORS as e:
            self.open_errors += 1
            if self.open_errors in (1, 10) or self.open_errors % 100 == 0:
                log.warning('arco_ams: cannot open %s: %s', self.path, e)
            self.port = None
            return False
        self.open_errors = 0
        self.parser.reset()
        self.pending.clear()
        self.fd_handle = self.reactor.register_fd(self.port.fileno(), self._readable)
        log.info('arco_ams: %s open (unit %d)', self.path, self.unit + 1)
        if self.on_state:
            self.on_state(self, True, 'open')
        return True

    def close(self, reason='closed'):
        if self.port is None:
            return
        if self.fd_handle is not None:
            self.reactor.unregister_fd(self.fd_handle)
            self.fd_handle = None
        try:
            self.port.close()
        except OSError:
            pass
        self.port = None
        self.pending.clear()
        self.reactor.update_timer(self._flush_timer, self.reactor.NEVER)
        self.reactor.update_timer(self._idle_timer, self.reactor.NEVER)
        log.info('arco_ams: %s closed (%s)', self.path, reason)
        if self.on_state:
            self.on_state(self, False, reason)

    # -- receive -----------------------------------------------------------------------------------------------
    def _readable(self, eventtime):
        if self.port is None:
            return
        try:
            data = self.port.read(self.READ_SIZE)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                return
            self.close('read error: %s' % e)
            return
        if not data:
            self.close('end of file')          # USB device went away
            return
        self.rx_bytes += len(data)
        self.last_rx = eventtime
        self._deliver(self.parser.feed(data), eventtime)
        self.reactor.update_timer(self._idle_timer,
                                  eventtime + self.IDLE if self.parser.buf else self.reactor.NEVER)

    def _idle(self, eventtime):
        if self.port is not None:
            self._deliver(self.parser.flush_idle(), eventtime)
        return self.reactor.NEVER

    def _deliver(self, reports, eventtime):
        for report in reports:
            report['unit'] = self.unit + 1
            if self.on_report:
                self.on_report(self, report, eventtime)

    # -- send --------------------------------------------------------------------------------------------------
    def send(self, token):
        """queue one bare ASCII token (no terminator). Returns False when the port is closed."""
        if self.port is None:
            return False
        self.pending.extend(token.encode('ascii'))
        self._flush(self.reactor.monotonic())
        return True

    def _flush(self, eventtime):
        while self.pending and self.port is not None:
            try:
                n = self.port.write(bytes(self.pending))
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                    n = 0
                else:
                    self.close('write error: %s' % e)
                    return self.reactor.NEVER
            if not n:
                when = eventtime + 0.01
                self.reactor.update_timer(self._flush_timer, when)
                return when
            self.tx_bytes += n
            del self.pending[:n]
        return self.reactor.NEVER

    def stats(self):
        return {'path': self.path, 'open': self.is_open, 'rx': self.rx_bytes, 'tx': self.tx_bytes,
                'dropped': self.parser.dropped, 'pending': len(self.pending)}
