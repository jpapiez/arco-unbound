"""The rest of the third audit for the installer and the first-start portal (2026-12-14):

  I11  scripts/wifi-portal/wifi-portal.sh   the access point's settings, the pre-scan list and hostapd's output are
                                            no longer written under fixed names in /tmp: one directory made fresh for
                                            the run (mktemp -d under /run, mode 0700), named to portal.py in
                                            ARCO_PORTAL_RUN_DIR, removed on every way out; without it the script
                                            stops before it touches anything, never falls back to /tmp
       scripts/wifi-portal/portal.py        reads the pre-scan list from ARCO_PORTAL_RUN_DIR, else /run/arco-portal
  I13  selfflash/install-unbound.sh         --arm, --backup and --disarm hold a flock on STATE_DIR/install.lock; a
                                            second writing run says so and changes nothing; read-only modes take no
                                            lock; without flock the run goes on; the lock ends with the process;
                                            the automatic disarm (its unit sets ARCO_SELFFLASH_AUTODISARM=1) waits
                                            a bounded time and leaves an arming made while it waited in place
  I1   install-unbound.sh arm()             the summary before the `yes` says to keep the printer powered and the
                                            stick in until it has restarted, how long, and what an interruption costs
  I7   docs/MCU-FLASH.md                    a failed F407 download may be partly written: do not switch off, flash
                                            again while the board waits in DFU

The shell tests need bash, python3 and flock on a POSIX system
(WSL: python3 -m unittest test_installer_audit3_rest, from tests/)."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

try:
    import fcntl
except ImportError:                                   # Windows: the lock tests skip
    fcntl = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_selfflash_arm_readback import ARMED, Rig, jobs_in, read, write    # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTAL_SH = os.path.join(ROOT, 'scripts', 'wifi-portal', 'wifi-portal.sh')
PORTAL_PY = os.path.join(ROOT, 'scripts', 'wifi-portal', 'portal.py')
INSTALLER = os.path.join(ROOT, 'selfflash', 'install-unbound.sh')
MCU_FLASH = os.path.join(ROOT, 'docs', 'MCU-FLASH.md')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
FLOCK = POSIX and fcntl is not None and bool(shutil.which('flock'))


def text(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def flat(s):
    """the output with its line breaks and indentation folded into single spaces"""
    return re.sub(r'\s+', ' ', s)


def code_lines(src):
    """the lines of a shell script that are not comments"""
    return [ln for ln in src.splitlines() if not ln.lstrip().startswith('#')]


# ---- I11: the portal's files ----------------------------------------------------------------------------------
class PortalFilesNotInTmp(unittest.TestCase):
    def test_no_code_line_names_tmp(self):
        for ln in code_lines(text(PORTAL_SH)):
            self.assertNotIn('/tmp', ln)
        for ln in code_lines(text(PORTAL_PY)):
            self.assertNotIn('/tmp', ln)

    def test_a_fresh_root_only_directory_removed_by_the_one_trap(self):
        src = text(PORTAL_SH)
        self.assertIn('mktemp -d "$RUN_PARENT/arco-portal.XXXXXX"', src)
        self.assertIn('RUN_PARENT="${ARCO_PORTAL_RUN_PARENT:-/run}"', src)
        self.assertIn('chmod 700 "$RUN_DIR"', src)
        self.assertIn('export ARCO_PORTAL_RUN_DIR="$RUN_DIR"', src)
        traps = [ln for ln in code_lines(src) if re.match(r'\s*trap\b', ln)]
        self.assertEqual(traps, ['trap cleanup EXIT'])
        # set before anything is touched: the first systemctl, the radio, the pre-scan
        self.assertLess(src.index('trap cleanup EXIT'), src.index('systemctl stop hostapd dnsmasq'))


def load_portal(run_dir):
    old = os.environ.pop('ARCO_PORTAL_RUN_DIR', None)
    try:
        if run_dir is not None:
            os.environ['ARCO_PORTAL_RUN_DIR'] = run_dir
        spec = importlib.util.spec_from_file_location('arco_portal_rest3', PORTAL_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        os.environ.pop('ARCO_PORTAL_RUN_DIR', None)
        if old is not None:
            os.environ['ARCO_PORTAL_RUN_DIR'] = old


class PortalPyRunDir(unittest.TestCase):
    def test_reads_the_list_from_the_run_directory(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        write(os.path.join(d, 'arco-wifi-networks.json'), '["HomeNet", "Other"]\n')
        p = load_portal(d)
        self.assertEqual(p.NETWORKS_FILE, os.path.join(d, 'arco-wifi-networks.json'))
        self.assertEqual(p.read_networks(), ['HomeNet', 'Other'])

    def test_default_is_root_only_and_not_tmp(self):
        p = load_portal(None)
        self.assertEqual(p.NETWORKS_FILE.replace('\\', '/'), '/run/arco-portal/arco-wifi-networks.json')

    def test_an_empty_value_is_the_default(self):
        p = load_portal('')
        self.assertEqual(p.NETWORKS_FILE.replace('\\', '/'), '/run/arco-portal/arco-wifi-networks.json')


@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class PortalRunDirection(unittest.TestCase):
    """the real wifi-portal.sh against stand-ins, as in tests/test_portal_readiness.py"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = os.path.join(self.d, 'bin')
        self.calls = os.path.join(self.d, 'calls.log')
        self.privacy = os.path.join(self.d, 'privacy')
        self.parent = os.path.join(self.d, 'run')
        os.makedirs(self.parent)
        open(self.calls, 'w').close()
        real_sleep = shutil.which('sleep')
        for name in ('rfkill', 'journalctl', 'dmesg', 'hostapd', 'systemctl'):
            self.fake(name, 'echo "%s $*" >> "$CALLS"; exit 0' % name)
        self.fake('iw', 'echo "iw $*" >> "$CALLS"; case "$*" in *scan*) printf "\\tSSID: HomeNet\\n";; esac; exit 0')
        self.fake('wpa_cli', 'exit 1')
        self.fake('hostapd_cli', 'echo state=ENABLED')
        self.fake('sleep', 'exec %s 0.05' % real_sleep)
        addr = os.path.join(self.d, 'wlan0-addr')
        self.fake('ip', 'echo "ip $*" >> "$CALLS"\ncase "$*" in\n'
                        '  *"addr add "*) echo "$3" > %s ;;\n'
                        '  *"addr flush"*|*"addr del"*) rm -f %s ;;\n'
                        '  *"addr show"*) [ -s %s ] && echo "    inet $(cat %s) scope global wlan0" ;;\n'
                        'esac\nexit 0' % (addr, addr, addr, addr))
        up = os.path.join(self.d, 'dnsmasq-up')
        self.fake('pgrep', 'case "$*" in *dnsmasq*) [ -e %s ];; *) exit 0;; esac' % up)
        self.fake('pkill', 'echo "pkill $*" >> "$CALLS"; case "$*" in *dnsmasq*) rm -f %s;; esac; exit 0' % up)
        self.fake('dnsmasq', 'echo "dnsmasq $*" >> "$CALLS"; : > %s; exit 0' % up)

    def fake(self, name, body):
        write(os.path.join(self.bin, name), '#!/bin/bash\n' + body + '\n', 0o755)

    def portal(self, body):
        """portal.py records what it finds, then does `body`"""
        self.fake('python3', 'case "$2" in */portal.py)\n'
                             '  { echo "portal started dir=$ARCO_PORTAL_RUN_DIR mode=$(stat -c %%a "$ARCO_PORTAL_RUN_DIR")"\n'
                             '    echo "networks=$(cat "$ARCO_PORTAL_RUN_DIR/arco-wifi-networks.json")"\n'
                             '    ls "$ARCO_PORTAL_RUN_DIR" | sed "s/^/has /"; } >> "$CALLS"\n'
                             '%s\n;; esac\nexec %s "$@"' % (body, shutil.which('python3')))

    def run_portal(self, parent=None):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''), CALLS=self.calls,
                   ARCO_PRIVACY_STATE=self.privacy, ARCO_PORTAL_URL='http://localhost:9/',
                   ARCO_PORTAL_RUN_PARENT=parent or self.parent)
        env.pop('ARCO_PORTAL_RUN_DIR', None)
        r = subprocess.run(['bash', PORTAL_SH], env=env, capture_output=True, text=True, encoding='utf-8',
                           timeout=120)
        return r.returncode, r.stdout + r.stderr, read(self.calls)

    def run_dir_of(self, calls):
        m = re.search(r'portal started dir=(\S+) mode=(\d+)', calls)
        self.assertTrue(m, calls)
        return m.group(1), m.group(2)

    def check_used_and_gone(self, calls):
        d, mode = self.run_dir_of(calls)
        self.assertEqual(os.path.dirname(d), self.parent)
        self.assertTrue(os.path.basename(d).startswith('arco-portal.'), d)
        self.assertEqual(mode, '700')
        self.assertIn('dnsmasq -C %s/arco-dnsmasq.conf' % d, calls)
        self.assertIn('hostapd -B %s/arco-hostapd.conf' % d, calls)
        # the list carries the name and its real bytes since 2026-12-14 (tests/test_wifi_audit5.py)
        self.assertIn('networks=[{"name": "HomeNet", "hex": "%s"}]' % b'HomeNet'.hex(), calls)
        for name in ('arco-hostapd.conf', 'arco-dnsmasq.conf', 'arco-wifi-networks.json', 'arco-hostapd.log'):
            self.assertIn('has ' + name, calls)
        self.assertNotIn('/tmp/arco-', calls)
        self.assertFalse(os.path.exists(d), 'the run directory is left behind')
        self.assertEqual(os.listdir(self.parent), [])

    def test_a_portal_that_gives_up_removes_its_directory(self):
        self.portal('exit 1')
        rc, out, calls = self.run_portal()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(calls.count('portal started'), 3, out)
        self.check_used_and_gone(calls)

    def test_an_ordinary_end_removes_it_as_well(self):
        # the owner switches the privacy mode on while the portal waits: the script ends with 0
        self.portal(': > %s; exit 0' % self.privacy)
        rc, out, calls = self.run_portal()
        self.assertEqual(rc, 0, out)
        self.assertIn('the setup portal stays down', out)
        self.check_used_and_gone(calls)

    def test_without_the_directory_it_stops_before_touching_anything(self):
        self.portal('exit 1')
        rc, out, calls = self.run_portal(parent=os.path.join(self.d, 'no-such-dir'))
        self.assertEqual(rc, 1, out)
        self.assertIn('cannot create a private directory', out)
        self.assertIn('the setup access point stays off', out)
        self.assertIn("display's own Wi-Fi page", out)
        self.assertEqual(calls, '')                    # no systemctl, no radio, no hostapd, no portal


