"""Review of the audit fixes (2026-11-27), five findings in the scripts.

  1  selfflash/initramfs/arco-emmc-flash   klibc's gzip ends every complete stream of 4 GiB or more with rc=1 and
                                           "length error"; gzip.real is preferred, and that one alarm is a warning
                                           when the bytes written show the stream completed
  2  scripts/settings-backup.sh            the record of offered AddOn.cfg features travels with the save
  3  scripts/selfupdate.sh, unbound-install.sh
                                           a failed fast-forward gives moved-aside files their names back; no
                                           record file (mktemp) means nothing is attempted
  4  system/arco-usb-mount@.service        the start may take longer than the privacy rescue's 120 s
  5  flash_mcus.sh, install-katapult.sh, flash-buster-mcus.sh
                                           the shared lock opens another user's file read-only

The shell tests need sh, bash, git, flock and python3 on a POSIX system
(WSL: python3 -m unittest tests.test_review_fixes_scripts)."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('sh'))
GIT = POSIX and bool(shutil.which('git'))
FLOCK = POSIX and bool(shutil.which('flock'))
GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
GIB = 1024 ** 3
LOCK_SCRIPTS = [os.path.join(SCRIPTS, 'flash_mcus.sh'), os.path.join(SCRIPTS, 'install-katapult.sh'),
                os.path.join(ROOT, 'revert-to-buster', 'flash-buster-mcus.sh')]


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)


def fake(d, name, body):
    write(os.path.join(d, name), '#!/bin/sh\n' + body + '\n', 0o755)


def shell_function(text, name):
    m = re.search(r'(?ms)^[ \t]*%s\(\)\s*\{.*?^[ \t]*\}\n' % re.escape(name), text)
    assert m, name
    return m.group(0)


def code_lines(text):
    return [l for l in text.splitlines() if not l.lstrip().startswith('#')]


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(extra)
        return e

    def git(self, cwd, *args):
        return subprocess.run(['git', '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()


# ---- 1 the initramfs write and klibc's gzip -------------------------------------------------------------------
class FlasherTextChecks(unittest.TestCase):
    """runs everywhere: every decompression goes through $GZD, and gzip.real comes first"""

    def test_every_decompress_uses_the_chosen_gzip(self):
        code = code_lines(read(FLASHER))
        dc = [l for l in code if ' -dc' in l]
        self.assertGreaterEqual(len(dc), 4, dc)                   # probe, its fallback, the write, the verify
        for l in dc:
            self.assertIn('"$GZD" -dc', l)

    def test_gzip_real_is_preferred(self):
        s = read(FLASHER)
        a = s.index('\nGZD=gzip\n')
        self.assertLess(a, s.index('if [ "$JOB" = backup ]; then\n  OUTN='))   # set once, before either job
        self.assertIn('for _g in /usr/bin/gzip.real /bin/gzip.real; do', s[a:a + 200])
        hook = read(FLASHER + '.hook')
        self.assertIn('copy_exec "$_g" /usr/bin/gzip.real', hook)


@unittest.skipUnless(POSIX and shutil.which('dd'), 'needs sh and dd on a POSIX system')
class FlasherGzipChoice(Tmp):
    def pick(self, real_exists):
        s = read(FLASHER)
        a = s.index('GZD=gzip\nfor _g in')
        b = s.index('done\n', a) + len('done\n')
        real = os.path.join(self.d, 'gzip.real')
        if real_exists:
            fake(self.d, 'gzip.real', 'exit 0')
        seg = s[a:b].replace('/usr/bin/gzip.real', real).replace('/bin/gzip.real', real + '.none')
        r = subprocess.run(['sh', '-c', seg + 'echo "GZD=$GZD"'], capture_output=True, text=True)
        return r.stdout.strip(), real

    def test_real_one_when_there(self):
        out, real = self.pick(True)
        self.assertEqual(out, 'GZD=' + real)

    def test_plain_gzip_otherwise(self):
        out, _ = self.pick(False)
        self.assertEqual(out, 'GZD=gzip')


@unittest.skipUnless(POSIX and shutil.which('dd'), 'needs sh and dd on a POSIX system')
class FlasherLengthAlarm(Tmp):
    """the write and its gzip check under sh, with a gzip stand-in that passes the data through and then ends the
    way klibc's does on a complete stream of 4 GiB or more"""
    LENGTH = 'gzip: stdin: invalid compressed data--length error'

    def run_write(self, wrote, raw=0, msg=LENGTH, rc=1, real=False):
        s = read(FLASHER)
        a = s.index('written_bytes(){')
        b = s.index('\nsync\n\n# short-write guard', a)
        run = os.path.join(self.d, 'run')
        os.makedirs(run, exist_ok=True)
        seg = s[a:b].replace('/run/', run + '/')
        body = 'cat\necho "%s" >&2\nexit %d' % (msg, rc)
        name = 'gzip.real' if real else 'gzip'
        fake(self.bin, name, body)
        fake(self.bin, 'sleep', 'exit 0')
        img = os.path.join(self.d, 'img')
        with open(img, 'wb') as fh:
            fh.write(b'x' * 4096)
        # the written-sectors counter (field 7) says how much landed; every write is a full one since the
        # sparse restore went (2026-11-30), so that counter is what written_bytes reads
        statf = os.path.join(self.d, 'stat')
        write(statf, '0 0 0 0 0 0 %d 0 0 0 0\n' % (wrote // 512))
        gzd = os.path.join(self.bin, 'gzip.real') if real else 'gzip'
        prelude = ('del(){ rm -f "$@"; }\nsay(){ echo "SAY $*"; }\ntft_nobar(){ :; }\ntft_phase(){ :; }\n'
                   'tft_bar(){ :; }\npanic_shell(){ echo "PANIC $*"; exit 3; }\n'
                   'img_cat(){ cat "%s"; }\nGZD="%s"; TARGET="%s"\n'
                   'ARCO_IMG_RAW=%d; STATF="%s"; W0=0; LOGF=; C_ERR=\n'
                   % (img, gzd, os.path.join(self.d, 'emmc'), raw, statf))
        r = subprocess.run(['sh', '-c', prelude + seg + '\necho WRITTEN\n'], env=self.env(),
                           capture_output=True, text=True)
        return r

    def test_complete_stream_without_rawsize_is_a_warning(self):
        r = self.run_write(5 * GIB)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('WRITTEN', r.stdout)
        self.assertIn('treating this as a warning', r.stdout)

    def test_complete_stream_matching_rawsize_is_a_warning(self):
        r = self.run_write(6 * GIB, raw=6 * GIB)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('WRITTEN', r.stdout)

    def test_too_few_bytes_without_rawsize_stays_a_failure(self):
        r = self.run_write(3 * GIB)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('PANIC decompressing the image failed', r.stdout)

    def test_too_few_bytes_against_rawsize_stays_a_failure(self):
        r = self.run_write(5 * GIB, raw=6 * GIB)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('PANIC', r.stdout)

    def test_another_message_stays_a_failure(self):
        r = self.run_write(5 * GIB, msg='gzip: stdin: unexpected end of file')
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('PANIC', r.stdout)

    def test_another_status_stays_a_failure(self):
        r = self.run_write(5 * GIB, rc=3)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_gnu_gzip_length_error_is_real(self):
        # gzip.real compares modulo 2^32, so a length error from it is a damaged stream
        r = self.run_write(5 * GIB, real=True)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('PANIC', r.stdout)

    def test_clean_gzip_real_goes_on(self):
        r = self.run_write(10, msg='', rc=0, real=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('WRITTEN', r.stdout)


# ---- 2 the record of offered AddOn.cfg features in the settings save -------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class SeededRecordInTheSave(Tmp):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.d, 'home')
        write(os.path.join(self.home, 'printer_data', 'config', 'AddOn.cfg'), '#@FEAT a\n')
        # since 2026-11-30 the config restore puts back only a save with a printer.cfg whose includes resolve
        write(os.path.join(self.home, 'printer_data', 'config', 'printer.cfg'), '[include AddOn.cfg]\n')
        self.rec = os.path.join(self.home, '.arco-unbound', 'addon-seeded-features')
        write(self.rec, 'feat_a\nfeat_deleted\n')
        fake(self.bin, 'sudo', 'exit 1')
        fake(self.bin, 'systemctl', 'exit 0')

    def sb(self, *args, stdin=''):
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'settings-backup.sh')] + list(args),
                              env=self.env(HOME=self.home), input=stdin, capture_output=True, text=True)

    def asides(self):
        d = os.path.dirname(self.rec)
        return [n for n in os.listdir(d) if n.startswith('addon-seeded-features.pre-restore-')]

    def test_the_save_carries_the_record_and_the_restore_puts_it_back(self):
        r = self.sb('backup')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        saved = os.path.join(self.home, 'arco-settings-backup', 'system', 'addon-seeded-features.arco-unbound')
        self.assertEqual(read(saved), 'feat_a\nfeat_deleted\n')
        write(self.rec, 'feat_a\nfeat_deleted\nfeat_new\n')         # a later merge added feat_new
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(self.rec), 'feat_a\nfeat_deleted\n')  # feat_deleted stays deleted
        aside = self.asides()
        self.assertEqual(len(aside), 1, aside)
        self.assertEqual(read(os.path.join(os.path.dirname(self.rec), aside[0])), 'feat_a\nfeat_deleted\nfeat_new\n')
        self.assertIn('restored from the save', r.stdout)

    def test_an_older_save_moves_the_record_aside_and_says_so(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        os.remove(os.path.join(self.home, 'arco-settings-backup', 'system', 'addon-seeded-features.arco-unbound'))
        r = self.sb('restore-settings', stdin='y\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.rec))
        self.assertEqual(len(self.asides()), 1)
        self.assertIn('added again at the next klipper start', r.stdout)

    def test_a_record_gone_now_is_gone_from_the_next_save(self):
        self.assertEqual(self.sb('backup').returncode, 0)
        os.remove(self.rec)
        self.assertEqual(self.sb('backup').returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.home, 'arco-settings-backup', 'system',
                                                     'addon-seeded-features.arco-unbound')))


