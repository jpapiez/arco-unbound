"""The eMMC flasher and the MCU flash menu, findings of 2026-11-30.

  selfflash/initramfs/arco-emmc-flash
    1  the read-back after the write covers the whole image, not the first 512 MiB
    A  the last line says what really happened, and every line reaches the stick's log before it is unmounted
    B  of several sticks holding the image, the first whose sha256 matches is taken
    C  a restore writes every byte (no sparse write), and the full read-back covers it
    D  a backup is called OK, and a restore starts writing, only after the whole stream decompressed cleanly
    G  an install as well: the real size, not the trailer's (modulo 4 GiB), has to match .rawsize and fit
    H  the backup takes the stick that carries this run's arming marker, not the first writable one
    I  a boot image armed for both jobs does neither
    E  a new backup is written aside and renamed into place only once checked; the last good copy stays
    F  a .sha256 that did not land fails the backup
  scripts/flash_mcus.sh
    2  the print state is asked again right before Klipper is stopped

The flasher is run in pieces under sh, as in the initramfs, with stand-ins for mount, umount and sleep in front of
PATH; nothing outside the test's own directory is touched.   POSIX only (WSL: python3 -m unittest
tests.test_flash_integrity)."""
import gzip
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
POSIX = os.name == 'posix' and all(shutil.which(t) for t in ('sh', 'bash', 'gzip', 'dd', 'sha256sum', 'head',
                                                              'split', 'wc'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_flash_guards as guards                              # noqa: E402  (the MCU flash rig)

MIB = 1024 * 1024


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def rbytes(path):
    with open(path, 'rb') as fh:
        return fh.read()


def write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb' if isinstance(data, bytes) else 'w', **({} if isinstance(data, bytes) else
                                                                  {'encoding': 'utf-8', 'newline': '\n'})) as fh:
        fh.write(data)
    if mode is not None:
        os.chmod(path, mode)


def region(text, start, end, include_end=False):
    a = text.index(start)
    b = text.index(end, a + len(start))
    return text[a:b + (len(end) if include_end else 0)]


def code_lines(text):
    return [l for l in text.splitlines() if not l.lstrip().startswith('#')]


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Sh(unittest.TestCase):
    """a temp dir with bin/ (stand-ins first in PATH), run/ for /run and usb/ for the stick"""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='arco-flasher-')
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.run_dir = os.path.join(self.d, 'run')
        self.usb = os.path.join(self.d, 'usb')
        for p in (self.bin, self.run_dir):
            os.makedirs(p)
        self.usblog = os.path.join(self.d, 'usb.log')
        self.fake('sleep', 'exit 0')
        # umount marks the moment the stick's log is gone; mount links the "partition" (a directory) in place
        self.fake('umount', 'echo "--UMOUNT--" >> "$USBLOG"; rm -f "$1"; exit 0')
        self.fake('mount', 'eval src=\\${$(($# - 1))}; eval dst=\\${$#}\n'
                           '[ -d "$src" ] || exit 32\necho "mount $src" >> "$CALLS"\nln -s "$src" "$dst"')
        self.calls = os.path.join(self.d, 'calls')
        write(self.calls, '')
        self.src = read(FLASHER)

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/sh\n' + body + '\n', 0o755)

    def env(self, **extra):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], USBLOG=self.usblog, CALLS=self.calls)
        e.update(extra)
        return e

    def localise(self, seg):
        return (seg.replace('/run/', self.run_dir + '/').replace('/arco_usb', self.usb)
                .replace('/proc/sys/vm/drop_caches', os.path.join(self.d, 'drop_caches'))
                .replace('/dev/kmsg', os.path.join(self.d, 'kmsg')))

    def prelude(self, **vars_):
        p = ('say(){ echo "SAY $*"; [ -n "$LOGF" ] && echo "$*" >> "$LOGF"; return 0; }\n'
             'del(){ for _f in "$@"; do rm -f "$_f" 2>/dev/null || mv "$_f" "$_f.stale" 2>/dev/null; done; }\n'
             'tft(){ :; }\ntft_nobar(){ :; }\ntft_phase(){ :; }\ntft_bar(){ :; }\ntft_chrome(){ :; }\n'
             'panic_shell(){ say "ABORT: $*"; umount %s; echo PANIC; exit 3; }\n'
             'normal_boot(){ say "$*"; umount %s; echo NORMAL_BOOT; exit 0; }\n'
             'halt_for_power_cycle(){ say "$1"; echo HALT; exit 4; }\n'
             'C_ERR=1; C_WRN=2; C_ACC=3; C_MUT=4; C_TXT=5; C_BG=6; F_HINT=0; GOVMSG=governor\n'
             % (self.usb, self.usb))
        p += self.localise(region(self.src, '# --- one backup set and its sidecars', '\ndel(){'))
        p += self.localise(region(self.src, '# --- does a gzip stream decompress cleanly', '\n# --- TFT progress screen'))
        p = p.replace('/dev/kmsg', os.path.join(self.d, 'kmsg'))
        for k, v in vars_.items():
            p += '%s="%s"\n' % (k, v)
        return p

    def sh(self, script, **env):
        return subprocess.run(['sh', '-c', script], env=self.env(**env), capture_output=True, text=True,
                              timeout=120)


