# unbound_soak.py -- the bed heat soak of M190 as a wait that gives way to Cancel and Pause.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here.
#
# Why this exists (2026-11-30): M190 lets the bed settle for some minutes at its temperature before anything
# is homed or measured (_UNBOUND_BED_SOAK in unbound_macro.cfg). As a plain G4 that wait held the G-code lock
# for the whole time, and Cancel or Pause -- from Mainsail, the display or the console -- queued behind it:
# a cancel took effect up to six minutes after it was pressed. Klipper's own heat waits behave the same way,
# but they end when the heater is there; the soak adds minutes on top.
#
# _UNBOUND_SOAK_WAIT SECONDS=<s> TARGET=<C> waits in the reactor instead (like TEMPERATURE_WAIT) and ends
#   * when the bed has been within `tolerance` of TARGET for SECONDS in total (time out of range does not count),
#   * at once when a cancel, pause or restart is requested while it waits,
#   * after SECONDS + `give_up` seconds in all, if the bed cannot hold its temperature.
# printer.unbound_soak.waited then says how many seconds really counted, so the macro books only those.
#
# printer.unbound_soak.held / held_target (2026-12-01): how long the bed has been within `tolerance` of its
# current target without a break, and that target; M190 waits only for what is left of the soak. The macro tick
# in unbound_macro.cfg counts the same, but a delayed_gcode needs the G-code lock: a long command (a filament
# change, a heat wait) holds it for minutes, and the tick then ran once afterwards and booked 30 s. A reactor
# timer here runs regardless of the lock.
#
# How a request is seen while the lock is held: every script from outside -- Moonraker's gcode/script, the
# pause_resume/cancel and /pause endpoints, the display -- enters through gcode.run_script(), and blocks there
# on the lock. The method is wrapped on the instance (looked up per call by every caller) so the first word of
# each line is checked BEFORE it blocks; nothing else changes and the script runs as before once the wait ended.
#
# The switch in Mainsail (2026-12-03). Mainsail draws an [output_pin] as a switch, like the chamber light; the heat
# soak is a stored setting with no GPIO. This module registers the pin chip `unbound_soak`, whose one pin does
# nothing electrical: [output_pin heat_soak] pin: unbound_soak:switch in unbound_macro.cfg gives the switch, and a
# flip arrives here and runs _UNBOUND_HEAT_SOAK_SWITCH VALUE=0|1 (in its own reactor callback: set_digital is
# called from the motion queue). The macros keep the switch and the saved setting in step. Switching it OFF while
# a soak waits ends that wait too, like a cancel -- outside a print (a screw check, an M190 by hand) Mainsail and
# the display have no Cancel, and the soak held the G-code lock for minutes (2026-12-02).
#
# Config (unbound_macro.cfg):
#   [unbound_soak]
#   #tolerance: 2.0     # C around the target that counts as "at temperature"
#   #give_up: 600       # s on top of the soak time before the wait ends anyway
#   #switch: heat_soak  # the [output_pin] that uses unbound_soak:switch (its SET_PIN ... VALUE=0 ends a wait)

import logging

STOP_WORDS = ('CANCEL_PRINT', 'BASE_CANCEL_PRINT', 'PAUSE', 'BASE_PAUSE', 'M25', 'M524', 'SDCARD_RESET_FILE',
              'RESTART', 'FIRMWARE_RESTART', 'M112', 'TURN_OFF_HEATERS')
# The stop watch of one long macro (the Z offset test, no print job) has its own words (review 1.0.12): a stop, a
# pause, heaters off, a restart. Not M25 / M524 / SDCARD_RESET_FILE: they are about a print file, and Mainsail's
# "clear last job" sends SDCARD_RESET_FILE -- with the heat soak's words that click stopped the test. While the
# watch is on, a heat soak inside the macro hears these words too. Switching the bed off still stops (stop_word).
WATCH_WORDS = ('CANCEL_PRINT', 'BASE_CANCEL_PRINT', 'PAUSE', 'BASE_PAUSE', 'TURN_OFF_HEATERS', 'M112',
               'RESTART', 'FIRMWARE_RESTART')