# ---- 3 moved-aside files after a failed fast-forward; no record file ---------------------------------------------
@unittest.skipUnless(GIT, 'needs bash and git on a POSIX system')
class BlockersComeBack(Tmp):
    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.d, 'origin')
        os.makedirs(self.origin)
        self.git(self.origin, 'init', '-q', '-b', 'main')
        write(os.path.join(self.origin, 'VERSION'), '1.0.0\n')
        write(os.path.join(self.origin, 'b.txt'), 'b\n')
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'), '#!/bin/bash\nexit 0\n', 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'one')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.origin, self.kit], env=self.env(), check=True)
        write(os.path.join(self.origin, 'VERSION'), '1.0.1\n')
        write(os.path.join(self.origin, 'new.txt'), 'from the kit\n')
        write(os.path.join(self.origin, 'dir', 'x'), 'from the kit\n')
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'two')
        write(os.path.join(self.kit, 'new.txt'), 'my own new.txt\n')
        self.head = self.git(self.kit, 'rev-parse', 'HEAD')

    def selfupdate(self, *funcs, call='update', **env):
        text = read(os.path.join(SCRIPTS, 'selfupdate.sh'))
        script = ('set -uo pipefail\nKIT="$1"; cd "$KIT" || exit 9\nBRANCH=main\nKEPT_REF=refs/arco/replaced-history\n'
                  'after_update(){ echo AFTER; }\n'
                  # update() notes itself in the clone-repair marker (tests/test_clone_repair.py)
                  + re.search(r'(?ms)^# >>> clone-repair >>>.*?^# <<< clone-repair <<<\n', text).group(0)
                  + ''.join(shell_function(text, f) for f in ('update', 'move_untracked_blockers',
                                                               'put_back_untracked_blockers') + funcs)
                  + call + '\n')
        return subprocess.run(['bash', '-c', script, 'u', self.kit], env=self.env(**env), capture_output=True,
                              text=True)

    def assert_untouched(self):
        self.assertEqual(read(os.path.join(self.kit, 'new.txt')), 'my own new.txt\n')
        self.assertEqual([n for n in os.listdir(self.kit) if '.local-' in n], [])

    def test_selfupdate_failed_fast_forward_puts_the_file_back(self):
        write(os.path.join(self.kit, 'own.txt'), 'own\n')
        self.git(self.kit, 'add', 'own.txt')
        self.git(self.kit, 'commit', '-qm', 'the owner went their own way')
        r = self.selfupdate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        # since 2026-12-14 own commits are refused before anything is moved aside (only forward, decided first)
        self.assertIn('own commits?', r.stdout)
        self.assert_untouched()

    def test_selfupdate_without_a_record_file_changes_nothing(self):
        fake(self.bin, 'mktemp', 'exit 1')
        write(os.path.join(self.kit, 'b.txt'), 'b, edited\n')
        r = self.selfupdate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Nothing was changed', r.stdout)
        self.assert_untouched()
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.head)
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')
        self.assertEqual(read(os.path.join(self.kit, 'b.txt')), 'b, edited\n')

    def test_bridge_without_a_record_file_changes_nothing(self):
        fake(self.bin, 'mktemp', 'exit 1')
        write(os.path.join(self.kit, 'b.txt'), 'b, edited\n')
        self.git(self.kit, 'fetch', '-q', 'origin')
        new = self.git(self.kit, 'rev-parse', 'origin/main')
        r = self.selfupdate('bridge_update', call='bridge_update "%s" "%s"' % (self.head, new))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Nothing was changed', r.stdout)
        self.assert_untouched()
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.head)

    def bundle(self):
        b = os.path.join(self.d, 'kit.bundle')
        self.git(self.origin, 'bundle', 'create', b, '--all')
        return b

    def install(self, **env):
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'unbound-install.sh'), self.bundle()],
                              env=self.env(ARCO_KIT=self.kit, **env), capture_output=True, text=True)

    def test_usb_failed_fast_forward_puts_the_file_back(self):
        # an untracked FILE named dir stands where the package brings dir/x: not moved (dir/x does not exist),
        # and the fast-forward refuses -- after new.txt was already moved aside
        write(os.path.join(self.kit, 'dir'), 'my own file named dir\n')
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('fast-forward failed', r.stderr)
        self.assert_untouched()
        self.assertEqual(read(os.path.join(self.kit, 'dir')), 'my own file named dir\n')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.head)

    def test_usb_without_a_record_file_changes_nothing(self):
        fake(self.bin, 'mktemp', 'exit 1')
        write(os.path.join(self.kit, 'b.txt'), 'b, edited\n')
        r = self.install()
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('nothing changed', r.stderr)
        self.assert_untouched()
        self.assertEqual(self.git(self.kit, 'stash', 'list'), '')
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.head)


