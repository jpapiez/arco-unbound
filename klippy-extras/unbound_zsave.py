# unbound_zsave.py -- "save Z offset" from Mainsail or Fluidd goes to [probe] z_offset, not to the Z endstop.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here.
#
# Why this exists (2026-12-03). The Z-offset panel of Mainsail (and Fluidd) babysteps with
# SET_GCODE_OFFSET Z_ADJUST and saves with Z_OFFSET_APPLY_ENDSTOP whenever Z homes on a plain endstop pin,
# Z_OFFSET_APPLY_PROBE only when it homes on probe:z_virtual_endstop. Here Z homes on the raw pin, and that
# pin IS the probe: the nozzle touches the bed for homing and for every mesh point alike. A shifted
# position_endstop shifts the homed Z and every probed mesh point by the same amount, and the mesh measured
# at the start of each print takes it straight back out -- the saved value does nothing to a print. Seen once:
# a save of +0.11 landed in [stepper_z] position_endstop (-0.110), the display still showed the old
# offset, and the next print would have come out where the last one was too close.
# Klipper's SAVE_CONFIG also comments out the position_endstop line in printer.cfg; removing the autosave
# entry later without restoring that line leaves a config Klipper refuses.
#
# What it does: at klippy:connect, if [probe] exists and [stepper_z] homes on the probe's own pin, the
# command Z_OFFSET_APPLY_ENDSTOP is replaced by one that says why and runs Z_OFFSET_APPLY_PROBE. That is
# the same value the display saves (stored z_offset minus the babystep), so the panel button and the
# display agree. On any other setup (a separate Z switch, a probe on z_virtual_endstop, a delta)
# Klipper's own command stays as it is.
#
# Config (unbound_macro.cfg):
#   [unbound_zsave]

#
# Z_ENDSTOP_CALIBRATE (2026-12-14) does the same damage from the console: its ACCEPT and SAVE_CONFIG write a
# position_endstop the next mesh cancels, and comment out the template's line. On the same setup it is replaced by
# a refusal that points to the Z offset tools of the kit, which save to [probe] z_offset.
#
# Both replacements take the command away with register_command(name, None), which hands back Klipper's handler.
# Should a newer Klipper do that differently (the update button is usable), the command stays Klipper's own and
# the klippy.log says why -- never a failed start over a convenience.

import logging

CMD = 'Z_OFFSET_APPLY_ENDSTOP'
CAL = 'Z_ENDSTOP_CALIBRATE'


def pin_name(pin):
    """a pin as written in the config, without pull-up / invert marks and spaces, for comparing two of them"""
    if not pin:
        return ''
    name = ''.join(str(pin).split()).lower()
    return name.lstrip('^~!')


class UnboundZSave:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.same_pin = False
        if config.has_section('probe') and config.has_section('stepper_z'):
            probe_pin = config.getsection('probe').get('pin', None, note_valid=False)
            z_pin = config.getsection('stepper_z').get('endstop_pin', None, note_valid=False)
            self.same_pin = bool(pin_name(probe_pin)) and pin_name(probe_pin) == pin_name(z_pin)
        self.active = False
        self.cal_refused = False
        self.printer.register_event_handler('klippy:connect', self._connect)

    def _replace(self, gcode, name, func, desc):
        """put func in place of Klipper's command `name`; False when there is none or it cannot be taken"""
        try:
            if gcode.register_command(name, None) is None:
                return False              # Klipper did not register it (no position_endstop): nothing to redirect
            gcode.register_command(name, func, desc=desc)
            return True
        except Exception:                 # noqa: BLE001 -- another Klipper: its own command stays
            logging.exception('unbound_zsave: could not take over %s - Klipper\'s own command stays', name)
            return False

    def _connect(self):
        if not self.same_pin or self.printer.lookup_object('probe', None) is None:
            return
        gcode = self.printer.lookup_object('gcode')
        if self._replace(gcode, CMD, self.cmd_apply, self.cmd_apply_help):
            self.active = True
            logging.info('unbound_zsave: %s now saves to [probe] z_offset', CMD)
        if self._replace(gcode, CAL, self.cmd_calibrate, self.cmd_calibrate_help):
            self.cal_refused = True
            logging.info('unbound_zsave: %s points to the Z offset tools of the kit', CAL)

    cmd_calibrate_help = "Not on this printer: Z homes on the probe's pin - use the Z offset card of the display"

    def cmd_calibrate(self, gcmd):
        raise gcmd.error(
            "Z_ENDSTOP_CALIBRATE is not used on this printer: Z homes on the probe's own pin, and the mesh of each "
            "print would cancel a shifted endstop. Set the Z offset on the display, page Calibrate, or with "
            "UNBOUND_Z_OFFSET_TEST (printed test, experimental) - they save to [probe] z_offset.")

    cmd_apply_help = "Save the Z offset babystep to [probe] z_offset (Z homes on the probe's pin)"

    def cmd_apply(self, gcmd):
        gcmd.respond_info("Z homes on the probe's own pin here, and the mesh of each print would cancel a "
                          "shifted endstop - saving to [probe] z_offset instead (Z_OFFSET_APPLY_PROBE).")
        self.printer.lookup_object('gcode').run_script_from_command('Z_OFFSET_APPLY_PROBE')

    def get_status(self, eventtime=None):
        return {'active': self.active, 'endstop_calibrate_refused': self.cal_refused}


def load_config(config):
    return UnboundZSave(config)
