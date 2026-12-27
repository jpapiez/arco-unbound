#!/usr/bin/env python3
"""ams-update.py -- firmware update of the Arco AMS over its USB serial port (Arco Unbound).

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

The display's update page runs this (arcoscreen/updatepkg.py) from a root-owned, read-only copy that
optimize-boot.sh installs as /usr/local/lib/arco-unbound/ams-update.py, after checking its checksum, the firmware
file against firmware/ams/known.json, and with the AMS port handed over by arco_ams (ARCO_AMS_PORT RELEASE=1).
The user brings the firmware file; nothing is downloaded and no firmware is shipped.

  ams-update.py --selftest                               offline check of the frames
  ams-update.py --dry-run FW.bin                         offline: blocks and the first frames
  ams-update.py --flash FW.bin PORT --expect H18-I18     update the AMS on PORT (the port must be free)
                [--resume]                               it may already wait in its update mode

Before anything else the AMS on PORT must answer the version query with the expected hardware and image ids;
any other device, or an AMS of another model, is left alone. Only PORT is ever opened (on Linux its stable
/dev/serial/by-id name, which stays the same while the AMS restarts). After an interrupted update (power loss,
unplugged cable) the AMS waits in its update mode and answers no version query: run again with --resume.

Exit status of --flash: 0 updated, 3 refused with the AMS left as it was (nothing sent but the version query: another
model, no answer, the port did not open, a file that is no AMS firmware), 1 any other failure -- the AMS may wait in
its update mode then.
"""
import glob
import os
import re
import struct
import sys
import time

AMS_ID = (0x0483, 0x5740)            # USB vendor / product id of the AMS port
BAUD = 19200
BLOCK = 0x20                         # data bytes per write frame
PAGE = 0x800                         # flash page size of the AMS controller
ADDR_TOKEN = 0x200000                # address field of the first write frame, counted up per block
APP_MAX = 0x39000                    # room for the firmware on the AMS controller

CMD_WRITE, CMD_START, CMD_RESET = 0x01, 0x03, 0x13
REPLY_READY, REPLY_WRITE = 0x84, 0x81


class Failed(Exception):
    pass


class Refused(Failed):
    """not the expected device: nothing was sent but the version query, and nothing must be retried"""


# Exit status when the AMS was left as it was -- nothing sent but the version query (2026-12-14). The display's update
# step writes its resume marker before this runs; with this status it takes the marker back, instead of saying that
# the AMS waits in its update mode while it works normally. Any other failure keeps the marker.
EXIT_UNTOUCHED = 3


TARGET = None                        # the port given on the command line; no other device is ever opened


def text_block(s):
    return (s + b'\x00' * 32)[:32]


HELLO = text_block(b'hello\n')
UPDATE_MODE = text_block(b'AT+CH=1\n')   # asks the running firmware for its update mode; it restarts
REBOOT = text_block(b'reboot\n')         # in update mode: answered with REPLY_READY


def inner(cmd, payload=b''):
    buf = bytearray([0xFE, len(payload), 0x4D, cmd]) + payload + b'\x00'
    fcs = 0
    for b in buf[1:-1]:
        fcs ^= b
    buf[-1] = fcs
    return bytes(buf)


def wire(cmd, payload=b''):
    body = inner(cmd, payload)
    return b'\xAA\xAA' + struct.pack('<H', len(body) + 4) + b'\x00\x01' + body + b'\x00\x00'


START = wire(CMD_START)
RESET = wire(CMD_RESET)


def write_frame(addr, data32):
    assert len(data32) == BLOCK
    return wire(CMD_WRITE, struct.pack('<I', addr) + bytes([BLOCK, 0, 0, 0]) + data32)


def check_image(data):
    """refuse a file that cannot be AMS firmware: a wrong file would be written and never start"""
    if len(data) < 8:
        raise Failed('Datei zu kurz')
    sp, reset = struct.unpack_from('<II', data, 0)
    if sp & 0x2FFE0000 != 0x20000000:
        raise Failed('keine AMS-Firmware (Stack-Zeiger 0x%08X)' % sp)
    if reset >> 24 != 0x08 or not reset & 1:
        raise Failed('keine AMS-Firmware (Startadresse 0x%08X)' % reset)
    if len(data) + 2 * BLOCK > APP_MAX:
        raise Failed('Datei zu gross (%d Byte, hoechstens %d)' % (len(data), APP_MAX - 2 * BLOCK))


