"""The order of an update, checked over every case: updatepkg.build_plan and run_steps.

Every combination of installed versions and ticked components of a package must give a plan that
  - holds what was ticked,
  - adds only what something in the plan needs,
  - leaves every `requires` satisfied once it has run,
  - installs host, display, AMS in that order, one at a time,
or it is refused with the reason -- never something in between. Then the run itself: nothing after a failed step,
and the split at a restart loses or repeats nothing.   py tests/test_update_plan.py"""
import itertools
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from arcoscreen import updatepkg as uu          # noqa: E402

ORDER = ['unbound', 'display', 'ams']


def package(requires=None, versions=None):
    versions = versions or {'unbound': '1.4.0', 'display': '2.3.0', 'ams': '25400'}
    requires = requires or {'display': {'unbound': '>=1.4.0'}, 'ams': {'unbound': '>=1.3.0', 'display': '>=2.0.0'}}
    return {cid: {'id': cid, 'name': cid, 'version': versions[cid], 'file': cid + '.bin', 'order': n,
                  'requires': dict(requires.get(cid, {})), 'reboot': cid == 'unbound'}
            for n, cid in enumerate(ORDER, 1)}


INSTALLED = {   # per component: not there, too old for the others, old but good enough, the package's, newer
    'unbound': [None, '1.2.0', '1.3.5', '1.4.0', '1.6.0'],
    'display': [None, '1.0.0', '2.0.0', '2.3.0', '2.9.0'],
    'ams': [None, 'V-H18-I18-F25328', 'V-H18-I18-F25400', 'V-H18-I18-F25500'],
}
PACKAGES = {
    'chain': package(),
    'none': package(requires={'display': {}, 'ams': {}}),
    'mutual': package(requires={'unbound': {'display': '>=2.3.0'}, 'display': {'unbound': '>=1.4.0'}, 'ams': {}}),
    'impossible': package(requires={'display': {'unbound': '>=9.0.0'}, 'ams': {'display': '>=2.0.0'}}),
}


def cases():
    for pname, comps in PACKAGES.items():
        for versions in itertools.product(*(INSTALLED[c] for c in ORDER)):
            installed = dict(zip(ORDER, versions))
            for n in range(1, len(ORDER) + 1):
                for selected in itertools.combinations(ORDER, n):
                    yield pname, comps, installed, list(selected)


def after(comps, installed, plan):
    return {cid: comps[cid]['version'] if cid in plan else installed.get(cid) for cid in ORDER}


def unmet(comps, plan, versions):
    return [(cid, dep, c) for cid in plan for dep, c in comps[cid]['requires'].items()
            if not uu.satisfies(uu.KIND.get(dep, 'semver'), versions[dep], c)]


class Plan(unittest.TestCase):
    def test_every_case_gives_a_sound_plan_or_a_refusal(self):
        planned = refused = 0
        for pname, comps, installed, selected in cases():
            where = (pname, installed, selected)
            try:
                plan, _ = uu.build_plan(comps, installed, selected)
            except uu.PlanBlocked as e:
                refused += 1
                # a refusal is only right when the package cannot satisfy that need at all
                self.assertFalse(uu.satisfies(uu.KIND.get(e.dep, 'semver'), comps[e.dep]['version'], e.constraint),
                                 where)
                self.assertFalse(uu.satisfies(uu.KIND.get(e.dep, 'semver'), installed.get(e.dep), e.constraint),
                                 where)
                continue
            planned += 1
            self.assertTrue(set(selected) <= set(plan), where)                       # what was ticked is in
            self.assertEqual(plan, sorted(plan, key=ORDER.index), where)             # host, display, AMS
            self.assertEqual(len(plan), len(set(plan)), where)                       # each once
            self.assertEqual(unmet(comps, plan, after(comps, installed, plan)), [], where)   # all needs met after
            for extra in set(plan) - set(selected):                                  # nothing added without need
                rest = [c for c in plan if c != extra]
                self.assertTrue(unmet(comps, rest, after(comps, installed, rest)), (where, 'needless', extra))
        self.assertGreater(planned, 1000)
        self.assertGreater(refused, 50)

    def test_the_same_question_gives_the_same_plan_whatever_the_ticking_order(self):
        comps = PACKAGES['chain']
        installed = {'unbound': '1.2.0', 'display': '1.0.0', 'ams': None}
        plans = {tuple(uu.build_plan(comps, installed, list(p))[0]) for p in itertools.permutations(ORDER)}
        self.assertEqual(plans, {('unbound', 'display', 'ams')})

    def test_all_means_every_component(self):
        comps = PACKAGES['chain']
        plan, _ = uu.build_plan(comps, {'unbound': '1.4.0', 'display': '2.3.0', 'ams': 'F25400'}, ['all'])
        self.assertEqual(plan, ORDER)

    def test_unknown_component_is_refused(self):
        with self.assertRaises(ValueError):
            uu.build_plan(PACKAGES['chain'], {}, ['bed'])


