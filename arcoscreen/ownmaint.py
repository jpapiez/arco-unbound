# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Maintenance page and reminders (mixin for ownpanel.OwnScreen; the counters are maint.py).
"""
import asyncio
import logging

from . import maint, own_hmi

log = logging.getLogger('arcoscreen.ownmaint')

PICS = own_hmi.PICTURES

# One-time repair of counters the old start-up fault left behind (audit 2026-11-26): a history call that failed
# right after the start stored the local odometer (`maint_local`, mostly 0) as every task's baseline; the real
# history read minutes later then made every task due at once, and that is still stored in `maint`.
REPAIR_DONE = 'maint_repair'         # settings: the check has been made on this printer (it never runs again)
REPAIR_NOTE = 'maint_repair_note'    # settings: the counters were restarted, the notice is still to be shown
REPAIR_SAME = 2.0                    # s: the faulty baselines were all set in one pass (their `since` this close)
HISTORY_PAGE, HISTORY_PAGES = 100, 40   # server.history.list: jobs per call, calls at most

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'maint_fix_t': ('Wartungszähler neu gestartet', 'Maintenance counters restarted', '维护计数器已重新开始',
                    '維護計數器已重新開始', "Compteurs d'entretien redémarrés",
                    'Contadores de mantenimiento reiniciados'),
    'maint_fix_b': ('Die Wartungszähler wurden neu gestartet, weil sie durch einen Fehler alle gleichzeitig fällig '
                    'waren. Ab jetzt zählt jedes Intervall neu.',
                    'The maintenance counters were restarted because a fault had made them all due at the same '
                    'time. Every interval counts from now on.',
                    '由于一个错误导致所有维护项目同时到期，维护计数器已重新开始。从现在起每个间隔重新计算。',
                    '由於一個錯誤導致所有維護項目同時到期，維護計數器已重新開始。從現在起每個間隔重新計算。',
                    "Les compteurs d'entretien ont été redémarrés : une erreur les rendait tous dus en même temps. "
                    'Chaque intervalle repart de maintenant.',
                    'Los contadores de mantenimiento se han reiniciado porque un error los hizo vencer todos a la '
                    'vez. Cada intervalo cuenta de nuevo desde ahora.'),
}


class MaintMixin:
    def maint_name(self, i):
        return self.msg('m_' + maint.TASKS[i][0])

    def render_maint(self):
        p, m = self.panel, self.maint
        base = PICS['maint_base'] + self.picset * PICS['maint_stride']
        for i, (key, _, max_days) in enumerate(maint.TASKS):
            n = i + 1
            _, t = m.task(i)
            p.set('maint.b_iv%d.txt' % n, '%d h' % t['hours'])
            p.set('maint.p_chk%d.pic' % n, base + (9 if t.get('on') else 8))
            if not t.get('on'):
                st = self.msg('m_off')
            elif m.is_due(i, ignore_snooze=True):
                st = self.msg('m_due', round(m.used_hours(i)))
            elif max_days:
                st = self.msg('m_left_days', max(0, round(m.remaining_hours(i))), max(0, round(max_days - m.days(i))))
            else:
                st = self.msg('m_left', max(0, round(m.remaining_hours(i))))
            p.set('maint.t_st%d.txt' % n, st)
        for name, key in (('b_belt', 'm_run_belt'), ('b_idler', 'm_run_idlers')):    # display 0.6.7
            if p.exists('maint', name):
                p.set('maint.%s.txt' % name, self.msg(key))

    # ------------------------------------------------------------------ belt tension and idler cleaning (0.6.7)
    # 2026-11-18: both were Mainsail macros only. BELT_TENSION homes when needed and parks where both belt
    # spans are equal; the display then says how to tension. CLEAN_IDLERS SIDE=left|right turns the pulleys in passes
    # (a delayed G-code loop) until CLEAN_IDLERS_STOP; the dialog counts the passes from the macro's variables.
    def maint_run(self, what):
        if self.refuse_printing('maint'):
            return
        if what == 'belt':
            async def go():
                self.prog_start()
                self.prog_show(self.msg('mb_t'), self.msg('mb_moving'), None, back='maint')
                try:
                    await self.gcode('BELT_TENSION', timeout=600)
                except Exception as e:
                    self.prog_end()
                    self.info(self.msg('mb_t'), self.call_error_text(e), back='maint', worm=True)
                    return
                self.prog_end()
                self.info(self.msg('mb_done_t'), self.msg('mb_done_b'), back='maint', worm='idea')
            self.confirm(self.msg('mb_t'), self.msg('mb_b'), action=go, worm='think',
                         guard=lambda: not self.refuse_printing('maint'))
            self.confirm_back = 'maint'
        elif what == 'idlers':
            sides = (('left', 'mi_left'), ('right', 'mi_right'))

            # a coroutine function, as confirm() expects: the tap spawns what on_choice returns (a plain function
            # returned None there, and the spawn raised TypeError in the touch handler)
            async def chosen(i):
                await self.idler_start(sides[i][0])
            self.confirm(self.msg('mi_t'), '', choices=[(self.msg(k), self.msg('mi_side_s')) for _, k in sides],
                         on_choice=chosen, worm='think', guard=lambda: not self.refuse_printing('maint'))
            self.confirm_back = 'maint'

    async def idler_start(self, side):
        self.idler_job = {'side': side, 'started': False, 'seq': None}
        self.idler_dialog(0)
        try:
            await self.gcode('CLEAN_IDLERS SIDE=%s' % side, timeout=600)   # homes, parks, arms the loop
        except Exception as e:
            self.idler_job = None
            self.info(self.msg('mi_t'), self.call_error_text(e), back='maint', worm=True)

    def idler_dialog(self, passes):
        job = getattr(self, 'idler_job', None)
        if not job or job.get('stopping'):                   # Stop pressed: the pass ends, no dialog comes back
            return
        body = self.msg('mi_run_b', self.msg('mi_' + job['side']), passes)
        if job['seq'] is not None and job['seq'] == getattr(self, 'confirm_seq', None) \
                and self.panel.current_page == 'confirm':
            self.panel.set('confirm.t_body.txt', body)          # the same dialog: only the pass count moves
            return

        def stop():
            job['stopping'] = True
            self.spawn(self.gcode('CLEAN_IDLERS_STOP'))
        self.confirm(self.msg('mi_run_t'), body, yes=False, no=stop, no_label=self.msg('mi_stop'), worm=True)
        self.confirm_back = 'maint'
        job['seq'] = self.confirm_seq

    def idler_view(self):
        """the CLEAN_IDLERS variables changed: count the passes; the loop ended -> the dialog goes"""
        job = getattr(self, 'idler_job', None)
        if not job:
            return
        v = self.state.get('gcode_macro CLEAN_IDLERS', {}) or {}
        if int(v.get('running') or 0):
            job['started'] = True
            self.idler_dialog(int(v.get('pass') or 0))
        elif job['started']:
            self.idler_job = None
            if job['seq'] == getattr(self, 'confirm_seq', None) and self.panel.current_page == 'confirm':
                self.panel.drop('confirm')
                self.pending = self.pending_no = None
                self.panel.goto('maint')

    def maint_event(self, action, arg):
        if action == 'run':
            self.maint_run(arg.strip())
            return
        try:
            i = int(arg) - 1
        except ValueError:
            i = -1
        if action in ('interval', 'toggle', 'done') and not 0 <= i < len(maint.TASKS):
            return
        if action == 'interval':
            self.maint.cycle_interval(i)
        elif action == 'toggle':
            self.maint.toggle(i)
        elif action == 'done':
            self.maint.done([i])
            if self.maint.total is None:
                # (2026-12-14, audit 5 P5-3) the history was not read yet: the task waits for the total as its
                # start (maint.done), so ask for it now rather than at the next 5-minute read
                self.spawn(self.refresh_print_total())
        self.render_maint()

    async def refresh_print_total(self):
        try:
            res = await self.mr.call('server.history.totals')
            total = (res.get('job_totals') or {}).get('total_print_time')
            if total is None:
                raise ValueError('no total_print_time')
            self.history_ok = True
            self.maint.update_total(total)
            await self.maint_repair_once(float(total))
        except (asyncio.TimeoutError, OSError) as e:
            # no answer at all (Moonraker not up yet after the boot, reconnecting): nothing is known about the
            # history. The total stays as it was -- above all no baseline from the local odometer, or the real
            # history read a few minutes later makes every task due at once (audit 2026-11-26).
            log.info('job history: no answer from Moonraker (%r), asked again later', e)
        except Exception as e:                     # Moonraker answered without a history: counted here
            if self.history_ok:
                log.info('job history not available (%s): counting printing time here', e)
            self.history_ok = False
            self.maint.update_total(self.settings.get('maint_local', 0.0))

    # ------------------------------------------------------------------ the one-time repair
    def maint_repair_candidates(self, total):
        """the tasks that carry the old fault's baseline, or None when the stored state is not that fault.

        A task carries it when its `base` is not above the local odometer (what the fault stored: 0 on a printer
        that always had the history) and every task got its baseline in the same pass (`since` within
        REPAIR_SAME s: none was marked done on its own later -- "done" sets both anew). The fault, and nothing
        else, is when EVERY task switched on carries it and the history's total lies beyond each one's interval;
        tasks switched off with the same baseline are put right with them."""
        data = self.settings.get('maint') or {}
        local = float(self.settings.get('maint_local', 0.0) or 0.0)
        tasks = []
        for key, _, _ in maint.TASKS:
            t = data.get(key)
            if not isinstance(t, dict) or 'base' not in t or 'since' not in t:
                return None
            tasks.append((key, t))
        try:
            if any(float(t['base']) > local + 1.0 for _, t in tasks):
                return None
            stamps = [float(t['since']) for _, t in tasks]
            on = [(k, t) for k, t in tasks if t.get('on')]
            if not on or max(stamps) - min(stamps) > REPAIR_SAME:
                return None
            if any(total - float(t['base']) <= float(t['hours']) * 3600 for _, t in on):
                return None
        except (TypeError, ValueError):
            return None
        return tasks

    async def maint_printed_since(self, since):
        """(seconds of printing in the jobs that started after `since`, seconds in every job of the list) from
        Moonraker's job list, read whole; None when there are more jobs than are read here"""
        printed = listed = 0.0
        start = 0
        for _ in range(HISTORY_PAGES):
            res = await self.mr.call('server.history.list', {'since': 0, 'start': start, 'limit': HISTORY_PAGE,
                                                             'order': 'asc'})
            jobs = (res or {}).get('jobs') or []
            for j in jobs:
                if not isinstance(j, dict):
                    continue
                d = float(j.get('print_duration') or 0)
                listed += d
                if float(j.get('start_time') or 0) > since:
                    printed += d
            if len(jobs) < HISTORY_PAGE:
                return printed, listed
            start += len(jobs)
        return None

    async def maint_repair_once(self, total):
        """the history was read: put right, once per printer, counters the old start-up fault made all due.

        The candidates (maint_repair_candidates) are checked against the job list as well: the printing done
        since the baselines were set is real and may itself be past the intervals (a new printer that was never
        serviced). Only what the jobs since then do not explain can come from the fault, and it has to lie beyond
        every interval. Then each baseline becomes the current total, the interval counts anew, and the notice
        says so once (maint_reminder). A failed job list leaves everything for the next history read.

        Moonraker's total keeps the time of jobs deleted from the list (a cleared history): that time is not in
        the list, and it may well lie after the baselines -- it counts as printed since then, so a real, due
        counter is never taken for the fault (review 2026-11-27). In doubt nothing is reset."""
        if self.settings.get(REPAIR_DONE):
            return
        tasks = self.maint_repair_candidates(total)
        if tasks:
            since = min(float(t['since']) for _, t in tasks)
            try:
                jobs = await self.maint_printed_since(since)
            except Exception as e:
                log.info('maintenance repair: job list not read (%s), asked again later', e)
                return
            if jobs is None:
                tasks = None
            else:
                printed, listed = jobs
                missing = max(0.0, total - listed)       # in the total, gone from the list
                if missing > 0:
                    log.info('maintenance repair: %.1f h of the total are not in the job list (deleted jobs)',
                             missing / 3600.0)
                if any(total - float(t['base']) - printed - missing <= float(t['hours']) * 3600
                       for _, t in tasks if t.get('on')):
                    tasks = None
        if tasks:
            data = self.settings.get('maint') or {}
            for key, t in tasks:
                data[key]['base'] = total
                data[key].pop('snooze_total', None)
                data[key].pop('snooze_time', None)
            self.settings.set('maint', data)
            self.settings.set(REPAIR_NOTE, True)
            log.warning('maintenance counters restarted at %.0f h: every task was due at once from the start-up '
                        'fault (baselines from the local odometer)', total / 3600.0)
        self.settings.set(REPAIR_DONE, 1)

    def count_print_time(self, seconds):
        """fallback odometer without Moonraker's history: printing time seen by this host"""
        if not self.history_ok and self.state.get('print_stats', {}).get('state') == 'printing':
            # kept in memory, written about once a minute (not every 5 s for a whole print)
            self._maint_acc = getattr(self, '_maint_acc', 0.0) + seconds
            total = self.settings.get('maint_local', 0.0) + self._maint_acc
            if self._maint_acc >= 60:
                self.settings.set('maint_local', total)
                self._maint_acc = 0.0
            self.maint.update_total(total)

    def maint_reminder(self):
        """ask about due maintenance only when the printer is idle (printer_idle), on a quiet page, never over a
        dialog or the screensaver"""
        quiet = (self.printer_idle and not self.saver and not self.pending and not self.pending_no
                 and self.panel.current_page in ('home', 'settings', 'system'))
        if quiet and self.settings.get(REPAIR_NOTE):             # the counters were restarted: said once
            self.settings.set(REPAIR_NOTE, False)
            self.confirm(self.msg('maint_fix_t'), self.msg('maint_fix_b'), yes=False, worm='idea')
            return True
        due = self.maint.due()
        if not due or not quiet:
            return False
        names = '\r'.join('· %s (%d h)' % (self.maint_name(i), self.maint.task(i)[1]['hours']) for i in due)

        async def done():
            self.maint.done(due)
            self.panel.goto(self.confirm_back)
        self.signal('attention')
        self.confirm(self.msg('maint_due_t'), self.msg('maint_due_b', names), action=done,
                     no=lambda: self.maint.snooze(due), worm=True, no_on_leave=True)    # Home = Later
        return True
