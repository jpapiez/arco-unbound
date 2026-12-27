"""scripts/migrate-printer-cfg.py: the one-time update of the printer.cfg safety values.

Pure Python, no printer: every case works on a temporary printer.cfg and a temporary marker path."""
import importlib.util
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'migrate-printer-cfg.py')
TEMPLATE = os.path.join(ROOT, 'config', 'templates', 'printer.cfg.template')

spec = importlib.util.spec_from_file_location('migrate_printer_cfg', SCRIPT)
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)

SAVE = (
    "\n#*# <---------------------- SAVE_CONFIG ---------------------->\n"
    "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n"
    "#*#\n"
    "#*# [extruder]\n"
    "#*# min_temp = -100\n"
    "#*# control = pid\n"
    "#*#\n"
    "#*# [idle_timeout]\n"
    "#*# timeout = 3600000\n"
    "#*#\n"
    "#*# [verify_heater extruder]\n"
    "#*# heating_gain = 1\n"
)

OLD = (
    "[include printer_MCU.cfg]\n"
    "[include unbound_macro.cfg]\n"
    "\n"
    "[extruder]\n"
    "nozzle_diameter: 0.400\n"
    "min_temp: -100\n"
    "max_temp: 350\n"
    "\n"
    "[verify_heater extruder]\n"
    "max_error: 200\n"
    "check_gain_time: 100\n"
    "hysteresis: 10\n"
    "heating_gain: 1\n"
    "\n"
    "[heater_bed]\n"
    "min_temp: -50\n"
    "max_temp: 140\n"
    "\n"
    "[idle_timeout]\n"
    "timeout: 3600000\n"
    "\n"
    "[temperature_sensor host]\n"
    "sensor_type: temperature_host\n"
    "min_temp: -100\n"
    "max_temp: 95\n"
)

MACRO_CFG = "[gcode_macro _UNBOUND_IDLE_TIMEOUT]\ngcode:\n    M84\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfg = os.path.join(self.d, 'printer.cfg')
        self.state = os.path.join(self.d, 'state', 'printer-cfg-safety-migrated')
        with open(os.path.join(self.d, 'unbound_macro.cfg'), 'w', newline='') as fh:
            fh.write(MACRO_CFG)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def put(self, text):
        with open(self.cfg, 'wb') as fh:
            fh.write(text.encode('utf-8'))

    def get(self):
        with open(self.cfg, 'rb') as fh:
            return fh.read().decode('utf-8')

    def run_it(self, **kw):
        out = io.StringIO()
        rc = mig.run(self.cfg, self.state, out=out, **kw)
        return rc, out.getvalue()


class OldValues(Base):
    def test_old_values_are_changed(self):
        self.put(OLD)
        rc, out = self.run_it()
        self.assertEqual(rc, 0)
        t = self.get()
        self.assertIn("[extruder]\nnozzle_diameter: 0.400\nmin_temp: -20\n", t)
        self.assertIn("[heater_bed]\nmin_temp: -20\n", t)
        self.assertIn("check_gain_time: 20\n", t)
        self.assertIn("heating_gain: 2\n", t)
        self.assertIn("[idle_timeout]\ntimeout: 3600\ngcode:\n    _UNBOUND_IDLE_TIMEOUT\n", t)
        self.assertIn("changed: [extruder] min_temp: -100 -> -20", out)
        self.assertIn("changed: [idle_timeout] gcode: added", out)

    def test_other_section_untouched(self):
        self.put(OLD)
        self.run_it()
        t = self.get()
        host = t[t.index("[temperature_sensor host]"):]
        self.assertIn("min_temp: -100\n", host)

    def test_spaces_equals_and_comment_tolerated(self):
        self.put("[extruder]\nmin_temp =   -100   # old one\n[heater_bed]\nmin_temp:-50.0\n")
        self.run_it()
        t = self.get()
        self.assertIn("min_temp =   -20   # old one\n", t)
        self.assertIn("min_temp:-20\n", t)

    def test_commented_lines_untouched(self):
        self.put("[extruder]\n#min_temp: -100\nmin_temp: -100\n")
        self.run_it()
        self.assertEqual(self.get(), "[extruder]\n#min_temp: -100\nmin_temp: -20\n")

    def test_missing_option_is_not_added(self):
        self.put("[extruder]\nmax_temp: 350\n")
        rc, out = self.run_it()
        self.assertEqual(self.get(), "[extruder]\nmax_temp: 350\n")
        self.assertIn("not in this file", out)
        self.assertFalse(os.path.exists(self.cfg + '.pre-safety.bak'))


