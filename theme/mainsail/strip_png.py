"""strip_png.py — removes text and time chunks (tEXt, zTXt, iTXt, tIME, eXIf) from PNG files in place.

Renderers write their program name, a time stamp or the source file name into these chunks; the theme's
images do not need them. Every other chunk is kept byte for byte, so the pixels do not change. A file that
does not start with the PNG signature is left alone. Standard library only.

    python3 strip_png.py file.png [file.png ...]

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import os
import struct
import sys
import tempfile

PNG_SIG = b'\x89PNG\r\n\x1a\n'
DROP = (b'tEXt', b'zTXt', b'iTXt', b'tIME', b'eXIf')


def strip(data):
    """the PNG bytes without the DROP chunks, or None if data is not a well-formed PNG"""
    if not data.startswith(PNG_SIG):
        return None
    out, i = [PNG_SIG], len(PNG_SIG)
    while True:
        if i + 12 > len(data):
            return None                      # cut short before IEND
        length, ctype = struct.unpack('>I4s', data[i:i + 8])
        end = i + 12 + length
        if end > len(data):
            return None
        if ctype not in DROP:
            out.append(data[i:end])
        i = end
        if ctype == b'IEND':
            break
    out.append(data[i:])                     # keep anything after IEND untouched
    return b''.join(out)


def strip_file(path):
    """rewrites path without the DROP chunks; returns True if the file changed"""
    with open(path, 'rb') as f:
        data = f.read()
    new = strip(data)
    if new is None or new == data:
        return False
    # write next to the file and rename, so a crash never leaves a half-written image
    fd, tmp = tempfile.mkstemp(prefix='.strip-', suffix='.png', dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(new)
        try:
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def main(argv):
    if not argv:
        print('usage: strip_png.py file.png [file.png ...]', file=sys.stderr)
        return 2
    for path in argv:
        with open(path, 'rb') as f:
            is_png = f.read(len(PNG_SIG)) == PNG_SIG
        if not is_png:
            print('  %s: not a PNG, left alone' % path)
        elif strip_file(path):
            print('  %s: metadata removed' % path)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
