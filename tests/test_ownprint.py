"""Offline tests for the print pages (arcoscreen/ownprint.py) and the model preview (arcoscreen/thumb.py).
   py tests/test_ownprint.py"""
import asyncio
import base64
import os
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownpanel, ownprint, ownsaver, textfit, thumb   # noqa: E402
from test_ownpanel import drain, make_screen, settle           # noqa: E402


def make_png(w, h, pixel, ctype=6):
    """a small PNG (filter 0 rows, RGBA or RGB) for the decoder"""
    bpp = 4 if ctype == 6 else 3
    raw = b''.join(b'\x00' + b''.join(bytes(pixel(x, y)[:bpp]) for x in range(w)) for y in range(h))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ctype, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def square_png():
    """10x10: navy background, a white 4x4 square in the middle"""
    return make_png(10, 10, lambda x, y: (255, 255, 255, 255) if 3 <= x < 7 and 3 <= y < 7 else (10, 20, 60, 255))


class Thumb(unittest.TestCase):
    def test_decode_rgb_and_rgba(self):
        w, h, rows = thumb.decode_png(square_png())
        self.assertEqual((w, h), (10, 10))
        self.assertEqual(rows[5][5], (255, 255, 255, 255))
        w, h, rows = thumb.decode_png(make_png(3, 2, lambda x, y: (x * 100, y * 100, 7), ctype=2))
        self.assertEqual(rows[1][2], (200, 100, 7, 255))

    def test_rectangles_merge_runs_and_skip_background(self):
        cells = [[0, 5, 5, 0], [0, 5, 5, 0], [0, 7, 0, 0]]
        self.assertEqual(thumb.rectangles(cells, 0), [(1, 0, 2, 2, 5), (1, 2, 1, 1, 7)])

    def test_commands_blend_slicer_background(self):
        bg = thumb.rgb565(0x16, 0x24, 0x4a)
        cmds = thumb.commands(square_png(), 100, 50, 200, cells=10, bg=bg, levels=16)
        self.assertEqual(cmds, ['fill 160,110,80,80,65535'])          # only the white square; navy became the card

    def test_transparent_thumbnail_keeps_a_model_close_to_the_card(self):
        """test printer, 2026-11-19: Orca's transparent thumbnail of a dark grey cube on the Graphite card (32, 36, 40) came out
        empty -- the transparent border looked like a painted background the colour of the card, and everything
        near that colour, the model included, was blended away"""
        # not square, like Orca's 240x224: the padding rows are exactly the card colour, which made it the "background"
        png = make_png(10, 8, lambda x, y: (47, 47, 47, 255) if 3 <= x < 7 and 2 <= y < 6 else (0, 0, 0, 0))
        cmds = thumb.commands(png, 100, 50, 200, cells=10, bg=8485, levels=16)
        grey = thumb.rgb565(51, 51, 51)                  # the cube after grid()'s colour steps
        self.assertEqual(cmds, ['fill 160,110,80,80,%d' % thumb.lift(grey, 8485)])
        self.assertNotEqual(thumb.lift(grey, 8485), grey)  # too close to the dark card: lifted so it shows
        self.assertEqual(thumb.lift(thumb.rgb565(200, 40, 40), 8485), thumb.rgb565(200, 40, 40))   # red stays red

    def test_from_gcode_and_metadata(self):
        tmp = tempfile.mkdtemp()
        b64 = base64.b64encode(square_png()).decode()
        gcode = os.path.join(tmp, 'part.gcode')
        with open(gcode, 'w') as f:
            f.write('; generated\n;\n; thumbnail begin 10x10 %d\n' % len(b64))
            for i in range(0, len(b64), 78):
                f.write('; %s\n' % b64[i:i + 78])
            f.write('; thumbnail end\nG28\n')
        self.assertEqual(thumb.from_gcode(gcode), square_png())
        os.makedirs(os.path.join(tmp, 'sub', '.thumbs'))
        with open(os.path.join(tmp, 'sub', '.thumbs', 'p-10x10.png'), 'wb') as f:
            f.write(b'png!')
        meta = {'thumbnails': [{'width': 10, 'relative_path': '.thumbs/p-10x10.png'}]}
        self.assertEqual(thumb.from_metadata(tmp, 'sub/p.gcode', meta), b'png!')


