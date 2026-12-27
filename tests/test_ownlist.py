"""Offline tests for the list page (history, macros, power) and numbers typed on the keyboard
(arcoscreen/ownlist.py).   py tests/test_ownlist.py"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi                                   # noqa: E402
from test_ownpanel import drain, make_screen, settle             # noqa: E402

JOBS = [{'filename': 'sub/benchy.gcode', 'status': 'completed', 'print_duration': 4980, 'end_time': 1762700000,
         'exists': True},
        {'filename': 'gone.gcode', 'status': 'cancelled', 'print_duration': 600, 'end_time': 1762600000,
         'exists': False}] + [{'filename': 'part%d.gcode' % i, 'status': 'completed', 'print_duration': 60,
                               'end_time': 1762500000} for i in range(7)]


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.settings.set('lang', 'de')
        self.s.klippy = 'ready'
        mr = self.s.mr
        orig = mr.call

        async def call(method, params=None, timeout=10):
            if method == 'server.history.list':
                mr.calls.append((method, params))
                return {'jobs': JOBS}
            return await orig(method, params, timeout)
        mr.call = call

    def enter(self, page):
        self.panel.page_detected(own_hmi.PAGES[page])

    def texts(self):
        return [c for c in drain(self.panel) if '.txt=' in c]

    def methods(self):
        return [m for m, _ in self.s.mr.calls]


class History(Base):
    def open(self):
        self.s.handle('list:history')
        self.enter('list')
        self.s.handle('list:open')
        settle()

    def test_rows_and_pages(self):
        self.open()
        self.assertIn('server.history.list', self.methods())
        self.assertEqual(self.panel.desired[('list', 't_ltitle', 'txt')], '"Verlauf"')
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"benchy"')
        info = self.panel.desired[('list', 't_inf1', 'txt')]
        self.assertIn('Fertig', info)
        self.assertIn('Abgebrochen', self.panel.desired[('list', 't_inf2', 'txt')])
        self.assertIn('Seite 1 / 2 · 9', self.panel.desired[('list', 't_lpage', 'txt')])
        self.s.handle('list:next')
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"part4"')
        self.assertEqual(self.panel.desired[('list', 'b_row4', 'txt')], '""')      # 9 entries: 3 on page 2
        self.s.handle('list:next')                                               # wraps
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"benchy"')

    def test_tap_opens_the_job_page_and_back_returns(self):
        self.open()
        self.s.handle('list:row 1')
        settle()
        self.assertEqual(self.panel.current_page, 'job')
        self.assertEqual(self.s.job['file'], 'sub/benchy.gcode')
        self.s.handle('job:cancel')
        self.assertEqual(self.panel.current_page, 'list')

    def test_missing_file(self):
        self.open()
        self.s.handle('list:row 2')
        settle()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertIn('nicht mehr da', self.panel.desired[('confirm', 't_title', 'txt')])
        self.assertEqual(self.s.confirm_back, 'list')

    def test_empty_and_unavailable(self):
        self.s.mr.call = self.s.mr.__class__.call.__get__(self.s.mr)   # plain fake: no history component
        self.s.mr.fail.add('server.history.list')
        self.open()
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"Kein Verlauf in Moonraker"')
        self.assertEqual(self.panel.desired[('list', 't_lpage', 'txt')], '""')

    def test_back_goes_home(self):
        self.open()
        self.s.handle('list:back')
        self.assertEqual(self.panel.current_page, 'home')      # like the other pages of the menu (2026-12-26)


class Macros(Base):
    def test_list_skips_hidden_and_runs_after_asking(self):
        self.s.objects = ['gcode_macro PRINT_START', 'gcode_macro _HELPER', 'gcode_macro clean_nozzle', 'extruder']
        self.s.handle('list:macros')
        self.enter('list')
        settle()
        self.assertEqual(self.s.lst_items, ['clean_nozzle', 'PRINT_START'])
        self.assertEqual(self.panel.desired[('list', 'b_row2', 'txt')], '"PRINT_START"')
        self.s.handle('list:row 2')
        settle()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.s.handle('confirm:yes')
        settle()
        self.assertIn(('printer.gcode.script', {'script': 'PRINT_START'}), self.s.mr.calls)
        self.assertEqual(self.panel.current_page, 'console')

    def test_no_macros(self):
        self.s.objects = ['extruder']
        self.s.handle('list:macros')
        settle()
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"Keine Makros"')


class Power(Base):
    def open(self):
        self.s.handle('list:power')
        self.enter('list')
        settle()

    def test_rows(self):
        self.open()
        self.assertEqual(self.panel.desired[('list', 'b_row1', 'txt')], '"Klipper neu starten"')
        self.assertEqual(self.panel.desired[('list', 'b_row4', 'txt')], '"Herunterfahren"')

    def test_shutdown_asks_then_calls(self):
        self.open()
        self.s.handle('list:row 4')
        settle()
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertNotIn('machine.shutdown', self.methods())
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('machine.shutdown', self.methods())

    def test_reboot_refused_while_printing(self):
        self.s.state['print_stats'] = {'state': 'printing'}
        self.open()
        self.s.handle('list:row 3')
        settle()
        self.s.handle('confirm:yes')
        settle()
        self.assertNotIn('machine.reboot', self.methods())

    def test_klipper_restart_uses_the_console_question(self):
        self.open()
        self.s.handle('list:row 1')
        settle()
        self.s.handle('confirm:yes')
        settle()
        self.assertIn('printer.restart', self.methods())


class Numbers(Base):
    def type_value(self, page, what, text):
        self.enter(page)
        self.s.handle('num:%s %s' % (page, what))
        self.enter('kbd')
        self.enter(page)
        drain(self.panel)
        self.s.handle('%s:open' % page)
        cmds = drain(self.panel)
        getter = self.s._getters.pop(0).callback
        getter(text)
        return cmds

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_target_fields_show_the_targets(self):
        self.s.state.update({'extruder': {'temperature': 24.0, 'target': 215.0},
                             'heater_bed': {'temperature': 22.0, 'target': 0.0}})
        self.enter('temps')
        self.s.handle('temps:open')
        self.assertEqual(self.panel.desired[('temps', 't_nv', 'txt')], '"215°"')
        self.assertEqual(self.panel.desired[('temps', 't_bv', 'txt')], '"0°"')

    def test_nozzle_typed(self):
        cmds = self.type_value('temps', 'n', '230')
        self.assertIn('get temps.t_nv.txt', cmds)
        settle()
        self.assertIn('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=230', self.scripts())

    def test_bed_clamped(self):
        self.type_value('temps', 'b', '999')
        settle()
        self.assertTrue(any(s.startswith('SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=')
                            and not s.endswith('999') for s in self.scripts()))

    def test_closed_keyboard_changes_nothing(self):
        self.s.state['extruder'] = {'temperature': 24.0, 'target': 215.0}
        self.type_value('temps', 'n', '215°')
        settle()
        self.assertEqual(self.scripts(), [])

    def test_field_text_sent_again(self):
        self.s.state['extruder'] = {'temperature': 24.0, 'target': 215.0}
        self.enter('temps')
        self.s.handle('temps:open')
        self.type_value('temps', 'n', 'abc')
        self.assertIn('temps.t_nv.txt="215°"', drain(self.panel))

    def test_tune_speed_and_fan(self):
        self.type_value('tune', 'speed', '150')
        self.type_value('tune', 'fan', '50')
        settle()
        self.assertIn('M220 S150', self.scripts())
        self.assertIn('M106 S128', self.scripts())

    def test_other_page_open_forgets_it(self):
        self.s.handle('num:temps n')
        self.s.handle('move:open')
        self.assertIsNone(self.s.num_pending)
        self.assertEqual(self.s._getters, [])


class Fans(Base):
    def setUp(self):
        super().setUp()
        self.s.objects = ['fan', 'fan_generic chamber_fan', 'heater_fan hotend_fan', 'controller_fan board_fan',
                          'extruder']
        self.s.state.update({'fan': {'speed': 0.5}, 'fan_generic chamber_fan': {'speed': 0.0},
                             'heater_fan hotend_fan': {'speed': 1.0}, 'controller_fan board_fan': {'speed': 0.4}})

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_rows_and_auto_line(self):
        self.enter('fans')
        self.s.handle('fans:open')
        d = self.panel.desired
        self.assertEqual(d[('fans', 't_fn1', 'txt')], '"Bauteillüfter"')
        self.assertEqual(d[('fans', 't_fn2', 'txt')], '"Kammer"')
        self.assertEqual(d[('fans', 't_fv1', 'txt')], '"50 %"')
        self.assertEqual(d[('fans', 't_fn3', 'txt')], '""')
        self.assertIn('Hotend 100 %', d[('fans', 't_fauto', 'txt')])
        self.assertIn('Mainboard 40 %', d[('fans', 't_fauto', 'txt')])
        settle()
        self.assertIn('fill 72,300,720,116,%d' % self.s.colour('bg'), drain(self.panel))   # row 3 painted over

    def test_presets_and_typed(self):
        self.enter('fans')
        self.s.handle('fans:set 1 100')
        self.s.handle('fans:set 2 30')
        self.s.handle('fans:set 3 60')                 # no third fan: nothing
        self.s.handle('num:fans 1')
        self.s.handle('fans:open')
        self.s._getters.pop(0).callback('0')
        settle()
        self.assertEqual(self.scripts(), ['M106 S255', 'SET_FAN_SPEED FAN=chamber_fan SPEED=0.30', 'M107'])


class Privacy(Base):
    def test_bar_text_and_button(self):
        self.s.settings.set('privacy', True)
        self.enter('home')
        self.assertTrue(any(c.startswith('xstr 358,6,240,32') and 'Privatmodus aktiv' in c for c in drain(self.panel)))
        self.enter('printing')
        self.assertTrue(any(c.startswith('xstr 276,6,240,32') for c in drain(self.panel)))
        self.enter('system')
        self.assertIn('b_privacy.picc=b_privacy.picc2', drain(self.panel))

    def test_nothing_when_off(self):
        self.enter('home')
        self.assertFalse(any(c.startswith('xstr') for c in drain(self.panel)))


class ArcoFans(Base):
    """the Arco's own layout (read on the test printer): no [fan]; cooling_fan, fan_assist (output_pin, scale 255), Chamber_fan"""

    def setUp(self):
        super().setUp()
        self.s.objects = ['heater_fan Fan0', 'fan_generic cooling_fan', 'fan_generic Chamber_fan',
                          'output_pin fan_assist', 'temperature_fan board_fan', 'output_pin chamber_light']
        self.s.state.update({'fan_generic cooling_fan': {'speed': 0.6}, 'fan_generic Chamber_fan': {'speed': 0.0},
                             'output_pin fan_assist': {'value': 0.25}, 'heater_fan Fan0': {'speed': 1.0},
                             'temperature_fan board_fan': {'speed': 0.3}})
        mr, orig = self.s.mr, self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and 'configfile' in (params or {}).get('objects', {}):
                mr.calls.append((method, params))
                return {'status': {'configfile': {'settings': {'output_pin fan_assist': {'scale': 255.0}}}}}
            return await orig(method, params, timeout)
        mr.call = call

    def scripts(self):
        return [p['script'] for m, p in self.s.mr.calls if m == 'printer.gcode.script']

    def test_rows_part_aux_chamber(self):
        self.enter('fans')
        self.s.handle('fans:open')
        d = self.panel.desired
        self.assertEqual([d[('fans', 't_fn%d' % i, 'txt')] for i in (1, 2, 3)],
                         ['"Bauteillüfter"', '"Zusatzlüfter"', '"Kammer"'])
        self.assertEqual(d[('fans', 't_fv2', 'txt')], '"25 %"')
        self.assertIn('Hotend 100 %', d[('fans', 't_fauto', 'txt')])
        self.assertNotIn('chamber_light', str(self.s.fan_objects()))

    def test_set_each_kind(self):
        self.s.handle('fans:set 1 100')
        self.s.handle('fans:set 2 50')
        self.s.handle('fans:set 3 0')
        settle()
        self.assertEqual(sorted(self.scripts()), sorted(['SET_FAN_SPEED FAN=cooling_fan SPEED=1.00',
                                                         'SET_PIN PIN=fan_assist VALUE=127.5',
                                                         'SET_FAN_SPEED FAN=Chamber_fan SPEED=0.00']))

    def test_tune_reads_the_part_fan(self):
        self.enter('tune')
        self.s.handle('tune:open')
        self.assertEqual(self.panel.desired[('tune', 't_fanv', 'txt')], '"Lüfter  60 %"')