# ---- 1, A, C: the read-back after the write -------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh, gzip, dd, sha256sum, head, split and wc on a POSIX system')
class VerifyAfterWrite(Sh):
    def setUp(self):
        super().setUp()
        self.raw = os.urandom(3 * MIB + 1234) + b'\0' * (MIB + 77)
        self.img = os.path.join(self.d, 'img.gz')
        write(self.img, gzip.compress(self.raw, 1))
        self.emmc = os.path.join(self.d, 'emmc')
        self.stat = os.path.join(self.d, 'stat')
        write(self.stat, '0 0 0 0 0 0 0 0 0 0 0\n')
        os.makedirs(self.usb)
        self.log = os.path.join(self.usb, 'arco-selfflash.log')
        self.usblog = self.log                            # umount leaves its mark in the stick's own log

    def device(self, flip_at=None, tail=2 * MIB):
        data = bytearray(self.raw + os.urandom(tail))
        if flip_at is not None:
            data[flip_at] ^= 0xFF
        write(self.emmc, bytes(data))

    def run_verify(self, raw=None, restore=0, vbytes=None, target=None):
        seg = region(self.src, '# --- verify after write', 'sync; sleep 2\nreboot -f')
        if vbytes is not None:                            # a small window, so "behind the window" fits in a test
            self.assertIn('VBYTES=536870912 ', seg)
            seg = seg.replace('VBYTES=536870912 ', 'VBYTES=%d ' % vbytes)
        pre = self.prelude(LOGF=self.log, GZD='gzip', TARGET=target or self.emmc, STATF=self.stat,
                           ARCO_IMG_RAW=len(self.raw) if raw is None else raw, RESTORE_JOB=restore)
        pre += 'img_cat(){ cat "%s"; }\n' % self.img
        r = self.sh(pre + self.localise(seg) + '\necho END\n')
        return r, read(self.log) if os.path.exists(self.log) else ''

    def assert_logged_before_unmount(self, log, text):
        self.assertIn(text, log)
        self.assertIn('--UMOUNT--', log)
        self.assertLess(log.index(text), log.index('--UMOUNT--'), log)

    def test_identical_device_is_verified_over_every_byte(self):
        self.device()
        r, log = self.run_verify()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('PANIC', r.stdout)
        self.assertIn('verify OK: all %d bytes of the image' % len(self.raw), r.stdout)
        self.assert_logged_before_unmount(log, 'verify OK: all %d bytes' % len(self.raw))

    def test_difference_behind_the_old_window_fails(self):
        """the finding: a window of the first part passed a device that differs further in"""
        self.device(flip_at=3 * MIB + 100)
        r, log = self.run_verify(vbytes=MIB)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('post-write verify FAILED (all %d bytes' % len(self.raw), r.stdout)
        self.assertNotIn('verify OK', r.stdout)
        self.assert_logged_before_unmount(log, 'ABORT: post-write verify FAILED')

    def test_difference_in_the_last_byte_fails(self):
        self.device(flip_at=len(self.raw) - 1)
        r, _ = self.run_verify()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_without_rawsize_the_length_is_measured(self):
        self.device()
        r, _ = self.run_verify(raw=0)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('measuring its length first', r.stdout)
        self.assertIn('verify OK: all %d bytes' % len(self.raw), r.stdout)
        self.device(flip_at=len(self.raw) - 10)
        r, _ = self.run_verify(raw=0)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_a_rawsize_shorter_than_the_stream_fails(self):
        """exactly the image length: the whole stream is hashed, so a stream that does not end there differs"""
        self.device()
        r, _ = self.run_verify(raw=len(self.raw) - 512)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_a_restore_is_compared_in_full_as_well(self):
        self.device(flip_at=3 * MIB + 100)
        r, _ = self.run_verify(restore=1, vbytes=MIB)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('all %d bytes' % len(self.raw), r.stdout)

    def test_a_restore_that_matches_says_so_to_the_log(self):
        self.device()
        r, log = self.run_verify(restore=1)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assert_logged_before_unmount(log, 'restored from your own backup')
        self.assertIn('verify OK: all', log)

    def test_unreadable_device_is_a_failure(self):
        r, log = self.run_verify(target=os.path.join(self.d, 'no-such-emmc'))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('read NOTHING', r.stdout)
        self.assert_logged_before_unmount(log, 'ABORT: post-write verify read NOTHING')

    def test_a_check_that_cannot_run_never_ends_in_ok(self):
        self.fake('head', 'exit 1')
        self.device()
        r, log = self.run_verify()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('verify OK', r.stdout)
        self.assertIn('written, NOT verified', r.stdout)
        self.assert_logged_before_unmount(log, 'written, NOT verified')

    def test_no_fixed_window_in_the_code(self):
        code = '\n'.join(code_lines(self.src))
        self.assertNotIn('count=128', code)
        self.assertNotIn('first 512 MiB differ', code)


