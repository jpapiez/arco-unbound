"""Display service decisions of 2026-11-26: the loading screen leaves without Moonraker after a time limit, the
status line of a colour change fits its field, the model preview takes the thumbnail that fits (and none that is too
big, decoded off the event loop), and one rule for the MCU firmware version.
py -m pytest tests/test_display_decisions.py"""
import asyncio
import base64
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import own_hmi, ownboot, ownmcu, ownprint, textfit, thumb       # noqa: E402
from test_ownpanel import drain, make_screen, run, settle                       # noqa: E402
from test_mcuflash import Base as McuBase, WANT                                 # noqa: E402


class Ticks(Exception):
    pass


def ticking(limit, then=None):
    """a sleep for the boot bar loop: returns at once, `then()` (or an exception) after `limit` calls -- a loop that
    never ends fails instead of hanging"""
    n = [0]

    async def sleep(_):
        n[0] += 1
        if n[0] >= limit:
            if then is None:
                raise Ticks('the loop did not end')
            then()
    return sleep


def png_header(w, h):
    """a PNG whose header says w x h, with no real picture data behind it"""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', b'not zlib') + chunk(b'IEND', b''))


def small_png():
    """10x10: navy, a white square in the middle"""
    rows = b''.join(b'\x00' + b''.join(bytes((255, 255, 255, 255) if 3 <= x < 7 and 3 <= y < 7 else (10, 20, 60, 255))
                                       for x in range(10)) for y in range(10))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 10, 10, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


# -- 1. the loading screen without Moonraker ------------------------------------------------------------------------
class BootWithoutMoonraker(unittest.TestCase):
    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.s.fresh_boot = lambda: False
        self.s.init_panel()
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.panel.goto('boot')
        drain(self.panel)
        now = time.monotonic()
        self.s.boot_bar = {'val': 20.0, 'target': 10.0, 'done': False, 'since': now, 'host_start': now,
                           'started': True}

    def stop_bar(self):
        self.s.boot_bar['done'] = True

    def test_leaves_the_loading_screen_after_the_limit(self):
        self.s.service_start -= ownboot.BOOT_WAIT_MAX + 5
        self.s.sleep = ticking(50)
        run(self.s.boot_bar_loop())
        cmds = drain(self.panel)
        self.assertTrue(self.s.boot_bar['done'])
        self.assertIn('j0.val=%d' % ownboot.BOOT_BAR['handover'], cmds)
        self.assertIn('tm0.en=1', cmds)                     # the panel's own way off the page (home or its setup)
        self.assertFalse(getattr(self.s, 'boot_beep', False))   # no chime for a printer that is not usable yet

    def test_waits_before_the_limit(self):
        self.s.sleep = ticking(5, self.stop_bar)
        run(self.s.boot_bar_loop())
        self.assertNotIn('tm0.en=1', drain(self.panel))

    def test_waits_while_moonraker_is_connected(self):
        self.s.service_start -= ownboot.BOOT_WAIT_MAX + 5
        self.s.mr.connected = asyncio.Event()
        self.s.mr.connected.set()                           # Moonraker there, Klipper still starting: as before
        self.s.sleep = ticking(5, self.stop_bar)
        run(self.s.boot_bar_loop())
        self.assertNotIn('tm0.en=1', drain(self.panel))

    def test_display_flash_notice_keeps_the_screen(self):
        self.s.service_start -= ownboot.BOOT_WAIT_MAX + 5
        self.s.fw_notice_on = True                          # "preparing the display update" (fresh install)
        self.s.sleep = ticking(5, self.stop_bar)
        run(self.s.boot_bar_loop())
        self.assertNotIn('tm0.en=1', drain(self.panel))
        self.s.fw_notice_on, self.s.fw_flashing = False, True     # the upload itself
        self.s.boot_bar['done'] = False
        self.s.sleep = ticking(5, self.stop_bar)
        run(self.s.boot_bar_loop())
        self.assertNotIn('tm0.en=1', drain(self.panel))

    def test_a_late_moonraker_chimes_once_and_learns_nothing(self):
        self.s.settings.set('boot_secs', 30.0)
        self.s.service_start -= ownboot.BOOT_WAIT_MAX + 5
        self.s.sleep = ticking(50)
        run(self.s.boot_bar_loop())
        self.panel.page_detected(own_hmi.PAGES['home'])     # tm0 left the page
        mr = self.s.mr
        orig = mr.call

        async def call(method, params=None, timeout=10):
            if method == 'printer.objects.list':
                mr.calls.append((method, params))
                return {'objects': ['gcode_macro _ARCO_STARTUP_BEEP']}
            return await orig(method, params, timeout)
        mr.call = call

        async def nothing(_):
            return None
        self.s.sleep = nothing
        run(self.s.on_connect())                            # Moonraker comes, Klipper is ready
        settle()
        beeps = [p for m, p in mr.calls if m == 'printer.gcode.script' and p['script'] == '_ARCO_STARTUP_BEEP']
        self.assertEqual(len(beeps), 1)
        self.assertEqual(self.s.settings.get('boot_secs'), 30.0)

    def test_first_setup_still_opens_after_the_limit(self):
        os.makedirs(os.path.dirname(self.s.FW_STATE), exist_ok=True)
        open(self.s.fw_path('first-setup'), 'w').close()
        self.s.fw_settled = True
        self.s.service_start -= ownboot.BOOT_WAIT_MAX + 5
        self.s.sleep = ticking(50)
        run(self.s.boot_bar_loop())
        drain(self.panel)
        self.panel.page_detected(own_hmi.PAGES['home'])
        self.assertIn('page setup', drain(self.panel))