def image_blocks(data):
    """32-byte blocks, padded with 0xFF. The last 8 bytes of an unfinished page are not kept, so they must be
    padding: if real data would sit there, one more block of padding follows."""
    data = bytes(data)
    padded = data + b'\xFF' * (-len(data) % BLOCK)
    if len(padded) % PAGE and len(padded) - len(data) < 8:
        padded += b'\xFF' * BLOCK
    return [padded[i:i + BLOCK] for i in range(0, len(padded), BLOCK)]


class Replies(object):
    """replies from the byte stream: (cmd, status) from AA AA frames carrying FE len 4D cmd status ..."""

    def __init__(self):
        self.buf = b''

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(b'\xAA\xAA')
            if i < 0:
                self.buf = self.buf[-1:]
                return out
            self.buf = self.buf[i:]
            if len(self.buf) < 4:
                return out
            total = (self.buf[2] | self.buf[3] << 8) + 4
            if total > 300:
                self.buf = self.buf[2:]
                continue
            if len(self.buf) < total:
                return out
            frame, self.buf = self.buf[:total], self.buf[total:]
            p = frame[6:-2]
            if len(p) >= 4 and p[0] == 0xFE and p[2] == 0x4D:
                out.append((p[3], p[4] if len(p) > 4 else None))


# ------------------------------------------------------------------ port

class Port(object):
    """pyserial: 19200 8N1, RTS/CTS, exclusive on Linux"""

    def __init__(self, name):
        import serial
        kw = {'exclusive': True} if os.name == 'posix' else {}
        rtscts = os.environ.get('AMS_OTA_RTSCTS', '1') != '0'
        self.s = serial.Serial(name, BAUD, timeout=0.05, rtscts=rtscts, write_timeout=2, **kw)
        self.rx = Replies()

    def write(self, data):
        self.s.write(data)
        self.s.flush()

    def wait(self, cmd, timeout):
        end = time.time() + timeout
        while time.time() < end:
            for c, st in self.rx.feed(self.s.read(256)):
                if c == cmd:
                    return st
        return None

    def read_all(self, timeout):
        end, data = time.time() + timeout, b''
        while time.time() < end:
            data += self.s.read(256)
        return data

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


def stable_port(path):
    """/dev/ttyACM1 -> its /dev/serial/by-id/... name: the same before and after the AMS restarts, and it names
    exactly this unit (the USB serial number is part of it)"""
    if path and path.startswith('/dev/') and not path.startswith('/dev/serial/by-id/'):
        real = os.path.realpath(path)
        for p in sorted(glob.glob('/dev/serial/by-id/*')):
            if os.path.realpath(p) == real:
                return p
    return path


def find_port():
    if TARGET:
        if TARGET.startswith('/dev/'):
            return TARGET if os.path.exists(TARGET) else None
        try:
            from serial.tools import list_ports
            return TARGET if any(p.device == TARGET for p in list_ports.comports()) else None
        except ImportError:
            return TARGET
    for p in glob.glob('/dev/serial/by-id/*STM32_Virtual_ComPort*'):
        return p
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            if (p.vid, p.pid) == AMS_ID:
                return p.device
    except ImportError:
        pass
    return None


def open_retry(open_port, timeout=15.0):
    """open the AMS port once it is (back) there; a device in the middle of a restart fails to open"""
    end, last = time.time() + timeout, None
    while time.time() < end:
        name = find_port()
        if name:
            try:
                return name, open_port(name)
            except OSError as e:            # serial.SerialException is an OSError
                last = e
        time.sleep(0.3)
    raise Failed('AMS-Port laesst sich nicht oeffnen (%s)' % (last or 'nicht da'))


# ------------------------------------------------------------------ update

def log(msg):
    print(msg, flush=True)


def parse_identity(reply):
    """b'V-H18-I18-F25328' -> (18, 18, 25328); None when the reply holds no version line"""
    m = re.search(rb'V-H(\d+)-I(\d+)-F(\d+)', reply or b'')
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def parse_expect(text):
    """'H18-I18' or '18-18' -> (18, 18)"""
    m = re.fullmatch(r'H?(\d+)-I?(\d+)', text or '')
    if not m:
        raise Failed('--expect braucht Hardware und Image, z. B. H18-I18')
    return int(m.group(1)), int(m.group(2))


def probe(p):
    """the running firmware's identity (hw, image, version); None when nothing answers (update mode)"""
    p.write(b'AT+SB=0')
    return parse_identity(p.read_all(0.8))


