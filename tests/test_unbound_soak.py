"""klippy-extras/unbound_soak.py with a fake Klipper: the heat soak counts only time at temperature, and a
cancel or pause that arrives through gcode.run_script() while it waits ends it at once (2026-11-30: as a G4 the
soak held the G-code lock and a cancel waited until it was over)."""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('unbound_soak',
                                              os.path.join(HERE, '..', 'klippy-extras', 'unbound_soak.py'))
soak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soak)


class Reactor:
    NOW, NEVER = 0., 9e99

    def __init__(self, printer):
        self.now = 1000.
        self.printer = printer
        self.timers = []

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        self.timers.append([callback, waketime])

    def run_until(self, until):
        """let the registered timers fire up to `until`, as the real reactor would"""
        while True:
            due = [t for t in self.timers if t[1] <= until]
            if not due:
                break
            t = min(due, key=lambda t: t[1])
            self.now = max(self.now, t[1])
            t[1] = t[0](self.now)
        self.now = until

    def pause(self, until):
        self.now = until
        self.printer.step(self.now)          # whatever happens "meanwhile" in the other greenlets
        return self.now


class Heater:
    def __init__(self):
        self.temp, self.target = 80., 80.

    def get_temp(self, eventtime):
        return self.temp, self.target


class BedWrapper:
    """like Klipper's PrinterHeaterBed: the object behind 'heater_bed' has no get_temp (2026-11-30: asking it shut
    Klipper down on the test printer)"""


class Heaters:
    def __init__(self, heater):
        self.heaters = {'heater_bed': heater}

    def lookup_heater(self, name):
        if name not in self.heaters:
            raise KeyError(name)
        return self.heaters[name]


class Toolhead:
    def get_last_move_time(self):
        return 0.


class GCode:
    def __init__(self):
        self.commands, self.ran = {}, []

    def register_command(self, name, func, desc=None):
        self.commands[name] = func

    def run_script(self, script):
        self.ran.append(script)


class Cmd:
    def __init__(self, **params):
        self.params, self.said = params, []

    def get_float(self, name, default=None, minval=None):
        return float(self.params.get(name, default))

    def respond_info(self, msg):
        self.said.append(msg)


class Printer:
    def __init__(self):
        self.reactor = Reactor(self)
        self.gcode, self.heater, self.events, self.during = GCode(), Heater(), {}, None
        self.objects = {'gcode': self.gcode, 'heater_bed': BedWrapper(), 'heaters': Heaters(self.heater),
                        'toolhead': Toolhead()}

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, name, cb):
        self.events[name] = cb

    def get_start_args(self):
        return {}

    def is_shutdown(self):
        return False

    def step(self, now):
        if self.during:
            self.during(now)


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def getfloat(self, name, default, **kw):
        return default

    def get(self, name, default=None):
        return default


class Pins:
    def __init__(self):
        self.chips = {}

    def register_chip(self, name, chip):
        self.chips[name] = chip


def make(pins=False):
    p = Printer()
    if pins:
        p.objects['pins'] = Pins()
        p.callbacks = []
        p.reactor.register_callback = p.callbacks.append
        p.config_error = ValueError
    s = soak.load_config(Config(p))
    p.events['klippy:connect']()
    return p, s


