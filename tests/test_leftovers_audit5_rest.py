"""Audit 5, the leftovers after the round's area fixes (2026-12-14).

  S5-5    repair-guards.sh runs as root and writes its log and stamp into printer_data: as the owner, never by a
          root `>` / `>>` that follows a link the owner left there
  K5-14   beacon_toggle.sh gives a beacon.cfg written before the motors-off block that block once (M84 / M18 forget
          the mesh in Beacon mode too), and never a second M84 to a file that has its own
  K5-3    arco_mcu_timing's warning (a start error until review 1.0.12) says what is missing and what to do
  K5-13a  `unittest.main()` stands at the end of the test files, so running a file directly runs all its classes
  panel   the French "no stick" body uses the infinitive like the other French texts

The beacon_toggle run needs bash on a POSIX system (WSL: python3 -m unittest test_leftovers_audit5_rest); the rest
runs anywhere."""
import ast
import importlib.util
import os
import re
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, 'scripts')
EXTRAS = os.path.join(ROOT, 'klippy-extras')
TPL = os.path.join(ROOT, 'config', 'templates', 'beacon.cfg.template')
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import test_beacon_toggle as _bt   # noqa: E402  (by module: unittest would collect WholeScript here again)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def code(src):
    """the shell source without its comment lines"""
    return '\n'.join(ln for ln in src.splitlines() if not ln.lstrip().startswith('#'))


# ---- S5-5: repair-guards.sh writes into printer_data as the owner ----------------------------------------------------
class RepairGuardsWritesAsOwner(unittest.TestCase):
    def setUp(self):
        self.src = code(read(os.path.join(SCRIPTS, 'repair-guards.sh')))

    def test_no_root_redirect_into_the_log_or_the_stamp(self):
        self.assertNotRegex(self.src, r'>>?\s*"\$RLOG"')
        self.assertNotRegex(self.src, r'>>?\s*"\$STAMP"')

    def test_log_and_stamp_go_through_the_owner(self):
        self.assertRegex(self.src, r'bash "\$OB" 2>&1 \| owner_append "\$RLOG"; _ob_rc=\$\{PIPESTATUS\[0\]\}')
        self.assertRegex(self.src, r'printf \'%s\' "\$sig" \| owner_write "\$STAMP"')
        self.assertIn('as_owner mkdir -p "$(dirname "$RLOG")"', self.src)
        self.assertIn('runuser -u "$AUSER" --', self.src)


# ---- K5-14: an older beacon.cfg gets the motors-off block once --------------------------------------------------------
@unittest.skipUnless(_bt.POSIX, 'needs a POSIX system with bash and python3')
class BeaconMotorsOffTopUp(unittest.TestCase):
    setUp = _bt.WholeScript.setUp
    sh = _bt.WholeScript.sh
    read = _bt.WholeScript.read

    def put(self, text):
        with open(os.path.join(self.cfg, 'beacon.cfg'), 'w', encoding='utf-8') as f:
            f.write(text)

    def test_a_beacon_cfg_without_m84_gets_the_block_once(self):
        self.put(read(TPL).split('# >>> motors-off >>>')[0])
        self.sh('reapply')
        text = self.read('beacon.cfg')
        self.assertEqual(text.count('[gcode_macro M84]'), 1)
        self.assertEqual(text.count('[gcode_macro M18]'), 1)
        self.assertIn('BED_MESH_CLEAR', text.split('[gcode_macro M84]')[1])
        self.sh('reapply')
        self.assertEqual(self.read('beacon.cfg').count('[gcode_macro M84]'), 1)

    def test_an_own_m84_is_left_alone(self):
        own = read(TPL).split('# >>> motors-off >>>')[0] + '\n[gcode_macro M84]\nrename_existing: M84.9\ngcode:\n    M84.9\n'
        self.put(own)
        self.sh('reapply')
        text = self.read('beacon.cfg')
        self.assertEqual(text.count('[gcode_macro M84]'), 1)
        self.assertNotIn('# >>> motors-off >>>', text)


# ---- K5-3: the MCU timing error names both places ---------------------------------------------------------------------
class McuTimingErrorNamesBothPlaces(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get('mcu')

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop('mcu', None)
        else:
            sys.modules['mcu'] = self.saved

    def test_the_sentence(self):
        fake = types.ModuleType('mcu')
        fake.RetryAsyncCommand = type('RetryAsyncCommand', (), {'TIMEOUT_TIME': 5.0, 'RETRY_TIME': .5})
        sys.modules['mcu'] = fake                                    # no TRSYNC_TIMEOUT: a renamed internal
        spec = importlib.util.spec_from_file_location('arco_mcu_timing_leftovers_audit5_rest',
                                                      os.path.join(EXTRAS, 'arco_mcu_timing.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        printer = types.SimpleNamespace(lookup_object=lambda n, d=None: types.SimpleNamespace(
            register_command=lambda *a, **k: None))
        cfg = types.SimpleNamespace(getfloat=lambda k, d, **kw: d, get_printer=lambda: printer, error=ValueError)
        # (2026-12-14, review 1.0.12) no longer a start error: a warning, and Klipper starts with its own timings
        with self.assertLogs(level='WARNING'):
            t = mod.ArcoMcuTiming(cfg)
        msg = t.warning
        self.assertIn('mcu.TRSYNC_TIMEOUT', msg)
        self.assertIn('NOT applied', msg)
        self.assertIn('Update the Arco Unbound kit', msg)
        self.assertNotIn('stock', msg)


# ---- K5-13a: unittest.main() at the end ------------------------------------------------------------------------------
class MainAtTheEnd(unittest.TestCase):
    def test_the_main_block_is_the_last_statement(self):
        for name in ('test_unbound_macros.py', 'test_mcuflash.py', 'test_selfflash_arm_readback.py'):
            tree = ast.parse(read(os.path.join(HERE, name)))
            mains = [i for i, node in enumerate(tree.body) if isinstance(node, ast.If)
                     and "__name__" in ast.dump(node.test) and "'__main__'" in ast.dump(node.test)
                     and 'unittest' in ast.dump(node)]
            self.assertEqual(mains, [len(tree.body) - 1], name)


# ---- panel: French infinitive ----------------------------------------------------------------------------------------
class FrenchNoStick(unittest.TestCase):
    def test_infinitive(self):
        src = read(os.path.join(ROOT, 'arcoscreen', 'ownpanel.py'))
        m = re.search(r"'f_nousb_b': \((.*?)\),\n", src, re.S)
        texts = ast.literal_eval('(' + m.group(1) + ')')
        self.assertEqual(len(texts), 6)
        self.assertEqual(texts[4], 'Brancher une clé avec des fichiers,\rpuis toucher à nouveau USB.')


if __name__ == '__main__':
    unittest.main()
