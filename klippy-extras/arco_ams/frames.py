"""
AMS wire-frame parsing (own implementation).

The AMS pushes three kinds of report over /dev/ttyACM* on its own; the host never
has to request them (though `SD` prompts a fresh status frame):

  1. STATUS  -- a fixed 16-byte binary frame, first byte 'R' (0x52).
  2. EVENT   -- a fixed 14-char ASCII line `CS<id:2>N<mode>M<pre:2>T<state:2>C<chan>`.
  3. VERSION -- an ASCII line `V-H<hw>-I<id>-F<fw>[-SN<n>]`, sent right after the port is
                opened (2026-11-05: `V-H16-I16-F26150`, `V-H16-I16-F26150-SN1`). Its raw framing
                (terminator or not) is not known yet: the parser accepts it with or without one.

Both are fixed-length with no checksum and no terminator, so `StreamParser`
resynchronises by scanning for a plausible start byte and dropping the rest.

Status frame (16 bytes, multi-byte values little-endian, no padding). The key in
the decoded dict is given for every byte:

    off  size  key              meaning
     0    u8   magic            0x52 ('R'); marks the start of a frame
     1    u8   dev_id           id of the unit that sent the frame
     2    i8   last_unit        id of the last unit when several are connected in a row
     3    i8   active_dev_id    id of the unit that is active, -1 = none
     4    i8   target_unit      a unit id; what it selects is not confirmed
     5    u8   byte5            not interpreted
     6    u8   bits, from bit 0 up:
                 dev_mode       2 bits   work mode (DEV_MODE_*)
                 motor_running  1 bit    a motor turns
                 cache_empty    1 bit    buffer flag "empty"
                 cache_full     1 bit    buffer flag "full"
                 cache_exist    1 bit    buffer flag "present"
                 spare_bits     2 bits   not interpreted
     7    u8   bits, from bit 0 up: mc_state (4 bits), ma_state (4 bits) --
               the state of the MC and of the MA work mode
     8    u32  entry_state      per-channel bitmask, filament at the feed entry
    12    u32  park_state       per-channel bitmask, filament at the park position

Bits count from the least significant bit of each byte.

CAVEAT: not every field has been checked against a real unit; check a
decoded value against one before relying on it. Which channel bit 0 of the
two masks stands for (channel 1?) is an assumption as well; see `MASK_BASE`.
"""
import re
import struct

# -- status frame ------------------------------------------------------------
FRAME_LEN   = 16
FRAME_MAGIC = 0x52          # 'R'

# B  magic       B  dev_id      b  last_unit    b  active_dev_id
# b  target_unit B  byte5       B  bits0        B  bits1
# I  entry_state I  park_state
_FRAME = struct.Struct("<BBbbbBBBII")
assert _FRAME.size == FRAME_LEN

# Which wire channel bit 0 of entry_state/park_state stands for. The wire uses
# 1-based channels (E1..E4), so bit0 -> channel 1 is the natural reading -- but
# it is an assumption until probe.py confirms it on hardware.
MASK_BASE = 1

DEV_MODE_UNKNOWN = 0
DEV_MODE_MC      = 1   # multi-colour
DEV_MODE_MA      = 2   # single colour with auto-refill
DEV_MODE_RUNOUT  = 3   # single colour, runout detection

DEV_MODE_NAMES = {
    DEV_MODE_UNKNOWN: "unknown",
    DEV_MODE_MC:      "MC",
    DEV_MODE_MA:      "MA",
    DEV_MODE_RUNOUT:  "RUNOUT",
}


def mask_to_channels(mask, width=32):
    """Bitmask -> sorted list of 1-based wire channels (see MASK_BASE)."""
    return [i + MASK_BASE for i in range(width) if mask >> i & 1]


