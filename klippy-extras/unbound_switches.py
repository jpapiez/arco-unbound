# unbound_switches.py -- switches in Mainsail and Fluidd that keep their position across restarts.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here.
#
# Why this exists (2026-12-23): Mainsail and Fluidd draw an [output_pin] as a switch, like the chamber light. Some
# settings of the kit are nothing but on or off and have no GPIO. This module registers the pin chip
# `unbound_switches`; every pin name under it is one such switch, nothing electrical (the stand-ins of
# arco_virtual_pins.py). The position is kept in [save_variables] as unbound_<name> = 0 | 1 and put back after a
# restart; without a saved one the pin's `value:` counts. Macros read printer.unbound_switches.<name> (0 or 1).
#
# Config (unbound_macro.cfg):
#   [unbound_switches]             # before the [output_pin]s below
#   [output_pin wipe_after_print]
#   pin: unbound_switches:wipe_after_print     # the pin has the name of its section
#   value: 0

import logging
import re

from . import arco_virtual_pins


class UnboundSwitches:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.mcu = arco_virtual_pins.VirtualMcu(self.printer)
        self.pins = {}
        self.on = {}
        self.printer.lookup_object('pins').register_chip('unbound_switches', self)
        self.printer.register_event_handler('klippy:connect', self.mcu.connect)
        self.printer.register_event_handler('klippy:ready', self._ready)

    def setup_pin(self, pin_type, pin_params):
        name = str(pin_params.get('pin'))
        if pin_type not in ('digital_out', 'pwm') or not re.match(r'^[a-z][a-z0-9_]*$', name):
            raise self.printer.config_error(
                "unbound_switches: a switch is an output_pin with a plain lower-case name, not '%s'" % name)
        if name in self.pins:
            raise self.printer.config_error("unbound_switches: the switch '%s' is there twice" % name)
        self.pins[name] = arco_virtual_pins.VirtualPin(self, name)
        return self.pins[name]

    def _store(self):
        return self.printer.lookup_object('save_variables', None)

    def _ready(self):
        """the saved position counts at once; the switch itself is moved a moment later, as SET_PIN needs Klipper up"""
        saved = getattr(self._store(), 'allVariables', {})
        for name, pin in self.pins.items():
            value = saved.get('unbound_' + name, pin.value)
            self.on[name] = str(value).strip() not in ('0', '0.0', 'False')
            if self.on[name] != bool(pin.value):
                self.reactor.register_callback(lambda et, n=name: self._follow(n), self.reactor.monotonic() + 2.)

    def _follow(self, name):
        self._run('SET_PIN PIN=%s VALUE=%d' % (name, self.on[name]))

    def notify(self, name, value):
        """a switch moved (VirtualPin). Called from the motion queue: the G-code runs in a callback of its own"""
        self.reactor.register_callback(lambda et, n=name, on=bool(value): self._switched(n, on))

    def _switched(self, name, on):
        if on == self.on.get(name):
            return                         # it only followed the saved position
        self.on[name] = on
        kept = self._store() is not None
        if kept:
            self._run('SAVE_VARIABLE VARIABLE=unbound_%s VALUE=%d' % (name, on))
        self.gcode.respond_info('%s: %s%s' % (
            name.replace('_', ' ').capitalize(), 'on' if on else 'off',
            '' if kept else ' (until the next restart: [save_variables] is missing)'))

    def _run(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:                  # noqa: BLE001 -- a refused switch is no reason to stop Klipper
            logging.exception('unbound_switches: %s failed', script)

    def get_status(self, eventtime=None):
        return dict((name, int(self.on.get(name, bool(pin.value)))) for name, pin in self.pins.items())


def load_config(config):
    return UnboundSwitches(config)
