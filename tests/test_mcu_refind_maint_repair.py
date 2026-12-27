"""A MCU flash in its own scope that outlives a restart of the display service is found again at the start; the
maintenance counters the old start-up fault made all due at once are put right once.
py -m pytest tests/test_mcu_refind_maint_repair.py"""
import asyncio
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import maint, own_hmi, ownmaint, ownmcu, ownpanel, ownsystem   # noqa: E402
from test_audit_rest_display import Base, McuBase                  # noqa: E402
from test_mcuflash import FakeProc                                 # noqa: E402
from test_ownpanel import drain, run, settle                       # noqa: E402

H = 3600.0


# ---------------------------------------------------------------------------------------------- task 1: the flash
class Scoped(McuBase):
    def setUp(self):
        super().setUp()
        self.active = [False]                    # the scope arco-mcuflash.scope exists

        async def runner(args, timeout=45):
            self.runner.cmds.append(list(args))
            if args[:3] == ['systemctl', '--user', 'is-active']:
                return (0, 'active\n', '') if self.active[0] else (3, 'inactive\n', '')
            return 0, '', ''
        self.s.cmd = runner

    def state(self):
        return self.s.mcu_state_load()

    def write_state(self, **st):
        self.s.mcu_state_save(**st)

    def start_again(self):
        """what a new display service does on its first Home"""
        self.s.mcu_resume_checked = False
        self.s.mcu_bg_checked = False
        self.panel.page_detected(own_hmi.PAGES['home'])
        drain(self.panel)
        self.s.mcu_resume_check()
        settle()


class ScopeName(Scoped):
    def test_the_scope_has_a_fixed_name(self):
        self.assertIn('--unit=arco-mcuflash', ownmcu.SCOPE)
        self.assertEqual(ownmcu.SCOPE_UNIT, 'arco-mcuflash.scope')
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertIn('--unit=arco-mcuflash', self.args[0])

    def test_a_scoped_flash_records_what_it_heard(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::start f103', '::ask reset-once',
                                    '::result f103 fail write', '::powercycle']))
        task = asyncio.get_event_loop().create_task(self.s.mcu_flash(['f407', 'f103']))
        settle()
        st = self.state()
        self.assertEqual(st.pop('boot'), ownsystem.boot_id())     # tells a restart of this service from a new start
        self.assertEqual(st, {'stage': 'running', 'sel': ['f407', 'f103'], 'opened': False, 'res': {'f407': 'ok'}})
        self.s.mcu_help_event('no')
        run(task)
        self.assertEqual(self.state()['stage'], 'powercycle')     # the event's own stage, not "running"

    def test_a_flash_heard_to_its_end_leaves_no_running_stage(self):
        self.procs.append(FakeProc(['::start host', '::fail aborted'], rc=1))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.state(), {})

    def test_without_the_user_manager_nothing_is_recorded(self):
        """systemd-run --user fails: the flash runs as a plain child, as before; a restart ends it anyway"""
        async def runner(args, timeout=45):
            self.runner.cmds.append(list(args))
            if args[0] == 'systemd-run':
                return 1, '', 'Failed to connect to bus: No medium found'
            return 0, '', ''
        self.s.cmd = runner
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::ask reset-once']))
        task = asyncio.get_event_loop().create_task(self.s.mcu_flash(['f407']))
        settle()
        self.assertEqual(self.args[0][:2], ['bash', ownmcu.SCRIPT])
        self.assertEqual(self.state(), {})
        self.s.mcu_help_event('no')
        run(task)

    def test_the_test_scope_still_there_means_the_plain_child(self):
        """the test run with `true` used the same name; a real start while it is collected would fail"""
        self.active[0] = True
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.args[0][:2], ['bash', ownmcu.SCRIPT])


