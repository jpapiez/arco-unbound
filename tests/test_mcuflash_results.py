"""The display's MCU flash judged by what was written, not only by the version read afterwards (audit 2026-11-30):

  * a selected MCU counts as done only with a successful write AND Klipper's version on it afterwards;
  * the power-cycle request outlives a new boot until the check after it succeeded;
  * an erased toolhead (<state dir>/f103-flash.state, written by install-katapult.sh) is offered as "flash the
    toolhead again", not as a power-cycle.   py -m pytest tests/test_mcuflash_results.py
"""
import json
import os
from unittest import mock

from arcoscreen import ownmcu, ownsystem, textfit       # noqa: E402
from test_audit_small_display import BODY_LINES, BODY_W, LANGS, WIDE_LINES, WIDE_W, lines   # noqa: E402
from test_mcuflash import WANT, Base, FakeProc   # noqa: E402  (tests/conftest.py puts the repo on sys.path)
from test_ownpanel import make_screen, run   # noqa: E402


class WriteResult(Base):
    def test_a_failed_host_install_is_no_success_even_with_the_same_version(self):
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}     # the old host MCU runs on
        self.procs.append(FakeProc(['::start host', '::step host flash', '::result host fail install', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.s.mcu_verified, {'host': False})
        self.assertNotIn(ownmcu.base_version(WANT), self.s.mcu_info)
        state, _ = self.s.mcu_row_state(self.s.mcu_rows[2])
        self.assertEqual(state, self.s.msg('mcu_r_fail'))

    def test_no_result_at_all_is_no_success(self):
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.procs.append(FakeProc(['::start host', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.s.mcu_verified, {'host': False})

    def test_a_written_host_with_the_version_is_a_success(self):
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.procs.append(FakeProc(['::start host', '::result host ok', '::finished']))
        run(self.s.mcu_flash(['host']))
        self.assertEqual(self.s.mcu_verified, {'host': True})

    def test_after_the_power_cycle_a_failed_write_stays_failed(self):
        self.s.mcu_state_save(stage='powercycle', sel=['f407', 'f103'], opened=False,
                              res={'f407': 'ok', 'f103': 'fail'})
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.s.mcu_verified, {'f407': True, 'f103': False})


class PowerCycleKept(Base):
    def setUp(self):
        super().setUp()
        self.boot = os.path.join(self.tmp, 'boot_id')
        self.set_boot('1111')
        patcher = mock.patch.object(ownsystem, 'BOOT_ID_FILE', self.boot)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_boot(self, value):
        with open(self.boot, 'w') as f:
            f.write(value + '\n')

    def new_service(self):
        s2, panel2, _, _ = make_screen(self.tmp)
        s2.FW_STATE, s2.sleep, s2.mcu_exec, s2.mr.call = self.s.FW_STATE, self.s.sleep, self.s.mcu_exec, self.s.mr.call
        s2.klippy = self.s.klippy
        s2.fw_settled = True
        s2.mcu_resume_check()
        self.settle(0.2)
        return s2, panel2

    def written(self):
        self.procs.append(FakeProc(['::start f407', '::step f407 flash', '::result f407 ok', '::powercycle']))
        run(self.s.mcu_flash(['f407']))

    def test_a_new_boot_with_the_main_board_unreachable_keeps_the_request(self):
        self.written()
        self.set_boot('2222')                         # Linux rebooted, the F407 still does not answer
        self.s.klippy = 'error'
        self.s.mr.printer_info = {'state': 'error', 'software_version': WANT,
                                  'state_message': "mcu 'mcu': Unable to connect"}
        self.versions = {}
        s2, _ = self.new_service()
        self.assertEqual(s2.mcu_verified, {'f407': False})
        with open(s2.mcu_state_path()) as f:
            st = json.load(f)
        self.assertEqual((st['stage'], st['sel']), ('powercycle', ['f407']))
        self.assertEqual(s2.mcu_note, s2.msg('mcu_check_again'))
        # the next boot checks again, and a good check ends it
        self.set_boot('3333')
        self.s.klippy = 'ready'
        self.s.mr.printer_info = {'state': 'ready', 'software_version': WANT, 'state_message': 'Printer is ready'}
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        s3, _ = self.new_service()
        self.assertEqual(s3.mcu_verified, {'f407': True})
        self.assertFalse(os.path.exists(s3.mcu_state_path()))

    def test_a_good_check_after_the_new_boot_ends_it(self):
        self.written()
        self.set_boot('2222')
        self.versions = {'mcu': WANT, 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        s2, _ = self.new_service()
        self.assertEqual(s2.mcu_verified, {'f407': True})
        self.assertFalse(os.path.exists(s2.mcu_state_path()))


class ToolheadEmpty(Base):
    def erased(self, stage='erased'):
        with open(self.s.fw_path('f103-flash.state'), 'w') as f:
            f.write('%s 2026-11-30 10:00\n' % stage)

    def test_the_start_offers_the_toolhead_flash_again(self):
        self.erased()
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.panel.current_page, 'confirm')
        body = self.panel.desired[('confirm', 't_body', 'txt')]
        self.assertIn(self.s.msg('mcu_empty_b').split('\r')[0][:30], body)
        self.procs.append(FakeProc(['::start f103', '::result f103 ok', '::powercycle']))
        self.s.handle('confirm:yes')
        self.settle(0.2)
        self.assertEqual(self.args[0][-1:], ['f103'])
        self.assertNotIn('--install-katapult', self.args[0])

    def test_the_check_after_the_power_cycle_names_the_empty_toolhead(self):
        self.erased('katapult')
        self.s.mcu_state_save(stage='powercycle', sel=['f407', 'f103'], opened=True, res={'f407': 'ok',
                                                                                         'f103': 'fail'})
        self.versions = {'mcu': WANT, 'mcu MKS_THR': '', 'mcu rpi': WANT}
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertEqual(self.s.mcu_verified, {'f407': True, 'f103': False})
        self.assertEqual(self.s.mcu_info, self.s.msg('mcu_empty_info'))
        self.assertEqual(self.s.mcu_sel, {'f103'})

    def test_nothing_without_the_record(self):
        self.s.fw_settled = True
        self.s.mcu_resume_check()
        self.settle(0.2)
        self.assertNotEqual(self.panel.current_page, 'confirm')

    def test_texts_in_every_language(self):
        for key in ('mcu_empty_t', 'mcu_empty_b', 'mcu_empty_go', 'mcu_empty_info', 'mcu_check_again',
                    'mcu_fail_katapult-silent', 'mcu_fail_ambiguous'):
            self.assertEqual(len(ownmcu.MSG[key]), len(LANGS), key)
            for i, text in enumerate(ownmcu.MSG[key]):
                self.assertTrue(text.strip(), key)
                self.assertNotIn('%', text, key)
                self.assertTrue(textfit.holds(textfit.DEFAULT_FONT, text), (key, LANGS[i]))

    def test_texts_fit_the_dialog_and_the_power_cycle_page(self):
        for key in ('mcu_empty_b', 'mcu_fail_katapult-silent', 'mcu_fail_ambiguous'):
            for i, t in enumerate(ownmcu.MSG[key]):
                self.assertLessEqual(sum(lines(p, BODY_W) for p in t.split('\r')), BODY_LINES, (key, LANGS[i]))
        for lang in LANGS:
            self.s.settings.set('lang', lang)
            for notes in (['mcu_fail_katapult-silent'], ['mcu_fail_ambiguous'], ['mcu_empty_info']):
                body = '\r'.join([self.s.msg('mh_cycle_fail', self.s.msg('mcu_f103')), self.s.msg('mh_cycle_rest')]
                                 + [self.s.msg(k) for k in notes])
                self.assertLessEqual(sum(lines(p, WIDE_W) for p in body.split('\r')), WIDE_LINES, (lang, notes))

    def test_an_ambiguous_main_board_is_named(self):
        self.procs.append(FakeProc(['::start f407', '::result f407 fail ambiguous', '::start host',
                                    '::result host ok', '::finished']))
        run(self.s.mcu_flash(['f407', 'host']))
        body = self.panel.desired[('confirm', 't_body', 'txt')]
        self.assertIn('printer_MCU.cfg', body)
        self.assertEqual(self.s.mcu_verified.get('f407'), False)
