# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Display core, audit 5 fixes (2026-12-14):

C5-1  Moonraker up, Klipper never settles (`disconnected`, or `startup` for good): the loading screen is left after
      KLIPPY_WAIT_MAX, so Home, System and the first-run setup are reachable. The setup page leaves a stamp, and
      arco-firstrun.sh opens the phone portal when an answering panel never shows the setup.
C5-2  A text that is no valid UTF-8 (a lone surrogate from a file name) costs one '?' on the panel, never the
      writer task; an exception in one poll tick does not end the poll loop; a vfat stick is mounted with utf8.
C5-3  A left-over package in a folder that is not UNBOUND-UPDATE: only the files its manifest names are deleted.
C5-5  A settings file that is valid JSON but no object gives the defaults; a write is synced before the rename.

Python parts: py -m pytest tests/test_display_core_audit5_fix.py
Shell parts (bash, skipped elsewhere): wsl ... python3 -m unittest test_display_core_audit5_fix"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownboot, ownprint, textfit, tjc, update      # noqa: E402
from arcoscreen import settings as settings_mod                              # noqa: E402
from arcoscreen.panel import Panel                                           # noqa: E402
from test_ownpanel import drain, make_screen, run                            # noqa: E402
import test_display_audit4 as t4                                             # noqa: E402
import test_firstrun_display_proof as fp                                     # noqa: E402

POSIX = os.name == 'posix' and bool(shutil.which('bash'))
SURROGATE = b'Halterung_f\xfcr_X.tft'.decode('utf-8', 'surrogateescape')   # a vfat name read as iso8859-1


