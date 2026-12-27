"""Audit 2026-11-26, update chain and boot: unbound-install.sh, selfupdate.sh, addon_merge.py, addon_features.py,
emergency-repair.sh, the root hook drop-in in optimize-boot.sh and the MCU check in _arco-lib.sh.

The shell tests run real bash and git against throwaway repositories, with fakes in PATH for everything that
would touch the machine. They need a POSIX system (WSL: python3 -m unittest tests.test_audit_scripts_update)."""
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
POSIX = os.name == 'posix' and shutil.which('bash') and shutil.which('git')

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def fake_bin(d, name, body):
    write(os.path.join(d, name), '#!/bin/bash\n' + body + '\n', 0o755)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def env(self, **extra):
        e = dict(os.environ, **GIT_ENV)
        e['PATH'] = self.bin + os.pathsep + e.get('PATH', '')
        e.update(extra)
        return e

    def git(self, cwd, *args):
        return subprocess.run(['git', '-C', cwd] + list(args), env=self.env(), capture_output=True,
                              text=True, check=True).stdout.strip()


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class UsbInstall(Tmp):
    """unbound-install.sh: origin/<branch> follows the bundle; an already installed kit still gets its after-step"""

    def setUp(self):
        super().setUp()
        self.mark = os.path.join(self.d, 'after.log')
        self.origin = os.path.join(self.d, 'origin')
        os.makedirs(self.origin)
        self.git(self.origin, 'init', '-q', '-b', 'main')
        write(os.path.join(self.origin, 'VERSION'), '1.0.0\n')
        # stand-in for the kit's own after-update: only records that it ran
        write(os.path.join(self.origin, 'scripts', 'selfupdate.sh'),
              '#!/bin/bash\necho "$1" >> "$AUDIT_MARK"\n', 0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-qm', 'one')
        self.kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', self.origin, self.kit], env=self.env(), check=True)
        write(os.path.join(self.origin, 'VERSION'), '1.0.1\n')
        self.git(self.origin, 'commit', '-qam', 'two')
        self.git(self.origin, 'tag', 'v1.0.1')
        self.new = self.git(self.origin, 'rev-parse', 'HEAD')
        self.bundle = os.path.join(self.d, 'kit.bundle')
        self.git(self.origin, 'bundle', 'create', self.bundle, '--all')

    def install(self):
        return subprocess.run(['bash', os.path.join(SCRIPTS, 'unbound-install.sh'), self.bundle],
                              env=self.env(ARCO_KIT=self.kit, AUDIT_MARK=self.mark),
                              capture_output=True, text=True)

    def runs_of_after(self):
        try:
            with open(self.mark) as fh:
                return fh.read().split()
        except OSError:
            return []

    def test_remote_tracking_ref_follows_the_bundle(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.new)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'origin/main'), self.new)
        self.assertEqual(self.git(self.kit, 'describe', '--tags'), 'v1.0.1')

    def test_the_same_package_again_still_runs_the_after_step(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.runs_of_after(), ['after'])
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('already installed', r.stdout)
        self.assertEqual(self.runs_of_after(), ['after', 'after'])
        self.assertEqual(self.git(self.kit, 'rev-parse', 'HEAD'), self.new)

    def test_a_newer_remote_ref_is_never_moved_back(self):
        write(os.path.join(self.origin, 'VERSION'), '1.0.2\n')
        self.git(self.origin, 'commit', '-qam', 'three')
        newer = self.git(self.origin, 'rev-parse', 'HEAD')
        self.git(self.kit, 'fetch', '-q', 'origin')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.git(self.kit, 'rev-parse', 'origin/main'), newer)


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class SelfUpdateFetch(Tmp):
    """selfupdate.sh update: a failed fetch stashes nothing, changes nothing and does not say 'Updated'"""

    def test_failed_fetch(self):
        origin = os.path.join(self.d, 'origin')
        os.makedirs(origin)
        self.git(origin, 'init', '-q', '-b', 'main')
        shutil.copy(os.path.join(SCRIPTS, 'selfupdate.sh'), os.path.join(origin, 'selfupdate.sh'))
        os.makedirs(os.path.join(origin, 'scripts'))
        shutil.move(os.path.join(origin, 'selfupdate.sh'), os.path.join(origin, 'scripts', 'selfupdate.sh'))
        self.git(origin, 'add', '-A')
        self.git(origin, 'commit', '-qm', 'one')
        kit = os.path.join(self.d, 'kit')
        subprocess.run(['git', 'clone', '-q', origin, kit], env=self.env(), check=True)
        self.git(kit, 'remote', 'set-url', 'origin', os.path.join(self.d, 'gone'))
        write(os.path.join(kit, 'mine.cfg'), 'owner edit\n')
        head = self.git(kit, 'rev-parse', 'HEAD')
        fake_bin(self.bin, 'curl', 'exit 7')
        r = subprocess.run(['bash', os.path.join(kit, 'scripts', 'selfupdate.sh'), 'update'],
                           env=self.env(), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn('Updated to', r.stdout)
        self.assertIn('Nothing was changed', r.stdout)
        self.assertEqual(self.git(kit, 'stash', 'list'), '')
        self.assertTrue(os.path.isfile(os.path.join(kit, 'mine.cfg')))
        self.assertEqual(self.git(kit, 'rev-parse', 'HEAD'), head)


def load_script_module(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AddonMergeAtomic(Tmp):
    """addon_merge.py apply: AddOn.cfg is replaced by rename from a fsynced temp file in the same folder"""

    def test_written_through_a_temp_file_and_os_replace(self):
        cfgdir = os.path.join(self.d, 'printer_data', 'config')
        cfg = os.path.join(cfgdir, 'AddOn.cfg')
        tpl = os.path.join(self.d, 'AddOn.cfg.template')
        write(cfg, '[respond]\n')
        write(tpl, '[respond]\n\n#@FEAT audit_x | test block\n[gcode_macro AUDIT_X]\ngcode:\n  M117 x\n#@ENDFEAT\n')
        mod = load_script_module('addon_merge_audit', 'addon_merge.py')
        calls = []
        real_replace = os.replace

        def spy(src, dst):
            calls.append((src, dst))
            return real_replace(src, dst)

        with mock.patch.object(sys, 'argv', ['addon_merge.py', 'apply', cfg, tpl]), \
                mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}), \
                mock.patch.object(mod.os, 'replace', side_effect=spy):
            rc = mod.main()
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1, calls)
        src, dst = calls[0]
        self.assertEqual(os.path.realpath(dst), os.path.realpath(cfg))
        self.assertEqual(os.path.dirname(os.path.realpath(src)), os.path.realpath(cfgdir))
        with open(cfg, encoding='utf-8') as fh:
            self.assertIn('[gcode_macro AUDIT_X]', fh.read())
        self.assertEqual([f for f in os.listdir(cfgdir) if f.endswith('.tmp')], [])

    def test_the_promise_in_the_comment_is_kept(self):
        with open(os.path.join(SCRIPTS, 'addon_merge.py'), encoding='utf-8') as fh:
            src = fh.read()
        self.assertIn('os.fsync', src)
        self.assertIn('os.replace', src)


