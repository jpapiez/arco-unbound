# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Maintenance counters for our own panel (`maint` page): hours of printing since the last service.

The odometer is Moonraker's job history (`server.history.totals` -> `job_totals.total_print_time`, seconds of
actual printing, updated when a job ends); without the history component the host counts printing time itself.
Each task keeps its own baseline, so "done" restarts only that counter. State lives in arcoscreen's settings
file (key `maint`); a factory reset starts every counter fresh.

Defaults (DISPLAY-PLAN §10): clean / check the linear rails every 200 h, lubricate them every 500 h (and at
least every 6 months, grease ages), check the belt tension every 200 h. Intervals are picked on the panel from
INTERVALS; every task can be switched off. A reminder that is put off comes back after 10 more hours of
printing or 2 days, whichever is first.
"""
import time

TASKS = (   # key, default hours, max days (None = hours only)
    ('rails_clean', 200, None),
    ('rails_lube', 500, 180),
    ('belts', 200, None),
)
INTERVALS = (50, 100, 200, 300, 500, 1000)
SNOOZE_HOURS = 10
SNOOZE_DAYS = 2


class Maintenance(object):
    def __init__(self, settings, clock=time.time):
        self.settings = settings
        self.clock = clock
        self.total = None                    # seconds of printing, from the history (or counted here)

    # ------------------------------------------------------------------ state
    def _data(self):
        data = self.settings.get('maint') or {}
        changed = False
        for key, hours, _ in TASKS:
            t = data.get(key)
            if not isinstance(t, dict):
                t = {'on': True, 'hours': hours}
                data[key] = t
                changed = True
            if 'base' not in t and self.total is not None:      # start counting from now, not from the past
                t['base'] = self.total
                # a "done" before the first history read keeps the day it was marked (done(), 2026-12-14)
                t.setdefault('since', self.clock())
                changed = True
        if changed:
            self.settings.set('maint', data)
        return data

    def _save(self, data):
        self.settings.set('maint', data)

    def update_total(self, seconds):
        self.total = float(seconds)
        self._data()

    def task(self, i):
        key = TASKS[i][0]
        return key, self._data()[key]

    # ------------------------------------------------------------------ queries
    def used_hours(self, i):
        _, t = self.task(i)
        if self.total is None or 'base' not in t:
            return 0.0
        return max(0.0, (self.total - t['base']) / 3600.0)

    def days(self, i):
        _, t = self.task(i)
        return max(0.0, (self.clock() - t.get('since', self.clock())) / 86400.0)

    def remaining_hours(self, i):
        _, t = self.task(i)
        return t['hours'] - self.used_hours(i)

    def is_due(self, i, ignore_snooze=False):
        key, t = self.task(i)
        if not t.get('on') or self.total is None or 'base' not in t:
            return False
        max_days = TASKS[i][2]
        due = self.used_hours(i) >= t['hours'] or (max_days is not None and self.days(i) >= max_days)
        if not due or ignore_snooze:
            return due
        snoozed = self.total < t.get('snooze_total', 0) and self.clock() < t.get('snooze_time', 0)
        return not snoozed

    def due(self):
        return [i for i in range(len(TASKS)) if self.is_due(i)]

    # ------------------------------------------------------------------ actions (panel)
    def toggle(self, i):
        key, t = self.task(i)
        data = self._data()
        data[key]['on'] = not t.get('on')
        self._save(data)

    def cycle_interval(self, i):
        key, t = self.task(i)
        data = self._data()
        cur = t['hours']
        nxt = next((h for h in INTERVALS if h > cur), INTERVALS[0])
        data[key]['hours'] = nxt
        self._save(data)

    def done(self, indexes):
        data = self._data()
        for i in indexes:
            key = TASKS[i][0]
            data[key]['since'] = self.clock()
            if self.total is not None:
                data[key]['base'] = self.total
            else:
                # (2026-12-14, audit 5 P5-3) the history not read yet (right after the start): a baseline of 0 h
                # made the task due again at the first read (a printer with 305 h counted 305 h since "done").
                # Without a baseline the task waits for the first total, and _data takes that as its start.
                data[key].pop('base', None)
            data[key].pop('snooze_total', None)
            data[key].pop('snooze_time', None)
        self._save(data)

    def snooze(self, indexes):
        data = self._data()
        for i in indexes:
            key = TASKS[i][0]
            data[key]['snooze_total'] = (self.total or 0.0) + SNOOZE_HOURS * 3600
            data[key]['snooze_time'] = self.clock() + SNOOZE_DAYS * 86400
        self._save(data)
