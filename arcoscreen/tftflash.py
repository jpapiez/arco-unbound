# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Write a TJC .tft to the Arco panel over its UART (/dev/ttyS1), for the display update from a USB stick.

The panel's serial upload protocol (proven on the
printer): probe "DRAKJHSUYDGBNCJHGJKSHBDN" + "connect" -> "comok ...", "whmi-wri <size>,<baud>,0", switch to the
upload baud rate, 0x05 ready, then 4096-byte blocks, each acknowledged with 0x05.

The caller must own the UART exclusively while this runs (arcoscreen closes its own serial port first).
An interrupted upload leaves the panel in its bootloader; flashing again (or the microSD way) recovers it.
Stdlib only; the serial part needs termios (Linux).
"""
import hashlib
import logging
import os
import select
import struct
import time

try:
    import termios
except ImportError:                 # Windows: inspect() still works, flash() does not
    termios = None

PROBE = b'DRAKJHSUYDGBNCJHGJKSHBDN'
TERM = b'\xff\xff\xff'
ACK = 0x05
BLOCK = 4096
PANEL_SIZE = (800, 480)

log = logging.getLogger('arcoscreen.tftflash')


class FlashError(Exception):
    pass


def inspect(path):
    """header check: magic 00 01 xx 'T', resolution at 0x0C, declared size at 0x3C must match the file"""
    size = os.path.getsize(path)
    with open(path, 'rb') as fh:
        head = fh.read(64)
    if len(head) < 64 or head[0:2] != b'\x00\x01' or head[3:4] != b'T':
        raise FlashError('not a TJC .tft file')
    width, height = struct.unpack_from('<HH', head, 0x0C)
    declared = struct.unpack_from('<I', head, 0x3C)[0]
    if declared != size:
        raise FlashError('file incomplete: header says %d bytes, file has %d' % (declared, size))
    if (width, height) != PANEL_SIZE and (height, width) != PANEL_SIZE:
        raise FlashError('wrong resolution %dx%d (panel is 800x480)' % (width, height))
    return {'size': size, 'width': width, 'height': height}


def _bauds():
    return {9600: termios.B9600, 115200: termios.B115200, 230400: termios.B230400, 460800: termios.B460800,
            921600: termios.B921600}


def _configure(fd, baud):
    attrs = termios.tcgetattr(fd)
    attrs[0] = attrs[1] = attrs[3] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[4] = attrs[5] = _bauds()[baud]
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def _read_for(fd, n, timeout):
    out, deadline = b'', time.time() + timeout
    while len(out) < n:
        left = deadline - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, n - len(out))
        if not chunk:
            break
        out += chunk
    return out


def _write_all(fd, data):
    view, sent = memoryview(data), 0
    while sent < len(data):
        n = os.write(fd, view[sent:])
        if n <= 0:
            raise FlashError('serial write returned %d' % n)
        sent += n
    try:
        termios.tcdrain(fd)
    except Exception:
        pass


def _read_ack(fd, timeout):
    """read up to 10 bytes like the printer does, then drain stragglers (one extra byte would shift every ack)"""
    buf, deadline = b'', time.time() + timeout
    while not buf:
        left = deadline - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        buf += os.read(fd, 10)
    while buf and select.select([fd], [], [], 0.02)[0]:
        extra = os.read(fd, 64)
        if not extra:
            break
        buf += extra
    return buf


def _send(fd, payload, addr=False):
    _write_all(fd, (b'\xff\xff' if addr else b'') + payload + TERM)


def _handshake(fd):
    for _ in range(3):
        termios.tcflush(fd, termios.TCIOFLUSH)
        os.write(fd, b'\x00')
        _send(fd, PROBE, addr=True)
        time.sleep(0.010)
        _send(fd, b'connect')
        time.sleep(0.154)
        _send(fd, b'connect', addr=True)
        time.sleep(0.154)
        answer = _read_for(fd, 2048, 1.0)
        i = answer.find(b'comok ')
        if i >= 0:
            return answer[i:].split(TERM)[0].decode('ascii', 'replace').strip()
        time.sleep(1)
    return None


SAFE_BAUD = 115200       # proven: needs no switch after the handshake, ~13 min for 9 MB
FAST_BAUD = 230400       # tried first (2026-11-15); 921600 froze the whole host twice and 460800 hung the
                         # panel (2026-11-09), so nothing above this
UPLOAD_BAUD = SAFE_BAUD  # what an explicit caller means by "the safe rate"
# Set BEFORE every fast upload and removed only when it went through: a fast upload that fails, or that a frozen host
# or a cut power interrupts, leaves it behind, and from then on this printer flashes at SAFE_BAUD only.
SAFE_MARK = os.path.expanduser('~/.arco-unbound/display-flash.safe-baud')
# The rates the panel may be listening at when the upload starts: its default, then the rates an aborted upload leaves
# it at. Only the short handshake goes out at each of them, never the file. The rates used for uploads now come
# first; 921600 / 460800 only find a panel an old aborted upload left there (audit 2026-11-26: a panel left at 230400
# got the handshake at 921600 and 460800 before its own rate).
PROBE_BAUDS = (115200, 9600, 230400, 921600, 460800)


def auto_baud():
    return SAFE_BAUD if os.path.exists(SAFE_MARK) else FAST_BAUD


def _mark_safe(on):
    try:
        if on:
            os.makedirs(os.path.dirname(SAFE_MARK), exist_ok=True)
            open(SAFE_MARK, 'w').close()
        elif os.path.exists(SAFE_MARK):
            os.remove(SAFE_MARK)
    except OSError as e:
        log.warning('%s: %s', SAFE_MARK, e)


def flash(port, path, progress=None, upload_baud=None):
    """flash `path` to the panel on `port`; progress(percent) is called every 5 %. Raises FlashError.
    upload_baud None: FAST_BAUD first and, when that fails, SAFE_BAUD at once and on this printer from then on."""
    if termios is None:
        raise FlashError('serial flashing needs Linux (termios)')
    if upload_baud:
        return _upload(port, path, progress, upload_baud)
    baud = auto_baud()
    if baud == SAFE_BAUD:
        return _upload(port, path, progress, SAFE_BAUD)
    _mark_safe(True)
    try:
        comok = _upload(port, path, progress, baud)
    except (FlashError, OSError) as e:
        log.warning('display upload at %d baud failed (%s) -- again at %d, and from now on', baud, e, SAFE_BAUD)
        return _upload(port, path, progress, SAFE_BAUD)
    _mark_safe(False)
    return comok


def _upload(port, path, progress, upload_baud):
    size = inspect(path)['size']
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    try:
        comok = None
        for baud in PROBE_BAUDS:                 # an aborted upload leaves the panel at the upload rate
            _configure(fd, baud)
            comok = _handshake(fd)
            if comok:
                break
        if not comok:
            raise FlashError('panel does not answer on any baud rate')
        _send(fd, b'delay=2500')
        time.sleep(1.5)
        _send(fd, b'\x00')
        _send(fd, ('whmi-wri %d,%d,0' % (size, upload_baud)).encode('ascii'))
        time.sleep(0.080)
        _configure(fd, upload_baud)
        for _ in range(3):
            answer = _read_ack(fd, 3.0)
            if answer and answer[0] == ACK:
                break
            termios.tcflush(fd, termios.TCIFLUSH)
            time.sleep(1)
        else:
            # Not "the display is unchanged" (2026-12-14): the upload command has gone out, so the panel may sit on its
            # upload screen until the next flash or a power-cycle; only its stored firmware is untouched.
            raise FlashError('panel not ready for the upload (no 0x05); nothing was written -- the panel may show its '
                             'upload screen until the next flash or a power-cycle')
        sent, shown = 0, -1
        with open(path, 'rb') as fh:
            while sent < size:
                block = fh.read(min(BLOCK, size - sent))
                if not block:
                    break
                _write_all(fd, block)
                answer = _read_ack(fd, 10.0)
                sent += len(block)
                if not answer or answer[0] != ACK:
                    raise FlashError('no ack at %d%% - flash again (the panel bootloader is intact)'
                                     % (sent * 100 // size))
                pct = sent * 100 // size
                if progress and pct != shown and pct % 5 == 0:
                    shown = pct
                    progress(pct)
        if sent != size:
            raise FlashError('only %d of %d bytes sent' % (sent, size))
        return comok
    finally:
        try:
            _configure(fd, 115200)
        except Exception:
            pass
        os.close(fd)


# ------------------------------------------------------------------ the kit's own firmware, the factory firmware
# Going back to Buster writes the factory display firmware, and the eMMC comes after it. inspect() looks at the header,
# the resolution and the length only, so a renamed copy of the kit's own .tft passed as "factory firmware" (audit
# 2026-11-30): the panel would have kept a firmware the Buster system cannot drive, found out only after the eMMC was
# overwritten. The kit knows its own firmware: the name it ships under, its bytes (firmware/display/arco-unbound.tft,
# version in VERSION) and the kit's name on its About page.
KIT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'firmware', 'display')
KIT_PREFIX = 'arco-unbound'
KIT_TEXT = b'Arco Unbound'


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def carries_kit_text(path):
    """the kit's name anywhere in the file (read in pieces that overlap by the length of the name)"""
    keep = len(KIT_TEXT) - 1
    tail = b''
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            if KIT_TEXT in tail + chunk:
                return True
            tail = chunk[-keep:]
    return False


