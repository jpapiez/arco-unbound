# arco_ams/motion.py -- Arco Unbound
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE).
#
# Stage "motion": the commands that move filament. The wire side (tokens, the AMS's answers, the console
# markers callers read) follows the sequence measured 2026-11-06 exactly. The toolhead side is
# our own and short:
#
#   * The cut happens at fila_cut_x_pos / fila_cut_y_pos (319 / 260). A first idea --
#     cutting on the chute's line at the back -- drove the head into the back-right corner on the test printer
#     (2026-11-07, X312 Y322: no room there). The ways between print, cutter and chute go via the
#     waiting point (g_wait_pause_x / g_bottom_print_y, 140 / 295), never diagonally through the back corner.
#     After the wipe the head leaves the back row straight to the front, then goes back (2026-12-23).
#   * The nozzle heats for the purge while the head travels and cuts, not afterwards.
#   * ONE purge: prime + the slicer's flush, one cooling, one kick-off (the colour_purge measurement:
#     10-14 s less per change), then the wipe on the gantry wiper.
#   * No PG macros: every move is written here, so the change does not depend on the macro file.
#
# Positions come from save_variables when they were set with ARCO_AMS_SET_CUT /
# ARCO_AMS_SET_PURGE, else from the config ([arco_ams] fila_cut_x_pos, GLOBAL_PARAM g_spitting_start_x /
# g_bottom_y / g_wipemouth_start_x), else from the values measured on the test printer.
#
# All waits are reactor pauses inside the G-code command, never sleeps: the printer keeps running.
import contextlib
import logging

from . import state

log = logging.getLogger('arco_ams')

RETRACT_WAIT = 6.8         # s the AMS needs after G<old> before the next feed (measured 6.8 s)
PARK_WAIT = 6.0            # s for the frames after AP before the rollback / retract-all (measured 5.8 s)
REPLY_TIMEOUT = 2.0        # s for the AMS's answer to a token (measured 0.1-0.3 s)
CUT_VERIFY = 5.0           # s after cut + park before the toolhead sensor must be clear
# (2026-12-14) a colour change presses the cutter this often before it gives up: a cut that was only just not
# through paused the print until someone came to RESUME it, and that RESUME did nothing but press once more
CUT_TRIES = 2
CHUTE_STROKE = 15.0        # mm right of the purge point where the route enters the back row (g_spitting_start_x + 15)
ROLLBACK_TIMEOUT = 90.0   # s for B<n> / CL to finish: answered at once, done ~50 s later with a pushed frame
ROLLBACK_SETTLE = 3.0      # s without a new frame after that one before the AMS counts as idle

# values measured on the test printer (GLOBAL_PARAM)
DEFAULTS = {'cut_x': 319., 'cut_y': 260., 'purge_x': 123., 'purge_y': 322., 'wipe_x': 140., 'wait_x': 140.,
            'wait_y': 295., 'out_y': 300.}


MIN_EXTRUDE_TEMP = 170          # Klipper's default min_extrude_temp; Motion.min_extrude reads the configured one
PURGE_RETRACT = 2.             # mm every purge ends retracted by (purge(): the clean break at the kick)
FEED_PHASE_MIN = 10.           # mm at least drawn inside a feed phase (EBLOCKCHECK .. EBLOCKEND): opened and closed
                               # with nothing drawn the AMS answers +PAUSE:c (2026-11-16); 10 mm fed along (2026-11-22)
WIPE_ACCEL = 20000             # mm/s^2 at most on the wiper, as in _UNBOUND_WIPE
# +PAUSE:e / +PAUSE:f: the AMS is too warm to print (ArcoAms._hot_begin). The field after the code is no slot then
# (+PAUSE:f,0), so such a push is never "about another channel".
HOT_CODES = ('e', 'f')
# (2026-12-01) filament in the toolhead whose slot nobody knows (first start with filament in the head, a load past
# the AMS, a cut that failed without a slot on record). Kept apart from None ("nothing loaded"): with None a change
# skipped the cut and the per-slot retract and fed a new slot into a head that still held filament -- a jam. Saved as
# arco_ams_loaded = -1. While the toolhead sensor sees that filament every load and change refuses (Motion.known_head).
UNKNOWN = -1
UNKNOWN_TEXT = ('filament from an unknown slot is in the toolhead - unload it by hand (or unload all: P2 A2), or '
                'tell arco_ams which slot it is: ARCO_AMS_SET_LOADED SLOT=<n>')


def pause_concerns(pause, chan):
    """
    Does a +PAUSE (code, slot) concern a sequence that feeds slot `chan`? Yes when it names that slot, names none
    (-1, None), says the AMS is too warm, or no slot is given. One about another slot is not this feed's problem: the
    AMS sends +PAUSE:7,<ch> ("buffer full") a minute after a load when nothing draws filament, and at idle that lands
    in the NEXT sequence. The one filter for wait_filament, the look after a colour change and the look after a refeed.
    """
    if chan is None or str(pause[0]) in HOT_CODES:
        return True
    return pause[1] in (chan, -1, None)


class MotionError(Exception):
    """
    A sequence that cannot go on. key names the kind of failure for the display, which shows its own translated
    sentence for it (ArcoAms.get_status: fail_key, fail_slot, fail_code) -- the English text here goes to the
    console. Keys: no_answer, port, ams_pause (code = the AMS's own code), no_feed, cut, unknown_slot, no_filament,
    cold, slot_empty, not_homed; 'other' for everything without a sentence of its own.
    """

    def __init__(self, text, key='other', slot=None, code=None):
        Exception.__init__(self, text)
        self.key, self.slot, self.code = key, slot, code


