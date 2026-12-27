# arco_ams/state.py -- Arco Unbound
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE).
#
# What we know about each AMS unit and about the toolhead filament sensor. Pure Python, no Klipper imports.
import collections
import json

# Key order of the status line (established format, 2026-11-05).
P114_KEYS = ('dev_id', 'active_dev_id', 'dev_mode', 'cache_empty', 'cache_full', 'cache_exist',
             'mc_state', 'ma_state', 'entry_state', 'park_state')
CHANNELS = 4


class UnitState(object):
    def __init__(self, unit):
        self.unit = unit                 # 0-based
        self.open = False
        self.status = None               # last decoded 'R' frame
        self.status_seq = 0              # +1 per frame, so a waiter can tell "fresh" from "old"
        self.status_time = None
        self.version = None              # last version line
        self.events = collections.deque(maxlen=32)
        self.replies = collections.deque(maxlen=32)   # (seq, reply report), newest last
        self.reply_seq = 0

    def on_report(self, report, eventtime):
        kind = report.get('type')
        if kind == 'status':
            self.status = report
            self.status_seq += 1
            self.status_time = eventtime
        elif kind == 'version':
            self.version = report
        elif kind == 'event':
            self.events.append(report)
        elif kind == 'reply':
            self.reply_seq += 1
            self.replies.append((self.reply_seq, report))

    def on_closed(self):
        self.open = False
        self.status = None
        self.version = None

    def p114_dict(self):
        """the status line's fields; entry_state -1 = no frame from the AMS (what arcoscreen reads as 'no AMS')"""
        st = self.status
        if st is None:
            out = collections.OrderedDict((k, 0) for k in P114_KEYS)
            out['dev_id'] = out['active_dev_id'] = -1
            out['entry_state'] = out['park_state'] = -1
            return out
        out = collections.OrderedDict()
        for k in P114_KEYS:
            v = st.get(k, 0)
            out[k] = int(v) if isinstance(v, bool) else v
        return out

    def p114_line(self):
        return json.dumps(self.p114_dict())

    def slots(self):
        """per channel: filament seen at the entry or the park sensor (bit 0 = channel 1)"""
        st = self.status
        if st is None:
            return [False] * CHANNELS
        mask = st['entry_state'] | st['park_state']
        return [bool(mask >> i & 1) for i in range(CHANNELS)]


class FilamentSensor(object):
    """
    Toolhead filament sensor: an analog value (0..1). HIGH = EMPTY, LOW = filament (measured
    2026-11-06: 0.468 with an empty toolhead; "no filament" at or above 0.363).

    The config names do not say that: `fila_exist_value` (0.476) sits next to the EMPTY reading. We keep
    the names so the section copies over, and decide: threshold = the midpoint of the two
    values (0.363 on this printer). Our addition is a hysteresis band of
    10 % of their distance around it, so a value hovering at the threshold does not flip the state.
    """

    def __init__(self, exist_value, empty_value):
        if empty_value >= exist_value:
            raise ValueError('fila_empty_value must be below fila_exist_value')
        self.exist_value = exist_value
        self.empty_value = empty_value
        self.threshold = (exist_value + empty_value) / 2.
        self.band = (exist_value - empty_value) * 0.1
        self.value = None
        self.present = None
        self.changes = 0

    def update(self, value):
        """returns True when the present/absent state changed"""
        self.value = value
        new = self.present
        if value <= self.threshold - self.band:
            new = True
        elif value >= self.threshold + self.band:
            new = False
        if new is None or new == self.present:
            return False
        first = self.present is None
        self.present = new
        self.changes += 1
        return not first

    def instant(self):
        """present/absent from the last value alone (no hysteresis), for a one-off query"""
        return None if self.value is None else self.value < self.threshold
