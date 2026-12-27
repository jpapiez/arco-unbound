"""Fixes from the diff reviews of 1.0.11 and 1.0.12 (2026-12-14), boot, Wi-Fi, privacy and installer:

  11-Boot-1  scripts/arco-firstrun.sh      "offline by choice" only when the owner ended the open first-run setup on
                                           the display in this boot -- never for a first start armed again by
                                           arco-wifi-rearm.sh (no setup open), and not for a setup removed unseen
  12-Boot-1  scripts/arco-privacy.sh       "on" while the setup portal runs records wpa_supplicant@wlan0 (the portal
                                           had stopped it), so "off" brings the Wi-Fi back without a restart
  12-Boot-2  selfflash/install-unbound.sh  the record of a run whose stick was not plugged in is kept on a list: a new
                                           arming, or one that fails, no longer loses the reminder
  12-Boot-3  selfflash/install-unbound.sh  stick_cleanup leaves .arco-seed-declined beside the owner's wifi-seed.txt
  12-Boot-4  scripts/optimize-boot.sh      git config as the owner from a working directory the owner can enter
  12-Boot-5  scripts/wifi-portal/portal.py an overall deadline per connection: slow drips hold no slot for ever
  11-U-1     selfflash/install-unbound.sh  image_kernel_of cuts the zero runs into lines before grep (bounded memory)
  11-U-2     selfflash/install-unbound.sh  arco_system_kind in a root login shell looks into the homes

The shell tests need bash on a POSIX system (WSL: python3 -m unittest test_review_fixes_boot, from tests/); the portal
test runs anywhere."""
import gzip
import importlib.util
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'scripts')
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
OPT = os.path.join(SCRIPTS, 'optimize-boot.sh')
PORTAL = os.path.join(SCRIPTS, 'wifi-portal', 'portal.py')
POSIX = os.name == 'posix' and bool(shutil.which('bash'))


def read(path, mode='r'):
    with open(path, mode, **({} if 'b' in mode else {'encoding': 'utf-8'})) as fh:
        return fh.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def function(src, name):
    """the shell function `name` up to its closing brace at the start of a line"""
    a = re.search(r'(?m)^%s\s*\(\)\s*\{' % re.escape(name), src)
    assert a, name
    b = src.index('\n}\n', a.start())
    return src[a.start():b + 3]


# ---- 11-Boot-1: the "offline by choice" stamp -----------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class OfflineStampOnlyByTheOwner(unittest.TestCase):
    def setUp(self):
        from test_firstrun_display_proof import OfflineFirstStart
        self.h = OfflineFirstStart('run')
        self.h.setUp()
        self.addCleanup(shutil.rmtree, self.h.d, True)
        self.mark = os.path.join(self.h.d, 'lib', 'firstrun-rearmed')
        self.stamp = os.path.join(self.h.d, 'lib', 'offline-by-choice')
        open(self.h.active, 'w').close()
        self.answer = ('[ "$t" -ge 5 ] && [ ! -e "$MARKER" ] && { echo "done 0" > "$STATE"; '
                       'mkdir -p "$(dirname "$MARKER")"; echo 1.0.9 > "$MARKER"; }\n')

    def firstrun(self):
        return self.h.run_firstrun(ARCO_REARM_MARK=self.mark, ARCO_OFFLINE_STAMP=self.stamp)

    def test_rearmed_without_a_setup_writes_no_stamp(self):
        # armed again by the re-arm (network lost after a Wi-Fi reset): no first-setup, the panel answers
        write(self.mark, 'x\n')
        os.remove(self.h.first)
        self.h.hook(self.answer + 'exit 0')
        rc, out, calls = self.firstrun()
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.stamp), out)
        self.assertIn('not recorded as offline by choice', out)
        self.assertNotIn('portal at', calls)
        self.assertIn('systemctl disable arco-firstrun.service', calls)

    def test_a_setup_removed_unseen_writes_no_stamp(self):
        # arcoscreen removes first-setup on its own when restored settings say it was done: the owner chose nothing
        self.h.hook(self.answer + '[ "$t" -ge 100 ] && rm -f "$FIRST"; exit 0')
        rc, out, calls = self.firstrun()
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.stamp), out)

    def test_a_shown_stamp_from_an_earlier_boot_does_not_count(self):
        write(self.h.first + '.shown', '1\n')
        os.utime(self.h.first + '.shown', (1000, 1000))
        self.h.hook(self.answer + '[ "$t" -ge 100 ] && rm -f "$FIRST"; exit 0')
        rc, out, calls = self.firstrun()
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.stamp), out)

    def test_done_on_the_shown_setup_still_writes_it(self):
        self.h.hook(self.answer + '[ "$t" -ge 50 ] && : > "$FIRST.shown"\n[ "$t" -ge 100 ] && rm -f "$FIRST"; exit 0')
        rc, out, calls = self.firstrun()
        self.assertEqual(rc, 0, out)
        self.assertIn('setup done on the display, without a network', out)
        self.assertTrue(os.path.exists(self.stamp), out)