SWITCHED_OFF = 'heat soak switched off'
BED_OFF = 'bed switched off'


def stop_word(script, switch='heat_soak', stop_words=STOP_WORDS):
    """the first command word of any line of a script that should end the wait, else None. Switching the soak off
    ends it too: UNBOUND_HEAT_SOAK ENABLE=0 (the display, the console) and SET_PIN PIN=<switch> VALUE=0 (Mainsail).
    So does switching the bed off (2026-12-14): TURN_OFF_HEATERS (a stop word), M140 / M190 with S0 or no S, and
    SET_HEATER_TEMPERATURE HEATER=heater_bed with TARGET=0 or none -- "Cool down" and a bed set to 0 waited behind
    the soak for up to ten minutes, and a print start then went on with the bed cold."""
    for line in str(script).split('\n'):
        words = line.split(';', 1)[0].split()
        if not words:
            continue
        cmd = words[0].upper()
        if cmd in stop_words:
            return cmd
        args = {}
        for w in words[1:]:
            k, _, v = w.partition('=')
            if not v and len(k) > 1 and k[0].isalpha() and cmd[:1] in 'GM' and cmd[1:].replace('.', '').isdigit():
                k, v = k[0], k[1:]               # M140 S0: the classic form, letter and value in one word
            args[k.upper()] = v
        if cmd == 'UNBOUND_HEAT_SOAK' and off(args.get('ENABLE')):
            return SWITCHED_OFF
        if cmd == 'SET_PIN' and args.get('PIN', '').lower() == switch.lower() and off(args.get('VALUE')):
            return SWITCHED_OFF
        if cmd in ('M140', 'M190') and off(args.get('S', '0')):
            return BED_OFF
        if cmd == 'SET_HEATER_TEMPERATURE' and args.get('HEATER', '').lower() == 'heater_bed' \
                and off(args.get('TARGET', '0')):
            return BED_OFF
    return None


def off(value):
    """'0', '0.0' and the like; a missing or unreadable value is not an off"""
    try:
        return value is not None and float(value) == 0.
    except ValueError:
        return False


try:                                    # Klipper's config error: a start refused with a sentence, not a trace
    from configfile import error as _ConfigError
except ImportError:                     # outside Klipper (the tests)
    _ConfigError = None

# An unknown method of a newer Klipper whose answer or effect matters: Klipper does not start, with a sentence. An
# AttributeError too, so a hasattr() of Klipper's still reads it as "not there".
StandInError = type('StandInError', (_ConfigError, AttributeError) if _ConfigError else (AttributeError,), {})


class Tolerant:
    """(2026-12-14) A newer Klipper may ask a pin or its MCU for a method these stand-ins do not have; the Klipper
    update button is usable, and [output_pin heat_soak] is in the kit's own unbound_macro.cfg, so every printer would
    stop at start with a Python error instead of a sentence.

    Review 1.0.12: only a call that configures (setup_*) is taken as doing nothing: its answer is not used, and
    nothing behind these pins is electrical; the klippy.log says once which one it was. Every other unknown method
    stops the start with a sentence -- taken as doing nothing, a register_flush_callback left every SET_PIN of the
    switch without an effect, unseen. The known methods are implemented below. Names with a leading underscore stay
    unknown, so Python's own lookups behave as before."""
    _told = set()

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        if not name.startswith('setup_'):
            raise StandInError(
                'unbound_soak: this Klipper asks the heat soak switch for %s.%s(), which it does not know. Update '
                'the Arco Unbound kit.' % (type(self).__name__, name))
        key = (type(self).__name__, name)
        if key not in Tolerant._told:
            Tolerant._told.add(key)
            logging.warning('unbound_soak: this Klipper asks %s.%s(), which the heat soak switch does not know - '
                            'a setup call, taken as doing nothing', type(self).__name__, name)
        return lambda *args, **kwargs: None