# ---- C: the write itself ---------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh, gzip and dd on a POSIX system')
class RestoreWritesEveryByte(Sh):
    def test_no_sparse_write_left(self):
        for l in code_lines(self.src):
            self.assertNotIn('conv=sparse', l)
            self.assertNotIn('$SPARSE', l)

    def test_zero_runs_overwrite_what_was_there(self):
        raw = os.urandom(MIB) + b'\0' * (2 * MIB) + os.urandom(MIB)
        img = os.path.join(self.d, 'img.gz')
        write(img, gzip.compress(raw, 1))
        emmc = os.path.join(self.d, 'emmc')
        write(emmc, b'\xa5' * (5 * MIB))                    # the system that was written over the backup
        seg = region(self.src, 'DONE=/run/arco-flashdone', '\nsync\n\n# short-write guard')
        stat = os.path.join(self.d, 'stat')
        write(stat, '0 0 0 0 0 0 0 0 0 0 0\n')
        pre = self.prelude(GZD='gzip', TARGET=emmc, STATF=stat, W0=0, ARCO_IMG_RAW=0, RESTORE_JOB=1, LOGF='')
        pre += 'img_cat(){ cat "%s"; }\n' % img
        r = self.sh(pre + self.localise(seg) + '\necho WRITTEN\n')
        self.assertIn('WRITTEN', r.stdout, r.stdout + r.stderr)
        self.assertEqual(rbytes(emmc)[:len(raw)], raw)


