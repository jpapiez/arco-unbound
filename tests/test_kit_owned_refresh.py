"""The kit-owned pieces are refreshed on an installed printer (2026-11-27).

During the beta the update console and the support_bundle block in AddOn.cfg, and unbound-theme-macros.cfg, belong
to the kit: every klipper start brings them to the kit's version when they differ, edits included. The installed
state is the kit at c34e2db (what printers carry before the print lock), taken from git rather than written by hand.

The macro checks need jinja2, the shell tests bash on a POSIX system
(WSL: python3 -m unittest tests.test_kit_owned_refresh)."""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
TEMPLATE = os.path.join(ROOT, 'config', 'templates', 'AddOn.cfg.template')
THEME = os.path.join(ROOT, 'theme', 'mainsail', 'unbound-theme-macros.cfg')
INSTALLED = 'c34e2db'
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def old_text(path):
    """the file as the kit had it at INSTALLED, or None outside a git checkout that has the commit"""
    try:
        out = subprocess.run(['git', '-C', ROOT, 'show', '%s:%s' % (INSTALLED, path)], capture_output=True,
                             timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode('utf-8') if out.returncode == 0 else None


OLD_TEMPLATE = old_text('config/templates/AddOn.cfg.template')
OLD_THEME = old_text('theme/mainsail/unbound-theme-macros.cfg')
LOCK = load('print_lock_for_refresh', os.path.join(ROOT, 'tests', 'test_print_lock.py'))


def raw(path):
    with open(path, 'rb') as fh:
        return fh.read()


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as fh:
        fh.write(data.encode('utf-8') if isinstance(data, str) else data)


@unittest.skipIf(OLD_TEMPLATE is None, 'needs the git history with %s' % INSTALLED)
class Base(unittest.TestCase):
    def setUp(self):
        self.m = load('addon_merge_refresh', os.path.join(SCRIPTS, 'addon_merge.py'))
        self.d = tempfile.mkdtemp()
        self.cfgdir = os.path.join(self.d, 'printer_data', 'config')
        self.cfg = os.path.join(self.cfgdir, 'AddOn.cfg')
        put(self.cfg, OLD_TEMPLATE)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_merge(self, verb='refresh', cfg=None, tpl=TEMPLATE):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['addon_merge.py', verb, cfg or self.cfg, tpl]), \
                mock.patch.dict(os.environ, {'HOME': self.d, 'USERPROFILE': self.d}), \
                contextlib.redirect_stdout(out):
            rc = self.m.main()
        return rc, out.getvalue()

    def lines(self, path):
        with open(path, encoding='utf-8', newline='') as fh:
            return fh.read().split('\n')

    def outside(self, lines):
        """everything that is not a kit-owned piece, as a list of runs of lines"""
        spans = sorted(self.m.piece_span(lines, p)[0] for p in self.m.KIT_OWNED)
        runs, i = [], 0
        for a, b in spans:
            runs.append(lines[i:a])
            i = b + 1
        runs.append(lines[i:])
        return runs

    def piece(self, lines, kind):
        p = [p for p in self.m.KIT_OWNED if p[0] == kind][0]
        a, b = self.m.piece_span(lines, p)[0]
        return lines[a:b + 1]

    def switch_off_support(self):
        af = load('addon_features_for_refresh', os.path.join(SCRIPTS, 'addon_features.py'))
        lines, feats = af.parse(self.cfg)
        for fid, _, _, start, end in feats:
            if fid == 'support_bundle':
                af.set_block(lines, start, end, False)
        put(self.cfg, '\n'.join(lines))


class WithdrawnPaperTest(Base):
    def test_an_update_takes_the_paper_test_out(self):               # 2026-12-26
        self.assertIn('\n[gcode_macro CAL_Z_OFFSET]', raw(self.cfg).decode('utf-8'))
        rc, out = self.run_merge('apply')
        self.assertEqual(rc, 0, out)
        text = raw(self.cfg).decode('utf-8')
        self.assertNotIn('CAL_Z_OFFSET]', text)
        self.assertNotIn('_cal_z_offset_watch', text)
        for kept in ('[gcode_macro UNBOUND_Z_OFFSET_TEST]', '[arco_presence_sensor USB_Stick]'):   # its neighbours
            self.assertEqual(text.count('\n' + kept), 1, kept)