class UnboundSoak(unittest.TestCase):
    def test_full_soak_counts_the_seconds(self):
        p, s = make()
        cmd = Cmd(SECONDS=120, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertEqual(s.waited, 120.)
        self.assertEqual(s.get_status(0)['stopped_by'], '')
        self.assertEqual(p.reactor.now, 1120.)
        self.assertIn('Heat soak: 1 min 0 s more', cmd.said)       # a countdown on the console

    def test_a_cancel_ends_the_wait_at_once(self):
        p, s = make()
        p.during = lambda now: now >= 1030. and not p.gcode.ran and p.gcode.run_script('CANCEL_PRINT')
        cmd = Cmd(SECONDS=360, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertLess(p.reactor.now, 1031.)
        self.assertAlmostEqual(s.waited, 30., delta=1.)              # booked: only what really passed
        self.assertEqual(s.get_status(0)['stopped_by'], 'CANCEL_PRINT')
        self.assertEqual(p.gcode.ran, ['CANCEL_PRINT'])              # the script itself still runs
        self.assertIn('Heat soak ended early: CANCEL_PRINT requested', cmd.said)

    def test_pause_and_restart_end_it_too_other_commands_do_not(self):
        for script, ends in (('PAUSE', True), ('M25', True), ('FIRMWARE_RESTART', True), ('restart', True),
                             ('M117 hello', False), ('SET_FAN_SPEED FAN=x SPEED=1', False),
                             ('G1 X1\nCANCEL_PRINT', True)):
            p, s = make()
            p.during = lambda now, sc=script: now >= 1010. and not p.gcode.ran and p.gcode.run_script(sc)
            p.gcode.commands['_UNBOUND_SOAK_WAIT'](Cmd(SECONDS=60, TARGET=80))
            self.assertEqual(p.reactor.now < 1060., ends, script)

    def test_a_request_outside_a_wait_changes_nothing(self):
        p, s = make()
        p.gcode.run_script('CANCEL_PRINT')
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](Cmd(SECONDS=10, TARGET=80))
        self.assertEqual(s.waited, 10.)

    def test_time_off_temperature_does_not_count_and_it_gives_up(self):
        p, s = make()
        p.heater.temp = 70.
        p.during = lambda now: setattr(p.heater, 'temp', 80. if now >= 1100. else 70.)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](Cmd(SECONDS=60, TARGET=80))
        self.assertAlmostEqual(p.reactor.now, 1160., delta=1.)       # 100 s off, then 60 s counted (0.5 s steps)
        p, s = make()
        p.heater.temp = 60.                                          # never gets there
        cmd = Cmd(SECONDS=60, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertEqual(s.waited, 0.)
        self.assertLess(p.reactor.now, 1000. + 60 + 600 + 1)
        self.assertTrue(any('did not hold' in m for m in cmd.said))

    def test_no_bed_or_no_time_no_wait(self):
        p, s = make()
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](Cmd(SECONDS=0, TARGET=80))
        self.assertEqual(p.reactor.now, 1000.)
        p.objects['heaters'].heaters.clear()
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](Cmd(SECONDS=60, TARGET=80))
        self.assertEqual(p.reactor.now, 1000.)

    def test_held_counts_the_time_at_temperature_without_the_gcode_lock(self):
        """2026-12-01: the start loads and purges before the mesh; a change holds the G-code lock for minutes, so
        the time at temperature is counted by a reactor timer here, not by the macro tick"""
        p, s = make()
        p.heater.temp, p.heater.target = 30., 80.
        p.reactor.run_until(1100.)
        self.assertEqual(s.get_status(1100.)['held'], 0)              # still heating
        p.heater.temp = 79.
        p.reactor.run_until(1400.)
        st = s.get_status(1400.)
        self.assertAlmostEqual(st['held'], 300, delta=2)
        self.assertEqual(st['held_target'], 80.)
        p.heater.temp = 75.                                            # dropped out of the window: from zero
        p.reactor.run_until(1410.)
        self.assertEqual(s.get_status(1410.)['held'], 0)
        p.heater.temp, p.heater.target = 100., 100.                    # another target counts anew
        p.reactor.run_until(1420.)
        p.reactor.run_until(1500.)
        self.assertAlmostEqual(s.get_status(1500.)['held'], 80, delta=12)
        self.assertEqual(s.get_status(1500.)['held_target'], 100.)
        p.heater.target = 0.                                           # off
        p.reactor.run_until(1510.)
        self.assertEqual(s.get_status(1510.)['held'], 0)

    def test_held_never_raises_and_no_bed_stops_the_timer(self):
        p, s = make()
        def boom(eventtime):
            raise RuntimeError('sensor gone')
        p.heater.get_temp = boom
        p.reactor.run_until(1100.)                                     # logged, not raised
        self.assertEqual(s.get_status(1100.)['held'], 0)
        p, s = make()
        p.objects['heaters'].heaters.clear()
        p.reactor.run_until(1100.)
        self.assertEqual(p.reactor.timers[0][1], p.reactor.NEVER)

    def test_a_failure_inside_the_wait_never_raises(self):
        """an internal error in a command shuts Klipper down; the soak ends with a note instead"""
        p, s = make()
        def boom(eventtime):
            raise RuntimeError('sensor gone')
        p.heater.get_temp = boom
        cmd = Cmd(SECONDS=60, TARGET=80)
        p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
        self.assertFalse(s.get_status(0)['waiting'])
        self.assertTrue(any('internal problem' in m for m in cmd.said))

    def test_switching_it_off_ends_a_running_wait(self):
        """2026-12-02: outside a print (a screw check, an M190 by hand) neither Mainsail nor the display has a
        Cancel, and the soak held the G-code lock for minutes -- switching it off now ends the wait"""
        for script, ends in (('SET_PIN PIN=heat_soak VALUE=0', True), ('SET_PIN PIN=heat_soak VALUE=0.00', True),
                             ('UNBOUND_HEAT_SOAK ENABLE=0', True), ('unbound_heat_soak enable=0', True),
                             ('SET_PIN PIN=heat_soak VALUE=1', False), ('UNBOUND_HEAT_SOAK ENABLE=1', False),
                             ('UNBOUND_HEAT_SOAK', False), ('SET_PIN PIN=chamber_light VALUE=0', False),
                             ('SET_PIN PIN=heat_soak VALUE=x', False)):
            p, s = make()
            p.during = lambda now, sc=script: now >= 1010. and not p.gcode.ran and p.gcode.run_script(sc)
            cmd = Cmd(SECONDS=60, TARGET=80)
            p.gcode.commands['_UNBOUND_SOAK_WAIT'](cmd)
            self.assertEqual(p.reactor.now < 1060., ends, script)
            if ends:
                self.assertIn('Heat soak ended early: heat soak switched off', cmd.said)

    def test_the_mainsail_switch_is_a_pin_of_this_module(self):
        """2026-12-03: [output_pin heat_soak] pin: unbound_soak:switch -- a flip runs the switch macro, outside the
        motion queue, and only when the value really changed"""
        p, s = make(pins=True)
        self.assertIs(p.objects['pins'].chips['unbound_soak'], s)
        pin = s.setup_pin('digital_out', {'pin': 'switch'})
        self.assertIs(s.setup_pin('digital_out', {'pin': 'switch'}), pin)
        with self.assertRaises(ValueError):
            s.setup_pin('digital_out', {'pin': 'other'})
        with self.assertRaises(ValueError):
            s.setup_pin('endstop', {'pin': 'switch'})
        pin.setup_start_value(0., 0.)
        self.assertEqual(pin.get_mcu().min_schedule_time(), 0.1)
        pin.set_digital(1.0, 1)
        self.assertEqual(p.gcode.ran, [])                                # not from the motion queue itself
        self.assertEqual(len(p.callbacks), 1)
        p.callbacks.pop()(0.)
        self.assertEqual(p.gcode.ran, ['_UNBOUND_HEAT_SOAK_SWITCH VALUE=1'])
        pin.set_digital(2.0, 1)                                           # no change, nothing to do
        self.assertEqual(p.callbacks, [])
        pin.set_pwm(3.0, 0.)
        p.callbacks.pop()(0.)
        self.assertEqual(p.gcode.ran[-1], '_UNBOUND_HEAT_SOAK_SWITCH VALUE=0')

    def test_a_refused_switch_never_raises(self):
        p, s = make(pins=True)
        pin = s.setup_pin('digital_out', {'pin': 'switch'})
        def refuse(script):
            raise RuntimeError('UNBOUND_HEAT_SOAK: [save_variables] is missing')
        p.gcode.run_script = refuse
        s.gcode.run_script = refuse
        pin.set_digital(1.0, 1)
        p.callbacks.pop()(0.)                                             # logged, not raised


if __name__ == '__main__':
    unittest.main()