# ---- B: several sticks ------------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh and sha256sum on a POSIX system')
class StickChoice(Sh):
    NAME = 'Arco-Unbound.img.gz'

    def setUp(self):
        super().setUp()
        self.good = gzip.compress(os.urandom(200000), 1)

    def stick(self, n, data=None, parts=None):
        d = os.path.join(self.d, 'stick%d' % n)
        os.makedirs(d)
        if parts:
            for i, p in enumerate(parts, 1):
                write(os.path.join(d, '%s.%03d' % (self.NAME, i)), p)
        else:
            write(os.path.join(d, self.NAME), data)
        return d

    def choose(self, sticks, want_parts=0):
        seg = region(self.src, '# --- verify sha256 BEFORE writing', '# --- make ABSOLUTELY sure')
        pre = self.prelude(CANDS=' '.join(sticks), ARCO_IMG_NAME=self.NAME, ARCO_IMG_PARTS=want_parts,
                           ARCO_IMG_SHA=sha(self.good), AGAIN='AGAIN-TEXT', LOGF='')
        pre += region(self.src, 'img_cat(){', '\n# --- one backup set') + '\n'
        r = self.sh(pre + self.localise(seg) + '\necho "CHOSEN=$part"\nsha256sum "$IMG" 2>/dev/null || cat "$IMG".[0-9][0-9][0-9] | sha256sum\n')
        return r

    def mounted(self):
        return [l.split(' ', 1)[1] for l in read(self.calls).splitlines()]

    def test_the_older_stick_first_does_not_hide_the_right_one(self):
        old = self.stick(1, gzip.compress(b'an older image', 1))
        right = self.stick(2, self.good)
        r = self.choose([old, right])
        self.assertIn('CHOSEN=' + right, r.stdout, r.stdout + r.stderr)
        self.assertIn(sha(self.good), r.stdout)
        self.assertNotIn('NORMAL_BOOT', r.stdout)
        self.assertIn('sha256 mismatch on ' + old, read(os.path.join(old, 'arco-selfflash.log')))
        self.assertIn('checksum OK', read(os.path.join(right, 'arco-selfflash.log')))

    def test_the_right_stick_first_is_the_only_one_read(self):
        right = self.stick(1, self.good)
        other = self.stick(2, gzip.compress(b'another', 1))
        r = self.choose([right, other])
        self.assertIn('CHOSEN=' + right, r.stdout)
        self.assertEqual(self.mounted(), [right])

    def test_none_matching_stops_and_counts_them(self):
        a = self.stick(1, gzip.compress(b'one', 1))
        b = self.stick(2, gzip.compress(b'two', 1))
        r = self.choose([a, b])
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        self.assertIn('checked 2 stick(s)', r.stdout)
        self.assertIn('2 with a different sha256', r.stdout)
        self.assertIn('NOT flashing', r.stdout)
        self.assertIn('AGAIN-TEXT', r.stdout)
        self.assertIn('checked 2 stick(s)', read(os.path.join(b, 'arco-selfflash.log')))   # the last one's log

    def test_an_incomplete_set_is_passed_over(self):
        half = len(self.good) // 2
        broken = self.stick(1, parts=[self.good[:half]])                  # armed as two parts, one is there
        right = self.stick(2, parts=[self.good[:half], self.good[half:]])
        r = self.choose([broken, right], want_parts=2)
        self.assertIn('CHOSEN=' + right, r.stdout, r.stdout + r.stderr)
        self.assertIn('armed as 2 parts but 1 are on', read(os.path.join(broken, 'arco-selfflash.log')))

    def test_the_search_collects_instead_of_stopping_at_the_first(self):
        loop = region(self.src, 'IMG=""; USBOK=""; CANDS=""', '\nif [ "$JOB" = backup ]; then\n  set -- $BCANDS')
        self.assertIn('CANDS="${CANDS:+$CANDS }$part"', loop)
        flash_branch = region(loop, 'elif [ -f "/arco_usb/$ARCO_IMG_NAME" ]', '\n      fi\n')
        self.assertNotIn('break', flash_branch)