class InstalledPrinter(Base):
    def test_the_old_file_differs_in_both_pieces(self):
        """the premise: the installed pieces have no print lock yet"""
        self.assertNotIn("UNBOUND_UPDATE_CHECK: refusing", OLD_TEMPLATE)
        self.assertNotIn("st in ['printing', 'paused']", ''.join(self.piece(self.lines(self.cfg), 'feature')))

    def test_both_pieces_become_the_kits_and_the_rest_stays_byte_for_byte(self):
        before = self.lines(self.cfg)
        rc, out = self.run_merge()
        self.assertEqual(rc, 0)
        after = self.lines(self.cfg)
        tpl = self.lines(TEMPLATE)
        self.assertEqual(self.piece(after, 'markers'), self.piece(tpl, 'markers'))
        self.assertEqual(self.piece(after, 'feature'), self.piece(tpl, 'feature'))
        for p in self.m.KIT_OWNED:                          # every piece, the Z offset test among them
            (a, b), (c, d) = self.m.piece_span(after, p)[0], self.m.piece_span(tpl, p)[0]
            self.assertEqual(after[a:b + 1], tpl[c:d + 1], p)
        self.assertEqual(self.outside(after), self.outside(before))
        self.assertEqual(out.count('refreshed'), len(self.m.KIT_OWNED), out)
        self.assertEqual(raw(self.cfg + '.pre-merge.bak'), OLD_TEMPLATE.encode('utf-8'))

    def test_apply_refreshes_too(self):
        rc, out = self.run_merge('apply')
        self.assertEqual(rc, 0)
        self.assertEqual(self.piece(self.lines(self.cfg), 'feature'), self.piece(self.lines(TEMPLATE), 'feature'))
        self.assertNotIn('nothing to do', out)

    def test_check_reports_and_writes_nothing(self):
        rc, out = self.run_merge('check')
        self.assertEqual(rc, 0)
        self.assertIn('would refresh', out)
        self.assertEqual(raw(self.cfg), OLD_TEMPLATE.encode('utf-8'))
        self.assertFalse(os.path.exists(self.cfg + '.pre-merge.bak'))

    def test_a_second_run_writes_nothing(self):
        self.run_merge('apply')         # 2026-12-14: apply, as the installed file also carries the retired auto_mode
        bak = self.cfg + '.pre-merge.bak'
        past = 1_000_000_000
        os.utime(self.cfg, (past, past))
        os.utime(bak, (past, past))
        with mock.patch.object(self.m.os, 'replace', side_effect=AssertionError('written')):
            rc, out = self.run_merge()
            self.assertEqual(rc, 0)
            rc, out2 = self.run_merge('apply')
        self.assertEqual(out, '')
        self.assertNotIn('refreshed', out2)
        self.assertEqual(os.stat(self.cfg).st_mtime, past)
        self.assertEqual(os.stat(bak).st_mtime, past)
        self.assertFalse(os.path.exists(self.cfg + '.pre-merge.last.bak'))

    def test_a_switched_off_block_stays_off_with_the_new_body(self):
        self.switch_off_support()
        before = self.lines(self.cfg)
        rc, out = self.run_merge()
        after = self.lines(self.cfg)
        block = self.piece(after, 'feature')
        self.assertTrue(self.m.block_is_off(block))
        self.assertEqual(block, self.m.with_off(self.piece(self.lines(TEMPLATE), 'feature')))
        self.assertTrue(all(ln.startswith('#:off:') or not ln.strip() for ln in block[1:-1]))
        self.assertIn('stays off', out)
        self.assertEqual(self.outside(after), self.outside(before))
        # off and current: a second run leaves it alone
        os.utime(self.cfg, (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.run_merge(), (0, ''))
        self.assertEqual(os.stat(self.cfg).st_mtime, 1_000_000_000)

    def test_crlf_stays_crlf(self):
        old = OLD_TEMPLATE.replace('\n', '\r\n')
        put(self.cfg, old)
        before = self.lines(self.cfg)
        rc, out = self.run_merge()
        got = raw(self.cfg)
        self.assertEqual(out.count('refreshed'), len(self.m.KIT_OWNED), out)
        self.assertNotIn(b'\n', got.replace(b'\r\n', b''))
        self.assertNotIn(b'\r\r', got)
        after = self.lines(self.cfg)
        self.assertEqual(self.outside(after), self.outside(before))
        self.assertEqual([ln.rstrip('\r') for ln in self.piece(after, 'feature')],
                         self.piece(self.lines(TEMPLATE), 'feature'))
        # current now, line endings aside: nothing more to do
        self.assertEqual(self.run_merge(), (0, ''))

    def test_an_lf_file_equal_but_for_line_endings_is_not_rewritten(self):
        self.run_merge()
        put(self.cfg, raw(self.cfg).replace(b'\n', b'\r\n'))
        before = raw(self.cfg)
        self.assertEqual(self.run_merge(), (0, ''))
        self.assertEqual(raw(self.cfg), before)

    def test_an_edited_update_console_is_replaced_and_kept_in_the_backup(self):
        self.run_merge()
        edited = raw(self.cfg).replace(b'timeout: 300.0', b'timeout: 900.0', 1)
        self.assertNotEqual(edited, raw(self.cfg))
        put(self.cfg, edited)
        rc, out = self.run_merge()
        self.assertIn('refreshed    arco-update-console', out)
        self.assertNotIn('support_bundle', out)
        self.assertEqual(self.piece(self.lines(self.cfg), 'markers'), self.piece(self.lines(TEMPLATE), 'markers'))
        self.assertEqual(raw(self.cfg + '.pre-merge.last.bak'), edited)     # the newest state before the refresh
        self.assertEqual(raw(self.cfg + '.pre-merge.bak'), OLD_TEMPLATE.encode('utf-8'))   # the first one stays

    def test_one_backup_when_the_merge_adds_in_the_same_run(self):
        tpl = os.path.join(self.d, 'AddOn.cfg.template')
        with open(TEMPLATE, encoding='utf-8') as fh:
            put(tpl, fh.read() + '\n#@FEAT refresh_x | test\n[gcode_macro REFRESH_X]\ngcode:\n    M117 x\n#@ENDFEAT\n')
        put(self.cfg + '.pre-merge.bak', OLD_TEMPLATE)
        rc, out = self.run_merge('apply', tpl=tpl)
        self.assertEqual(rc, 0)
        self.assertIn('adding', out)
        self.assertIn('[gcode_macro REFRESH_X]', raw(self.cfg).decode('utf-8'))
        self.assertEqual(raw(self.cfg + '.pre-merge.last.bak'), OLD_TEMPLATE.encode('utf-8'))

    def test_absent_pieces_are_not_added_by_the_refresh(self):
        lines = self.lines(self.cfg)
        a, b = self.m.piece_span(lines, self.m.KIT_OWNED[0])[0]
        put(self.cfg, '\n'.join(lines[:a] + lines[b + 1:]))
        before = raw(self.cfg)
        rc, out = self.run_merge()
        self.assertNotIn('arco-update-console', out)
        self.assertNotIn(b'# >>> arco-update-console >>>', raw(self.cfg))
        self.assertNotEqual(raw(self.cfg), before)          # support_bundle was still refreshed

    def test_a_console_block_without_its_closing_marker_is_left_alone(self):
        put(self.cfg, OLD_TEMPLATE.replace('# <<< arco-update-console <<<\n', ''))
        rc, out = self.run_merge()
        self.assertEqual(rc, 0)
        self.assertIn('SKIP arco-update-console', out)
        self.assertIn('closing marker is missing', out)
        self.assertNotIn(b'UNBOUND_UPDATE_CHECK: refusing', raw(self.cfg))
        self.assertIn("st in ['printing', 'paused']", raw(self.cfg).decode('utf-8'))   # support_bundle went on

    def test_missing_or_damaged_files_do_not_raise(self):
        rc, out = self.run_merge(cfg=os.path.join(self.cfgdir, 'nope.cfg'))
        self.assertEqual(rc, 0)
        self.assertIn('not found', out)
        rc, out = self.run_merge(tpl=os.path.join(self.d, 'nope.template'))
        self.assertEqual(rc, 0)
        self.assertIn('not found', out)
        put(self.cfg, '\n\n')
        rc, out = self.run_merge()
        self.assertIn('emptied or cut short', out)
        self.assertEqual(raw(self.cfg), b'\n\n')
        put(self.cfg, b'\xff\xfe broken')
        rc, out = self.run_merge()                          # not UTF-8: reported, nothing written
        self.assertEqual(rc, 1)
        self.assertIn('cannot be read', out)
        self.assertEqual(raw(self.cfg), b'\xff\xfe broken')

    def test_the_list_is_in_one_place(self):
        self.assertEqual([p[0] for p in self.m.KIT_OWNED], ['markers', 'feature', 'feature', 'feature', 'feature', 'feature'])
        self.assertEqual([p[1] for p in self.m.KIT_OWNED[1:]],
                         ['support_bundle', 'z_offset_test', 'filament',
                          'fila_empty_action', 'clean_idlers'])   # filament, fila_empty_action: 2026-12-14
        with open(TEMPLATE, encoding='utf-8') as fh:
            self.assertNotIn('\n#@REVISE ', fh.read())


@unittest.skipIf(OLD_TEMPLATE is None or LOCK.jinja2 is None, 'needs jinja2 and the git history')
class RefreshedMacrosRefuse(Base):
    def render(self, macros, name, state):
        env = LOCK.jinja2.Environment('{%', '%}', '{', '}')
        printer = {'print_stats': {'state': state}}
        return env.from_string(macros[name]).render(params={}, printer=printer, action_raise_error=LOCK.refuse,
                                                    action_respond_info=lambda msg: '')

    def test_both_addon_macros_refuse_after_the_refresh(self):
        old = LOCK.macros(self.cfg)
        self.render(old, 'UNBOUND_UPDATE_CHECK', 'printing')              # the old copy does not refuse
        self.run_merge()
        new = LOCK.macros(self.cfg)
        for name in ('UNBOUND_UPDATE_CHECK', 'UNBOUND_SUPPORT'):
            for state in ('printing', 'paused'):
                with self.subTest(macro=name, state=state):
                    with self.assertRaises(LOCK.Refused):
                        self.render(new, name, state)
            self.assertIn('RUN_SHELL_COMMAND', self.render(new, name, 'standby'))


@unittest.skipUnless(POSIX and OLD_THEME is not None, 'needs bash on a POSIX system and the git history')
class ThemeMacros(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfgdir = os.path.join(self.d, 'printer_data', 'config')
        self.tm = os.path.join(self.cfgdir, 'unbound-theme-macros.cfg')
        self.bak = self.tm + '.pre-refresh.bak'

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def apply(self):
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-theme-variants.sh'), self.cfgdir],
                           env=dict(os.environ, HOME=self.d), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_old_file_is_replaced_and_backed_up(self):
        put(self.tm, OLD_THEME)
        os.chmod(self.tm, 0o640)
        out = self.apply()
        self.assertIn('refreshed unbound-theme-macros.cfg', out)
        self.assertEqual(raw(self.tm), raw(THEME))
        self.assertEqual(raw(self.bak), OLD_THEME.encode('utf-8'))
        self.assertEqual(os.stat(self.tm).st_mode & 0o777, 0o640)
        self.assertEqual([n for n in os.listdir(self.cfgdir) if n.startswith('.unbound-theme-macros')], [])

    def test_switch_theme_refuses_after_the_refresh(self):
        if LOCK.jinja2 is None:
            self.skipTest('jinja2 missing')
        put(self.tm, OLD_THEME)
        self.apply()
        body = LOCK.macros(self.tm)['SWITCH_THEME']
        env = LOCK.jinja2.Environment('{%', '%}', '{', '}')
        for state in ('printing', 'paused'):
            with self.assertRaises(LOCK.Refused):
                env.from_string(body).render(params={}, printer={'print_stats': {'state': state}},
                                             action_raise_error=LOCK.refuse, action_respond_info=lambda m: '')

    def test_an_equal_file_is_left_alone(self):
        put(self.tm, raw(THEME))
        os.utime(self.tm, (1_000_000_000, 1_000_000_000))
        out = self.apply()
        self.assertNotIn('refreshed', out)
        self.assertEqual(os.stat(self.tm).st_mtime, 1_000_000_000)
        self.assertFalse(os.path.exists(self.bak))

    def test_crlf_is_kept_and_line_endings_alone_are_no_difference(self):
        put(self.tm, OLD_THEME.replace('\n', '\r\n'))
        self.assertIn('refreshed', self.apply())
        self.assertEqual(raw(self.tm), raw(THEME).replace(b'\n', b'\r\n'))
        os.utime(self.tm, (1_000_000_000, 1_000_000_000))
        self.assertNotIn('refreshed', self.apply())
        self.assertEqual(os.stat(self.tm).st_mtime, 1_000_000_000)

    def test_a_missing_file_is_still_only_put_in_place_when_included(self):
        os.makedirs(self.cfgdir)
        self.apply()
        self.assertFalse(os.path.exists(self.tm))
        put(os.path.join(self.cfgdir, 'printer.cfg'), '[include unbound-theme-macros.cfg]\n')
        self.assertIn('put the missing', self.apply())
        self.assertEqual(raw(self.tm), raw(THEME))
        self.assertFalse(os.path.exists(self.bak))


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FluiddTheme(unittest.TestCase):
    """2026-12-26: the Fluidd theme was copied once and never refreshed"""
    KIT_CSS = os.path.join(ROOT, 'theme', 'fluidd', 'custom.css')

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.cfgdir = os.path.join(self.d, 'printer_data', 'config')
        os.makedirs(self.cfgdir)
        self.css = os.path.join(self.cfgdir, '.fluidd-theme', 'custom.css')

    def apply(self):
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-theme-variants.sh'), self.cfgdir],
                           env=dict(os.environ, HOME=self.d), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_ours_follows_the_kit_and_is_kept_as_a_backup(self):
        for name in ('ARCO UNLEASHED', 'ARCO UNBOUND'):
            with self.subTest(name=name):
                old = '/*  ░▒▓ %s — BOOKWORM EDITION ▓▒░\n*/\nbody{}\n' % name
                put(self.css, old)
                self.assertIn('updated the Fluidd theme', self.apply())
                self.assertEqual(raw(self.css), raw(self.KIT_CSS))
                self.assertEqual(raw(self.css + '.pre-refresh.bak'), old.encode('utf-8'))
                self.assertFalse(os.path.exists(self.css + '.new'))
                self.assertNotIn('Fluidd', self.apply())            # quiet from then on

    def test_a_theme_of_the_owner_is_left_alone(self):
        put(self.css, '/* my theme */\nbody{}\n')
        self.assertNotIn('Fluidd', self.apply())
        self.assertEqual(raw(self.css), b'/* my theme */\nbody{}\n')

    def test_it_is_never_installed(self):
        self.assertNotIn('Fluidd', self.apply())
        self.assertFalse(os.path.exists(os.path.dirname(self.css)))


@unittest.skipUnless(POSIX and OLD_TEMPLATE is not None, 'needs bash on a POSIX system and the git history')
class GuardRunsTheRefresh(unittest.TestCase):
    """apply-addon-merge.sh (drop-in 24) starts the refresh when the merge has nothing to do"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfg = os.path.join(self.d, 'printer_data', 'config', 'AddOn.cfg')
        put(self.cfg, OLD_TEMPLATE)
        # every feature counts as merged once, so only the refresh can act
        feats = [ln.split()[1] for ln in OLD_TEMPLATE.splitlines() if ln.startswith('#@FEAT ')]
        with open(TEMPLATE, encoding='utf-8') as fh:
            feats += [ln.split()[1] for ln in fh.read().splitlines() if ln.startswith('#@FEAT ')]
        put(os.path.join(self.d, '.arco-unbound', 'addon-seeded-features'), '\n'.join(sorted(set(feats))) + '\n')

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def guard(self):
        r = subprocess.run(['bash', os.path.join(SCRIPTS, 'apply-addon-merge.sh')], env=dict(os.environ, HOME=self.d),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_refresh_at_the_start_and_quiet_after(self):
        out = self.guard()
        self.assertEqual(out.count('refreshed'), 6, out)              # every kit-owned piece (addon_merge.KIT_OWNED)
        self.assertIn('UNBOUND_UPDATE_CHECK: refusing', raw(self.cfg).decode('utf-8'))
        os.utime(self.cfg, (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.guard(), '')
        self.assertEqual(os.stat(self.cfg).st_mtime, 1_000_000_000)


if __name__ == '__main__':
    unittest.main()