def enter_update_mode(open_port, expect, resume=False):
    """put the AMS into its update mode and return the open port once it is ready.

    The running firmware must first answer the version query with the expected ids -- only then does it get the
    request for its update mode. With resume=True the AMS may already wait in its update mode (it then answers
    no version query); this keeps asking at a quick pace for a minute, so switching the AMS off and on during
    that minute is caught too."""
    end = time.time() + (60.0 if resume else 25.0)
    asked = False
    while time.time() < end:
        p = None
        try:
            name, p = open_retry(open_port, timeout=max(1.0, end - time.time()))
            if not asked:
                ident = probe(p)
                if ident is not None:
                    if ident[:2] != tuple(expect):
                        raise Refused('anderes Geraet an %s: H%d-I%d, erwartet H%d-I%d -- nichts geaendert'
                                      % (name, ident[0], ident[1], expect[0], expect[1]))
                    log('Update-Modus anfordern (AMS H%d-I%d, Firmware %d)' % ident)
                    # Set before the first byte of the request (2026-12-14): an OSError on a write or its flush can
                    # come after the AMS already switched, and the next look then found it silent and called it
                    # "untouched" -- the caller dropped its marker and the kept firmware while the AMS waited.
                    asked = True
                    p.write(HELLO)
                    time.sleep(0.2)
                    p.write(UPDATE_MODE)
                    time.sleep(0.2)
                    p.close()
                    p = None
                    time.sleep(2.0)
                    continue
                if not resume:
                    raise Refused('keine Antwort auf die Versionsabfrage an %s -- kein AMS, oder es wartet im '
                                  'Update-Modus (dann --resume)' % name)
            p.write(HELLO)
            time.sleep(0.1)
            p.write(REBOOT)
            if p.wait(REPLY_READY, 1.5) is not None:
                log('  AMS bereit (%s)' % name)
                return p
        except Refused:
            if p is not None:
                p.close()
            raise
        except OSError as e:
            log('  Port fiel weg (%s)' % e.__class__.__name__)
        except Failed:
            break
        if p is not None:
            p.close()
        time.sleep(0.3)
    if not asked and not resume:
        # the port never opened, or fell away before an answer: only version queries went out (2026-12-14)
        raise Refused('the AMS on the port did not answer -- nothing sent but the version query')
    raise Failed('das AMS meldet sich nicht im Update-Modus')


def write_image(p, blocks):
    """all blocks in order. The AMS writes them in sequence: a block must never be sent twice, so any failure
    starts over from the reset of the write counter."""
    p.write(RESET)
    if p.wait(CMD_RESET, 2.0) is None:
        raise Failed('keine Antwort auf den Neustart des Schreibens')
    addr = ADDR_TOKEN
    t0 = time.time()
    for i, blk in enumerate(blocks):
        p.write(write_frame(addr, blk))
        st = p.wait(REPLY_WRITE, 2.0)
        if st is None:
            raise Failed('Block %d/%d: keine Antwort' % (i + 1, len(blocks)))
        if st != 0:
            raise Failed('Block %d/%d: Status %d' % (i + 1, len(blocks), st))
        addr += BLOCK
        if (i + 1) % 512 == 0 or i + 1 == len(blocks):
            log('  %d/%d Bloecke, %.0f s' % (i + 1, len(blocks), time.time() - t0))


def flash(fw_path, port_name, expect, open_port=Port, resume=False):
    global TARGET
    # everything before the update mode is asked for leaves the AMS as it was: Refused (EXIT_UNTOUCHED)
    try:
        with open(fw_path, 'rb') as fh:
            data = fh.read()
        check_image(data)
    except (OSError, Failed) as e:
        raise Refused(str(e))
    blocks = image_blocks(data)
    if not port_name:
        raise Refused('kein Port angegeben')
    TARGET = stable_port(port_name)
    log('AMS-Update %s: %d Bloecke ueber %s' % (fw_path, len(blocks), TARGET))
    p = enter_update_mode(open_port, expect, resume)
    try:
        return _write_and_start(p, blocks, open_port, expect)
    except Refused as e:
        # the update mode was asked for: from here on nothing counts as untouched, whatever the later checks say
        raise Failed(str(e))