class OwnerValues(Base):
    def test_owner_values_stay(self):
        text = OLD.replace("min_temp: -100\nmax_temp: 350", "min_temp: 0\nmax_temp: 350") \
                  .replace("timeout: 3600000", "timeout: 7200") \
                  .replace("heating_gain: 1\n", "heating_gain: 3\n")
        self.put(text)
        rc, out = self.run_it()
        t = self.get()
        self.assertIn("[extruder]\nnozzle_diameter: 0.400\nmin_temp: 0\n", t)
        self.assertIn("[idle_timeout]\ntimeout: 7200\n\n", t)
        self.assertNotIn("_UNBOUND_IDLE_TIMEOUT", t)       # not the old timeout -> no gcode either
        self.assertIn("heating_gain: 3\n", t)
        self.assertIn("check_gain_time: 20\n", t)          # the other line of the section still moves
        self.assertIn("[extruder] min_temp: 0 (left as it is)", out)
        self.assertIn("[idle_timeout] timeout: 7200 (left as it is)", out)

    def test_a_section_with_its_own_gcode_stays_whole(self):
        """one hour together with a gcode of the owner's (here: motors off) would end a paused print"""
        text = "[include unbound_macro.cfg]\n[idle_timeout]\ntimeout: 3600000\ngcode:\n    M84\n"
        self.put(text)
        rc, out = self.run_it()
        self.assertEqual(self.get(), text)
        self.assertIn("gcode: of its own", out)

class Include(Base):
    def test_no_include_leaves_the_idle_section_alone(self):
        """without the macro Klipper's own idle action (heaters AND motors off) would hit a paused print after an
        hour: the timeout only changes together with the macro, the other values change as usual"""
        self.put(OLD.replace("[include unbound_macro.cfg]\n", ""))
        rc, out = self.run_it()
        t = self.get()
        self.assertIn("[idle_timeout]\ntimeout: 3600000\n", t)
        self.assertNotIn("gcode:", t)
        self.assertIn("left as it is -- unbound_macro.cfg is not included", out)
        self.assertNotIn("[idle_timeout] timeout: 3600000 -> 3600", out)
        self.assertIn("min_temp: -20", t)

    def test_commented_include_no_gcode(self):
        self.put(OLD.replace("[include unbound_macro.cfg]", "#[include unbound_macro.cfg]"))
        self.run_it()
        self.assertNotIn("gcode:", self.get())

    def test_include_without_macro_no_gcode(self):
        with open(os.path.join(self.d, 'unbound_macro.cfg'), 'w') as fh:
            fh.write("[gcode_macro SOMETHING_ELSE]\ngcode:\n")
        self.put(OLD)
        self.run_it()
        self.assertNotIn("gcode:", self.get())

    def test_include_by_absolute_path(self):
        other = os.path.join(self.d, 'kit', 'config')
        os.makedirs(other)
        with open(os.path.join(other, 'unbound_macro.cfg'), 'w') as fh:
            fh.write(MACRO_CFG)
        os.remove(os.path.join(self.d, 'unbound_macro.cfg'))
        self.put(OLD.replace("[include unbound_macro.cfg]",
                             "[include %s]" % os.path.join(other, 'unbound_macro.cfg')))
        self.run_it()
        self.assertIn("gcode:\n    _UNBOUND_IDLE_TIMEOUT\n", self.get())


class SaveConfig(Base):
    def test_save_config_block_byte_identical(self):
        self.put(OLD + SAVE)
        self.run_it()
        t = self.get()
        self.assertTrue(t.endswith(SAVE))
        self.assertIn("[extruder]\nnozzle_diameter: 0.400\nmin_temp: -20\n", t)

    def test_live_looking_lines_after_marker_untouched(self):
        # Lines without '#*#' after the marker are still part of the block and must not move.
        tail = "\n#*# <---------------------- SAVE_CONFIG ---------------------->\n[extruder]\nmin_temp: -100\n"
        self.put("[heater_bed]\nmin_temp: -50\n" + tail)
        self.run_it()
        self.assertEqual(self.get(), "[heater_bed]\nmin_temp: -20\n" + tail)