# ---- 4 the USB mount unit's start timeout -----------------------------------------------------------------------
class UsbMountTimeout(unittest.TestCase):
    def test_start_outlasts_the_privacy_rescue(self):
        unit = read(os.path.join(ROOT, 'system', 'arco-usb-mount@.service'))
        m = re.search(r'(?m)^TimeoutStartSec=(\d+)$', unit)
        self.assertTrue(m, unit)
        helper = read(os.path.join(ROOT, 'system', 'arco-usb-mount'))
        t = [int(x) for x in re.findall(r'timeout (\d+) "\$PRIVACY_HELPER"', helper)]
        self.assertTrue(t)
        self.assertGreater(int(m.group(1)), max(t))
        self.assertEqual(int(m.group(1)), 180)


# ---- 5 the shared MCU flash lock --------------------------------------------------------------------------------
class LockTextChecks(unittest.TestCase):
    def test_the_same_function_in_all_three(self):
        funcs = {shell_function(read(p), 'mcu_lock_open') for p in LOCK_SCRIPTS}
        self.assertEqual(len(funcs), 1, funcs)
        for p in LOCK_SCRIPTS:
            for l in code_lines(read(p)):
                self.assertNotIn('exec 9>/run/lock', l, p)

    def test_the_inline_katapult_call_takes_no_lock(self):
        s = read(LOCK_SCRIPTS[1])
        a = s.index('if [ "${ARCO_KATAPULT_INLINE:-0}" != 1 ]; then\n  mcu_lock_open')
        self.assertEqual(s.count('\nmcu_lock_open\n') + s.count('\n  mcu_lock_open\n'), 1)
        self.assertGreater(a, s.index('mcu_lock_open(){'))