# -- 2. the status line of the printing page ------------------------------------------------------------------------
class PrintStateWidth(unittest.TestCase):
    def test_every_state_text_fits_one_line(self):
        fit = textfit.Fitter(own_hmi.SIZES, own_hmi.FONTS)
        limit = own_hmi.SIZES['printing']['t_state'][0] - 2
        keys = [k for k in ownprint.MSG if k.startswith('pr_state_')]
        self.assertIn('pr_state_purge', keys)
        for key in keys:
            for i, text in enumerate(ownprint.MSG[key]):
                if '%d' in text:
                    text = text % 16                        # the longest slot number
                font, _ = fit.font_for('printing', 't_state', text)
                self.assertLessEqual(textfit.width(font, text), limit, (key, i, text))


# -- 3. the model preview -------------------------------------------------------------------------------------------
class PreviewChoice(unittest.TestCase):
    def test_smallest_that_covers_the_square(self):
        self.assertEqual(thumb.pick([(32, 32), (300, 300), (240, 224), (480, 480)], 220), 2)

    def test_else_the_largest_below_the_limit(self):
        self.assertEqual(thumb.pick([(32, 32), (96, 96)], 220), 1)
        self.assertEqual(thumb.pick([(96, 96), (2048, 2048)], 220), 0)     # too big to decode: not taken
        self.assertIsNone(thumb.pick([(2048, 2048)], 220))
        self.assertIsNone(thumb.pick([], 220))

    def test_limit_is_well_above_the_square(self):
        size = own_hmi.PICTURES['thumb_box'][2]
        self.assertGreaterEqual(thumb.MAX_PIXELS, 4 * size * size)
        self.assertLess(thumb.MAX_PIXELS, 2048 * 2048)

    def metadata_dir(self, sizes):
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, '.thumbs'))
        thumbs = []
        for w, h in sizes:
            name = '.thumbs/p-%dx%d.png' % (w, h)
            with open(os.path.join(tmp, name), 'wb') as f:
                f.write(('%dx%d' % (w, h)).encode())
            thumbs.append({'width': w, 'height': h, 'relative_path': name})
        return tmp, {'thumbnails': thumbs}

    def test_from_metadata(self):
        tmp, meta = self.metadata_dir([(32, 32), (300, 300), (2048, 2048)])
        self.assertEqual(thumb.from_metadata(tmp, 'p.gcode', meta, 220), b'300x300')
        tmp, meta = self.metadata_dir([(2048, 2048)])
        self.assertIsNone(thumb.from_metadata(tmp, 'p.gcode', meta, 220))

    def test_from_gcode(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, 'p.gcode')
        with open(path, 'w') as f:
            for w, h in ((48, 48), (300, 300), (2048, 2048)):
                body = base64.b64encode(('%dx%d' % (w, h)).encode()).decode()
                f.write('; thumbnail begin %dx%d %d\n; %s\n; thumbnail end\n' % (w, h, len(body), body))
            f.write('G28\n')
        self.assertEqual(thumb.from_gcode(path, 220), b'300x300')

    def test_decoder_refuses_a_huge_picture(self):
        with self.assertRaises(ValueError) as e:
            thumb.decode_png(png_header(2048, 2048))
        self.assertIn('too large', str(e.exception))

    def test_huge_preview_shows_the_placeholder(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        s, panel, _, _ = make_screen(tmp)
        s.gcodes = tmp
        with open(os.path.join(tmp, 'big.gcode'), 'w') as f:
            body = base64.b64encode(png_header(2048, 2048)).decode()
            f.write('; thumbnail begin 2048x2048 %d\n; %s\n; thumbnail end\n' % (len(body), body))
        self.assertEqual(s.thumb_commands('big.gcode', {}), [])        # as a file without a preview


class PreviewOffTheLoop(unittest.TestCase):
    def test_decoded_in_a_worker_thread(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        tmp = tempfile.mkdtemp()
        s, panel, _, _ = make_screen(tmp)
        s.gcodes = tmp
        b64 = base64.b64encode(small_png()).decode()
        with open(os.path.join(tmp, 'boat.gcode'), 'w') as f:
            f.write('; thumbnail begin 10x10 %d\n; %s\n; thumbnail end\n' % (len(b64), b64))
        seen = []
        orig = thumb.commands

        def spy(*a, **kw):
            seen.append(threading.current_thread() is threading.main_thread())
            return orig(*a, **kw)
        thumb.commands = spy
        try:
            s.state['print_stats'] = {'state': 'printing', 'filename': 'boat.gcode'}
            panel.page_detected(own_hmi.PAGES['printing'])
            drain(panel)
            s.handle('print:open')
            settle()
            settle()
        finally:
            thumb.commands = orig
        self.assertEqual(seen, [False])
        self.assertGreater(len([c for c in drain(panel) if c.startswith('fill ')]), 1)


# -- 4. the MCU firmware version ------------------------------------------------------------------------------------
class McuRule(unittest.TestCase):
    def test_the_rule(self):
        st = ownmcu.mcu_status
        self.assertEqual(st(WANT, WANT), 'ok')
        self.assertEqual(st(WANT.replace('-dirty', ''), WANT), 'ok')
        self.assertEqual(st('v0.13.0-600-gaaaaaaa', WANT), 'differs')
        self.assertEqual(st('v0.14.0', WANT), 'differs')            # newer works as well
        self.assertEqual(st('v0.12.0-1-gabc', WANT), 'old')
        self.assertEqual(st('something else', WANT), 'old')
        self.assertEqual(st('', WANT), 'unknown')


class McuPage(McuBase):
    def test_another_version_from_013_is_a_hint(self):
        self.versions = {'mcu': 'v0.13.0-600-gaaaaaaa', 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        run(self.s.mcu_open())
        rows = {r['id']: r['status'] for r in self.s.mcu_rows}
        self.assertEqual(rows['f407'], 'differs')
        self.assertEqual(self.panel.desired[('mcuflash', 't_st1', 'txt')], '"other version"')
        self.assertEqual(self.panel.desired[('mcuflash', 't_st1', 'pco')], str(self.s.colour('text')))
        self.assertIn('recommended', self.s.mcu_info)

    def test_below_013_has_to_be_flashed(self):
        self.versions = {'mcu': 'v0.12.0-1-gabc', 'mcu MKS_THR': WANT, 'mcu rpi': WANT}
        run(self.s.mcu_open())
        self.assertEqual(self.panel.desired[('mcuflash', 't_st1', 'txt')], '"too old"')
        self.assertEqual(self.panel.desired[('mcuflash', 't_st1', 'pco')], str(self.s.colour('accent_hi')))
        self.assertEqual(self.s.mcu_sel, {'f407'})
        self.assertNotIn('recommended', self.s.mcu_info)

    def test_kit_request_wording_follows_the_rule(self):
        req = os.path.join(self.tmp, 'FLASH-REQUEST')
        orig = ownmcu.REQUEST_FILE
        ownmcu.REQUEST_FILE = req
        try:
            with open(req, 'w') as f:
                f.write('r1\n')
            self.versions = {'mcu': 'v0.12.0-1-gabc', 'mcu MKS_THR': 'v0.13.0-600-gaaaaaaa', 'mcu rpi': WANT}
            self.panel.page_detected(own_hmi.PAGES['home'])
            drain(self.panel)
            self.s.mcu_request_check_soon()
            self.settle(0.3)
            self.assertEqual(self.panel.desired[('confirm', 't_title', 'txt')], '"MCU firmware too old"')
        finally:
            ownmcu.REQUEST_FILE = orig

    def test_texts_complete_and_fitting(self):
        for key in ('mcu_st_old', 'mcu_st_too_old', 'mcu_differs', 'mcu_old_t', 'mcu_old_b', 'mcu_rec_t', 'mcu_rec_b'):
            self.assertEqual(len(ownmcu.MSG[key]), 6, key)
            for text in ownmcu.MSG[key]:
                self.assertEqual(text.count('%s'), ownmcu.MSG[key][1].count('%s'), (key, text))
        for text in ownmcu.MSG['mcu_st_too_old']:
            self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, text), own_hmi.SIZES['mcuflash']['t_st1'][0] - 2)


if __name__ == '__main__':
    unittest.main()
