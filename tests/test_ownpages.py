"""Offline tests for the pages of 2026-11-09 (arcoscreen/ownpages.py): move, temperatures, calibrate, filament
without an AMS, the AMS positions card, the no-AMS note on home, the privacy mode.   py tests/test_ownpages.py"""
import asyncio
import os
import sys
import tempfile
import time
import unittest

from arcoscreen.tjc import Frame

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpages, ownpanel           # noqa: E402
from test_ownpanel import drain, make_screen, settle         # noqa: E402


class Base(unittest.TestCase):
    page = 'home'

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, self.runner, _ = make_screen(self.tmp)
        self.s.state['extruder'] = {'temperature': 25.0, 'target': 0.0}
        self.s.state['heater_bed'] = {'temperature': 24.0, 'target': 0.0}
        self.s.state['print_stats'] = {'state': 'standby'}
        self.s.state['toolhead'] = {'homed_axes': '', 'axis_minimum': [0, 0, -2, 0],
                                    'axis_maximum': [300, 300, 300, 0], 'position': [0, 0, 0, 0]}
        self.s.state['gcode_move'] = {'gcode_position': [10.0, 20.0, 5.0, 0], 'homing_origin': [0, 0, 0.05, 0]}
        self.panel.page_detected(own_hmi.PAGES[self.page])
        drain(self.panel)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']


