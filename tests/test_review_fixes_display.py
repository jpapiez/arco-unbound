"""Display host fixes of the review 2026-11-27: one MCU flash at a time while its scope is probed, the UART after a
read error, a maintenance question left without an answer, the repair with a cleared job list, and an interrupted
display flash during a print.   py -m pytest tests/test_review_fixes_display.py"""
import asyncio
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import maint, own_hmi, ownmaint, ownpanel                 # noqa: E402
from test_ownpanel import drain, make_screen, run, settle                 # noqa: E402
from test_mcuflash import Base as McuBase                                 # noqa: E402
from test_mcuflash import FakeProc, WANT                                  # noqa: E402
from test_audit_small_display import FakeSerial                           # noqa: E402

H = 3600.0


class Base(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)

    def get(self, page, obj, attr='txt'):
        return self.panel.desired.get((page, obj, attr), '').strip('"')


# ---------------------------------------------------------------------------------------------- 1: MCU flash
class McuFlashStart(McuBase):
    def setUp(self):
        super().setUp()
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.gate = asyncio.Event()
        self.probes = 0

        async def scope():
            self.probes += 1
            await self.gate.wait()                   # the systemd-run probe takes its seconds
            return []
        self.s.mcu_scope = scope

    def test_a_second_yes_during_the_scope_probe_starts_nothing(self):
        self.procs.append(FakeProc(['::start host', '::step host flash', '::result host ok', '::finished']))
        first = self.start(self.s.mcu_flash(['host']))
        self.settle()
        self.assertTrue(self.s.mcu_starting)
        second = self.start(self.s.mcu_flash(['host']))
        self.settle()
        self.assertTrue(second.done())               # ended at once, before its own probe
        self.assertEqual(self.probes, 1)
        self.gate.set()
        self.settle(0.2)
        self.assertTrue(first.done())
        self.assertIsNone(first.exception())
        self.assertEqual(len(self.args), 1)          # one script run
        self.assertEqual(self.s.mcu_verified, {'host': True})
        self.assertFalse(self.s.mcu_starting)

    def test_flash_again_asks_nothing_while_one_starts(self):
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        first = self.start(self.s.mcu_flash(['host']))
        self.settle()
        self.s.mcu_sel = {'host'}
        self.s.pending = None
        self.s.mcu_ask()
        self.assertIsNone(self.s.pending)            # no second "Flash?" question
        self.gate.set()
        self.settle(0.2)
        self.assertTrue(first.done())

    def test_a_failed_probe_frees_the_lock(self):
        async def broken():
            raise RuntimeError('no systemd-run')
        self.s.mcu_scope = broken
        with self.assertRaises(RuntimeError):
            run(self.s.mcu_flash(['host']))
        self.assertFalse(self.s.mcu_starting)
        self.assertIsNone(self.s.mcu_run)

    def test_a_print_started_during_the_probe_stops_the_start(self):
        first = self.start(self.s.mcu_flash(['host']))
        self.settle()
        self.s.state['print_stats'] = {'state': 'printing'}
        self.gate.set()
        self.settle(0.1)
        self.assertTrue(first.done())
        self.assertEqual(self.args, [])
        self.assertIsNone(self.s.mcu_run)


# ---------------------------------------------------------------------------------------------- 2: UART back
class UartBack(Base):
    def test_the_link_calls_back_after_opening_again(self):
        from arcoscreen import __main__ as amain
        FakeSerial.made = []
        loop = asyncio.new_event_loop()
        back = []
        with mock.patch.dict(sys.modules, {'serial': types.SimpleNamespace(Serial=FakeSerial)}), \
                mock.patch.object(amain, 'REOPEN_DELAY', 0.01):
            link = amain.SerialLink('/dev/null', 115200, lambda data: None, loop)
            link.on_reopen = lambda: back.append(True)
            loop.run_until_complete(asyncio.sleep(0.3))
            self.assertEqual(len(FakeSerial.made), 2)
            self.assertEqual(back, [True])           # once, after the port is open again
            link.close()
        loop.run_until_complete(asyncio.sleep(0.05))
        loop.close()

    def test_the_host_forgets_what_it_sent_and_asks_for_the_page(self):
        self.panel.page_detected(own_hmi.PAGES['settings'])
        self.panel.set('home.t_time.txt', '12:00')
        self.assertTrue(self.panel.sent)
        drain(self.panel)
        self.s.uart_back()
        self.assertIsNone(self.panel.current_page)  # learned anew from the sendme answer
        cmds = drain(self.panel)
        self.assertIn('sendme', cmds)
        self.assertNotIn(('home', 't_time', 'txt'), self.panel.sent)


