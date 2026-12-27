# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Network names (SSIDs) between the text the Wi-Fi tools print and the bytes the network really has.

`wpa_cli scan_results`, `list_networks` and `status` print an SSID the way wpa_supplicant's printf_encode does: a
double quote as \\", a backslash as \\\\, ESC, newline, carriage return and tab as \\e \\n \\r \\t, and every other byte
outside printable ASCII as \\xNN -- so "Café" arrives as Caf\\xc3\\xa9. `iw scan` prints bytes outside printable
ASCII (and a backslash, and a space at either end) as \\xNN. That text is not the name. The setup portal wrote it
into the Wi-Fi file as it was, and the display decoded only the \\xNN part, so a network with an umlaut, a CJK
character, a quote or a backslash never connected; the portal then came back after every restart (audit 5, W5-1
and W5-3, 2026-12-14). decode_scan() turns both forms back into the real bytes once, and everything after it --
the list, the comparison with the status, the Wi-Fi file, the key -- works on those bytes.

Standard library only and nothing else from this package: the setup portal (scripts/wifi-portal/portal.py, run as
root without the display) imports this module as well, so both ways in decode the same way.
"""
import unicodedata

_SIMPLE = {ord('\\'): 0x5c, ord('"'): 0x22, ord('e'): 0x1b, ord('n'): 0x0a, ord('r'): 0x0d, ord('t'): 0x09}
_HEX = b'0123456789abcdefABCDEF'
MAX_SSID = 32                     # bytes; wpa_supplicant refuses the whole file over a longer name


def decode_scan(text):
    """The real bytes of a name as wpa_cli or iw print it. A backslash that starts none of the known escapes is
    kept as it is (neither tool writes one, so it can only be part of an older list)."""
    if isinstance(text, bytes):
        b = text
    else:
        b = str(text).encode('utf-8', 'surrogateescape')
    out = bytearray()
    i, n = 0, len(b)
    while i < n:
        c = b[i]
        if c == 0x5c and i + 1 < n:
            nxt = b[i + 1]
            # bytes indexing gives ints, so `nxt in _SIMPLE` looks the byte value up in the table
            if nxt in _SIMPLE:
                out.append(_SIMPLE[nxt])
                i += 2
                continue
            if nxt == ord('x') and i + 3 < n and b[i + 2] in _HEX and b[i + 3] in _HEX:
                out.append(int(b[i + 2:i + 4], 16))
                i += 4
                continue
        out.append(c)
        i += 1
    return bytes(out)


def text_of(raw):
    """The name as text when it is valid UTF-8 without control characters, else None."""
    try:
        t = bytes(raw).decode('utf-8')
    except UnicodeDecodeError:
        return None
    if any(unicodedata.category(ch) == 'Cc' for ch in t):
        return None
    return t


def escaped(raw):
    """printf_encode's form: what wpa_cli would print. Plain ASCII, so any font can show it."""
    out = []
    for c in bytes(raw):
        if c == 0x22:
            out.append('\\"')
        elif c == 0x5c:
            out.append('\\\\')
        elif 32 <= c <= 126:
            out.append(chr(c))
        else:
            out.append('\\x%02x' % c)
    return ''.join(out)


def label(raw):
    """What a person is shown: the name itself when it is text, otherwise the escaped form (a name that is not
    valid UTF-8 or holds control characters has no better spelling, and the escaped form still tells two such
    networks apart)."""
    t = text_of(raw)
    return t if t is not None else escaped(raw)


def quotable(raw):
    """May the name go into the Wi-Fi file as ssid="..."? Only text without control characters, a double quote or a
    backslash: wpa_supplicant reads no escapes inside the quotes, and a line break would end the line. Everything
    else is written as unquoted hex (ssid=4361...), which wpa_supplicant takes for any bytes."""
    t = text_of(raw)
    return t is not None and t != '' and '"' not in t and '\\' not in t


def conf_value(raw):
    """The right-hand side of ssid= in a wpa_supplicant file: quoted when quotable(), else hex."""
    return '"%s"' % text_of(raw) if quotable(raw) else bytes(raw).hex()


def usable(raw):
    """A name a network can be joined by: 1 to 32 bytes and not the all-zero name a hidden network shows in a scan."""
    raw = bytes(raw)
    return 0 < len(raw) <= MAX_SSID and raw.strip(b'\x00') != b''