def parse_status_frame(buf, offset=0):
    """Decode one 16-byte status frame. Raises ValueError if it is not one."""
    if len(buf) - offset < FRAME_LEN:
        raise ValueError("short frame: %d bytes" % (len(buf) - offset))
    if buf[offset] != FRAME_MAGIC:
        raise ValueError("bad magic 0x%02x (want 0x52 'R')" % buf[offset])

    (magic, dev_id, last_unit, active_dev_id, target_unit, byte5,
     bits0, bits1, entry_state, park_state) = _FRAME.unpack_from(buf, offset)

    dev_mode = bits0 & 0x03
    return {
        "type":             "status",
        "magic":            magic,
        "dev_id":           dev_id,
        "last_unit":        last_unit,
        "active_dev_id":    active_dev_id,
        "target_unit":      target_unit,
        "byte5":            byte5,
        "dev_mode":         dev_mode,
        "dev_mode_name":    DEV_MODE_NAMES.get(dev_mode, "?"),
        "motor_running":    bool(bits0 >> 2 & 1),
        "cache_empty":      bool(bits0 >> 3 & 1),
        "cache_full":       bool(bits0 >> 4 & 1),
        "cache_exist":      bool(bits0 >> 5 & 1),
        "spare_bits":       bits0 >> 6 & 0x03,
        "mc_state":         bits1 & 0x0f,
        "ma_state":         bits1 >> 4 & 0x0f,
        "entry_state":      entry_state,
        "park_state":       park_state,
        "entry_channels":   mask_to_channels(entry_state),
        "park_channels":    mask_to_channels(park_state),
        "raw":              bytes(buf[offset:offset + FRAME_LEN]),
    }


# -- ASCII event line --------------------------------------------------------
EVENT_LEN = 14          # CSnnNnMnnTnnCn
EVENT_PREFIX = b"CS"
_EVENT_RE = re.compile(
    r"CS(?P<id>\d{2})N(?P<mode>\d{1})M(?P<pre_state>\d{2})T(?P<state>\d{2})C(?P<chan>\d{1})"
)


