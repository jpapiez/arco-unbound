"""The steps saved for after the host step's restart (update_resume) belong to the package the update began with:
the saved job carries the manifest's checksum, and the resume runs the same plan checks as the update page before it
asks. Another package at the same path, or one whose plan the page would refuse, is not installed and the job is
dropped (2026-11-30).   py tests/test_update_resume_bound.py"""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, update                                   # noqa: E402
from arcoscreen import updatepkg as uu                                   # noqa: E402
from test_update import MANIFEST, Base                                   # noqa: E402
from test_update_host_errors import flat                                 # noqa: E402

SAVE_PENDING = uu.save_pending           # the real one: Base replaces it with a recorder


def manifest(**display):
    """MANIFEST with the display entry changed"""
    m = json.loads(json.dumps(MANIFEST))
    m['components'][1].update(display)
    return m


class ResumeBound(Base):
    def setUp(self):
        super().setUp()
        self.pend = os.path.join(self.tmp, 'pending.json')
        for target, attr, new in ((uu, 'PENDING', self.pend), (update, 'RESUME_WAIT', 0)):
            patcher = mock.patch.object(target, attr, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def manifest_sha(self):
        return uu.file_sha256(os.path.join(self.pkg, 'manifest.json'))

    def save(self, remaining, **extra):
        job = {'package': self.pkg, 'remaining': remaining}
        job.update(extra)
        with open(self.pend, 'w') as f:
            json.dump(job, f)

    def home(self):
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.wait()

    def refused(self, body=None):
        self.assertEqual(self.title(), 'Update nicht fortgesetzt')
        if body is not None:                                 # without the line breaks the host put in
            self.assertEqual(flat(self.body()), flat(body))
        self.assertEqual(self.s.confirm_back, 'system')
        self.assertFalse(os.path.exists(self.pend))          # not offered again at the next start
        self.yes()                                           # a notice: nothing behind its button
        self.assertEqual((self.flashed, self.ran), ([], []))
        self.assertFalse(os.path.exists(self.marker))
        self.assertIsNone(self.s.up_run)

    def test_the_page_refuses_the_plan_and_so_does_the_resume(self):
        """the finding: another package at the saved path, whose display needs a kit nobody has, reached the flasher
        through "Continue the update?" although the page's own plan refuses it (job written before the checksum
        field existed: checked again in full)"""
        self.write_manifest(manifest(requires={'unbound': '>=9.0.0'}))
        self.open()
        self.tap(3)                                          # display only
        self.go()
        self.assertEqual(self.title(), 'So nicht möglich')   # the page's plan
        self.assertEqual(self.flashed, [])
        self.save(['display'])
        self.home()
        self.refused('Display braucht Unbound (Host) >=9.0.0.\rDas Paket enthält keine passende Version.')

    def test_another_package_at_the_saved_path_is_refused(self):
        sha = self.manifest_sha()
        self.save(['display'], manifest_sha256=sha)
        self.write_manifest(manifest(version='2.4.0'))       # a plan the page would accept, but not this update's
        self.assertNotEqual(self.manifest_sha(), sha)
        self.home()
        self.refused(update.MSG['up_changed_b'][0])

    def test_the_same_package_is_offered_and_installed(self):
        self.save(['display'], manifest_sha256=self.manifest_sha())
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Display  2.0.0 → 2.3.0')
        self.yes()
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.title(), 'Update abgeschlossen')

    def test_a_file_missing_on_the_stick_is_refused_before_the_question(self):
        os.remove(os.path.join(self.pkg, 'arco-unbound-2.3.0.tft'))
        self.save(['display'])
        self.home()
        self.refused('Display\rDatei fehlt auf dem Stick')

    def test_a_dependency_the_plan_pulls_in_is_marked(self):
        """what the normal plan adds is installed on resume too, marked * as on the page"""
        self.INSTALLED = {'unbound': '1.4.0', 'display': '1.0.0', 'ams': 'V-H18-I18-F25328'}
        self.write_manifest(manifest(version='2.0.0', requires={}))
        self.save(['ams'])                                   # the AMS needs display >=2.0.0
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')
        self.assertEqual(self.body(), '1. Display  1.0.0 → 2.0.0 *\r2. AMS  25328 → 25400\r* wird dafür benötigt')

    def test_the_host_step_binds_the_saved_job_to_its_package(self):
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.write_manifest(manifest())
        sha = self.manifest_sha()
        with mock.patch.object(uu, 'save_pending', SAVE_PENDING), redirect_stdout(io.StringIO()):
            self.open()
            self.tap(3)                                      # the kit (up to its reboot) and the display
            self.go()
            self.yes()
        self.assertEqual(self.title(), 'Neustart nötig')
        with open(self.pend) as f:
            job = json.load(f)
        self.assertEqual(job, {'package': self.pkg, 'remaining': ['display'], 'manifest_sha256': sha})

    def test_a_manifest_changed_after_the_page_read_it_is_not_bound_to_it(self):
        """the checksum is the one of the manifest the page planned with, not of what lies there at the restart"""
        self.INSTALLED = {'unbound': '1.2.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.write_manifest(manifest())
        sha = self.manifest_sha()
        with mock.patch.object(uu, 'save_pending', SAVE_PENDING), redirect_stdout(io.StringIO()):
            self.open()
            self.write_manifest(manifest(version='2.4.0'))   # swapped while the page stood
            self.tap(3)
            self.go()
            self.yes()
        with open(self.pend) as f:
            self.assertEqual(json.load(f)['manifest_sha256'], sha)
        self.INSTALLED = {'unbound': '1.4.0', 'display': '2.0.0', 'ams': 'V-H18-I18-F25328'}
        self.s.up_resume_checked = False                     # the next start
        self.ran = []                                        # the host step of the first part
        self.home()
        self.refused(update.MSG['up_changed_b'][0])

    def test_a_failed_write_leaves_the_job_unbound_and_checked_in_full(self):
        self.save(['display'])
        with mock.patch.object(update.os, 'replace', side_effect=OSError('read-only')):
            update.bind_pending('a' * 64)
        with open(self.pend) as f:
            self.assertEqual(json.load(f), {'package': self.pkg, 'remaining': ['display']})
        self.home()
        self.assertEqual(self.title(), 'Update fortsetzen?')


class Texts(unittest.TestCase):
    def test_the_new_notice_fits_in_six_languages(self):
        from arcoscreen import ownpanel, textfit
        from test_audit_small_display import BODY_LINES, BODY_W, lines
        texts = update.MSG['up_changed_b']
        self.assertEqual(len(texts), len(ownpanel.LANGS))
        for i, t in enumerate(texts):
            self.assertNotIn('%', t)
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), ownpanel.LANGS[i])
            self.assertLessEqual(lines(t, BODY_W), BODY_LINES, ownpanel.LANGS[i])
            self.assertIn('USB', t)                          # where a new update starts


if __name__ == '__main__':
    unittest.main()