class Run(unittest.TestCase):
    """run_steps with the installers replaced: who is called, in which order, and where it stops"""

    def run_plan(self, plan, fail_at=None, verify_fails=None, reboot=True):
        comps = package()
        comps['unbound']['reboot'] = reboot
        calls, saved = [], []

        def installer(cid):
            def install(c, pkgdir, dry):
                self.assertEqual(self.active, [], 'two components at once')
                self.active.append(cid)
                calls.append(cid)
                self.active.remove(cid)
                return 1 if cid == fail_at else 0
            return install
        self.active = []
        ended = None
        with mock.patch.object(uu, 'INSTALL', {c: installer(c) for c in ORDER}), \
                mock.patch.object(uu, 'verify_component', lambda cid, want: cid != verify_fails), \
                mock.patch.object(uu, 'save_pending', lambda pkgdir, rest, dry: saved.append(list(rest))), \
                mock.patch('builtins.print'):
            try:
                uu.run_steps(comps, {}, '/pkg', list(plan), False)
            except SystemExit as e:
                ended = str(e)
        return calls, saved, ended

    def test_one_after_the_other_in_plan_order(self):
        calls, saved, ended = self.run_plan(ORDER, reboot=False)
        self.assertEqual((calls, saved, ended), (ORDER, [], None))

    def test_a_failed_step_runs_nothing_after_it(self):
        for i, bad in enumerate(ORDER):
            calls, saved, ended = self.run_plan(ORDER, fail_at=bad, reboot=False)
            self.assertEqual(calls, ORDER[:i + 1], bad)
            self.assertIn('ABBRUCH', ended)
            self.assertEqual(saved, [])

    def test_a_wrong_version_after_a_step_stops_too(self):
        calls, saved, ended = self.run_plan(ORDER, verify_fails='display', reboot=False)
        self.assertEqual(calls, ['unbound', 'display'])
        self.assertIn('ABBRUCH', ended)

    def test_restart_split_loses_and_repeats_nothing(self):
        for n in range(1, len(ORDER) + 1):
            for plan in itertools.combinations(ORDER, n):
                calls, saved, ended = self.run_plan(plan)
                if plan[0] == 'unbound' and len(plan) > 1:        # host first, more to do: stop for the restart
                    self.assertEqual(calls, ['unbound'], plan)
                    self.assertEqual(saved, [list(plan[1:])], plan)
                    second, saved2, _ = self.run_plan(saved[0])    # what the resume gets
                    self.assertEqual(calls + second, list(plan), plan)
                    self.assertEqual(saved2, [], plan)
                else:                                             # nothing to wait for
                    self.assertEqual((calls, saved), (list(plan), []), plan)

    def test_a_failed_host_step_saves_nothing_for_later(self):
        calls, saved, ended = self.run_plan(ORDER, fail_at='unbound')
        self.assertEqual((calls, saved), (['unbound'], []))


