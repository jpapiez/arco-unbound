"""scripts/lock-default-root.sh: root's password is locked once, and only while it is still the base image's
default (2026-11-27).

The script has fixed paths and a fixed PATH (it runs as root from optimize-boot.sh), so the test runs a COPY with
exactly those lines pointed at a temporary tree and at stand-ins for id, passwd and date. Needs bash, awk and perl
with a crypt() that knows SHA-512 hashes (WSL: python3 -m unittest tests.test_lock_default_root).

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'lock-default-root.sh')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('perl') and shutil.which('awk')
FIXED = ('PATH=/usr/sbin:/usr/bin:/sbin:/bin', 'SHADOW=/etc/shadow', 'STAMP=/var/lib/arco-unbound/root-login')


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def crypt(password, salt='$6$arcotest$'):
    out = subprocess.run(['perl', '-e', 'print crypt($ARGV[0], $ARGV[1])', password, salt], capture_output=True,
                         text=True, check=True).stdout
    assert out.startswith('$6$'), out
    return out


class Text(unittest.TestCase):
    def test_fixed_lines_and_no_environment_switches(self):
        text = read(SCRIPT)
        for line in FIXED:
            self.assertEqual(text.count('\n' + line + '\n'), 1, line)
        self.assertNotIn('${ARCO_', text)                      # root code: nothing taken from the environment

    def test_the_root_side_run_calls_it_and_counts_a_failure(self):
        boot = read(os.path.join(ROOT, 'scripts', 'optimize-boot.sh'))
        self.assertIn('_RL_SRC="$SELFDIR/lock-default-root.sh"', boot)
        self.assertIn('bash "$_RL_SRC" || step_failed', boot)

    def test_the_faq_says_how_to_get_root_back(self):
        faq = read(os.path.join(ROOT, 'docs', 'FAQ.md'))
        self.assertIn('**Can I log in as root?**', faq)
        self.assertIn('`sudo passwd root`', faq)
        self.assertIn('`sudo passwd -l root`', faq)


@unittest.skipUnless(POSIX, 'needs bash, awk and perl')
class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.shadow = os.path.join(self.tmp, 'shadow')
        self.stamp = os.path.join(self.tmp, 'state', 'root-login')
        self.bin = os.path.join(self.tmp, 'bin')
        os.makedirs(self.bin)
        self.uid = '0'
        self.fake('id', 'echo "$FAKE_UID"')
        # passwd -l root: what the real one does to the entry
        self.fake('passwd', '[ "$1" = -l ] && [ "$2" = root ] || exit 2\n'
                            '[ -n "${FAKE_PASSWD_FAILS:-}" ] && exit 1\n'
                            'echo called >> "%s/passwd.calls"\n'
                            'sed -i \'s/^root:\\([^!]\\)/root:!\\1/\' "%s"' % (self.tmp, self.shadow))
        text = read(SCRIPT)
        for line, new in zip(FIXED, ('PATH=%s:/usr/sbin:/usr/bin:/sbin:/bin' % self.bin, 'SHADOW=' + self.shadow,
                                     'STAMP=' + self.stamp)):
            text = text.replace('\n' + line + '\n', '\n' + new + '\n')
        self.copy = os.path.join(self.tmp, 'lock.sh')
        with open(self.copy, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('#!/bin/bash\n' + body + '\n')
        os.chmod(path, 0o755)

    def entry(self, field):
        with open(self.shadow, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('daemon:*:19000:0:99999:7:::\nroot:%s:20587:0:99999:7:::\nmks:%s:20587:0:99999:7:::\n'
                     % (field, crypt('makerbase')))

    def field(self, user='root'):
        for line in read(self.shadow).splitlines():
            if line.startswith(user + ':'):
                return line.split(':')[1]

    def run_it(self, **env):
        e = dict(os.environ, FAKE_UID=self.uid, **env)
        return subprocess.run(['bash', self.copy], capture_output=True, text=True, env=e)

    def calls(self):
        p = os.path.join(self.tmp, 'passwd.calls')
        return len(read(p).splitlines()) if os.path.exists(p) else 0

    def test_default_password_is_locked_and_stamped(self):
        self.entry(crypt('1234'))
        mks = self.field('mks')
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.field().startswith('!$6$'), self.field())
        self.assertEqual(self.field('mks'), mks)                     # the printer's user is not touched
        self.assertTrue(read(self.stamp).startswith('locked '))
        self.assertIn('locked', r.stdout)
        self.assertIn('sudo passwd root', r.stdout)

    def test_an_own_password_is_left_alone(self):
        own = crypt('something of my own')
        self.entry(own)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.field(), own)
        self.assertEqual(self.calls(), 0)
        self.assertTrue(read(self.stamp).startswith('own-password '))

    def test_once_per_printer_the_default_set_again_on_purpose_stays(self):
        self.entry(crypt('1234'))
        self.assertEqual(self.run_it().returncode, 0)
        self.entry(crypt('1234'))                                    # the owner unlocked it with the old password
        r = self.run_it()
        self.assertEqual((r.returncode, r.stdout), (0, ''))
        self.assertFalse(self.field().startswith('!'))
        self.assertEqual(self.calls(), 1)

    def test_locked_already_and_no_password(self):
        for field, word in (('!' + crypt('1234'), 'was-locked'), ('*', 'was-locked'), ('', 'no-password')):
            if os.path.exists(self.stamp):
                os.remove(self.stamp)
            self.entry(field)
            r = self.run_it()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.field(), field)
            self.assertTrue(read(self.stamp).startswith(word + ' '), field)
        self.assertEqual(self.calls(), 0)

    def test_cannot_tell_means_no_stamp_and_a_failure(self):
        self.entry('$nosuchtype$abc$def')                             # a hash type crypt() does not know
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertFalse(os.path.exists(self.stamp))
        self.assertEqual(self.calls(), 0)
        self.assertIn('cannot be compared', r.stdout)

    def test_a_lock_that_does_not_take_is_a_failure_and_is_tried_again(self):
        self.entry(crypt('1234'))
        r = self.run_it(FAKE_PASSWD_FAILS='1')
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertFalse(os.path.exists(self.stamp))
        self.assertIn('WARN', r.stdout)
        r = self.run_it()                                            # the next run locks it
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(self.field().startswith('!'))

    def test_not_root_or_no_entry_changes_nothing(self):
        self.entry(crypt('1234'))
        self.uid = '1000'
        r = self.run_it()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(self.stamp))
        self.uid = '0'
        with open(self.shadow, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('daemon:*:19000:0:99999:7:::\n')
        r = self.run_it()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(self.stamp))
        self.assertEqual(self.calls(), 0)


if __name__ == '__main__':
    unittest.main()