# ---------------------------------------------------------------------------------------------- 3: left unanswered
class MaintLeft(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(ownpanel, 'CONFIRM_LEFT', 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)
        idle = mock.patch.object(type(self.s), 'printer_idle', property(lambda _: True))
        idle.start()
        self.addCleanup(idle.stop)
        now = time.time()
        self.s.settings.set('maint', {key: {'on': True, 'hours': 200, 'base': 0.0, 'since': now}
                                      for key, _, _ in maint.TASKS})
        self.s.settings.set(ownmaint.REPAIR_DONE, 1)
        self.s.maint.update_total(1000 * H)
        self.panel.page_detected(own_hmi.PAGES['home'])

    def test_home_on_the_maintenance_question_puts_it_off(self):
        self.assertTrue(self.s.maint.due())
        self.assertTrue(self.s.maint_reminder())
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        self.panel.page_detected(own_hmi.PAGES['home'])          # Home, no Yes / No
        settle()
        self.assertIsNone(self.s.pending_no)
        self.assertEqual(self.s.maint.due(), [])                 # snoozed as with "No"
        self.assertFalse(self.s.maint_reminder())                # a minute later: no dialog, no beep

    def test_a_no_that_does_something_is_not_run_on_leaving(self):
        stopped = []
        self.s.confirm('Cleaning', 'pass 1', yes=False, no=lambda: stopped.append(True), no_label='Stop')
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        self.panel.page_detected(own_hmi.PAGES['home'])
        settle()
        self.assertEqual(stopped, [])
        self.assertIsNone(self.s.pending_no)

    def test_the_saver_over_it_puts_nothing_off(self):
        self.assertTrue(self.s.maint_reminder())
        self.panel.page_detected(own_hmi.PAGES['confirm'])
        self.panel.page_detected(own_hmi.PAGES['saver'])
        settle()
        self.assertIsNotNone(self.s.pending_no)
        self.assertTrue(self.s.maint.due())


# ---------------------------------------------------------------------------------------------- 4: cleared history
class RepairClearedHistory(Base):
    def setUp(self):
        super().setUp()
        self.t0 = time.time() - 3 * 86400
        data = {}
        for i, (key, _, _) in enumerate(maint.TASKS):
            data[key] = {'on': True, 'hours': (200, 500, 200)[i], 'base': 0.0, 'since': self.t0 + i * 1e-4}
        self.s.settings.set('maint', data)

    def history(self, total, jobs):
        async def call(method, params=None, timeout=10):
            self.s.mr.calls.append((method, params))
            if method == 'server.history.totals':
                return {'job_totals': {'total_print_time': total}}
            if method == 'server.history.list':
                got = [j for j in jobs if j['start_time'] > params['since']]
                return {'count': len(got), 'jobs': got[params['start']:params['start'] + params['limit']]}
            return {}
        self.s.mr.call = call
        run(self.s.refresh_print_total())

    def bases(self):
        return [self.s.settings.get('maint')[k]['base'] for k, _, _ in maint.TASKS]

    def test_a_cleared_job_list_resets_nothing(self):
        """1000 h in Moonraker's total, the job list emptied by the owner: the hours may all be after the
        baselines -- the due counters stay, and the check is not made again"""
        self.history(1000 * H, [])
        self.assertEqual(self.bases(), [0.0] * 3)
        self.assertEqual(self.s.maint.due(), [0, 1, 2])
        self.assertFalse(self.s.settings.get(ownmaint.REPAIR_NOTE))
        self.assertEqual(self.s.settings.get(ownmaint.REPAIR_DONE), 1)

    def test_partly_deleted_jobs_count_as_printed_since(self):
        """900 h before the baseline still listed, 100 h deleted: 900 h unexplained at most -- past every
        interval, so it is the fault after all"""
        self.history(1000 * H, [{'start_time': self.t0 - 86400, 'print_duration': 900 * H}])
        self.assertEqual(self.bases(), [1000 * H] * 3)

    def test_too_much_deleted_keeps_the_counters(self):
        """300 h before the baseline listed, 700 h deleted: only 300 h are surely from before -- not past the
        grease interval (500 h), nothing is reset"""
        self.history(1000 * H, [{'start_time': self.t0 - 86400, 'print_duration': 300 * H}])
        self.assertEqual(self.bases(), [0.0] * 3)

    def test_a_complete_list_still_repairs(self):
        self.history(1000 * H, [{'start_time': self.t0 - 86400, 'print_duration': 1000 * H}])
        self.assertEqual(self.bases(), [1000 * H] * 3)
        self.assertTrue(self.s.settings.get(ownmaint.REPAIR_NOTE))


# ---------------------------------------------------------------------------------------------- 5: display flash
class InterruptedFlashAndPrint(Base):
    def setUp(self):
        self.flashed = []
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp, flasher=self.flash)
        fw = os.path.join(self.tmp, 'fw')
        os.makedirs(fw)
        with open(os.path.join(fw, 'arco-unbound.tft'), 'wb') as f:
            f.write(b'x' * 64)
        with open(os.path.join(fw, 'VERSION'), 'w') as f:
            f.write('0.6.0\n')
        self.s.FW_DIR = fw

        async def ask(expr, timeout=3.0):
            return None
        self.s.ask_panel = ask

        async def tiny(_):
            await asyncio.sleep(0.001)
        self.s.sleep = tiny
        self.s.fw_set_state('running', 1)

    def flash(self, port, path, progress=None):
        self.flashed.append(path)

        async def kit_version(expr, timeout=3.0):    # restarted into the kit's firmware (fw_check_flashed)
            return '0.6.0'
        self.s.ask_panel = kit_version

    def start(self):
        return asyncio.get_event_loop().create_task(self.s.display_firmware_decide())

    def test_waits_for_the_print_state_then_for_the_end_of_the_print(self):
        task = self.start()
        settle()
        self.assertEqual(self.flashed, [])           # Moonraker not there yet: not known, not guessed
        self.s.klippy = 'ready'
        settle()
        self.assertEqual(self.flashed, [])           # ready, print_stats not subscribed yet
        self.s.state['print_stats'] = {'state': 'printing'}
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'paused'}
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'complete'}
        run(asyncio.wait_for(task, 2))
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(self.s.fw_state(), ('done', 0))

    def test_no_print_known_at_once_flashes_at_once(self):
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}
        run(asyncio.wait_for(self.start(), 2))
        self.assertEqual(len(self.flashed), 1)

    def test_klipper_stopped_counts_as_no_print(self):
        self.s.klippy = 'shutdown'
        run(asyncio.wait_for(self.start(), 2))
        self.assertEqual(len(self.flashed), 1)

    def test_flashed_another_way_meanwhile_is_left(self):
        task = self.start()
        settle()
        self.s.fw_set_state('done')
        self.s.klippy = 'shutdown'
        run(asyncio.wait_for(task, 2))
        self.assertEqual(self.flashed, [])