class Printing(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, self.runner, _ = make_screen(self.tmp)
        self.s.gcodes = self.tmp
        self.s.state['extruder'] = {'temperature': 219.6, 'target': 220.0}
        self.s.state['heater_bed'] = {'temperature': 60.0, 'target': 60.0}
        self.s.state['print_stats'] = {'state': 'standby'}
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)

    def calls(self, name):
        return [p for m, p in self.s.mr.calls if m == name]

    def start(self, progress=0.25):
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'print_duration': 600,
                                      'info': {'current_layer': 12, 'total_layer': 48}},
                      'display_status': {'progress': progress},
                      'gcode_move': {'speed_factor': 1.2, 'extrude_factor': 0.95}})
        settle()

    def layer_line(self, top, meta, info=None):
        self.start()
        self.s.pr_meta = meta
        self.s.state['print_stats']['info'] = info or {'current_layer': None, 'total_layer': None}
        self.s.state['arco_ams'] = {'print_max_z': top}
        self.s.handle('print:open')
        return [c for c in drain(self.panel) if c.startswith('t_i3.txt=') or '.t_i3.txt=' in c][-1].split('=', 1)[1]

    def test_a_file_that_reports_no_layer_gets_it_from_the_print_height(self):
        meta = {'layer_height': 0.2, 'first_layer_height': 0.2, 'layer_count': 75}
        self.assertEqual(self.layer_line(0.2, meta), '"Layer 1 / 75"')
        self.assertEqual(self.layer_line(2.0, meta), '"Layer 10 / 75"')
        self.assertEqual(self.layer_line(99.0, meta), '"Layer 75 / 75"')          # never above the file's count
        self.assertEqual(self.layer_line(1.25, {'layer_height': 0.25, 'first_layer_height': 0.3, 'layer_count': 40}),
                         '"Layer 5 / 40"')

    def test_without_height_or_layer_height_the_dash_stays(self):
        meta = {'layer_height': 0.2, 'first_layer_height': 0.2, 'layer_count': 75}
        self.assertEqual(self.layer_line(0.0, meta), '"Layer – / 75"')            # nothing laid yet
        self.assertEqual(self.layer_line(2.0, {'layer_count': 75}), '"Layer – / 75"')
        self.assertEqual(self.layer_line(None, meta), '"Layer – / 75"')

    def test_a_layer_the_file_reports_wins(self):
        meta = {'layer_height': 0.2, 'first_layer_height': 0.2, 'layer_count': 75}
        self.assertEqual(self.layer_line(2.0, meta, {'current_layer': 3, 'total_layer': 75}), '"Layer 3 / 75"')

    def test_start_opens_page_and_renders(self):
        self.start()
        self.s.handle('print:open')
        cmds = drain(self.panel)
        self.assertIn('page printing', cmds)
        self.assertIn('t_file.txt="boat"', cmds)
        self.assertIn('t_pct.txt="25 %"', cmds)
        self.assertIn('j_prog.val=25', cmds)
        self.assertIn('t_state.txt="Printing"', cmds)
        self.assertIn('t_i1.txt="Time 10 min · left 30 min"', cmds)
        self.assertIn('t_i3.txt="Layer 12 / 48"', cmds)
        self.assertIn('t_i4.txt="Nozzle 220/220° · bed 60/60°"', cmds)
        self.assertIn('t_i5.txt="Speed 120 % · – mm/s · – mm/s²"', cmds)
        self.assertIn('b_pause.txt=" \\r \\rPause"', cmds)

    def test_speed_and_acceleration_once_a_second(self):
        self.start()
        self.s.handle('print:open')
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.pr_moved = (0.0, None)
        self.s.merge({'motion_report': {'live_velocity': 181.7}, 'toolhead': {'max_accel': 10000.0}})
        self.assertIn('t_i5.txt="Speed 120 % · 182 mm/s · 10 000 mm/s²"', drain(self.panel))
        self.s.merge({'motion_report': {'live_velocity': 90.0}, 'toolhead': {'max_accel': 5000.0}})
        self.assertFalse([c for c in drain(self.panel) if 'mm/s' in c])           # within the second: the old figures
        self.s.pr_moved = (self.s.pr_moved[0] - 1.1, self.s.pr_moved[1])
        self.s.merge({'motion_report': {'live_velocity': -0.2}})
        self.assertIn('t_i5.txt="Speed 120 % · 0 mm/s · 5000 mm/s²"', drain(self.panel))

    def test_the_motion_line_fits_in_every_language(self):
        width = own_hmi.SIZES['printing']['t_i5'][0] - 2
        for k in range(6):
            line = ownprint.MSG['pr_speed'][k] % (300, '1000 mm/s · 40 000 mm/s²')
            self.assertLessEqual(textfit.width(4, line), width, line)

    def test_slicer_estimate_wins(self):
        self.s.pr_meta = {'estimated_time': 3600}
        self.s.pr_meta_file = 'boat.gcode'
        self.start(progress=0.5)
        self.assertEqual(self.s.pr_remaining(), 1800)

    def test_home_tile_and_print_button(self):
        self.start(progress=0.42)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertIn('b_print.txt=" \\r \\r \\r \\r \\r42 %"', drain(self.panel))
        self.s.handle('home:print')
        self.assertIn('page printing', drain(self.panel))
        self.s.merge({'print_stats': {'state': 'complete'}})
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertIn('b_print.txt=" \\r \\r \\r \\r \\rPrint"', drain(self.panel))
        self.s.handle('home:print')
        self.assertIn('page files', drain(self.panel))

    def test_own_pause_needs_no_dialog_and_resume(self):
        self.start()
        self.s.handle('print:pause')
        settle()
        self.assertEqual(len(self.calls('printer.print.pause')), 1)
        self.s.merge({'print_stats': {'state': 'paused'}})
        self.assertNotIn('page confirm', drain(self.panel))
        self.s.handle('print:pause')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 1)

    def test_runout_pause_asks_to_resume(self):
        self.start()
        self.s.state['filament_switch_sensor runout'] = {'filament_detected': False}
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'paused'}})
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Print paused"', cmds)
        self.assertTrue(any(c.startswith('t_body.txt="The filament ran out') for c in cmds))
        self.assertIn('b_yes.txt="Resume"', cmds)
        self.assertIn('b_no.txt="Close"', cmds)
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 1)
        self.assertIn('page printing', drain(self.panel))

    def test_ams_runout_names_the_slot_and_resume_feeds_it(self):
        """field report, 2026-11-25: the text sent the owner to the filament page, which refuses loading
        during a print. In an AMS print it names the slot; Resume feeds it (arco_ams)."""
        self.start()
        self.s.ams_obj = 'arco_ams'
        self.s.state['arco_ams'] = {'connected': True, 'loaded': 3, 'filament_present': False,
                                    'filament_watch': {'mode': 1}}
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'paused'}})
        cmds = drain(self.panel)
        body = [c.replace('\\r', ' ') for c in cmds if c.startswith('t_body.txt=')]      # wrapped by the text fit
        self.assertTrue(any('Slot 3 is empty or the filament broke. Put a new spool into slot 3, then Resume' in c
                            for c in body), cmds)
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 1)

    def test_ams_too_warm_says_wait_and_closes_on_the_resume(self):
        """test printer, 2026-11-19: the dryer had run, the AMS refused the print start (+PAUSE:f); the display says to wait
        instead of offering Resume, arco_ams resumes by itself"""
        self.start()
        self.s.ams_obj = 'arco_ams'
        self.s.merge({'print_stats': {'state': 'paused'}})
        drain(self.panel)
        self.s.merge({'arco_ams': {'hot': True}})
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="AMS still too warm"', cmds)
        self.assertTrue(any(c.startswith('t_body.txt="The AMS unit is still above 45 °C') for c in cmds), cmds)
        self.assertIn('vis b_yes,0', cmds)                            # no Resume: it goes on by itself
        self.s.merge({'arco_ams': {'hot': True}})                  # no second dialog for the same state
        self.assertNotIn('page confirm', drain(self.panel))
        self.s.merge({'arco_ams': {'hot': False}})
        self.s.merge({'print_stats': {'state': 'printing'}})       # arco_ams resumed
        self.assertIn('page printing', drain(self.panel))
        self.assertEqual(self.calls('printer.print.resume'), [])

    def gcode_scripts(self):
        return [p['script'] for p in self.calls('printer.gcode.script')]

    def test_multicolour_without_ams_asks_at_the_start(self):
        """2026-11-17: a multicolour file without AMS asks - manual changes (M600) or cancel"""
        self.start()
        drain(self.panel)
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-manual ask'])
        self.s.merge({'print_stats': {'state': 'paused'}})
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Multicolour without AMS"', cmds)
        self.assertIn('b_yes.txt="Print, manual"', cmds)
        self.assertIn('b_no.txt="Cancel"', cmds)
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.gcode_scripts(), ['_ARCO_MANUAL_MULTI ANSWER=GO'])
        self.assertEqual(self.calls('printer.print.resume'), [])          # the macro resumes, not the display
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-manual done'])
        self.s.merge({'print_stats': {'state': 'printing'}})
        self.assertFalse(self.s.manual_ask)

    def test_multicolour_without_ams_cancel(self):
        self.start()
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-manual ask'])
        self.s.merge({'print_stats': {'state': 'paused'}})
        drain(self.panel)
        self.s.handle('confirm:no')
        settle()
        self.assertEqual(self.gcode_scripts(), ['_ARCO_MANUAL_MULTI ANSWER=CANCEL'])

    def test_m600_guides_through_both_steps(self):
        """2026-11-18: load with a button, then "clean?" with Continue / Purge more"""
        self.start()
        self.s.on_notify('notify_gcode_response', ['// arcoscreen-manual change 3'])
        self.s.merge({'gcode_macro M600': {'filament_change': 1, 'stage': 0}, 'print_stats': {'state': 'paused'}})
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Colour change"', cmds)
        self.assertTrue(any(c.startswith('t_body.txt="Pull the old filament out') and 'filament 3 in Orca' in c
                            for c in cmds))
        self.assertIn('b_yes.txt="Load"', cmds)
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 1)          # RESUME stage 0: load
        drain(self.panel)
        self.s.merge({'gcode_macro M600': {'stage': 1}})                       # loaded, paused again
        cmds = drain(self.panel)
        self.assertTrue(any(c.startswith('t_body.txt="Does the new colour come out') for c in cmds))
        self.assertIn('b_no.txt="Purge more"', cmds)
        self.s.handle('confirm:no')
        settle()
        scripts = [p['script'] for p in self.calls('printer.gcode.script')]
        self.assertIn('_ARCO_M600_PURGE', scripts)
        self.assertIn('t_title.txt="Colour change"', drain(self.panel))       # asked again after the purge
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.calls('printer.print.resume')), 2)          # RESUME stage 1: print on
        self.s.merge({'gcode_macro M600': {'filament_change': 0, 'stage': 0}, 'print_stats': {'state': 'printing'}})
        self.assertIsNone(self.s.manual_next)
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'paused'}})                    # a plain pause later: the plain text
        self.assertTrue(any(c.startswith('t_body.txt="The print is waiting') for c in drain(self.panel)))

    def test_ams_change_in_the_status_line(self):
        self.start()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.on_notify('notify_gcode_response', ['arco_ams: change to channel 3'])
        self.assertIn('t_state.txt="Colour change → slot 3 …"', drain(self.panel))
        self.s.on_notify('notify_gcode_response', ['arco_ams: purge 120.0 mm (prime 20 + flush 100.0)'])
        self.assertIn('t_state.txt="Colour → slot 3: purging …"', drain(self.panel))
        self.s.on_notify('notify_gcode_response', ['+T:1,3'])
        self.assertIn('t_state.txt="Printing"', drain(self.panel))

    def test_print_start_page(self):
        """2026-11-18: homing, heating, mesh (adaptive / full) and the AMS load, then the printing page"""
        self.s.panel_fw = '0.6.6'
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))        # noqa: E731
        self.s.state['toolhead'] = {'homed_axes': ''}
        self.s.state['heater_bed'] = {'temperature': 20.0, 'target': 0.0}
        self.s.state['extruder'] = {'temperature': 20.0, 'target': 0.0}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.assertIn('page progress', drain(self.panel))
        self.assertEqual(line(), '"Homing …"')
        self.s.merge({'heater_bed': {'temperature': 30.0, 'target': 60.0},
                      'extruder': {'temperature': 100.0, 'target': 140.0}})
        self.assertEqual(line(), '"Heating: bed 30/60 °C · nozzle 100/140 °C"')
        self.s.merge({'heater_bed': {'temperature': 60.0}, 'extruder': {'temperature': 140.0},
                      'toolhead': {'homed_axes': 'xyz'}})
        # as Klipper answers it (test printer, 2026-11-20: there is no "bed_mesh: generated points" line)
        probe = '// probe: at 100.0,100.0 bed will contact at z=0.1'
        for text in ('// Found 1 objects', '// Adapted probe count: (4,3)', probe):
            self.s.on_notify('notify_gcode_response', [text])
        self.assertEqual(line(), '"Bed mesh (adaptive): point 1 of 12"')
        self.s.ps_prog['samples'] = 2
        for text in (probe, probe, probe, '// Probe samples exceed tolerance. Retrying...', probe):
            self.s.on_notify('notify_gcode_response', [text])
        self.assertEqual(self.s.ps_prog['n'], 3)                 # the retried point's two samples went
        self.assertEqual(line(), '"Bed mesh (adaptive): point 2 of 12"')
        self.s.on_notify('notify_gcode_response', ['Mesh Bed Leveling Complete'])
        self.s.on_notify('notify_gcode_response', ['arco_ams: change to channel 2'])
        self.assertEqual(line(), '"AMS loading slot 2 …"')
        self.s.on_notify('notify_gcode_response', ['+T:1,2'])
        drain(self.panel)
        self.s.merge({'print_stats': {'info': {'current_layer': 1}}, 'display_status': {'progress': 0.01}})
        self.assertIn('page printing', drain(self.panel))                      # the first layer: printing page
        self.assertIsNone(self.s.ps_prog)

    def test_print_start_page_shows_the_heat_soak(self):
        """2026-11-30: the six minutes of M190's heat soak showed "Homing" -- now the rest of the soak"""
        self.s.panel_fw = '0.6.6'
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))        # noqa: E731
        self.s.state['toolhead'] = {'homed_axes': ''}
        self.s.state['heater_bed'] = {'temperature': 80.0, 'target': 80.0}
        self.s.state['extruder'] = {'temperature': 140.0, 'target': 140.0}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        drain(self.panel)
        self.s.merge({'unbound_soak': {'waiting': True, 'goal': 360, 'counted': 0}})
        self.assertEqual(line(), '"Bed settling (heat soak): 6:00 left"')
        self.s.merge({'unbound_soak': {'counted': 95}})
        self.assertEqual(line(), '"Bed settling (heat soak): 4:25 left"')
        self.s.merge({'unbound_soak': {'waiting': False}})
        self.assertEqual(line(), '"Homing …"')                  # the soak is over: homing follows

    def test_print_start_page_full_mesh_from_the_probe_lines(self):
        self.s.panel_fw = '0.6.6'
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))        # noqa: E731
        self.s.state['toolhead'] = {'homed_axes': 'xyz'}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.s.ps_prog['points'] = 36
        self.s.on_notify('notify_gcode_response', ['// probe: at 10.0,10.0 bed will contact at z=0.1'])
        self.assertEqual(line(), '"Bed mesh (full): point 1 of 36"')

    def test_print_start_page_mesh_with_the_tower(self):
        """the profile UNBOUND (adaptive + tower) hands Klipper the area (ADAPTIVE=0) and says the count itself"""
        self.s.panel_fw = '0.6.6'
        line = lambda: self.panel.desired.get(('progress', 't_st', 'txt'))        # noqa: E731
        self.s.state['toolhead'] = {'homed_axes': 'xyz'}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'cube.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.s.ps_prog['points'] = 36                                          # the full mesh from the config
        for text in ('echo: Mesh probe count: (4,5)', '// probe: at 137.5,137.5 bed will contact at z=0.1'):
            self.s.on_notify('notify_gcode_response', [text])
        self.assertEqual(line(), '"Bed mesh (adaptive): point 1 of 20"')

    def test_print_start_page_despite_thumbnail_progress(self):
        """test printer, 2026-11-19: the slicer thumbnail in the header put the file progress at 1 % before the start G-code
        ran, and the start page never showed; it follows print_duration (first extrusion) now"""
        self.s.panel_fw = '0.6.6'
        self.s.state['toolhead'] = {'homed_axes': 'xyz'}
        self.s.state['heater_bed'] = {'temperature': 70.0, 'target': 80.0}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'cube.gcode', 'print_duration': 0.0,
                                      'info': {'current_layer': None}},
                      'display_status': {'progress': 0.0117}})
        settle()
        self.assertIn('page progress', drain(self.panel))
        self.assertIsNotNone(self.s.ps_prog)
        self.s.merge({'heater_bed': {'temperature': 80.0}, 'display_status': {'progress': 0.02}})
        self.assertIsNotNone(self.s.ps_prog)                                    # more file progress: still starting
        self.s.merge({'print_stats': {'print_duration': 2.5}})                 # first extrusion
        self.assertIn('page printing', drain(self.panel))
        self.assertIsNone(self.s.ps_prog)

    def test_print_start_page_stays_while_the_start_purges_before_the_mesh(self):
        """2026-12-01: the kit's start loads and purges before the mesh. A file that says its layer count is judged
        by the layer alone -- print_duration from that purge ended the start page before the mesh"""
        self.s.panel_fw = '0.6.6'
        self.s.state['toolhead'] = {'homed_axes': 'xyz'}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'cube.gcode', 'print_duration': 0.0,
                                      'info': {'total_layer': 120, 'current_layer': None}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.assertIn('page progress', drain(self.panel))
        self.s.merge({'print_stats': {'print_duration': 12.0}})               # the purge at the chute
        self.assertIsNotNone(self.s.ps_prog)
        self.assertNotIn('page printing', drain(self.panel))
        self.s.on_notify('notify_gcode_response', ['// probe: at 10.0,10.0 bed will contact at z=0.1'])
        self.assertIsNotNone(self.s.ps_prog)                                  # the mesh still shows
        self.s.merge({'print_stats': {'info': {'total_layer': 120, 'current_layer': 1}}})
        self.assertIn('page printing', drain(self.panel))
        self.assertIsNone(self.s.ps_prog)

    def test_confirm_check_box_is_drawn_again(self):
        """2026-11-18: the shaper's warm-up box was painted over by the page build"""
        self.s.confirm('T', 'B', option=('c_bw', 'belt_warmup', False))
        first = [c for c in drain(self.panel) if c.startswith('fill 160,250')]
        self.assertTrue(first)
        import time as _t
        _t.sleep(0.5)
        settle()
        self.assertTrue([c for c in drain(self.panel) if c.startswith('fill 160,250')])

    def test_dialog_goes_away_when_resumed_elsewhere(self):
        self.start()
        self.s.merge({'print_stats': {'state': 'paused'}})
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'printing'}})
        self.assertIn('page printing', drain(self.panel))
        self.assertIsNone(self.s.pending)

    def test_stop_asks_first(self):
        self.start()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.handle('print:stop')
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Cancel the print?"', cmds)
        self.assertIn('b_yes.txt="Cancel print"', cmds)
        self.assertEqual(self.calls('printer.print.cancel'), [])
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.calls('printer.print.cancel')), 1)

    def test_preview_is_drawn_on_open(self):
        b64 = base64.b64encode(square_png()).decode()
        with open(os.path.join(self.tmp, 'boat.gcode'), 'w') as f:
            f.write('; thumbnail begin 10x10 %d\n; %s\n; thumbnail end\n' % (len(b64), b64))
        self.start()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.handle('print:open')
        fills = []
        for _ in range(40):                              # up to 2 s: a worker thread decodes the picture
            settle()
            fills += [c for c in drain(self.panel) if c.startswith('fill ')]
            if len(fills) > 1:
                break
        x, y, size = own_hmi.PICTURES['thumb_box']
        self.assertEqual(fills[0], 'fill %d,%d,%d,%d,%d' % (x, y, size, size, self.s.colour('card')))
        self.assertGreater(len(fills), 1)

    def test_preview_after_the_print_start_page(self):
        """2026-11-19 on the test printer: after the start page the printing page came up without the model preview"""
        b64 = base64.b64encode(square_png()).decode()
        with open(os.path.join(self.tmp, 'boat.gcode'), 'w') as f:
            f.write('; thumbnail begin 10x10 %d\n; %s\n; thumbnail end\n' % (len(b64), b64))
        self.s.panel_fw = '0.6.6'
        self.s.state['toolhead'] = {'homed_axes': 'xyz'}
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'boat.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.panel.page_detected(own_hmi.PAGES['progress'])
        drain(self.panel)
        self.s.merge({'print_stats': {'info': {'current_layer': 1}}, 'display_status': {'progress': 0.01}})
        settle()
        self.assertIn('page printing', drain(self.panel))
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')                      # the page's own open event
        fills = []
        for _ in range(60):                              # the preview is decoded in a worker thread: one settle
            settle()                                     # was not always enough (failed about one run in four)
            fills += [c for c in drain(self.panel) if c.startswith('fill ')]
            if len(fills) > 1:
                break
        self.assertGreater(len(fills), 1)

    def test_no_preview_no_fill(self):
        self.start()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        self.s.handle('print:open')
        settle()
        self.assertFalse([c for c in drain(self.panel) if c.startswith('fill ')])

    def test_tune_without_page_explains(self):
        self.start()
        self.s.handle('print:tune')
        if 'tune' in self.panel.pages:
            self.assertIn('page tune', drain(self.panel))
        else:
            self.assertIn('t_title.txt="Tune"', drain(self.panel))


    def test_finish_dialog_and_reprint(self):
        self.start()
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'complete', 'print_duration': 3720, 'filament_used': 4250.0}})
        cmds = drain(self.panel)
        self.assertIn('t_title.txt="Print finished"', cmds)
        self.assertIn('t_body.txt="boat\\rTime 1:02 h · filament 4.2 m"', cmds)
        self.assertIn('b_yes.txt="Print again"', cmds)
        self.s.handle('confirm:yes')
        settle()
        # 2026-11-20: not straight away -- the job page of the same file, Start prints
        self.assertIn('page job', drain(self.panel))
        self.assertEqual(self.calls('printer.print.start'), [])
        self.assertEqual(self.s.job['file'], 'boat.gcode')
        self.assertEqual(self.s.job['back'], 'home')

    def test_cancel_shows_cancelled(self):
        self.start()
        drain(self.panel)
        self.s.merge({'print_stats': {'state': 'cancelled'}})
        self.assertIn('t_title.txt="Print cancelled"', drain(self.panel))