def kit_firmware(path):
    """why `path` is the kit's own display firmware, None when nothing says so"""
    if os.path.basename(path).lower().startswith(KIT_PREFIX):
        return "it is named like the kit's display firmware"
    kit = os.path.join(KIT_DIR, 'arco-unbound.tft')
    try:
        if os.path.getsize(kit) == os.path.getsize(path) and file_sha256(kit) == file_sha256(path):
            try:
                with open(os.path.join(KIT_DIR, 'VERSION')) as fh:
                    ver = fh.read().strip()
            except OSError:
                ver = ''
            return "it is byte for byte the kit's display firmware%s" % (' ' + ver if ver else '')
    except OSError:
        pass
    if carries_kit_text(path):
        return 'it carries the name "Arco Unbound" of the kit\'s display firmware'
    return None


def factory_sum(path):
    """the factory firmware's checksum, where one is known: a <file>.sha256 beside it (the kit cannot ship that firmware,
    so it has no list of its own). True when it matched, None when there is none; another one raises FlashError."""
    side = path + '.sha256'
    if not os.path.isfile(side):
        return None
    with open(side, encoding='utf-8', errors='replace') as fh:
        want = next((l.split()[0].lower() for l in fh if l.strip() and not l.lstrip().startswith('#')), '')
    if len(want) != 64:
        raise FlashError('%s is not a sha256 line' % os.path.basename(side))
    if file_sha256(path) != want:
        raise FlashError('%s does not match %s (damaged, or another file?)'
                         % (os.path.basename(path), os.path.basename(side)))
    return True


