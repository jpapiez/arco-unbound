"""addon_features.py writes AddOn.cfg and printer.cfg safely (2026-11-27): beside the file and renamed over it,
line ends kept, the old file intact when the write is interrupted."""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'scripts', 'addon_features.py')

ADDON = ('# top\n'
         '#@FEAT board_fan | the board fan follows the heaters\n'
         '[fan_generic board]\n'
         'pin: PC1\n'
         '#@ENDFEAT\n'
         '#@FEAT extra | something else\n'
         '[gcode_macro EXTRA]\n'
         'gcode:\n'
         '#@ENDFEAT\n')
# included: the board fan of AddOn.cfg is read, so printer.cfg's plain one is commented while it is on (without the
# include the plain one stays on whatever the toggle says -- review 1.0.12)
PRINTER = ('[include AddOn.cfg]\r\n'
           '[printer]\r\n'
           'kinematics: corexy\r\n'
           '\r\n'
           '[output_pin board_fan]\r\n'
           'pin: PC1\r\n'
           '\r\n'
           '[extruder]\r\n')


def load():
    spec = importlib.util.spec_from_file_location('addon_features_under_test', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.af = load()
        self.dir = tempfile.mkdtemp()
        self.addon = os.path.join(self.dir, 'AddOn.cfg')
        self.printer = os.path.join(self.dir, 'printer.cfg')
        with open(self.addon, 'w', encoding='utf-8', newline='') as f:
            f.write(ADDON)
        with open(self.printer, 'w', encoding='utf-8', newline='') as f:
            f.write(PRINTER)

    def raw(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def leftovers(self):
        return [n for n in os.listdir(self.dir) if n.startswith('.addon-features.')]


class TestSafeWrites(Base):
    def test_a_printer_cfg_with_crlf_keeps_its_line_ends(self):
        self.af.cmd_apply(self.addon, self.printer, 'board_fan extra')
        got = self.raw(self.printer)
        self.assertIn(b'#[output_pin board_fan]\r\n#pin: PC1\r\n', got)   # commented: the AddOn fan drives it
        self.assertNotIn(b'\n', got.replace(b'\r\n', b''))                # every line end is still CRLF
        self.assertEqual(self.leftovers(), [])

    def test_the_backups_hold_the_state_from_before(self):
        self.af.cmd_apply(self.addon, self.printer, 'extra')
        self.assertEqual(self.raw(self.addon + '.addon.bak'), ADDON.encode())
        self.assertEqual(self.raw(self.printer + '.addon.bak'), PRINTER.encode())
        self.assertIn(b'#:off:[fan_generic board]', self.raw(self.addon))

    def test_a_feature_marker_in_a_crlf_file_is_still_found(self):
        with open(self.addon, 'w', encoding='utf-8', newline='') as f:
            f.write(ADDON.replace('\n', '\r\n'))
        feats = [(fid, desc, state) for fid, desc, state, *_ in self.af.parse(self.addon)[1]]
        self.assertEqual(feats, [('board_fan', 'the board fan follows the heaters', 'ON'),
                                 ('extra', 'something else', 'ON')])

    def test_an_interrupted_write_leaves_the_old_files_and_no_temp_file(self):
        real = os.replace

        def broken(src, dst):
            raise OSError('power cut')
        self.af.os.replace = broken
        try:
            with self.assertRaises(OSError):
                self.af.cmd_apply(self.addon, self.printer, 'extra')
        finally:
            self.af.os.replace = real
        self.assertEqual(self.raw(self.addon), ADDON.encode())
        self.assertEqual(self.raw(self.printer), PRINTER.encode())
        self.assertEqual(self.leftovers(), [])

    def test_the_scripts_close_what_they_open(self):
        for name in ('addon_features.py', 'addon_merge.py'):
            with open(os.path.join(HERE, '..', 'scripts', name), encoding='utf-8') as f:
                for n, line in enumerate(f, 1):
                    code = line.split('#', 1)[0]
                    if 'open(' in code and 'os.open(' not in code and 'os.fdopen(' not in code:
                        self.assertIn('with ', code, '%s:%d opens a file without closing it' % (name, n))


if __name__ == '__main__':
    unittest.main()