class AmsStep(unittest.TestCase):
    """the AMS step: checked tool, firmware and AMS model, the port handed over only while the update runs and
    always given back, the unit named by its stable port, and an update that did not finish remembered with a copy
    of the firmware"""

    ENTRY = {'version': '25400', 'hw': 18, 'image': 18, 'sha256': '0' * 64}

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.fw = os.path.join(self.tmp, 'FW_test.bin')
        with open(self.fw, 'wb') as f:
            f.write(b'firmware')
        self.calls, self.cmds, self.why, self.rc, self.back = [], [], None, 0, 'V-H18-I18-F25400'
        self.comp = {'id': 'ams', 'name': 'AMS', 'version': '25400', 'file': 'USER:FW_*.bin'}
        state = os.path.join(self.tmp, 'state')

        def gcode(script, timeout=15):
            self.calls.append(script)
            return self.release_ok or 'RELEASE=0' in script

        def run(cmd, dry):
            self.calls.append('run')
            self.cmds.append(cmd)
            self.seen_marker = uu.ams_pending()
            return self.rc
        self.release_ok = True
        for attr, new in (('gcode', gcode), ('_run', run), ('ams_check', lambda *a: self.why),
                          ('wait_ams_back', lambda: self.back), ('known_ams', lambda sha: self.ENTRY),
                          ('ams_live', lambda: {'port': '/dev/ttyACM1', 'version': 'V-H18-I18-F25328'}),
                          ('stable_port', lambda p: '/dev/serial/by-id/ams-unit-1'),
                          ('AMS_STATE_DIR', state), ('AMS_PENDING', os.path.join(state, 'ams-update.json')),
                          ('AMS_COPY', os.path.join(state, 'ams-firmware.bin'))):
            p = mock.patch.object(uu, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def step(self):
        return uu.install_ams(self.comp, self.tmp, False)

    def test_runs_between_release_and_take_back_and_forgets_the_marker(self):
        self.assertEqual(self.step(), 0)
        self.assertEqual(self.calls, [uu.AMS_RELEASE, 'run', uu.AMS_TAKE_BACK])
        self.assertEqual(self.seen_marker['version'], '25400')          # remembered while it ran
        self.assertIsNone(uu.ams_pending())
        self.assertFalse(os.path.exists(uu.AMS_COPY))

    def test_the_updater_gets_exactly_this_unit_and_its_model(self):
        self.step()
        cmd = self.cmds[0]
        self.assertEqual(cmd[2:], ['--flash', self.fw, '/dev/serial/by-id/ams-unit-1', '--expect', 'H18-I18'])
        self.assertEqual((self.seen_marker['port'], self.seen_marker['expect']),
                         ('/dev/serial/by-id/ams-unit-1', [18, 18]))

    def test_a_failed_update_gives_the_port_back_and_stays_remembered(self):
        self.rc = 1          # 3 is the updater's "untouched" since 2026-12-14 (test_flash_audit5_rest)
        self.assertNotEqual(self.step(), 0)
        self.assertEqual(self.calls, [uu.AMS_RELEASE, 'run', uu.AMS_TAKE_BACK])
        pend = uu.ams_pending()
        self.assertEqual(pend['version'], '25400')
        with open(pend['firmware'], 'rb') as f:
            self.assertEqual(f.read(), b'firmware')                    # the kept copy, no stick needed

    def test_an_ams_that_does_not_come_back_stays_remembered(self):
        self.back = None
        self.assertNotEqual(self.step(), 0)
        self.assertIsNotNone(uu.ams_pending())

    def test_a_wrong_version_afterwards_stays_remembered(self):
        self.back = 'V-H18-I18-F25328'
        self.assertNotEqual(self.step(), 0)
        self.assertIsNotNone(uu.ams_pending())

    def test_resume_runs_from_the_kept_copy_on_the_remembered_unit(self):
        self.rc = 1
        self.step()
        self.rc, self.calls, self.cmds = 0, [], []
        with mock.patch.object(uu, 'ams_live', lambda: {}):            # the AMS waits: arco_ams knows nothing
            self.assertEqual(uu.resume_ams(), 0)
        self.assertEqual(self.calls, [uu.AMS_RELEASE, 'run', uu.AMS_TAKE_BACK])
        self.assertEqual(self.cmds[0][2:], ['--flash', uu.AMS_COPY, '/dev/serial/by-id/ams-unit-1', '--expect',
                                            'H18-I18', '--resume'])
        self.assertIsNone(uu.ams_pending())

    def test_no_release_no_update(self):
        self.release_ok = False
        self.assertNotEqual(self.step(), 0)
        self.assertEqual(self.calls, [uu.AMS_RELEASE])
        self.assertIsNone(uu.ams_pending())

    def test_a_failed_check_touches_nothing(self):
        for why in ('tool', 'unknown', 'mismatch', 'model', 'noams', 'pending'):
            self.why, self.calls = why, []
            self.assertNotEqual(self.step(), 0)
            self.assertEqual(self.calls, [])
            self.assertIsNone(uu.ams_pending())


class AmsTool(unittest.TestCase):
    """the updater the display runs: its checksum in step with the script, the list of checked firmware, the model
    of the AMS connected"""

    def test_checksum_in_step_with_the_script(self):
        path = os.path.join(ROOT, 'scripts', 'ams-update.py')
        self.assertEqual(uu.file_sha256(path, text=True), uu.AMS_UPDATER_SHA256,
                         'scripts/ams-update.py changed: put its sha256 into updatepkg.AMS_UPDATER_SHA256')

    def test_the_check_refuses_a_changed_or_missing_tool(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        tool = os.path.join(tmp, 'ams-update.py')
        with open(os.path.join(ROOT, 'scripts', 'ams-update.py'), 'rb') as a, open(tool, 'wb') as b:
            b.write(a.read() + b'# changed\n')
        with mock.patch.object(uu, 'AMS_UPDATER', tool):
            self.assertEqual(uu.ams_check(tool, '25328'), 'tool')
        with mock.patch.object(uu, 'AMS_UPDATER', tool + '.none'):
            self.assertEqual(uu.ams_check(tool, '25328'), 'tool')

    def test_known_firmware_list(self):
        import json
        with open(uu.AMS_KNOWN) as f:
            entries = json.load(f)['firmware']
        self.assertTrue(entries)
        for e in entries:
            self.assertRegex(e['sha256'], r'^[0-9a-f]{64}$')
            self.assertIsNotNone(uu.parse_ver('int', e['version']))
            self.assertIsNotNone(uu.entry_identity(e), 'every entry names the AMS model (hw, image)')
        self.assertEqual(sorted(os.listdir(os.path.dirname(uu.AMS_KNOWN))), ['known.json'])   # no firmware here

    def check(self, fw, version, live, pend=None, resume=False):
        entry = {'sha256': uu.file_sha256(fw), 'version': '25328', 'hw': 18, 'image': 18}
        with mock.patch.object(uu, 'AMS_UPDATER', os.path.join(ROOT, 'scripts', 'ams-update.py')), \
                mock.patch.object(uu, 'known_ams', lambda sha: entry if sha == entry['sha256'] else None), \
                mock.patch.object(uu, 'ams_live', lambda: live), mock.patch.object(uu, 'ams_pending', lambda: pend):
            return uu.ams_check(fw, version, resume)

    def test_firmware_and_model(self):
        import tempfile
        fw = os.path.join(tempfile.mkdtemp(), 'fw.bin')
        with open(fw, 'wb') as f:
            f.write(b'a checked firmware')
        ams = {'port': '/dev/ttyACM1', 'version': 'V-H18-I18-F25328'}
        self.assertIsNone(self.check(fw, '25328', ams))
        self.assertEqual(self.check(fw, '25400', ams), 'mismatch')
        self.assertEqual(self.check(fw, '25328', dict(ams, version='V-H16-I16-F26150')), 'model')
        self.assertEqual(self.check(fw, '25328', {}), 'noams')                      # Klipper down / no AMS
        self.assertEqual(self.check(fw, '25328', {'port': '/dev/ttyACM1', 'version': None},
                                    pend={'port': 'x', 'expect': [18, 18]}), 'pending')
        with mock.patch.object(uu, 'AMS_UPDATER', os.path.join(ROOT, 'scripts', 'ams-update.py')):
            self.assertEqual(uu.ams_check(fw, '25328'), 'unknown')                 # not in the real list

    def test_resume_takes_the_model_from_the_marker(self):
        import tempfile
        fw = os.path.join(tempfile.mkdtemp(), 'fw.bin')
        with open(fw, 'wb') as f:
            f.write(b'a checked firmware')
        self.assertIsNone(self.check(fw, '25328', {}, pend={'port': 'p', 'expect': [18, 18]}, resume=True))
        self.assertEqual(self.check(fw, '25328', {}, pend={'port': 'p', 'expect': [16, 16]}, resume=True), 'model')
        self.assertEqual(self.check(fw, '25328', {}, pend=None, resume=True), 'noams')

    def test_identity(self):
        self.assertEqual(uu.ams_identity('V-H18-I18-F25328'), (18, 18))
        self.assertEqual(uu.ams_identity('V-H18-I18-F25328-SN2'), (18, 18))
        self.assertIsNone(uu.ams_identity(None))

    def test_the_tool_passes_its_selftest(self):
        import subprocess
        out = subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', 'ams-update.py'), '--selftest'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('SELFTEST PASS', out.stdout)


if __name__ == '__main__':
    unittest.main()