# ---- D, E, F: the backup -----------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh, gzip, split, sha256sum and wc on a POSIX system')
class Backup(Sh):
    OUTN = 'arco-emmc-backup.img.gz'

    def setUp(self):
        super().setUp()
        os.makedirs(self.usb)
        self.out = os.path.join(self.usb, self.OUTN)
        self.raw = os.urandom(300000) + b'\0' * 200000
        self.emmc = os.path.join(self.d, 'emmc')
        write(self.emmc, self.raw)
        write(os.path.join(self.d, 'sys', 'block', 'emmc', 'stat'), '0 0 0 0 0 0 0 0 0 0 0\n')

    def corrupting_gzip(self):
        """compresses, then overwrites eight bytes inside the stream: a file that hashes fine and does not unpack"""
        self.fake('gzip-bad', 'f="$CALLS.gz"\ngzip "$@" > "$f" || exit 1\n'
                              "printf 'XXXXXXXX' | dd of=\"$f\" bs=1 seek=2000 count=8 conv=notrunc 2>/dev/null\n"
                              'cat "$f"')
        return 'gzip-bad'

    def run_backup(self, gzbin='gzip', spbin='split', splitsz=150000):
        seg = region(self.src, '  # ---- keep the last good backup until',
                     '  umount /arco_usb 2>/dev/null\n  exit 0\nfi\n')
        seg = seg.replace('/sys/block/', os.path.join(self.d, 'sys', 'block') + '/')
        pre = self.prelude(OUTN=self.OUTN, OUT=self.out, DEVSZ=len(self.raw), BN='emmc', TARGET=self.emmc,
                           GZBIN=gzbin, SPBIN=spbin, SPLITSZ=splitsz, GZD='gzip',
                           LOGF=os.path.join(self.usb, 'arco-selfflash.log'))
        r = self.sh(pre + self.localise(seg) + '\necho END\n')
        return r

    def make_set(self, prefix, data, nparts, drop_part=None, name=None):
        """a set as the backup writes it: parts (or one file) and a .sha256 naming the final parts"""
        name = name or self.OUTN
        if nparts == 1:
            write(prefix, data)
            write(prefix + '.sha256', '%s  %s\n' % (sha(data), name))
            return
        step = -(-len(data) // nparts)
        lines = ['# arco-stream-sha256: %s' % sha(data), '# %d parts of one gzip stream.' % nparts]
        for i in range(nparts):
            part = data[i * step:(i + 1) * step]
            if i + 1 != drop_part:
                write('%s.%03d' % (prefix, i + 1), part)
            lines.append('%s  %s.%03d' % (sha(part), name, i + 1))
        write(prefix + '.sha256', '\n'.join(lines) + '\n')

    def files(self):
        return {n: rbytes(os.path.join(self.usb, n)) for n in os.listdir(self.usb)
                if n.startswith(self.OUTN) and os.path.isfile(os.path.join(self.usb, n))}

    def assert_good_backup(self):
        f = self.files()
        parts = sorted(n for n in f if re.fullmatch(re.escape(self.OUTN) + r'\.\d{3}', n))
        data = f[self.OUTN] if self.OUTN in f else b''.join(f[n] for n in parts)
        self.assertEqual(gzip.decompress(data), self.raw)
        self.assertIn(sha(data), f[self.OUTN + '.sha256'].decode())
        self.assertEqual(f[self.OUTN + '.rawsize'].decode().strip(), str(len(self.raw)))
        self.assertFalse([n for n in f if '.new' in n], f.keys())

    def test_a_clean_backup_is_ok(self):
        r = self.run_backup()
        self.assertIn('backup OK', r.stdout, r.stdout + r.stderr)
        self.assertIn('decompress check OK', r.stdout)
        self.assert_good_backup()

    def test_damaged_compressed_data_is_never_called_ok(self):
        """D: the hash is taken from what the stick holds, so only unpacking it all finds the damage"""
        self.make_set(self.out, b'the good backup from before', 1)
        before = self.files()
        r = self.run_backup(gzbin=self.corrupting_gzip())
        self.assertNotIn('backup OK', r.stdout, r.stdout + r.stderr)
        self.assertIn('does not decompress cleanly', r.stdout)
        self.assertIn('NORMAL_BOOT', r.stdout)
        self.assertEqual(self.files(), before)                 # nothing new left behind, the earlier one intact
        self.assertFalse(os.path.exists(os.path.join(self.usb, '.arco-backup-done')))

    def test_an_incomplete_current_set_never_touches_the_good_previous(self):
        """E: the old rotation moved part 1 of a broken set over part 1 of a good .previous"""
        prev = gzip.compress(b'previous system' * 1000, 1)
        self.make_set(self.out + '.previous', prev, 2)
        prev_files = {n: b for n, b in self.files().items()}
        self.make_set(self.out, gzip.compress(b'current system' * 1000, 1), 2, drop_part=2)
        r = self.run_backup()
        self.assertIn('backup OK', r.stdout, r.stdout + r.stderr)
        after = self.files()
        for n, b in prev_files.items():
            self.assertEqual(after.get(n), b, n)
        self.assertIn(self.OUTN + '.unverified.001', after)
        self.assertIn('NOT restorable as it is', r.stdout)
        self.assertNotIn('stays restorable', r.stdout)
        self.assert_good_backup()

    def test_a_good_current_set_becomes_previous_only_after_the_new_one_is_checked(self):
        cur = gzip.compress(b'current system' * 1000, 1)
        self.make_set(self.out, cur, 2)
        cur_files = {n.replace(self.OUTN, self.OUTN + '.previous', 1): b for n, b in self.files().items()}
        self.make_set(self.out + '.previous', gzip.compress(b'oldest' * 100, 1), 1)
        r = self.run_backup()
        self.assertIn('backup OK', r.stdout, r.stdout + r.stderr)
        self.assertIn('kept the earlier backup as %s.previous' % self.OUTN, r.stdout)
        after = self.files()
        for n, b in cur_files.items():
            self.assertEqual(after.get(n), b, n)
        self.assertNotIn(self.OUTN + '.previous', after)           # the oldest single file went
        self.assert_good_backup()

    def test_a_failed_backup_leaves_the_good_current_set_in_place(self):
        cur = gzip.compress(b'current system' * 1000, 1)
        self.make_set(self.out, cur, 2)
        before = self.files()
        r = self.run_backup(gzbin=self.corrupting_gzip())
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        after = self.files()
        for n, b in before.items():
            self.assertEqual(after.get(n), b, n)

    def test_a_sha256_that_did_not_land_fails_the_backup(self):
        """F: split stands in (the backup probes for it by name), and leaves a directory where the .sha256 goes"""
        self.fake('split', '"%s" "$@" || exit 1\neval p=\\${$#}\nmkdir "${p}sha256"' % shutil.which('split'))
        r = self.run_backup()
        self.assertNotIn('backup OK', r.stdout, r.stdout + r.stderr)
        self.assertIn('the .sha256 could not be written', r.stdout)
        self.assertNotIn(self.OUTN + '.sha256', self.files())
        self.assertFalse(os.path.exists(os.path.join(self.usb, '.arco-backup-done')))

    def test_one_part_keeps_the_plain_name(self):
        r = self.run_backup(splitsz=100000000)
        self.assertIn('backup OK', r.stdout, r.stdout + r.stderr)
        self.assertIn(self.OUTN, self.files())
        self.assert_good_backup()


# ---- D, G: every flash checks the whole stream before it writes -------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh, gzip and wc on a POSIX system')
class RestorePrecheck(Sh):
    def check(self, gz, raw_size, restore=1, devsz=10 * MIB):
        img = os.path.join(self.d, 'img.gz')
        write(img, gz)
        seg = region(self.src, 'say "decompression works', '# --- POINT OF NO RETURN')
        pre = self.prelude(GZD='gzip', ARCO_IMG_RAW=raw_size, RESTORE_JOB=restore, AGAIN='AGAIN-TEXT', LOGF='',
                           DEVSZ=devsz, TARGET='/dev/emmc-under-test', DZ=1048576, IMG=img)
        pre += 'img_cat(){ cat "%s"; }\n' % img
        return self.sh(pre + self.localise(seg) + '\necho WRITING\n')

    def damaged(self, raw):
        gz = bytearray(gzip.compress(raw, 1))
        gz[2000:2008] = b'XXXXXXXX'
        return bytes(gz)

    def test_a_damaged_backup_is_refused_before_anything_is_written(self):
        raw = os.urandom(300000)
        r = self.check(self.damaged(raw), len(raw))
        self.assertNotIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('does not decompress cleanly', r.stdout)
        self.assertIn('NOT flashing', r.stdout)
        self.assertIn('AGAIN-TEXT', r.stdout)

    def test_a_wrong_length_is_refused(self):
        raw = os.urandom(300000)
        r = self.check(gzip.compress(raw, 1), len(raw) + 512)
        self.assertNotIn('WRITING', r.stdout, r.stdout + r.stderr)

    def test_a_good_backup_goes_on(self):
        raw = os.urandom(300000)
        r = self.check(gzip.compress(raw, 1), len(raw))
        self.assertIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('decompress check OK: %d bytes' % len(raw), r.stdout)

    # G: the gzip trailer carries the length modulo 4 GiB, so a 9 GiB image with a .rawsize of 5 GiB passed every
    # check that reads the trailer or the first megabyte, and ran out of room on an 8 GB eMMC part-way through the
    # write. Here the same at small scale: the real size is the one that counts.
    def test_an_install_whose_real_size_is_not_its_rawsize_is_refused(self):
        raw = os.urandom(300000)
        r = self.check(gzip.compress(raw, 1), 200000, restore=0, devsz=250000)
        self.assertNotIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('NOT flashing', r.stdout)
        self.assertIn('%d bytes' % len(raw), r.stdout)
        self.assertIn('AGAIN-TEXT', r.stdout)

    def test_an_install_bigger_than_the_emmc_is_refused_without_rawsize(self):
        raw = os.urandom(300000)
        r = self.check(gzip.compress(raw, 1), 0, restore=0, devsz=250000)
        self.assertNotIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('NOT flashing', r.stdout)
        self.assertIn('holds only 250000', r.stdout)

    def test_a_damaged_install_image_is_refused_too(self):
        raw = os.urandom(300000)
        r = self.check(self.damaged(raw), len(raw), restore=0)
        self.assertNotIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('NOT flashing', r.stdout)

    def test_a_good_install_goes_on(self):
        raw = os.urandom(300000)
        r = self.check(gzip.compress(raw, 1), len(raw), restore=0, devsz=len(raw))
        self.assertIn('WRITING', r.stdout, r.stdout + r.stderr)
        self.assertIn('decompress check OK: %d bytes' % len(raw), r.stdout)

    def test_every_refusal_of_the_size_check_boots_on(self):
        seg = region(self.src, 'say "decompression works', '# --- POINT OF NO RETURN')
        exits = [l for l in seg.splitlines() if 'normal_boot "' in l]
        self.assertGreaterEqual(len(exits), 2, exits)
        for l in exits:
            self.assertIn('NOT flashing', l)
            self.assertIn('$AGAIN', l)


# ---- H: the backup's stick ---------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh on a POSIX system')
class BackupStickChoice(Sh):
    TOKEN = 'run42'

    def stick(self, n, marker=True, token=TOKEN):
        d = os.path.join(self.d, 'stick%d' % n)
        os.makedirs(d)
        if marker:
            write(os.path.join(d, '.arco-armed-' + token), '')
        return d

    def search(self, sticks):
        # the search loop and its verdict; partitions are directories here, so the block-device test goes
        seg = region(self.src, 'mkdir -p /arco_usb\n', '\n# "Step 1 of 3" counts')
        self.assertIn('[ -b "$part" ] || continue', seg)
        seg = seg.replace('[ -b "$part" ] || continue', ':').replace('mkdir -p /arco_usb', ':')
        self.fake('blkid', '\n'.join('echo "%s"' % s for s in sticks))
        self.fake('ls', 'exit 0')
        pre = self.prelude(JOB='backup', TARGET='/dev/emmc-under-test', ARCO_BACKUP_TOKEN=self.TOKEN, LOGF='',
                           AGAIN='AGAIN-TEXT')
        return self.sh(pre + self.localise(seg) + '\necho "CHOSEN=$USBOK"\n')

    def test_the_marked_stick_is_taken_though_another_is_found_first(self):
        other = self.stick(1, marker=False)
        right = self.stick(2)
        r = self.search([other, right])
        self.assertIn('CHOSEN=' + right, r.stdout, r.stdout + r.stderr)
        self.assertNotIn('NORMAL_BOOT', r.stdout)
        self.assertTrue(os.path.exists(os.path.join(right, 'arco-selfflash.log')))

    def test_a_marker_of_another_run_does_not_count(self):
        old = self.stick(1, token='an-earlier-run')
        r = self.search([old])
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        self.assertIn('arming marker', r.stdout)

    def test_two_marked_sticks_are_refused_and_named(self):
        a = self.stick(1)
        b = self.stick(2)
        r = self.search([a, b])
        self.assertIn('NORMAL_BOOT', r.stdout, r.stdout + r.stderr)
        self.assertIn(a, r.stdout)
        self.assertIn(b, r.stdout)
        self.assertNotIn('CHOSEN=' + a, r.stdout)
        self.assertNotIn('CHOSEN=' + b, r.stdout)


# ---- I: two jobs in one boot image -------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs sh on a POSIX system')
class TwoJobsArmed(Sh):
    def boot(self, backup, flash):
        root = tempfile.mkdtemp(prefix='ramfs-', dir=self.d)
        os.makedirs(os.path.join(root, 'scripts'))
        write(os.path.join(root, 'scripts', 'functions'), '')
        gone = os.path.join(self.d, 'no-such-emmc')
        if backup is not None:
            write(os.path.join(root, 'conf', 'arco-backup.conf'), 'ARCO_BACKUP_ARMED=%d\nARCO_TARGET=%s\n' % (backup, gone))
        if flash is not None:
            write(os.path.join(root, 'conf', 'arco-flash.conf'),
                  'ARCO_FLASH_ARMED=%d\nARCO_TARGET=%s\nARCO_IMG_NAME=x.img.gz\nARCO_IMG_SHA=0\n' % (flash, gone))
        src = self.src
        for path in ('/conf/', '/sys/devices/system/cpu', '/arco_usb', '/dev/kmsg', '/scripts/functions'):
            src = src.replace(path, root + path)
        write(os.path.join(root, 'flasher'), src)
        r = subprocess.run(['sh', os.path.join(root, 'flasher')], env=self.env(), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def test_both_armed_does_neither(self):
        rc, out = self.boot(1, 1)
        self.assertEqual(rc, 0, out)
        self.assertIn('armed for BOTH', out)
        self.assertNotIn('PROOF OF LIFE', out)            # nothing of either job ran
        self.assertNotIn('is not a block device', out)

    def test_one_armed_runs_as_before(self):
        rc, out = self.boot(1, 0)
        self.assertIn('start the backup again', out)
        rc, out = self.boot(None, 1)
        self.assertIn('start the installation again', out)

    def test_a_disarmed_backup_beside_an_armed_flash_is_no_conflict(self):
        rc, out = self.boot(0, 1)
        self.assertNotIn('armed for BOTH', out)
        self.assertIn('start the installation again', out)


# ---- 2: the MCU flash asks again right before Klipper is stopped -------------------------------------------------
class McuFlashAsksAgain(guards.Rig):
    SCRIPT = os.path.join(ROOT, 'scripts', 'flash_mcus.sh')
    # Moonraker answers from a list, one state per question; standby once the list is used up
    CURL = r'''#!/bin/bash
f="$STATE/print-seq"
st=$(head -1 "$f" 2>/dev/null); tail -n +2 "$f" > "$f.n" 2>/dev/null; mv "$f.n" "$f" 2>/dev/null
echo "curl $st" >> "$CALLS"
printf '{"result": {"status": {"print_stats": {"state": "%s"}}}}\n' "${st:-standby}"
'''

    def setUp(self):
        super().setUp()
        write(os.path.join(self.stubs, 'curl'), self.CURL, 0o755)

    def states(self, *seq):
        write(os.path.join(self.state, 'print-seq'), ''.join(s + '\n' for s in seq))

    def run_menu(self, answer):
        r = subprocess.run(['bash', self.SCRIPT], env=self.env, input=answer, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=60)
        return r.returncode, r.stdout

    def test_a_print_started_while_the_menu_waited_is_not_stopped(self):
        for state in ('printing', 'paused'):
            self.setUp()
            self.states('standby', state)
            rc, out = self.run_menu('3\n')
            self.assertEqual(rc, 1, out)
            self.assertIn('This printer is %s right now' % state, out)
            self.assertEqual(self.ctl(' stop '), 0, self.log())
            self.assertEqual(self.count('curl '), 2, self.log())
            self.assertNotIn('Stopping Klipper', out)

    def test_from_the_display_the_page_gets_the_reason(self):
        self.states('standby', 'printing')
        rc, out = self.run_script([self.SCRIPT, '--ui', 'display', 'host'])
        self.assertEqual(rc, 1, out)
        self.assertIn('::fail printing', out)
        self.assertEqual(self.count('helper klipper-stop'), 0, self.log())
        self.assertNotIn('::fail aborted', out)

    def test_still_idle_it_goes_on_and_asked_twice(self):
        self.states('standby', 'standby')
        rc, out = self.run_script([self.SCRIPT, 'f407'])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.count('curl '), 2, self.log())
        self.assertEqual(self.ctl('stop klipper'), 1)

    def test_the_second_question_sits_right_before_the_stop(self):
        s = read(self.SCRIPT)
        stop = s.index('if ! priv klipper-stop')
        before = code_lines(s[s.index('trap _restore_on_abort EXIT'):stop])
        self.assertIn('refuse_if_printing', '\n'.join(before))
        self.assertEqual([l for l in before if l.strip() and not l.lstrip().startswith(('trap', 'refuse_if_printing',
                                                                                      'echo ">> Stopping'))], [])


if __name__ == '__main__':
    unittest.main()
