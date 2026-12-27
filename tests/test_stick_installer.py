"""selfflash/stick-installer.sh.in, the wrapper on the USB stick, audit 2026-11-30:

  * the image comes from the stick the wrapper runs from: the installer gets ARCO_STICK_NAME as an absolute path
    to the file that was run -- started by a relative name, from another directory, or as a repaired CRLF copy;
  * an older ~/selfflash is never removed before the new tool is in place: the payload is unpacked beside it
    (~/selfflash.new), checked (the files the flasher needs, the SHA256SUMS the package carries) and swapped in
    by rename. A write error, a checksum mismatch or a missing file leaves the old tool as it was and says so;
    an old tool left under ~/selfflash.old by an interrupted swap is put back.

The wrapper is built from the template the way the release build does it (header values filled in, payload
appended as base64) around a stand-in installer that records what it was started with. Nothing runs as root:
stand-ins for id and getent in front of PATH, the printer user's home is a temp directory.
   python3 -m unittest tests.test_stick_installer   (POSIX only)
"""
import base64
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, 'selfflash', 'stick-installer.sh.in')
MARKER = '__ARCO_UNBOUND_PAYLOAD_BELOW__'
POSIX = os.name == 'posix' and all(shutil.which(t) for t in ('sh', 'bash', 'base64', 'sha256sum', 'tar', 'gzip'))

STAND_IN = '''#!/bin/bash
{ printf 'ARG=%s\\n' "$@"; printf 'STICK=%s\\n' "${ARCO_STICK_NAME:-}"; printf 'SELF=%s\\n' "$0"; } > "$ARGS_OUT"
'''
HOOK = 'hook (new)\n'
FLASH = 'flash (new)\n'


def payload(files):
    """a payload.tar.gz from {name: text}; SHA256SUMS=True adds the sums the release build writes"""
    files = dict(files)
    if files.get('SHA256SUMS') is True:
        del files['SHA256SUMS']
        files['SHA256SUMS'] = ''.join('%s  %s\n' % (hashlib.sha256(v.encode()).hexdigest(), k)
                                      for k, v in sorted(files.items()))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, text in sorted(files.items()):
            data = text.encode()
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = 0o755 if name.endswith('.sh') or 'arco-emmc' in name else 0o644
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def full_payload(**over):
    files = {'install-unbound.sh': STAND_IN, 'initramfs/arco-emmc-flash': FLASH,
             'initramfs/arco-emmc-flash.hook': HOOK, 'initramfs/arco-tft-art.txt': 'art\n', 'SHA256SUMS': True}
    files.update(over)
    return payload({k: v for k, v in files.items() if v is not None})


def wrapper(blob):
    with open(TEMPLATE, encoding='utf-8') as fh:
        text = fh.read().replace('\r', '')
    text = text.replace('@PAYLOAD_SHA256@', hashlib.sha256(blob).hexdigest()).replace('@KIT_COMMIT@', 'test')
    assert text.rstrip('\n').endswith(MARKER)
    b64 = base64.b64encode(blob).decode()
    return text + ''.join(b64[i:i + 76] + '\n' for i in range(0, len(b64), 76))