class OnceAndFiles(Base):
    def test_idempotent(self):
        self.put(OLD + SAVE)
        self.run_it()
        first = self.get()
        rc, out = self.run_it(force=True)
        self.assertEqual(self.get(), first)
        self.assertIn("nothing to change", out)

    def test_marker_stops_second_run(self):
        self.put(OLD)
        self.run_it()
        self.assertTrue(os.path.isfile(self.state))
        self.put(OLD)                                     # the owner puts the old values back
        rc, out = self.run_it()
        self.assertEqual(self.get(), OLD)
        self.assertIn("already done once", out)
        self.run_it(force=True)
        self.assertIn("min_temp: -20", self.get())

    def test_marker_written_even_when_nothing_changes(self):
        self.put("[extruder]\nmin_temp: -20\n")
        self.run_it()
        self.assertTrue(os.path.isfile(self.state))

    def test_no_file_no_marker(self):
        rc, out = self.run_it()
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.state))

    def test_backup_made_once_and_not_overwritten(self):
        self.put(OLD)
        self.run_it()
        bak = self.cfg + '.pre-safety.bak'
        with open(bak, 'rb') as fh:
            self.assertEqual(fh.read(), OLD.encode())
        self.put(OLD.replace("-50", "-50 "))
        self.run_it(force=True)
        with open(bak, 'rb') as fh:
            self.assertEqual(fh.read(), OLD.encode())

    def test_crlf_stays_crlf(self):
        crlf = (OLD + SAVE).replace("\n", "\r\n")
        self.put(crlf)
        self.run_it()
        with open(self.cfg, 'rb') as fh:
            raw = fh.read()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertIn(b"[idle_timeout]\r\ntimeout: 3600\r\ngcode:\r\n    _UNBOUND_IDLE_TIMEOUT\r\n", raw)
        self.assertTrue(raw.endswith(SAVE.replace("\n", "\r\n").encode()))

    def test_no_trailing_newline(self):
        self.put("[include unbound_macro.cfg]\n[idle_timeout]\ntimeout: 3600000")
        self.run_it()
        self.assertEqual(self.get(),
                         "[include unbound_macro.cfg]\n[idle_timeout]\ntimeout: 3600\ngcode:\n    _UNBOUND_IDLE_TIMEOUT")

    def test_dry_run_writes_nothing(self):
        self.put(OLD)
        rc, out = self.run_it(dry_run=True)
        self.assertEqual(self.get(), OLD)
        self.assertFalse(os.path.exists(self.state))
        self.assertFalse(os.path.exists(self.cfg + '.pre-safety.bak'))
        self.assertIn("dry run", out)
        self.assertIn("changed: [heater_bed] min_temp: -50 -> -20", out)

    @unittest.skipIf(os.name == 'nt', 'POSIX file modes')
    def test_mode_kept(self):
        self.put(OLD)
        os.chmod(self.cfg, 0o640)
        self.run_it()
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o640)

    def test_cli_env_paths(self):
        self.put(OLD)
        env = dict(os.environ, UNBOUND_PRINTER_CFG=self.cfg, UNBOUND_PRINTER_CFG_STATE=self.state)
        r = subprocess.run([__import__('sys').executable, SCRIPT, '--dry-run'], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("changed: [extruder] min_temp: -100 -> -20", r.stdout)
        self.assertEqual(self.get(), OLD)


def _git_head_template():
    try:
        r = subprocess.run(['git', '-C', ROOT, 'show', 'HEAD:config/templates/printer.cfg.template'],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode('utf-8') if r.returncode == 0 else None


def _section_options(text, section, options):
    """{option: value} of the active lines of one section (first block above any SAVE_CONFIG line)."""
    res, cur = {}, None
    for line in text.splitlines():
        m = re.match(r'^\[([^\]]+)\]', line)
        if m:
            cur = ' '.join(m.group(1).split())
            continue
        if cur != section:
            continue
        m = re.match(r'^([A-Za-z0-9_]+)\s*[:=]\s*(.*?)\s*$', line)
        if m and m.group(1) in options:
            res[m.group(1)] = m.group(2)
        if line.startswith('    ') and cur == 'idle_timeout' and 'gcode' in res:
            res['gcode_body'] = line.strip()
    return res


class AgainstHeadTemplate(Base):
    def test_head_template_becomes_new_template(self):
        head = _git_head_template()
        if head is None:
            self.skipTest('git or HEAD template not available')
        if 'timeout: 3600000' not in head:
            self.skipTest('HEAD already carries the new values')
        # The HEAD template includes unbound_macro.cfg by its absolute printer path; point it at the kit copy.
        head = re.sub(r'^\[include [^\]]*unbound_macro\.cfg\]', '[include %s]'
                      % os.path.join(ROOT, 'config', 'unbound_macro.cfg').replace('\\', '/'), head, flags=re.M)
        self.put(head)
        rc, out = self.run_it()
        self.assertEqual(rc, 0, out)
        got = self.get()
        with open(TEMPLATE, encoding='utf-8') as fh:
            want = fh.read()
        for sec, opts in (('idle_timeout', ('timeout', 'gcode')),
                          ('extruder', ('min_temp',)),
                          ('heater_bed', ('min_temp',)),
                          ('verify_heater extruder', ('check_gain_time', 'heating_gain')),
                          ('temperature_sensor host', ('min_temp',))):
            self.assertEqual(_section_options(got, sec, opts), _section_options(want, sec, opts), sec)
        self.assertNotIn('left as it is', out)


if __name__ == '__main__':
    unittest.main()
