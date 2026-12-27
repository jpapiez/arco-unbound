"""Edits an update set aside (2026-11-27): selfupdate.sh and unbound-install.sh keep the owner's edits to the kit's
own files in a git stash and list the kit's stashes still there in ~/.arco-unbound/kit-edits-stashed (gone when none
is left); arcoscreen says so once per state. Also the French and Spanish quotes of the delete-all question.

Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

The script tests need bash and git on a POSIX system (WSL: python3 -m unittest tests.test_kept_edits);
the display tests run anywhere (py -3 -m pytest tests/test_kept_edits.py)."""
import asyncio
import os
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, textfit                     # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, lines       # noqa: E402
from test_audit_small_display import Base as ScreenBase              # noqa: E402
from test_clone_repair import BLOCK_RE, POSIX, SELFUPDATE, read, write  # noqa: E402
from test_clone_repair import Base as RepairBase                     # noqa: E402
from test_ownpanel import make_screen                                # noqa: E402

LANGS = ownpanel.LANGS
NOTE = 'kit-edits-stashed'


# ------------------------------------------------------------------------------------------------- the scripts
class StashNoteBase(RepairBase):
    """origin c1 -> c2 (test_clone_repair.Base); the kit is a clone at c1 in <tmp>/kit, so its note is in
    <tmp>/.arco-unbound/ -- beside the kit, as ~/.arco-unbound/ is beside ~/arco-unbound on the printer"""

    def note(self):
        p = os.path.join(self.d, '.arco-unbound', NOTE)
        return read(p) if os.path.exists(p) else None

    def stashes(self):
        return self.git(self.kit, 'stash', 'list', '--format=%gs')

    def edit(self):
        write(self.kpath('b.txt'), 'b\nowner edit\n')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class UsbInstallNote(StashNoteBase):
    def test_a_kept_stash_is_noted_and_the_note_goes_with_it(self):
        self.edit()
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = re.findall(r'usb-update-\d+', self.stashes())
        self.assertEqual(len(names), 1, self.stashes())
        self.assertEqual(self.note(), names[0] + '\n')
        # the owner deals with it; the next run of the package (already installed) removes the note
        self.git(self.kit, 'stash', 'drop', '-q')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('already installed', r.stdout)
        self.assertIsNone(self.note())

    def test_a_refused_package_still_notes_what_is_kept(self):
        self.edit()
        self.assertEqual(self.install().returncode, 0)
        self.git(self.kit, 'stash', 'drop', '-q')
        self.edit()
        self.git(self.kit, 'stash', 'push', '-q', '-m', 'usb-update-123')     # an earlier update's stash
        old = os.path.join(self.d, 'old')                                    # a package of c1: older, refused
        subprocess.run(['git', 'clone', '-q', self.origin, old], env=self.env(), check=True)
        self.git(old, 'reset', '-q', '--hard', self.c1)
        older = os.path.join(self.d, 'old.bundle')
        self.git(old, 'bundle', 'create', older, 'main')
        r = self.install(older)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.note(), 'usb-update-123\n')
        self.assertIn('usb-update-123', self.stashes())                       # nothing dropped

    def test_the_owners_own_stash_is_not_the_kits_business(self):
        self.edit()
        self.git(self.kit, 'stash', 'push', '-q', '-m', 'mine')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.note())
        self.assertEqual(self.stashes(), 'On main: mine')


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class SelfupdateNote(StashNoteBase):
    after_script = read(SELFUPDATE)          # the kit's own selfupdate.sh is the real one

    def update(self, *args):
        return subprocess.run(['bash', self.kpath('scripts', 'selfupdate.sh')] + list(args or ['update']),
                              env=self.env(), capture_output=True, text=True)

    def test_a_kept_stash_is_noted_and_the_note_goes_with_it(self):
        self.edit()
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = re.findall(r'selfupdate-\d+', self.stashes())
        self.assertEqual(len(names), 1, self.stashes())
        self.assertEqual(self.note(), names[0] + '\n')
        self.git(self.kit, 'stash', 'drop', '-q')
        r = self.update()                          # up to date: nothing stashed, nothing kept
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.note())

    def test_check_writes_nothing(self):
        self.edit()
        self.git(self.kit, 'stash', 'push', '-q', '-m', 'selfupdate-1')
        self.update('check')
        self.assertIsNone(self.note())

    def test_two_kept_stashes_are_both_named(self):
        self.edit()
        self.git(self.kit, 'stash', 'push', '-q', '-m', 'arco-repair-1')
        self.edit()
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.note().split()), sorted(['arco-repair-1'] + re.findall(r'selfupdate-\d+',
                                                                                        self.stashes())))