# ---- I13: one writing run at a time ---------------------------------------------------------------------------
class LockInTheScript(unittest.TestCase):
    def test_writing_modes_take_the_lock_read_only_ones_do_not(self):
        src = text(INSTALLER)
        dispatch = src[src.index('case "$MODE" in\n  inspect)'):]
        dispatch = dispatch[:dispatch.index('\nesac')]
        for mode, fn in (('arm', 'arm'), ('backup', 'backup_emmc'), ('disarm', 'disarm')):
            self.assertRegex(dispatch, r'(?m)^  %s\)\s+take_lock; %s ;;$' % (mode, fn))
        for mode in ('inspect', 'check'):
            line = re.search(r'(?m)^  %s\).*$' % mode, dispatch).group(0)
            self.assertNotIn('take_lock', line)
        self.assertIn('INSTALL_LOCK="$STATE_DIR/install.lock"', src)
        self.assertNotRegex(src, r'(?i)pid ?file')

    def test_the_unit_marks_the_automatic_disarm(self):
        src = text(INSTALLER)
        unit = src[src.index('[Unit]\nDescription=Arco Unbound - take back'):]
        unit = unit[:unit.index('\nEOF')]
        self.assertIn('Environment=ARCO_SELFFLASH_AUTODISARM=1\n', unit)
        self.assertIn('TimeoutStartSec=infinity\n', unit)


