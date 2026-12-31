"""The design "Unbound" from display 0.7.5 on (arcoscreen/ownmachine.py): six pages that show the printer itself."""
import asyncio
import base64
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arcoscreen import fontmetrics, own_hmi, ownmachine, stage, textfit         # noqa: E402
from arcoscreen.ownmachine import UB, drawing                       # noqa: E402
from test_ownpanel import drain, make_screen, settle                # noqa: E402
from test_stage import cube                                         # noqa: E402

def shows(cmds, part):
    """are all commands of a drawing among those sent, in one piece?"""
    n = len(part)
    return any(cmds[i:i + n] == list(part) for i in range(len(cmds) - n + 1))


def places(cmds):
    return [tuple(int(v) for v in c.split(' ')[1].split(',')[:4]) for c in cmds if c.startswith(('fill ', 'xstr '))]


class Names(unittest.TestCase):
    def test_every_component_the_host_knows_is_there(self):
        for page in UB['pages']:
            missing = {n for n, o in own_hmi.OBJECTS[page].items()} - set(UB['objects'][page]) - {'t_time'}
            self.assertFalse({n for n in missing if not n.startswith('p_')}, page)


class HeaterKeys(unittest.TestCase):
    def test_the_first_key_of_each_group_names_the_heater(self):
        # test printer, 2026-12-26: "Off, PLA, PETG" and "Off, 60, 80" did not say which row was nozzle and which bed
        for key in ('m_noz_off', 'm_bed_off'):
            for text in ownmachine.MSG[key]:
                lines = text.split('\r')
                self.assertEqual(len(lines), 2, text)
                for line in lines:
                    self.assertLessEqual(textfit.width(4, line), 108, text)


