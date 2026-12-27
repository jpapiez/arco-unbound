"""Checksums in the USB update package (2026-11-27): manifest.json may carry "sha256" for a component's file and
"install_sha256" for its installer; the printer checks them before it installs anything, on the command line and
on the display. A package without them installs as before.   py -3 -m pytest tests/test_update_checksums.py

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE."""
import argparse
import asyncio
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, textfit, update                # noqa: E402
from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, lines          # noqa: E402
from test_ownpanel import make_screen, run                               # noqa: E402
from test_update import MANIFEST                                         # noqa: E402
from test_update import Base as UpdateBase                               # noqa: E402

LANGS = ownpanel.LANGS
BUNDLE, INSTALLER, TFT = 'arco-unbound-1.0.9.bundle', 'unbound-install.sh', 'arco-unbound-display-0.6.11.tft'


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def flip(path, at=0):
    """change one byte of a file, keep its size"""
    with open(path, 'r+b') as f:
        f.seek(at)
        b = f.read(1)
        f.seek(at)
        f.write(bytes([b[0] ^ 0xFF]))


class Package(unittest.TestCase):
    """a package folder with the three files and a manifest that names their checksums"""

    def setUp(self):
        self.pkg = tempfile.mkdtemp()
        self.write(BUNDLE, b'# v2 git bundle\n' + bytes(range(256)) * 5000)      # more than one read block
        self.write(INSTALLER, b'#!/bin/bash\r\necho install\r\n')                 # CRLF: raw bytes count
        self.write(TFT, b'TFT' + b'\x00\x01' * 1000)
        self.manifest = {'package': '1.0.9', 'components': [
            {'id': 'unbound', 'name': 'Unbound (Host)', 'version': '1.0.9', 'file': BUNDLE, 'install': INSTALLER,
             'sha256': self.sum(BUNDLE), 'install_sha256': self.sum(INSTALLER), 'order': 1, 'reboot': True},
            {'id': 'display', 'name': 'Display', 'version': '0.6.11', 'file': TFT, 'sha256': self.sum(TFT),
             'order': 2, 'requires': {'unbound': '>=1.0.9'}},
            {'id': 'ams', 'name': 'AMS', 'version': '25400', 'file': 'USER:FW_Arco-AMS_*.bin', 'order': 3}]}

    def write(self, name, data):
        with open(os.path.join(self.pkg, name), 'wb') as f:
            f.write(data)

    def sum(self, name):
        return sha(os.path.join(self.pkg, name))

    def comps(self, manifest=None):
        p = os.path.join(self.pkg, 'manifest.json')
        with open(p, 'w') as f:
            json.dump(manifest or self.manifest, f)
        return uu.read_manifest(p)[1]


class BadFiles(Package):
    def test_good_checksums_pass(self):
        self.assertEqual(uu.bad_files(self.comps(), self.pkg), [])

    def test_a_changed_byte_is_reported_with_its_component_and_file(self):
        for name, cid in ((TFT, 'display'), (INSTALLER, 'unbound'), (BUNDLE, 'unbound')):
            with self.subTest(name):
                self.setUp()
                comps = self.comps()
                flip(os.path.join(self.pkg, name), at=7)
                self.assertEqual(uu.bad_files(comps, self.pkg), [(cid, name, 'mismatch')])

    def test_line_endings_are_not_forgiven(self):
        comps = self.comps()
        self.write(INSTALLER, b'#!/bin/bash\necho install\n')
        self.assertEqual(uu.bad_files(comps, self.pkg), [('unbound', INSTALLER, 'mismatch')])

    def test_a_missing_file(self):
        comps = self.comps()
        os.remove(os.path.join(self.pkg, TFT))
        self.assertEqual(uu.bad_files(comps, self.pkg), [('display', TFT, 'missing')])

    def test_ids_limit_the_check(self):
        comps = self.comps()
        flip(os.path.join(self.pkg, BUNDLE))
        self.assertEqual(uu.bad_files(comps, self.pkg, ['display', 'ams']), [])
        self.assertEqual(uu.bad_files(comps, self.pkg, ['unbound']), [('unbound', BUNDLE, 'mismatch')])

    def test_without_the_fields_nothing_is_checked(self):
        for c in self.manifest['components']:
            c.pop('sha256', None)
            c.pop('install_sha256', None)
        comps = self.comps()
        flip(os.path.join(self.pkg, BUNDLE))
        os.remove(os.path.join(self.pkg, TFT))
        self.assertEqual(uu.bad_files(comps, self.pkg), [])
        self.assertTrue(all(uu.checked_files(c) == [] for c in comps.values()))

    def test_a_malformed_checksum_is_refused(self):
        for key, value in (('sha256', 'abc'), ('sha256', 'g' * 64), ('install_sha256', '0' * 63), ('sha256', 12),
                           ('sha256', ['0' * 64]), ('install_sha256', '0' * 65)):
            with self.subTest((key, value)):
                m = json.loads(json.dumps(self.manifest))
                m['components'][0][key] = value
                with self.assertRaises(ValueError):
                    self.comps(m)

    def test_upper_case_hex_is_accepted_and_kept_lower(self):
        self.manifest['components'][1]['sha256'] = self.sum(TFT).upper()
        comps = self.comps()
        self.assertEqual(comps['display']['sha256'], self.sum(TFT))
        self.assertEqual(uu.bad_files(comps, self.pkg), [])

    def test_a_user_file_is_ignored(self):
        self.manifest['components'][2]['sha256'] = 'not a checksum'          # neither refused nor used
        comps = self.comps()
        self.assertNotIn('sha256', comps['ams'])
        self.assertEqual(uu.checked_files(comps['ams']), [])
        self.assertEqual(uu.bad_files(comps, self.pkg), [])

    def test_the_block_wise_checksum_is_the_whole_file_checksum(self):
        path = os.path.join(self.pkg, BUNDLE)
        self.assertGreater(os.path.getsize(path), 1 << 20)
        self.assertEqual(uu.file_sha256(path), sha(path))


