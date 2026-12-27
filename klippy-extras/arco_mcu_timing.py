# arco_mcu_timing.py — widen Klipper's MCU host-timing windows at RUNTIME instead of editing mcu.py.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here -- only three of its module-level values are
# reassigned at runtime, which is the whole point of the module.
#
# The UART toolhead MCU (MKS_THR / STM32F103) is sensitive to host-scheduling jitter; Klipper's stock
# timeouts can trip "MCU shutdown: Timer too close" during homing/probing under transient load. The
# three widened values below avoid that.
#
# Why this module exists at all: those values used to be sed'ed into klippy/mcu.py, a file Klipper
# TRACKS. That left the repo permanently dirty, and Moonraker refuses to update a dirty repo
# ("Update aborted, repo has been modified") -- so the printer could never take a Klipper update. This
# module sets the same values from klippy/extras/, which is untracked, leaving Klipper's tree pristine.
#
# Verified against the shipped Klipper (v0.13.0-699) before relying on it:
#   * mcu.RetryAsyncCommand.TIMEOUT_TIME / .RETRY_TIME are CLASS attributes, looked up per use, so
#     rebinding them affects instances created later as well as existing ones.
#   * mcu.TRSYNC_TIMEOUT is a module global read at call time (mcu.py: "expire_timeout =
#     TRSYNC_TIMEOUT"), not captured at import.
#   * No module does "from mcu import TRSYNC_TIMEOUT" -- everything does "import mcu", so there is no
#     second copy that would keep the stock value.
#
# The failure mode this guards against: if a future Klipper renames or moves any of these, a plain
# assignment would silently create a NEW unused attribute and the printer would quietly run with stock
# timings -- i.e. "Timer too close" during the next homing, with nothing pointing at the cause. So each
# target is checked to EXIST first. If one is missing, nothing is changed and Klipper starts with its own
# timings, and that is said out loud: a warning in klippy.log, in the console once Klipper is ready, and
# in the answer of ARCO_MCU_TIMING. (2026-12-14: it used to refuse the start. The section is in the kit's
# own unbound_macro.cfg since then, where the owner cannot switch it off, so a Klipper update without
# these names would have left the printer unable to start over a timing widening.)
#
# Config:
#   [arco_mcu_timing]
#   #timeout_time: 10.0     # mcu.RetryAsyncCommand.TIMEOUT_TIME  (stock 5.0)
#   #retry_time: 1.0        # mcu.RetryAsyncCommand.RETRY_TIME    (stock 0.500)
#   #trsync_timeout: 0.1    # mcu.TRSYNC_TIMEOUT                  (stock 0.025)

import logging
import mcu

DEFAULT_TIMEOUT_TIME = 10.0
DEFAULT_RETRY_TIME = 1.0
DEFAULT_TRSYNC_TIMEOUT = 0.1


class ArcoMcuTiming:
    def __init__(self, config):
        timeout_time = config.getfloat('timeout_time', DEFAULT_TIMEOUT_TIME, above=0.)
        retry_time = config.getfloat('retry_time', DEFAULT_RETRY_TIME, above=0.)
        trsync_timeout = config.getfloat('trsync_timeout', DEFAULT_TRSYNC_TIMEOUT, above=0.)

        # Check the targets exist BEFORE writing to them. Assigning to a name Klipper no longer uses
        # would succeed silently and leave the machine on stock timings.
        missing = []
        if not hasattr(mcu, 'TRSYNC_TIMEOUT'):
            missing.append('mcu.TRSYNC_TIMEOUT')
        retry_cls = getattr(mcu, 'RetryAsyncCommand', None)
        if retry_cls is None:
            missing.append('mcu.RetryAsyncCommand')
        else:
            for attr in ('TIMEOUT_TIME', 'RETRY_TIME'):
                if not hasattr(retry_cls, attr):
                    missing.append('mcu.RetryAsyncCommand.%s' % attr)
        printer = config.get_printer()
        self.printer = printer
        self.missing = missing
        self.warning = None
        gcode = printer.lookup_object('gcode')
        gcode.register_command('ARCO_MCU_TIMING', self.cmd_ARCO_MCU_TIMING,
                               desc=self.cmd_ARCO_MCU_TIMING_help)
        if missing:
            # Not a config error (2026-12-14): Klipper starts with its own timings and is told so.
            self.warning = (
                "arco_mcu_timing: this Klipper no longer defines %s. The MCU timing widening is NOT "
                "applied: Klipper runs with its own timings, and homing may stop with 'Timer too close'. "
                "Update the Arco Unbound kit." % ', '.join(missing))
            logging.warning(self.warning)
            try:
                printer.register_event_handler('klippy:ready', self._tell_console)
            except Exception:                    # noqa: BLE001 -- the log line above is written already
                logging.exception("arco_mcu_timing: could not arm the console warning")
            return

        mcu.TRSYNC_TIMEOUT = trsync_timeout
        retry_cls.TIMEOUT_TIME = timeout_time
        retry_cls.RETRY_TIME = retry_time

        # Read the values back through the same path Klipper will use, so the log proves what is
        # actually in effect rather than what we intended.
        logging.info(
            "arco_mcu_timing: TIMEOUT_TIME=%.3f RETRY_TIME=%.3f TRSYNC_TIMEOUT=%.4f (applied)",
            mcu.RetryAsyncCommand.TIMEOUT_TIME, mcu.RetryAsyncCommand.RETRY_TIME,
            mcu.TRSYNC_TIMEOUT)

    def _tell_console(self):
        """the warning in the console once Klipper is ready (Mainsail and Fluidd show a '!!' line as an error)"""
        try:
            self.printer.lookup_object('gcode').respond_raw('!! ' + self.warning)
        except Exception:                        # noqa: BLE001 -- never an error over a warning
            logging.exception("arco_mcu_timing: could not write the warning to the console")

    cmd_ARCO_MCU_TIMING_help = "Report the MCU host-timing values currently in effect"

    def cmd_ARCO_MCU_TIMING(self, gcmd):
        if self.missing:
            gcmd.respond_info("MCU host timing NOT widened. %s" % (self.warning,))
            return
        gcmd.respond_info(
            "MCU host timing in effect: TIMEOUT_TIME=%.3f s, RETRY_TIME=%.3f s, "
            "TRSYNC_TIMEOUT=%.4f s (Klipper's own: 5.0 / 0.500 / 0.0250)"
            % (mcu.RetryAsyncCommand.TIMEOUT_TIME, mcu.RetryAsyncCommand.RETRY_TIME,
               mcu.TRSYNC_TIMEOUT))


def preload_numpy():
    """Import numpy now, at config load, while nothing moves. Klipper imports it only when SHAPER_CALIBRATE
    starts (shaper_calibrate.ShaperCalibrate), which blocks the reactor for about a second on this board even
    with a warm cache -- and the display sends "G28\\nCALIBRATE_SHAPER_NEW" as one script, so the homing's last
    moves were still queued: "MCU 'mcu' shutdown: Timer too close" (test printer, 2026-11-16, Reactor busy 0.688 s).
    Once imported, the module is cached and the shaper start costs nothing."""
    try:
        import numpy  # noqa: F401
    except Exception as e:                       # no numpy: the shaper says so itself when it is run
        logging.info("arco_mcu_timing: numpy not preloaded (%s)", e)


def load_config(config):
    preload_numpy()
    return ArcoMcuTiming(config)