# After a factory upload the flasher called good. The factory firmware's own identity cannot be read without its
# protocol, so two things are asked that need none: the kit's version question (`get boot.va_ver.txt`, which the kit's
# firmware answers with its version at SAFE_BAUD) must not be answered with a version, and the panel must answer the
# connect probe of the upload, which the panel itself answers whatever firmware runs. The kit's own check after a
# flash waits up to a minute for the restarted panel (ownfirmware FW_VERIFY_MAX); so does this one.
AFTER_WAIT = 8.0
AFTER_TRIES = 10
AFTER_STEP = 2.0
AFTER_TIMEOUT = 3.0


def text_answer(raw):
    """the text of a 0x70 answer among the frames in `raw`, None when there is none"""
    for frame in (raw or b'').split(TERM):
        frame = frame.lstrip(b'\x00')
        if frame[:1] == b'\x70':
            return frame[1:].decode('utf-8', 'replace').strip()
    return None


def _read_frame(fd, timeout):
    out, deadline = b'', time.time() + timeout
    while TERM not in out:
        left = deadline - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, 256)
        if not chunk:
            break
        out += chunk
    while out and select.select([fd], [], [], 0.05)[0]:      # what came right behind it
        chunk = os.read(fd, 256)
        if not chunk:
            break
        out += chunk
    return out


def ask(port, expr, baud=SAFE_BAUD, timeout=AFTER_TIMEOUT):
    """send `get <expr>` and return what came back within `timeout` (b'' when nothing)"""
    if termios is None:
        raise FlashError('serial access needs Linux (termios)')
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    try:
        _configure(fd, baud)
        termios.tcflush(fd, termios.TCIOFLUSH)
        _send(fd, ('get %s' % expr).encode('ascii'))
        return _read_frame(fd, timeout)
    finally:
        os.close(fd)


def alive(port):
    """the panel's answer to the connect probe at any of PROBE_BAUDS, None when it gives none"""
    if termios is None:
        raise FlashError('serial access needs Linux (termios)')
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    try:
        for baud in PROBE_BAUDS:
            _configure(fd, baud)
            comok = _handshake(fd)
            if comok:
                return comok
        return None
    finally:
        try:
            _configure(fd, SAFE_BAUD)
        except Exception:
            pass
        os.close(fd)


def after_factory_upload(port, sleep=time.sleep):
    """-> (ok, what was found) after the factory display firmware was uploaded"""
    sleep(AFTER_WAIT)
    for i in range(AFTER_TRIES):
        try:
            raw = ask(port, 'boot.va_ver.txt', SAFE_BAUD, AFTER_TIMEOUT)
        except OSError as e:
            log.warning('asking the panel: %s', e)
            raw = b''
        text = text_answer(raw)
        if text:
            return False, ("the panel answers the kit's version question with %s: the kit's display firmware still "
                           'runs' % text)
        if i + 1 < AFTER_TRIES:
            sleep(AFTER_STEP)
    try:
        comok = alive(port)
    except OSError as e:
        log.warning('connect probe: %s', e)
        comok = None
    if not comok:
        return False, 'the panel does not answer after the upload'
    return True, ("the panel answers (%s) and does not report a version of the kit's display firmware"
                  % comok.split(',')[0])
