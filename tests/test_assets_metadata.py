"""Tracked PNG files must not carry text or EXIF metadata that looks like a local file path.

Image editors and renderers like to store the source file name (with its full path) in tEXt/zTXt/iTXt or
eXIf chunks. Those paths would be published with the repo. Standard library only; files that git does not
track (or a checkout without git) are skipped.
"""
import os
import re
import struct
import subprocess
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG_SIG = b'\x89PNG\r\n\x1a\n'
META_CHUNKS = (b'tEXt', b'zTXt', b'iTXt', b'eXIf')
# drive letter + backslash, Windows profile folders, Unix home folders
PATH_LIKE = re.compile(rb'(?<![A-Za-z])[A-Za-z]:[\\/]|Users\\|/Users/|/home/|/root/')


def tracked_pngs():
    try:
        out = subprocess.run(['git', '-C', ROOT, 'ls-files', '-z', '--', '*.png', '*.PNG'],
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [p for p in out.decode('utf-8', 'replace').split('\0') if p]


def chunk_text(ctype, body):
    """the readable payload of a metadata chunk (decompressed where the format says so)"""
    if ctype == b'zTXt':
        key, _, rest = body.partition(b'\0')
        try:
            return key + b'\0' + zlib.decompress(rest[1:])
        except zlib.error:
            return body
    if ctype == b'iTXt':
        key, _, rest = body.partition(b'\0')
        if len(rest) >= 2 and rest[0] == 1:          # compression flag set
            text = rest[2:].split(b'\0', 2)[-1]       # skip language tag and translated keyword
            try:
                return key + b'\0' + zlib.decompress(text)
            except zlib.error:
                return body
    return body


def metadata_paths(data):
    """[(chunk type, offset)] of metadata chunks with path-like content"""
    if not data.startswith(PNG_SIG):
        return []
    hits, i = [], len(PNG_SIG)
    while i + 8 <= len(data):
        length, ctype = struct.unpack('>I4s', data[i:i + 8])
        body = data[i + 8:i + 8 + length]
        if ctype in META_CHUNKS and PATH_LIKE.search(chunk_text(ctype, body)):
            hits.append((ctype.decode('ascii'), i))
        i += 12 + length
        if ctype == b'IEND':
            break
    return hits


class AssetMetadataTest(unittest.TestCase):
    def test_detector_finds_a_path(self):
        def chunk(ctype, body):
            return struct.pack('>I', len(body)) + ctype + body + struct.pack('>I', zlib.crc32(ctype + body))
        fake = PNG_SIG + chunk(b'tEXt', b'File\0C:\\work\\x.blend') + chunk(b'IEND', b'')
        self.assertEqual([h[0] for h in metadata_paths(fake)], ['tEXt'])
        ztxt = PNG_SIG + chunk(b'zTXt', b'File\0\0' + zlib.compress(b'/home/someone/x.png')) + chunk(b'IEND', b'')
        self.assertEqual([h[0] for h in metadata_paths(ztxt)], ['zTXt'])
        clean = PNG_SIG + chunk(b'tEXt', b'Software\0https://example.org') + chunk(b'IEND', b'')
        self.assertEqual(metadata_paths(clean), [])

    def test_tracked_pngs_have_no_path_metadata(self):
        files = tracked_pngs()
        if files is None:
            self.skipTest('git not available')
        bad = []
        for rel in files:
            path = os.path.join(ROOT, rel)
            if not os.path.isfile(path):
                continue
            with open(path, 'rb') as fh:
                hits = metadata_paths(fh.read())
            bad.extend('%s: %s chunk at offset %d' % (rel, t, off) for t, off in hits)
        self.assertEqual(bad, [], 'PNG metadata with path-like content (strip tEXt/zTXt/iTXt/eXIf chunks)')


if __name__ == '__main__':
    unittest.main()