@unittest.skipUnless(FLOCK and os.name == 'posix' and os.geteuid() != 0, 'needs flock, as a user other than root')
class LockOpens(Tmp):
    def run_lock(self, script, umask='022', hold=None):
        func = shell_function(read(LOCK_SCRIPTS[0]), 'mcu_lock_open')
        self.lock = os.path.join(self.d, 'run-lock', 'arco-mcuflash.lock')
        self.fallback = os.path.join(self.d, 'tmp', 'arco-mcuflash.lock')
        os.makedirs(os.path.dirname(self.lock), exist_ok=True)
        os.makedirs(os.path.dirname(self.fallback), exist_ok=True)
        func = func.replace('/run/lock/arco-mcuflash.lock', self.lock).replace('/tmp/arco-mcuflash.lock',
                                                                                self.fallback)
        held = None
        if hold:
            import fcntl
            held = open(hold, 'r')
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            return subprocess.run(['bash', '-c', 'umask %s\n%s%s' % (umask, func, script)], capture_output=True,
                                  text=True)
        finally:
            if held:
                held.close()

    def make_foreign(self):
        # a file this user may not open for writing: what fs.protected_regular makes of another user's lock
        os.makedirs(os.path.join(self.d, 'run-lock'), exist_ok=True)
        p = os.path.join(self.d, 'run-lock', 'arco-mcuflash.lock')
        write(p, '')
        os.chmod(p, 0o444)
        return p

    def test_an_existing_file_is_opened_read_only_and_excludes(self):
        p = self.make_foreign()
        r = self.run_lock('mcu_lock_open || echo NOOPEN\nreadlink /proc/$$/fd/9\n'
                          'flock -n 9 && echo GOT || echo BUSY\n', hold=p)
        self.assertNotIn('NOOPEN', r.stdout)
        self.assertIn(p, r.stdout)                                  # the shared file, not the fallback
        self.assertIn('BUSY', r.stdout)

    def test_an_existing_file_can_be_taken_when_free(self):
        p = self.make_foreign()
        r = self.run_lock('mcu_lock_open; flock -n 9 && echo GOT || echo BUSY\n')
        self.assertIn('GOT', r.stdout, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'tmp', 'arco-mcuflash.lock')))
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o444)

    def test_a_missing_file_is_created_readable_for_the_other_user(self):
        r = self.run_lock('mcu_lock_open && flock -n 9 && echo GOT\n', umask='077')
        self.assertIn('GOT', r.stdout, r.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(self.lock).st_mode), 0o644)

    def test_stderr_of_the_script_stays_visible(self):
        r = self.run_lock('mcu_lock_open; echo STILL-HERE >&2\n')
        self.assertIn('STILL-HERE', r.stderr)


if __name__ == '__main__':
    unittest.main()