class Motion(object):
    def __init__(self, ams, config):
        self.ams = ams
        self.printer = ams.printer
        self.reactor = ams.reactor
        self.gcode = ams.gcode
        self.cut_macro = config.get('cut_macro', 'UNBOUND_AMS_CUT')
        self.feed_timeout = ams.vendor.get('wait_timeout') or 60.
        self.catch_gcode = config.get('catch_gcode', 'G1 E5 F150')   # pushed while the AMS feeds
        self.catch_interval = config.getfloat('catch_interval', 3.3, above=0.5)
        self.retract_wait = config.getfloat('retract_wait', RETRACT_WAIT, minval=0.)
        self.park_wait = config.getfloat('park_wait', PARK_WAIT, minval=0.)
        self.travel_f = config.getfloat('travel_speed', 200., above=10.) * 60.
        self.hop = config.getfloat('change_z_hop', 1., minval=0., maxval=10.)
        self.prime = config.getfloat('prime_length', 60., minval=0.)       # gears -> nozzle
        self.first_load = config.getfloat('first_load_purge', 80., minval=0.)
        self.portion = config.getfloat('purge_portion', 140., above=10.)   # for reference: an end purge of 135 mm in one go
        self.purge_f = config.getfloat('purge_speed', 250., above=10.)
        self.cool_ms = config.getint('purge_cool_ms', 5000, minval=0)
        self.purge_temp_add = config.getfloat('purge_temp_offset', 20., minval=0.)   # +20 C
        self.purge_temp_max = config.getfloat('purge_temp_max', 250., minval=150.)   # cap
        # load / unload by hand: 10 C above the filament's processing temperature (2026-11-16). The
        # display asks for the material and sends S<temp>; the console falls back to the set target + 10.
        self.manual_temp_add = config.getfloat('manual_temp_offset', 10., minval=0.)
        self.manual_temp_max = config.getfloat('manual_temp_max', 300., minval=150.)
        # ARCO_AMS_PARK: how far the extruder pushes the cut piece into the chute (not measured: the gears hold it
        # only until its end passes them)
        self.park_push = config.getfloat('park_push', 20., minval=0., maxval=100.)
        self.wipe_len = config.getfloat('wipe_length', 60., above=0.)
        self.wipe_strokes = config.getint('wipe_strokes', 4, minval=0, maxval=10)
        # RESUME after the nozzle was heated back: this much at the chute, then a wipe (resume_prime). 0 = off.
        # 8 mm stays inside the slack an unfed extruder has (about 10 mm, extrude_fed).
        self.resume_purge = config.getfloat('resume_purge', 8., minval=0., maxval=50.)
        # mm at the chute when a print starts with its slot already in the head (start_prime); at least
        # FEED_PHASE_MIN are pushed whatever is set here
        self.start_purge = config.getfloat('start_purge', 30., minval=0., maxval=200.)
        self.start_primed = False      # done for this job (ArcoAms._z_tick clears it when no job runs)
        self.work_mode_due = False     # a sequence by hand sent the AMS to rest in a paused print (end_manual)
        self._loaded = None           # wire channel (1..) in the toolhead, None = none, UNKNOWN = a slot not known
        # (2026-12-01) restore_loaded found nothing saved but had no sensor reading yet: decided on the first one
        self.restore_pending = False
        self.pause_temp = None        # the nozzle target when the filament watch paused the print (refeed)
        self.failed_state = None      # after a change that failed: the saved G-code state with the print's position
        # (slot, flush, temp) of a change in a print that failed before its new filament was in: RESUME runs it again
        # first (ArcoAms._change_again). None: nothing owed. ArcoAms._z_tick forgets it when the job is over.
        self.pending_change = None
        self.before_cut = None        # what was loaded when the cutter moved (a cut that failed puts it back)
        self.bucket = 1               # purge size from P10 S<n>, used when no ARCO_AMS_PREPARE came
        self.next_flush = None        # from ARCO_AMS_PREPARE FLUSH= (slicer's flush length, mm)
        self.next_temp = None         # from ARCO_AMS_PREPARE TEMP= (incoming filament)
        self.busy = False
        self.ams_moving = None        # what the AMS is still doing on its own after an answered token
        self.feeding = None           # the slot the AMS feeds for a macro (ARCO_AMS_FEED), None = it does not
        self.feed_lost = None         # the code of a +PAUSE that came while it fed for a macro (ArcoAms._on_report)
        self.feed_phase = False       # EBLOCKCHECK sent for it and EBLOCKEND not yet
        self.work_units = set()       # units (0-based) that took MC / MA and no M0 since

    # -- the loaded channel survives restarts (save_variables arco_ams_loaded, 0 = none) ----------------------
    # Without it, a restart forgot that channel 1 was in the head; the next change cut it but could not send
    # G1 (the per-channel retract), filament 1 stayed in the shared path and channel 2 never got through
    # (test printer, 2026-11-07: the AMS answered +PAUSE:7, buffer full).
    @property
    def loaded(self):
        return self._loaded

    @loaded.setter
    def loaded(self, chan):
        self.restore_pending = False          # set on purpose: the first sensor reading no longer decides it
        if chan == self._loaded:
            return
        self._loaded = chan
        if self.printer.lookup_object('save_variables', None) is not None:
            self.run('SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=%d' % (chan or 0))

    @property
    def slot(self):
        """the slot in the head when it is known, else None (nothing loaded or UNKNOWN)"""
        return self._loaded if self._loaded is not None and self._loaded > 0 else None

    def restore_loaded(self):
        """
        At the start (2026-12-01): -1 = UNKNOWN; a slot = that slot; 0 or nothing saved = none, unless the toolhead
        sensor sees filament -- then its slot is not known (a fresh install with filament in the head, a restored
        variables.cfg). With no sensor reading yet the first one decides (restore_check).
        """
        try:
            v = int(float(self.saved().get('arco_ams_loaded') or 0))
        except (TypeError, ValueError):
            v = 0
        self.restore_pending = False
        if v == UNKNOWN:
            self._loaded = UNKNOWN
        elif v > 0:
            self._loaded = v
        else:
            self._loaded = None
            self.restore_pending = True
            self.restore_check()

    def restore_check(self):
        """
        The sensor part of restore_loaded, once the sensor has a reading. Only kept in memory: this may run in a timer,
        where no G-code runs directly; the -1 is saved through a reactor callback. At the next start the sensor
        decides again anyway. True while still waiting for a reading.
        """
        if not self.restore_pending:
            return False
        present = self.ams.sensor.present
        if present is None:
            return True
        self.restore_pending = False
        if self._loaded is None and present:
            self._loaded = UNKNOWN
            log.info('arco_ams: filament in the toolhead at the start and no slot on record - slot unknown')
            self.gcode.respond_info('arco_ams: the toolhead holds filament and no slot is on record for it - '
                                    'ARCO_AMS_SET_LOADED SLOT=<n> names it, or unload it by hand')
            if self.printer.lookup_object('save_variables', None) is not None:
                self.ams._run_later('SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=%d' % UNKNOWN)
        return False

    def forget_loaded(self):
        """
        (2026-12-14) nothing loaded, from a timer (ArcoAms._forget_lost_slot): no G-code may run there directly, so
        the 0 is saved through a reactor callback, as restore_check saves its -1
        """
        self._loaded = None
        self.restore_pending = False
        if self.printer.lookup_object('save_variables', None) is not None:
            self.ams._run_later('SAVE_VARIABLE VARIABLE=arco_ams_loaded VALUE=0')

    def known_head(self):
        """
        In front of every load and change (2026-12-01): refuses while the head holds filament of an unknown slot,
        before anything moves -- the change would skip the cut and the retract of that slot and feed into a full
        path. Nothing on record while the sensor sees filament counts as UNKNOWN too (filament pushed in by hand, a
        failure that lost the slot). UNKNOWN with an empty head is "nothing loaded" again. A sensor without a
        reading cannot clear UNKNOWN: refused.
        """
        self.restore_check()
        present = self.ams.sensor.present
        if self._loaded is None and present:
            self.loaded = UNKNOWN
        if self._loaded != UNKNOWN:
            return
        if present is False:
            self.say('arco_ams: the toolhead is empty - the filament of the unknown slot is gone, nothing is loaded')
            self.loaded = None
            return
        raise MotionError(UNKNOWN_TEXT, key='unknown_slot')

    def track_after_failure(self):
        """
        A sequence that cuts failed (2026-12-01). Between the cut and the check that the strand left the head the
        driver held "nothing loaded" while the strand above the cut still hung at the sensor -- a retract or an AP that
        went unanswered left it there, and the next change fed a new slot into it. A strand still seen is the slot
        that was cut (before_cut, as wait_clear does it), or UNKNOWN when none was on record.
        """
        before, self.before_cut = self.before_cut, None
        if self._loaded is not None or not self.ams.sensor.present:
            return
        try:
            self.loaded = before if before is not None else UNKNOWN
        except Exception as e:           # noqa: BLE001 -- the failure that led here is the one to report
            log.warning('arco_ams: saving the loaded slot after the failure: %s', e)

    # -- small helpers -----------------------------------------------------------------------------------
    def say(self, text):
        self.gcode.respond_raw(text)

    def run(self, script):
        self.gcode.run_script_from_command(script)

    def quietly(self, script, what):
        """a clean-up step: run it, and only log when it fails -- the failure that led here is the one to report"""
        try:
            self.run(script)
        except Exception as e:           # noqa: BLE001
            log.warning('arco_ams: restoring %s: %s', what, e)

    def wait_moves(self):
        self.printer.lookup_object('toolhead').wait_moves()

    def has_macro(self, name):
        return self.printer.lookup_object('gcode_macro %s' % name, None) is not None

    def status(self, name):
        obj = self.printer.lookup_object(name, None)
        return obj.get_status(self.reactor.monotonic()) if obj is not None else {}

    def homed(self):
        return 'xyz' in (self.status('toolhead').get('homed_axes') or '')

    def printing(self):
        return self.status('print_stats').get('state') in ('printing', 'paused')

    def min_extrude(self):
        """
        (2026-12-14) Klipper's min_extrude_temp as [extruder] sets it (configfile settings), MIN_EXTRUDE_TEMP when it
        cannot be read. The checks used the fixed 170: with a higher value in printer.cfg a change passed at 175 C and
        Klipper refused its opening retract ("Extrude below minimum temp"), with a lower one a change Klipper allowed
        was refused.
        """
        try:
            v = self.status('configfile').get('settings', {}).get('extruder', {}).get('min_extrude_temp')
            return float(v) if v is not None else float(MIN_EXTRUDE_TEMP)
        except (AttributeError, TypeError, ValueError):
            return float(MIN_EXTRUDE_TEMP)

    def hot_floor(self):
        """the lowest nozzle target that counts as a print temperature (a target below it counts as off): never below
        MIN_EXTRUDE_TEMP, and never below what Klipper extrudes at (min_extrude)"""
        return max(self.min_extrude(), float(MIN_EXTRUDE_TEMP))

    def too_cold(self, t):
        """the MotionError for a nozzle at t C that Klipper would not let extrude; None when it is hot enough (or no
        reading)"""
        floor = self.min_extrude()
        if t is not None and t < floor:
            return MotionError('the nozzle is at %.0f C - heat it to %d C first' % (t, round(floor)), key='cold')
        return None

    def running(self):
        """a print is running right now (not paused): nothing by hand may cut or pull its filament"""
        return self.status('print_stats').get('state') == 'printing'

    def pause(self, seconds):
        now = self.reactor.monotonic()
        end = now + seconds
        while now < end:
            now = self.reactor.pause(min(end, now + 0.1))

    # -- positions -----------------------------------------------------------------------------------------
    def saved(self):
        sv = self.printer.lookup_object('save_variables', None)
        return getattr(sv, 'allVariables', {}) if sv is not None else {}

    def global_param(self, key):
        return self.status('gcode_macro GLOBAL_PARAM').get(key)

    def positions(self):
        """{cut_x, cut_y, purge_x, purge_y, wipe_x, wait_x, wait_y, out_y} and where each value came from"""
        sv = self.saved()
        out, src = {}, {}
        for key, saved_key, fallback in (
                ('cut_x', 'arco_cut_x', self.ams.vendor.get('fila_cut_x_pos')),
                ('cut_y', 'arco_cut_y', self.ams.vendor.get('fila_cut_y_pos')),
                ('purge_x', 'arco_purge_x', self.global_param('g_spitting_start_x')),
                ('purge_y', 'arco_purge_y', self.global_param('g_bottom_y')),
                ('wipe_x', 'arco_wipe_x', self.global_param('g_wipemouth_start_x')),
                ('wait_x', 'arco_wait_x', self.global_param('g_wait_pause_x')),
                ('wait_y', 'arco_wait_y', self.global_param('g_bottom_print_y')),
                ('out_y', 'arco_out_y', self.global_param('g_wipe_out_y'))):
            if saved_key in sv:
                out[key], src[key] = float(sv[saved_key]), 'saved'
            elif fallback is not None:
                out[key], src[key] = float(fallback), 'config'
            else:
                out[key], src[key] = DEFAULTS[key], 'default'
        return out, src

    # -- the wire ------------------------------------------------------------------------------------------
    # Every token goes to ONE unit's port. Sequences name slots the way the host counts them (1..4 on unit 1,
    # 5..8 on unit 2, ArcoAms.route); slot_token() turns that into the unit and the channel number for its port.
    # Tokens without a slot (MC, MA, AP, CL, RD, M0, AT+EBLOCKCHECK / END) go to the unit of the slot the step
    # is about. With one unit every token goes to unit 1 with the slot's own number, as before.
    def token(self, token, wait_reply=True, unit=0, slot=None):
        """put a token on the port of `unit` (0-based) and, if it is answered, wait for that answer"""
        name = self.ams.unit_name(unit, slot)
        if wait_reply:
            reply = self.ams.send_wait(token, REPLY_TIMEOUT, unit)
            if reply is None:
                log.warning('arco_ams: %s%s -> no answer', token, '' if unit == 0 else ' (unit %d)' % (unit + 1))
                raise MotionError('%s did not answer %s' % (name, token), key='no_answer')
            log.info('arco_ams: %s%s -> %s', token, '' if unit == 0 else ' (unit %d)' % (unit + 1), reply['raw'])
            if reply['values'] and reply['values'][0] != 0:
                # every answer measured so far starts with 0; anything else is shown, so it can be learned
                self.say('arco_ams: %s answered %s (not 0 - meaning unknown)%s' % (
                    token, reply['raw'], '' if len(self.ams.units) == 1 else ' - %s' % name))
            if token in ('MC', 'MA'):
                self.work_units.add(unit)
            elif token == 'M0':
                self.work_units.discard(unit)
            return reply
        if not self.ams.links[unit].send(token):
            if len(self.ams.units) == 1:
                raise MotionError('the AMS port is not open', key='port')
            raise MotionError('the port of %s is not open' % name, key='port')
        return None

    def where(self, slot):
        """the host's slot -> (unit index, channel number on that unit's port); MotionError for a slot no unit has"""
        return self.ams.route(slot)

    def unit_of(self, slot):
        return self.where(slot)[0]

    def slot_token(self, letter, slot, wait_reply=True):
        """T / B / G / H / J for a slot: to the slot's unit, with the channel number that unit expects"""
        unit, chan = self.where(slot)
        return self.token('%s%d' % (letter, chan), wait_reply, unit=unit, slot=slot)

    def units_of(self, *slots):
        """the units the given slots lie in, in order, each once; unit 1 when no slot is known"""
        out = []
        for s in slots:
            if s:
                u = self.unit_of(s)
                if u not in out:
                    out.append(u)
        return out or [0]

    def slot_filament(self, slot, ask=False):
        """
        (2026-12-14) Does `slot` hold filament at the AMS (its entry or park sensor, the unit's last status frame, as
        refeed() reads it)? True / False; None when the unit has sent no frame yet (not known). ask: a frame that
        says "empty" is asked once more (SD, at most status_timeout) before it counts -- a spool put in a moment ago
        shows only in the next poll, up to status_interval later.
        """
        u = self.unit_of(slot)
        unit = self.ams.units[u]
        if unit.status is None:
            return None
        place = slot - u * state.CHANNELS - 1             # the slot's place in its unit's frame
        has = unit.slots()[place]
        if has or not ask:
            return has
        seq = unit.status_seq
        if self.ams.links[u].send('SD'):
            self.ams._wait_status(u, seq, self.ams.status_timeout)
        if unit.status is None:                           # the port closed meanwhile: not known
            return None
        return unit.slots()[place]

    def refuse_empty(self, slot):
        """
        (2026-12-14) Before a new slot is fed into the head (a change, a load by hand): a slot that the AMS reports
        empty is refused at once, before anything is cut or moved. It was fed for 2 x 60 s and then paused with "no
        filament reached the toolhead - check for a jam", although the slot was simply empty. No frame: as before.
        """
        if self.slot_filament(slot, ask=True) is False:
            raise MotionError('slot %d is empty at the AMS - put a spool into slot %d first' % (slot, slot),
                              key='slot_empty', slot=slot)

    def guard(self, *slots):
        """
        Before a sequence: the port of every unit it will talk to is open (the units of `slots`; unit 1 when none
        is named). A unit that is missing or a slot no unit has stops the sequence here, before anything moves --
        never by falling back on another unit.
        """
        if self.ams.released:
            raise MotionError('the AMS port is released for an update', key='port')
        units = self.units_of(*slots)
        for u in units:
            if not self.ams.links[u].is_open:
                self.ams.ensure_open(u)
            if not self.ams.links[u].is_open:
                if len(self.ams.units) == 1:
                    raise MotionError('the AMS is not connected', key='port')
                named = [s for s in slots if s and self.unit_of(s) == u]
                raise MotionError('%s is not connected' % self.ams.unit_name(u, named[0] if named else None), key='port')
        if self.ams_moving is not None:
            self.wait_ams_done(self.ams_moving)
        self.ams.ams_pause = None

    def to_other_units(self, *tokens):
        """
        The tokens of the print start and end that concern the AMS as a whole (MC / MA, AP, RD + M0), sent to unit 1
        by the caller, also to every further unit. A unit that is not connected or does not answer is reported and
        left out, never raised: the print may not use it, and a change to one of its slots stops in guard() or at
        its first token, before the cut (change() gives it the work mode then).
        """
        if self.ams.released:
            return
        for u in range(1, len(self.ams.units)):
            if not self.ams.links[u].is_open and not self.ams.ensure_open(u):
                self.say('arco_ams: %s is not connected - %s not sent to it' % (
                    self.ams.unit_name(u), ', '.join(tokens)))
                continue
            for tok in tokens:
                try:
                    self.token(tok, unit=u)
                except MotionError as e:
                    self.say('arco_ams: %s - going on' % e)
                    break

    def wait_ams_done(self, what, since=None, unit=0):
        """
        B<n> and CL are answered at once, but the AMS keeps rolling for ~50 s and then pushes a status frame
        (measured 2026-11-06: B1 answered at 989 s, frames at 1041 and 1043 s). A next command sent before
        that overlaps the rollback; nine of those in a row and the AMS stopped answering (test printer, 2026-11-07,
        P5).
        Wait for a frame, then for ROLLBACK_SETTLE without one. `unit`: the unit that rolls back (0-based).
        """
        unit = self.ams.units[unit]
        seq = unit.status_seq if since is None else since   # the frame count BEFORE the token was sent
        start = self.reactor.monotonic()
        while unit.status_seq == seq:
            now = self.reactor.monotonic()
            if now - start > ROLLBACK_TIMEOUT:
                self.say('arco_ams: no end-of-%s frame within %.0f s - going on' % (what, ROLLBACK_TIMEOUT))
                self.ams_moving = None
                return
            self.reactor.pause(now + 0.2)
        last = unit.status_seq
        quiet_from = self.reactor.monotonic()
        while self.reactor.monotonic() - quiet_from < ROLLBACK_SETTLE:
            self.reactor.pause(self.reactor.monotonic() + 0.2)
            if unit.status_seq != last:
                last = unit.status_seq
                quiet_from = self.reactor.monotonic()
        self.say('arco_ams: %s finished after %.0f s' % (what, self.reactor.monotonic() - start))
        self.ams_moving = None

    # -- toolhead building blocks --------------------------------------------------------------------------
    def wait_filament(self, timeout, chan=None):
        """push catch_gcode every catch_interval until the toolhead sensor sees filament; False on timeout"""
        start = self.reactor.monotonic()
        next_catch = start
        while True:
            now = self.reactor.monotonic()
            if self.ams.sensor.present:
                return True
            pause = self.ams.ams_pause
            if pause is not None:
                # The AMS sends +PAUSE:7,<ch> ("buffer full") 60 s after a load when nothing draws filament --
                # at idle that lands in the NEXT sequence (seen on the test printer, 2026-11-07). A pause about another
                # channel is not this feed's problem; one about this channel is, and so is "too warm" (pause_concerns).
                if not pause_concerns(pause, chan):
                    self.say('arco_ams: +PAUSE:%s for channel %s ignored while feeding channel %d' % (
                        pause[0], pause[1], chan))
                    self.ams.ams_pause = None
                else:
                    raise MotionError('the AMS reported +PAUSE:%s' % (pause[0],), key='ams_pause', slot=pause[1],
                                      code=pause[0])
            if now - start >= timeout:
                return False
            if now >= next_catch:
                self.run('M83\n' + self.catch_gcode)
                next_catch = now + self.catch_interval
            self.reactor.pause(now + 0.1)

    def feed(self, chan, prefix=None, old=None):
        """
        T<chan> and wait for the toolhead sensor. A filament that was just put in, or pulled all the way out,
        has the whole path in front of it: the first feed after "unload all" did not arrive on the test printer
        (39 s, 2026-11-06, and 60 s, 2026-11-07); a second T then arrived in 5.6 s. Same
        here: one more T before giving up.
        old (2026-12-14, a colour change): the slot that was cut before. On the test printer its strand stayed in the
        tube to the head although G<old> was answered, and the new slot could not pass it (2 x 60 s, then +PAUSE:7
        for the new slot from the AMS). Before the second T the old slot is pulled back once more.
        """
        for attempt in (1, 2):
            self.slot_token('T', chan)
            if prefix and attempt == 1:
                self.say(prefix)
            if self.wait_filament(self.feed_timeout, chan):
                return
            if attempt == 1:
                if old is not None and old != chan:
                    self.say('arco_ams: channel %d not at the toolhead after %.0f s - pulling slot %d back once more, '
                             'then feeding again' % (chan, self.feed_timeout, old))
                    self.pull_back_again(old)
                else:
                    self.say('arco_ams: channel %d not at the toolhead after %.0f s - feeding again' % (
                        chan, self.feed_timeout))
        self.say('+PAUSE:7,-1,%d' % chan)
        if old is not None and old != chan:
            raise MotionError('no filament reached the toolhead (channel %d, 2 x %.0f s) - slot %d may still be in '
                              'the tube to the head' % (chan, self.feed_timeout, old), key='no_feed', slot=chan)
        raise MotionError('no filament reached the toolhead (channel %d, 2 x %.0f s)' % (chan, self.feed_timeout),
                          key='no_feed', slot=chan)

    def pull_back_again(self, old):
        """G<old> once more and the AMS's retract time; a G that is not answered is said and the feed goes on"""
        try:
            self.slot_token('G', old)
        except MotionError as e:
            self.say('arco_ams: no answer to the second G for slot %d (%s) - feeding again anyway' % (old, e))
            return
        self.pause(self.retract_wait)

    def wait_clear(self, chan, timeout, quiet=False, cuts=1):
        """
        After a cut and the AMS pulling back: the toolhead sensor must clear. If it does not, the strand still
        hangs on the piece in the hotend -- the cut failed (+PAUSE:8). Seen on
        the test printer 2026-11-07: after the first cut of a cutter check the sensor was still covered 6 s later.
        quiet (2026-12-14, the colour change's first cut, cut_old): a failure returns False instead of saying
        +PAUSE:8 and raising -- another cut follows. The slot goes back as for a loud failure, so the next cut()
        notes it again. cuts: how many presses the message counts. True when the sensor cleared.
        """
        end = self.reactor.monotonic() + timeout
        while self.ams.sensor.present:
            now = self.reactor.monotonic()
            if now >= end:
                if self.loaded is None:
                    # not cut: the strand in the head is still that slot's; with no slot on record it is UNKNOWN,
                    # never "nothing loaded" with filament at the sensor (2026-12-01)
                    self.loaded = self.before_cut if self.before_cut is not None else UNKNOWN
                self.before_cut = None
                if quiet:
                    return False
                self.say('+PAUSE:8,%d,1' % chan)
                if cuts > 1:
                    raise MotionError('the toolhead still sees filament after %d cuts - check the cutter' % cuts,
                                      key='cut', slot=chan)
                raise MotionError('the toolhead still sees filament %.0f s after the cut - check the cutter'
                                  % timeout, key='cut', slot=chan)
            self.reactor.pause(now + 0.1)
        self.before_cut = None                     # the strand is out: nothing left to put back (2026-12-01)
        return True

    def cut(self, chan, pos, lift=True):
        if not self.has_macro(self.cut_macro):
            raise MotionError('no cutter move: define [gcode_macro %s] (arco_ams_macros.cfg)' % self.cut_macro)
        self.say('+Cut:0,%d' % chan)
        self.run('%s X=%.2f Y=%.2f LIFT=%d' % (self.cut_macro, pos['cut_x'], pos['cut_y'], 1 if lift else 0))
        self.wait_moves()
        self.say('+Cut:1,%d' % chan)
        self.before_cut = self.loaded
        self.loaded = None

    def home_if_needed(self, chan):
        if self.homed():
            return
        self.say('+Zero:0,%d' % chan)
        # with honest homing (config/unbound-homing.cfg) only the missing axes; else a full G28
        self.run('UNBOUND_HOME_IF_NEEDED' if self.has_macro('UNBOUND_HOME_IF_NEEDED') else 'G28')
        self.wait_moves()
        self.say('+Zero:1,%d' % chan)

    def hop_up(self):
        """
        Up by change_z_hop before the head travels. In a print: at least that much above the highest part
        (ArcoAms.print_max_z). Printing object by object, a finished object stands higher than the layer being
        printed, and the way to the cutter or the chute may lead across it (PAUSE lifts the same way,
        _UNBOUND_PARK). Printing layer by layer the highest part is the current layer and the hop is what it was;
        outside a print the height is 0 and nothing changes. Never past the end of the Z travel.
        """
        dz = self.hop
        try:
            top = float(getattr(self.ams, 'print_max_z', 0.) or 0.)
            cur = float(self.status('gcode_move').get('position')[2])
            if top > 0.:
                dz = max(dz, top + self.hop - cur)
            zmax = self.status('toolhead').get('axis_maximum')
            if zmax is not None:
                dz = max(0., min(dz, float(zmax[2]) - 0.5 - cur))
        except (TypeError, ValueError, IndexError, KeyError):
            dz = self.hop                             # no position known: the plain hop, as before
        self.run('G91\nG1 Z%.2f F600\nG90' % dz)

    @contextlib.contextmanager
    def kept_state(self, name):
        """
        A sequence started by hand gives back the G-code state it found -- absolute or relative moves and
        extrusion, feedrate -- when it ends, also when it fails. The sequences set M83 and G90 for themselves and
        left them behind. The head stays where the sequence left it (no MOVE). Opened after the homing: a homing
        inside would be undone in the saved offsets.
        """
        state_name = 'arco_ams_' + name
        self.run('SAVE_GCODE_STATE NAME=%s' % state_name)
        try:
            yield
        except Exception:
            try:
                self.run('RESTORE_GCODE_STATE NAME=%s' % state_name)
            except Exception as e:       # noqa: BLE001 -- the failure that brought us here is the one to report
                log.warning('arco_ams: restoring the G-code state after the failed %s: %s', name, e)
            raise
        self.run('RESTORE_GCODE_STATE NAME=%s' % state_name)

    def to_cut(self, pos):
        """to 7 mm short of the lever on the cutter line (measured 2026-11-07)"""
        self.run('G1 X%.2f Y%.2f F%d' % (pos['cut_x'] - 7, pos['cut_y'], self.travel_f))

    def to_chute(self, pos):
        """
        The route after a cut: the waiting point, into the back row CHUTE_STROKE mm
        right of the chute, then left onto it. That last stroke is not travel: a small scraper there moves a block,
        and the purge point is its end position. Entering relative to purge_x keeps the stroke when the purge
        point is moved (ARCO_AMS_SET_PURGE).
        """
        self.run('G1 X%.2f Y%.2f F%d\nG1 X%.2f Y%.2f F%d\nG1 X%.2f Y%.2f F%d' % (
            pos['wait_x'], pos['wait_y'], self.travel_f, pos['purge_x'] + CHUTE_STROKE, pos['purge_y'],
            self.travel_f, pos['purge_x'], pos['purge_y'], self.travel_f))

    def from_chute(self, pos):
        """
        (2026-12-14) from the chute back to the waiting point, for a second cut (cut_old). to_cut goes straight to the
        cutter line and is meant for a start above the print; from the chute that line would run diagonally through the
        back row, past the wiper. So the ways that already run here: the stroke right off the chute as at the end of every purge
        portion, out of the back row to the waiting point. From the waiting point to_cut runs
        the first leg of to_chute backwards.
        """
        self.run('G1 X%.2f Y%.2f F%d\nG1 X%.2f Y%.2f F%d' % (
            pos['purge_x'] + CHUTE_STROKE, pos['purge_y'], self.travel_f, pos['wait_x'], pos['wait_y'],
            self.travel_f))

    def purge(self, length, pos):
        """at the chute: length mm in equal portions <= purge_portion, each cooled and kicked off"""
        if length <= 0:
            return
        n = max(1, int(-(-length // self.portion)))
        each = length / n
        x, y = pos['purge_x'], pos['purge_y']
        k = x + CHUTE_STROKE
        self.run('M106 S0\nM106 P2 S0\nM83')
        for i in range(n):
            # slowly left onto the chute (the scraper moves the block to its end
            # position), purge, cool, then the kick -- out fast, back slow, out fast; it ends 15 mm right
            self.run('G1 X%.2f Y%.2f F4000' % (x, y))
            self.run('G1 E%.2f F%d\nG1 E-2 F1800' % (each if i == 0 else each + 2, self.purge_f))
            self.run('M106 S255\nM106 P2 S255\nG4 P%d\nM106 S0\nM106 P2 S0' % self.cool_ms)
            self.run('G1 X%.2f F12000\nG1 X%.2f F4000\nG1 X%.2f F12000' % (k, x, k))

    def wipe(self, pos):
        """
        The wiper is a separate part right of the chute. Every caller comes from a purge, whose last kick leaves the
        head right of the scraper: straight right along the back row onto the wiper (2026-12-23; until then the way
        led out to the waiting point and back in), then the strokes -- out and back, the last one out, so the nozzle
        leaves the brush on the far side.
        (2026-12-23) Then straight out of the back row. The callers travel on from here in one line, back to where
        the head stood before: towards a point at the back left (a bed mesh over the whole bed ends there, and the
        first T<n> follows it) that line ran through the back row and into the scraper at the chute.
        """
        x, y = pos['wipe_x'], pos['purge_y']
        moves = ['G1 X%.2f Y%.2f F8000' % (x, y)]
        for i in range(2 * self.wipe_strokes - 1):
            moves.append('G1 X%.2f F8000' % (x + self.wipe_len if i % 2 == 0 else x))
        moves.append('G1 Y%.2f F8000' % pos['out_y'])
        # 2026-11-27: the reversals on the brush at most WIPE_ACCEL, like the two other wipes. Only ever lowered,
        # and the value from before comes back, so a slicer's M204 inside the print is kept.
        accel = self.status('toolhead').get('max_accel') or 0.
        if accel <= WIPE_ACCEL:
            self.run('\n'.join(moves))
            return
        self.run('SET_VELOCITY_LIMIT ACCEL=%d' % WIPE_ACCEL)
        try:
            self.run('\n'.join(moves))
        finally:                             # also when a stroke fails: the print's own limit must not stay lowered
            self.quietly('SET_VELOCITY_LIMIT ACCEL=%d' % accel, 'the acceleration after the wipe')

    def fans(self):
        part = self.status('fan_generic cooling_fan').get('speed') or 0.
        assist = self.status('output_pin fan_assist').get('value') or 0.
        return 'M106 S%d\nM106 P2 S%d' % (round(part * 255), round(assist * 255))

    def temps(self, temp=None):
        """(purge temperature, temperature to return to)"""
        target = temp or self.status('extruder').get('target') or 0.
        if target <= 0:
            target = float(self.global_param('g_extruder_temperature') or 220.)
        return min(target + self.purge_temp_add, self.purge_temp_max), target

    # -- manual sequences (display: filament page, calibration) --------------------------------------------
    def manual_temp(self, chan, temp=None):
        """
        Temperature for a load / unload by hand: S<temp> from the caller (the display: the chosen material's
        processing temperature + 10), else what the last load of this channel used, else the set target (or the
        printer's default) + manual_temp_offset. Remembered per channel (save_variables arco_ams_temp<n>), so the
        unload of a PETG slot heats for PETG again.
        """
        if temp:
            t = float(temp)
        else:
            t = float(self.saved().get('arco_ams_temp%d' % chan) or 0.)
            if t <= 0:
                target = self.status('extruder').get('target') or 0.
                if target <= 0:
                    target = float(self.global_param('g_extruder_temperature') or 220.)
                t = target + self.manual_temp_add
        return min(t, self.manual_temp_max)

    def remember_temp(self, chan, t):
        if self.printer.lookup_object('save_variables', None) is not None:
            self.run('SAVE_VARIABLE VARIABLE=arco_ams_temp%d VALUE=%d' % (chan, round(t)))

    def load_manual(self, chan, temp=None):
        """
        P1 T<n> [S<temp>]: MC, home, heat, T<n> until the toolhead sensor sees it, then exactly like the first load
        of a colour change in a print: EBLOCKCHECK, to the chute, the first-load purge, wipe, EBLOCKEND.

        The purge is what draws the filament out of the AMS buffer. Without it (the own display only sent P1 T<n>)
        the AMS kept feeding into a standing extruder, the slot LED blinked on, and 60-75 s later the AMS reported
        +PAUSE:7 (buffer full) and turned the slot red (test printer, 2026-11-16, PETG).
        EBLOCKCHECK opens the phase in which the AMS expects the filament to be drawn and EBLOCKEND closes it --
        EBLOCKEND belongs after the purge and wipe (measured 2026-11-06: 100 s apart). Sent back to back
        before the purge, the purge ran outside that phase and the slot turned red with
        +PAUSE:c (test printer, 2026-11-16 20:56). J<n> (meaning unclear, left unanswered at idle) is gone:
        the change in a print gets by without it and never ends red.
        """
        self.known_head()
        self.guard(chan)
        # (2026-12-14) an empty slot is said at once, before the work mode, the homing and the heating (also for the
        # change at idle below: it would cut the slot in the head first)
        if not (self.loaded == chan and self.ams.sensor.present):
            self.refuse_empty(chan)
        if self.loaded is not None and self.loaded != chan and self.ams.sensor.present:
            # another slot is in the head: the change of a print instead of "unload first" (2026-11-23).
            # Without this, T<n> met the covered sensor, returned at once and the new slot counted as loaded.
            self.swap_manual(chan, temp)
            return
        unit = self.unit_of(chan)
        self.say('+P1START:0,%d' % chan)
        self.token(self.work_token(), unit=unit, slot=chan)
        # Unhomed, the moves to the chute are refused, nothing draws the filament and the AMS ends in +PAUSE:c
        # (test printer, 2026-11-07 23:51). So home first.
        self.home_if_needed(chan)
        back_temp = self.status('extruder').get('target') or 0.
        self.phase_open = None
        owed = self.pending_change
        try:
            self.load_steps(chan, temp, unit, back_temp)
        except Exception:
            self.idle_after_failure([unit], back_temp, self.phase_open)
            raise
        self.settle_by_hand(chan, owed)

    def load_steps(self, chan, temp, unit, back_temp):
        """the part of load_manual after the homing"""
        with self.kept_state('load'):
            # Hot before T<n>: the catch pushes are extrusions, cold Klipper refuses them ("Extrude below minimum
            # temp") and the AMS keeps feeding into a standing extruder (test printer, 2026-11-08).
            # Heating starts on the way and is waited for AT THE CHUTE (2026-11-27), as the refeed does: it used to be
            # waited for where the head stood -- after a homing that is the middle of the bed -- and what oozed
            # while heating and the catch pushes of the feed landed on the bed.
            t = self.manual_temp(chan, temp)
            pos, _ = self.positions()
            restore_fans = self.fans()
            self.run('M104 S%d' % t)
            self.hop_up()
            self.to_chute(pos)
            self.run('M109 S%d' % t)
            self.say('+P1Tn:0,%d' % chan)
            self.feed(chan, prefix='+T:0,%d' % chan)
            self.loaded = chan
            self.token('AT+EBLOCKCHECK', wait_reply=False, unit=unit, slot=chan)
            self.phase_open = (unit, chan)
            self.say('+MSG:1,0,-1,%d' % chan)
            self.remember_temp(chan, t)
            self.say('+T:1,%d' % chan)
            self.say('+P1Tn:1,%d' % chan)
            length = self.prime + self.first_load
            self.say('arco_ams: purge %.1f mm at %d C (prime %.0f + first load %.0f)' % (
                length, t, self.prime, self.first_load))
            try:
                self.purge(length, pos)
                self.wipe(pos)
            except Exception:
                # (2026-12-14) purge() turns the fans off or to full; a failure inside it left them so, also in a
                # paused print -- as the change (change_undo) and the other purges give them back
                self.quietly(restore_fans, 'the fans after the failed load purge')
                raise
            self.run('M104 S%d\n%s' % (back_temp, restore_fans))
            self.wait_moves()
            self.token('AT+EBLOCKEND', wait_reply=False, unit=unit, slot=chan)   # after the purge, as in the change
            self.phase_open = None
            self.say('+MSG:1,1,-1,%d' % chan)
            # Then to rest, like the end of a print (P2 A7): in MC mode the AMS watches its buffer, and when nothing draws
            # filament for about a minute it reports +PAUSE:7 and turns the slot red -- in a print the print draws, at
            # idle nothing does (test printer 2026-11-16 21:24; the same after a manual load, measured 2026-11-06).
            # RD + M0 right after the print stopped exactly that (P7); sent once the slot is red they come too late.
            # The next load, unload or print starts with MC again.
            self.end_manual([unit])
            self.say('+P1END:0,%d' % chan)

    def swap_manual(self, chan, temp=None):
        """
        P1 T<n> while slot <old> is in the head: the colour change of a print (change), at idle. The old strand is
        cut and pulled back into the AMS buffer only (G<old>, not the rollback to the spool), the cut piece is pushed
        out by the new filament at the chute. Hot enough for both materials; afterwards RD + M0 like a load by hand,
        or the AMS keeps watching its buffer and turns the slot red (+PAUSE:7). Not run on a printer yet.
        Old and new slot in different units: both take the work mode first (the unit of the old slot first) and
        both go to rest at the end -- the one that pulls back and the one that feeds.
        Also in a paused print (the AMS page): there it settles a change the print owes (settle_by_hand, 2026-12-14).
        """
        old = self.loaded
        units = self.units_of(old, chan)
        self.guard(old, chan)
        self.say('+P1START:0,%d' % chan)
        work = self.work_token()
        for u in units:
            self.token(work, unit=u, slot=old if u == self.unit_of(old) else chan)
        self.home_if_needed(chan)
        t = self.manual_temp(chan, temp)
        hot = max(t, self.manual_temp(old))
        self.say('arco_ams: slot %d -> %d at %d C (the change of a print, at idle)' % (old, chan, hot))
        back_temp = self.status('extruder').get('target') or 0.
        # hot first: the change opens with a 2 mm retract, which Klipper refuses below min_extrude_temp
        self.run('M109 S%d' % hot)
        owed = self.pending_change                        # change() clears it once its filament is in
        try:
            self.change(chan, temp=hot)
        except Exception:
            self.idle_after_failure(units, back_temp)
            raise
        self.run('M104 S%d' % back_temp)                  # the change returns to the target it found: this one
        self.remember_temp(chan, t)
        self.say('+P1Tn:1,%d' % chan)
        self.end_manual(units)
        self.settle_by_hand(chan, owed)
        self.say('+P1END:0,%d' % chan)

    def settle_by_hand(self, chan, owed):
        """
        (2026-12-14) A load or change by hand (P1 T<n>, the AMS page) that succeeded in a paused print settles the
        change the print owes, as a T<n> from the console does (ArcoAms._motion): the owner chose the slot. owed: the
        pending_change from before the sequence. A load into an empty head left it owed, and RESUME cut the slot just
        loaded and changed back to the one that had failed; a swap cleared it in change() but left the refill owed
        with it, which a later failed change to the same slot would have recorded as a takeover. Both go now. The
        owed slot itself stays owed: RESUME finds it in the head and settles it without a cut, recording a refill's
        takeover as after a load of that slot (ArcoAms._change_again). At idle nothing changes.
        """
        if owed is None or not self.printing():
            return
        if owed[0] == chan:
            self.pending_change = owed
            return
        self.say('arco_ams: slot %d was chosen by hand - the change to slot %d is no longer owed' % (chan, owed[0]))
        self.pending_change = None
        self.ams.refill_owed = None

    # -- a load by hand while a print is paused (field report, 2026-11-26) --------------------------------------
    # A colour change that went wrong, a broken filament, a clogged nozzle: the print pauses with filament still at
    # the sensor (so RESUME's refeed does not step in), and the way out is to unload / load the slot by hand. That
    # worked from Mainsail (LOAD_FILAMENT SLOT=n) -- the display refused it as "printing". In a paused print the
    # AMS must stay in the job's work mode afterwards: the print draws the filament once it resumes. RD + M0 (the
    # end of a load at idle) would leave it at rest, and the AMS would not feed the resumed print.
    def work_token(self):
        """the work mode to open a load with: the paused job's (MA for a single-colour print with refill), else MC"""
        return 'MA' if self.printing() and self.ams.watch.mode == 2 else 'MC'

    def idle_after_failure(self, units, back_temp=None, phase=None):
        """
        A sequence by hand failed at idle (audit 2026-11-27). It had sent the work mode, and the rest (RD + M0) came
        only at its good end: the AMS went on watching a buffer nothing draws from, reported +PAUSE:7 about a minute
        later and turned the slot red; a load or a park also left the nozzle at its load temperature. So: close the
        feed phase when it was opened (phase = (unit, slot)), the nozzle back to the target from before, the AMS to
        rest. Each step best effort -- the failure that led here is the one to report. A paused print keeps its
        work mode and its temperature, as end_manual does.
        """
        if self.printing():
            return
        if phase is not None:
            try:
                self.token('AT+EBLOCKEND', wait_reply=False, unit=phase[0], slot=phase[1])
            except Exception as e:       # noqa: BLE001
                self.say('arco_ams: EBLOCKEND not sent (%s)' % e)
        if back_temp is not None:
            self.quietly('M104 S%d' % back_temp, 'the nozzle temperature')
        try:
            self.rest(units)
        except Exception as e:           # noqa: BLE001
            log.warning('arco_ams: the AMS to rest after the failure: %s', e)

    def end_manual(self, units=None):
        """
        The end of a load / change by hand: to rest (the units it used, unit 1 when none is named). Also in a paused
        print (2026-11-27). There the AMS used to keep its work mode for the resume -- and watched a buffer nothing
        draws from while the print stays paused: a minute after the load it reported +PAUSE:7 and turned the slot
        red (test printer, 2026-11-27 21:08). Now it rests, and RESUME gives it the work mode of the print back
        with the words of the print start (ArcoAms._work_mode_again, work_mode_due).
        """
        self.pause(1.0)
        self.rest(units)
        if self.printing():
            self.work_mode_due = True
            self.say('arco_ams: the print is paused - the AMS rests until RESUME gives it the work mode back')

    def park_manual(self, temp=None, push=None):
        """
        ARCO_AMS_PARK [S=<temp>] [PUSH=<mm>] (2026-11-23): the first half of a colour change -- cut, the
        AMS pulls the strand back into its buffer (G<old>, as in a change, not the rollback to the spool), the cut
        piece out of the nozzle into the chute, wipe. The next load comes from the buffer as after a change. The
        extruder can push the cut piece only as long as its gears hold it; what lies below them stays in the hot
        end until the next load pushes it out (its purge). Not run on a printer yet.
        """
        self.known_head()
        self.guard(self.loaded)
        old = self.loaded
        if old is None:
            raise MotionError('no slot is loaded through the AMS - nothing to park')
        unit, wire = self.where(old)
        push = self.park_push if push is None else push
        pos, _ = self.positions()
        self.say('+P1START:0,%d' % old)
        self.token(self.work_token(), unit=unit, slot=old)   # a paused print keeps its work mode (end_manual)
        self.home_if_needed(old)
        back_temp = self.status('extruder').get('target') or 0.
        restore_fans = self.fans()
        try:
            self.park_steps(old, temp, push, pos, unit, wire, back_temp, restore_fans)
        except Exception:
            self.track_after_failure()
            self.quietly(restore_fans, 'the fans')
            self.idle_after_failure([unit], back_temp)
            raise

    def park_steps(self, old, temp, push, pos, unit, wire, back_temp, restore_fans):
        """the part of park_manual after the homing"""
        with self.kept_state('park'):
            self.run('M109 S%d\nM83\nG1 E-2 F1800' % self.manual_temp(old, temp))
            self.hop_up()
            try:
                self.slot_token('H', old)                        # the prologue of a change; silent at idle (change())
            except MotionError:
                self.say('arco_ams: no answer to H%d - going on (the retract G%d must answer)' % (wire, wire))
            self.to_cut(pos)
            self.cut(old, pos, lift=False)
            self.slot_token('G', old)
            started = self.reactor.monotonic()
            self.to_chute(pos)                                   # while the AMS retracts
            self.wait_moves()
            self.pause(max(0., self.retract_wait - (self.reactor.monotonic() - started)))
            self.wait_clear(old, CUT_VERIFY)
            self.say('arco_ams: purge %.1f mm - the cut piece into the chute, slot %d parked in the buffer' % (push, old))
            self.purge(push, pos)
            self.wipe(pos)
            self.run('M104 S%d\n%s' % (back_temp, restore_fans))
            self.wait_moves()
            self.end_manual([unit])
            self.say('+P1END:0,%d' % old)

    def extrude_fed(self, length, speed):
        """
        ARCO_AMS_EXTRUDE E=<mm>: extrude at the head while the AMS feeds the loaded slot (2026-11-21, the
        display's filament page). Unfed, the extruder pulls against the standing AMS once the slack in the tube and
        the buffer is used up -- about the 10 mm the plain button moves. Fed the way the manual load purges its
        140 mm: MC, T<n>, EBLOCKCHECK, the extrusion, EBLOCKEND, then RD + M0 so the AMS stops watching its buffer
        (else +PAUSE:7 a minute later and the slot turns red). EBLOCKEND and the rest come also when the extrusion
        fails. T<n> although the filament is at the toolhead already: with MC + EBLOCKCHECK alone the AMS fed
        nothing, with T4 in front it fed along (test printer, 2026-11-22: the AMS pushed). Why the AMS needs it is
        not known (active_dev_id is the unit's id, not the channel -- it says nothing about this). The sensor is
        covered, so feed() returns at once.
        """
        self.known_head()
        self.guard(self.loaded)
        chan = self.loaded
        if not chan:
            raise MotionError('which slot is in the head is not known - load it on the AMS page first',
                              key='unknown_slot')
        if not self.ams.sensor.present:
            raise MotionError('no filament at the toolhead sensor - load it on the AMS page first', key='no_filament')
        cold = self.too_cold(self.status('extruder').get('temperature'))
        if cold is not None:
            raise cold
        unit = self.unit_of(chan)
        self.token('MC', unit=unit, slot=chan)
        self.feed(chan)                                  # without it the AMS did not feed (test printer, 2026-11-22)
        self.token('AT+EBLOCKCHECK', wait_reply=False, unit=unit, slot=chan)
        self.say('arco_ams: extrude %.1f mm, slot %d feeding' % (length, chan))
        try:
            self.run('M83\nG1 E%.2f F%d' % (length, speed))
            self.wait_moves()
        finally:
            try:
                self.token('AT+EBLOCKEND', wait_reply=False, unit=unit, slot=chan)
            except MotionError as e:
                self.say('arco_ams: EBLOCKEND not sent (%s)' % e)
            self.pause(1.0)
            self.rest([unit])

    def refeed(self, mode_token='MC', length=None):
        """
        RESUME of a paused AMS print whose toolhead is empty (a spool ran out or the filament broke; field
        report, 2026-11-25): the slot that was printing feeds again before the print goes on. Under the AMS a
        plain RESUME printed on with an empty head, and the display's way out ("load on the filament page") is
        refused during a print. The owner puts a new spool into the same slot; this feeds it to the head, purges
        at the chute (the purge also pushes out what is left of the old filament) and wipes. The AMS stays in its
        work mode afterwards -- the print draws the filament, as after a colour change. Not run on a printer yet.
        """
        self.known_head()
        self.guard(self.loaded)
        chan = self.loaded
        if not chan:
            raise MotionError('which slot this print uses is not known - load it on the AMS page, then resume',
                              key='unknown_slot')
        u = self.unit_of(chan)
        unit = self.ams.units[u]
        slots = unit.slots() if unit.status is not None else []   # no frame yet: not known
        local = chan - u * state.CHANNELS                           # the slot's place in its unit's frame
        if local <= len(slots) and not slots[local - 1]:
            raise MotionError('slot %d is still empty at the AMS - put a new spool into slot %d, then resume'
                              % (chan, chan), key='slot_empty', slot=chan)
        if not self.homed():
            raise MotionError('not homed - cannot reach the purge chute', key='not_homed')
        pos, _ = self.positions()
        target = self.status('extruder').get('target') or 0.
        t = target if target >= self.hot_floor() else (self.pause_temp or self.manual_temp(chan))
        restore_fans = self.fans()
        if length is None:
            self.say('arco_ams: the toolhead is empty - slot %d feeds again before the print resumes (%d C)'
                     % (chan, t))
        else:
            self.say('arco_ams: the AMS was at rest - slot %d is fed again before the print resumes (%d C)' % (chan, t))
        self.run('SAVE_GCODE_STATE NAME=arco_ams_refeed\nM83\nM104 S%d' % t)
        try:
            self.hop_up()
            self.to_chute(pos)
            self.run('M109 S%d' % t)
            self.token(mode_token, unit=u, slot=chan)    # the job's work mode again (the AMS may have left it)
            self.feed(chan, prefix='+T:0,%d' % chan)
            self.token('AT+EBLOCKCHECK', wait_reply=False, unit=u, slot=chan)
            self.loaded = chan
            if length is None:
                length = self.prime + self.first_load
                self.say('arco_ams: purge %.1f mm (prime %.0f + first load %.0f)' % (
                    length, self.prime, self.first_load))
            else:
                self.say('arco_ams: purge %.1f mm' % length)
            self.purge(length, pos)
            self.wipe(pos)
            self.run(restore_fans)
            self.wait_moves()
            self.token('AT+EBLOCKEND', wait_reply=False, unit=u, slot=chan)
        except Exception:
            # 2026-11-27: the print stays paused (the caller sees to that), but not with the purge's fans-off and
            # relative extrusion left behind -- a later RESUME brings back the pause's state, not the fans
            self.quietly('%s\nRESTORE_GCODE_STATE NAME=arco_ams_refeed' % restore_fans, 'the state after the failed refeed')
            raise
        self.say('+T:1,%d' % chan)
        self.run('RESTORE_GCODE_STATE NAME=arco_ams_refeed')

    def purge_fed(self, length, temp=None):
        """
        ARCO_AMS_PURGE LENGTH=<mm> [TEMP=<C>]: inside an open ARCO_AMS_FEED phase, the purge of a colour change
        without the change -- to the chute, heat there (TEMP), purge, wipe. For a macro that prints by itself (the
        Z offset test): what oozed while the nozzle stood hot falls into the chute instead of onto the bed, and the
        first line starts from a full nozzle (2026-11-23). Only fed: unfed, the extruder pulls against the
        standing AMS once the slack is gone. The head stays in front of the wiper; the caller travels on from
        there, as the change does (straight back over the bed at hop height).
        """
        self.guard(self.feeding)
        if self.feeding is None:
            raise MotionError('needs ARCO_AMS_FEED ENABLE=1 first - unfed, the extruder pulls against the AMS')
        if not self.homed():
            raise MotionError('home first (G28)', key='not_homed')
        pos, _ = self.positions()
        restore_fans = self.fans()
        with self.kept_state('purge'):
            self.hop_up()
            self.to_chute(pos)
            if temp:
                self.run('M109 S%d' % temp)
            cold = self.too_cold(self.status('extruder').get('temperature'))
            if cold is not None:
                raise cold
            self.say('arco_ams: purge %.1f mm at the chute, slot %d feeding' % (length, self.feeding))
            try:
                self.purge(length, pos)
                self.wipe(pos)
                self.run(restore_fans)
                self.wait_moves()
            except Exception:
                # (2026-12-14) purge() turns the fans off or to full; a failure inside it left them so
                self.quietly(restore_fans, 'the fans after the failed purge')
                raise

    # -- RESUME after the nozzle was heated back (point 8) ----------------------------------------------------
    def resume_prime(self):
        """
        RESUME after a long pause: the nozzle was off, and while it heated back it oozed -- PAUSE does not retract
        -- so the print went on from a nozzle that was partly empty and had a drop hanging on it. So, hot again:
        to the chute, resume_purge mm, the wipe. The head stays in front of the wiper; RESUME brings it back above the
        paused position (ArcoAms._return_above) and unretract() gives back what the purge pulled in.
        Not when the refeed ran: that purges a whole load. Not run on a printer yet.
        """
        if self.resume_purge <= 0. or not self.homed():
            return False
        pos, _ = self.positions()
        restore_fans = self.fans()
        self.say('arco_ams: the nozzle was heated back - %.0f mm at the chute and a wipe before the print goes on'
                 % self.resume_purge)
        self.run('SAVE_GCODE_STATE NAME=arco_ams_resume_prime\nM83')
        try:
            self.hop_up()
            self.to_chute(pos)
            self.purge(self.resume_purge, pos)
            self.wipe(pos)
            self.run(restore_fans)
            self.wait_moves()
        except Exception:
            # (2026-12-14) purge() turns the fans off or to full; a failure inside it left them so, and the refeed
            # that may follow reads the fans anew and kept the wrong value
            self.quietly(restore_fans, 'the fans after the failed purge')
            raise
        finally:
            self.run('RESTORE_GCODE_STATE NAME=arco_ams_resume_prime')
        return True

    def start_prime(self, chan):
        """
        The first T<n> of a print finds its slot in the head already (2026-11-27). Nothing was sent to the AMS then,
        and that left the print without feed: the work mode of the print start (MC, AP) alone makes the AMS feed
        nothing, it wants T<n> for the slot (measured 2026-11-22 for the fed extrusion; two prints on the test
        printer, 2026-11-27, used up the filament in the tube and went on printing air). So the start does what
        the end of every colour change does: T<n> (the sensor is covered, it returns at once), the feed phase
        (EBLOCKCHECK), a purge at the chute inside it, the wipe, EBLOCKEND. The purge also empties what the nozzle
        oozed while it was heated over the bed; the head goes back to where it stood and the PURGE_RETRACT mm the
        purge pulled in are given back. Once per job, only in a running print that has laid no material yet (a
        later T<n> for the slot in the head is no start), and only with a hot nozzle. start_purge sets the
        length; never less than FEED_PHASE_MIN, a feed phase must draw something.
        """
        if self.start_primed or not self.running() or not self.homed():
            return False
        if float(getattr(self.ams, 'print_max_z', 0.) or 0.) > 0.:
            return False
        t = self.status('extruder').get('temperature')
        if t is None or t < self.min_extrude():
            return False
        self.start_primed = True
        length = max(self.start_purge, FEED_PHASE_MIN)
        unit = self.unit_of(chan)
        pos, _ = self.positions()
        restore_fans = self.fans()
        back_to = list(self.status('gcode_move').get('gcode_position') or [])[:3]
        self.say('arco_ams: slot %d is in the head already - the AMS feeds it for this print (%.0f mm at the chute, '
                 'a wipe)' % (chan, length))
        # Should it fail, the print pauses (ArcoAms._motion_handler) with the AMS still not feeding: RESUME then
        # asks for the slot again (work_mode_due), or the resumed print would go on without feed.
        self.work_mode_due = True
        try:
            with self.kept_state('start_prime'):
                self.run('M83')
                self.hop_up()
                self.to_chute(pos)
                self.feed(chan, prefix='+T:0,%d' % chan)
                self.token('AT+EBLOCKCHECK', wait_reply=False, unit=unit, slot=chan)
                self.purge(length, pos)
                self.wipe(pos)
                self.run(restore_fans)
                if len(back_to) == 3:                 # back at the hop height, then down, as after a change
                    self.run('G90\nG1 X%.3f Y%.3f F%d\nG1 Z%.3f F600' % (back_to[0], back_to[1], self.travel_f,
                                                                        back_to[2]))
                self.wait_moves()
                self.token('AT+EBLOCKEND', wait_reply=False, unit=unit, slot=chan)
        except Exception:
            # (2026-11-30) the saved state holds the position the print stood at: the pause takes it over
            # (ArcoAms.pause_after_failure), so RESUME returns there and not to the chute or the wiper
            self.failed_state = 'arco_ams_start_prime'
            # (2026-12-14) and the fans as the print had them: purge() left them off or at full
            self.quietly(restore_fans, 'the fans after the failed start purge')
            raise
        self.work_mode_due = False
        self.say('+T:1,%d' % chan)
        self.unretract()
        return True

    def unretract(self):
        """
        purge() ends PURGE_RETRACT mm retracted (the clean break at the kick). A print that goes on right after
        needs them back: Klipper's resume restores coordinates, not filament. Used after resume_prime only; whether
        the colour change and the refeed need it too depends on what the slicer does after a tool change and is
        not settled.
        """
        self.run('SAVE_GCODE_STATE NAME=arco_ams_unretract\nM83\nG1 E%.1f F1800\n'
                 'RESTORE_GCODE_STATE NAME=arco_ams_unretract' % PURGE_RETRACT)

    # -- feeding for a macro that prints outside a print job (ARCO_AMS_FEED) ---------------------------------
    # A macro that lays down plastic by itself -- a test pattern, a calibration print -- is no print job: nothing
    # sends a tool change, and the work mode alone does not make the AMS feed. UNBOUND_PRINT_START MULTI=0 (MA)
    # and then printing drew the slack out of the tube and the buffer and after that pulled against a standing AMS:
    # one and a half test fields the first time, nothing the second (test printer, 2026-11-23, slot 4, no error
    # anywhere).
    # What does feed is the opening extrude_fed uses: MC, T<n>, EBLOCKCHECK. feed_begin sends it and leaves it
    # open, feed_end closes it the way extrude_fed does (EBLOCKEND, RD + M0), and the macro prints in between.
    #
    # Run once (test printer, 2026-11-23, slot 4, PETG): seven test fields, 359 mm in about seven minutes, all of
    # it fed, no +PAUSE during the phase or after it. So the AMS accepts the phase between EBLOCKCHECK and
    # EBLOCKEND staying
    # open that long (the longest measured before was 100 s, a colour change, 2026-11-06). feed_primed is the
    # other way a print is fed -- EBLOCKEND once the first filament has been drawn, as after a colour change, and
    # the AMS keeps feeding in MC until RD + M0 -- and has NOT been run on a printer; neither has the watchdog.
    def feed_begin(self, temp=None):
        """
        ARCO_AMS_FEED ENABLE=1 [TEMP=<C>]: MC, T<loaded>, EBLOCKCHECK -- the AMS feeds the slot in the head from
        here on. With TEMP the head goes to the chute and the nozzle is waited for there FIRST: an open feed phase
        in which nothing is drawn ends in +PAUSE:c after about 20 s and the AMS stops feeding. The Z offset test
        opened the phase and then heated from 140 to 240 C for 39 s -- +PAUSE:c after 21 s, three and a half
        fields out of the slack in the tube, the rest printed air (test printer, 2026-11-27 23:57, PETG).
        """
        self.known_head()
        self.guard(self.loaded)
        chan = self.loaded
        if not chan:
            raise MotionError('which slot is in the head is not known - load it on the AMS page first',
                              key='unknown_slot')
        if not self.ams.sensor.present:
            raise MotionError('no filament at the toolhead sensor - load it on the AMS page first', key='no_filament')
        if temp:
            if not self.homed():
                raise MotionError('home first (G28)', key='not_homed')
            pos, _ = self.positions()
            with self.kept_state('feed'):
                self.hop_up()
                self.to_chute(pos)
                self.run('M109 S%d' % temp)
                self.wait_moves()
        self.feed_lost = None
        unit = self.unit_of(chan)
        self.token('MC', unit=unit, slot=chan)
        self.feed(chan)                                  # the sensor is covered: T<n> goes out, nothing is pushed
        self.token('AT+EBLOCKCHECK', wait_reply=False, unit=unit, slot=chan)
        self.feeding, self.feed_phase = chan, True
        self.say('arco_ams: slot %d feeding until ARCO_AMS_FEED ENABLE=0' % chan)

    def feed_primed(self):
        """ARCO_AMS_FEED PRIMED=1: EBLOCKEND now, the AMS keeps feeding (as after the purge of a colour change)"""
        if self.feeding is None or not self.feed_phase:
            return False
        self.feed_phase = False
        self.token('AT+EBLOCKEND', wait_reply=False, unit=self.unit_of(self.feeding), slot=self.feeding)
        return True

    def feed_end(self):
        """ARCO_AMS_FEED ENABLE=0: EBLOCKEND if it is still due, then RD + M0 (to the unit of the fed slot). False when
        nothing was open -- a macro's clean-up may ask twice."""
        if self.feeding is None:
            return False
        slot = self.feeding
        unit = self.unit_of(slot)
        phase, self.feeding, self.feed_phase = self.feed_phase, None, False
        if phase:
            try:
                self.token('AT+EBLOCKEND', wait_reply=False, unit=unit, slot=slot)
            except MotionError as e:
                self.say('arco_ams: EBLOCKEND not sent (%s)' % e)
        self.pause(1.0)
        self.rest([unit])
        return True

    def rest(self, units=None):
        """RD + M0: the AMS stops watching its buffer (end of a print, end of a manual load). To each of `units`
        (0-based, unit 1 when none is named), in that order. Silence is reported, not raised -- the filament is in the
        head either way."""
        for u in units or [0]:
            for tok in ('RD', 'M0'):
                try:
                    self.token(tok, unit=u)
                except MotionError as e:
                    self.say('arco_ams: %s not acknowledged (%s) - going on' % (tok, e))

    def unload_manual(self, chan, all_out=False, temp=None):
        """
        P1 B<n> / P2 A2 [S<temp>]: MC, home if needed, heat, cut at the back, AP, then B<n> (or CL for everything).
        B<n> goes to the unit of slot n. "Everything" (P2 A2) means every configured unit: each takes MC and, after
        the cut, AP and then CL, one unit after the other (each CL waited for, as with one unit). A configured unit
        that is not connected refuses the whole unload before anything moves.
        """
        if all_out:
            # (2026-12-01) needs no slot: every unit retracts all of its slots (CL), so it is the way out of UNKNOWN
            units = list(range(len(self.ams.units)))
            self.guard(*[u * state.CHANNELS + 1 for u in units])    # one slot of each unit: all must be there
        else:
            self.known_head()                       # B<n> after the cut pulls back slot n only: it must be that slot
            self.guard(chan)
            units = [self.unit_of(chan)]
        if not all_out and self.loaded is not None and self.loaded != chan and self.ams.sensor.present:
            self.rollback_only(chan)
            return
        pos, _ = self.positions()
        self.say(('+P2A2:0,%d' if all_out else '+P1START:0,%d') % chan)
        for u in units:
            self.token('MC', unit=u, slot=None if all_out else chan)
        if not all_out:
            self.say('+P1Bn:0,%d' % chan)
        self.home_if_needed(chan)
        back_temp = self.status('extruder').get('target') or 0.
        self.unload_steps(chan, all_out, temp, units, pos, back_temp)

    def unload_steps(self, chan, all_out, temp, units, pos, back_temp):
        """the part of unload_manual after the homing: heat, cut, AP, rollback"""
        try:
            with self.kept_state('unload'):
                self.unload_cut(chan, all_out, temp, units, pos, back_temp)
        except Exception:
            # a step failed before the nozzle was set back: it must not stay at the unload temperature at idle,
            # and the AMS not in the work mode it took (idle_after_failure; a paused print keeps its mode)
            self.track_after_failure()
            self.quietly('M104 S%d' % back_temp, 'the nozzle after the failed unload')
            self.idle_after_failure(units)
            raise

    def unload_cut(self, chan, all_out, temp, units, pos, back_temp):
        self.run('M109 S%d' % self.manual_temp(chan, temp))      # the slot's material + 10 (manual_temp)
        self.hop_up()
        self.to_cut(pos)
        self.cut(chan, pos, lift=False)
        for u in units:
            self.token('AP', unit=u, slot=None if all_out else chan)
        self.wait_clear(chan, self.park_wait + CUT_VERIFY)
        # The strand is out of the head: the nozzle goes back to its target from before NOW (2026-11-27). It used
        # to stay at the unload temperature until the rollback was over -- about 50 s per unit, standing over the
        # bed at the cutter and dripping -- and for good when a later step failed.
        self.run('M104 S%d' % back_temp)
        self.pause(max(0., self.park_wait - CUT_VERIFY))
        if all_out:
            for u in units:
                since = self.ams.units[u].status_seq
                self.token('CL', unit=u)
                self.wait_ams_done('retract all' if len(units) == 1 else 'retract all of AMS unit %d' % (u + 1),
                                   since, unit=u)
            self.say('+P2A2:1,%d' % chan)
        else:
            unit = units[0]
            self.say('+B:0,%d' % chan)
            since = self.ams.units[unit].status_seq
            self.slot_token('B', chan)
            self.wait_ams_done('rollback of channel %d' % chan, since, unit=unit)
            self.say('+B:1,%d' % chan)
            self.say('+P1Bn:1,%d' % chan)
            self.say('+P1END:0,%d' % chan)

    def rollback_only(self, chan):
        """
        P1 B<n> while ANOTHER slot is in the head: slot n can only sit in the AMS (its buffer, after a colour change
        or a park). Only that slot rolls back onto its spool; the head is left alone. Without this the unload heated,
        drove to the cutter and severed the filament that was loaded -- the wrong one -- and forgot which slot it
        was (audit 2026-11-26). No heating, no homing: nothing at the head moves. Afterwards to rest like a load by
        hand (in MC mode the AMS watches a buffer nothing draws from); a paused print keeps its work mode. Not run
        on a printer yet.
        """
        self.say('arco_ams: slot %d is in the toolhead, not slot %d - only slot %d rolls back, nothing is cut' % (
            self.loaded, chan, chan))
        unit = self.unit_of(chan)                      # only that slot's unit: the loaded one may sit in the other
        self.say('+P1START:0,%d' % chan)
        self.token(self.work_token(), unit=unit, slot=chan)
        self.say('+P1Bn:0,%d' % chan)
        self.say('+B:0,%d' % chan)
        since = self.ams.units[unit].status_seq
        self.slot_token('B', chan)
        self.wait_ams_done('rollback of channel %d' % chan, since, unit=unit)
        self.say('+B:1,%d' % chan)
        self.say('+P1Bn:1,%d' % chan)
        self.end_manual([unit])
        self.say('+P1END:0,%d' % chan)

    def cutter_check(self, chan):
        """
        P11: prove the cutter severs the filament. A full check (measured 2026-11-07) homes, cuts what is
        loaded, parks, loads channel `chan` with a full purge, cuts again, parks and then looks at the toolhead
        sensor: still filament 5 s later = cutter error (+PAUSE:8,<ch>,1). Here the same
        test without the purge in the middle: filament up to the sensor, cut, park, sensor must be clear.
        Slot and loaded slot in different units: each takes MC (the unit of the slot first), the AP after a cut goes
        to the unit of the slot that was cut.
        """
        self.known_head()                           # it cuts what is loaded and parks it with AP: the slot must be known
        first = (self.loaded or chan) if self.ams.sensor.present else None
        self.guard(chan, first)
        units = self.units_of(chan, first)
        pos, _ = self.positions()
        self.say('+P11:0,%d' % chan)
        for u in units:
            self.token('MC', unit=u, slot=chan if u == self.unit_of(chan) else first)
        self.home_if_needed(chan)
        # hot first, like a load: the catch pushes of the feed are extrusions, which a cold nozzle refuses
        back_temp = self.status('extruder').get('target') or 0.
        try:
            with self.kept_state('cutter_check'):
                self.cutter_steps(chan, first, pos)
        except Exception:
            # a step failed: the nozzle must not stay at the check's temperature at idle -- the target from before
            # comes back (not waited for), then the failure is reported as it was
            self.track_after_failure()
            self.quietly('M104 S%d' % back_temp, 'the nozzle after the failed cutter check')
            self.idle_after_failure(units)
            raise
        self.run('M104 S%d' % back_temp)
        self.say('+P11:1,%d' % chan)

    def cutter_steps(self, chan, first, pos):
        """the part of cutter_check after the homing"""
        self.run('M109 S%d' % self.manual_temp(chan))
        self.hop_up()
        self.to_cut(pos)
        if self.ams.sensor.present:                 # something is loaded: cut and park it first
            first = self.loaded or chan                   # cut() forgets what was loaded
            self.cut(first, pos, lift=False)
            self.token('AP', unit=self.unit_of(first), slot=first)
            self.wait_clear(first, self.park_wait + CUT_VERIFY)
            self.to_cut(pos)
        self.feed(chan, prefix='+P11 Tn:0,%d' % chan)
        self.to_cut(pos)
        self.cut(chan, pos, lift=False)
        self.token('AP', unit=self.unit_of(chan), slot=chan)
        self.wait_clear(chan, self.park_wait + CUT_VERIFY)
        self.loaded = None

    # -- the colour change -----------------------------------------------------------------------------------
    def cut_old(self, old, pos):
        """
        The old slot's part of a change: H<old>, cut, G<old>, to the chute while the AMS retracts, the check that the
        strand left the head. (2026-12-14) A check that fails runs the whole block once more inside the same change,
        up to CUT_TRIES presses: a cut that was only just not through used to pause the print until the owner came
        to RESUME it. The first failure is quiet (no +PAUSE:8, nothing raised) and leaves loaded / before_cut as a
        failed cut does, so the next cut() notes the slot again; only the last one says +PAUSE:8 and raises.
        """
        # H<old> opens the change on the AMS side. In prints it was answered within 20 ms (2026-11-06); at
        # idle on the test printer (2026-11-07) it went unanswered for 2 s. It is only the prologue -- G<old>, the actual
        # retract, must answer -- so a silent H is reported and the change goes on.
        # H and G go to the unit of the old slot, T and the EBLOCK pair below to the unit of the new one
        wire_old = self.where(old)[1]
        for attempt in range(1, CUT_TRIES + 1):
            if attempt > 1:
                self.say('arco_ams: the toolhead still sees filament after the cut - cutting once more')
                self.from_chute(pos)
            try:
                self.slot_token('H', old)
            except MotionError:
                self.say('arco_ams: no answer to H%d - going on (the retract G%d must answer)' % (wire_old, wire_old))
            self.to_cut(pos)
            self.cut(old, pos, lift=False)
            self.slot_token('G', old)
            started = self.reactor.monotonic()
            self.to_chute(pos)                                     # while the AMS retracts
            self.wait_moves()
            self.pause(max(0., self.retract_wait - (self.reactor.monotonic() - started)))
            if self.wait_clear(old, CUT_VERIFY, quiet=attempt < CUT_TRIES, cuts=attempt):
                return

    def change_steps(self, old, new, pos, purge_temp, flush):
        """the middle of a change, from the hop to the wipe: everything that can fail on the AMS side"""
        self.hop_up()
        if old is not None:
            self.cut_old(old, pos)
        elif self.ams.sensor.present:
            # Filament in the head but no channel known for it (loaded by hand, or before arco_ams kept track).
            # Cutting it and parking is not enough: without G<that channel> it stays in the shared path and blocks
            # the next one (seen on the test printer 2026-11-07). change() refuses that before anything moves
            # (known_head, 2026-12-01); this is left for a sensor that read nothing then and filament now.
            self.loaded = UNKNOWN
            raise MotionError(UNKNOWN_TEXT, key='unknown_slot')
        else:
            self.to_chute(pos)
        self.run('M109 S%d\nM83\nG1 E9 F150' % purge_temp)        # hot, then push the cut stub out
        self.feed(new, old=old)
        # Its filament is in the head from here on, whatever fails next (the port, the purge, the wipe). It used to
        # count as loaded only at the very end: after such a failure the head held filament of "no slot", also
        # after a restart, and every further change paused with "filament from an unknown channel" (audit 2026-11-27).
        self.loaded = new
        self.token('AT+EBLOCKCHECK', wait_reply=False, unit=self.unit_of(new), slot=new)
        self.say('+MSG:1,0,%d,%d' % (old if old is not None else -1, new))
        length = self.prime + (flush if old is not None else self.first_load)
        self.say('arco_ams: purge %.1f mm (prime %.0f + %s %.1f)' % (
            length, self.prime, 'flush' if old is not None else 'first load', length - self.prime))
        self.purge(length, pos)
        self.wipe(pos)

    def mode_for(self, slot):
        """
        A change in a print into a unit other than unit 1 that did not take the job's work mode at the print start
        (not connected or silent then, to_other_units): it gets it now, before anything moves -- a silent unit stops
        the change here, not after the cut. Unit 1 is left as it was -- its work mode comes from the print start, as
        with one unit -- unless the work mode is owed (work_mode_due) and unit 1 has not taken it since.
        """
        unit = self.unit_of(slot)
        token = {1: 'MC', 2: 'MA'}.get(self.ams.watch.mode)
        if token is None or unit in self.work_units or not self.printing():
            return
        if unit == 0 and not self.work_mode_due:
            return
        # (2026-12-14) unit 1 too when its work mode is owed in a running print: its port opened again inside the
        # job (ArcoAms._on_link) and it presumably restarted at rest. In a pause RESUME sends it (_change_again,
        # _work_mode_again); a change by hand in the pause sends it here first as well.
        self.say('arco_ams: %s has not taken the work mode of this print - %s first' % (
            self.ams.unit_name(unit, slot), token))
        self.token(token, unit=unit, slot=slot)
        if unit == 0 and self.running():
            self.work_mode_due = False

    def change_undo(self, back_temp, restore_fans):
        """
        A change that failed half way must not leave its own settings behind. It did: the purge temperature, both
        fans off and relative extrusion stayed, and after RESUME the print went on like that (audit 2026-11-26).
        The head stays where it is -- sending a nozzle in an unknown state back onto the part helps nobody.
        failed_state names the saved state that still holds the print's position; the pause that follows takes it
        over (ArcoAms.pause_after_failure), so RESUME returns to the part and not to where the change stopped,
        a hop above the layer.
        """
        self.track_after_failure()
        try:
            self.run('M104 S%d\n%s\nRESTORE_GCODE_STATE NAME=arco_ams_change' % (back_temp, restore_fans))
        except Exception as e:           # noqa: BLE001 -- the failure that brought us here is the one to report
            log.warning('arco_ams: restoring after the failed change: %s', e)
        self.failed_state = 'arco_ams_change'

    def no_ams_job(self, err, slot):
        """
        (2026-12-14) A change refused in a job without the AMS work mode (P0 M1 / M2 never came) because the AMS is
        not there: the port refusal of guard(), or an unknown head on a printer whose AMS is not there either (the
        usual state of a printer without an AMS: filament fed by hand, no slot on record -- known_head refuses before
        guard would). The unknown head is refused all the same; only the change is not owed then.
        """
        if self.ams.watch.mode in (1, 2):
            return False
        if err.key == 'port':
            return True
        if err.key != 'unknown_slot':
            return False
        try:
            self.guard(slot)
        except MotionError as e:
            return e.key == 'port'
        return False

    def change(self, new, temp=None):
        """
        T<n> with an AMS. Wire: H<old>, cut, G<old>, T<new>, EBLOCKCHECK, EBLOCKEND (as measured). Head: hop,
        straight to the back, cut there, chute, push out the stub, catch the new filament, one purge, wipe.
        temp: the purge temperature of a change at idle (swap_manual), instead of the print's target + offset.
        Old and new slot in different units: the old one is pulled back by its unit (H, G), the new one fed by its
        own (T, EBLOCKCHECK / END). In a print both keep their work mode; the end of the print (P2 A7) sends every
        unit to rest.
        """
        owed_before = self.pending_change
        if temp is None and self.printing():
            # (2026-11-30) owed to the print until the new filament is in: a change that failed paused the print,
            # and a plain RESUME printed on with the slot from before. RESUME runs it again first
            # (ArcoAms._change_again), with the flush and temperature it was prepared with. A change by hand
            # (swap_manual, temp given) is not noted as owed; once its filament is in it clears what is owed like
            # any change, and in a paused print swap_manual settles the rest (settle_by_hand, 2026-12-14).
            self.pending_change = (new, self.next_flush, self.next_temp)
        # (2026-12-01) after the owed change is noted: refused for an unknown slot, RESUME tries it again once the
        # slot is named (ARCO_AMS_SET_LOADED) or the head is empty
        try:
            self.known_head()
            self.guard(self.loaded, new)
        except MotionError as e:
            if self.pending_change is not owed_before and self.no_ams_job(e, new):
                # (2026-12-14) a job without the AMS work mode (no P0 M1 / M2: a file that did not call the kit's
                # start macro) on a printer whose AMS is not there: every RESUME ran the owed change again and
                # failed the same way, only cancel was left. The print pauses once; RESUME prints on with the
                # filament in the head. In the work modes the job needs the change and it stays owed.
                self.pending_change = owed_before
                self.say('arco_ams: this print has no AMS work mode and the AMS is not there - the change to slot '
                         '%d is not owed, RESUME prints on with the filament in the toolhead' % new)
            raise
        old = self.loaded
        if old == new and self.ams.sensor.present is not False:
            self.pending_change = None
            # (2026-12-14) nothing to change, so nothing to purge: the flush and temperature prepared for this change
            # stood for the next one (the start T<n> of the next print purged with them). A refusal further down
            # keeps them: in a print the owed change holds them, at idle the T<n> after heating wants them.
            self.next_flush = self.next_temp = None
            self.start_prime(new)                 # at the start of a print only; nothing otherwise
            return
        # (2026-12-14) a slot the AMS reports empty is refused before anything is cut: a change that cannot be
        # completed must not cut the slot in the head
        self.refuse_empty(new)
        if old == new:
            # The slot counts as loaded but the toolhead sensor is empty: it ran out (or broke) and the print was
            # cancelled. Skipping here sent nothing to the AMS and the next print started with an empty head --
            # stopped after 90 s by the empty-start check (field report, 2026-11-25). Load it like a first load.
            self.say('arco_ams: slot %d counts as loaded but the toolhead is empty - loading it again' % new)
            self.loaded = old = None
        if not self.homed():
            raise MotionError('not homed - a tool change needs known X/Y/Z (G28 first)', key='not_homed')
        # (2026-12-14) refused before anything is touched, like the unhomed head: a T<n> by hand after the idle
        # timeout switched the nozzle off met Klipper's "Extrude below minimum temp" on the opening retract, and
        # the change left relative extrusion and its saved state behind. Not heated here: in a long pause the
        # print's temperature is not known at this point; the callers that know it heat first (swap_manual,
        # RESUME before _change_again).
        cold = self.too_cold(self.status('extruder').get('temperature'))
        if cold is not None:
            raise cold
        self.mode_for(new)
        pos, _ = self.positions()
        purge_temp, back_temp = self.temps(self.next_temp)
        if temp:
            purge_temp = temp
        flush = self.next_flush if self.next_flush is not None else 110. * self.bucket
        self.next_flush = self.next_temp = None
        restore_fans = self.fans()
        back_to = list(self.status('gcode_move').get('gcode_position') or [])[:3]
        # the display shows the change from here ("colour change -> slot n") until +T:1,<n> at the end
        self.say('arco_ams: change to channel %d' % new)
        self.failed_state = None
        self.run('SAVE_GCODE_STATE NAME=arco_ams_change')
        try:
            # (2026-12-14) inside the try: a retract Klipper refuses is undone like every other failure of the
            # change; the saved state stays in front, the undo restores it
            self.run('M83\nG1 E-2 F1800\nM104 S%d' % purge_temp)
            self.change_steps(old, new, pos, purge_temp, flush)
            self.run('M104 S%d\n%s' % (back_temp, restore_fans))
            self.wait_moves()
            self.token('AT+EBLOCKEND', wait_reply=False, unit=self.unit_of(new), slot=new)
            self.pending_change = None            # the new filament is in and purged: nothing more is owed
            self.say('+MSG:1,1,%d,%d' % (old if old is not None else -1, new))
            # back over the print at the hop height, THEN down -- left at the waiting area, the head would let the
            # slicer cross the part at layer height. Inside the try (2026-11-30): a way back that failed skipped
            # the restore, and the pause took over the wiper position and the change's relative extrusion.
            if len(back_to) == 3:
                self.run('G90\nG1 X%.3f Y%.3f F%d\nG1 Z%.3f F600' % (back_to[0], back_to[1], self.travel_f,
                                                                    back_to[2]))
        except Exception:
            # every failure, not only the driver's own (2026-11-27): a G-code error inside the change -- the cut
            # macro raising, a move out of range -- left the purge temperature, the fans off and relative
            # extrusion behind exactly like a MotionError did before the audit of 2026-11-26
            self.change_undo(back_temp, restore_fans)
            raise
        self.run('RESTORE_GCODE_STATE NAME=arco_ams_change')
        self.loaded = new
        self.say('+T:1,%d' % new)

    def change_again(self, mode_token=None):
        """
        RESUME of a print whose change failed (pending_change, 2026-11-30): the same change once more, from the
        pause, with the flush and temperature it was prepared with. mode_token: the job's work mode (MC / MA) for
        the units of both slots first -- a load or unload by hand in the pause left the AMS at rest (end_manual).
        A failure raises like any change and leaves the change owed.
        """
        slot, flush, temp = self.pending_change
        self.known_head()                          # before the work mode goes out (2026-12-01)
        if mode_token:
            old = self.loaded
            self.guard(old, slot)
            for u in self.units_of(old, slot):
                self.token(mode_token, unit=u, slot=slot if u == self.unit_of(slot) else old)
        self.next_flush, self.next_temp = flush, temp
        try:
            self.change(slot)
        finally:
            self.next_flush = self.next_temp = None   # kept in pending_change; never left for another change
