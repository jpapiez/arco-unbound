"""A pause parks above the highest point of the print, and RESUME comes back at that height.

Printing object by object, finished objects stand higher than the layer being printed. arco_ams keeps the
highest Z the job has put material at (print_max_z, read once a second), _UNBOUND_PARK lifts above it
(tests/test_unbound_macros.py), and in front of Klipper's resume the head first goes back over the paused position
at the travel height -- Klipper's own move back is one straight line, down through whatever stands in between."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_arco_ams_motion as m                # noqa: E402
import test_pause_nozzle as pn                  # noqa: E402
import arco_ams                                 # noqa: E402


class GcodeMove(object):
    """gcode_move as far as the driver looks at it: the commanded position, the offsets, Klipper's saved states"""

    def __init__(self, position, saved=None, base=(0., 0., 0., 0.)):
        self.last_position = list(position)
        self.base_position = list(base)
        self.saved_states = {}
        if saved is not None:
            self.saved_states['PAUSE_STATE'] = {'last_position': list(saved)}

    def get_status(self, eventtime):
        return {'position': list(self.last_position),
                'gcode_position': [a - b for a, b in zip(self.last_position, self.base_position)]}


def paused(position, saved, top=0., base=(0., 0., 0., 0.), homed='xyz', zmax=303.):
    r = pn.rig(target=215., temperature=215.)
    r.printer.extra['gcode_move'] = GcodeMove(position, saved, base)
    r.printer.toolhead.homed = homed
    status = r.printer.toolhead.get_status

    def get_status(eventtime):
        st = dict(status(eventtime))
        st['axis_maximum'] = [330., 330., zmax, 0.]
        return st
    r.printer.toolhead.get_status = get_status
    r.ams.print_max_z = top
    return r


def moves(r):
    out = []
    for script in r.gcode.scripts:
        out += [ln for ln in script.split('\n') if ln.startswith(('G1 ', 'SAVE_GCODE', 'RESTORE_GCODE', 'G90', '<'))]
    return out


class ReturnAbove(unittest.TestCase):
    def test_back_at_the_height_of_the_highest_part_then_klipper_lowers(self):
        """object by object: paused at Z 10 beside a finished object of 80 mm; parked at 85"""
        r = paused(position=(140., 295., 85., 0.), saved=(60., 70., 10., 0.), top=80.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r), ['SAVE_GCODE_STATE NAME=arco_ams_return', 'G90', 'G1 X60.000 Y70.000 F4000',
                                    'RESTORE_GCODE_STATE NAME=arco_ams_return', '<resume>'])

    def test_a_head_that_stands_lower_goes_up_first(self):
        """parked with the 5 mm of an older macro, or moved down by hand in the pause: up before it travels"""
        r = paused(position=(140., 295., 15., 0.), saved=(60., 70., 10., 0.), top=80.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r)[2:4], ['G1 Z85.000 F1000', 'G1 X60.000 Y70.000 F4000'])
        self.assertEqual(moves(r)[-1], '<resume>')

    def test_layer_by_layer_it_is_the_five_millimetres_it_was(self):
        r = paused(position=(140., 295., 15., 0.), saved=(60., 70., 10., 0.), top=10.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r), ['SAVE_GCODE_STATE NAME=arco_ams_return', 'G90', 'G1 X60.000 Y70.000 F4000',
                                    'RESTORE_GCODE_STATE NAME=arco_ams_return', '<resume>'])

    def test_without_a_known_height_five_above_the_paused_position(self):
        r = paused(position=(140., 295., 10., 0.), saved=(60., 70., 10., 0.), top=0.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r)[2], 'G1 Z15.000 F1000')

    def test_the_offsets_of_the_gcode_position_are_taken_off(self):
        """G1 takes G-code coordinates; the saved position is the commanded one (offset included)"""
        r = paused(position=(140., 295., 85., 0.), saved=(60., 70., 10., 0.), top=80., base=(0., 0., -0.2, 0.))
        r.ams.print_max_z = 90.
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r)[2:4], ['G1 Z95.200 F1000', 'G1 X60.000 Y70.000 F4000'])

    def test_never_above_the_z_travel(self):
        r = paused(position=(140., 295., 290., 0.), saved=(60., 70., 289., 0.), top=300., zmax=303.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r)[2], 'G1 Z302.500 F1000')

    def test_not_parked_nothing_moves(self):
        """PAUSE PARK=0, or a pause that never left the part: Klipper's resume alone, as before"""
        r = paused(position=(60.2, 70.1, 10., 0.), saved=(60., 70., 10., 0.), top=80.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r), ['<resume>'])

    def test_not_homed_or_no_paused_position_leaves_it_to_klipper(self):
        r = paused(position=(140., 295., 85., 0.), saved=(60., 70., 10., 0.), top=80., homed='xy')
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r), ['<resume>'])
        r = paused(position=(140., 295., 85., 0.), saved=None, top=80.)
        r.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(moves(r), ['<resume>'])