@unittest.skipUnless(POSIX, 'needs sh, bash, base64, sha256sum, tar and gzip on a POSIX system')
class StickInstaller(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.bin = os.path.join(self.t, 'bin')
        self.home = os.path.join(self.t, 'home')
        self.stick = os.path.join(self.t, 'stick')
        for d in (self.bin, self.home, self.stick):
            os.makedirs(d)
        self.dest = os.path.join(self.home, 'selfflash')
        self.args_out = os.path.join(self.t, 'args')
        self.tool('id', '[ "$1" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id "$@"\n')
        self.tool('getent', 'echo "arcotest:x:1000:1000::%s:/bin/sh"\n' % self.home)

    def tool(self, name, body):
        p = os.path.join(self.bin, name)
        with open(p, 'w', newline='\n') as fh:
            fh.write('#!/bin/sh\n' + body)
        os.chmod(p, 0o755)

    def failing_tar(self):
        self.tool('tar', 'case " $* " in *" -xzf "*) echo "tar: write error: No space left on device" >&2; exit 2;; esac\n'
                         'exec %s "$@"\n' % shutil.which('tar'))

    def put(self, blob=None, crlf=False):
        text = wrapper(full_payload() if blob is None else blob)
        if crlf:
            text = text.replace('\n', '\r\n')
        p = os.path.join(self.stick, 'install-unbound.sh')
        with open(p, 'w', newline='') as fh:
            fh.write(text)
        return p

    def old_tool(self, where=None):
        d = where or self.dest
        os.makedirs(os.path.join(d, 'initramfs'))
        for rel in ('install-unbound.sh', 'initramfs/arco-emmc-flash', 'initramfs/arco-emmc-flash.hook', 'stale.txt'):
            with open(os.path.join(d, rel), 'w') as fh:
                fh.write('old\n')

    def run_it(self, cmd, cwd=None):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), SUDO_USER='arcotest',
                   ARGS_OUT=self.args_out)
        env.pop('ARCO_STICK_NAME', None)
        return subprocess.run(cmd, cwd=cwd or self.stick, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)

    def started(self):
        if not os.path.exists(self.args_out):
            return None
        with open(self.args_out) as fh:
            return fh.read().splitlines()

    def read(self, *rel):
        with open(os.path.join(self.dest, *rel)) as fh:
            return fh.read()

    def assert_old_kept(self, r):
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read('install-unbound.sh'), 'old\n')
        self.assertEqual(self.read('stale.txt'), 'old\n')
        self.assertIn('Nothing in %s was changed' % self.dest, r.stderr)
        self.assertFalse(os.path.exists(self.dest + '.new'))
        self.assertIsNone(self.started(), 'the installer must not start after a failed unpack')

    # ---- which stick ------------------------------------------------------------------------------------
    def test_started_by_relative_name_passes_its_own_stick(self):
        self.put()
        r = self.run_it(['sh', 'install-unbound.sh', '--arm'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.started(), ['ARG=--arm', 'STICK=%s' % os.path.join(self.stick, 'install-unbound.sh'),
                                          'SELF=%s' % os.path.join(self.dest, 'install-unbound.sh')])

    def test_started_from_another_directory_passes_the_stick_not_the_cwd(self):
        self.put()
        r = self.run_it(['sh', os.path.join('..', 'stick', 'install-unbound.sh')], cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('STICK=%s' % os.path.join(self.stick, 'install-unbound.sh'), self.started())

    def test_a_crlf_copy_still_names_the_stick_not_its_repaired_temp_file(self):
        self.put(crlf=True)
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('STICK=%s' % os.path.join(self.stick, 'install-unbound.sh'), self.started())

    def test_arguments_go_through_unchanged(self):
        self.put()
        r = self.run_it(['sh', 'install-unbound.sh', '--usb', '/media/x', '--image', 'a b.img.gz'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.started()[:4], ['ARG=--usb', 'ARG=/media/x', 'ARG=--image', 'ARG=a b.img.gz'])

    # ---- the swap ---------------------------------------------------------------------------------------
    def test_a_new_tool_replaces_the_old_one_completely(self):
        self.old_tool()
        self.put()
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read('initramfs', 'arco-emmc-flash.hook'), HOOK)
        self.assertFalse(os.path.exists(os.path.join(self.dest, 'stale.txt')), 'a stale file survived the swap')
        self.assertTrue(os.access(os.path.join(self.dest, 'install-unbound.sh'), os.X_OK))
        self.assertFalse(os.path.exists(self.dest + '.new'))
        self.assertFalse(os.path.exists(self.dest + '.old'))

    def test_a_write_error_while_unpacking_keeps_the_old_tool(self):
        self.old_tool()
        self.put()
        self.failing_tar()
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assert_old_kept(r)
        self.assertIn('could not unpack', r.stderr)

    def test_unpacked_files_that_miss_their_checksums_keep_the_old_tool(self):
        self.old_tool()
        blob = full_payload(SHA256SUMS='%s  install-unbound.sh\n' % ('0' * 64))
        self.put(blob)
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assert_old_kept(r)
        self.assertIn('does not match its checksums', r.stderr)

    def test_a_package_without_a_needed_file_keeps_the_old_tool(self):
        self.old_tool()
        self.put(full_payload(**{'initramfs/arco-emmc-flash.hook': None}))
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assert_old_kept(r)
        self.assertIn('incomplete', r.stderr)

    def test_a_package_without_sums_still_installs(self):
        self.put(full_payload(SHA256SUMS=None))
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read('initramfs', 'arco-emmc-flash'), FLASH)

    def test_an_interrupted_swap_gets_the_old_tool_back(self):
        # the old tool sits under ~/selfflash.old, ~/selfflash is missing: a run that died between the renames
        self.old_tool(self.dest + '.old')
        self.put()
        self.failing_tar()
        r = self.run_it(['sh', 'install-unbound.sh'])
        self.assert_old_kept(r)
        self.assertFalse(os.path.exists(self.dest + '.old'))

    def test_the_old_tool_is_not_removed_before_unpacking(self):
        with open(TEMPLATE, encoding='utf-8') as fh:
            text = fh.read()
        self.assertNotIn('rm -rf "$DEST"', text)


if __name__ == '__main__':
    unittest.main()