class Move(Base):
    page = 'move'

    def test_render_and_steps(self):
        self.s.handle('move:open')
        cmds = drain(self.panel)
        self.assertIn('t_pos.txt="X ?   Y ?   Z ?"', cmds)
        self.assertIn('b_st2.txt="10"', cmds)                 # 1 / 10 / 50 / 100 mm, 10 mm preselected
        self.assertIn('b_st4.txt="100"', cmds)
        self.assertIn('b_st2.picc=b_st2.picc2', cmds)        # the chosen step lit (pressed picture)
        self.assertIn('b_st1.picc=move.pic', cmds)
        self.s.handle('move:step 1')
        cmds = drain(self.panel)
        self.assertIn('b_st1.picc=b_st1.picc2', cmds)
        self.assertIn('b_st2.picc=move.pic', cmds)

    def test_jog_needs_homing_or_force(self):
        self.s.handle('move:jog x 1')
        settle()
        self.assertEqual(self.scripts(), [])
        self.assertIn('page confirm', drain(self.panel))          # "axis not homed"
        self.s.state['toolhead']['homed_axes'] = 'xyz'
        self.panel.page_detected(own_hmi.PAGES['move'])
        self.s.handle('move:jog z -1')
        settle()
        self.assertEqual(self.scripts()[-1], 'G91\nG1 Z-10 F600\nG90')

    def test_forced_move_after_warning(self):
        self.s.handle('move:force')
        self.assertIn('page confirm', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertTrue(self.s.mv_force)
        self.s.handle('move:step 4')                              # 50 mm, capped at 10 when forced
        self.s.handle('move:jog y -1')
        settle()
        self.assertEqual(self.scripts()[-1], 'SET_KINEMATIC_POSITION Y=150.0 SET_HOMED=Y\nG91\nG1 Y-10 F6000\nG90\n'
                                             'SET_KINEMATIC_POSITION SET_HOMED=NONE CLEAR_HOMED=Y')
        # X was homed before: it stays homed, Z (never homed) is not marked homed by the last line
        self.s.merge({'toolhead': {'homed_axes': 'x'}})
        self.s.handle('move:jog y -1')
        settle()
        self.assertTrue(self.scripts()[-1].endswith('SET_KINEMATIC_POSITION SET_HOMED=X CLEAR_HOMED=Y'))
        self.s.handle('move:force')                               # off again without a question
        self.assertFalse(self.s.mv_force)

    def test_home_off_and_printing(self):
        self.s.handle('move:home xy')
        self.s.handle('move:home all')
        self.s.handle('move:off')
        settle()
        self.assertEqual(self.scripts(), ['G28 X Y', 'G28', 'M84'])
        self.s.state['print_stats'] = {'state': 'printing'}
        self.s.handle('move:home all')
        settle()
        self.assertEqual(len(self.scripts()), 3)


class TempPresets(Base):
    """display 0.6.11: the presets are the owner's (labels from the host, edit mode, keyboard into t_nv)"""
    page = 'temps'

    def setUp(self):
        super().setUp()
        self.s.panel_fw = '0.6.11'

    def test_labels_and_heating(self):
        self.s.handle('temps:open')
        cmds = drain(self.panel)
        self.assertIn('b_n1.txt="PLA\\r220°"', cmds)
        self.assertIn('b_n2.txt="PETG\\r240°"', cmds)
        self.assertIn('b_n3.txt="ABS\\r260°"', cmds)
        self.assertIn('b_b3.txt="100°"', cmds)
        self.assertIn('b_edit.txt="Edit presets"', cmds)
        self.assertIn('b_edit.picc=temps.pic', cmds)
        self.s.handle('temps:preset n 2')
        self.s.handle('temps:preset b 3')
        settle()
        self.assertEqual(self.scripts(), ['SET_HEATER_TEMPERATURE HEATER=extruder TARGET=240',
                                          'SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=100'])

    def test_heat_soak_switch(self):
        """display 0.6.12 (2026-11-30): the heat soak on / off in the bed card, kept in save_variables"""
        self.s.panel_fw = '0.6.12'
        self.s.handle('temps:open')
        cmds = drain(self.panel)
        self.assertIn('t_soak.txt="Heat soak off"', cmds)                      # nothing saved: off (2026-12-02)
        self.assertTrue(any(c.startswith('p_soak.pic=') for c in cmds))
        self.s.handle('temps:soak')
        settle()
        self.assertEqual(self.scripts(), ['UNBOUND_HEAT_SOAK ENABLE=1'])
        self.s.merge({'save_variables': {'variables': {'unbound_heat_soak_s': 360}}})
        self.assertIn('t_soak.txt="Heat soak 6 min"', drain(self.panel))
        self.s.handle('temps:soak')
        settle()
        self.assertEqual(self.scripts()[-1], 'UNBOUND_HEAT_SOAK ENABLE=0')
        self.s.merge({'save_variables': {'variables': {'unbound_heat_soak_s': 240}}})
        self.assertIn('t_soak.txt="Heat soak 4 min"', drain(self.panel))
        self.s.panel_fw = '0.6.11'                                              # older panels have no box
        self.s.handle('temps:open')
        self.assertFalse(any('soak' in c for c in drain(self.panel)))

    def test_edit_mode_types_a_preset(self):
        self.s.handle('temps:open')
        drain(self.panel)
        self.s.handle('temps:edit')
        cmds = drain(self.panel)
        self.assertIn('b_edit.picc=b_edit.picc2', cmds)       # pressed look while editing
        self.assertIn('b_edit.txt="Done"', cmds)
        self.s.handle('temps:preset n 2')
        cmds = drain(self.panel)
        self.assertIn('kbd.va_cmp.val=temps.t_nv.id', cmds)
        self.assertIn('kbd.t_in.txt="240"', cmds)
        self.assertEqual(cmds[-1], 'page kbd')
        settle()
        self.assertEqual(self.scripts(), [])                    # no heating in the edit mode
        self.assertEqual(self.s.num_pending[:2], ('temps', 'pn2'))
        self.s.num_apply('temps', 'pn2', 't_nv', '245')          # back from the keyboard
        self.assertEqual(self.s.temp_presets('n'), (220, 245, 260))
        self.assertIn('b_n2.txt="PETG\\r245°"', drain(self.panel))
        self.s.num_apply('temps', 'pn1', 't_nv', '400')          # outside 150..290: kept
        self.s.num_apply('temps', 'pb1', 't_nv', '70')
        self.assertEqual(self.s.temp_presets('n'), (220, 245, 260))
        self.assertEqual(self.s.temp_presets('b'), (70, 80, 100))
        self.assertEqual(self.s.settings.get('presets_n'), [220, 245, 260])   # survives a restart
        self.s.handle('temps:edit')
        self.assertIn('b_edit.picc=temps.pic', drain(self.panel))
        self.s.handle('temps:preset n 2')
        settle()
        self.assertEqual(self.scripts(), ['SET_HEATER_TEMPERATURE HEATER=extruder TARGET=245'])

    def test_bad_stored_values_fall_back(self):
        self.s.settings.set('presets_n', [100, 'x'])
        self.assertEqual(self.s.temp_presets('n'), (220, 240, 260))

    def test_loading_stays_hotter_than_the_presets(self):
        """the owner's rule (2026-11-29): loading by hand heats at least 10 C above the matching preset"""
        self.assertEqual([t for t, _ in self.s.load_choices()], [230, 250, 270])
        self.s.settings.set('presets_n', [235, 255, 290])
        self.assertEqual([t for t, _ in self.s.load_choices()], [245, 265, 300])

    def test_older_panel_gets_no_preset_labels(self):
        self.s.panel_fw = '0.6.10'
        self.s.handle('temps:open')
        self.assertFalse(any('b_edit' in c or 'b_n1.txt' in c for c in drain(self.panel)))


class Temps(Base):
    page = 'temps'

    def test_presets_heat_to_what_the_buttons_show(self):
        """display 0.6.x draws PLA 215 / PETG 240 / ABS 255 and sends 200 / 220 / 250; a typed 220 stays 220"""
        for sent in ('200', '220', '250', '0', '230'):
            self.s.handle('temps:set n ' + sent)
        self.s.handle('temps:set b 80')                              # the bed presets already agree
        self.s.temps_event('set', 'n 220', typed=True)
        settle()
        self.assertEqual(self.scripts(), ['SET_HEATER_TEMPERATURE HEATER=extruder TARGET=%d' % t
                                          for t in (215, 240, 255, 0, 230)]
                         + ['SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=80',
                            'SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220'])

    def test_presets_steps_and_off(self):
        self.s.handle('temps:open')
        self.assertIn('t_tn.txt="25 / 0 °C"', drain(self.panel))
        self.s.handle('temps:set n 220')
        self.s.state['heater_bed']['target'] = 60
        self.s.handle('temps:step b 5')
        self.s.handle('temps:step b -500')
        self.s.handle('temps:set n 999')
        self.s.handle('temps:alloff')
        settle()
        # the PETG button sends 220 but shows 240 (display 0.6.x, 2026-11-29): it heats to what it shows
        self.assertEqual(self.scripts(), ['SET_HEATER_TEMPERATURE HEATER=extruder TARGET=240',
                                          'SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65',
                                          'SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0',
                                          'SET_HEATER_TEMPERATURE HEATER=extruder TARGET=300', 'TURN_OFF_HEATERS'])


class Calibrate(Base):
    page = 'calib'

    def fake_gcode(self, responses=(), fail=()):
        """printer.gcode.script answers with G-code responses (like Klipper) or raises for scripts in fail"""
        s = self.s

        async def call(method, params=None, timeout=10):
            s.mr.calls.append((method, params))
            if method == 'printer.gcode.script':
                if any(f in params['script'] for f in fail):
                    raise RuntimeError('Must home axis first')
                for line in responses:
                    s.calib_response(line)
                    s.view_response(line)                  # both, as on_notify does
            return {}
        s.mr.call = call

    def test_zoffset_fine_steps_field_and_info(self):
        self.s.probe_z = -0.14
        self.s.handle('calib:open')
        cmds = drain(self.panel)
        self.assertIn('calib.b_zv.txt="-0.190"', cmds)             # stored -0.14 - babystep +0.05 (global field)
        self.assertTrue(any(c.startswith('t_zoff.txt="-  nozzle higher\\r+  nozzle lower') for c in cmds))
        self.s.handle('calib:zoff -1')                             # minus: nozzle higher
        self.s.handle('calib:zstep')                               # no step sizes here any more: always 0.01
        self.s.handle('calib:zoff 1')                              # plus: nozzle lower
        settle()
        self.assertEqual(self.scripts(), ['SET_GCODE_OFFSET Z_ADJUST=+0.010 MOVE=1',
                                          'SET_GCODE_OFFSET Z_ADJUST=-0.010 MOVE=1'])
        self.s.handle('calib:zinfo')
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Z offset with a load cell"', cmds)
        self.assertIn('p_worm.pic=%d' % own_hmi.PICTURES['idea_base'], cmds)     # the info worm with its bulb

    def zv(self):
        return self.panel.desired[('calib', 'b_zv', 'txt')]

    def test_zoffset_shows_what_saving_stores(self):
        """the card shows stored z_offset - babystep; minus (Z_ADJUST +0.01) makes it more negative"""
        self.s.probe_z = -0.14
        self.s.state['gcode_move']['homing_origin'] = [0, 0, 0.02, 0]
        self.s.handle('calib:open')
        self.assertEqual(self.zv(), '"-0.160"')
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, 0.03, 0]}})    # after one minus
        self.assertEqual(self.zv(), '"-0.170"')
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, -0.01, 0]}})
        self.assertEqual(self.zv(), '"-0.130"')
        self.s.probe_z = None                                      # not read (yet): no number that could mislead
        self.s.handle('calib:open')
        self.assertEqual(self.zv(), '"–"')

    def test_zoffset_save_names_the_resulting_value(self):
        self.s.probe_z = -0.14
        self.s.state['gcode_move']['homing_origin'] = [0, 0, 0.02, 0]
        self.s.handle('calib:zsave')
        # the host wraps the long G-code name where it must (as before), so the check ignores line breaks
        body = self.panel.desired[('confirm', 't_body', 'txt')].replace('\\r', ' ').replace('_ ', '_')
        self.assertIn('The Z offset -0.160 mm is saved in the probe settings', body)
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('Z_OFFSET_APPLY_PROBE', self.scripts()[0])
        self.s.probe_z = None
        self.s.handle('calib:zsave')
        body = self.panel.desired[('confirm', 't_body', 'txt')].replace('\\r', ' ')
        self.assertIn('The Z offset in the probe changes by -0.020 mm', body)

    def test_zoffset_value_field_takes_no_touch(self):
        """no typed value: every load of the page switches the field's touch off (its release opened the keyboard)"""
        self.s.handle('calib:open')
        self.assertIn('tsw b_zv,0', drain(self.panel))
        self.s.handle('calib:open')
        self.assertIn('tsw b_zv,0', drain(self.panel))

    def test_stored_zoffset_is_read_once_per_klipper_start(self):
        async def call(method, params=None, timeout=10):
            self.s.mr.calls.append((method, params))
            if method == 'printer.objects.query':
                return {'status': {'configfile': {'settings': {'probe': {'z_offset': -0.125}}}}}
            if method == 'printer.objects.list':
                return {'objects': ['gcode_move', 'probe']}
            return {}
        self.s.mr.call = call
        asyncio.get_event_loop().run_until_complete(self.s.subscribe())
        self.assertEqual(self.s.probe_z, -0.125)
        self.assertEqual([m for m, _ in self.s.mr.calls].count('printer.objects.query'), 1)
        methods = [m for m, _ in self.s.mr.calls]
        self.assertLess(methods.index('printer.objects.query'), methods.index('printer.objects.subscribe'))

        async def broken(method, params=None, timeout=10):
            if method == 'printer.objects.query':
                raise RuntimeError('Klippy not ready')
            return {}
        self.s.mr.call = broken
        asyncio.get_event_loop().run_until_complete(self.s.load_probe_z())
        self.assertIsNone(self.s.probe_z)                          # an old value is never kept after a restart

    def test_zoffset_typed_value_is_dropped(self):
        # the field takes no touch any more; a keyboard that opens all the same must not move the nozzle
        self.s.handle('num:calib z')
        self.s.handle('calib:open')
        self.s._getters.pop(0).callback('-0,03')
        self.s.handle('num:calib z')
        self.s.handle('calib:open')
        self.s._getters.pop(0).callback('-7')
        settle()
        self.assertEqual(self.scripts(), [])

    def test_ztilt_ends_with_result_dialog(self):
        self.fake_gcode(['// Making the following Z adjustments: stepper_z = 0.300000 stepper_z1 = -0.100000',
                         '// Retries: 1/5 Probed points range: 0.150000 tolerance: 0.010000',
                         '// Retries: 2/5 Probed points range: 0.004000 tolerance: 0.010000'])
        self.s.handle('calib:ztilt')
        self.assertIn('page confirm', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertTrue(any(sc.startswith('M140 S60') and 'Z_TILT_ADJUST' in sc for sc in self.scripts()))
        cmds = drain(self.panel)
        self.assertIn('b_ztilt.txt=" \\r \\r \\r \\rRunning …"', cmds)       # the tile while it runs
        self.assertIn('t_title.txt="Levelling the Z gantry"', cmds)          # the worm page while it runs
        self.assertIn('t_title.txt="Done: Z gantry levelling"', cmds)
        body = [c for c in cmds if c.startswith('t_body.txt=')][-1]
        self.assertTrue(body.startswith('t_body.txt="Level\\r'), body)        # ... and the value at the end
        self.assertIn('0.004 mm', body)
        self.assertIn('retry 2/5', body)
        self.assertEqual(self.s.tilt[1:], (0.004, 0.01, '2/5'))
        self.assertIn('p_worm.pic=%d' % (own_hmi.PICTURES['level_base'] + 2), cmds)   # level: the happy worm

    def test_ztilt_reads_klippers_multi_line_adjustments_and_shows_them_live(self):
        """the real output (test printer, 2026-11-12): the stepper values on their own lines, in one response or one each"""
        self.s.calib_job, self.s.tilt_live = 'ztilt', True
        self.s.calib_response('// Making the following Z adjustments:\n// stepper_z = 0.027463\n// stepper_z1 = 0.043880')
        self.assertAlmostEqual(self.s.tilt[0], 0.027463 - 0.043880)
        self.s.calib_response('// Retries: 0/3 Probed points range: 0.027576 tolerance: 0.010000')
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Levelling the Z gantry"', cmds)
        self.assertTrue(any('0.028 mm' in c and 'The right side is high' in c for c in cmds), cmds)
        self.assertIn('p_worm.pic=%d' % (own_hmi.PICTURES['level_base'] + 3), cmds)   # right high, slight
        self.s.tilt = None
        self.s.calib_response('// Making the following Z adjustments:')               # one line each
        self.s.calib_response('// stepper_z = 0.100000')
        self.s.calib_response('// stepper_z1 = -0.100000')
        self.assertAlmostEqual(self.s.tilt[0], 0.2)
        self.s.handle('confirm:no')                                                    # "Hide"
        self.assertFalse(self.s.tilt_live)
        drain(self.panel)
        self.s.calib_response('// Retries: 1/3 Probed points range: 0.004000 tolerance: 0.010000')
        self.assertNotIn('page confirm', drain(self.panel))                            # stays hidden

    def test_ztilt_level_worm_shows_the_high_side(self):
        """stepper_z is right, stepper_z1 left: raising z more means the right is low, the bubble goes left"""
        self.s.calib_job = 'ztilt'
        self.s.calib_response('// Making the following Z adjustments: stepper_z = 0.300000 stepper_z1 = -0.100000')
        self.s.calib_response('// Retries: 5/5 Probed points range: 0.150000 tolerance: 0.010000')
        self.assertEqual(self.s.tilt_sprite(), 0)                  # left high, steep
        self.s.tilt = (-0.02, 0.02, 0.01, '5/5')
        self.assertEqual(self.s.tilt_sprite(), 3)                  # right high, slight
        self.s.tilt = (0.0, 0.004, 0.01, '1/5')
        self.assertEqual(self.s.tilt_sprite(), 2)

    def test_ztilt_out_of_tolerance(self):
        self.s.calib_job = 'ztilt'
        self.s.calib_response('// Making the following Z adjustments: stepper_z = 0.300000 stepper_z1 = -0.100000')
        self.s.calib_response('// Retries: 5/5 Probed points range: 0.150000 tolerance: 0.010000')
        diff, rng, tol, tries = self.s.tilt
        self.assertAlmostEqual(diff, 0.4)
        self.assertEqual(self.s.calib_result('ztilt'), 'Not within tolerance\rLeft/right difference 0.150 mm\r'
                                                       'tolerance 0.010 mm · retry 5/5\rThe left side is high')

    def test_screws_dialog(self):
        self.fake_gcode(['// front left (base) : x=10.0, y=10.0, z=2.48750',
                         '// front right : x=290.0, y=10.0, z=2.52500 : adjust CW 00:18'])
        self.s.handle('calib:screws')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.s.screws, ['front left: reference', 'front right: CW 00:18'])
        self.assertIn('page view', drain(self.panel))                     # the drawing on the result page
        self.assertEqual([s['turn'] for s in self.s.screw_items], ['', 'CW 00:18'])

    def test_failure_dialog(self):
        self.fake_gcode(fail=['SCREWS_TILT_CALCULATE'])
        self.s.handle('calib:screws')
        self.s.handle('confirm:yes')
        settle()
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Error: Bed screws"', cmds)
        self.assertIn('t_body.txt="Must home axis first"', cmds)
        self.assertIsNone(self.s.calib_job)

    def test_heated_jobs_say_so_and_cool_down_after_a_failure(self):
        self.s.handle('calib:screws')
        self.assertTrue(any('60 °C' in c and '150 °C' in c for c in drain(self.panel) if c.startswith('t_body')))
        self.s.handle('confirm:no')
        self.fake_gcode([], fail=['Z_TILT_ADJUST'])
        self.s.handle('calib:ztilt')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts()[-1], 'TURN_OFF_HEATERS')

    def test_shaper_belt_warmup_box(self):
        self.s.objects = ['gcode_macro BELT_WARMUP', 'gcode_macro CALIBRATE_SHAPER_NEW']
        self.s.handle('calib:shaper')
        cmds = drain(self.panel)
        self.assertTrue(any('Belt warm-up first' in c for c in cmds if c.startswith('xstr')))   # the box, unticked
        x, y, w, h = self.s.CONFIRM_OPT
        self.s.on_frame(Frame('xy', b'', x=x + 20, y=y + 20, pressed=False))                   # tap on it
        self.assertTrue(self.s.settings.get('belt_warmup'))
        self.assertTrue(any(c.startswith('line ') for c in drain(self.panel)))                 # the tick
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('G28\nBELT_WARMUP\nCALIBRATE_SHAPER_NEW', self.scripts())     # homed once, first

    def test_shaper_without_the_warmup_macro_has_no_box(self):
        self.s.objects = ['gcode_macro CALIBRATE_SHAPER_NEW']
        self.s.handle('calib:shaper')
        self.assertFalse(any('Belt warm-up' in c for c in drain(self.panel)))
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('G28\nCALIBRATE_SHAPER_NEW', self.scripts())

    def test_shaper_progress_page(self):
        """a "please wait" page with a bar that follows Klipper's sweep (2026-11-16)"""
        self.s.objects = ['gcode_macro CALIBRATE_SHAPER_NEW']
        gate, plain = asyncio.Event(), self.s.mr.call

        async def held(method, params=None, timeout=10):
            if method == 'printer.gcode.script':
                await gate.wait()
                return None
            return await plain(method, params, timeout)
        self.s.mr.call = held
        self.s.handle('calib:shaper')
        self.s.handle('confirm:yes')
        settle()
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Measuring the input shaper"', cmds)
        self.assertIn('t_body.txt="Getting ready … (loud, a few minutes)"', cmds)
        bar = self.s.PROG_BAR

        def grown():
            """the filled part of the bar: the bar is drawn once and then only grows (no repaint, no flicker)"""
            cmds = drain(self.panel)
            self.assertFalse(any(c.startswith('fill %d,%d,%d' % bar[:3]) for c in cmds))   # no new track
            return sum(int(c.split(',')[2]) for c in cmds
                       if c.startswith('fill ') and c.split(',')[1] == str(bar[1] + 2) and
                       c.split(',')[4] == str(self.s.colour('accent')))
        for line in ('Testing axis x', 'Testing frequency 80 Hz'):
            self.s.on_notify('notify_gcode_response', [line])
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')], '"Axis X: 80 Hz of 130"')
        half_x = int(round((bar[2] - 4) * 0.5 / 2 * ownpages.SHAPER_SWEEP))
        self.assertEqual(grown(), half_x)                                              # half of X
        for line in ('Testing axis y', 'Testing frequency 130 Hz'):
            self.s.on_notify('notify_gcode_response', [line])
        self.assertEqual(grown(), int(round((bar[2] - 4) * ownpages.SHAPER_SWEEP)) - half_x)   # both sweeps done
        self.s.on_notify('notify_gcode_response', ['Calculating the best input shaper parameters for y axis'])
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')], '"Calculating the values for Y …"')
        gate.set()
        settle()
        self.assertIsNone(self.s.shaper_prog)

    def test_shaper_homes_only_when_needed(self):
        """2026-11-19: homed by hand, then the shaper with warm-up homed again"""
        self.s.objects = ['gcode_macro BELT_WARMUP', 'gcode_macro CALIBRATE_SHAPER_NEW',
                          'gcode_macro UNBOUND_HOME_IF_NEEDED']
        self.s.settings.set('belt_warmup', True)
        self.s.handle('calib:shaper')
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('UNBOUND_HOME_IF_NEEDED\nBELT_WARMUP\nCALIBRATE_SHAPER_NEW', self.scripts())

    def test_shaper_progress_counts_the_warmup_first(self):
        """with the warm-up the bar starts with its cycles, then the sweep (2026-11-19)"""
        self.s.objects = ['gcode_macro BELT_WARMUP', 'gcode_macro CALIBRATE_SHAPER_NEW']
        self.s.settings.set('belt_warmup', True)
        gate, plain = asyncio.Event(), self.s.mr.call

        async def held(method, params=None, timeout=10):
            if method == 'printer.gcode.script':
                await gate.wait()
                return None
            return await plain(method, params, timeout)
        self.s.mr.call = held
        self.s.handle('calib:shaper')
        self.s.handle('confirm:yes')
        settle()
        drain(self.panel)
        self.s.on_notify('notify_gcode_response', ['echo: Belt warmup: cycle 6/10'])
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')], '"Warm-up: round 6 of 10"')
        self.assertAlmostEqual(self.s.prog_frac, ownpages.WARM_SHARE * 0.5)
        for line in ('Testing axis x', 'Testing frequency 30 Hz'):
            self.s.on_notify('notify_gcode_response', [line])
        self.assertAlmostEqual(self.s.prog_frac, ownpages.WARM_SHARE)            # the sweep starts after it
        gate.set()
        settle()

    def test_mesh_asks_and_offers_save(self):
        self.s.handle('calib:mesh')
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('M140 S60\nM104 S150\nG28\nM190 S60\nM109 S150\nBED_MESH_CALIBRATE\nTURN_OFF_HEATERS',
                      self.scripts())                      # heated as when printing, homing while it heats
        self.assertIn('page view', drain(self.panel))                     # heatmap with Save on the result page
        self.s.handle('view:a')
        self.assertIn('t_title.txt="Save the result?"', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts()[-1], 'SAVE_CONFIG')

    def test_calibrations_home_only_when_needed(self):
        """2026-11-20: mesh, bed screws, Z tilt and the PID without its macro home only what is missing"""
        self.s.objects = ['gcode_macro UNBOUND_HOME_IF_NEEDED']
        for job, macro in (('mesh', 'BED_MESH_CALIBRATE'), ('screws', 'SCREWS_TILT_CALCULATE'),
                           ('ztilt', 'Z_TILT_ADJUST')):
            self.s.handle('calib:' + job)
            self.s.handle('confirm:yes')
            settle()
            self.assertIn('M140 S60\nM104 S150\nUNBOUND_HOME_IF_NEEDED\nM190 S60\nM109 S150\n%s\nTURN_OFF_HEATERS'
                          % macro, self.scripts())
            self.s.panel.page_detected(own_hmi.PAGES['calib'])
            drain(self.panel)
        # with the macro of the hot clean (2026-12-25) the mesh and the Z tilt go through it, the bed screws do not
        self.s.objects.append('gcode_macro _UNBOUND_HOME_CALIB')
        for job, home, macro in (('mesh', '_UNBOUND_HOME_CALIB', 'BED_MESH_CALIBRATE'),
                                 ('ztilt', '_UNBOUND_HOME_CALIB', 'Z_TILT_ADJUST'),
                                 ('screws', 'UNBOUND_HOME_IF_NEEDED', 'SCREWS_TILT_CALCULATE')):
            self.s.handle('calib:' + job)
            self.s.handle('confirm:yes')
            settle()
            self.assertEqual([s for s in self.scripts() if macro in s][-1],
                             'M140 S60\nM104 S150\n%s\nM190 S60\nM109 S150\n%s\nTURN_OFF_HEATERS' % (home, macro))
            self.s.panel.page_detected(own_hmi.PAGES['calib'])
            drain(self.panel)
        self.s.handle('calib:pid')
        self.s.handle('confirm:yes')
        settle()
        self.assertTrue(any(s.startswith('UNBOUND_HOME_IF_NEEDED\nG90') for s in self.scripts()), self.scripts())

    def test_pid_homes_parks_and_shows_progress(self):
        """2026-11-18: PID ran where the head stood and showed nothing until the result"""
        self.s.objects = ['gcode_macro PID_NOZZLE']
        self.s.panel_fw = '0.6.6'
        gate, plain, sent = asyncio.Event(), self.s.mr.call, []

        async def held(method, params=None, timeout=10):
            if method == 'printer.gcode.script' and 'PID_NOZZLE' in (params or {}).get('script', ''):
                sent.append(params['script'])
                await gate.wait()
            return await plain(method, params, timeout)
        self.s.mr.call = held
        self.s.handle('calib:pid')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(sent, ['PID_NOZZLE TEMP=%d' % ownpages.PID_TEMP])        # the macro homes and parks
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))       # noqa: E731
        bar = lambda: int(self.panel.desired.get(('progress', 'j0', 'val'), '0'))  # noqa: E731
        self.assertEqual(line(), '"Homing and moving into place …"')
        self.s.merge({'extruder': {'temperature': 110.0, 'target': 220.0}})
        self.assertEqual(line(), '"Heating to 220 °C … now 110 °C"')
        self.assertEqual(bar(), 15)                                          # half of the heating share
        temps = [220.0, 223.0, 219.0, 215.0, 214.0, 217.0, 222.0, 224.0, 221.0]   # up, top, down, bottom, up, top
        for t in temps:
            self.s.merge({'extruder': {'temperature': t, 'target': 220.0}})
        self.assertEqual(self.s.pid_prog['peaks'], 3)
        self.assertEqual(line(), '"Control cycle 2 of 6 …"')
        self.assertTrue(30 < bar() < 60)
        gate.set()
        settle()
        self.assertIsNone(self.s.pid_prog)

    def probe_run(self, tile, settings):
        """start mesh / screws with the probe answered by a held G-code call; returns (line, bar, release)"""
        self.s.panel_fw = '0.6.6'
        gate, plain = asyncio.Event(), self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and 'configfile' in (params or {}).get('objects', {}):
                return {'status': {'configfile': {'settings': settings}}}
            if method == 'printer.gcode.script' and ('BED_MESH' in params['script'] or 'SCREWS' in params['script']):
                await gate.wait()
            return await plain(method, params, timeout)
        self.s.mr.call = call
        self.s.handle('calib:' + tile)
        self.s.handle('confirm:yes')
        settle()
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))       # noqa: E731
        bar = lambda: int(self.panel.desired.get(('progress', 'j0', 'val'), '0'))  # noqa: E731
        return line, bar, gate

    def test_mesh_shows_heating_and_points(self):
        """2026-11-18: mesh showed nothing until the result"""
        line, bar, gate = self.probe_run('mesh', {'probe': {'samples': 2}, 'bed_mesh': {'probe_count': [6, 6]}})
        self.assertEqual(self.s.probe_prog['points'], 36)
        self.s.merge({'heater_bed': {'temperature': 30.0, 'target': 60.0},
                      'extruder': {'temperature': 150.0, 'target': 150.0}})
        self.assertEqual(line(), '"Heating: bed 30/60 °C · nozzle 150/150 °C"')
        self.assertEqual(bar(), 8)          # half of the heating part (since 2026-11-30 60 % of the share, then soak)
        # the bed is there: M190's heat soak shows its rest (2026-11-30), then the points
        self.s.merge({'heater_bed': {'temperature': 60.0}, 'unbound_soak': {'waiting': True, 'goal': 360, 'counted': 180}})
        self.assertEqual(line(), '"Bed settling (heat soak): 3:00 left"')
        self.assertEqual(bar(), 20)
        self.s.merge({'unbound_soak': {'waiting': False}})
        self.s.on_notify('notify_gcode_response', ['bed_mesh: generated points'])
        for _ in range(3):
            self.s.on_notify('notify_gcode_response', ['// probe: at 9.998,9.998 bed will contact at z=0.206399'])
        self.assertEqual(line(), '"Point 2 of 36"')                             # 3 samples, 2 per point
        self.s.merge({'heater_bed': {'temperature': 61.0}})                   # heating line is over
        self.assertEqual(line(), '"Point 2 of 36"')
        for _ in range(80):                                                   # with retries: more than 72
            self.s.on_notify('notify_gcode_response', ['probe: at 1.0,2.0 bed will contact at z=0.1'])
        self.assertEqual(line(), '"Point 36 of 36"')
        self.assertEqual(bar(), 98)
        gate.set()
        settle()
        self.assertIsNone(self.s.probe_prog)

    def test_screws_count_the_configured_screws(self):
        settings = {'probe': {'samples': 2},
                    'screws_tilt_adjust': {'screw1': [30, 30], 'screw1_name': 'a', 'screw2': [270, 30],
                                           'screw3': [270, 270], 'screw4': [30, 270], 'screw_thread': 'CW-M4'}}
        line, bar, gate = self.probe_run('screws', settings)
        self.assertEqual(self.s.probe_prog['points'], 4)
        self.s.on_notify('notify_gcode_response', ['probe: at 30.0,30.0 bed will contact at z=0.05'])
        self.assertEqual(line(), '"Point 1 of 4"')
        gate.set()
        settle()
        self.assertIsNone(self.s.probe_prog)

    def test_pid_without_the_macro_still_homes_and_parks(self):
        self.s.objects = []
        self.s.handle('calib:pid')
        self.s.handle('confirm:yes')
        settle()
        script = next(s for s in self.scripts() if 'PID_CALIBRATE' in s)
        self.assertTrue(script.startswith('G28\nG90\nG1 Z10'))
        self.assertIn('PID_CALIBRATE HEATER=extruder TARGET=220', script)

    def test_tile_loses_its_running_label_after_the_job(self):
        """2026-11-18: after shaper / mesh and the save, the calibrate page still said the job was running -- the
        panel pushed the held "running" text again on every entry of the page"""
        gate, plain = asyncio.Event(), self.s.mr.call

        async def held(method, params=None, timeout=10):
            if method == 'printer.gcode.script' and 'BED_MESH_CALIBRATE' in (params or {}).get('script', ''):
                await gate.wait()
            return await plain(method, params, timeout)
        self.s.mr.call = held
        self.s.handle('calib:mesh')
        self.s.handle('confirm:yes')
        settle()
        busy = self.panel.desired.get(('calib', 'b_mesh', 'txt'), '')
        self.assertIn(ownpages.MSG['c_busy'][1], busy)                     # running: the tile says so
        gate.set()
        settle()
        self.assertNotIn(('calib', 'b_mesh', 'txt'), self.panel.desired)    # done: the page's own label again
        drain(self.panel)
        self.panel.goto('calib')                                           # e.g. back after SAVE_CONFIG
        self.assertFalse([c for c in drain(self.panel) if 'b_mesh.txt' in c])

    def mesh_to_save(self, answer):
        """mesh measured, Save on the result page, Yes; SAVE_CONFIG then answered by `answer` (a coroutine)"""
        self.s.panel_fw = '0.6.6'                                         # the progress page of display 0.6.6
        self.s.klippy = 'ready'
        self.s.handle('calib:mesh')
        self.s.handle('confirm:yes')
        settle()
        plain = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.gcode.script' and (params or {}).get('script') == 'SAVE_CONFIG':
                return await answer()
            return await plain(method, params, timeout)
        self.s.mr.call = call
        self.s.handle('view:a')
        self.s.handle('confirm:yes')
        settle()
        return lambda: self.panel.desired.get(('progress', 't_st', 'txt'))

    def test_save_config_restart_returns_to_calibrate(self):
        """the result page stood there through the restart (2026-11-17): progress page, then back"""
        gate = asyncio.Event()

        async def answer():
            await gate.wait()
            raise RuntimeError('Klippy Disconnected')
        line = self.mesh_to_save(answer)
        self.assertEqual(line(), '"Writing printer.cfg …"')
        self.assertIn('page progress', drain(self.panel))
        self.s.mr.klippy_state = 'startup'                                 # what klippy_watch sees meanwhile
        self.s.on_notify('notify_klippy_disconnected', [])
        self.assertEqual(line(), '"Klipper is restarting …"')
        gate.set()
        settle()
        self.assertEqual(line(), '"Klipper is restarting …"')               # the cut-off answer is no error
        self.s.on_notify('notify_klippy_ready', [])
        self.assertEqual(line(), '"Saved."')
        self.assertIsNone(self.s.save_wait)
        drain(self.panel)
        time.sleep(ownpanel.PROG_CLOSE + 0.1)
        settle()
        self.assertIn('page calib', drain(self.panel))                     # back by itself

    def test_save_config_without_restart_finishes_too(self):
        async def answer():
            return None                                                    # nothing to save: no restart comes
        line = self.mesh_to_save(answer)
        self.assertEqual(line(), '"Saved."')
        self.assertIsNone(self.s.save_wait)

    def test_save_config_error_stays(self):
        async def answer():
            raise RuntimeError('Unable to save')
        line = self.mesh_to_save(answer)
        self.assertEqual(line(), '"Not saved: Unable to save"')
        self.assertEqual(self.panel.desired.get(('progress', 'b_hide', 'txt')), '"Close"')

    def test_refused_while_printing_but_babystep_works(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        self.s.handle('calib:screws')
        self.assertIn('t_title.txt="Printing"', drain(self.panel))
        self.s.handle('calib:apos cut')
        self.s.handle('calib:zoff 1')
        settle()
        self.assertEqual(self.scripts(), ['SET_GCODE_OFFSET Z_ADJUST=-0.010 MOVE=1'])


class ZOffsetTest(Base):
    """the Z offset test print: entry from the (i) popup, the trigger lines of UNBOUND_Z_OFFSET_TEST"""
    page = 'calib'

    def fake_gcode(self, responses=None, fail=()):
        """printer.gcode.script answers with arcoscreen-zoffset lines per script (as Klipper's G-code responses)
        or raises for scripts in fail"""
        s = self.s
        responses = responses or {}

        async def call(method, params=None, timeout=10):
            s.mr.calls.append((method, params))
            if method == 'printer.gcode.script':
                if any(f in params['script'] for f in fail):
                    raise RuntimeError('No filament loaded')
                for line in responses.get(params['script'], ()):
                    s.on_notify('notify_gcode_response', [line])
            return {}
        s.mr.call = call

    def line(self, text):
        self.s.on_notify('notify_gcode_response', ['arcoscreen-zoffset ' + text])

    def tap(self, i):
        x, y, w, h = self.s.confirm_choice_boxes()[i]
        self.s.on_frame(Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()

    def labels(self):
        return [big for big, _ in self.s.confirm_choices[0]]

    def start(self):
        self.s.handle('calib:zinfo')
        self.s.handle('confirm:yes')                               # "Test print"
        settle()

    def flow_yes(self):
        """the flow question that comes before the run: Start"""
        self.assertEqual(self.s.zt_open, 'flow')
        self.s.handle('confirm:yes')
        settle()

    def test_info_popup_leads_to_the_start_question(self):
        self.s.handle('calib:zinfo')
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Z offset with a load cell"', cmds)
        self.assertIn('b_yes.txt="Test print"', cmds)
        self.assertIn('b_no.txt="Close"', cmds)
        self.assertIn('The test print finds the right value.',
                      self.panel.desired[('confirm', 't_body', 'txt')].replace('\\r', ' '))
        self.s.handle('confirm:yes')
        settle()
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Z offset test"', cmds)
        self.assertIn('15', self.panel.desired[('confirm', 't_body', 'txt')])
        self.assertEqual(self.scripts(), [])                       # nothing starts before the second yes

    def ams_state(self, **kw):
        self.s.ams_obj = 'arco_ams'
        a = {'connected': True, 'responsive': True, 'loaded': 2, 'filament_present': True}
        a.update(kw)
        self.s.state['arco_ams'] = a

    def test_ams_without_a_loaded_slot_says_load_first(self):
        """AMS connected, nothing (or no known slot) loaded: the load hint instead of the start question, no G-code;
        its button opens the AMS page, Close goes back to Calibrate"""
        for kw in ({'filament_present': False, 'loaded': 0}, {'filament_present': True, 'loaded': 0},
                   {'filament_present': False, 'loaded': 2}, {'filament_present': None, 'loaded': None}):
            self.ams_state(**kw)
            self.panel.page_detected(own_hmi.PAGES['calib'])
            drain(self.panel)
            self.start()
            cmds = drain(self.panel)
            self.assertIn('t_title.txt="Z offset test"', cmds, kw)
            self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')], '"Please load a filament slot first."',
                             kw)
            self.assertIn('b_yes.txt="Open AMS"', cmds, kw)
            self.assertIn('b_no.txt="Close"', cmds, kw)
            self.s.handle('confirm:no')
            settle()
            self.assertEqual(self.panel.current_page, 'calib', kw)
        self.start()
        self.s.handle('confirm:yes')                               # "Open AMS"
        settle()
        self.assertEqual(self.panel.current_page, 'ams')
        self.assertIsNone(self.s.calib_job)
        self.assertEqual(self.scripts(), [])

    def known_slot(self, slot=2, names='PETG', temp=250):
        """an AMS with slot <slot> loaded whose material the display remembers (a load on its AMS page)"""
        self.ams_state(loaded=slot)
        self.s.settings.set('ams_mat', {str(slot): [names, temp]})

    def saved_variables(self, variables):
        """Klipper's save_variables as printer.objects.query returns them (on top of fake_gcode / the plain mock)"""
        inner = self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and 'save_variables' in params['objects']:
                self.s.mr.calls.append((method, params))
                return {'status': {'save_variables': {'variables': variables}}}
            return await inner(method, params, timeout)
        self.s.mr.call = call

    def test_ams_with_a_known_slot_starts_at_its_temperatures(self):
        """the slot's material is known (the display's memory): Start runs at once, nozzle = load temperature - 10"""
        self.known_slot()
        self.start()
        self.assertIn('t_title.txt="Z offset test"', drain(self.panel))
        self.assertIn('15', self.panel.desired[('confirm', 't_body', 'txt')])
        self.assertEqual(self.panel.desired[('confirm', 'b_yes', 'txt')], '"Start"')
        self.assertEqual(self.scripts(), [])
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts(), [])                       # the flow is asked first
        self.assertIn('95 %', self.panel.desired[('confirm', 't_body', 'txt')])
        self.assertEqual(self.panel.desired[('confirm', 'b_no', 'txt')], '"Change"')
        self.flow_yes()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=0.95'])

    def test_klipper_saved_slot_temperature_comes_first(self):
        """arco_ams_temp<n> (every load writes it, Mainsail too) is newer than the display's memory"""
        self.known_slot(slot=3, names='PETG', temp=250)
        self.saved_variables({'arco_ams_temp3': 230, 'arco_ams_loaded': 3})
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.flow_yes()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_TEST TEMP=220 BED=60 FLOW=0.95'])
        for t, heat in ((230, (220, 60)), (250, (240, 80)), (270, (260, 100)), (239, (229, 60)), (240, (230, 80))):
            self.assertEqual(ownpages.zt_heat(t), heat, t)

    def test_unknown_slot_asks_on_the_temperature_page_and_remembers(self):
        """slot loaded, material not known anywhere (test printer slot 4, 2026-11-23): the load page's question, titled with
        the slot; the answer is saved for the slot (display and Klipper) and the test prints at it"""
        self.s.panel_fw = '0.6.6'
        self.ams_state(loaded=4)
        self.saved_variables({'arco_ams_loaded': 4})
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts(), [])
        cmds = drain(self.panel)
        self.assertIn('page filtemp', cmds)
        self.assertEqual(self.panel.desired[('filtemp', 't_title', 'txt')], '"Material in slot 4?"')
        self.assertEqual(self.panel.desired[('filtemp', 'b_t1', 'txt')], '"230 °C · PLA"')
        self.assertEqual(self.s.zt_open, 'mat')
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.s.handle('filtemp:pick 1')
        settle()
        self.flow_yes()
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp4 VALUE=230',
                                          'UNBOUND_Z_OFFSET_TEST TEMP=220 BED=60 FLOW=0.95'])
        self.assertEqual(self.s.settings.get('ams_mat'), {'4': ['PLA', 230]})
        self.assertIsNone(self.s.zt_open)

    def test_without_ams_always_asks(self):
        """no AMS: what is in the head is not known, even with an old answer in the display's memory"""
        self.s.settings.set('ams_mat', {'0': ['PETG', 250]})
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.labels(), ['230 °C', '250 °C', '270 °C'])       # display before 0.6.6: confirm page
        self.assertIn('t_title.txt="Which material?"', drain(self.panel))
        self.tap(2)
        self.flow_yes()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_TEST TEMP=260 BED=100 FLOW=0.95'])   # nothing saved: no slot
        self.assertEqual(self.s.settings.get('ams_mat'), {'0': ['PETG', 250]})

    def test_cancel_on_the_temperature_page_closes(self):
        self.s.panel_fw = '0.6.6'
        self.line('material PLA:220:60 PETG:240:80 ABS:260:100')        # asked from Mainsail
        self.assertEqual(self.panel.current_page, 'filtemp')
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.s.handle('filtemp:cancel')
        settle()
        self.assertEqual(self.scripts(), ['_UNBOUND_Z_OFFSET_CLOSE'])
        self.assertEqual(self.panel.current_page, 'calib')
        self.assertIsNone(self.s.zt_open)
        self.s.panel_fw = '0.6.6'
        self.line('material PLA:220:60')
        self.panel.page_detected(own_hmi.PAGES['filtemp'])
        self.line('start 220 60')                                       # answered in Mainsail: the page goes
        self.assertEqual(self.panel.current_page, 'calib')

    def test_without_ams_an_empty_sensor_says_load_first(self):
        """no AMS connected (driver there, AMS off): the toolhead sensor's "empty" is known -> the hint; unknown
        (None, or no driver at all) -> the start question, the macro decides"""
        self.ams_state(connected=False, responsive=False, loaded=None, filament_present=False)
        self.start()
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')], '"Please load filament first."')
        self.assertEqual(self.panel.desired[('confirm', 'b_yes', 'vis')], '0')        # a notice: Close only
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.panel.current_page, 'calib')
        self.assertEqual(self.scripts(), [])
        for kw in ({'filament_present': None}, {'filament_present': True}):
            self.ams_state(connected=False, responsive=False, loaded=None, **kw)
            self.start()
            self.assertEqual(self.panel.desired[('confirm', 'b_yes', 'txt')], '"Start"', kw)
            self.s.handle('confirm:no')
            settle()
        self.s.ams_obj = None
        self.s.state['arco_ams'] = {'filament_present': False}     # stale state from before a restart: ignored
        self.start()
        self.assertEqual(self.panel.desired[('confirm', 'b_yes', 'txt')], '"Start"')

    def test_close_on_the_info_popup_starts_nothing(self):
        self.s.handle('calib:zinfo')
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.panel.current_page, 'calib')

    def test_start_with_the_ams_runs_and_asks_for_the_field(self):
        self.fake_gcode({'UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=0.95': ['// arcoscreen-zoffset start 240 80',
                                                                   '// arcoscreen-zoffset pick 7 0 0.02 0']})
        self.known_slot()
        self.start()
        self.s.handle('confirm:yes')                               # "Start"
        settle()
        self.flow_yes()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=0.95'])
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Pick the smoothest field"', cmds)
        body = self.panel.desired[('confirm', 't_body', 'txt')].replace('\\r', ' ')     # wrapped by the host
        self.assertIn('Pick the smoothest field: no gaps between the lines and no ridges.', body)
        self.assertIn('Field 1 is on the left', body)
        self.assertIsNone(self.s.calib_job)
        self.s.handle('confirm:yes')                               # "Choose field"
        settle()
        self.assertEqual(self.labels(), ['1', '2', '3', '4', '5', '6', '7'])
        self.fake_gcode({'UNBOUND_Z_OFFSET_PICK FIELD=5': ['// arcoscreen-zoffset chosen 5 -0.020']})
        self.tap(4)
        self.assertEqual(self.scripts()[-1], 'UNBOUND_Z_OFFSET_PICK FIELD=5')
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')],
                         '"Field 5: Z offset -0.020 mm. Save and restart?"')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts()[-1], '_UNBOUND_Z_OFFSET_SAVE')
        self.assertIsNone(self.s.zt_open)

    def test_progress_shows_the_temperatures(self):
        self.s.panel_fw = '0.6.6'                                  # the progress page of its own
        gate, plain = asyncio.Event(), self.s.mr.call

        async def held(method, params=None, timeout=10):
            if method == 'printer.gcode.script' and params['script'].startswith('UNBOUND_Z_OFFSET_TEST'):
                self.assertEqual(timeout, ownpages.ZT_TIMEOUT)
                self.s.mr.calls.append((method, params))
                await gate.wait()
                return {}
            return await plain(method, params, timeout)
        self.s.mr.call = held
        self.known_slot()
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.flow_yes()
        self.assertEqual(self.panel.current_page, 'progress')
        self.assertEqual(self.s.calib_job, 'ztest')
        self.line('start 240 80')
        self.assertIn('nozzle 240 °C · bed 80 °C', self.panel.desired[('progress', 't_st', 'txt')])
        # the phases: text and bar follow the macro, the heating ones the temperature
        st = lambda: self.panel.desired[('progress', 't_st', 'txt')].replace('\\r', ' ')     # noqa: E731
        bar = lambda: int(self.panel.desired[('progress', 'j0', 'val')])                   # noqa: E731
        self.s.state['heater_bed'] = {'temperature': 24.0, 'target': 80.0}
        self.line('phase warm')
        self.assertIn('Heating the bed · 24 / 80 °C', st())
        first = bar()
        self.s.on_notify('notify_status_update', [{'heater_bed': {'temperature': 52.0}}, 0])
        self.assertIn('Heating the bed · 52 / 80 °C', st())
        self.assertGreater(bar(), first)
        self.line('phase mesh')
        self.assertIn('Measuring the bed … nozzle 240 °C · bed 80 °C', st())
        self.s.state['extruder'] = {'temperature': 140.0, 'target': 240.0}
        self.line('phase heat')
        self.assertIn('Heating the nozzle · 140 / 240 °C', st())
        marks = []
        for n in range(1, 8):
            self.line('phase field %d 7' % n)
            marks.append(bar())
        self.assertIn('Printing field 7 of 7', st())
        self.assertEqual(marks, sorted(marks))
        self.assertGreater(marks[-1], marks[0])
        for bad in ('phase field 8 7', 'phase field 2 6', 'phase field x 7', 'phase nonsense'):
            self.line(bad)
            self.assertIn('Printing field 7 of 7', st(), bad)
        self.line('phase finish')
        self.assertIn('the choice comes next', st())
        gate.set()
        settle()
        self.assertIsNone(self.s.calib_job)

    def test_material_choice_from_the_line(self):
        """asked from Mainsail (the macro's line): the display shows the load page's buttons, not the macro's list;
        with an AMS slot loaded the answer is saved for it"""
        self.ams_state(loaded=1)
        self.fake_gcode({'UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=0.95': ['arcoscreen-zoffset start 240 80']})
        self.line('material PLA:220:60 PETG:240:80 ABS:260:100')
        self.assertEqual(self.s.confirm_choices[0], [('230 °C', 'PLA'), ('250 °C', 'PETG'),
                                                     ('270 °C', 'ABS · ASA · PA')])
        self.assertIn('t_title.txt="Material in slot 1?"', drain(self.panel))
        self.tap(1)
        self.flow_yes()
        self.assertEqual(self.scripts(), ['SAVE_VARIABLE VARIABLE=arco_ams_temp1 VALUE=250',
                                          'UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=0.95'])
        self.assertEqual(self.s.settings.get('ams_mat'), {'1': ['PETG', 250]})

    def test_material_cancel_closes(self):
        self.line('material PLA:220:60 PETG:240:80')
        self.assertEqual(len(self.s.confirm_choices[0]), 3)                # always the three load buttons
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.scripts(), ['_UNBOUND_Z_OFFSET_CLOSE'])
        self.assertEqual(self.panel.current_page, 'calib')

    def test_field_page_of_display_069(self):
        """display 0.6.9: description and field buttons on one page (zpick), the row in the middle places, field 1
        left; a tap picks, Later closes, a pick in Mainsail brings the save question, `end` closes the page"""
        self.s.panel_fw = '0.6.9'
        self.line('pick 7 0 0.02 0')
        cmds = drain(self.panel)
        self.assertIn('zpick.va_n.val=2', cmds)
        self.assertLess(cmds.index('zpick.va_n.val=2'), cmds.index('page zpick'))     # before its preinit runs
        self.assertEqual(self.panel.current_page, 'zpick')
        self.assertEqual(self.s.zt_open, 'pick')
        d = self.panel.desired
        self.assertEqual(d[('zpick', 't_title', 'txt')], '"Pick the smoothest field"')
        self.assertIn('no gaps between the lines', d[('zpick', 't_body', 'txt')].replace('\\r', ' '))
        self.assertEqual([d[('zpick', 'b_s%d' % k, 'vis')] for k in range(1, 10)],
                         ['0', '1', '1', '1', '1', '1', '1', '1', '0'])
        self.assertEqual(d[('zpick', 'b_s2', 'txt')], '"1"')
        self.assertEqual(d[('zpick', 'b_s8', 'txt')], '"7"')
        self.fake_gcode({'UNBOUND_Z_OFFSET_PICK FIELD=4': ['// arcoscreen-zoffset chosen 4 -0.140']})
        self.s.handle('zpick:pick 5')                          # place 5 = field 4
        settle()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_PICK FIELD=4'])
        self.assertEqual(self.s.zt_open, 'chosen')
        self.assertIn('Field 4', self.panel.desired[('confirm', 't_body', 'txt')])
        self.s.handle('zpick:pick 1')                          # an unused place: nothing
        settle()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_PICK FIELD=4'])
        # three fields: the middle three places; Later closes like the confirm page did
        self.panel.page_detected(own_hmi.PAGES['calib'])
        self.line('pick 3 0 0.02 0')
        self.assertIn('zpick.va_n.val=0', drain(self.panel))
        self.assertEqual([self.panel.desired[('zpick', 'b_s%d' % k, 'vis')] for k in range(1, 10)],
                         ['0', '0', '0', '1', '1', '1', '0', '0', '0'])
        self.s.handle('zpick:later')
        settle()
        self.assertEqual(self.scripts()[-1], '_UNBOUND_Z_OFFSET_CLOSE')
        self.assertEqual(self.panel.current_page, 'calib')
        self.line('pick 9 0 0.02 0')                           # closed in Mainsail
        self.line('end')
        self.assertEqual(self.panel.current_page, 'calib')

    def test_pick_later_and_choice_cancel_close(self):
        self.line('pick 5 0 0.02 0')
        self.s.handle('confirm:no')                                # "Later" on the description
        settle()
        self.assertEqual(self.scripts(), ['_UNBOUND_Z_OFFSET_CLOSE'])
        self.line('pick 9 0 0.02 0')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.labels()), 9)
        self.s.handle('confirm:no')                                # "Later" on the field buttons
        settle()
        self.assertEqual(self.scripts(), ['_UNBOUND_Z_OFFSET_CLOSE'] * 2)

    def test_same_field_says_nothing_to_save(self):
        """2026-11-23: field 4 = the running value closed without a word"""
        self.line('pick 7 -0.14 0.02 0')
        self.line('same 4 -0.140')
        self.line('end')
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertIn('Field 4 is your current value (-0.140 mm)', self.panel.desired[('confirm', 't_body', 'txt')])
        self.assertIsNone(self.s.zt_open)

    def test_chosen_no_closes(self):
        self.line('chosen 3 0.04')
        self.assertIn('Field 3: Z offset +0.040 mm', self.panel.desired[('confirm', 't_body', 'txt')])
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.scripts(), ['_UNBOUND_Z_OFFSET_CLOSE'])

    def test_started_elsewhere_follows_and_closes(self):
        """a run from Mainsail: the questions show on the display, and go when Mainsail answers them"""
        self.panel.page_detected(own_hmi.PAGES['files'])
        self.line('material PLA:215:60')
        self.assertEqual(self.panel.current_page, 'confirm')
        self.line('start 215 60')                                  # chosen in Mainsail
        self.assertEqual(self.panel.current_page, 'files')
        self.assertIsNone(self.s.confirm_choices)
        self.line('pick 7 0 0.02 0')
        self.assertEqual(self.panel.current_page, 'confirm')
        self.line('chosen 2 0.04')                                 # picked in Mainsail: the save question
        self.assertIn('Field 2', self.panel.desired[('confirm', 't_body', 'txt')])
        self.line('end')                                           # closed in Mainsail
        self.assertEqual(self.panel.current_page, 'files')
        self.assertIsNone(self.s.pending)
        self.line('pick 3 0 0.02 0')
        self.s.on_notify('notify_klippy_disconnected', [])         # a restart closes it too
        self.assertEqual(self.panel.current_page, 'files')
        self.assertEqual(self.scripts(), [])

    def test_end_leaves_other_dialogs_alone(self):
        self.s.confirm('Other', 'question')
        self.line('end')
        self.assertEqual(self.panel.current_page, 'confirm')

    def test_not_over_a_print(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.line('pick 7 0 0.02 0')
        self.line('material PLA:215:60')
        self.assertEqual(self.panel.current_page, 'printing')

    def test_failure_shows_the_error(self):
        self.fake_gcode(fail=['UNBOUND_Z_OFFSET_TEST'])
        self.known_slot()
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.flow_yes()
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Error: Z offset test"', cmds)
        self.assertIn('t_body.txt="No filament loaded"', cmds)
        self.assertIsNone(self.s.calib_job)
        self.assertFalse(self.s.zt_run)

    def flow_dialog(self):
        self.known_slot()
        self.start()
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.s.zt_open, 'flow')

    def type_flow(self, text):
        """Change, then the keyboard's OK: it wrote `text` into Calibrate's field and went back to that page"""
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.panel.current_page, 'kbd')
        self.panel.page_detected(own_hmi.PAGES['calib'])
        self.s.handle('calib:open')
        self.s._getters.pop(0).callback(text)
        settle()

    def test_flow_change_opens_the_keyboard_on_its_digits(self):
        self.flow_dialog()
        drain(self.panel)
        self.s.handle('confirm:no')
        settle()
        cmds = drain(self.panel)
        for c in ('kbd.va_pg.val=%d' % own_hmi.PAGES['calib'], 'kbd.va_cmp.val=calib.b_zv.id', 'kbd.va_layer.val=2',
                  'kbd.t_in.txt="95"', 'page kbd'):
            self.assertIn(c, cmds)
        self.assertEqual(self.s.num_pending[:2], ('calib', 'flow'))
        self.assertEqual(self.scripts(), [])

    def test_a_typed_flow_is_kept_and_printed_with(self):
        self.flow_dialog()
        self.type_flow('104')                                      # above 1 is a real case
        self.assertEqual(self.s.settings.get('zt_flow'), 104)
        self.assertEqual(self.s.zt_open, 'flow')                   # asked again, with the new value
        self.assertIn('104 %', self.panel.desired[('confirm', 't_body', 'txt')])
        self.flow_yes()
        self.assertEqual(self.scripts(), ['UNBOUND_Z_OFFSET_TEST TEMP=240 BED=80 FLOW=1.04'])

    def test_a_ratio_is_taken_as_one(self):
        self.flow_dialog()
        self.type_flow('0,9')                                      # a comma, as most of Europe writes it
        self.assertEqual(self.s.settings.get('zt_flow'), 90)
        for typed, pct in (('0.95', 95), ('1.04', 104), ('.9', 90), ('0.895', 90)):     # and a point
            self.type_flow(typed)
            self.assertEqual(self.s.settings.get('zt_flow'), pct, typed)
        self.assertEqual(self.s.settings.get('zt_flow'), 90)

    def test_a_flow_outside_the_limits_is_refused_and_asked_again(self):
        self.flow_dialog()
        self.type_flow('140')
        self.assertIsNone(self.s.settings.get('zt_flow'))
        body = self.panel.desired[('confirm', 't_body', 'txt')]
        self.assertIn('between 80 and 120', body)
        self.assertIn('95 %', body)
        self.assertEqual(self.scripts(), [])

    def test_a_closed_keyboard_changes_nothing(self):
        self.flow_dialog()
        shown = self.panel.desired.get(('calib', 'b_zv', 'txt'), '').strip('"')
        self.type_flow(shown)                                      # the field still holds the Z offset
        self.assertIsNone(self.s.settings.get('zt_flow'))
        self.assertEqual(self.s.zt_open, 'flow')
        self.assertIn('95 %', self.panel.desired[('confirm', 't_body', 'txt')])

    def test_a_half_field_picked_elsewhere_still_asks_to_save(self):
        self.line('pick 7 0.000 0.02 0.0')
        self.s.handle('confirm:yes')                               # the field buttons are up
        settle()
        self.line('chosen 4.5 -0.010')                             # FIELD=4.5 picked in Mainsail
        self.assertEqual(self.panel.desired[('confirm', 't_body', 'txt')],
                         '"Field 4.5: Z offset -0.010 mm. Save and restart?"')
        self.assertEqual(self.s.zt_open, 'chosen')

    def test_malformed_lines_are_ignored(self):
        for text in ('', 'material', 'material PLA', 'material PLA:215', 'material P"LA:215:60',
                     'material A:1:1 B:200:60', 'material ' + ' '.join('M%d:200:60' % i for i in range(5)),
                     'pick', 'pick 7', 'pick 4 0 0.02 0', 'pick 7 x 0.02 0', 'pick nan 0 0 0', 'pick 7.5 0 0.02 0',
                     'chosen', 'chosen x 0.02', 'chosen 0 0.02', 'chosen 2.25 0.02', 'chosen 9.5 0.02', 'chosen 2 inf',
                     'start x',
                     'whatever 1 2 3'):
            self.line(text)
            self.assertNotEqual(self.panel.current_page, 'confirm', text)
        self.s.on_notify('notify_gcode_response', ['arcoscreen-zoffset'])     # no space, no command
        self.assertEqual(self.scripts(), [])

    def test_texts_six_languages_and_fit(self):
        from arcoscreen import textfit
        keys = [k for k in ownpages.MSG if k.startswith('zt_')]
        self.assertGreaterEqual(len(keys), 12)
        for key in keys:
            self.assertEqual(len(ownpages.MSG[key]), 6, key)
        fit = self.panel.fitter
        w, h = own_hmi.SIZES['confirm']['t_body']
        for i in range(6):
            for key in ('zt_start_b', 'zt_pick_b', 'zt_load_ams', 'zt_load_fil', 'zt_flow_b', 'zt_flow_bad'):
                text = ownpages.MSG[key][i]
                text = text % ((120,) * text.replace('%%', '').count('%d')) if '%d' in text else text
                lines = textfit.wrap(text, w - 2, 4).split('\r')
                self.assertLessEqual(len(lines), 6, (key, i, lines))
            for key in ('zt_go', 'zt_to_ams'):                     # the yes button's label
                text = ownpages.MSG[key][i]
                font, _ = fit.font_for('confirm', 'b_yes', text)
                self.assertLessEqual(textfit.width(font, text), own_hmi.SIZES['confirm']['b_yes'][0] - 2, (key, i))
            info = ownpages.MSG['c_zinfo_b'][i] + '\r' + ownpages.MSG['zt_hint'][i]
            self.assertLessEqual(len(textfit.wrap(info, w - 2, 4).split('\r')), 6, (i, info))
            # no typical range (none is measured), and the direction of the z_offset convention
            self.assertNotIn('0.05', info.replace(',', '.'), i)
            self.assertIn('0.02', ownpages.MSG['c_zinfo_b'][i].replace(',', '.'), i)
            for key in ('c_zsave_b', 'c_zsave_b0'):
                text = ownpages.MSG[key][i] % -0.165
                self.assertLessEqual(len(textfit.wrap(text, w - 2, 4).split('\r')), 6, (key, i))
            zw, _ = own_hmi.SIZES['calib']['t_zoff']
            for line in ownpages.MSG['c_zhint'][i].split('\r'):
                font, _ = fit.font_for('calib', 't_zoff', line)
                self.assertLessEqual(textfit.width(font, line), zw - 2, (i, line))
        for text in ('-0.165', '+0.060', '–'):                    # the value field (three decimals)
            font, _ = fit.font_for('calib', 'b_zv', text)
            self.assertLessEqual(textfit.width(font, text), own_hmi.SIZES['calib']['b_zv'][0] - 2, text)
            for key in ('zt_t', 'zt_pick_t', 'zt_field_t'):
                text = ownpages.MSG[key][i]
                font, _ = fit.font_for('confirm', 't_title', text)
                self.assertLessEqual(textfit.width(font, text), own_hmi.SIZES['confirm']['t_title'][0] - 2,
                                     (key, i))
        self.assertTrue(textfit.holds(ownpanel.FONT_BIG, '0123456789'))         # the field buttons