@unittest.skipUnless(POSIX, 'needs bash and git on a POSIX system')
class NoteBlock(StashNoteBase):
    def note_only(self, kit):
        block = re.search(BLOCK_RE, read(SELFUPDATE)).group(0)
        script = 'set -uo pipefail\nKIT="$1"; cd "$KIT" || exit 9\n_cr_say(){ echo "$*"; }\n' + block + 'cr_stash_note\n'
        return subprocess.run(['bash', '-c', script, 'n', kit], env=self.env(), capture_output=True, text=True)

    def test_a_git_that_cannot_list_leaves_the_note_alone(self):
        flat = os.path.join(self.d, 'flat')
        os.makedirs(flat)
        write(os.path.join(self.d, '.arco-unbound', NOTE), 'selfupdate-1\n')
        r = self.note_only(flat)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.note(), 'selfupdate-1\n')

    def test_both_scripts_call_it_on_every_way_out(self):
        self.assertRegex(read(SELFUPDATE), r'(?m)^    trap cr_stash_note EXIT$')
        install = read(os.path.join(os.path.dirname(SELFUPDATE), 'unbound-install.sh'))
        self.assertRegex(install, r'(?m)^cleanup\(\)\{.*cr_stash_note; return 0; \}$')
        self.assertRegex(install, r'(?m)^trap cleanup EXIT$')


# ------------------------------------------------------------------------------------------------- the display
class KeptTexts(unittest.TestCase):
    def test_six_languages_the_font_holds_and_the_dialog_fits(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        s, panel, _, _ = make_screen(tempfile.mkdtemp())
        for key in ('kept_t', 'kept_b'):
            self.assertEqual(len(ownpanel.MSG[key]), len(LANGS), key)
        for i, t in enumerate(ownpanel.MSG['kept_t']):
            font, _ = panel.fitter.font_for('confirm', 't_title', t)
            self.assertTrue(textfit.holds(font, t), (LANGS[i], t))
            self.assertLessEqual(textfit.width(font, t), own_hmi.SIZES['confirm']['t_title'][0] - 2, LANGS[i])
        for i, t in enumerate(ownpanel.MSG['kept_b']):
            self.assertNotIn('%', t)
            self.assertNotIn('"', t)
            self.assertIn('git stash', t)
            self.assertIn('FAQ', t)                      # where the way back is written down
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, t), (LANGS[i], t))
            self.assertLessEqual(lines(t, BODY_W), BODY_LINES, LANGS[i])

    def test_delete_all_quotes(self):
        texts = ownpanel.MSG['f_delall_b']
        self.assertIn('« %s »', texts[LANGS.index('fr')])
        self.assertIn('«%s»', texts[LANGS.index('es')])
        for i, t in enumerate(texts):
            body = t % 'Benchy_und_Kalibrierwuerfel'
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, body), LANGS[i])
            self.assertLessEqual(lines(body, BODY_W), BODY_LINES, LANGS[i])


class KeptNotice(ScreenBase):
    def setUp(self):
        super().setUp()
        self.path = self.s.fw_path(NOTE)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.panel.page_detected(own_hmi.PAGES['home'])

    def put(self, text):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(text)

    def restart(self):
        """a new service start with the same settings and state files"""
        s, panel, _, _ = make_screen(self.tmp)
        s.settings = self.s.settings
        panel.page_detected(own_hmi.PAGES['home'])
        self.s, self.panel = s, panel

    def test_nothing_without_the_file(self):
        self.assertFalse(self.s.kept_edits_notice())

    def test_once_then_not_again_for_the_same_state(self):
        self.put('selfupdate-1700000000\n')
        self.assertTrue(self.s.kept_edits_notice())
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.title(), ownpanel.MSG['kept_t'][LANGS.index(self.s.lang)])
        self.assertIn('git stash', self.body())
        self.s.handle('confirm:no')                           # Close
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertFalse(self.s.kept_edits_notice())
        self.assertTrue(os.path.exists(self.path))            # nothing deleted
        self.restart()
        self.assertFalse(self.s.kept_edits_notice())          # the same state: not again
        self.put('selfupdate-1700000000\nusb-update-1700009999\n')
        self.restart()
        self.assertTrue(self.s.kept_edits_notice())           # a new stash kept: said again

    def test_left_without_an_answer_counts_as_seen(self):
        self.put('usb-update-1\n')
        self.assertTrue(self.s.kept_edits_notice())
        seq = self.s.confirm_seq
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.s.confirm_left(seq)
        self.restart()
        self.assertFalse(self.s.kept_edits_notice())

    def test_once_per_start_even_when_dropped(self):
        self.put('usb-update-1\n')
        self.assertTrue(self.s.kept_edits_notice())
        self.s.confirm('Other', 'question', action=None)     # replaced by another dialog before an answer
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.s.pending = self.s.pending_no = None
        self.assertFalse(self.s.kept_edits_notice())         # not over and over in this run
        self.restart()
        self.assertTrue(self.s.kept_edits_notice())          # the next start says it

    def test_not_while_printing_or_over_another_page(self):
        self.put('usb-update-1\n')
        self.s.state['print_stats'] = {'state': 'printing'}
        self.assertFalse(self.s.kept_edits_notice())
        self.s.state['print_stats'] = {'state': 'standby'}
        self.panel.page_detected(own_hmi.PAGES['files'])
        self.assertFalse(self.s.kept_edits_notice())
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertTrue(self.s.kept_edits_notice())


if __name__ == '__main__':
    unittest.main()