class Pages(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close)
        self.s, self.panel, _, _ = make_screen(tempfile.mkdtemp())
        self.s.settings.set('theme', 0)
        self.s.settings.set('lang', 'en')
        self.s.ams_obj, self.s.klippy = 'arco_ams', 'ready'
        self.s.state.update(extruder={'temperature': 142.2, 'target': 220}, heater_bed={'temperature': 24, 'target': 0},
                            arco_ams={'connected': True, 'responsive': True, 'slots': [True, True, False, True], 'loaded': 2,
                                      'stage': 'motion'})

    def test_temperature_keys(self):
        self.s.note_panel_fw('0.7.5')
        cmds = self.enter('temps')
        self.s.render_temps()
        cmds += drain(self.panel)
        self.assertIn('b_n0.txt="Nozzle\\roff"', cmds)
        self.assertIn('b_b0.txt="Bed\\roff"', cmds)

    def test_the_preset_in_use_is_lit(self):
        """in every design: the preset a heater is set to looks pressed, the others and Off do not"""
        for theme in (0, 1, 2):
            self.s.settings.set('theme', theme)
            self.s.note_panel_fw('0.7.5')
            self.enter('temps')
            n, b = self.s.temp_presets('n'), self.s.temp_presets('b')
            for tn, tb in ((n[1], 0), (0, b[2]), (n[0] + 1, b[0])):
                self.s.state.update(extruder={'temperature': 24, 'target': float(tn)},
                                    heater_bed={'temperature': 24, 'target': float(tb)})
                self.s.render_temps()
                lit = {o: str(v) for (page, o, a), v in self.panel.desired.items()
                       if page.endswith('temps') and o[:3] in ('b_n', 'b_b') and a in ('picc', 'bco')}
                for k, row, target in (('n', n, tn), ('b', b, tb)):
                    looks = [lit['b_%s%d' % (k, i)] for i in (1, 2, 3)]
                    others = {v for v, t in zip(looks, row) if t != target}
                    self.assertEqual(len(others), 1, (theme, looks))
                    for v, t in zip(looks, row):
                        self.assertEqual(v.replace('b_%s%d' % (k, row.index(t) + 1), '') not in
                                         {w.replace('b_%s%d' % (k, j), '') for w in others for j in (1, 2, 3)},
                                         t == target, (theme, target, looks))

    def enter(self, page):
        drain(self.panel)
        self.panel.goto(page)
        settle()
        return drain(self.panel)

    def test_only_with_the_new_display_and_only_this_design(self):
        for fw, machine, page in (('0.7.1', False, 'page home'), ('0.7.4', False, 'page u_home'), ('0.7.5', True, 'page u_home')):
            self.s.note_panel_fw(fw)
            self.assertEqual(self.s.machine, machine, fw)
            self.assertIn(page, self.enter('home'), fw)
        self.s.settings.set('theme', 1)
        self.s.look_changed()
        self.assertFalse(self.s.machine)
        self.assertIn('page home', self.enter('home'))

    def test_home(self):
        self.s.note_panel_fw('0.7.5')
        got = self.enter('home')
        for line in ('t_noz.txt="142°"', 't_ln.txt="Nozzle"', 't_gn.txt="to 220°"', 't_lb.txt="Bed"', 't_gb.txt="off"'):
            self.assertIn(line, got)
        for name in ('head_hot', 'bed_cold', 'spool1_ok', 'spool2_on', 'spool3_empty', 'spool4_ok', 'bend_on'):
            self.assertTrue(shows(got, drawing(name)), name)
        self.s.render_ams_lights()
        self.assertEqual([c for c in drain(self.panel) if c.startswith(('fill', 'xstr'))], [])     # nothing new
        self.s.state['arco_ams'].update(loaded=4)
        self.s.render_ams_lights()
        got = drain(self.panel)
        self.assertTrue(shows(got, drawing('spool4_on')) and shows(got, drawing('spool2_ok')))

    def test_home_without_an_ams(self):
        self.s.note_panel_fw('0.7.5')
        self.s.state['arco_ams'].update(connected=False)
        got = self.enter('home')
        self.assertTrue(shows(got, drawing('one_ok')) or shows(got, drawing('one_on')))
        self.assertFalse(shows(got, drawing('spool1_ok')))
        self.s.state['arco_ams'].update(connected=True)                  # it comes back: the four take its place
        self.s.render_ams_lights()
        got = drain(self.panel)
        self.assertTrue(shows(got, drawing('spool1_ok')) and shows(got, drawing('spool2_on')))

    def test_the_word_spool_comes_after_the_four_are_gone(self):
        """hiding a text clears its place on the panel, and the places of 2 and 3 overlap with that of the single spool"""
        self.s.note_panel_fw('0.7.5')
        self.enter('home')
        for on in (False, True, False):
            self.s.state['arco_ams'].update(connected=on)
            self.s.render_ams_lights()
            got = drain(self.panel)
        self.assertLess(max(got.index('vis t_m%d,0' % k) for k in (1, 2, 3, 4)), got.index('vis t_m0,1'))

    def test_a_page_the_panel_opens_itself_starts_afresh(self):
        """most keys open their page in the panel, without a command of the host: what was hidden or lit there before
        has to be sent again"""
        self.s.note_panel_fw('0.7.5')
        self.enter('temps')
        self.panel.page_detected(own_hmi.PAGES['more'])
        settle()
        drain(self.panel)
        self.s.state['arco_ams'].update(connected=False)
        self.enter('home')
        self.s.state['arco_ams'].update(connected=True)
        self.s.render_ams_lights()
        self.s.state['extruder'].update(target=self.s.temp_presets('n')[0])
        for page, name in (('home', 't_m0'), ('temps', 'b_n1')):
            got = []
            for _ in range(2):                               # the second time it differs from its own code just as much
                self.panel.coming = None
                self.panel.page_detected(own_hmi.PAGES['more'])
                settle()
                drain(self.panel)
                self.panel.page_detected(own_hmi.PAGES[page])
                self.s.handle(page + ':open')
                settle()
                got.append([c for c in drain(self.panel) if name in c])
            self.assertEqual(got[0], got[1], page)
            self.assertTrue(got[1], page)

    def test_the_hint_in_the_top_bar_comes_after_the_title(self):
        """"Klipper starting" stood below the title of the result pages, all but its right end"""
        for state, privacy, word in (('startup', False, self.s.msg('kb_start')), ('ready', True, self.s.msg('priv_bar'))):
            self.s.klippy = state
            self.s.settings.set('privacy', privacy)
            self.enter('view')
            self.s.view_kind = 'pid' if privacy else 'mesh'      # a title that is new
            self.s.handle('view:open')
            settle()
            got = drain(self.panel)
            title = max(i for i, c in enumerate(got) if 't_vtitle.txt' in c)
            self.assertTrue(any(c.startswith('xstr') and word in c for c in got[title:]), (state, got[title:]))

    def test_tune_shows_its_values_again_on_the_second_visit(self):
        """the page empties speed, flow and fan when it opens, though the panel would keep them"""
        for theme in (0, 1, 2):
            self.s.settings.set('theme', theme)
            self.s.note_panel_fw('0.7.5')
            for _ in range(2):
                self.panel.coming = None
                self.panel.page_detected(own_hmi.PAGES['more'])
                settle()
                drain(self.panel)
                self.panel.page_detected(own_hmi.PAGES['tune'])
                self.s.render_tune()
                settle()
                got = drain(self.panel)
                for name in ('t_spd', 't_flw', 't_fanv'):
                    self.assertTrue(any('tune.' + name + '.txt="' in c and not c.endswith('=""') for c in got), (theme, name))

    def test_the_word_loaded_only_below_a_spool_that_is(self):
        """nothing in the head: the word stood between the spools 2 and 3 all the same"""
        self.s.note_panel_fw('0.7.5')
        for ams, slots, on, there, x in ((True, [True] * 4, 3, True, UB['spools'][2]), (True, [True] * 4, 0, False, None),
                                         (True, [False] * 4, 0, False, None), (False, [], 0, True, UB['one']), (False, [], 0, False, None)):
            self.s.state['arco_ams'].update(connected=ams, slots=slots, loaded=on)
            self.s.state['filament_switch_sensor fila'] = {'enabled': True, 'filament_detected': there}
            self.panel.goto('more')
            got = [c for c in self.enter('home') if c.startswith('xstr') and c.endswith('"loaded"')]
            self.assertEqual([int(c.split(' ')[1].split(',')[0]) + 46 for c in got], [] if x is None else [x], (ams, on, there))

    def test_every_drawing_stays_where_the_page_leaves_room(self):
        """nothing the host draws on the start page reaches a key or a temperature"""
        self.s.note_panel_fw('0.7.5')
        keys = [o['box'] for n, o in UB['objects']['home'].items() if n in ('b_move', 'b_print', 't_noz', 't_bed', 't_cham', 'b_home')]
        for slots, on in (([True] * 4, 1), ([True] * 4, 4), ([False] * 4, 0), ([False, True, True, False], 3)):
            self.s.state['arco_ams'].update(slots=slots, loaded=on)
            self.s.mach = {}
            drain(self.panel)
            self.s.render_ams_lights()
            for x, y, w, h in places(drain(self.panel)):
                for a, b, c, d in keys:
                    self.assertFalse(x < a + c and a < x + w and y < b + d and b < y + h, ((x, y, w, h), (a, b, c, d)))

    def print_at(self, layer):
        self.s.state.update(print_stats={'state': 'printing', 'filename': 'a.gcode',
                                         'info': {'current_layer': layer, 'total_layer': 100}},
                            display_status={'progress': layer / 100.0})

    def test_speed_and_acceleration_beside_the_bed(self):
        self.s.note_panel_fw('0.7.5')
        self.print_at(20)
        self.s.state.update(motion_report={'live_velocity': 1000.0}, toolhead={'max_accel': 40000.0})
        self.enter('printing')
        self.s.pr_moved = (0.0, None)
        self.s.mach = {}
        drain(self.panel)
        self.s.motion_corners()
        got = [c for c in drain(self.panel) if c.startswith('xstr')]
        self.assertEqual([c.rsplit(',', 1)[1] for c in got], ['"Speed"', '"Accel."', '"mm/s²"', '"1000"', '"mm/s"', '"40 000"'])
        x0, y0, w0, h0 = stage.CARD
        bed = [(stage.X0 + x, stage.Y0 + y) for y in range(0, stage.ROWS, 2) for x in range(0, stage.COLS, 2)
               if stage.BED_MAP[y][x] != stage.BED_MAP[0][0]]
        for c in got:
            x, y, w, h, font = (int(v) for v in c[5:].split(',')[:5])
            self.assertTrue(x0 <= x and x + w <= x0 + w0 and y0 <= y and y + h <= y0 + h0, c)
            self.assertGreaterEqual(h, fontmetrics.HEIGHTS[font], c)                 # else the panel shows nothing
            self.assertLessEqual(textfit.width(font, c.rsplit(',', 1)[1].strip('"')), w, c)
            self.assertFalse([p for p in bed if x <= p[0] < x + w and y <= p[1] < y + h], c)
        self.s.motion_corners()
        self.assertEqual(drain(self.panel), [])
        self.s.pr_moved = (0.0, None)
        self.s.state['motion_report'] = {'live_velocity': 60.0}
        self.s.motion_corners()
        self.assertEqual([c.rsplit(',', 1)[1] for c in drain(self.panel)], ['"60"', '"mm/s"'])

    def test_the_head_rises_with_the_layers(self):
        self.s.note_panel_fw('0.7.5')
        self.s.models['a.gcode'] = (stage.Part(*cube(100, 100), bed=self.s.real('n_be')), self.s.pr_meta)
        self.s.pr_meta_file = 'a.gcode'
        self.print_at(20)
        self.enter('printing')
        self.s.draw_thumb()
        self.s.motion_corners()
        settle()
        drain(self.panel)
        first = self.s.mach['stage_head']
        self.assertNotIn('busy', self.s.mach)
        self.s.render_printing()
        self.assertEqual([c for c in drain(self.panel) if c.startswith(('fill', 'xstr'))], [])     # nothing new
        self.print_at(60)
        self.s.render_printing()
        settle()
        got = drain(self.panel)
        self.assertLess(self.s.mach['stage_head'][1], first[1])
        body = drawing('body')[0].split(',', 2)[2]
        self.assertTrue(any(c.endswith(body) for c in got))
        self.assertIn('t_pct.txt="60%"', got)
        x, y, w, h = stage.CARD
        for a, b, c, d in places(got):
            self.assertTrue(x <= a and y <= b and a + c <= x + w and b + d <= y + h)

    def test_the_preview_is_built_from_the_file(self):
        self.s.note_panel_fw('0.7.5')
        png, objects, height = cube(80, 30)
        text = ['; max_z_height: %.2f' % height, 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[%s]' % ','.join('[%g,%g]' % p for p in objects[0])]
        data = base64.b64encode(png).decode()
        text += ['; thumbnail begin 120x120 %d' % len(data)] + ['; ' + data[i:i + 78] for i in range(0, len(data), 78)] + ['; thumbnail end']
        os.makedirs(self.s.gcodes, exist_ok=True)
        with open(os.path.join(self.s.gcodes, 'b.gcode'), 'w') as f:
            f.write('\n'.join(text) + '\n')
        part = self.s.build_model('b.gcode', None)
        self.assertTrue(part.placed)
        self.assertEqual(part.height, height)
        self.assertIsNone(self.s.build_model('missing.gcode', None))

    def test_the_edge_of_the_bed_fills_up_while_it_heats(self):
        for now, goal, share in ((24, 0, 0), (24, 60, 0), (42.5, 60, 0.5), (59.5, 60, 1), (60, 60, 1), (55, 0, 1), (30, 0, 0)):
            self.s.state['heater_bed'] = {'temperature': now, 'target': goal}
            self.assertAlmostEqual(self.s.bed_share(), share, 2, (now, goal))

    def test_a_long_drawing_ends_with_the_page(self):
        self.s.note_panel_fw('0.7.5')
        self.enter('printing')
        self.s.draw_long(['fill %d,0,1,1,7' % i for i in range(200)], 'printing')
        self.panel.goto('settings')
        settle()
        got = drain(self.panel)
        self.assertLess(len([c for c in got if c.endswith(',7')]), 200)

    def test_temperatures_and_filament(self):
        self.s.note_panel_fw('0.7.5')
        self.enter('temps')
        self.s.handle('temps:open')
        got = drain(self.panel)
        self.assertIn('t_tn.txt="142°"', got)
        self.assertIn('u_temps.t_nv.txt="220°"', got)
        self.enter('ams')
        self.s.handle('ams:open')
        got = drain(self.panel)
        self.assertIn('b_ld1.pco=n_tx', got)                             # ready; the keys lie on one plate, none is filled
        self.assertIn('b_ld2.pco=n_mu', got)
        self.assertFalse(any(c.startswith('b_ld') and '.bco=' in c for c in got))
        self.assertTrue(shows(got, drawing('big2_on')) and shows(got, drawing('big3_empty')))

    def test_move_marks_the_head_only_when_it_is_known(self):
        self.s.note_panel_fw('0.7.5')
        self.s.state.update(toolhead={'homed_axes': '', 'position': [0, 0, 0, 0], 'axis_maximum': [300, 300, 300, 0]})
        self.assertFalse(any(c.startswith('cirs') for c in self.enter('move')))
        self.s.state['toolhead'].update(homed_axes='xyz', position=[150, 150, 10, 0])
        self.s.render_move()
        x, y, w, h = UB['map']
        self.assertTrue(any(c.startswith('cirs %d,%d,20,' % (x + w // 2, y + h // 2)) for c in drain(self.panel)))

    def test_the_head_stands_on_the_grid_of_the_bed(self):
        """6 x 6 fields of 50 mm; the axes reach further than the bed (-10 .. 330 on the Arco)"""
        self.s.note_panel_fw('0.7.5')
        self.s.state.update(toolhead={'homed_axes': 'xyz', 'axis_minimum': [-10, -10, -2, 0], 'axis_maximum': [330, 330, 303, 0]})
        x, y, w, h = UB['map']
        for at, spot in (((150, 150), (x + 141, y + 141)), ((50, 250), (x + 47, y + 47)), ((100, 50), (x + 94, y + 235)),
                         ((-10, -10), (x + 24, y + h - 24)), ((330, 330), (x + w - 24, y + 24))):
            self.s.state['toolhead']['position'] = [*at, 10, 0]
            self.enter('move')
            self.s.mach.pop('spot', None)
            self.s.render_move()
            self.assertTrue(any(c.startswith('cirs %d,%d,20,' % spot) for c in drain(self.panel)), at)

    def test_the_display_has_the_fixed_drawings_itself(self):
        """0.7.6: "draw number 7" in place of 300 characters for each spool; an older display gets the commands"""
        size, words = {}, {}
        for version in ('0.7.5', '0.7.6'):
            self.s.note_panel_fw(version)
            self.enter('ams')
            drain(self.panel)
            words[version] = self.enter('home')
            size[version] = sum(len(c) + 3 for c in words[version])
        self.assertFalse(any('m_dr' in c for c in words['0.7.5']))
        numbers = [int(c[5:]) for c in words['0.7.6'] if c.startswith('c_dr=')]
        self.assertTrue(numbers and set(numbers) <= set(UB['stored'].values()))
        self.assertEqual(len(numbers), words['0.7.6'].count('click m_dr,1'))
        self.assertLess(size['0.7.6'], size['0.7.5'] / 2)
        self.assertEqual(len([n for n in numbers if n in [UB['stored']['head_' + k] for k in ('hot', 'on', 'off')]]), 1)

    def test_the_new_map_shows_all_the_way_the_head_can_go(self):
        """display 0.7.6: the bed is a square in the map, and the mark goes on to every end of the axes (2026-12-27: on the
        older map it stood still from 275 mm on)"""
        self.s.note_panel_fw('0.7.6')
        self.s.state.update(toolhead={'homed_axes': 'xyz', 'axis_minimum': [-10, -10, -2, 0], 'axis_maximum': [330, 330, 303, 0]})
        x, y, w, h = UB['map']
        (left, top), f, seen = UB['travel']['bed'], UB['travel']['field'], []
        self.enter('move')
        for at, spot in (((0, 0), (left, top + 6 * f)), ((300, 300), (left + 6 * f, top)), ((150, 150), (left + 3 * f, top + 3 * f)),
                         ((280, 280), None), ((310, 310), None), ((330, 330), None), ((-10, -10), None)):
            self.s.state['toolhead']['position'] = [*at, 10, 0]
            self.s.mach.pop('spot', None)
            self.s.render_move()
            ring = [c for c in drain(self.panel) if c.startswith('cirs')][0]
            u, v, r = (int(n) for n in ring[5:].split(',')[:3])
            self.assertTrue(x < u - r and u + r < x + w and y < v - r and v + r < y + h, at)
            self.assertEqual(ring.endswith(',%d' % ownmachine.OFF_BED), not all(0 <= a <= 300 for a in at), at)
            if spot:
                self.assertEqual((u, v), spot)
            seen.append((u, v))
        self.assertEqual(len(set(seen)), len(seen))

    def test_the_map_is_whole_again_where_the_mark_was(self):
        """map_part paints what the page itself painted there: a full repaint and the pieces give the same picture"""
        self.s.note_panel_fw('0.7.6')
        self.enter('move')

        def paint(dots, cmds):
            for c in cmds:
                a, b, m, n, colour = c[5:].split(',')
                for v in range(int(b), int(b) + int(n)):
                    for u in range(int(a), int(a) + int(m)):
                        dots[u, v] = colour
            return dots
        x, y, w, h = UB['map']
        whole = paint({}, self.s.map_part(x + 3, y + 3, w - 6, h - 6))
        for at in ((170, 160), (270, 270), (390, 150), (165, 380)):
            part = paint({}, self.s.map_part(at[0], at[1], 23, 19))
            self.assertEqual(part, {k: whole[k] for k in part})

    def test_the_map_is_painted_as_the_page_has_it(self):
        """the outline the host paints back stood one pixel beside the page's own, and the frame lost pixels (2026-12-27);
        the numbers are the `fill` commands of the page u_move"""
        self.s.note_panel_fw('0.7.6')
        self.enter('move')
        self.assertEqual(self.s.map_inside(), (145, 125, 273, 273))          # the frame: 142 to 144 and 418 to 420
        cmds = self.s.map_part(*self.s.map_inside())
        self.assertEqual([c.rsplit(',', 1)[0] for c in cmds[-4:]], ['fill 168,162,212,2', 'fill 168,376,212,2', 'fill 166,164,2,212', 'fill 380,164,2,212'])
        self.s.state.update(toolhead={'homed_axes': 'xyz', 'axis_minimum': [-10, -10, -2, 0], 'axis_maximum': [330, 330, 303, 0]})
        drain(self.panel)
        for at in ((-10, -10), (330, 330), (-10, 330), (150, 150)):
            self.s.state['toolhead']['position'] = [*at, 10, 0]
            self.s.render_move()
            for c in drain(self.panel):
                if c.startswith('fill '):
                    u, v, a, b = (int(n) for n in c[5:].split(',')[:4])
                    if u >= 430:                                        # the check box beside the map
                        continue
                    self.assertTrue(145 <= u and u + a <= 418 and 125 <= v and v + b <= 398 and a > 0 and b > 0, (at, c))

    def test_the_head_is_yellow_past_the_bed(self):
        self.s.note_panel_fw('0.7.5')
        self.s.state.update(toolhead={'homed_axes': 'xyz', 'axis_maximum': [330, 330, 303, 0]})
        for at, yellow in (((150, 290), False), ((150, 300), False), ((150, 301), True), ((123, 322), True), ((-5, 20), True), ((0, 0), False)):
            self.s.state['toolhead']['position'] = [*at, 10, 0]            # the ring may stand at the same place: drawn again all the same
            if self.panel.current_page != 'move':
                self.enter('move')
                self.s.mach.pop('spot', None)
            self.s.render_move()
            rings = [c for c in drain(self.panel) if c.startswith('cirs') and ',20,' in c]
            if rings:
                self.assertEqual(rings[-1].endswith(',%d' % ownmachine.OFF_BED), yellow, at)
            else:
                self.assertFalse(yellow, at)

    def test_words_fit(self):
        for lang in range(6):
            for obj, key in (('t_ln', 'm_noz'), ('t_gn', 'm_to'), ('t_lb', 'm_bed'), ('t_gb', 'm_to'), ('t_lc', 'm_cham'), ('t_m1', 'm_loaded'),
                             ('t_m1', 'm_ready'), ('t_m0', 'm_spool'), ('t_noams', 'm_none'), ('t_noams', 'm_fil_out')):
                text = ownmachine.MSG[key][lang]
                text = text % 300 if '%' in text else text
                box, font = UB['objects']['home'][obj]['box'], 10 if lang in (2, 3) else 7
                if textfit.holds(font, text):
                    self.assertLessEqual(textfit.width(font, text), box[2], text)


if __name__ == '__main__':
    unittest.main()
