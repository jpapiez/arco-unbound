"""Display service findings of the audit 2026-11-26, second part: the privacy mode's reasons for not switching, the
power-cycle page after a failed Katapult step, the MCU flash in its own scope, the maintenance baseline after a
history call without an answer, deleting the file of the running print.
py -m pytest tests/test_audit_rest_display.py"""
import asyncio
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownmcu, ownpages, ownpanel       # noqa: E402
from test_ownpanel import ROOT_LIST, drain, make_screen, run, settle   # noqa: E402
from test_mcuflash import FakeProc                                # noqa: E402


class Base(unittest.TestCase):
    page = 'home'

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, self.runner, _ = make_screen(self.tmp)
        self.panel.page_detected(own_hmi.PAGES[self.page])
        drain(self.panel)

    def title(self):
        return self.panel.desired.get(('confirm', 't_title', 'txt'), '').strip('"')

    def body(self):
        return self.panel.desired.get(('confirm', 't_body', 'txt'), '').strip('"')


class Privacy(Base):
    page = 'system'

    def answer(self, rc, err=''):
        async def runner(args, timeout=45):
            self.runner.cmds.append(list(args))
            return rc, '', err
        self.s.cmd = runner
        self.s.handle('system:privacy')
        self.s.handle('confirm:yes')
        settle()

    def test_an_update_running_says_so(self):
        """exit 3: the helper refused because an update is running -- not "the helper is missing\""""
        self.answer(3, 'arco-privacy: not switched on: a kit update is running — try again when it is finished\n')
        self.assertEqual(self.title(), 'Privacy mode not switched')
        self.assertIn('update is running', self.body())
        self.assertNotIn('missing', self.body())
        self.assertFalse(self.s.settings.get('privacy', False))

    def test_a_real_failure_is_not_called_missing(self):
        self.answer(1, 'arco-privacy: could not write the configuration that keeps the network off\n')
        self.assertIn('Switching failed', self.body())
        self.assertNotIn('missing', self.body())

    def test_sudo_refusing_or_no_helper_is_missing(self):
        for err in ('sudo: a password is required\n', 'sudo: /usr/local/sbin/arco-privacy: command not found\n',
                    "Sorry, user mks is not allowed to execute '/usr/local/sbin/arco-privacy on' as root.\n"):
            self.answer(1, err)
            self.assertIn('helper is missing', self.body(), err)

    def test_no_sudo_at_all_is_missing(self):
        self.answer(127, '[Errno 2] No such file or directory')
        self.assertIn('helper is missing', self.body())

    def test_the_comment_names_the_real_script(self):
        with open(os.path.join(ROOT, 'arcoscreen', 'ownpages.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertNotIn('tools/arco-privacy.sh', src)
        self.assertIn('scripts/arco-privacy.sh', src)
        self.assertTrue(os.path.exists(os.path.join(ROOT, 'scripts', 'arco-privacy.sh')))


class McuBase(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)

        async def tiny(_):
            await asyncio.sleep(0.001)
        self.s.sleep = tiny
        self.s.klippy = 'ready'
        self.procs, self.args = [], []

        async def fake_exec(*args, **kw):
            self.args.append(list(args))
            return self.procs.pop(0)
        self.s.mcu_exec = fake_exec

    def wide(self):
        return self.panel.desired.get(('mcuhelp', 't_wide', 'txt'), '').strip('"')


class PowerCyclePage(McuBase):
    def test_a_failed_katapult_step_is_not_shown_as_written(self):
        """F407 written, the toolhead's Katapult write failed: flash_mcus.sh still sends "powercycle" (the F407
        needs it), and the page began with "Written.\""""
        self.procs.append(FakeProc([
            '::start f407', '::step f407 flash', '::result f407 ok',
            '::start f103', '::step f103 katapult-write', '::fail katapult-write', '::result f103 fail katapult',
            '::powercycle']))
        run(self.s.mcu_flash(['f407', 'f103']))
        self.assertEqual(self.s.mcu_help, 'cycle')
        self.assertEqual(self.s.mcu_help_failed, ['f103'])
        text = self.wide()
        self.assertFalse(text.startswith('Written'), text)
        self.assertIn('Not written: Toolhead (F103)', text)
        self.assertIn('power cut', text)                       # the written F407 still needs the power-cycle

    def test_everything_written_keeps_the_old_text(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::powercycle']))
        run(self.s.mcu_flash(['f407']))
        self.assertTrue(self.wide().startswith('Written.'), self.wide())

    def test_opened_toolhead_with_a_failure_names_it_before_closing(self):
        self.s.mcu_katapult_ok = True
        self.procs.append(FakeProc(['::start f407', '::result f407 ok', '::start f103',
                                    '::result f103 fail katapult', '::powercycle']))
        run(self.s.mcu_flash(['f407', 'f103']))
        text = self.wide()
        self.assertTrue(text.startswith('Not written: Toolhead (F103)'), text)
        self.assertIn('Close the toolhead', text)

    def test_every_language_has_the_new_texts(self):
        for key in ('mh_cycle_fail', 'mh_cycle_rest'):
            self.assertEqual(len(ownmcu.MSG[key]), len(ownpanel.LANGS))
            for text in ownmcu.MSG[key]:
                self.assertEqual(text.count('%s'), 1 if key == 'mh_cycle_fail' else 0, text)


class McuScope(McuBase):
    def test_the_flash_runs_in_its_own_scope(self):
        """not in arcoscreen.service's cgroup: a restart of the display must not kill a write in progress"""
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertIn(ownmcu.SCOPE + ['true'], self.runner.cmds)            # tried first
        self.assertEqual(self.args[0][:len(ownmcu.SCOPE)], ownmcu.SCOPE)
        self.assertEqual(self.args[0][len(ownmcu.SCOPE):len(ownmcu.SCOPE) + 2], ['bash', ownmcu.SCRIPT])

    def test_without_systemd_run_it_runs_as_before(self):
        async def runner(args, timeout=45):
            self.runner.cmds.append(list(args))
            if args[0] == 'systemd-run':
                return 1, '', 'Failed to connect to bus: No medium found'
            return 0, '', ''
        self.s.cmd = runner
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.args[0][:2], ['bash', ownmcu.SCRIPT])


class MaintenanceBaseline(Base):
    def calls(self, answers):
        """server.history.totals answers one after the other: an exception is raised, a number is the total"""
        async def call(method, params=None, timeout=10):
            self.s.mr.calls.append((method, params))
            if method == 'server.history.totals':
                a = answers.pop(0)
                if isinstance(a, BaseException):
                    raise a
                return {'job_totals': {'total_print_time': a}}
            return {}
        self.s.mr.call = call

    def test_no_answer_first_sets_no_baseline(self):
        """the first call at the start times out (Moonraker not up yet); the real history then has 1000 h"""
        self.calls([asyncio.TimeoutError(), 1000 * 3600.0])
        run(self.s.refresh_print_total())
        self.assertNotIn('base', (self.s.settings.get('maint') or {}).get('rails_clean', {}))
        self.assertTrue(self.s.history_ok)                     # not switched to the local odometer
        run(self.s.refresh_print_total())
        self.assertEqual(self.s.maint.due(), [])               # before: every task due at once
        self.assertEqual(self.s.settings.get('maint')['rails_clean']['base'], 1000 * 3600.0)

    def test_a_dropped_connection_sets_none_either(self):
        self.calls([ConnectionError('moonraker disconnected'), 700 * 3600.0])
        run(self.s.refresh_print_total())
        run(self.s.refresh_print_total())
        self.assertEqual(self.s.maint.due(), [])

    def test_an_answer_without_history_still_counts_here(self):
        """Moonraker answered (no history component): the local odometer as before"""
        self.calls([RuntimeError('Method not found')])
        self.s.settings.set('maint_local', 12 * 3600.0)
        run(self.s.refresh_print_total())
        self.assertFalse(self.s.history_ok)
        self.assertEqual(self.s.settings.get('maint')['rails_clean']['base'], 12 * 3600.0)

    def test_a_stored_baseline_does_not_move(self):
        self.s.settings.set('maint', {'rails_clean': {'on': True, 'hours': 200, 'base': 50 * 3600.0, 'since': 1.0}})
        self.calls([asyncio.TimeoutError(), 300 * 3600.0])
        run(self.s.refresh_print_total())
        run(self.s.refresh_print_total())
        self.assertEqual(self.s.settings.get('maint')['rails_clean']['base'], 50 * 3600.0)
        self.assertEqual(self.s.maint.due(), [0])              # 250 h since its last service: due, as it was


class DeletePrinted(Base):
    def setUp(self):
        super().setUp()
        self.s.mr.dirs = {'gcodes': ROOT_LIST}
        self.s.handle('home:print')
        self.panel.page_detected(own_hmi.PAGES['files'])
        drain(self.panel)
        self.s.handle('files:open')
        settle()
        self.names = [f.name for f in self.s.files.files_here]

    def deleted(self):
        return [p['path'] for m, p in self.s.mr.calls if m == 'server.files.delete_file']

    def printing(self, name):
        self.s.state['print_stats'] = {'state': 'printing', 'filename': name}

    def check(self, name):
        self.s.files.selected.add(name)                        # as its check box does (root folder: rel == name)

    def test_the_printed_file_is_refused(self):
        name = self.names[0]
        self.printing(name)
        self.check(name)
        self.s.handle('files:delete')
        self.assertEqual(self.title(), 'Being printed')
        self.s.handle('confirm:yes')                           # a notice: nothing to run
        settle()
        self.assertEqual(self.deleted(), [])

    def test_other_files_may_go_during_a_print(self):
        self.printing(self.names[0])
        self.check(self.names[1])
        self.s.handle('files:delete')
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.deleted(), ['gcodes/' + self.names[1]])

    def test_delete_all_leaves_the_printed_file(self):
        self.printing(self.names[0])
        self.s.handle('files:delall')
        self.assertIn('%d' % (len(self.names) - 1), self.title())
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(len(self.deleted()), len(self.names) - 1)
        self.assertNotIn('gcodes/' + self.names[0], self.deleted())

    def test_a_print_started_while_the_question_stood(self):
        name = self.names[0]
        self.check(name)
        self.s.handle('files:delete')
        self.printing(name)                                    # Mainsail starts it meanwhile
        self.s.handle('confirm:yes')
        settle()
        self.assertEqual(self.deleted(), [])
        self.assertEqual(self.title(), 'Being printed')

    def test_a_paused_print_counts_too(self):
        name = self.names[0]
        self.s.state['print_stats'] = {'state': 'paused', 'filename': name}
        self.check(name)
        self.s.handle('files:delete')
        self.assertEqual(self.title(), 'Being printed')


if __name__ == '__main__':
    unittest.main()