@unittest.skipUnless(FLOCK, 'needs bash, python3 and flock on a POSIX system')
class OneRunAtATime(Rig):
    MSG = 'another run of the installer is at work'

    def setUp(self):
        super().setUp()
        self.uinitrd(ARMED)
        self.armed_state()
        self.lockfile = os.path.join(self.sd, 'install.lock')

    def hold(self):
        """the lock as another run holds it (flock(2), as flock(1) takes it)"""
        os.makedirs(self.sd, exist_ok=True)
        fd = os.open(self.lockfile, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(os.close, fd)
        return fd

    def free(self):
        fd = os.open(self.lockfile, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def go(self, *args, script=None, stdin='', **env):
        return self.run_sh([script or self.installer()] + list(args), stdin, **env)

    def still_armed(self, out):
        self.assertTrue(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)
        self.assertTrue(os.path.exists(os.path.join(self.it, 'hooks', 'arco-emmc-flash')), out)
        self.assertTrue(os.path.exists(self.unit()), out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), ARMED)
        self.assertNotIn('update-initramfs', read(self.calls))

    def test_a_second_writing_run_says_so_and_changes_nothing(self):
        self.hold()
        for args in (['--disarm'], ['--arm', '--no-reboot'], ['--backup', '--no-reboot']):
            rc, out = self.go(*args)
            self.assertEqual(rc, 1, out)
            self.assertIn(self.MSG, out)
            self.assertIn('Nothing was changed. Try again when it has finished.', out)
            self.still_armed(out)

    def test_read_only_modes_take_no_lock(self):
        self.hold()
        rc, out = self.go('--help')
        self.assertEqual(rc, 0, out)
        rc, out = self.go('--check', '--image', os.path.join(self.stick, 'none.img.gz'))
        self.assertNotIn(self.MSG, out)
        rc, out = self.go()                                       # no terminal: the inspection
        self.assertNotIn(self.MSG, out)
        self.still_armed(out)

    def test_the_lock_is_held_while_it_works_and_gone_after(self):
        real = os.path.join(self.bin, 'update-initramfs.real')
        os.rename(os.path.join(self.bin, 'update-initramfs'), real)
        write(os.path.join(self.bin, 'update-initramfs'),
              '#!/bin/bash\nflock -n "%s" true && echo "lock FREE during the rebuild" >> "$CALLS" '
              '|| echo "lock HELD during the rebuild" >> "$CALLS"\nexec "%s" "$@"\n' % (self.lockfile, real), 0o755)
        rc, out = self.go('--disarm')
        self.assertEqual(rc, 0, out)
        self.assertIn('disarmed', out)
        self.assertIn('lock HELD during the rebuild', read(self.calls))
        self.assertTrue(self.free())

    def test_a_run_that_dies_lets_go_as_well(self):
        rc, out = self.go('--arm', '--no-reboot')                 # no image anywhere: it stops with an error
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn(self.MSG, out)
        self.assertTrue(self.free())

    def test_without_flock_it_goes_on(self):
        path = self.installer().replace('install-unbound.sh', 'install-unbound-noflock.sh')
        src = read(self.installer()).replace('command -v flock ', 'command -v flock-not-here ')
        write(path, src, 0o755)
        rc, out = self.go('--disarm', script=path)
        self.assertEqual(rc, 0, out)
        self.assertIn('flock is missing here', out)
        self.assertIn('going on', out)
        self.assertIn('disarmed', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)

    # -- the automatic disarm at boot --------------------------------------------------------------------------
    def release_later(self, fd, seconds, then=None):
        def go():
            time.sleep(seconds)
            if then:
                then()
            fcntl.flock(fd, fcntl.LOCK_UN)
        t = threading.Thread(target=go)
        t.start()
        self.addCleanup(t.join)

    def test_the_automatic_disarm_waits_then_disarms(self):
        self.release_later(self.hold(), 1.5)
        rc, out = self.go('--disarm', ARCO_SELFFLASH_AUTODISARM='1', ARCO_SELFFLASH_LOCK_WAIT='30')
        self.assertEqual(rc, 0, out)
        self.assertIn('waiting up to', out)
        self.assertIn('disarmed', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_an_arming_made_while_it_waited_stays(self):
        conf = os.path.join(self.sd, 'flash.conf')

        def rearm():
            time.sleep(0.05)
            write(conf, 'ARCO_FLASH_ARMED=1\nARCO_IMG_NAME=Arco-Unbound-newer.img.gz\n')
        self.release_later(self.hold(), 1.5, rearm)
        rc, out = self.go('--disarm', ARCO_SELFFLASH_AUTODISARM='1', ARCO_SELFFLASH_LOCK_WAIT='30')
        self.assertEqual(rc, 0, out)
        self.assertIn('left in place', out)
        self.assertIn('Arco-Unbound-newer', read(conf))
        self.assertTrue(os.path.exists(self.unit()), out)
        self.assertNotIn('update-initramfs', read(self.calls))

    def test_the_automatic_disarm_gives_up_after_its_wait(self):
        self.hold()
        rc, out = self.go('--disarm', ARCO_SELFFLASH_AUTODISARM='1', ARCO_SELFFLASH_LOCK_WAIT='1')
        self.assertEqual(rc, 1, out)
        self.assertIn('still at work', out)
        self.assertIn('tries again at the next start', out)
        self.still_armed(out)

    def test_a_run_right_after_a_backup_waits_for_the_tidying_up(self):
        fd = self.hold()
        os.write(fd, b'autodisarm\n')
        self.release_later(fd, 1.5)
        rc, out = self.go('--disarm', ARCO_SELFFLASH_TIDY_WAIT='30')
        self.assertEqual(rc, 0, out)
        self.assertIn('still tidying up', out)
        self.assertIn('going on', out)
        self.assertNotIn('another run of the installer', out)
        self.assertEqual(read(self.lockfile), 'disarm\n')

    def test_the_wait_for_the_tidying_up_has_an_end(self):
        fd = self.hold()
        os.write(fd, b'autodisarm\n')
        rc, out = self.go('--disarm', ARCO_SELFFLASH_TIDY_WAIT='1')
        self.assertNotEqual(rc, 0)
        self.assertIn('another run of the installer is at work', out)
        self.still_armed(out)

    def test_the_automatic_disarm_says_who_it_is(self):
        rc, out = self.go('--disarm', ARCO_SELFFLASH_AUTODISARM='1')
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(self.lockfile), 'autodisarm\n')

    def test_a_disarm_by_hand_does_not_wait(self):
        self.hold()
        t = time.time()
        rc, out = self.go('--disarm', ARCO_SELFFLASH_LOCK_WAIT='30')
        self.assertLess(time.time() - t, 20)
        self.assertEqual(rc, 1, out)
        self.assertIn(self.MSG, out)
        self.still_armed(out)


@unittest.skipUnless(POSIX and shutil.which('bash'), 'needs bash on a POSIX system')
class BackupStateAboveTheMenu(unittest.TestCase):
    """2026-12-26: after the restart nobody could tell whether the backup had gone through"""
    NAME = 'arco-emmc-backup-stock.img.gz'

    def state(self, *files):
        src = read(os.path.join(ROOT, 'selfflash', 'install-unbound.sh'))
        cut = lambda name: src[src.index('\n%s(' % name) + 1:src.index('\n}\n', src.index('\n%s(' % name)) + 3]
        with tempfile.TemporaryDirectory() as d:
            for name, size in files:
                with open(os.path.join(d, name), 'wb') as f:
                    f.truncate(size)
            script = ('set -u\nnote(){ echo "  · $*"; }\nwarn(){ echo "  ! $*"; }\ndetect_emmc(){ echo /dev/mmcblk0; }\n'
                      'find_usb_dir(){ echo "%s"; }\n' % d) + cut('img_size_of') + cut('backup_state') + 'backup_state; echo "rc $?"\n'
            r = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
        self.assertEqual(r.stderr, '')
        self.assertTrue(r.stdout.endswith('rc 0\n'))
        return r.stdout[:-5]

    def test_nothing_on_the_stick_says_nothing(self):
        self.assertEqual(self.state(), '')

    def test_a_checked_backup_is_complete(self):
        out = self.state((self.NAME, 2100000000), (self.NAME + '.sha256', 90))
        self.assertIn('%s  (2.1 GB)  complete' % self.NAME, out)

    def test_parts_count_together(self):
        out = self.state((self.NAME + '.001', 3000000000), (self.NAME + '.002', 500000000), (self.NAME + '.sha256', 90))
        self.assertIn('(3.5 GB)  complete', out)

    def test_an_unfinished_one_is_named_once(self):
        out = self.state((self.NAME + '.new.001', 30), (self.NAME + '.new.002', 30))
        self.assertEqual(out.count('NOT complete'), 1)
        self.assertNotIn('  complete', out)

    def test_an_image_without_its_checksum_is_not_called_complete(self):
        self.assertEqual(self.state((self.NAME, 2100000000)), '')

    def test_said_above_the_menu_and_before_the_restart(self):
        src = read(os.path.join(ROOT, 'selfflash', 'install-unbound.sh'))
        self.assertIn('choose_mode() {\n  local a\n  backup_state\n', src)
        self.assertLess(src.index('Your SSH connection ends with the restart.'), src.index('Reboot now to start the backup?'))


# ---- I1: keep it powered --------------------------------------------------------------------------------------
@unittest.skipUnless(POSIX, 'needs bash and python3 on a POSIX system')
class SummarySaysKeepItPowered(Rig):
    def summary(self, out):
        """everything shown before the answer (read -p shows its prompt on a terminal only)"""
        self.assertIn('not confirmed', out)
        return flat(out[:out.index('not confirmed')])

    def test_install_with_a_known_size(self):
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='no\n', ARCO_SELFFLASH_TEST='1')
        s = self.summary(out)
        self.assertIn("After 'yes' the printer restarts AT ONCE and writes the image in one pass.", s)
        self.assertIn('Keep it powered and the stick in until it has restarted by itself '
                      '(about 5 min, see Time above).', s)
        self.assertIn('If the power fails or the stick comes out while it writes, the printer starts no more '
                      'until the eMMC is taken out and written on a PC.', s)
        self.assertIn('The first start brings up the Wi-Fi', s)
        self.assertEqual(s.count('taken out'), 1)                  # said once, not twice
        self.assertNotIn('re-flashed on a PC', s)
        for ln in out.splitlines():
            if any(k in ln for k in ('in one pass', 'Keep it', 'restarted by', 'comes out', 'taken out')):
                self.assertLessEqual(len(ln), 76, ln)

    def test_without_reboot(self):
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='no\n', args=['--no-reboot'], ARCO_SELFFLASH_TEST='1')
        s = self.summary(out)
        self.assertIn('At the next restart the printer writes the image in one pass. Keep it powered', s)
        self.assertNotIn('AT ONCE', s)
        self.assertIn('taken out and written on a PC', s)

    def test_figures_when_the_size_is_not_known(self):
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        unknown = 'plan(){ IMG="$FAKE_IMG"; EMMC=/dev/fakeemmc; IMG_RAW=""; }; arm'
        rc, out = self.call(unknown, stdin='no\n', ARCO_SELFFLASH_TEST='1')
        self.assertIn('(a few minutes for the checksum, then about 5 to 10 for the write and its check).',
                      self.summary(out))
        self.image(sidecar=True, name='arco-emmc-backup-unbound.img.gz')
        rc, out = self.call(unknown, stdin='no\n', ARCO_SELFFLASH_TEST='1')
        s = self.summary(out)
        self.assertIn('(for a full eMMC most of an hour).', s)
        self.assertIn('It then starts the system in the image', s)

    def test_a_no_still_changes_nothing(self):
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='no\n', ARCO_SELFFLASH_TEST='1')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('not confirmed', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)


# ---- I7: the rescue list for the main board ---------------------------------------------------------------------
class McuFlashRescueItem(unittest.TestCase):
    def item(self):
        doc = text(MCU_FLASH)
        a = doc.index("4. `[F407] FLASH FAILED")
        return flat(doc[a:doc.index('\n5. ', a)])

    def test_partly_written_do_not_switch_off_flash_again_in_dfu(self):
        s = self.item()
        self.assertIn('may be **partly written**', s)
        self.assertIn('Do **not** switch the printer off', s)
        self.assertIn('no boot button', s)
        self.assertIn('`lsusb | grep 0483:df11` still shows the board', s)
        self.assertIn('`unbound` → `1` → `1`', s)
        self.assertIn('flash_mcus.sh f407', s)
        self.assertNotIn('nothing was written', s)

    def test_the_script_names_the_same_ways(self):
        src = text(os.path.join(ROOT, 'scripts', 'flash_mcus.sh'))
        self.assertIn('flash_mcus.sh f407      (or: unbound -> 1 -> 1)', src)
        self.assertIn('The firmware may be PARTLY written.', src)


if __name__ == '__main__':
    unittest.main()