class SwitchMcu(Tolerant):
    """what output_pin's request queue asks of an MCU, for a pin that has none (min_schedule_time is its margin,
    max_nominal_duration bounds a pwm hold time; nothing here is electrical). What only the real MCU can answer
    goes to it (review 1.0.12): the flush callbacks of a request queue -- the queue hands a SET_PIN to the pin only
    from such a callback -- and the print time estimate. A callback that comes before the real MCU can be asked is
    kept and handed on at klippy:connect (connect())."""
    def __init__(self, printer=None):
        self.printer = printer
        self._pending = []

    def _real(self):
        if self.printer is None:
            return None
        try:
            return self.printer.lookup_object('mcu', None)
        except Exception:                       # noqa: BLE001 -- not there yet
            return None

    def min_schedule_time(self):
        return 0.100

    def max_nominal_duration(self):
        return 5.

    def register_flush_callback(self, callback):
        real = self._real()
        if real is not None and hasattr(real, 'register_flush_callback'):
            real.register_flush_callback(callback)
        else:
            self._pending.append(callback)

    def estimated_print_time(self, eventtime):
        real = self._real()
        if real is None:
            raise StandInError('unbound_soak: no main MCU to tell the print time - the heat soak switch needs one')
        return real.estimated_print_time(eventtime)

    def get_printer(self):
        return self.printer

    def connect(self):
        """klippy:connect: the flush callbacks that came before the real MCU could be asked go to it now"""
        if not self._pending:
            return
        real = self._real()
        if real is None or not hasattr(real, 'register_flush_callback'):
            raise StandInError('unbound_soak: the heat soak switch of this Klipper waits for MCU flushes, and the '
                               'main MCU takes none. Update the Arco Unbound kit.')
        pending, self._pending = self._pending, []
        for cb in pending:
            real.register_flush_callback(cb)


class SwitchPin(Tolerant):
    """everything [output_pin] asks of a pin, and nothing more: a change goes to UnboundSoak.switch_moved"""
    def __init__(self, owner, printer=None):
        self.owner = owner
        self.mcu = SwitchMcu(printer)
        self.value = 0.

    def get_mcu(self):
        return self.mcu

    def setup_max_duration(self, max_duration):
        pass

    def setup_start_value(self, start_value, shutdown_value):
        self.value = float(start_value)

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass

    def set_digital(self, print_time, value):
        self.owner.switch_moved(float(value))

    def set_pwm(self, print_time, value, cycle_time=None):
        self.owner.switch_moved(float(value))


