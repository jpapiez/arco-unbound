"""The start G-code of the kit's Orca profiles (orca/*.json) and the probing speed, 2026-12-02.

Order: nozzle to 140 C, bed to print temperature with the heat soak (M190), G28 (wipes at 140 C), mesh, print
temperature, load. Two other orders were tried on the test printer on 2026-12-01 and dropped: loading before the
mesh (the AMS reports +PAUSE:7 about a minute after feeding a slot nothing draws from) and a hot nozzle wipe before
the mesh (it left a film that made the first touches read up to 0.25 mm high). The part fan stays off during the
mesh: it made the touches measurably noisier. Every probing touch runs at 5 mm/s; Z homing keeps the original
firmware's 5 then 3 mm/s."""
import glob
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILES = sorted(glob.glob(os.path.join(ROOT, 'orca', '*.json')))


def start_lines(path):
    with open(path, encoding='utf-8') as fh:
        g = json.load(fh)['machine_start_gcode']
    return [ln.split(';')[0].strip() for ln in g.split('\n') if ln.split(';')[0].strip()]


def read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


class PrintStartOrder(unittest.TestCase):

    def test_three_profiles(self):
        self.assertEqual(len(PROFILES), 3)

    def test_soak_home_mesh_then_load(self):
        for path in PROFILES:
            name = os.path.basename(path)
            lines = start_lines(path)

            def at(prefix):
                hits = [n for n, ln in enumerate(lines) if ln.startswith(prefix)]
                self.assertEqual(len(hits), 1, '%s: %s' % (name, prefix))
                return hits[0]
            mesh = [n for n, ln in enumerate(lines) if ln == 'G30' or ln.startswith('BED_MESH_CALIBRATE')]
            self.assertEqual(len(mesh), 1, name)
            order = [at('M109 S140'), at('M190 S[bed_temperature_initial_layer_single]'), at('G28'), mesh[0],
                     at('M109 S[nozzle_temperature_initial_layer]'),
                     at('{if size(filament_diameter) > 1}UNBOUND_PRINT_START'), at('T0')]
            self.assertEqual(order, sorted(order), name)

    def test_nothing_loaded_cleaned_or_blown_before_the_mesh(self):
        for path in PROFILES:
            lines = start_lines(path)
            mesh = [n for n, ln in enumerate(lines) if ln == 'G30' or ln.startswith('BED_MESH_CALIBRATE')][0]
            before = lines[:mesh]
            self.assertFalse([ln for ln in before if ln.startswith(('T0', 'UNBOUND_PRINT_START', 'UNBOUND_NOZZLE_CLEAN'))],
                             path)
            self.assertFalse([ln for ln in lines if re.match(r'M106 S(?!0\b)', ln)], path)   # no part fan for the mesh

    def test_probing_at_5_mm_s_homing_as_the_original(self):
        tpl = read('config/templates/printer.cfg.template')
        probe = tpl[tpl.index('[probe]'):]
        self.assertRegex(probe[:probe.index('\n[', 1)], r'\nspeed: 5\n')
        z = tpl[tpl.index('[stepper_z]'):]
        z = z[:z.index('\n[', 1)]
        self.assertRegex(z, r'\nhoming_speed: 5\n')
        self.assertRegex(z, r'\nsecond_homing_speed: 3\n')     # the original firmware's value, kept (2026-12-02)
        self.assertIn("params.MESH_SPEED|default(5)", read('config/templates/AddOn.cfg.template'))


if __name__ == '__main__':
    unittest.main()


class OwnEndAndPause(unittest.TestCase):
    """2026-12-14: the end and pause G-code were inherited from OrcaSlicer's bundled Arco profile, so an Orca update
    could change how every print of the kit ends; the profiles now carry their own"""

    def test_every_profile_ends_with_print_end_and_pauses_with_m601(self):
        self.assertEqual(len(PROFILES), 3)
        for path in PROFILES:
            with open(path, encoding='utf-8') as fh:
                d = json.load(fh)
            end = [l.split(';')[0].strip() for l in d['machine_end_gcode'].split('\n')]
            self.assertEqual([l for l in end if l], ['PRINT_END'], path)
            self.assertEqual(d['machine_pause_gcode'], 'M601', path)


class PinnedMachineValues(unittest.TestCase):
    """2026-12-14: the profiles inherit OrcaSlicer's Arco printer (its process and filament presets stay available),
    but what the kit depends on is pinned in them: an update of the inherited printer cannot move it"""

    def test_the_values_the_kit_depends_on(self):
        want = {'gcode_flavor': 'klipper', 'printable_area': ['0x0', '300x0', '300x300', '0x300'],
                'printable_height': '300', 'single_extruder_multi_material': '1', 'manual_filament_change': '0',
                'enable_filament_ramming': '0', 'use_relative_e_distances': '1', 'thumbnails': '240x224/PNG'}
        for path in PROFILES:
            with open(path, encoding='utf-8') as fh:
                d = json.load(fh)
            self.assertEqual(d['inherits'], 'Phrozen Arco 0.4 nozzle', path)
            for k, v in want.items():
                self.assertEqual(d.get(k), v, (path, k))