def parse_event_line(text):
    """Decode one `CS..N.M..T..C.` progress report. Returns None if it isn't one."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("ascii", "replace")
    m = _EVENT_RE.match(text)
    if not m:
        return None
    mode = int(m.group("mode"))
    return {
        "type":          "event",
        "dev_id":        int(m.group("id")),
        "dev_mode":      mode,
        "dev_mode_name": DEV_MODE_NAMES.get(mode, "?"),
        "pre_state":     int(m.group("pre_state")),
        "state":         int(m.group("state")),
        "chan":          int(m.group("chan")),
        "raw":           m.group(0),
    }


# -- version line ------------------------------------------------------------
VERSION_PREFIX = b"V-H"
_VERSION_RE = re.compile(rb"V-H(?P<hw>\d+)-I(?P<id>\d+)-F(?P<fw>\d+)(?:-SN(?P<sn>\d+))?")
_VERSION_MAX = 40


def parse_version_line(buf):
    """
    Match a version line at the start of buf. Returns (report, length), or (None, 0) when buf holds no complete
    one yet (the line has no fixed length, so it is complete only once a byte follows its last digit), or
    (None, -1) when buf cannot be one.
    """
    m = _VERSION_RE.match(bytes(buf[:_VERSION_MAX]))
    if m is None:
        prefix = bytes(buf[:len(VERSION_PREFIX)])
        if VERSION_PREFIX.startswith(prefix) and len(buf) < _VERSION_MAX:
            return None, 0
        return None, -1
    end = m.end()
    if end >= len(buf):
        return None, 0                         # more digits (or "-SN..") may still arrive
    if buf[end:end + 1] == b"-" and m.group("sn") is None:
        if len(buf) < end + 3:
            return None, 0                     # could be the start of "-SN"
    return {
        "type": "version",
        "hw": int(m.group("hw")),
        "id": int(m.group("id")),
        "fw": int(m.group("fw")),
        "sn": int(m.group("sn")) if m.group("sn") is not None else None,
        "raw": m.group(0).decode("ascii"),
    }, end


# -- reply line --------------------------------------------------------------
# Answers to host commands, measured 2026-11-06: "+MCM1:0,-1", "+M0:0,-1", "+P2A1AP:0,-1",
# "+P1S0RD:0,-1" (each with LF) and "T1:0", "J1:0", "B1:0", "H1:0", "G1:0", "+PAUSE:7,1" (without). So: optional '+',
# a name, ':', comma-separated integers, optional LF. Without a terminator only the next byte (or silence, see
# flush_idle) ends it.
# A value is a number or a lowercase code: the AMS's pause codes are hex-like letters ("+PAUSE:d,2" =
# cannot feed, filament chewed). Lowercase only -- reply names and status frames ('R...') start
# upper-case, so "T1:0" right before a frame cannot run into it. (Digits-only lost every lettered pause code
# until 2026-11-07: slot 2 showed an error on the AMS and arco_ams kept waiting for the sensor.)
_REPLY_RE = re.compile(rb"(?P<name>\+?[A-Z][A-Z0-9]*):(?P<vals>-?[0-9a-z]+(?:,-?[0-9a-z]+)*)")
_REPLY_PREFIX_RE = re.compile(rb"\+?(?:[A-Z][A-Z0-9]*(?::(?:-?[0-9a-z]*(?:,-?[0-9a-z]*)*)?)?)?")
_REPLY_MAX = 40


def _reply_report(m):
    return {"type": "reply", "name": m.group("name").decode("ascii"),
            "values": [int(v) if re.fullmatch(rb"-?\d+", v) else v.decode("ascii")
                       for v in m.group("vals").split(b",")],
            "raw": m.group(0).decode("ascii")}


def parse_reply_line(buf):
    """(report, length) for a complete reply at the start of buf, (None, 0) to wait, (None, -1) if it is none"""
    head = bytes(buf[:_REPLY_MAX])
    m = _REPLY_RE.match(head)
    if m is not None and m.end() < len(head) and head[m.end():m.end() + 1] not in (b",", b"-"):
        end = m.end()
        if head[end:end + 1] == b"\n":
            end += 1
        return _reply_report(m), end
    # "…:0," or "…:0,-" may still get its next number
    if _REPLY_PREFIX_RE.fullmatch(head) and len(head) < _REPLY_MAX:
        return None, 0
    return None, -1


# -- stream ------------------------------------------------------------------
class StreamParser:
    """
    Accumulates bytes from one AMS port and yields decoded reports.

    Not every report is delimited, so a byte that starts none of the known
    reports is dropped and counted in `dropped`. A non-zero
    `dropped` on a healthy link means the layout assumptions are wrong -- that
    counter is the cheapest signal that this parser needs revisiting.
    """

    def __init__(self, max_buffer=4096):
        self.buf = bytearray()
        self.dropped = 0
        self.max_buffer = max_buffer

    def feed(self, data):
        """Add received bytes; return a list of decoded report dicts."""
        if data:
            self.buf.extend(data)
        if len(self.buf) > self.max_buffer:      # runaway garbage guard
            excess = len(self.buf) - self.max_buffer
            del self.buf[:excess]
            self.dropped += excess

        out = []
        while self.buf:
            b0 = self.buf[0]

            if b0 == 0x2B or 0x41 <= b0 <= 0x5A:   # '+' or A-Z: maybe a reply line
                special = (b0 == FRAME_MAGIC or b0 == EVENT_PREFIX[0] or b0 == VERSION_PREFIX[0])
                rep, n = parse_reply_line(self.buf)
                if n > 0:
                    out.append(rep)
                    del self.buf[:n]
                    continue
                if n == 0 and not special:
                    break                         # wait for the rest

            if b0 == FRAME_MAGIC:
                if len(self.buf) < FRAME_LEN:
                    break                         # wait for the rest
                try:
                    out.append(parse_status_frame(self.buf))
                except ValueError:
                    self.buf.pop(0)
                    self.dropped += 1
                    continue
                del self.buf[:FRAME_LEN]
                continue

            if self.buf.startswith(EVENT_PREFIX):
                if len(self.buf) < EVENT_LEN:
                    break
                ev = parse_event_line(bytes(self.buf[:EVENT_LEN]))
                if ev is None:
                    self.buf.pop(0)
                    self.dropped += 1
                    continue
                out.append(ev)
                del self.buf[:EVENT_LEN]
                continue

            if b0 == EVENT_PREFIX[0] and len(self.buf) < len(EVENT_PREFIX):
                break                             # might still become "CS"

            if b0 == VERSION_PREFIX[0]:
                ver, n = parse_version_line(self.buf)
                if n > 0:
                    out.append(ver)
                    del self.buf[:n]
                    continue
                if n == 0:
                    break                         # wait for the rest

            self.buf.pop(0)                       # resync
            self.dropped += 1

        return out

    def flush_idle(self):
        """
        The line went quiet: a version or reply line at the end of the buffer is complete now (neither always
        has a terminator, so only silence ends it). Whatever is still not whole after that never will be and is
        dropped. Returns the reports this releases.
        """
        out = []
        if self.buf[:1] == VERSION_PREFIX[:1]:
            m = _VERSION_RE.match(bytes(self.buf[:_VERSION_MAX]))
            if m is not None and m.end() == len(self.buf):
                ver, _ = parse_version_line(self.buf + b"\n")   # any non-digit marks the end
                del self.buf[:m.end()]
                out.append(ver)
        m = _REPLY_RE.match(bytes(self.buf[:_REPLY_MAX]))
        if m is not None and m.end() == len(self.buf):
            del self.buf[:m.end()]
            out.append(_reply_report(m))
        if self.buf:
            out += self.feed(b"")
        if self.buf:
            self.dropped += len(self.buf)
            self.buf.clear()
        return out

    def reset(self):
        self.buf.clear()