class UnboundSoak:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.tolerance = config.getfloat('tolerance', 2., above=0.)
        self.give_up = config.getfloat('give_up', 600., minval=0.)
        self.gcode = self.printer.lookup_object('gcode')
        self.waiting = False
        self.stopped_by = None
        self.waited = 0.
        self.goal = 0                    # the soak being waited for, in s, and what of it counted so far: the
        self.counted = 0                 # display shows the rest (2026-11-30; it said "Homing" all the while)
        self.held_target = 0.            # the bed target the bed has been holding, and since when (reactor time)
        self.held_since = None
        self.heater = None
        self.switch = config.get('switch', 'heat_soak').strip()
        self.pin = None
        pins = self.printer.lookup_object('pins', None)
        if pins is not None:
            pins.register_chip('unbound_soak', self)
        # (2026-12-14) a stop watch for one long macro: see cmd_STOP_WATCH
        self.watching = False
        self.requested = None
        self.gcode.register_command('_UNBOUND_SOAK_WAIT', self.cmd_WAIT,
                                    desc='internal - let the bed settle at TARGET for SECONDS, ends on cancel/pause')
        self.gcode.register_command('_UNBOUND_STOP_WATCH', self.cmd_STOP_WATCH,
                                    desc='internal - ENABLE=1: note a cancel/pause sent while a long macro runs')
        self.gcode.register_command('_UNBOUND_STOPPABLE_WAIT', self.cmd_STOPPABLE_WAIT,
                                    desc='internal - wait SECONDS, or less when a cancel/pause is sent meanwhile')
        self.printer.register_event_handler('klippy:connect', self._connect)

    def _connect(self):
        if self.pin is not None:
            self.pin.mcu.connect()               # the switch's flush callbacks to the main MCU (review 1.0.12)
        inner = self.gcode.run_script

        def run_script(script):
            if (self.waiting and self.stopped_by is None) or (self.watching and self.requested is None):
                word = stop_word(script, self.switch, WATCH_WORDS if self.watching else STOP_WORDS)
                if word is not None:
                    if self.waiting and self.stopped_by is None:
                        self.stopped_by = word
                        logging.info('unbound_soak: %s requested - the heat soak ends now', word)
                    # switching the soak off ends a soak, not the macro around it
                    if self.watching and self.requested is None and word != SWITCHED_OFF:
                        self.requested = word
                        logging.info('unbound_soak: %s requested - the running macro stops at its next step', word)
            return inner(script)
        self.gcode.run_script = run_script
        self.reactor.register_timer(self._hold_tick, self.reactor.NOW)

    def setup_pin(self, pin_type, pin_params):
        """the pin chip: unbound_soak:switch, for [output_pin heat_soak]"""
        if pin_type not in ('digital_out', 'pwm') or pin_params.get('pin') != 'switch':
            raise self.printer.config_error("unbound_soak has one pin, 'switch', as an output_pin")
        if self.pin is None:
            self.pin = SwitchPin(self, self.printer)
        return self.pin

    def switch_moved(self, value):
        """the Mainsail switch changed (or the macros set it to follow the setting): let the macro decide, outside
        the motion queue"""
        if self.pin is None or value == self.pin.value:
            return
        self.pin.value = value
        self.reactor.register_callback(lambda et, v=value: self._run_switch(v))

    def _run_switch(self, value):
        try:
            self.gcode.run_script('_UNBOUND_HEAT_SOAK_SWITCH VALUE=%d' % (1 if value > 0 else 0))
        except Exception:                       # noqa: BLE001 -- a refused switch is no reason to stop Klipper
            logging.exception('unbound_soak: the heat soak switch could not be applied')

    def _hold_tick(self, eventtime):
        """every 2 s: is the bed at its target, and since when without a break (held / held_target)"""
        try:
            if self.heater is None:
                self.heater = self.bed_heater()
                if self.heater is None:
                    return self.reactor.NEVER
            temp, tgt = self.heater.get_temp(eventtime)
            if tgt >= 40. and abs(temp - tgt) <= self.tolerance:
                if self.held_since is None or abs(tgt - self.held_target) >= .5:
                    self.held_target, self.held_since = tgt, eventtime
            else:
                self.held_target, self.held_since = 0., None
        except Exception:                       # noqa: BLE001 -- never an internal error over a soak
            logging.exception('unbound_soak: the bed hold tick failed')
            self.held_target, self.held_since = 0., None
        return eventtime + 2.

    def held(self, eventtime):
        return int(eventtime - self.held_since) if self.held_since is not None else 0

    def cmd_WAIT(self, gcmd):
        seconds = gcmd.get_float('SECONDS', 0., minval=0.)
        target = gcmd.get_float('TARGET')
        # a stop already noted for the macro around this soak (the stop watch) ends it before it starts
        self.waited, self.stopped_by = 0., (self.requested if self.watching else None)
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        heater = self.bed_heater()
        if heater is None or seconds <= 0.:
            return
        toolhead = self.printer.lookup_object('toolhead')
        now = self.reactor.monotonic()
        start = last = now
        next_note = now + 60.
        counted = 0.
        self.goal, self.counted = int(seconds + .5), 0
        self.waiting = True
        try:
            while counted < seconds and self.stopped_by is None and not self.printer.is_shutdown():
                toolhead.get_last_move_time()
                now = self.reactor.pause(now + .5)
                temp, tgt = heater.get_temp(now)
                if abs(temp - target) <= self.tolerance and abs(tgt - target) < .5:
                    counted += now - last
                    self.counted = int(min(counted, seconds))
                last = now
                if now - start > seconds + self.give_up:
                    gcmd.respond_info('Heat soak: the bed did not hold %.0f C - going on without the rest' % target)
                    break
                if now >= next_note and counted < seconds:
                    rest = int(seconds - counted + .5)
                    gcmd.respond_info('Heat soak: %d min %d s more' % (rest // 60, rest % 60))
                    next_note += 60.
        except Exception:                       # noqa: BLE001
            # anything unexpected in here would be an "internal error": Klipper shuts down, mid print start (it
            # did, 2026-11-30, on a wrong heater lookup). A soak is not worth that: say so and go on without it.
            logging.exception('unbound_soak: the heat soak wait failed')
            gcmd.respond_info('Heat soak: skipped after an internal problem (see klippy.log)')
        finally:
            self.waiting = False
        self.waited = min(counted, seconds)
        if self.stopped_by is not None:
            gcmd.respond_info('Heat soak ended early: %s' % (self.stopped_by if ' ' in self.stopped_by
                                                              else self.stopped_by + ' requested'))

    # ── a stop for one long macro (2026-12-14) ─────────────────────────────────────────────────────────────────
    # UNBOUND_Z_OFFSET_TEST (AddOn.cfg) runs 10 to 20 minutes as ONE macro and holds the G-code lock all the while;
    # it is no print job, so there is nothing to cancel. A CANCEL_PRINT or PAUSE sent meanwhile queued behind it: it
    # ended at most the heat soak, and the test homed, measured and printed on. With the watch on, the same wrapped
    # run_script notes such a request (WATCH_WORDS and the bed switched off, not switching the soak off), and the macro
    # asks between its steps (printer.unbound_soak.stop_requested) and stops itself. The request still runs once the
    # macro is over, as before. ENABLE=1 arms the watch and forgets an old request, ENABLE=0 disarms it.
    def cmd_STOP_WATCH(self, gcmd):
        self.watching = bool(gcmd.get_int('ENABLE', 1))
        self.requested = None

    def cmd_STOPPABLE_WAIT(self, gcmd):
        """G4 that gives way: waits SECONDS in the reactor and ends early when the watch has noted a request (or one
        comes in while it waits, watch on or not)"""
        seconds = gcmd.get_float('SECONDS', 0., minval=0.)
        if self.printer.get_start_args().get('debugoutput') is not None or seconds <= 0.:
            return
        toolhead = self.printer.lookup_object('toolhead')
        was = self.watching
        if not was:
            self.watching, self.requested = True, None
        now = self.reactor.monotonic()
        end = now + seconds
        try:
            while now < end and self.requested is None and not self.printer.is_shutdown():
                toolhead.get_last_move_time()
                now = self.reactor.pause(min(now + .5, end))
        finally:
            word = self.requested
            if not was:
                self.watching, self.requested = False, None
        if word is not None:
            gcmd.respond_info('Wait ended early: %s' % (word if ' ' in word else word + ' requested'))

    def bed_heater(self):
        """the bed's Heater (the one with get_temp). printer.lookup_object('heater_bed') is the PrinterHeaterBed
        wrapper, which has no get_temp -- asking it shut Klipper down on the test printer (2026-11-30)."""
        try:
            return self.printer.lookup_object('heaters').lookup_heater('heater_bed')
        except Exception:                       # noqa: BLE001 -- no bed, or another Klipper: no soak
            logging.info('unbound_soak: no heater_bed - no heat soak')
            return None

    def get_status(self, eventtime):
        return {'waiting': self.waiting, 'goal': self.goal, 'counted': self.counted,
                'waited': round(self.waited, 1), 'stopped_by': self.stopped_by or '',
                'held': self.held(eventtime), 'held_target': self.held_target,
                'stop_requested': (self.requested or '') if self.watching else ''}


def load_config(config):
    return UnboundSoak(config)