class AmsPositions(Base):
    page = 'calib'

    def setUp(self):
        super().setUp()
        self.s.ams_obj = 'arco_ams'

    def test_no_ams(self):
        self.s.ams_obj = None
        self.s.handle('calib:open')
        self.assertIn('t_apos.txt="No AMS connected"', drain(self.panel))
        self.s.handle('calib:apos cut')
        settle()
        self.assertEqual(self.scripts(), [])

    def test_goto_homes_first_after_asking(self):
        self.s.handle('calib:open')
        self.assertIn('t_apos.txt="Pick a target, then fine-tune"', drain(self.panel))
        self.s.handle('calib:apos purge')
        self.assertIn('t_title.txt="Home first?"', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts(), ['G28\nARCO_AMS_GOTO WHAT=purge'])
        self.assertEqual(self.s.apos, 'purge')

    def test_jog_step_and_save_cutter(self):
        self.s.state['toolhead'].update(homed_axes='xyz', position=[312.0, 260.0, 2.0, 0])
        self.s.handle('calib:ajog x 1')                        # no target yet: refused
        self.assertIn('t_title.txt="No target picked"', drain(self.panel))
        self.s.handle('confirm:no')
        self.panel.page_detected(own_hmi.PAGES['calib'])
        drain(self.panel)
        self.s.handle('calib:apos cut')
        settle()
        cmds = drain(self.panel)
        self.assertIn('t_apos.txt="Cutter: X 312.0"', cmds)
        self.assertIn('b_acut.pco=%d' % self.s.colour('accent_hi'), cmds)
        self.assertIn('b_acut.txt="Cutter"', cmds)                  # the buttons get their label from the host
        self.assertIn('b_apurge.txt="Chute"', cmds)
        self.assertIn('b_ast.txt="1 mm"', cmds)                     # no step choice: the field shows the fixed 1 mm
        self.assertIn('vis b_ast,1', cmds)
        self.s.handle('calib:open')                            # ... and takes no touch
        self.assertIn('tsw b_ast,0', drain(self.panel))
        self.s.handle('calib:ajog x 1')                        # 1 mm
        self.s.handle('calib:astep')                           # an old binding: changes nothing
        self.s.handle('calib:ajog x -1')
        self.s.handle('calib:ajog y -1')                       # only X is fine-tuned: ignored
        settle()
        self.assertEqual(self.scripts(), ['ARCO_AMS_GOTO WHAT=cut', 'G91\nG1 X1 F1200\nG90',
                                          'G91\nG1 X-1 F1200\nG90'])
        self.s.state['toolhead']['position'] = [318.6, 259.9, 2.0, 0]
        self.s.handle('calib:asave')
        self.assertIn('t_title.txt="Save the position: Cutter?"', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        # 2026-12-26: then 20 mm left, off the lever, and no target any more (a second save would store that place)
        self.assertEqual(self.scripts()[-2:], ['ARCO_AMS_SET_CUT X=318.60', 'G91\nG1 X-20 F3000\nG90'])
        self.assertIn('t_title.txt="Saved: Cutter"', drain(self.panel))
        self.assertIsNone(self.s.apos)

    def test_save_chute_leaves_the_back_row(self):
        self.s.state['toolhead'].update(homed_axes='xyz', position=[121.0, 322.0, 2.0, 0])
        self.s.apos = 'purge'
        self.s.handle('calib:asave')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.scripts()[-2:], ['ARCO_AMS_SET_PURGE X=121.00', 'ARCO_AMS_GOTO WHAT=wait'])
        self.assertIn('t_title.txt="Saved: Chute"', drain(self.panel))
        self.s.handle('confirm:no')
        n = len(self.scripts())
        self.s.handle('calib:ajog x -1')
        self.s.handle('calib:asave')
        settle()
        self.assertEqual(len(self.scripts()), n)               # pick a target again first

    def test_save_error_shows_klipper_message(self):
        self.s.state['toolhead'].update(homed_axes='xyz', position=[120.0, 200.0, 2.0, 0])
        self.s.apos = 'purge'
        s = self.s

        async def call(method, params=None, timeout=10):
            s.mr.calls.append((method, params))
            if method == 'printer.gcode.script' and 'SET_PURGE' in params['script']:
                raise RuntimeError('arco_ams: chute Y 200.00 is not at the back (>= 280)')
            return {}
        s.mr.call = call
        self.s.handle('calib:asave')
        self.s.handle('confirm:yes')
        settle()
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Error: Chute"', cmds)
        self.assertIn('t_body.txt="Chute Y 200.00 is not at the back (>= 280)"', cmds)
        self.assertEqual(self.scripts(), ['ARCO_AMS_SET_PURGE X=120.00'])      # not saved: the head stays
        self.assertEqual(self.s.apos, 'purge')

    def test_busy_ams(self):
        self.s.ams_job = 'Loading slot 2'
        self.s.handle('calib:apos cut')
        self.assertIn('t_title.txt="AMS busy"', drain(self.panel))


