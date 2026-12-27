# arco_ams/watch.py -- the toolhead filament sensor during a print (P6).
#
# Two checks, one timer:
#
#   runout       The sensor read filament during this job and now reads none, for runout_delay seconds,
#                while no arco_ams sequence owns the head. A tool change cuts and retracts on purpose, so
#                anything inside a sequence is left alone.
#   empty start  The sensor has not read filament once in this job, and the job has printed for
#                empty_start_delay seconds (print_stats.print_duration: counted from the first extrusion,
#                pauses left out). Covers a print that starts with nothing loaded: there is no "change" to
#                notice then. The kit's earlier arco_fila_status did this; under arco_ams it
#                reads nothing (it read the earlier AMS module's sensor), so arco_ams does it itself.
#
# Either one hands over to UNBOUND_FILA_EMPTY MODE=<work mode> when that macro exists (the kit's #@FEAT
# fila_empty_action: PAUSE in AMS modes, M600 standalone when hot), else PAUSE. Deciding stays in the macro.
#
# Auto-refill (P8, off unless switched on with ARCO_AMS_REFILL ENABLE=1, kept in save_variables):
#
#   refill       A print of one colour with the AMS: work mode 2 (P0 M2: the kit's start for a file whose project
#                lists one filament), or work mode 1 with a file that uses one of several listed (2026-12-25,
#                one_colour; the work mode itself stays, so slots and changes go as in every such print). Printing, no
#                sequence running: the loaded channel's ENTRY sensor at the AMS clears for refill_delay
#                seconds -- the end of that spool has passed the AMS entry, the AMS still holds the tail. Then
#                the normal tool change to slot <next> runs (_ARCO_AMS_REFILL SLOT=<next>: the T<n> handler with
#                the slot as given, past ARCO_AMS_MAP; cut, the old channel pulls its tail back, the next channel
#                feeds) with only the prime as purge (ARCO_AMS_PREPARE FLUSH=0: same material). "next" = the
#                next channel after the loaded one, in the same AMS unit, that has filament (entry or park
#                sensor; next_channel says why never one of another unit), passing over a slot whose load
#                temperature on record differs from the empty one's (2026-12-14: another material), and a slot the
#                slicer's project lists with another colour or material (2026-12-25, listed_apart). None left: one
#                message, and the toolhead runout above pauses the print when the filament runs out there.
#                Untested on the printer (2026-11-08): whether the AMS in MA mode feeds the next slot by itself
#                is still open.
import logging

from . import state

log = logging.getLogger(__name__)

SENSOR_STALE = 3.0      # s without an ADC sample -> the reading counts as unknown, nothing is decided on it