# ---- 12-Boot-1: privacy on while the portal runs -------------------------------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('flock'), 'needs bash and flock on a POSIX system')
class PrivacyWhileThePortalRuns(unittest.TestCase):
    def setUp(self):
        from test_privacy_helper import Helper
        self.h = Helper('test_on_switches_everything_off_and_remembers')
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.run_parent = os.path.join(self.h.d, 'run')
        os.makedirs(self.run_parent)
        s = read(self.h.copy)
        self.assertEqual(s.count('\nPORTAL_RUN_PARENT=/run\n'), 1)
        write(self.h.copy, s.replace('\nPORTAL_RUN_PARENT=/run\n', '\nPORTAL_RUN_PARENT=%s\n' % self.run_parent), 0o755)
        # the portal stopped the normal Wi-Fi for its access point; wlan0 is up with the access point's address
        os.remove(os.path.join(self.h.active, 'wpa_supplicant@wlan0.service'))

    def wpa_active(self):
        return os.path.exists(os.path.join(self.h.active, 'wpa_supplicant@wlan0.service'))

    def test_off_brings_the_wifi_back(self):
        os.makedirs(os.path.join(self.run_parent, 'arco-portal.Ab12Cd'))
        r = self.h.run_helper('on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('services=wpa_supplicant@wlan0.service\n', read(self.h.state))
        self.assertFalse(self.wpa_active())
        os.rmdir(os.path.join(self.run_parent, 'arco-portal.Ab12Cd'))      # the portal went down with the mode
        r = self.h.run_helper('off')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.wpa_active(), self.h.calls())
        self.assertIn('systemctl start wpa_supplicant@wlan0.service', self.h.calls())

    def test_without_the_portal_nothing_is_added(self):
        r = self.h.run_helper('on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('services=\n', read(self.h.state))

    def test_a_link_is_no_portal(self):
        os.symlink(self.h.d, os.path.join(self.run_parent, 'arco-portal.link'))
        r = self.h.run_helper('on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('services=\n', read(self.h.state))

    def test_recorded_once_when_it_still_ran(self):
        write(os.path.join(self.h.active, 'wpa_supplicant@wlan0.service'), '')
        os.makedirs(os.path.join(self.run_parent, 'arco-portal.Ab12Cd'))
        r = self.h.run_helper('on')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('services=wpa_supplicant@wlan0.service\n', read(self.h.state))

    def test_the_portal_keeps_its_run_directory_where_the_helper_looks(self):
        sh = read(os.path.join(SCRIPTS, 'wifi-portal', 'wifi-portal.sh'))
        self.assertIn('RUN_PARENT="${ARCO_PORTAL_RUN_PARENT:-/run}"', sh)
        self.assertIn('mktemp -d "$RUN_PARENT/arco-portal.XXXXXX"', sh)


# ---- 12-Boot-2 / 12-Boot-3: the stick records -----------------------------------------------------------------------
try:
    from test_installer_audit5_rest import Armed
except Exception:                                   # pragma: no cover - the rig needs POSIX
    Armed = None


if Armed is not None:
    class StickRecords(Armed):
        def records(self):
            return sorted(n for n in os.listdir(self.sd) if n.startswith('stick-files'))

        def armed_and_unplugged(self):
            """a run with the Wi-Fi on its stick, cancelled while that stick is away; the stick comes back later"""
            self.seed()
            rc, out = self.arm()
            self.assertEqual(rc, 0, out)
            self.assertIn('.arco-wifi.conf', self.on_stick())
            old_tok = self.token()
            self.away = self.stick + '-away'
            os.rename(self.stick, self.away)
            os.makedirs(self.stick)                        # another stick at the same place
            self.image(sidecar=True)
            return old_tok

        def test_a_new_arming_keeps_the_older_record(self):
            old_tok = self.armed_and_unplugged()
            self.seed()
            rc, out = self.arm()
            self.assertEqual(rc, 0, out)
            self.assertIn('not plugged in', out)
            self.assertEqual(self.records(), ['stick-files', 'stick-files.' + old_tok])
            self.assertIn('TOKEN=%s\n' % self.token(), read(os.path.join(self.sd, 'stick-files')))
            # said again at the next run, while the new arming is pending
            rc, out = self.call('stick_leftover_note')
            self.assertIn('.arco-wifi.conf (your Wi-Fi password)', out)
            self.assertIn(self.stick, out)

        def test_a_failed_arming_keeps_the_older_record(self):
            old_tok = self.armed_and_unplugged()
            self.seed()
            rc, out = self.arm(FAKE_UIR='nojob')
            self.assertNotEqual(rc, 0, out)
            self.assertEqual(self.records(), ['stick-files.' + old_tok])
            rc, out = self.call('stick_leftover_note')
            self.assertIn('.arco-wifi.conf (your Wi-Fi password)', out)

        def test_the_old_stick_plugged_in_again_is_cleaned(self):
            old_tok = self.armed_and_unplugged()
            self.seed()
            rc, out = self.arm()
            self.assertEqual(rc, 0, out)
            new = self.stick + '-new'
            os.rename(self.stick, new)
            os.rename(self.away, self.stick)              # the old stick is back, the new one away
            rc, out = self.disarm()
            self.assertFalse(os.path.exists(os.path.join(self.stick, '.arco-wifi.conf')), out)
            self.assertNotIn('stick-files.' + old_tok, self.records())
            self.assertIn('stick-files', self.records())  # the new run's stick is still away: its note stays
            self.assertIn('not plugged in', out)

        def test_the_declined_marker_stays_on_the_stick(self):
            self.seed()
            write(os.path.join(self.stick, 'no_wifi.txt'), '')
            rc, out = self.arm()
            self.assertEqual(rc, 0, out)
            self.assertIn('.arco-seed-declined', self.on_stick())
            rc, out = self.disarm()
            self.assertEqual(rc, 0, out)
            self.assertEqual(self.on_stick(), ['.arco-seed-declined'], out)
            self.assertIn('left on the stick: .arco-seed-declined', out)
            self.assertEqual(self.records(), [])


# ---- 11-U-1 / 11-U-2: the installer's look at the system and at an image ------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class InstallerFunctions(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        src = read(INSTALLER)
        self.lib = os.path.join(self.d, 'lib.sh')
        one_line = re.search(r'(?m)^img_cat_of\(\)\{.*\}$', src).group(0)
        write(self.lib, one_line + '\n' + '\n'.join(function(src, n) for n in
                                                    ('image_kernel_of', 'kind_in_home', 'arco_system_kind')) + '\n')

    def sh(self, script, **env):
        e = {k: v for k, v in os.environ.items() if k not in ('SUDO_USER',)}
        e.update(env)
        r = subprocess.run(['bash', '-c', '. "$1"; ' + script, 'x', self.lib], env=e, capture_output=True, text=True,
                           timeout=300)
        return r.returncode, r.stdout.strip(), r.stderr

    # 11-U-2
    def kind(self, home, **extra):
        homes = os.path.join(self.d, 'home')
        os.makedirs(homes, exist_ok=True)
        env = dict(HOME=home, ARCO_ROOT_HOME=os.path.join(self.d, 'root'), ARCO_HOMES_DIR=homes)
        env.update(extra)
        return self.sh('arco_system_kind', **env)[1]

    def test_a_root_login_shell_on_unbound(self):
        root = os.path.join(self.d, 'root')
        os.makedirs(root)
        os.makedirs(os.path.join(self.d, 'home', 'mks', 'arco-unbound', 'scripts'))
        self.assertEqual(self.kind(root), 'unbound')

    def test_a_root_login_shell_on_the_predecessor(self):
        root = os.path.join(self.d, 'root')
        os.makedirs(root)
        write(os.path.join(self.d, 'home', 'mks', 'arco-unleashed', '.kit-commit'), 'x\n')
        self.assertEqual(self.kind(root), 'unleashed')

    def test_a_root_login_shell_on_the_factory_system(self):
        root = os.path.join(self.d, 'root')
        os.makedirs(os.path.join(self.d, 'home', 'mks'))
        os.makedirs(root)
        self.assertEqual(self.kind(root), 'stock')

    def test_the_callers_home_decides_first(self):
        me = os.path.join(self.d, 'home', 'pi')
        os.makedirs(os.path.join(me, 'arco-unleashed', 'scripts'))
        os.makedirs(os.path.join(self.d, 'home', 'mks', 'arco-unbound', 'scripts'))
        self.assertEqual(self.kind(me), 'unleashed')

    def test_another_users_home_is_not_searched(self):
        me = os.path.join(self.d, 'elsewhere')
        os.makedirs(me)
        os.makedirs(os.path.join(self.d, 'home', 'mks', 'arco-unbound', 'scripts'))
        self.assertEqual(self.kind(me), 'stock')

    # 11-U-1
    def test_the_kernel_is_found_with_little_memory(self):
        """a boot partition of zero runs without a line break: grep held it whole; with tr it is cut at the zeros"""
        img = os.path.join(self.d, 'arco-emmc-backup.img.gz')
        start = 32768 * 512
        chunk = b'\0' * (8 * 1024 * 1024)
        with gzip.open(img, 'wb', compresslevel=1) as gz:
            for _ in range(start // len(chunk)):
                gz.write(chunk)
            for _ in range(24):                           # 192 MiB of zeros before the version string
                gz.write(chunk)
            gz.write(b'\x01\x02Linux version 5.16.17-sun50iw9 (builder@host) #1 SMP\x00\x03')
            gz.write(chunk)
        # 128 MiB of address space for each tool: the old pipeline's grep needs more than the 192 MiB "line"
        rc, out, err = self.sh('ulimit -v 131072; image_kernel_of "$IMG"', IMG=img)
        self.assertEqual(out, '5.16', err)

    def test_the_pipeline_cuts_at_the_zeros(self):
        body = function(read(INSTALLER), 'image_kernel_of')
        self.assertLess(body.index("tr '\\000' '\\n'"), body.index('grep -a -o -m1'))


# ---- 12-Boot-4: git config from a working directory the owner can enter ------------------------------------------
@unittest.skipUnless(POSIX and shutil.which('git'), 'needs bash and git on a POSIX system')
class OwnerGitConfig(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.home = os.path.join(self.d, 'home', 'mks')
        self.rootonly = os.path.join(self.d, 'root')
        self.bin = os.path.join(self.d, 'bin')
        os.makedirs(self.home)
        os.makedirs(self.rootonly)
        write(os.path.join(self.bin, 'id'), '#!/bin/bash\n[ "$*" = -u ] && { echo 0; exit 0; }\nexit 0\n', 0o755)
        # runuser -u mks -- cmd...: as that user, from root's working directory; a directory only root may enter
        # (0700, e.g. /root) makes the owner's git die the way it does on the printer
        write(os.path.join(self.bin, 'runuser'),
              '#!/bin/bash\ncase "$PWD" in "$ROOTONLY"*) echo "fatal: Unable to read current working directory: '
              'Permission denied" >&2; exit 128 ;; esac\nshift 3\nexec "$@"\n', 0o755)
        src = read(OPT)
        a = src.index('owner_git(){')
        b = src.index('\nfi\n', src.index('if [ -n "${AHOME:-}" ] && command -v git', a)) + 4
        script = ('AUSER=mks\nAHOME=%s\nFAILS=0\nstep_failed(){ FAILS=$((FAILS + 1)); }\n%s\n%s\necho "FAILS=$FAILS"\n'
                  % (self.home, function(src, 'as_owner'), src[a:b]))
        self.script = os.path.join(self.d, 'git-block.sh')
        write(self.script, script)

    def test_written_from_roots_working_directory(self):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], ROOTONLY=self.rootonly,
                   GIT_CONFIG_NOSYSTEM='1')
        r = subprocess.run(['bash', self.script], cwd=self.rootonly, env=env, capture_output=True, text=True,
                           timeout=60)
        self.assertIn('FAILS=0', r.stdout, r.stdout + r.stderr)
        self.assertNotIn('WARN', r.stdout)
        self.assertIn('version = HTTP/1.1', read(os.path.join(self.home, '.gitconfig')))


# ---- 12-Boot-5: an overall deadline per portal connection -----------------------------------------------------------
class PortalConnectionDeadline(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('arco_portal_deadline_test', PORTAL)
        self.p = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.p)
        self.p.MAX_CLIENTS = 2
        self.p.CONN_DEADLINE = 0.5
        self.p.H.timeout = 20                               # far longer than the test: only the deadline can cut
        self.srv = self.p.PortalServer(('127.0.0.1', 0), self.p.H)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]
        self.socks = []
        self.addCleanup(lambda: [s.close() for s in self.socks])

    def conn(self):
        s = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        self.socks.append(s)
        return s

    @unittest.skipUnless(os.name == 'posix', 'shutdown() wakes a blocked read on Linux (the printer), not on Windows')
    def test_slow_clients_hold_no_slot_for_ever(self):
        slow = [self.conn() for _ in range(2)]
        for s in slow:
            s.sendall(b'GET / HTTP/1.1\r\nHost: x\r\n')       # a request that never ends
        time.sleep(0.3)
        for s in slow:
            s.sendall(b'X-Drip: 1\r\n')                       # still sending, well within the read timeout
        time.sleep(1.5)
        c = self.conn()
        c.sendall(b'GET /networks HTTP/1.0\r\n\r\n')
        data = b''
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
        self.assertTrue(data.startswith(b'HTTP/1.0 200') or data.startswith(b'HTTP/1.1 200'), data[:80])
        for s in slow:                                        # and the slow ones were closed
            s.settimeout(5)
            try:
                rest = s.recv(65536)
            except OSError:
                rest = b''
            self.assertEqual(rest, b'')

    def test_a_form_cut_short_is_not_written(self):
        written = []
        self.p.write_wpa = lambda *a: written.append(a)
        form = b'ssid=Home&psk=password123&cc=DE'
        c = self.conn()
        c.sendall(b'POST /connect HTTP/1.0\r\nContent-Type: application/x-www-form-urlencoded\r\n'
                  b'Content-Length: %d\r\n\r\n' % (len(form) + 6) + form)
        c.shutdown(socket.SHUT_WR)                            # the rest of the password never comes
        c.settimeout(5)
        try:
            while c.recv(65536):
                pass
        except OSError:
            pass
        time.sleep(0.2)
        self.assertEqual(written, [])

    def test_a_normal_page_is_not_cut(self):
        c = self.conn()
        c.sendall(b'GET / HTTP/1.0\r\n\r\n')
        data = b''
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
        self.assertIn(b'WiFi Setup', data)


if __name__ == '__main__':
    unittest.main()