class ChamberSource(Base):
    def setUp(self):
        super().setUp()
        self.s.objects = ['temperature_sensor host', 'temperature_fan board_fan', 'extruder']
        mr, orig = self.s.mr, self.s.mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.query' and params and 'temperature_sensor host' in params['objects']:
                mr.calls.append((method, params))
                return {'status': {'temperature_sensor host': {'temperature': 48.2},
                                   'temperature_fan board_fan': {'temperature': 39.0}}}
            if method == 'server.sensors.list':
                mr.calls.append((method, params))
                return {'sensors': {'xfc': {'friendly_name': 'XFC 2.0',
                                            'values': {'temperature': 31.5, 'humidity': 40}}}}
            if method == 'printer.objects.list':
                return {'objects': self.s.objects}
            if method == 'printer.objects.subscribe':
                mr.calls.append((method, params))
                return {'status': {}}
            return await orig(method, params, timeout)
        mr.call = call

    def open(self):
        self.s.handle('home:chamber')
        self.enter('list')
        settle()

    def test_list_shows_all_sources(self):
        self.open()
        d = self.panel.desired
        self.assertEqual(d[('list', 't_ltitle', 'txt')], '"Kammer-Temperatur von \u2026"')
        self.assertTrue(d[('list', 'b_row1', 'txt')].startswith('"\u25cf Automatisch'))   # current choice marked
        self.assertIn('host', d[('list', 'b_row3', 'txt')])
        self.assertIn('48.2 \u00b0C', d[('list', 't_inf3', 'txt')])
        self.assertIn('XFC 2.0', d[('list', 'b_row5', 'txt')])
        self.assertIn('Moonraker', d[('list', 't_inf5', 'txt')])

    def test_pick_klipper_sensor(self):
        self.open()
        self.s.handle('list:row 4')                              # board_fan
        settle()
        self.assertEqual(self.s.settings.get('chamber_src'), 'temperature_fan board_fan')
        self.assertEqual(self.s.chamber, 'temperature_fan board_fan')
        subs = [q for m, q in self.s.mr.calls if m == 'printer.objects.subscribe'][-1]['objects']
        self.assertIn('temperature_fan board_fan', subs)
        self.assertEqual(self.panel.current_page, 'home')

    def test_pick_moonraker_sensor_is_polled(self):
        self.open()
        self.s.handle('list:row 5')
        settle()
        self.assertEqual(self.s.chamber, 'moonraker xfc')
        asyncio.get_event_loop().run_until_complete(self.s.poll_chamber())
        self.assertEqual(self.panel.desired[('home', 't_cham', 'txt')], '"32\u00b0"')

    def test_none_and_back(self):
        self.open()
        self.s.handle('list:row 2')
        settle()
        self.assertIsNone(self.s.chamber)
        self.open()
        self.s.handle('list:back')
        self.assertEqual(self.panel.current_page, 'home')


if __name__ == '__main__':
    unittest.main()
