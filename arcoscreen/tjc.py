# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""TJC / USART-HMI serial protocol (Nextion family) for the Arco panel.

Host -> panel : ASCII command + FF FF FF       e.g.  home.t0.txt="215"
Panel -> host : binary frames ending in FF FF FF
    65 PP CC EE      touch frame (page, component, event), as a panel firmware sends it with
                     `printh`; this kit's own panel firmware sends its events as text instead (0x40).
    66 PP            current page (answer to `sendme`)
    67/68 XX XX YY YY E   touch coordinates (only with sendxy=1)
    70 ...           string value (answer to `get`)
    71 b0 b1 b2 b3   number value, int32 little endian (answer to `get`)
    86 / 87          panel went to sleep / woke up
    88               panel ready after power-up
    00 00 00         panel startup message

Only stdlib. No I/O in this module except through the injected `write` callable.
"""

TERM = b'\xff\xff\xff'

# first bytes we accept as the start of a panel frame. Return codes (0x00..0x24) are NOT listed except
# 0x00 (startup) because we run the panel with bkcmd=0 (0x24, alone in its frame, see feed); a stray byte in front of a frame is dropped.
FRAME_STARTS = {0x00, 0x40, 0x65, 0x66, 0x67, 0x68, 0x70, 0x71, 0x86, 0x87, 0x88, 0x1a}
# 0x40 '@': event string from this kit's own panel firmware: prints "@page:action args",0 + FF FF FF


class Frame(object):
    __slots__ = ('kind', 'raw', 'page', 'comp', 'event', 'value', 'x', 'y', 'pressed')

    def __init__(self, kind, raw, **kw):
        self.kind = kind
        self.raw = raw
        for k in ('page', 'comp', 'event', 'value', 'x', 'y', 'pressed'):
            setattr(self, k, kw.get(k))

    @property
    def hex(self):
        """the frame as hex bytes with its terminator, e.g. '65 01 02 01 FF FF FF'"""
        return ' '.join('%02X' % b for b in self.raw + TERM)

    def __repr__(self):
        return 'Frame(%s %s)' % (self.kind, self.hex)


def parse_frame(raw):
    b0 = raw[0]
    if b0 == 0x65 and len(raw) >= 4:
        return Frame('touch', raw, page=raw[1], comp=raw[2], event=raw[3])
    if b0 == 0x66 and len(raw) >= 2:
        return Frame('page', raw, page=raw[1])
    if b0 in (0x67, 0x68) and len(raw) >= 6:
        return Frame('xy', raw, x=(raw[1] << 8) | raw[2], y=(raw[3] << 8) | raw[4], pressed=bool(raw[5]))
    if b0 == 0x70:
        return Frame('string', raw, value=raw[1:].decode('utf-8', 'replace'))
    if b0 == 0x40:
        return Frame('event', raw, value=raw[1:].decode('utf-8', 'replace'))
    if b0 == 0x71 and len(raw) >= 5:
        return Frame('number', raw, value=int.from_bytes(raw[1:5], 'little', signed=True))
    if b0 == 0x86:
        return Frame('sleep', raw)
    if b0 == 0x87:
        return Frame('wake', raw)
    if b0 == 0x88:
        return Frame('ready', raw)
    if b0 == 0x1a:
        return Frame('invalid_variable', raw)
    return Frame('raw', raw)


class FrameParser(object):
    """incremental parser: feed() bytes, get complete frames back"""

    def __init__(self, max_buffer=4096):
        self.buf = bytearray()
        self.max_buffer = max_buffer

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(TERM)
            if i < 0:
                if len(self.buf) > self.max_buffer:   # garbage without terminator
                    del self.buf[:-16]
                return out
            raw = bytes(self.buf[:i])
            del self.buf[:i + 3]
            if raw == b'\x24':                    # serial buffer overflow: the one error told in spite of bkcmd=0
                out.append(Frame('overflow', raw))
                continue
            # drop stray leading bytes (e.g. a data byte left over after the previous frame)
            k = 0
            while k < len(raw) and raw[k] not in FRAME_STARTS:
                k += 1
            raw = raw[k:]
            # a stray 00 in front of a real frame (seen on the printer: 00 71 .. .. .. ..) is not the startup frame
            while len(raw) > 1 and raw[0] == 0x00 and raw[1] in FRAME_STARTS and raw[1] != 0x00:
                raw = raw[1:]
            if raw:
                out.append(parse_frame(raw))


def quote(text):
    """string literal for a TJC assignment: "..." with \\" and \\r escapes"""
    s = str(text).replace('\\', '\\\\').replace('"', '\\"').replace('\r\n', '\\r').replace('\n', '\\r') \
        .replace('\r', '\\r')
    return '"%s"' % s


def encode(cmd):
    # 'replace' (2026-12-14): a text with a lone surrogate -- a file name that is no valid UTF-8, read by Python
    # with surrogateescape (a FAT stick mounted without utf8) -- raised here and ended the panel's writer task and
    # with it the whole display service. It goes out with a '?' in that place instead.
    return cmd.encode('utf-8', 'replace') + TERM