# ================================================================================ C5-1 the loading screen
class BootBarKlipper(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.mr.connected = asyncio.Event()
        self.s.mr.connected.set()                       # Moonraker is up
        self.panel.page_detected(own_hmi.PAGES['boot'])

    def bar(self, age):
        now = time.monotonic()
        self.s.service_start = now - age
        self.s.boot_bar = {'val': 50.0, 'target': 50.0, 'done': False, 'since': now - age,
                           'host_start': now - age, 'started': True}

    def loop(self, ticks=400):
        n = {'i': 0}

        async def sleep(_):
            n['i'] += 1
            if n['i'] > ticks:
                raise RuntimeError('still on the loading screen')
        self.s.sleep = sleep
        drain(self.panel)
        try:
            run(self.s.boot_bar_loop())
        except RuntimeError:
            return False, drain(self.panel)
        return True, drain(self.panel)

    def test_klipper_never_connects_leaves_the_loading_screen(self):
        for state in ('disconnected', 'startup', None):
            self.s.klippy = state
            self.bar(ownboot.KLIPPY_WAIT_MAX + 5)
            left, cmds = self.loop()
            self.assertTrue(left, state)
            self.assertTrue(self.s.boot_bar['done'], state)
            self.assertIn('tm0.en=1', cmds, state)          # the panel's own way: home, or its setup
            self.assertTrue(self.s.restart_chime)           # the chime waits for a Klipper that comes later

    def test_not_before_the_wait_is_over(self):
        self.s.klippy = 'disconnected'
        self.bar(60)
        left, cmds = self.loop(ticks=50)
        self.assertFalse(left)
        self.assertNotIn('tm0.en=1', cmds)

    def test_a_slow_learned_start_waits_longer(self):
        self.s.settings.set('boot_secs', 150.0)             # 2 x 150 s > KLIPPY_WAIT_MAX
        self.s.klippy = 'startup'
        self.bar(ownboot.KLIPPY_WAIT_MAX + 5)
        left, _ = self.loop(ticks=50)
        self.assertFalse(left)
        self.bar(2 * 150.0 + 5)
        left, _ = self.loop()
        self.assertTrue(left)

    def test_never_while_the_display_flash_owns_the_screen(self):
        self.s.klippy = 'disconnected'
        self.bar(ownboot.KLIPPY_WAIT_MAX + 5)
        self.s.fw_flashing = True
        left, cmds = self.loop(ticks=50)
        self.assertFalse(left)
        self.assertNotIn('tm0.en=1', cmds)

    def test_setup_page_leaves_the_stamp_for_the_first_start(self):
        path = self.s.fw_path(self.s.SETUP_SHOWN)
        self.panel.goto('setup')
        self.assertFalse(os.path.exists(os.path.dirname(path)))    # no folder of its own (it exists on a printer)
        os.makedirs(os.path.dirname(path))
        self.panel.goto('home')
        self.panel.goto('setup')
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.path.dirname(path), os.path.dirname(self.s.FW_STATE))   # beside first-setup

    def test_the_stamp_name_is_the_one_the_first_start_reads(self):
        with open(os.path.join(ROOT, 'scripts', 'arco-firstrun.sh'), encoding='utf-8') as f:
            sh = f.read()
        self.assertIn('SETUP_SHOWN="$AHOME/.arco-unbound/%s"' % self.s.SETUP_SHOWN, sh)
        self.assertIn('FIRST_SETUP="$AHOME/.arco-unbound/first-setup"', sh)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FirstStartSetupShown(unittest.TestCase):
    """arco-firstrun.sh with the harness of test_firstrun_display_proof (its fake clock plays arcoscreen)"""
    setUp = fp.OfflineFirstStart.setUp
    fake = fp.OfflineFirstStart.fake
    hook = fp.OfflineFirstStart.hook
    run_firstrun = fp.OfflineFirstStart.run_firstrun
    assertPortal = fp.OfflineFirstStart.assertPortal
    assertDisplay = fp.OfflineFirstStart.assertDisplay

    ANSWER = ('[ "$t" -ge 5 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; mkdir -p "$(dirname "$MARKER")"; '
              'echo 1.0.9 > "$MARKER"; }\n')

    def test_a_panel_that_answers_but_never_shows_the_setup_gets_the_portal(self):
        # the loading screen never ends: the panel answers, the setup never comes, first-setup stays
        open(self.active, 'w').close()
        self.hook(self.ANSWER + 'exit 0')
        rc, out, calls = self.run_firstrun(ARCO_SETUP_SHOWN_WAIT='300')
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)
        self.assertIn('the setup did not show on it', out)

    def test_the_setup_shown_keeps_it_on_the_display(self):
        open(self.active, 'w').close()
        shown = os.path.join(self.home, '.arco-unbound', 'first-setup.shown')
        self.hook(self.ANSWER + '[ "$t" -ge 200 ] && touch "%s"\n[ "$t" -ge 400 ] && rm -f "$FIRST"; exit 0' % shown)
        rc, out, calls = self.run_firstrun(ARCO_SETUP_SHOWN_WAIT='300', ARCO_DISPLAY_SETUP_WINDOW='600')
        self.assertEqual(rc, 0, out)
        self.assertDisplay(out, calls)
        self.assertIn('setup done on the display', out)

    def test_a_stamp_from_an_earlier_boot_is_no_proof(self):
        open(self.active, 'w').close()
        shown = os.path.join(self.home, '.arco-unbound', 'first-setup.shown')
        fp.write(shown, '1\n')
        os.utime(shown, (1000, 1000))
        self.hook(self.ANSWER + 'exit 0')
        rc, out, calls = self.run_firstrun(ARCO_SETUP_SHOWN_WAIT='300')
        self.assertEqual(rc, 0, out)
        self.assertPortal(out, calls)


