"""The kit's version from a USB update package is compared by its number AND its commit (manifest field `commit`
of the component `unbound`): the same number on another commit is a state of its own, offered but not ticked.
Without the field, or without the installed commit, the number alone decides, as before.
py -m pytest tests/test_update_commit_compare.py"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_ownpanel import run                                            # noqa: E402
from test_update import MANIFEST, Base as PageBase                       # noqa: E402

OLD = 'aaaaaaa1111111111111111111111111111111111'[:40]
NEW = 'bbbbbbb2222222222222222222222222222222222'[:40]


def comps(commit=None, version='1.0.8'):
    c = {'unbound': {'id': 'unbound', 'name': 'Unbound (Host)', 'version': version, 'file': 'k.bundle', 'order': 1,
                     'requires': {}, 'reboot': True},
         'display': {'id': 'display', 'name': 'Display', 'version': '0.7.0', 'file': 'd.tft', 'order': 2,
                     'requires': {}}}
    if commit is not None:
        c['unbound']['commit'] = commit
    return c


class Status(unittest.TestCase):
    """the table: number equal / different x commit equal / different / missing"""

    def st(self, inst_ver, inst_commit, pkg_ver, pkg_commit):
        installed = {'unbound': inst_ver, uu.COMMIT_KEY: inst_commit}
        return uu.comp_status('unbound', comps(pkg_commit, pkg_ver)['unbound'], installed)

    def test_same_number_same_commit_is_up_to_date(self):
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', OLD), uu.STATUS_UPTODATE)

    def test_a_shortened_hash_matches_as_a_prefix(self):
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', OLD[:7]), uu.STATUS_UPTODATE)
        self.assertEqual(self.st('1.0.8', OLD[:12], '1.0.8', OLD.upper()), uu.STATUS_UPTODATE)

    def test_same_number_other_commit_is_its_own_state(self):
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', NEW), uu.STATUS_OTHER_BUILD)
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', NEW[:7]), uu.STATUS_OTHER_BUILD)

    def test_without_either_commit_the_number_decides(self):
        self.assertEqual(self.st('1.0.8', None, '1.0.8', NEW), uu.STATUS_UPTODATE)
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', None), uu.STATUS_UPTODATE)
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', 'not-a-hash'), uu.STATUS_UPTODATE)
        self.assertEqual(self.st('1.0.8', OLD, '1.0.8', 'abc'), uu.STATUS_UPTODATE)     # too short to compare

    def test_another_number_keeps_its_state_whatever_the_commit(self):
        for commit in (OLD, NEW, None):
            self.assertEqual(self.st('1.0.7', OLD, '1.0.8', commit), uu.STATUS_UPDATE)
            self.assertEqual(self.st('1.0.9', OLD, '1.0.8', commit), uu.STATUS_DOWNGRADE)

    def test_only_the_kit_compares_commits(self):
        c = comps()['display']
        c['commit'] = NEW
        self.assertEqual(uu.comp_status('display', c, {'display': '0.7.0', uu.COMMIT_KEY: OLD}), uu.STATUS_UPTODATE)


class Rows(unittest.TestCase):
    def test_other_build_is_offered_with_short_commits_but_not_ticked(self):
        rows = {r['id']: r for r in uu.status_rows(comps(NEW), {'unbound': '1.0.8', 'display': '0.7.0',
                                                                uu.COMMIT_KEY: OLD})}
        r = rows['unbound']
        self.assertEqual(r['status'], uu.STATUS_OTHER_BUILD)
        self.assertEqual((r['installed'], r['available']), ('1.0.8 (aaaaaaa)', '1.0.8 (bbbbbbb)'))
        self.assertFalse(r['default'])

    def test_rows_without_the_field_stay_as_before(self):
        rows = {r['id']: r for r in uu.status_rows(comps(), {'unbound': '1.0.8', 'display': '0.7.0',
                                                             uu.COMMIT_KEY: OLD})}
        self.assertEqual((rows['unbound']['installed'], rows['unbound']['available'], rows['unbound']['status']),
                         ('1.0.8', '1.0.8', uu.STATUS_UPTODATE))


class InstalledCommit(unittest.TestCase):
    def test_read_from_the_clone_without_network(self):
        tmp = tempfile.mkdtemp()
        run = lambda *a: subprocess.check_output(['git', '-C', tmp] + list(a), text=True,     # noqa: E731
                                                 stderr=subprocess.DEVNULL)
        try:
            run('init', '-q')
            run('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x')
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('git not usable here')
        head = run('rev-parse', 'HEAD').strip()
        with mock.patch.object(uu, 'UNBOUND_REPO', tmp):
            self.assertEqual(uu.detect_unbound_commit(), head)

    def test_no_clone_no_commit(self):
        with mock.patch.object(uu, 'UNBOUND_REPO', tempfile.mkdtemp()):
            self.assertIsNone(uu.detect_unbound_commit())

    def test_installed_versions_carry_it(self):
        with mock.patch.dict(uu.DETECT, {'unbound': lambda: '1.0.8', 'display': lambda: None, 'ams': lambda: None}), \
                mock.patch.object(uu, 'detect_unbound_commit', lambda: OLD):
            got = uu.installed_versions()
        self.assertEqual(got[uu.COMMIT_KEY], OLD)
        self.assertEqual(got['unbound'], '1.0.8')


class Verify(unittest.TestCase):
    def test_the_step_is_done_only_on_the_package_commit(self):
        with mock.patch.dict(uu.DETECT, {'unbound': lambda: '1.0.8'}), redirect_stdout(io.StringIO()):
            with mock.patch.object(uu, 'detect_unbound_commit', lambda: OLD):
                self.assertFalse(uu.verify_component('unbound', '1.0.8', NEW[:7]))
                self.assertTrue(uu.verify_component('unbound', '1.0.8', OLD[:7]))
                self.assertTrue(uu.verify_component('unbound', '1.0.8'))         # no commit named: the number

    def test_want_commit_only_for_the_kit(self):
        c = comps(NEW)
        self.assertEqual(uu.want_commit('unbound', c['unbound']), NEW)
        self.assertIsNone(uu.want_commit('unbound', comps()['unbound']))
        self.assertIsNone(uu.want_commit('display', dict(c['display'], commit=NEW)))


class HostError(unittest.TestCase):
    def test_the_installers_reason_is_kept(self):
        pkg = tempfile.mkdtemp()
        open(os.path.join(pkg, 'unbound-install.sh'), 'w').close()
        msg = ('[unbound-install] ERROR: the installed kit has commits the package does not know (its history went '
               'its own way); nothing changed\n')
        class Done(object):                                 # the installer as Popen hands it back
            pid, returncode = 0, 1

            def __init__(self, *a, **k):
                pass

            def communicate(self, timeout=None):
                return None, 'noise\n' + msg
        with mock.patch.object(uu.subprocess, 'Popen', Done), redirect_stdout(io.StringIO()), \
                mock.patch.object(sys, 'stderr', io.StringIO()) as err:
            rc = uu.install_unbound({'file': 'k.bundle'}, pkg, False)
        self.assertEqual(rc, 1)
        self.assertTrue(uu.host_error.startswith('the installed kit has commits the package does not know'))
        self.assertIn(msg, err.getvalue())                  # still on stderr for the command line and the log


class Cli(unittest.TestCase):
    def run_cmd(self, fn, **kw):
        pkg = tempfile.mkdtemp()
        m = {'package': '1.0.8', 'components': [dict(c) for c in comps(NEW).values()]}
        with open(os.path.join(pkg, 'manifest.json'), 'w') as f:
            json.dump(m, f)
        mock_file = os.path.join(pkg, 'mock.json')
        with open(mock_file, 'w') as f:
            json.dump({'unbound': '1.0.8', 'display': '0.7.0', uu.COMMIT_KEY: OLD}, f)
        args = mock.Mock(package=pkg, mock=mock_file, **kw)
        out = io.StringIO()
        with redirect_stdout(out):
            fn(args)
        return out.getvalue()

    def test_status_json_and_text(self):
        got = json.loads(self.run_cmd(uu.cmd_status, json=True))
        row = [r for r in got['components'] if r['id'] == 'unbound'][0]
        self.assertEqual((row['status'], row['installed'], row['available'], row['default']),
                         (uu.STATUS_OTHER_BUILD, '1.0.8 (aaaaaaa)', '1.0.8 (bbbbbbb)', False))
        self.assertIn('1.0.8 (bbbbbbb)', self.run_cmd(uu.cmd_status, json=False))

    def test_plan_json(self):
        got = json.loads(self.run_cmd(uu.cmd_plan, json=True, select='unbound'))
        self.assertEqual([(s['id'], s['status'], s['available']) for s in got['ordered']],
                         [('unbound', uu.STATUS_OTHER_BUILD, '1.0.8 (bbbbbbb)')])

    def test_run_steps_verifies_the_commit(self):
        seen = []
        with mock.patch.dict(uu.INSTALL, {'unbound': lambda c, d, dry: 0}), \
                mock.patch.object(uu, 'verify_component', lambda *a: (seen.append(a), True)[1]), \
                redirect_stdout(io.StringIO()):
            uu.run_steps(comps(NEW), {'unbound': '1.0.8', uu.COMMIT_KEY: OLD}, '/x', ['unbound'], False)
        self.assertEqual(seen, [('unbound', '1.0.8', NEW)])

    def test_selftest_passes_and_checks_the_commit(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertTrue(uu.selftest())
        self.assertIn('gleiche Nummer, anderer Commit', out.getvalue())


class Page(PageBase):
    """the update page: the row, the plan question, a failed host step, the resume check"""
    INSTALLED = {'unbound': '1.4.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25400',
                 getattr(uu, 'COMMIT_KEY', 'unbound_commit'): OLD}

    def with_commit(self, commit):
        m = json.loads(json.dumps(MANIFEST))
        m['components'][0]['commit'] = commit
        m['components'][0]['reboot'] = True
        self.write_manifest(m)

    def test_other_build_is_shown_and_offered_but_not_ticked(self):
        self.with_commit(NEW)
        self.open()
        self.assertEqual(self.get('t_ver1'), '1.4.0 (aaaaaaa) → 1.4.0 (bbbbbbb)')
        self.assertEqual(self.get('t_st1'), 'anderer Stand dieser Version')
        self.assertEqual(self.colour('t_st1'), 'text')
        self.assertFalse(self.ticked(1))
        self.tap(1)
        self.assertTrue(self.ticked(1))
        self.go()
        self.assertEqual(self.body(), '1. Unbound (Host)  1.4.0 (aaaaaaa) → 1.4.0 (bbbbbbb)')

    def test_same_commit_stays_up_to_date_another_does_not(self):
        self.with_commit(OLD[:7])
        self.open()
        self.assertEqual(self.get('t_ver1'), '1.4.0 → 1.4.0')
        self.assertEqual(self.get('t_st1'), 'aktuell')
        self.with_commit(NEW[:7])
        self.open()
        self.assertEqual(self.s.up_rows[0]['status'], uu.STATUS_OTHER_BUILD)

    def test_verify_gets_the_commit(self):
        self.with_commit(NEW)
        seen = []
        uu.verify_component = lambda *a: (seen.append(a), True)[1]            # restored by Base's patcher
        self.open()
        self.tap(1)
        self.go()
        self.yes()
        self.assertEqual(seen, [('unbound', '1.4.0', NEW)])

    def test_a_refused_host_step_says_the_kit_is_unchanged_and_why(self):
        self.with_commit(NEW)
        self.rc['unbound'] = 1
        why = 'the installed kit has commits the package does not know (its history went its own way); nothing changed'
        with mock.patch.object(uu, 'host_error', why):
            self.open()
            self.tap(1)
            self.go()
            self.yes()
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Der Kit blieb unverändert.', self.body())
        self.assertIn('the installed kit has commits', self.body())

    def resume(self, commit):
        pend = os.path.join(self.tmp, 'pending.json')
        with mock.patch.object(uu, 'PENDING', pend):
            with open(pend, 'w') as f:
                json.dump({'package': self.pkg, 'remaining': ['unbound']}, f)
            self.with_commit(commit)
            run(self.s.update_resume())

    def test_resume_leaves_out_only_what_has_number_and_commit(self):
        self.resume(OLD)
        self.assertNotIn(('confirm', 't_title', 'txt'), self.panel.desired)       # already there: nothing asked
        self.resume(NEW)
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Unbound (Host)  1.4.0 (aaaaaaa) → 1.4.0 (bbbbbbb)')


if __name__ == '__main__':
    unittest.main()