class FoundRunning(Scoped):
    def test_a_running_flash_gets_a_notice_and_no_klipper_question(self):
        self.write_state(stage='running', sel=['f407', 'f103'], opened=False, res={'f407': 'ok'})
        self.active[0] = True
        self.start_again()
        self.assertEqual(self.title(), 'MCU firmware is being written')
        self.assertIn('do not switch the printer off', self.body())
        self.assertTrue(self.s.mcu_bg)
        self.assertTrue(self.s.mcu_defer())
        self.s.klippy = 'shutdown'
        self.s.mr.printer_info = {'state': 'error', 'state_message': "mcu 'mcu': Unable to connect"}
        run(self.s.klippy_trouble())
        self.assertIsNone(self.s.klippy_seen)                    # not asked
        self.assertEqual(self.title(), 'MCU firmware is being written')
        # it is asked again and again; then it has ended: the F407 was written -> power-cycle page
        self.assertGreaterEqual(sum(c[:3] == ['systemctl', '--user', 'is-active'] for c in self.runner.cmds), 2)
        self.active[0] = False
        run(asyncio.sleep(0.2))
        self.assertFalse(self.s.mcu_bg)
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertEqual(self.s.mcu_help_failed, [])            # the F103's end is not known: not called failed
        self.assertTrue(self.wide().startswith('Written.'), self.wide())
        st = self.state()
        self.assertEqual((st['stage'], st['sel']), ('powercycle', ['f407', 'f103']))

    def test_the_notice_comes_back_when_a_page_took_it_away(self):
        self.write_state(stage='running', sel=['host'], opened=False, res={})
        self.active[0] = True
        self.start_again()
        self.panel.page_detected(own_hmi.PAGES['home'])
        run(asyncio.sleep(0.05))
        self.assertEqual(self.panel.current_page, 'confirm')
        self.assertEqual(self.title(), 'MCU firmware is being written')
        self.active[0] = False
        run(asyncio.sleep(0.1))

    def test_a_second_flash_is_refused_meanwhile(self):
        self.write_state(stage='running', sel=['host'], opened=False, res={})
        self.active[0] = True
        self.start_again()
        run(self.s.mcu_flash(['f407']))
        self.assertEqual(self.args, [])
        self.assertIn('Another MCU flash is running', self.body())
        self.active[0] = False
        run(asyncio.sleep(0.1))

    def test_nothing_known_says_so_honestly(self):
        """ended before the new service looked; the file holds no result: no invented state"""
        self.write_state(stage='running', sel=['f407', 'host'], opened=False, res={})
        self.start_again()
        settle()
        self.assertEqual(self.title(), 'Switch off and on')
        self.assertEqual(self.body().replace('\\r', ' '), ownmcu.MSG['mcu_bg_lost'][1])   # wrapped to fit
        st = self.state()
        self.assertEqual((st['stage'], st['sel']), ('powercycle', ['f407', 'host']))   # checked after power-on
        self.assertFalse(self.s.mcu_bg)

    def test_after_a_new_start_it_is_checked_not_asked_for_once_more(self):
        """the power-cycle came before the stage "powercycle" was on the eMMC: "running" came back, and the owner was
        asked to switch off and on right after doing so (test printer, 2026-12-26)"""
        self.write_state(stage='running', sel=['f407', 'f103', 'host'], opened=False,
                         res={'f407': 'ok', 'f103': 'ok', 'host': 'ok'}, boot='the start before')
        self.s.klippy = 'ready'
        self.start_again()
        run(asyncio.sleep(0.1))
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.assertNotEqual(getattr(self.s, 'mcu_help', None), 'cycle')
        self.assertEqual(set(self.s.mcu_verified), {'f407', 'f103', 'host'})

    def test_the_same_start_still_asks_for_the_power_cycle(self):
        with mock.patch.object(ownsystem, 'boot_id', lambda: 'this start'):
            self.write_state(stage='running', sel=['f407'], opened=False, res={'f407': 'ok'}, boot='this start')
            self.start_again()
            settle()
            self.assertEqual(self.s.mcu_help, 'cycle')

    def test_the_disk_is_synced_before_the_power_cycle_is_asked_for(self):
        done = []
        with mock.patch.object(os, 'sync', lambda: done.append(self.s.mcu_help), create=True):
            self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::powercycle']))
            run(self.s.mcu_flash(['f407']))
        self.assertEqual(len(done), 1)
        self.assertNotEqual(done[0], 'cycle')                    # synced first, asked after
        self.assertEqual(self.s.mcu_help, 'cycle')

    def test_a_failure_known_beside_a_write_is_named(self):
        self.write_state(stage='running', sel=['f407', 'f103', 'host'], opened=True,
                         res={'f407': 'ok', 'f103': 'fail'})
        self.start_again()
        settle()
        self.assertEqual(self.s.mcu_help_failed, ['f103'])
        self.assertTrue(self.wide().startswith('Not written: Toolhead (F103)'), self.wide())
        self.assertIn('Close the toolhead', self.wide())           # it was opened

    def test_everything_known_without_a_write_is_checked_now(self):
        self.write_state(stage='running', sel=['host'], opened=False, res={'host': 'ok'})
        self.start_again()
        run(asyncio.sleep(0.1))
        self.assertEqual(self.panel.current_page, 'mcuflash')
        self.assertIn('host', self.s.mcu_verified)
        self.assertEqual(self.state(), {})

    def test_a_toolhead_without_katapult_waits_for_the_opening(self):
        self.write_state(stage='running', sel=['f407', 'f103'], opened=False, res={'f407': 'ok', 'f103': 'needs-open'})
        self.start_again()
        settle()
        self.assertEqual(self.state(), {'stage': 'opening', 'sel': ['f407', 'f103']})
        self.assertEqual(self.title(), 'Open the toolhead')

    def test_a_flash_of_this_service_is_left_alone(self):
        """Home during a flash this service runs: its own "running" stage is no flash from before"""
        self.write_state(stage='running', sel=['host'], opened=False, res={})
        self.active[0] = True
        self.s.mcu_run = {'sel': ['host'], 'cur': None, 'step': None, 'res': {}, 'cycle': False, 'opened': False}
        self.start_again()
        self.assertFalse(self.s.mcu_bg)
        self.assertNotEqual(self.title(), 'MCU firmware is being written')
        self.s.mcu_run = None

    def test_no_running_stage_no_look_at_the_scope(self):
        self.start_again()
        self.assertFalse(any(c[:3] == ['systemctl', '--user', 'is-active'] for c in self.runner.cmds))

    def test_every_language_has_the_new_texts(self):
        for key in ('mcu_bg_t', 'mcu_bg_b', 'mcu_bg_lost'):
            self.assertEqual(len(ownmcu.MSG[key]), len(ownpanel.LANGS), key)
            for text in ownmcu.MSG[key]:
                self.assertNotIn('%', text)
                self.assertNotIn('\n', text)