class FilamentWatch(object):
    def __init__(self, ams, config):
        self.ams = ams
        self.printer = ams.printer
        self.reactor = ams.reactor
        self.enabled = config.getboolean('runout_watch', True)
        self.interval = config.getfloat('runout_check_interval', 0.5, minval=0.1, maxval=5.)
        self.runout_delay = config.getfloat('runout_delay', 1.5, minval=0., maxval=60.)
        self.empty_start_delay = config.getfloat('empty_start_delay', 90., minval=10., maxval=3600.)
        self.mode = 0                   # P0 M<n> of this job: 1 AMS multi-colour, 2 AMS refill, 3 standalone
        self.in_job = False
        self.refill = config.getboolean('refill', False)      # ARCO_AMS_REFILL switches it (save_variables)
        self.refill_delay = config.getfloat('refill_delay', 1.0, minval=0., maxval=30.)
        self._reset()
        self._timer = None

    def _reset(self):
        self.seen = False               # the sensor read filament during this job
        self.start_checked = False
        self.empty_since = None
        self.tripped = None             # 'runout' / 'empty start' once acted on, until filament is back
        self.spool_empty_since = None   # refill: since when the loaded channel's entry sensor is clear
        self.refill_for = None          # refill: the channel already handled (once per run-out spool)
        self.refills = 0                # refill: changes made in this job

    def start(self):
        if self.enabled and self.ams.mcu_adc is not None and self._timer is None:
            self._timer = self.reactor.register_timer(self._tick, self.reactor.NOW)

    def stop(self):
        if self._timer is not None:
            self.reactor.unregister_timer(self._timer)
            self._timer = None

    # -- the check ---------------------------------------------------------------------------------------
    def resumed(self):
        """
        RESUME lets the print go on (ArcoAms' hook, 2026-12-14): a runout that was acted on may trip again. `tripped`
        used to clear only once the sensor saw filament, so a print resumed with an empty head printed nothing to its
        end. The runout delay starts afresh; the empty-start check stays done (start_checked).
        """
        self.tripped = None
        self.empty_since = None

    def _job(self, eventtime):
        ps = self.printer.lookup_object('print_stats', None)
        if ps is None:
            return None, 0.
        st = ps.get_status(eventtime)
        return st.get('state'), st.get('print_duration') or 0.

    def _tick(self, eventtime):
        try:
            self.check(eventtime)
        except Exception:
            log.exception('arco_ams: filament watch')
        return eventtime + self.interval

    def check(self, eventtime):
        state, printed = self._job(eventtime)
        if state not in ('printing', 'paused'):
            if self.in_job:                           # the job ended: next one starts from scratch
                self._reset()
                self.mode = 0
                self.in_job = False
                self.ams.motion.pause_temp = None     # a cancelled pause's target must not heat the next print
                self.ams.refilled = {}                # the refill's redirect was for that job only
                # nor the target _UNBOUND_IDLE_TIMEOUT kept (a paused print that ended without PRINT_END). This runs
                # in the watch's timer: the G-code goes through a callback that never raises into the reactor
                self.ams._forget_pause_nozzle(later=True)
            return
        self.in_job = True
        if state == 'paused':
            self.empty_since = None
            return
        if self.ams.motion.busy:                      # a sequence owns the head (cut, retract, feed)
            self.empty_since = None
            self.spool_empty_since = None
            return
        self.check_refill(eventtime)
        present = self.ams.sensor.present
        if present is None or eventtime - self.ams.sensor_time > SENSOR_STALE:
            self.empty_since = None
            return
        if present:
            self.seen = True
            self.empty_since = None
            self.tripped = None
            return
        if self.tripped:
            return
        if self.seen:
            if self.empty_since is None:
                self.empty_since = eventtime
            if eventtime - self.empty_since >= self.runout_delay:
                self._act('runout', 'the toolhead sensor lost the filament (runout)')
        elif not self.start_checked and printed >= self.empty_start_delay:
            self.start_checked = True
            self._act('empty start', 'no filament reached the toolhead sensor in %.0f s of printing'
                      % self.empty_start_delay)

    # -- auto-refill (P8) ---------------------------------------------------------------------------------
    def _place(self, chan):
        """(unit index, place 1..4 in that unit's frame) of a slot, None for a slot no configured unit has"""
        if not chan:
            return None
        try:
            unit = self.ams.route(chan)[0]
        except Exception:                                   # MotionError: not a slot of this printer
            return None
        return unit, chan - unit * state.CHANNELS

    def one_colour(self, eventtime):
        """
        The job prints with one filament and the AMS feeds it. The slicer calls a file multicolour (P0 M1) as soon as
        its project lists several filaments; unbound_filecheck counts the ones it uses (0 = not known: no refill).
        """
        if self.mode != 1:
            return self.mode == 2
        check = self.printer.lookup_object('unbound_filecheck', None)
        return check is not None and check.get_status(eventtime).get('colours') == 1

    def listed_apart(self, chan, eventtime):
        """
        The slots that are no spare for slot `chan`: the slicer's project does not list them with the same colour and
        material (filament n of the project is slot n). A project of one filament says nothing about the other slots:
        none. Several listed, but not known which: all of them.
        """
        check = self.printer.lookup_object('unbound_filecheck', None)
        listed = (check.get_status(eventtime).get('filaments') if check is not None else None) or []
        if self.mode != 1 and len(listed) < 2:
            return []
        entry = dict(enumerate(listed, 1))
        return [n for n in range(1, len(self.ams.units) * state.CHANNELS + 1)
                if chan not in entry or entry.get(n) != entry[chan]]

    def check_refill(self, eventtime):
        chan = self.ams.motion.slot                  # UNKNOWN (2026-12-01): no slot whose spool could run out
        place = self._place(chan)
        st = self.ams.units[place[0]].status if place else None
        if not (self.refill and chan and st and self.one_colour(eventtime)):
            self.spool_empty_since = None
            return
        if st['entry_state'] >> (place[1] - 1) & 1:        # filament at the loaded channel's AMS entry
            self.spool_empty_since = None
            if self.refill_for == chan:
                self.refill_for = None
            return
        if self.refill_for == chan:
            return
        if self.spool_empty_since is None:
            self.spool_empty_since = eventtime
        if eventtime - self.spool_empty_since < self.refill_delay:
            return
        self.refill_for = chan
        self.spool_empty_since = None
        say = self.ams.gcode.respond_info
        skip = self.listed_apart(chan, eventtime)
        nxt, other = self.next_channel(chan, skip), []
        if nxt is None and self.next_channel(chan) is not None:
            say('arco_ams: spool %d ran out at the AMS and no other slot with filament has its colour and material in '
                'the slicer project - the print goes on until the toolhead runout pauses it' % chan)
            return
        own = self.slot_temp(chan)
        while nxt is not None and own and self.slot_temp(nxt) and self.slot_temp(nxt) != own:
            # (2026-12-14) both load temperatures known and different: another material, never taken
            other.append(nxt)
            nxt = self.next_channel(chan, skip + other)
        if nxt is None and other:
            say('arco_ams: spool %d ran out at the AMS and the other slots with filament hold another material (%s, '
                'by the load temperature) - the print goes on until the toolhead runout pauses it'
                % (chan, ', '.join('slot %d: %d C' % (s, self.slot_temp(s)) for s in other)))
            return
        if nxt is None:
            say('arco_ams: spool %d ran out at the AMS and no other slot has filament - the '
                'print goes on until the toolhead runout pauses it' % chan)
            return
        unknown = [s for s in (chan, nxt) if not self.slot_temp(s)]
        if unknown:
            say('arco_ams: the material of %s is not known (no load temperature on record) - the auto-refill takes '
                'slot %d as the same material' % (('slot %d' % unknown[0]) if len(unknown) == 1 else
                                                  'slots %d and %d' % tuple(unknown), nxt))
        self.refills += 1
        say('arco_ams: spool %d ran out at the AMS - auto-refill from slot %d%s' % (
            chan, nxt, ' (%s: another material)' % ', '.join('slot %d' % s for s in other) if other else ''))
        # by slot, not as T<nxt-1>: a T goes through ARCO_AMS_MAP's tool -> slot map and could load another slot
        self.reactor.register_callback(lambda e: self._run('ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=%d' % nxt))

    def next_channel(self, chan, skip=()):
        """
        The next slot after `chan` in the SAME unit that has filament, as a host slot number; slots in `skip` are
        passed over. Never one of another unit: the refill takes the next spool as the same material, and nothing
        here knows the material of a slot beyond the load temperature save_variables keeps per slot (slot_temp), so
        crossing into another unit would be a guess.
        """
        place = self._place(chan)
        if place is None:
            return None
        unit, own = place
        slots = self.ams.units[unit].slots()
        n = len(slots)
        for k in range(1, n):
            c = (own - 1 + k) % n + 1
            if slots[c - 1] and c + unit * state.CHANNELS not in skip:
                return c + unit * state.CHANNELS
        return None

    def slot_temp(self, slot):
        """
        (2026-12-14) The load temperature on record for a slot (save_variables arco_ams_temp<n>, as Motion.manual_temp
        reads it): 230 / 250 / 270 for the material classes the display offers, any other value from a load by
        console; 0 = not known (never loaded with a material named, or the spool went out).
        """
        try:
            return float(self.ams.motion.saved().get('arco_ams_temp%d' % slot) or 0.)
        except (TypeError, ValueError):
            return 0.

    def _act(self, what, why):
        self.tripped = what
        self.empty_since = None
        ex = self.printer.lookup_object('extruder', None)
        if ex is not None:                                  # for the refeed on RESUME, should the heater cool down
            target = ex.get_status(self.reactor.monotonic()).get('target') or 0.
            if target > 0:
                self.ams.motion.pause_temp = target
        s = self.ams.sensor
        msg = 'arco_ams: %s (sensor %.4f, threshold %.4f, mode %d)' % (why, s.value, s.threshold, self.mode)
        self.ams.gcode.respond_info(msg)                    # also lands in klippy.log
        action = 'PAUSE'
        # ARCO_FILA_EMPTY: its name until 2026-11-19, still in an AddOn.cfg written before the rename
        for name in ('UNBOUND_FILA_EMPTY', 'ARCO_FILA_EMPTY'):
            if self.printer.lookup_object('gcode_macro ' + name, None) is not None:
                action = '%s MODE=%d' % (name, self.mode)
                break
        self.reactor.register_callback(lambda e: self._run(action))

    def _run(self, action):
        try:
            self.ams.gcode.run_script(action)
        except Exception:
            log.exception('arco_ams: %s failed', action)

    def get_status(self):
        return {'enabled': self.enabled and self._timer is not None, 'mode': self.mode, 'armed': self.seen,
                'tripped': self.tripped, 'refill': self.refill, 'refills': self.refills}