class Tune(Printing):
    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_values_and_steps(self):
        self.start()
        self.s.state['fan'] = {'speed': 0.6}
        self.s.state['gcode_move']['homing_origin'] = [0, 0, 0.05, 0]
        self.s.probe_z = -0.14
        self.panel.page_detected(own_hmi.PAGES['tune'])
        self.s.handle('tune:open')
        cmds = drain(self.panel)
        self.assertIn('tune.t_spd.txt="Speed  120 %"', cmds)
        self.assertIn('tune.t_flw.txt="Flow  95 %"', cmds)
        self.assertIn('t_z.txt="Z  -0.190 mm"', cmds)             # the z_offset saving would store
        self.assertIn('tune.t_fanv.txt="Fan  60 %"', cmds)
        self.assertIn('t_tmp.txt="220° · 60°"', cmds)
        for ev in ('speed +10', 'speed =500', 'flow -5', 'flow =10', 'fan +10', 'fan =0', 'z -1', 'temp n 5'):
            self.s.handle('tune:' + ev)
        settle()
        self.assertEqual(self.scripts(), ['M220 S130', 'M220 S300', 'M221 S90', 'M221 S50', 'M106 S179', 'M106 S0',
                                          'SET_GCODE_OFFSET Z_ADJUST=+0.010 MOVE=1',     # z -1: nozzle higher
                                          'SET_HEATER_TEMPERATURE HEATER=extruder TARGET=225'])

    def test_z_offset_direction_fixed_step_and_value(self):
        """minus raises the nozzle, plus lowers it, always 0.01 mm; the step button is hidden and does nothing"""
        self.start()
        self.s.probe_z = -0.14
        self.s.state['gcode_move']['homing_origin'] = [0, 0, 0.02, 0]
        self.panel.page_detected(own_hmi.PAGES['tune'])
        self.s.handle('tune:open')
        cmds = drain(self.panel)
        self.assertIn('t_z.txt="Z  -0.160 mm"', cmds)
        # the step field shows its fixed step instead of an empty frame, and takes no touch (2026-12-03)
        self.assertIn('b_zst.txt="0.01 mm"', cmds)
        self.assertIn('vis b_zst,1', cmds)
        self.assertIn('tsw b_zst,0', cmds)
        for ev in ('z -1', 'zstep', 'z -1', 'z 1', 'zstep', 'zstep', 'z 1'):
            self.s.handle('tune:' + ev)
        settle()
        self.assertEqual(self.scripts(), ['SET_GCODE_OFFSET Z_ADJUST=+0.010 MOVE=1'] * 2 +
                         ['SET_GCODE_OFFSET Z_ADJUST=-0.010 MOVE=1'] * 2)
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, 0.02, 0]}})      # the four taps, net nothing
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.160 mm"')
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, 0.03, 0]}})      # one minus from elsewhere
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.170 mm"')
        self.s.probe_z = None                                      # the stored value not read: no number
        self.s.handle('tune:open')
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  –"')

    def test_z_tap_shows_the_new_value_at_once(self):
        """2026-12-03: during a print SET_GCODE_OFFSET ... MOVE=1 waits behind the buffered moves, and the value
        changed seconds after the tap -- now the tap shows the value it will give at once"""
        self.start()
        self.s.probe_z = -0.04
        self.s.state['gcode_move']['homing_origin'] = [0, 0, 0.0, 0]
        self.panel.page_detected(own_hmi.PAGES['tune'])
        self.panel.goto('tune')
        self.s.handle('tune:open')
        drain(self.panel)
        for _ in range(3):
            self.s.handle('tune:z -1')                 # three times "nozzle higher", nothing reported yet
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.070 mm"')
        self.s.handle('tune:z 1')
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.060 mm"')
        settle()
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, 0.01, 0]}})      # Klipper had the first one only
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.060 mm"')   # still settling
        self.s.tune_z_settle = 0.                                              # ... and later: Klipper's value
        self.s.merge({'gcode_move': {'homing_origin': [0, 0, 0.01, 0]}, 'print_stats': {'print_duration': 5.0}})
        self.assertEqual(self.panel.desired[('tune', 't_z', 'txt')], '"Z  -0.050 mm"')
        self.assertIsNone(self.s.tune_z_expect)

    def test_printing_tune_button_opens_page(self):
        self.start()
        self.s.handle('print:tune')
        self.assertIn('page tune', drain(self.panel))