# ================================================================================ C5-2 text that is no UTF-8
class WriterSurvives(unittest.TestCase):
    def test_encode_replaces_a_lone_surrogate(self):
        self.assertEqual(tjc.encode('t.txt="%s"' % SURROGATE), b't.txt="Halterung_f?r_X.tft"\xff\xff\xff')
        self.assertEqual(tjc.encode('t.txt="Für"'), 't.txt="Für"'.encode('utf-8') + b'\xff\xff\xff')

    def test_the_writer_goes_on_after_such_a_text(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        sent = []
        p = Panel(sent.append, own_hmi.OBJECTS, own_hmi.PAGES, pace=0)
        p.goto('confirm')
        p.set('confirm.t_body.txt', SURROGATE)
        p.set('confirm.t_title.txt', 'after')

        async def go():
            writer = asyncio.ensure_future(p.run_writer())
            for _ in range(50):
                await asyncio.sleep(0.01)
                if any(b'after' in b for b in sent):
                    break
            self.assertFalse(writer.done(), writer.exception() if writer.done() else None)
            writer.cancel()
        run(go())
        self.assertTrue(any(b'Halterung_f?r_X.tft' in b for b in sent), sent)
        self.assertTrue(any(b'after' in b for b in sent), sent)

    def test_the_usb_notice_with_such_a_name_reaches_the_panel(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s, panel, _, _ = make_screen(tmp)
        s.confirm('USB', SURROGATE, yes=False)
        for cmd in drain(panel):
            tjc.encode(cmd)                              # none of them raises

    def test_one_bad_poll_tick_does_not_end_the_poll_loop(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s, _, _, _ = make_screen(tmp)
        n = {'sleep': 0, 'tick': 0}

        async def sleep(_):
            n['sleep'] += 1
            if n['sleep'] > 3:
                raise asyncio.CancelledError()

        def tick(k):
            n['tick'] += 1
            raise ValueError('boom')
        s.sleep = sleep
        s.poll_tick = tick
        with self.assertRaises(asyncio.CancelledError):
            run(s.poll_loop())
        self.assertEqual(n['tick'], 3)


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class UsbMountUtf8(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.bin)
        self.log = os.path.join(self.d, 'mount.log')
        for name, body in (('mountpoint', 'exit 1'), ('mkdir', 'exit 0'), ('logger', 'exit 0')):
            self.fake(name, body)

    def fake(self, name, body):
        fp.write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def mount_calls(self, fstype, ok_from=1):
        self.fake('blkid', 'echo %s' % fstype)
        # the n-th call succeeds (1 = the first)
        self.fake('mount', 'echo "$*" >> "%s"; [ "$(wc -l < "%s")" -ge %d ]' % (self.log, self.log, ok_from))
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        r = subprocess.run(['bash', os.path.join(ROOT, 'system', 'arco-usb-mount'), 'add', 'sdb1'], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return fp.read(self.log).splitlines()

    def test_vfat_gets_utf8(self):
        calls = self.mount_calls('vfat')
        self.assertEqual(len(calls), 1, calls)
        self.assertIn('utf8', calls[0])
        for opt in ('nosuid', 'nodev', 'noexec', 'uid=', 'gid='):
            self.assertIn(opt, calls[0])

    def test_a_vfat_that_refuses_utf8_is_mounted_as_before(self):
        calls = self.mount_calls('vfat', ok_from=2)
        self.assertEqual(len(calls), 2, calls)
        self.assertNotIn('utf8', calls[1])
        self.assertIn('uid=', calls[1])

    def test_other_filesystems_get_no_utf8(self):
        for fs, ok_from in (('exfat', 1), ('ext4', 2)):
            if os.path.exists(self.log):
                os.remove(self.log)
            calls = self.mount_calls(fs, ok_from)
            self.assertEqual(len(calls), ok_from, (fs, calls))
            self.assertFalse(any('utf8' in c for c in calls), (fs, calls))
            for c in calls:
                for opt in ('nosuid', 'nodev', 'noexec'):
                    self.assertIn(opt, c)


# ================================================================================ C5-3 the left-over package
class LeftPackageOwnFolder(t4.LeftPackage):
    """the package copied into a folder of the owner's: only its own files go"""

    def owner_folder(self, extra=()):
        pkg = self.package('USB-NET', sub='Prints')
        keep = os.path.join(pkg, 'boat.gcode')
        with open(keep, 'w') as f:
            f.write('G28\n')
        for name in extra:
            with open(os.path.join(pkg, name), 'w') as f:
                f.write('x')
        return pkg, keep

    def test_the_owner_s_files_and_folder_stay(self):
        pkg, keep = self.owner_folder()
        self.tap()
        self.assertEqual(self.title(), 'Delete the old package?')
        body = t4.flat(self.text('confirm', 't_body'))
        self.assertIn('Delete only the package files', body)
        self.assertIn('USB-NET/Prints', body)
        self.yes()
        self.assertEqual(self.title(), 'Package deleted')
        self.assertTrue(os.path.isfile(keep))
        self.assertEqual(sorted(os.listdir(pkg)), ['boat.gcode'])

    def test_a_folder_left_empty_goes_and_its_usb_folder_too(self):
        pkg = self.package('USB-NET', sub='unpacked-zip')
        self.tap()
        self.yes()
        self.assertFalse(os.path.exists(pkg))
        self.assertFalse(os.path.exists(os.path.join(self.gcodes, 'USB-NET')))

    def test_names_with_a_folder_and_user_files_stay(self):
        pkg, keep = self.owner_folder(extra=('FW_Arco-AMS_1.bin',))
        sub = os.path.join(pkg, 'sub')
        os.makedirs(sub)
        with open(os.path.join(sub, 'x.tft'), 'w') as f:
            f.write('x')
        with open(os.path.join(pkg, 'manifest.json'), 'w') as f:
            json.dump({'components': [
                {'id': 'unbound', 'name': 'Unbound kit', 'version': '1.0.8', 'file': 'unbound-1.0.8.tar.gz'},
                {'id': 'display', 'name': 'Display', 'version': '0.6.12', 'file': 'sub/x.tft'},
                {'id': 'ams', 'name': 'AMS', 'version': '25400', 'file': 'USER:FW_Arco-AMS_*.bin'},
                {'id': 'mcu', 'name': 'MCU', 'version': '1', 'file': '..'}]}, f)
        gone = self.s.update_local_remove(pkg)
        self.assertEqual(sorted(os.path.basename(g) for g in gone), ['manifest.json', 'unbound-1.0.8.tar.gz'])
        self.assertEqual(sorted(os.listdir(pkg)), ['FW_Arco-AMS_1.bin', 'boat.gcode', 'sub'])
        self.assertTrue(os.path.isfile(os.path.join(sub, 'x.tft')))
        self.assertTrue(os.path.isdir(os.path.join(self.gcodes, 'USB-NET')))

    def test_unbound_update_still_goes_whole(self):
        pkg = self.package('USB-NET')
        with open(os.path.join(pkg, 'README.txt'), 'w') as f:
            f.write('x')
        self.tap()
        self.assertIn('Delete the folder?', t4.flat(self.text('confirm', 't_body')))
        self.yes()
        self.assertFalse(os.path.exists(pkg))

    def test_new_text_six_languages_and_fit(self):
        name = self.s.update_local_name(os.path.join(self.gcodes, 'USB-NETWORK-COPY', 'UNBOUND-UPDATE-1.0.10'))
        t = update.MSG['up_del_files_b']
        self.assertEqual(len(t), len(t4.LANGS))
        for i, text in enumerate(t):
            body = text % name
            self.assertTrue(textfit.holds(t4.FONT, body), t4.LANGS[i])
            self.assertLessEqual(len(textfit.wrap(body, t4.BODY_W, t4.FONT).split('\r')), t4.BODY_LINES, t4.LANGS[i])


# ================================================================================ C5-5 the settings file
class SettingsFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.path = os.path.join(self.d, 'settings.json')

    def test_json_that_is_no_object_gives_the_defaults(self):
        for text in ('[]', 'null', '3', '"x"', '[1, 2]'):
            with open(self.path, 'w') as f:
                f.write(text)
            s = settings_mod.Settings(self.path)
            self.assertEqual(s.data, {}, text)
            self.assertEqual(s.get('lang', 'en'), 'en')
            s.set('lang', 'de')                          # and it can be written again
            with open(self.path) as f:
                self.assertEqual(json.load(f), {'lang': 'de'})

    def test_an_object_is_read_as_before(self):
        with open(self.path, 'w') as f:
            json.dump({'lang': 'fr', 'setup_done': True}, f)
        self.assertEqual(settings_mod.Settings(self.path).get('lang'), 'fr')

    def test_a_write_is_synced_before_the_rename(self):
        s = settings_mod.Settings(self.path)
        order = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch.object(settings_mod.os, 'fsync', lambda fd: (order.append('fsync'), real_fsync(fd))[1]), \
                mock.patch.object(settings_mod.os, 'replace',
                                  lambda a, b: (order.append('replace'), real_replace(a, b))[1]):
            s.set('setup_done', True)
        self.assertEqual(order[:2], ['fsync', 'replace'])
        with open(self.path) as f:
            self.assertEqual(json.load(f), dict(settings_mod.FRESH, setup_done=True))


if __name__ == '__main__':
    unittest.main()