class Filament(Base):
    page = 'filament'

    def test_sensor_and_jobs(self):
        self.s.handle('fil:open')
        self.assertIn('t_fsens.txt="No filament sensor found"', drain(self.panel))
        self.s.state['filament_switch_sensor runout'] = {'filament_detected': True}
        self.s.handle('fil:extrude')                               # cold: refused
        settle()
        self.assertEqual(self.scripts(), [])
        self.s.handle('fil:load')                                  # asks for the temperature: three buttons
        settle()
        self.assertIn('t_title.txt="Which material?"', drain(self.panel))
        x, y, w, h = self.s.confirm_choice_boxes()[1]              # 250 °C
        self.s.on_frame(Frame('xy', b'', x=x + w // 2, y=y + h // 2, pressed=False))
        settle()
        self.assertEqual(self.scripts()[-1], 'M109 S250\nM83\nG1 E60 F300\nG1 E15 F150')
        self.assertIn('t_body.txt="Done."', drain(self.panel))     # the progress page of the load
        self.s.handle('fil:unload')                                # remembered: no question
        settle()
        self.assertEqual(self.scripts()[-1], 'M109 S250\nM83\nG1 E5 F300\nG1 E-80 F1800')
        self.s.state['extruder'] = {'temperature': 215.0, 'target': 220.0}
        self.panel.page_detected(own_hmi.PAGES['filament'])
        self.s.handle('fil:retract')
        settle()
        self.assertEqual(self.scripts()[-1], 'M83\nG1 E-10 F1800')
        self.s.handle('fil:open')
        self.assertIn('t_fsens.txt="Filament sensor: filament in"', drain(self.panel))


class NoAms(Base):
    def test_home_note_and_filament_page(self):
        self.s.ams_obj = None
        self.s.objects = ['extruder']             # the object list read: no arco_ams is known, not just not yet
        self.panel.page_detected(own_hmi.PAGES['settings'])
        self.panel.page_detected(own_hmi.PAGES['home'])
        cmds = drain(self.panel)
        self.assertIn('vis t_noams,1', cmds)
        self.assertIn('t_noams.txt="No AMS – single-colour printing"', cmds)
        self.s.handle('home:ams')
        self.assertIn('page filament', drain(self.panel))
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'responsive': True}
        self.panel.page_detected(own_hmi.PAGES['settings'])
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertIn('vis t_noams,0', drain(self.panel))
        self.s.handle('home:ams')
        self.assertNotIn('page filament', drain(self.panel))

    def test_ams_switched_off_opens_the_filament_page(self):
        """2026-11-21: arco_ams configured but the AMS off or unplugged -- the tile led to an AMS page that
        only said "not connected", and extrude / retract were out of reach"""
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': False}
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)
        self.s.handle('home:ams')
        cmds = drain(self.panel)
        self.assertIn('filament.va_from.val=0', cmds)              # back from there goes home
        self.assertIn('page filament', cmds)
        self.assertLess(cmds.index('filament.va_from.val=0'), cmds.index('page filament'))

    def test_load_and_unload_belong_to_the_ams_page(self):
        """2026-11-21: with a connected AMS the plain page's load / unload would only move the extruder"""
        self.s.panel_fw = '0.6.8'
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'responsive': True}
        self.s.state['extruder'] = {'temperature': 215.0, 'target': 220.0}
        self.panel.page_detected(own_hmi.PAGES['filament'])
        for action in ('load', 'unload'):
            self.panel.page_detected(own_hmi.PAGES['filament'])
            drain(self.panel)
            self.s.handle('fil:' + action)
            settle()
            cmds = drain(self.panel)
            self.assertIn('t_title.txt="Load with the AMS"', cmds)
            # 2026-11-22: the hint says these two are for single colour without an AMS
            self.assertTrue(any('only for single-colour printing' in c for c in cmds), cmds)
            self.assertEqual(self.s.confirm_back, 'filament')
        self.assertEqual(self.scripts(), [])
        self.panel.page_detected(own_hmi.PAGES['filament'])
        drain(self.panel)
        self.s.handle('fil:extrude')                               # extrude stays (asks how far)
        settle()
        self.assertIn('page filtemp', drain(self.panel))
        self.s.state['arco_ams'] = {'connected': False}            # AMS off: load works as without one
        self.panel.page_detected(own_hmi.PAGES['filament'])
        drain(self.panel)
        self.s.handle('fil:load')
        settle()
        self.assertIn('t_title.txt="Which material?"', drain(self.panel))

    def test_extrude_how_far_and_with_the_ams(self):
        """2026-11-21: 10 / 50 / 100 mm; with a connected AMS ARCO_AMS_EXTRUDE, so the AMS feeds along"""
        self.s.state['extruder'] = {'temperature': 215.0, 'target': 220.0}
        self.s.panel_fw = '0.6.8'
        self.s.ams_obj = 'arco_ams'
        for state, expected in (({'connected': True, 'responsive': True, 'stage': 'motion'},
                                 'ARCO_AMS_EXTRUDE E=100 F=300'),
                                ({'connected': False, 'stage': 'motion'}, 'M83\nG1 E100 F300')):
            self.s.state['arco_ams'] = state
            self.panel.page_detected(own_hmi.PAGES['filament'])
            self.s.handle('fil:open')
            drain(self.panel)
            self.assertEqual(self.panel.desired.get(('filament', 'b_fext', 'txt')), '"Extrude …"')
            self.s.handle('fil:extrude')
            settle()
            cmds = drain(self.panel)
            # the choice page of the load temperature (0.6.6), not the drawn confirm choices (2026-11-22)
            self.assertIn('page filtemp', cmds)
            self.assertIn('t_title.txt="%s"' % ('Extrude, the AMS feeds along' if state['connected']
                                                 else 'How far to extrude?'), cmds)
            self.assertIn('b_t3.txt="100 mm"', cmds)
            self.panel.page_detected(own_hmi.PAGES['filtemp'])
            self.s.handle('filtemp:pick 3')
            settle()
            self.assertIn('page filament', drain(self.panel))             # back at once, not left standing
            self.assertEqual(self.scripts()[-1], expected)

    def test_extruder_button_on_the_ams_page(self):
        """display 0.6.8: b_fil on the AMS page, label from the host; the panel opens the filament page itself"""
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True}
        self.panel.page_detected(own_hmi.PAGES['ams'])
        self.s.handle('ams:open')
        self.assertIn('b_fil.txt="Extruder"', drain(self.panel))
        self.s.handle('ams:extruder')
        settle()
        self.assertNotIn('page filament', drain(self.panel))       # the panel goes there by itself
        self.assertEqual(self.scripts(), [])


class Privacy(Base):
    page = 'system'

    def test_on_and_off(self):
        self.s.handle('system:privacy')
        self.assertIn('t_title.txt="Switch on the privacy mode?"', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertIn(['sudo', '-n', '/usr/local/sbin/arco-privacy', 'on'], self.runner.cmds)
        self.assertTrue(self.s.settings.get('privacy'))
        self.s.handle('system:privacy')
        self.assertIn('t_title.txt="Switch off the privacy mode?"', drain(self.panel))
        self.s.handle('confirm:yes')
        settle()
        self.assertIn(['sudo', '-n', '/usr/local/sbin/arco-privacy', 'off'], self.runner.cmds)
        self.assertFalse(self.s.settings.get('privacy'))


if __name__ == '__main__':
    unittest.main()