class Job(Printing):
    def open(self, ams=True):
        self.s.ams_obj = 'arco_ams' if ams else None
        # the slots need a connected AMS (2026-12-14) that answers (ams_usable, 2026-12-14)
        self.s.state['arco_ams'] = {'connected': bool(ams), 'responsive': bool(ams)}
        meta = {'estimated_time': 4500, 'filament_total': 6200.0, 'filament_weight_total': 18.6, 'layer_height': 0.2,
                'filament_colors': ['#FF0000', '#00FF00'], 'filament_type': 'PLA;PETG'}
        self.s.open_job('two.gcode', meta)
        self.panel.page_detected(own_hmi.PAGES['job'])
        self.s.handle('job:open')
        settle()
        return drain(self.panel)

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_texts_slots_and_swatches(self):
        cmds = self.open()
        self.assertIn('t_ji1.txt="About 1:15 h"', cmds)
        self.assertIn('t_ji2.txt="Filament 6.2 m · 18 g"', cmds)
        self.assertIn('t_ji3.txt="PETG · PLA · layer 0.20 mm"', cmds)
        self.assertIn('b_m1.txt="T1 PLA → slot 1"', cmds)
        self.assertIn('vis b_m3,0', cmds)
        self.assertIn('fill 352,230,28,28,63488', cmds)                  # red square for T1

    def test_map_and_start(self):
        self.open()
        self.s.handle('job:map 1')
        self.s.handle('job:map 1')
        self.assertIn('b_m1.txt="T1 PLA → slot 3"', drain(self.panel))
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts()[-1], 'ARCO_AMS_MAP RESET=1 T0=3 T1=2')
        self.assertEqual(self.calls('printer.print.start'), [{'filename': 'two.gcode'}])

    def text(self, page, obj):
        return self.panel.desired[(page, obj, 'txt')].strip('"')

    def test_two_colours_on_one_slot_do_not_start(self):
        """2026-12-23: a tap on T1 moved it from slot 1 onto slot 2, where T2 still was, and Start printed"""
        self.open()
        self.s.handle('job:map 1')                                   # T1 -> slot 2, T2 is there too
        self.assertIn('b_m1.txt="T1 PLA → slot 2"', drain(self.panel))
        self.s.handle('job:start')
        settle()
        self.assertIn('page confirm', drain(self.panel))
        self.assertEqual(self.text('confirm', 't_title'), 'Slot 2 is used twice')
        self.assertTrue(self.text('confirm', 't_body').startswith('T1 + T2 are set to slot 2.'))
        self.assertIsNone(self.s.pending)                            # a notice: no way past it
        self.assertEqual((self.scripts(), self.calls('printer.print.start')), ([], []))
        self.s.handle('confirm:no')
        self.assertIn('page job', drain(self.panel))
        self.panel.page_detected(own_hmi.PAGES['job'])
        for _ in range(3):
            self.s.handle('job:map 2')                               # T2 -> 3, 4, 1: changed over
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts()[-1], 'ARCO_AMS_MAP RESET=1 T0=2 T1=1')
        self.assertEqual(len(self.calls('printer.print.start')), 1)

    def test_a_colour_the_plate_does_not_use_counts_too(self):
        """the print of 2026-12-23: four colours in the project, only the first one on the plate"""
        self.open()
        self.s.job['meta']['filament_weights'] = [64.22, 0.0]
        self.s.handle('job:map 1')
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.calls('printer.print.start'), [])

    def test_without_an_ams_the_slots_do_not_matter(self):
        self.open(ams=False)
        self.s.job['map'] = [2, 2, 3, 4]
        self.s.handle('job:start')
        settle()
        self.assertEqual(len(self.calls('printer.print.start')), 1)

    def test_the_double_slot_notice_fits_in_every_language(self):
        for lang in ('de', 'en', 'zh_hans', 'zh_hant', 'fr', 'es'):
            self.s.settings.set('lang', lang)
            title, body = self.s.msg('j_dbl_t', 2), self.s.msg('j_dbl_b', 'T1 + T2 + T3 + T4', 2)
            self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, title + body), lang)
            self.assertLess(textfit.width(textfit.DEFAULT_FONT, title), 490, lang)
            self.assertLessEqual(len(textfit.wrap(body, ownprint.BODY_W, textfit.DEFAULT_FONT).split('\r')), 4, lang)

    def test_without_ams_a_note(self):
        cmds = self.open(ams=False)
        # drawn over the covered slot buttons (the text component would bring their shapes back)
        self.assertTrue(any(c.startswith('xstr ') and 'No AMS: prints with the loaded filament' in c
                            for c in cmds + self.s.job_drawing()), cmds)
        self.assertIn('vis t_jnote,0', cmds)
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts(), [])

    def test_started_from_the_job_page_the_start_page_follows(self):
        """2026-11-22: a print started from the job page never reached the print start page -- the job
        page's self.job had the name of the load / unload progress dict, and job_temp() hit KeyError 'phase' on
        every status update (817 times in one run), so the status handling stopped before the print state"""
        self.open()
        self.s.handle('job:start')
        settle()
        self.s.panel_fw = '0.6.6'
        self.s.state['toolhead'] = {'homed_axes': ''}
        self.s.merge({'extruder': {'temperature': 25.0, 'target': 0.0}})          # raised before the fix
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'two.gcode', 'info': {}},
                      'display_status': {'progress': 0.0}})
        settle()
        self.assertIn('page progress', drain(self.panel))

    def test_print_again_keeps_the_slots_of_the_last_start(self):
        self.open()
        plain, meta = self.s.mr.call, dict(self.s.job['meta'])

        async def call(method, params=None, timeout=10):
            if method == 'server.files.metadata':
                return meta
            return await plain(method, params, timeout)
        self.s.mr.call = call
        self.s.handle('job:map 1')
        self.s.handle('job:map 1')                                   # T0 -> slot 3
        self.s.handle('job:start')
        settle()
        self.s.merge({'print_stats': {'state': 'printing', 'filename': 'two.gcode'}})
        self.s.merge({'print_stats': {'state': 'complete'}})
        settle()
        drain(self.panel)
        self.s.handle('confirm:yes')                                 # Print again
        settle()
        self.assertIn('page job', drain(self.panel))
        self.assertEqual(self.s.job['map'][:2], [3, 2])
        self.panel.page_detected(own_hmi.PAGES['job'])
        self.s.handle('job:start')
        settle()
        self.assertEqual(self.scripts()[-1], 'ARCO_AMS_MAP RESET=1 T0=3 T1=2')
        self.assertEqual(len(self.calls('printer.print.start')), 2)

    def test_map_reset_at_the_end(self):
        self.s.ams_obj = 'arco_ams'
        self.start()
        self.s.merge({'print_stats': {'state': 'complete'}})
        settle()
        self.assertIn('ARCO_AMS_MAP RESET=1', self.scripts())