class HighestPoint(unittest.TestCase):
    def setUp(self):
        self.r = m.MotionRig(values={'stage': 'motion'})
        self.gm = GcodeMove((10., 10., 0., 0.))
        self.r.printer.extra['gcode_move'] = self.gm
        self.used = 0.
        ps = self.r.printer.print_stats
        ps.get_status = lambda eventtime: {'state': ps.state, 'filament_used': self.used}

    def tick(self, state, z, extruded=0.):
        self.r.printer.print_stats.state = state
        self.gm.last_position[2] = z
        self.used += extruded
        nxt = self.r.ams._z_tick(100.)
        self.assertEqual(nxt, 100. + arco_ams.Z_SAMPLE)
        return self.r.ams.print_max_z

    def test_counts_only_where_material_is_laid(self):
        self.assertEqual(self.tick('standby', 150.), 0.)
        self.assertEqual(self.tick('printing', 150.), 0.)             # the job starts with the head up high
        self.assertEqual(self.tick('printing', 0.3, extruded=5.), 0.3)
        self.assertEqual(self.tick('printing', 40.0, extruded=5.), 40.0)
        self.assertEqual(self.tick('printing', 60.0), 40.0)            # a travel between two objects: no material
        self.assertEqual(self.tick('printing', 0.3, extruded=5.), 40.0)   # the next object starts at the bed
        self.assertEqual(self.r.ams.get_status(0.)['print_max_z'], 40.0)

    def test_what_an_ams_sequence_purges_is_no_layer(self):
        # 2026-11-27 on the printer: the purge before the start left the height at 3 mm, and every colour change
        # raised it by its hop, so each change lifted higher than the one before
        self.assertEqual(self.tick('printing', 10.), 0.)                   # the job begins: the first look
        self.assertEqual(self.tick('printing', 0.4, extruded=5.), 0.4)
        self.r.ams.motion.busy = True
        self.assertEqual(self.tick('printing', 4.4, extruded=170.), 0.4)   # at the chute, lifted
        self.assertEqual(self.tick('printing', 4.4, extruded=2.), 0.4)     # the retract given back
        self.r.ams.motion.busy = False
        self.assertEqual(self.tick('printing', 0.4), 0.4)                  # back at the part, nothing laid yet
        self.assertEqual(self.tick('printing', 0.6, extruded=5.), 0.6)     # the print goes on

    def test_a_pause_keeps_it_and_the_end_of_the_job_forgets_it(self):
        self.tick('printing', 0.3)
        self.tick('printing', 40.0, extruded=5.)
        self.assertEqual(self.tick('paused', 120.0, extruded=30.), 40.0)   # lifted, loading by hand: not a height
        self.assertEqual(self.tick('printing', 125.0), 40.0)               # resumed, still on its way down
        self.assertEqual(self.tick('printing', 40.2, extruded=1.), 40.2)   # the print goes on
        for end in ('complete', 'cancelled', 'error', 'standby'):
            self.r.ams.print_max_z = 40.
            self.assertEqual(self.tick(end, 40.0), 0.)

    def test_a_failing_look_never_raises(self):
        self.r.printer.print_stats.get_status = lambda eventtime: 1 / 0
        self.assertEqual(self.r.ams._z_tick(5.), 5. + arco_ams.Z_SAMPLE)


if __name__ == '__main__':
    unittest.main()