class FreshAndForcedFlashAndPrint(InterruptedFlashAndPrint):
    """the other branches that flash without a question -- a fresh install and the installer's "install it
    anyway" -- wait for a print as well; an unknown state holds a fresh install only for a limited time"""

    def setUp(self):
        InterruptedFlashAndPrint.setUp(self)
        os.remove(self.s.fw_path('display-flash.state'))        # no interrupted flash here

    def mark(self, name):
        path = self.s.fw_path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w').close()

    def panel_says(self, version):
        async def ask(expr, timeout=3.0):
            return version
        self.s.ask_panel = ask

    def test_a_fresh_install_waits_for_the_end_of_a_print(self):
        self.mark('first-setup')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'printing'}
        task = self.start()
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'paused'}
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'complete'}
        run(asyncio.wait_for(task, 2))
        self.assertEqual(len(self.flashed), 1)

    def test_another_version_on_a_fresh_install_waits_too(self):
        self.mark('first-setup')
        self.panel_says('0.5.0')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'printing'}
        task = self.start()
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'cancelled'}
        run(asyncio.wait_for(task, 2))
        self.assertEqual(len(self.flashed), 1)

    def test_install_it_anyway_waits_and_then_flashes_whatever_the_panel_says(self):
        self.mark('display-flash.force')
        self.panel_says('0.6.0')                     # the same version: asked for in the installer all the same
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'printing'}
        task = self.start()
        settle()
        self.assertEqual(self.flashed, [])
        self.s.state['print_stats'] = {'state': 'complete'}
        run(asyncio.wait_for(task, 2))
        self.assertEqual(len(self.flashed), 1)

    def test_known_no_print_flashes_at_once(self):
        self.mark('first-setup')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'standby'}
        naps = []

        async def nap(secs):
            naps.append(secs)
        self.s.sleep = nap
        run(asyncio.wait_for(self.start(), 2))
        self.assertEqual(len(self.flashed), 1)
        self.assertNotIn(self.s.FW_PRINT_STEP, naps)

    def test_a_moonraker_that_never_answers_does_not_hold_a_fresh_install_for_ever(self):
        self.mark('first-setup')
        naps = []

        async def nap(secs):
            naps.append(secs)
        self.s.sleep = nap
        run(asyncio.wait_for(self.start(), 2))
        self.assertEqual(len(self.flashed), 1)
        self.assertEqual(sum(n for n in naps if n == self.s.FW_PRINT_STEP), self.s.FW_UNKNOWN_LIMIT)

    def test_flashed_another_way_during_the_wait_is_left(self):
        self.mark('first-setup')
        self.s.klippy, self.s.state['print_stats'] = 'ready', {'state': 'printing'}
        task = self.start()
        settle()
        self.panel_says('0.6.0')                     # the menu flashed it meanwhile
        self.s.state['print_stats'] = {'state': 'complete'}
        run(asyncio.wait_for(task, 2))
        self.assertEqual(self.flashed, [])
        self.assertEqual(self.s.fw_state()[0], 'done')


for _name in dir(InterruptedFlashAndPrint):                     # the inherited cases run in their own class
    if _name.startswith('test_') and _name not in FreshAndForcedFlashAndPrint.__dict__:
        setattr(FreshAndForcedFlashAndPrint, _name, None)


if __name__ == '__main__':
    unittest.main()
