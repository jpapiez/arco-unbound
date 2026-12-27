"""The eMMC flasher asks the display whether it listens, and at which rate (selfflash/initramfs/arco-emmc-flash).

A display that stayed dark during an install left nothing in the log to say why. tft_probe sends `sendme` and
waits for the panel's 0x66 answer, at 115200 first and then at the other rates a panel can be set to, tells a
panel found elsewhere to switch to 115200, and writes one line about it to the log.

The probe is cut out of the flasher and run under sh against a stand-in panel on a pseudo terminal; the stand-in
reads the rate the port is set to and answers only where the case says so.   POSIX only (WSL: python3 -m
unittest tests.test_flash_panel_probe)."""
import os
import select
import shutil
import subprocess
import tempfile
import time
import unittest

try:
    import pty
    import termios
except ImportError:                                             # Windows
    pty = termios = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLASHER = os.path.join(ROOT, 'selfflash', 'initramfs', 'arco-emmc-flash')
POSIX = os.name == 'posix' and pty is not None and all(shutil.which(t) for t in ('sh', 'stty', 'dd', 'tr'))


def flasher():
    with open(FLASHER, encoding='utf-8') as fh:
        return fh.read()


def probe_block():
    src = flasher()
    return src[src.index('TFT_BAUDS='):src.index('tft_chrome(){')]


@unittest.skipUnless(POSIX, 'needs a POSIX sh, stty and a pty')
class PanelProbe(unittest.TestCase):

    def run_probe(self, answers):
        """answers(rate, switched) -> True when the stand-in panel replies to sendme."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        script = os.path.join(d, 'probe.sh')
        with open(script, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('say(){ echo "SAY: $*"; }\n'
                     "tft(){ printf '%s\\377\\377\\377' \"$1\" > \"$TFT\" 2>/dev/null || true; }\n"
                     'TFT="$1"\n' + probe_block() + 'tft_probe\necho "RATE=$TFT_RATE"\n')
        rates = {getattr(termios, 'B%d' % r): r for r in (9600, 19200, 38400, 57600, 115200, 230400, 460800,
                                                          921600) if hasattr(termios, 'B%d' % r)}
        m, s = pty.openpty()
        self.addCleanup(os.close, m)
        # The slave stays open here: with no slave open between two of the probe's opens, reading the master
        # fails with EIO and the stand-in would stop listening.
        self.addCleanup(os.close, s)
        p = subprocess.Popen(['sh', script, os.ttyname(s)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        buf, asked, switched = b'', 0, False
        t0 = time.time()
        while p.poll() is None and time.time() - t0 < 60:
            r, _, _ = select.select([m], [], [], 0.05)
            if not r:
                continue
            try:
                buf += os.read(m, 4096)
            except OSError:
                break
            if b'baud=115200\xff\xff\xff' in buf:
                switched = True
            while b'sendme\xff\xff\xff' in buf:
                buf = buf.replace(b'sendme\xff\xff\xff', b'', 1)
                asked += 1
                if answers(rates.get(termios.tcgetattr(m)[5]), switched, asked):
                    os.write(m, b'f\x00\xff\xff\xff')
        out = p.communicate(timeout=30)[0].decode()
        return out, asked, switched

    def test_a_panel_at_115200_is_found_at_once(self):
        out, asked, switched = self.run_probe(lambda rate, sw, n: rate == 115200)
        self.assertIn('SAY: display: answers at 115200', out)
        self.assertIn('RATE=115200', out)
        self.assertEqual(asked, 1)
        self.assertFalse(switched)

    def test_a_first_sendme_lost_while_waking_is_asked_again(self):
        out, asked, _ = self.run_probe(lambda rate, sw, n: rate == 115200 and n >= 2)
        self.assertIn('answers at 115200', out)
        self.assertEqual(asked, 2)

    def test_a_panel_elsewhere_is_switched_to_115200(self):
        out, _, switched = self.run_probe(lambda rate, sw, n: rate == 9600 or (sw and rate == 115200))
        self.assertTrue(switched)
        self.assertIn('answered at 9600, switched to 115200 for this run', out)
        self.assertIn('RATE=115200', out)

    def test_a_panel_that_does_not_follow_is_drawn_at_its_own_rate(self):
        out, _, switched = self.run_probe(lambda rate, sw, n: rate == 9600)
        self.assertTrue(switched)
        self.assertIn('answers at 9600 only - drawing at that rate', out)
        self.assertIn('RATE=9600', out)

    def test_a_silent_panel_is_logged_and_the_flash_goes_on(self):
        t0 = time.time()
        out, asked, _ = self.run_probe(lambda rate, sw, n: False)
        self.assertIn('no answer to sendme at any rate', out)
        self.assertIn('RATE=115200', out)
        self.assertEqual(asked, 16)                               # 8 rates, two tries each
        self.assertLess(time.time() - t0, 30)                     # half a second of silence per read, no hang


class PanelProbeText(unittest.TestCase):
    """Runs everywhere: the parts that only show in the source."""

    def test_the_port_is_opened_in_a_subshell_not_with_exec(self):
        # In a dash-like sh a failed `exec 3<>` ends the script -- the flash with it.
        code = [ln for ln in flasher().splitlines() if not ln.lstrip().startswith('#')]
        self.assertFalse([ln for ln in code if 'exec 3<>' in ln.split('#')[0]])
        self.assertIn(') 3<>"$TFT" 2>/dev/null', probe_block())

    def test_the_read_cannot_block(self):
        self.assertIn('min 0 time 5', probe_block())

    def test_the_result_reaches_the_sticks_log_on_the_flash_path(self):
        src = flasher()
        logf = src.rindex('LOGF="/arco_usb/arco-selfflash.log"')   # the flash path's; the backup's is set early
        self.assertIn('say "$PANELMSG"', src[logf:logf + 400])

    def test_the_frame_asks_before_it_draws(self):
        src = flasher()
        chrome = src[src.index('tft_chrome(){'):]
        self.assertLess(chrome.index('tft_probe'), chrome.index('sleep=0'))
        self.assertIn('"$TFT_RATE"', chrome[:chrome.index('sleep=0')])

    def test_the_reboot_line_is_logged_before_the_stick_goes(self):
        src = flasher()
        umount = src.rindex('sync; umount /arco_usb 2>/dev/null; LOGF=""')
        self.assertLess(src.rindex('rebooting'), umount)


if __name__ == '__main__':
    unittest.main()