def _write_and_start(p, blocks, open_port, expect):
    for run in (1, 2, 3):
        try:
            write_image(p, blocks)
            break
        except (Failed, OSError) as e:
            # a pause of several seconds makes the AMS restart its update mode: reconnect and start over
            log('  Lauf %d abgebrochen: %s' % (run, e))
            p.close()
            if run == 3:
                raise Failed('Schreiben dreimal gescheitert: %s' % e)
            time.sleep(1.0)
            p = enter_update_mode(open_port, expect, resume=True)
    # the AMS restarts into the new firmware at once; a reply to this frame may never arrive
    try:
        p.write(START)
        p.wait(CMD_START | 0x80, 1.0)
    except OSError:
        pass
    log('Firmware geschrieben, AMS startet neu')
    p.close()
    return check_version(open_port)


def check_version(open_port=Port, timeout=45.0):
    """success = the new firmware answers with its version (it may take a few seconds to come up)"""
    end = time.time() + timeout
    time.sleep(1.0)
    while time.time() < end:
        p = None
        try:
            name, p = open_retry(open_port, timeout=5.0)
            p.write(b'AT+SB=0')
            v = p.read_all(1.0)
            if b'V-H' in v:
                log('Version nach dem Update: %r' % v)
                return v
        except (OSError, Failed):
            pass
        finally:
            if p is not None:
                p.close()
        time.sleep(1.0)
    raise Failed('das AMS meldet nach dem Update keine Version -- Update erneut starten')


# ------------------------------------------------------------------ offline

def selftest():
    ok = True
    checks = [('Start', START, 'aaaa09000001fe004d034e0000'), ('Reset', RESET, 'aaaa09000001fe004d135e0000')]
    for name, got, exp in checks:
        good = got == bytes.fromhex(exp)
        ok &= good
        print('  %-9s %s  %s' % (name, got.hex(' '), 'OK' if good else 'FAIL'))
    wf = write_frame(ADDR_TOKEN, b'\xAB' * 32)
    good = (len(wf) == 53 and wf[:6] == bytes.fromhex('aaaa31000001') and wf[6:10] == bytes.fromhex('fe284d01')
            and wf[10:14] == struct.pack('<I', ADDR_TOKEN) and wf[14:18] == bytes([0x20, 0, 0, 0]))
    ok &= good
    print('  %-9s %d Byte  %s' % ('Write', len(wf), 'OK' if good else 'FAIL'))
    good = len(image_blocks(b'\x01' * (PAGE + 30))) == (PAGE + 32) // 32 + 1
    ok &= good
    print('  %-9s %s' % ('Padding', 'OK' if good else 'FAIL'))
    good = (parse_identity(b'xx V-H18-I18-F25328-SN2') == (18, 18, 25328) and parse_identity(b'+P114:0') is None
            and parse_expect('H18-I18') == (18, 18) and parse_expect('16-16') == (16, 16))
    ok &= good
    print('  %-9s %s' % ('Kennung', 'OK' if good else 'FAIL'))
    for bad in (b'\x00' * 64, struct.pack('<II', 0x20004000, 0x00001001) + b'\0' * 56):
        try:
            check_image(bad)
            ok = False
            print('  Image-Pruefung hat eine falsche Datei durchgelassen  FAIL')
        except Failed:
            pass
    print('SELFTEST', 'PASS' if ok else 'FAIL')
    return ok


def dry_run(fw_path):
    data = open(fw_path, 'rb').read()
    check_image(data)
    blocks = image_blocks(data)
    print('%s: %d Byte -> %d Bloecke' % (fw_path, len(data), len(blocks)))
    for name, b in (('Reset', RESET), ('Write[0]', write_frame(ADDR_TOKEN, blocks[0])), ('Start', START)):
        print('  %-9s %s' % (name, b.hex(' ')))


def main():
    a = sys.argv[1:]
    try:
        if not a or a[0] == '--selftest':
            sys.exit(0 if selftest() else 1)
        if a[0] == '--dry-run' and len(a) == 2:
            return dry_run(a[1])
        if a[0] == '--flash':
            rest, resume, expect = [], False, None
            it = iter(a[1:])
            for x in it:
                if x == '--resume':
                    resume = True
                elif x == '--expect':
                    expect = parse_expect(next(it, ''))
                else:
                    rest.append(x)
            if len(rest) == 2 and expect:
                return flash(rest[0], rest[1], expect, resume=resume)
    except Refused as e:
        print('FEHLER: %s' % e, file=sys.stderr)
        print('the AMS was left as it was', file=sys.stderr)
        sys.exit(EXIT_UNTOUCHED)
    except Failed as e:
        sys.exit('FEHLER: %s' % e)
    sys.exit(__doc__)


if __name__ == '__main__':
    main()