class Lock(Printing):
    """screen lock: the screensaver, locked; only a 2 s hold (panel timer) wakes it"""

    def lock(self):
        self.start()
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.handle('print:lock')
        return drain(self.panel)

    def test_lock_opens_the_saver_locked_at_full_brightness(self):
        cmds = self.lock()
        self.assertIn('page saver', cmds)
        self.assertIn('va_lock.val=1', cmds)
        self.assertFalse(any(c.startswith('dim=') for c in cmds))
        self.assertTrue(self.s.saver and self.s.locked)

    def test_tap_shows_the_hint_and_does_not_wake(self):
        self.lock()
        self.panel.page_detected(own_hmi.PAGES['saver'])
        self.s.on_frame(type('F', (), {'kind': 'xy', 'pressed': False})())
        self.s.handle('saver:hint')
        cmds = drain(self.panel)
        self.assertNotIn('page boot.va_back.val', cmds)
        self.assertIn('t_info.txt="Hold 2 s to unlock"', cmds)
        self.assertTrue(self.s.locked)

    def test_hold_unlocks(self):
        self.lock()
        self.s.handle('saver:unlocked')
        self.s.handle('saver:wake')
        self.assertFalse(self.s.saver or self.s.locked)

    def test_builder_height_follows_progress(self):
        """printing: the panel sweeps the head (va_mode 2), the host picks the trophy height from the progress"""
        modes = [c for c in self.lock() if 'va_mode.val=' in c]
        self.assertTrue(modes and modes[-1].endswith('va_mode.val=2'), modes)   # the panel sweeps the head
        sv = own_hmi.PICTURES['saver']
        for prog, level in ((0, 0), (0.5, 2), (0.95, 4), (1.0, sv['work_heights'] - 1)):
            self.s.state.setdefault('display_status', {})['progress'] = prog
            self.s.render_saver()
            cmds = drain(self.panel)
            base = sv['work'] + level * sv['work_heads']
            self.assertTrue(any(c.endswith('va_wb.val=%d' % base) for c in cmds), (prog, cmds))

    def test_progress_and_time_left_on_two_lines(self):
        self.lock()
        self.s.state.setdefault('display_status', {})['progress'] = 0.5
        self.s.state['print_stats']['print_duration'] = 3600
        self.s.render_saver()
        info = [c for c in drain(self.panel) if 't_info.txt=' in c]
        # the print page's estimate (slicer time 8100 s, half done), not a second one of its own (audit 2026-11-12)
        self.assertTrue(info and 'Printing 50 %\\r1:07 h left' in info[-1], info)

    def test_time_left_below_an_hour_keeps_h_mm(self):
        """the saver writes h:mm also below an hour (its own hms, not the print page's "5 min")"""
        self.assertEqual(ownsaver.hms(300), '0:05 h')
        self.assertEqual(ownsaver.hms(4020), '1:07 h')

    def test_pause_unlocks(self):
        self.lock()
        self.s.merge({'print_stats': {'state': 'paused'}})
        settle()
        self.assertIn('page boot.va_back.val', drain(self.panel))
        self.assertFalse(self.s.locked)

    def test_no_backlight_off_while_locked(self):
        self.lock()
        self.s.state['print_stats']['state'] = 'complete'      # not printing, but still locked
        self.panel.page_detected(own_hmi.PAGES['saver'])
        self.s.saver_since -= 10000
        self.s.saver_tick(__import__('time').monotonic())
        self.assertFalse(self.s.asleep)

    def test_setting_locks_the_screensaver_of_a_print(self):
        self.start()
        self.s.handle('settings:lock')
        self.assertTrue(self.s.settings.get('lock'))
        self.panel.page_detected(own_hmi.PAGES['printing'])
        drain(self.panel)
        self.s.enter_saver()
        cmds = drain(self.panel)
        self.assertIn('va_lock.val=1', cmds)
        self.assertIn('dim=%d' % ownsaver.SAVER_DIM, cmds)
        self.assertTrue(self.s.locked)

    def test_setting_off_or_no_print_plain_saver(self):
        self.start()
        self.s.enter_saver()                                     # setting off (default)
        self.assertNotIn('va_lock.val=1', drain(self.panel))
        self.s.wake_saver()
        self.s.settings.set('lock', True)
        self.s.merge({'print_stats': {'state': 'complete'}})
        settle()
        drain(self.panel)
        self.s.enter_saver()                                     # no print
        self.assertNotIn('va_lock.val=1', drain(self.panel))
        self.assertFalse(self.s.locked)


if __name__ == '__main__':
    unittest.main()