class Cli(Package):
    """cmd_apply / cmd_resume: the check comes before the first step, in a dry run as well"""

    def setUp(self):
        super().setUp()
        self.comps()
        self.mock = os.path.join(self.pkg, 'installed.json')
        with open(self.mock, 'w') as f:
            json.dump({'unbound': '1.0.8', 'display': '0.6.10', 'ams': 'V-H18-I18-F25400'}, f)
        self.calls = []
        install = {cid: (lambda cid: lambda c, pkgdir, dry: (self.calls.append(cid), 0)[1])(cid)
                   for cid in ('unbound', 'display', 'ams')}
        for target, attr, new in ((uu, 'INSTALL', install), (uu, 'PENDING', os.path.join(self.pkg, 'pending.json')),
                                  (uu, 'verify_component', lambda *a: True)):
            patcher = mock.patch.object(target, attr, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def apply(self, yes):
        args = argparse.Namespace(package=self.pkg, mock=self.mock, select='unbound,display', yes=yes)
        out = io.StringIO()
        with redirect_stdout(out):
            uu.cmd_apply(args)
        return out.getvalue()

    def test_a_damaged_file_stops_before_any_step(self):
        flip(os.path.join(self.pkg, TFT))
        for yes in (False, True):
            with self.subTest(yes=yes):
                with self.assertRaises(SystemExit) as e:
                    self.apply(yes)
                self.assertIn(TFT, str(e.exception.code))
                self.assertIn('nothing installed', str(e.exception.code))
                self.assertEqual(self.calls, [])
                self.assertFalse(os.path.exists(uu.PENDING))

    def test_a_missing_installer_stops_before_any_step(self):
        os.remove(os.path.join(self.pkg, INSTALLER))
        with self.assertRaises(SystemExit) as e:
            self.apply(False)
        self.assertIn(INSTALLER, str(e.exception.code))
        self.assertIn('missing', str(e.exception.code))
        self.assertEqual(self.calls, [])

    def test_good_files_install(self):
        out = self.apply(False)
        self.assertIn('Checksums OK: 3 file(s).', out)
        self.assertEqual(self.calls, ['unbound', 'display'])

    def test_without_checksums_one_neutral_line_and_it_installs(self):
        for c in self.manifest['components']:
            c.pop('sha256', None)
            c.pop('install_sha256', None)
        self.comps()
        out = self.apply(False)
        self.assertIn('lists no checksums', out)
        self.assertEqual(self.calls, ['unbound', 'display'])

    def test_resume_checks_the_steps_left(self):
        with open(uu.PENDING, 'w') as f:
            json.dump({'package': self.pkg, 'remaining': ['display']}, f)
        flip(os.path.join(self.pkg, BUNDLE))             # not a step of the resume: not looked at
        flip(os.path.join(self.pkg, TFT))
        args = argparse.Namespace(mock=self.mock, yes=True)
        with self.assertRaises(SystemExit) as e, redirect_stdout(io.StringIO()):
            uu.cmd_resume(args)
        self.assertIn(TFT, str(e.exception.code))
        self.assertNotIn(BUNDLE, str(e.exception.code))
        self.assertEqual(self.calls, [])
        self.assertTrue(os.path.exists(uu.PENDING))      # kept for a run with a good copy


class Display(UpdateBase):
    """the update page: nothing installed when a file differs from the manifest"""
    TFT = 'arco-unbound-2.3.0.tft'

    def with_sums(self):
        m = json.loads(json.dumps(MANIFEST))
        m['components'][0]['sha256'] = sha(os.path.join(self.pkg, 'unbound-1.4.0.tar.gz'))
        m['components'][0]['install_sha256'] = sha(os.path.join(self.pkg, 'unbound-install.sh'))
        m['components'][1]['sha256'] = sha(os.path.join(self.pkg, self.TFT))
        self.write_manifest(m)

    def display_only(self):
        self.open()
        self.tap(3)                          # AMS off
        self.go()
        self.yes()

    def test_good_checksums_install(self):
        self.with_sums()
        self.display_only()
        self.assertEqual(self.flashed, [os.path.join(self.pkg, self.TFT)])
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_a_damaged_tft_is_not_flashed(self):
        self.with_sums()
        flip(os.path.join(self.pkg, self.TFT), at=200)
        self.display_only()
        self.assertEqual(self.flashed, [])
        self.assertFalse(os.path.exists(self.marker))
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertEqual(self.body(), 'Display\rDatei beschädigt: %s\rKopiere das Paket neu auf den Stick.'
                         % self.TFT)
        self.assertEqual(self.s.confirm_back, 'system')
        self.assertIsNone(self.s.up_run)

    def test_a_damaged_installer_stops_the_whole_run_before_the_first_step(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.with_sums()
        with open(os.path.join(self.pkg, 'unbound-install.sh'), 'ab') as f:
            f.write(b'\n')
        self.display_only()
        self.assertEqual((self.ran, self.flashed, self.pending, self.verified), ([], [], [], []))
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Unbound (Host)\rDatei beschädigt: unbound-install.sh', self.body())

    def test_a_missing_installer_is_named(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.with_sums()
        os.remove(os.path.join(self.pkg, 'unbound-install.sh'))
        self.display_only()
        self.assertEqual((self.ran, self.flashed), ([], []))
        self.assertEqual(self.body(), 'Unbound (Host)\rDatei fehlt auf dem Stick\runbound-install.sh')

    def test_the_step_checks_its_own_file_right_before_it_uses_it(self):
        """the steps after the restart (update_resume) run through update_step as well"""
        self.with_sums()
        self.open()
        flip(os.path.join(self.pkg, self.TFT))
        ok, why = run(self.s.update_step(uu, 'display', self.s.up_comps['display']))
        self.assertEqual((ok, why), (False, None))       # None: the step put up its own notice
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.title(), 'Update fehlgeschlagen')
        self.assertIn('Datei beschädigt: %s' % self.TFT, self.body())

    def test_a_package_without_checksums_installs_as_before(self):
        self.display_only()                  # MANIFEST carries no checksums
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.title(), 'Update abgeschlossen')


class Texts(unittest.TestCase):
    def test_six_languages_the_font_holds_and_the_dialog_fits(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        texts = ownpanel.MSG['up_badfile']
        self.assertIs(texts, update.MSG['up_badfile'])
        self.assertEqual(len(texts), len(LANGS))
        for i, t in enumerate(texts):
            self.assertEqual(re.findall(r'%[sd]', t), ['%s'], LANGS[i])
            self.assertNotIn('"', t)
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), LANGS[i])
            # as the notice shows it: the component, then the text with the longest file name of a release
            for comp, name in (('Unbound (Host)', BUNDLE), ('Display', TFT), ('Unbound (Host)', INSTALLER)):
                body = '%s\r%s' % (comp, t % name)
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, body), (LANGS[i], body))
                self.assertLessEqual(lines(body, BODY_W), BODY_LINES, (LANGS[i], body))
            missing = 'Unbound (Host)\r%s\r%s' % (update.MSG['up_nofile'][i], INSTALLER)
            self.assertLessEqual(lines(missing, BODY_W), BODY_LINES, LANGS[i])
        for i, t in enumerate(ownpanel.MSG['upd_fail_t']):               # the title it is shown under
            font, _ = panel.fitter.font_for('confirm', 't_title', t)
            self.assertTrue(textfit.holds(font, t), LANGS[i])
            self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2, LANGS[i])

    def test_french_and_spanish_conventions(self):
        fr, es = (update.MSG['up_badfile'][LANGS.index(k)] for k in ('fr', 'es'))
        self.assertIn('endommagé : %s', fr)              # a space before the colon, as the table writes it
        self.assertIn('dañado: %s', es)


if __name__ == '__main__':
    unittest.main()