class AddonFeaturesRollback(Tmp):
    """addon_features.py --apply: printer.cfg.addon.bak is the state right before THIS apply"""

    def test_stale_printer_backup_is_refreshed(self):
        addon = os.path.join(self.d, 'AddOn.cfg')
        printer = os.path.join(self.d, 'printer.cfg')
        write(addon, '#@FEAT beeper | b\n[output_pin beeper]\npin: PB2\n#@ENDFEAT\n')
        write(printer, '[printer]\nkinematics: corexy\n# newest SAVE_CONFIG\n')
        write(printer + '.addon.bak', '[printer]\nkinematics: corexy\n# OLD\n')
        mod = load_script_module('addon_features_audit', 'addon_features.py')
        mod.cmd_apply(addon, printer, '')            # beeper OFF; printer.cfg is not touched by this
        with open(printer + '.addon.bak') as fh:
            self.assertIn('newest SAVE_CONFIG', fh.read())


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class EmergencyRepairOwner(Tmp):
    """emergency-repair.sh under sudo: the repositories go to the owner of the home, never to root"""

    def test_owner_is_the_home_owner_not_root(self):
        home = os.path.join(self.d, 'home')
        kit = os.path.join(home, 'arco-unbound', 'scripts')
        os.makedirs(kit)
        shutil.copy(os.path.join(SCRIPTS, 'emergency-repair.sh'), kit)
        for sub in ('klipper', 'moonraker', 'printer_data/config'):
            os.makedirs(os.path.join(home, sub))
        write(os.path.join(home, 'printer_data', 'config', 'AddOn.cfg'), '[arco_mcu_timing]\n')
        log = os.path.join(self.d, 'chown.log')
        me = subprocess.run(['stat', '-c', '%U', home], capture_output=True, text=True).stdout.strip()
        # as under `sudo unbound`: id says root; find reports one file not owned by the expected user
        fake_bin(self.bin, 'id', 'case "$*" in "-un") echo root;; "-gn") echo root;; "-u") echo 0;; '
                                 '"-gn "*) echo "grp_${2}";; *) echo 0;; esac')
        fake_bin(self.bin, 'find', 'echo stray')
        fake_bin(self.bin, 'chown', 'echo "$*" >> "%s"' % log)
        fake_bin(self.bin, 'sudo', 'echo "sudo $*" >> "%s"' % log)
        fake_bin(self.bin, 'curl', 'exit 7')
        r = subprocess.run(['bash', os.path.join(kit, 'emergency-repair.sh'), '--no-restart'],
                           env=self.env(SUDO_USER=''), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(log) as fh:
            calls = fh.read()
        self.assertNotIn('root:root', calls)
        self.assertIn('-R %s:grp_%s ' % (me, me), calls)


class RootHookNotFatal(unittest.TestCase):
    """optimize-boot.sh guard 19: a failing or hanging root hook must not keep Klipper from starting"""

    def test_root_hook_line_has_the_ignore_prefix(self):
        with open(os.path.join(SCRIPTS, 'optimize-boot.sh'), encoding='utf-8') as fh:
            lines = [ln for ln in fh.read().splitlines() if 'root-hook.sh' in ln and 'ExecStartPre=' in ln]
        self.assertEqual(len(lines), 2, lines)          # the drop-in and its switched-off twin
        for ln in lines:
            prefix = re.search(r'ExecStartPre=([-+@:!]*)/', ln).group(1)
            self.assertIn('-', prefix, ln)
            self.assertIn('+', prefix, ln)
            self.assertIn('ExecStartPre=+', ln)          # what repair-guards.sh looks for


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class McuStateAgainstKlipper(Tmp):
    """_arco-lib.sh mcu_state: CURRENT on the host's version, DIFFERENT (works) from v0.13 on, OLD below v0.13"""

    def mcu_state(self, host, mcus):
        import json
        info = json.dumps({'result': {'software_version': host, 'state': 'ready'}})
        objs = json.dumps({'result': {'objects': list(mcus)}})
        query = json.dumps({'result': {'status': {n: {'mcu_version': v} for n, v in mcus.items()}}})
        srv = os.path.join(self.d, 'srv')
        for name, body in (('info', info), ('list', objs), ('query', query)):
            write(os.path.join(srv, name), body)
        # a stand-in for Moonraker: python3's urlopen is replaced by a sitecustomize on PYTHONPATH that answers
        # from the files above
        site = os.path.join(self.d, 'site')
        write(os.path.join(site, 'sitecustomize.py'),
              'import io, os, urllib.request\n'
              'S = %r\n'
              'def fake(url, timeout=None):\n'
              '    u = url if isinstance(url, str) else url.full_url\n'
              '    name = "info" if "/printer/info" in u else ("list" if "objects/list" in u else "query")\n'
              '    return io.BytesIO(open(os.path.join(S, name), "rb").read())\n'
              'urllib.request.urlopen = fake\n' % srv)
        lib = os.path.join(SCRIPTS, '_arco-lib.sh')
        r = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1; mcu_state', '_', lib],
                           env=self.env(PYTHONPATH=site), capture_output=True, text=True)
        return r.stdout.strip()

    def test_v0_14_mcus_are_ok(self):
        v = 'v0.14.0-12-gabcdef01'
        self.assertEqual(self.mcu_state(v + '-dirty', {'mcu': v, 'mcu toolhead': v + '-dirty'}), 'CURRENT')

    def test_v0_13_mcus_stay_ok_under_a_v0_14_host(self):
        # docs/MCU-FLASH.md: v0.13 or later works; another version than the host's is a hint, not OLD
        self.assertEqual(self.mcu_state('v0.14.0-12-gabcdef01', {'mcu': 'v0.13.0-699-gc707dd19',
                                                                  'mcu toolhead': 'v0.14.0-12-gabcdef01'}),
                         'DIFFERENT')

    def test_older_than_v0_13_is_old(self):
        self.assertEqual(self.mcu_state('v0.14.0', {'mcu': 'v0.12.0-200-g1234567', 'mcu toolhead': 'v0.14.0'}),
                         'OLD')

    def test_an_unreadable_version_is_not_guessed(self):
        self.assertEqual(self.mcu_state('v0.14.0', {'mcu': 'custom-build', 'mcu toolhead': 'v0.14.0'}), 'UNKNOWN')


if __name__ == '__main__':
    unittest.main()