# ---------------------------------------------------------------------------------------------- task 2: maintenance
class Repair(Base):
    def setUp(self):
        super().setUp()
        self.t0 = time.time() - 3 * 86400
        self.jobs = []                           # server.history.list: jobs started after the baseline
        self.list_fails = False
        self.complete = True                     # the rest of the total in one job before the baseline

    def history(self, total):
        async def call(method, params=None, timeout=10):
            self.s.mr.calls.append((method, params))
            if method == 'server.history.totals':
                if isinstance(total, BaseException):
                    raise total
                return {'job_totals': {'total_print_time': total}}
            if method == 'server.history.list':
                if self.list_fails:
                    raise RuntimeError('list failed')
                rest = total - sum(j['print_duration'] for j in self.jobs)
                before = [{'start_time': self.t0 - 86400, 'print_duration': rest}] \
                    if self.complete and rest > 0 else []
                jobs = [j for j in before + self.jobs if j['start_time'] > params['since']]
                return {'count': len(jobs), 'jobs': jobs[params['start']:params['start'] + params['limit']]}
            return {}
        self.s.mr.call = call
        run(self.s.refresh_print_total())

    def faulty(self, base=0.0, on=(True, True, True), hours=(200, 500, 200), since=None, **extra):
        """what the old fault stored: the local odometer as every task's baseline, all in one pass"""
        data = {}
        for i, (key, _, _) in enumerate(maint.TASKS):
            data[key] = {'on': on[i], 'hours': hours[i], 'base': base,
                         'since': (since or {}).get(key, self.t0 + i * 1e-4)}
            data[key].update(extra)
        self.s.settings.set('maint', data)

    def bases(self):
        return [self.s.settings.get('maint')[k]['base'] for k, _, _ in maint.TASKS]

    def test_all_due_at_once_from_the_fault_is_put_right(self):
        self.faulty()
        self.history(1000 * H)
        self.assertEqual(self.bases(), [1000 * H] * 3)
        self.assertEqual(self.s.maint.due(), [])
        self.assertEqual(self.s.settings.get(ownmaint.REPAIR_DONE), 1)
        # the notice, once, on a quiet page
        self.s.klippy = 'ready'
        self.assertTrue(self.s.maint_reminder())
        self.assertEqual(self.title(), 'Maintenance counters restarted')
        self.assertEqual(self.body().replace('\\r', ' '), ownmaint.MSG['maint_fix_b'][1])
        self.s.handle('confirm:no')
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertFalse(self.s.maint_reminder())

    def test_the_local_odometer_as_base_counts_as_the_fault(self):
        self.s.settings.set('maint_local', 12 * H)
        self.faulty(base=12 * H)
        self.history(900 * H)
        self.assertEqual(self.bases(), [900 * H] * 3)

    def test_a_put_off_reminder_goes_with_it(self):
        self.faulty(snooze_total=1010 * H, snooze_time=time.time() + 86400)
        self.history(1000 * H)
        self.assertNotIn('snooze_total', self.s.settings.get('maint')['rails_clean'])
        self.assertNotIn('snooze_time', self.s.settings.get('maint')['belts'])

    def test_a_task_switched_off_is_put_right_with_the_others(self):
        self.faulty(on=(True, True, False))
        self.history(1000 * H)
        self.assertEqual(self.bases(), [1000 * H] * 3)

    def test_only_some_tasks_due_stays(self):
        """300 h: cleaning and belts (200 h) are past their interval, the grease (500 h) is not"""
        self.faulty()
        self.history(300 * H)
        self.assertEqual(self.bases(), [0.0] * 3)
        self.assertEqual(self.s.maint.due(), [0, 2])
        self.assertFalse(self.s.settings.get(ownmaint.REPAIR_NOTE))
        self.assertEqual(self.s.settings.get(ownmaint.REPAIR_DONE), 1)       # checked: never again

    def test_a_new_printer_that_printed_it_all_keeps_its_due_service(self):
        """fresh image, empty history at the first read (base 0 is right), 600 h printed since, never serviced:
        the job list explains every hour -- nothing is from the fault"""
        self.faulty()
        self.jobs = [{'start_time': self.t0 + 10 + n, 'print_duration': 6 * H} for n in range(100)]
        self.history(600 * H)
        self.assertEqual(self.bases(), [0.0] * 3)
        self.assertEqual(self.s.maint.due(), [0, 1, 2])

    def test_hours_the_jobs_since_then_do_not_explain_must_pass_every_interval(self):
        """20 h before the baseline, 580 h printed since: due for real"""
        self.faulty()
        self.jobs = [{'start_time': self.t0 + 10, 'print_duration': 580 * H}]
        self.history(600 * H)
        self.assertEqual(self.bases(), [0.0] * 3)

    def test_many_jobs_are_read_page_by_page(self):
        self.faulty()
        self.jobs = [{'start_time': self.t0 + 10 + n, 'print_duration': 4 * H} for n in range(250)]
        self.history(1000 * H)                                   # 1000 h, all of them in the jobs since then
        self.assertEqual(self.bases(), [0.0] * 3)
        self.assertEqual(len([c for c in self.s.mr.calls if c[0] == 'server.history.list']), 3)

    def test_a_task_marked_done_on_its_own_stays(self):
        self.faulty(since={'rails_clean': self.t0 + 86400})
        self.history(1000 * H)
        self.assertEqual(self.bases(), [0.0] * 3)

    def test_a_baseline_from_the_history_stays(self):
        self.faulty(base=50 * H)
        self.history(1000 * H)
        self.assertEqual(self.bases(), [50 * H] * 3)

    def test_no_history_no_repair_and_asked_again(self):
        self.faulty()
        self.history(asyncio.TimeoutError())
        self.assertIsNone(self.s.settings.get(ownmaint.REPAIR_DONE))
        self.history(RuntimeError('Method not found'))           # an answer without a history: counted here
        self.assertIsNone(self.s.settings.get(ownmaint.REPAIR_DONE))
        self.history(1000 * H)
        self.assertEqual(self.bases(), [1000 * H] * 3)

    def test_a_failed_job_list_waits_for_the_next_read(self):
        self.faulty()
        self.list_fails = True
        self.history(1000 * H)
        self.assertEqual(self.bases(), [0.0] * 3)
        self.assertIsNone(self.s.settings.get(ownmaint.REPAIR_DONE))
        self.list_fails = False
        self.history(1000 * H)
        self.assertEqual(self.bases(), [1000 * H] * 3)

    def test_only_once_per_printer(self):
        self.s.settings.set(ownmaint.REPAIR_DONE, 1)
        self.faulty()
        self.history(1000 * H)
        self.assertEqual(self.bases(), [0.0] * 3)

    def test_a_fresh_printer_is_checked_once_and_left_alone(self):
        self.history(5 * H)
        self.assertEqual(self.bases(), [5 * H] * 3)
        self.assertEqual(self.s.settings.get(ownmaint.REPAIR_DONE), 1)
        self.assertFalse(self.s.settings.get(ownmaint.REPAIR_NOTE))

    def test_every_language_has_the_new_texts(self):
        for key in ('maint_fix_t', 'maint_fix_b'):
            self.assertEqual(len(ownmaint.MSG[key]), len(ownpanel.LANGS), key)
            self.assertIn(key, ownpanel.MSG)                       # the panel knows them
            for text in ownmaint.MSG[key]:
                self.assertNotIn('%', text)
                self.assertNotIn('’', text)                   # the apostrophe the fonts carry


if __name__ == '__main__':
    unittest.main()
