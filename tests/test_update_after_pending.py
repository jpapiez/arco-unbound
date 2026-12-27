"""A kit whose after-update failed is not up to date (2026-11-30). scripts/unbound-install.sh writes
.arco-unbound/kit-after-update-pending beside the kit (commit=<sha>) once the kit's files are the package's, and
removes it only after `selfupdate.sh after` returned 0. While that marker names the kit's current HEAD, the kit row
of the update page is offered and ticked, so the same package run again repeats the after-update. A marker for
another commit (stale), a missing or an unreadable one changes nothing.
py -m pytest tests/test_update_after_pending.py"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, update                                   # noqa: E402
from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_ownpanel import run                                            # noqa: E402
from test_update import Base as PageBase                                 # noqa: E402

HEAD = 'aaaaaaa1111111111111111111111111111111111'[:40]
OTHER = 'bbbbbbb2222222222222222222222222222222222'[:40]


def comps(commit=HEAD, version='1.0.8'):
    c = {'unbound': {'id': 'unbound', 'name': 'Unbound (Host)', 'version': version, 'file': 'k.bundle', 'order': 1,
                     'requires': {}, 'reboot': True},
         'display': {'id': 'display', 'name': 'Display', 'version': '0.7.0', 'file': 'd.tft', 'order': 2,
                     'requires': {}}}
    if commit is not None:
        c['unbound']['commit'] = commit
    return c


class Kit(unittest.TestCase):
    """a kit folder with the marker beside it, as the installer leaves it; HEAD and the versions are stand-ins"""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.kit = os.path.join(self.home, 'arco-unbound')
        os.makedirs(self.kit)
        self.marker = os.path.join(self.home, '.arco-unbound', 'kit-after-update-pending')
        self.head = HEAD
        for target, attr, new in ((uu, 'UNBOUND_REPO', self.kit),
                                  (uu, 'detect_unbound_commit', lambda: self.head)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(uu.DETECT, {'unbound': lambda: '1.0.8', 'display': lambda: '0.7.0',
                                        'ams': lambda: None})
        p.start()
        self.addCleanup(p.stop)

    def write_marker(self, commit, raw=None):
        os.makedirs(os.path.dirname(self.marker), exist_ok=True)
        with open(self.marker, 'wb') as f:
            f.write(raw if raw is not None else ('commit=%s\ntime=2026-11-30T10:00:00Z\n' % commit).encode())

    def row(self, pkg=None):
        rows = {r['id']: r for r in uu.status_rows(pkg or comps(), uu.installed_versions())}
        return rows['unbound']


class Status(Kit):
    def test_a_marker_for_head_makes_the_kit_not_done_and_ticked(self):
        self.write_marker(HEAD)
        r = self.row()
        self.assertNotEqual(r['status'], uu.STATUS_UPTODATE)
        self.assertTrue(r['default'])
        self.assertEqual(r['status'], uu.STATUS_UNFINISHED)
        self.assertEqual((r['installed'], r['available']), ('1.0.8', '1.0.8'))

    def test_a_short_or_upper_case_hash_in_the_marker_matches_too(self):
        self.write_marker(HEAD[:12].upper())
        self.assertEqual(self.row()['status'], uu.STATUS_UNFINISHED)

    def test_a_package_without_its_commit_is_not_done_either(self):
        self.write_marker(HEAD)
        self.assertEqual(self.row(comps(None))['status'], uu.STATUS_UNFINISHED)

    def test_a_stale_marker_is_ignored(self):
        self.write_marker(OTHER)
        r = self.row()
        self.assertEqual(r['status'], uu.STATUS_UPTODATE)
        self.assertFalse(r['default'])

    def test_no_marker_changes_nothing(self):
        r = self.row()
        self.assertEqual((r['status'], r['default']), (uu.STATUS_UPTODATE, False))

    def test_an_unreadable_marker_changes_nothing(self):
        for raw in (b'', b'time=2026-11-30T10:00:00Z\n', b'commit=\n', b'commit=not-a-hash\n', b'\xff\xfe\x00garbage'):
            self.write_marker(None, raw)
            self.assertEqual(self.row()['status'], uu.STATUS_UPTODATE, raw)
        os.remove(self.marker)
        os.makedirs(self.marker)                                    # a folder where the file belongs
        self.assertEqual(self.row()['status'], uu.STATUS_UPTODATE)

    def test_an_unknown_head_changes_nothing(self):
        self.write_marker(HEAD)
        self.head = None
        self.assertEqual(self.row()['status'], uu.STATUS_UPTODATE)

    def test_other_states_keep_theirs(self):
        self.write_marker(HEAD)
        self.assertEqual(self.row(comps(HEAD, '1.0.9'))['status'], uu.STATUS_UPDATE)
        self.assertEqual(self.row(comps(HEAD, '1.0.7'))['status'], uu.STATUS_DOWNGRADE)
        self.assertEqual(self.row(comps(OTHER))['status'], uu.STATUS_OTHER_BUILD)

    def test_only_the_kit_reads_it(self):
        self.write_marker(HEAD)
        rows = {r['id']: r for r in uu.status_rows(comps(), uu.installed_versions())}
        self.assertEqual(rows['display']['status'], uu.STATUS_UPTODATE)

    def test_installed_versions_carry_the_marker_commit(self):
        self.write_marker(HEAD)
        self.assertEqual(uu.installed_versions()[uu.AFTER_KEY], HEAD)
        os.remove(self.marker)
        self.assertIsNone(uu.installed_versions()[uu.AFTER_KEY])

    def test_the_marker_path_is_the_installers(self):
        self.assertEqual(os.path.normcase(uu.after_pending_path()), os.path.normcase(self.marker))
        with open(os.path.join(ROOT, 'scripts', 'unbound-install.sh')) as f:
            self.assertIn('/.arco-unbound/kit-after-update-pending"', f.read())


class Verify(Kit):
    def test_the_step_is_not_done_while_the_marker_names_head(self):
        with redirect_stdout(io.StringIO()):
            self.write_marker(HEAD)
            self.assertFalse(uu.verify_component('unbound', '1.0.8', HEAD))
            self.assertFalse(uu.verify_component('unbound', '1.0.8'))
            self.write_marker(OTHER)                                # stale
            self.assertTrue(uu.verify_component('unbound', '1.0.8', HEAD))
            os.remove(self.marker)
            self.assertTrue(uu.verify_component('unbound', '1.0.8', HEAD))
            self.write_marker(HEAD)
            self.assertTrue(uu.verify_component('display', '0.7.0'))   # only the kit


class Cli(Kit):
    def test_status_json(self):
        self.write_marker(HEAD)
        pkg = tempfile.mkdtemp()
        with open(os.path.join(pkg, 'manifest.json'), 'w') as f:
            json.dump({'package': '1.0.8', 'components': list(comps().values())}, f)
        out = io.StringIO()
        with redirect_stdout(out):
            uu.cmd_status(mock.Mock(package=pkg, mock=None, json=True))
        row = [r for r in json.loads(out.getvalue())['components'] if r['id'] == 'unbound'][0]
        self.assertEqual((row['status'], row['default']), (uu.STATUS_UNFINISHED, True))


class Page(PageBase):
    """the update page with the installed versions as installed_versions hands them over"""
    INSTALLED = {'unbound': '1.4.0', 'display': '2.3.0', 'ams': 'V-H18-I18-F25400', 'unbound_commit': HEAD,
                 'unbound_after_pending': HEAD}

    def test_the_kit_row_is_offered_ticked_and_installed_again(self):
        self.open()
        self.assertEqual(self.get('t_ver1'), '1.4.0 → 1.4.0')
        self.assertEqual(self.get('t_st1'), 'Update nicht abgeschlossen')
        self.assertEqual(self.colour('t_st1'), 'accent_hi')
        self.assertTrue(self.ticked(1))
        self.assertEqual(self.s.up_sel, {'unbound'})
        self.go()
        self.assertEqual(self.body(), '1. Unbound (Host)  1.4.0 → 1.4.0')
        self.yes()
        self.assertEqual(self.ran, [('unbound', False)])

    def test_a_stale_marker_leaves_the_row_up_to_date(self):
        self.INSTALLED = dict(self.INSTALLED, unbound_after_pending=OTHER)
        self.open()
        self.assertEqual(self.get('t_st1'), 'aktuell')
        self.assertFalse(self.ticked(1))

    def test_resume_keeps_the_kit_step(self):
        pend = os.path.join(self.tmp, 'pending.json')
        with mock.patch.object(uu, 'PENDING', pend):
            with open(pend, 'w') as f:
                json.dump({'package': self.pkg, 'remaining': ['unbound']}, f)
            run(self.s.update_resume())
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Unbound (Host)  1.4.0 → 1.4.0')


class Texts(unittest.TestCase):
    def test_the_state_fits_its_field_in_every_language(self):
        import asyncio
        from arcoscreen import ownpanel, textfit
        from test_audit_small_display import lines
        from test_ownpanel import make_screen
        asyncio.set_event_loop(asyncio.new_event_loop())
        make_screen(tempfile.mkdtemp())
        texts = update.MSG['up_st_unfinished']
        self.assertEqual(len(texts), 6)
        st_w, st_h = own_hmi.SIZES['update']['t_st1']
        st_font = own_hmi.FONTS['update']['t_st1']
        for i, t in enumerate(texts):
            self.assertTrue(textfit.holds(st_font, t), ownpanel.LANGS[i])
            self.assertLessEqual(lines(t, st_w - 2), st_h // 25, (ownpanel.LANGS[i], t))


if __name__ == '__main__':
    unittest.main()
