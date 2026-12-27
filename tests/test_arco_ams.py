"""arco_ams Klipper extra, stage "status": fake reactor + fake AMS port, no Klipper and no hardware needed."""
import errno
import json
import os
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import arco_ams                                  # noqa: E402
from arco_ams import frames, link, state         # noqa: E402

# (2026-12-14) arco_ams keeps a port release in /tmp/arco-ams-port.release so that it outlives a Klipper restart.
# A test that released the ports without patching that path wrote the real file, and the klippy:ready of every
# later rig read it back: a T1 in another module was refused as "released for an update", the suite failed by
# file order, and on a printer the run would hand the real AMS port away for up to 15 minutes. Every test of
# this suite (they all import this module) now gets a private path; tests that release keep their own on top.
import tempfile                                  # noqa: E402
arco_ams.RELEASE_FILE = os.path.join(tempfile.mkdtemp(prefix='arco-ams-test-'), 'arco-ams-port.release')

NEVER = 9.0e99


def status_frame(entry=0b1111, park=0b1111, active=0, dev_id=255, mode=0, bits1=0x11):
    return struct.pack('<BBbbbBBBII', frames.FRAME_MAGIC, dev_id, 1, active, -1, 0, mode, bits1, entry, park)


class Timer(object):
    def __init__(self, cb):
        self.cb, self.when = cb, NEVER


class FakeReactor(object):
    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.t = 100.
        self.timers, self.fds = [], {}
        self.pauses = 0

    def monotonic(self):
        return self.t

    def register_timer(self, cb, when=NEVER):
        t = Timer(cb)
        t.when = when
        self.timers.append(t)
        return t

    def update_timer(self, t, when):
        t.when = when

    def unregister_timer(self, t):
        self.timers.remove(t)

    def register_fd(self, fd, cb):
        self.fds[fd] = cb
        return fd

    def unregister_fd(self, handle):
        del self.fds[handle]

    def run_due(self):
        for _ in range(100):
            due = [t for t in self.timers if t.when <= self.t]
            ready = [cb for fd, cb in list(self.fds.items()) if FakePort.by_fd.get(fd) and FakePort.by_fd[fd].rx]
            if not due and not ready:
                return
            for t in due:
                t.when = t.cb(self.t)
            for cb in ready:
                cb(self.t)

    def pause(self, waketime):
        self.pauses += 1
        self.run_due()
        self.t = max(self.t, waketime)
        self.run_due()
        return self.t


class FakePort(object):
    """one AMS on a port: answers SD with a status frame (if `frame` is set), pushes `hello` on open"""
    by_fd = {}
    next_fd = 10

    def __init__(self, path, baud, frame=None, hello=b'', accept=None):
        self.path, self.baud = path, baud
        self.frame, self.accept = frame, accept
        self.rx = bytearray(hello)
        self.tx = bytearray()
        self.eof = False
        self.closed = False
        FakePort.next_fd += 1
        self.fd = FakePort.next_fd
        FakePort.by_fd[self.fd] = self

    def fileno(self):
        return self.fd

    def read(self, n):
        if self.eof:
            return b''
        if not self.rx:
            raise OSError(errno.EAGAIN, 'again')
        data, self.rx = bytes(self.rx[:n]), self.rx[n:]
        return data

    def write(self, data):
        n = len(data) if self.accept is None else min(len(data), self.accept.pop(0) if self.accept else len(data))
        self.tx.extend(data[:n])
        if self.tx.endswith(b'SD') and self.frame is not None:
            self.rx.extend(self.frame)
        return n

    def close(self):
        self.closed = True
        FakePort.by_fd.pop(self.fd, None)


class FakeGcmd(object):
    def __init__(self, gcode, params):
        self.gcode, self.params = gcode, params

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params.get(name, default))

    def get_float(self, name, default=None, minval=None, maxval=None, above=None, below=None):
        v = self.params.get(name, default)
        return None if v is None else float(v)

    def respond_raw(self, msg):
        self.gcode.out.append(msg)

    def respond_info(self, msg):
        self.gcode.out.append('// ' + msg)


class GcodeError(Exception):
    pass


# as in Klipper, where gcmd.error is the error CLASS (error = CommandError): code can catch it, not only raise it
FakeGcmd.error = GcodeError


class FakeGcode(object):
    def __init__(self):
        self.cmds, self.out = {}, []

    def register_command(self, name, func, desc=None):
        assert name not in self.cmds, name
        self.cmds[name] = func

    def respond_raw(self, msg):
        self.out.append(msg)

    def respond_info(self, msg):
        self.out.append('// ' + msg)

    def run(self, name, **params):
        self.cmds[name](FakeGcmd(self, params))


class FakeAdc(object):
    def __init__(self, new_api=True):
        self.new_api = new_api
        self.sample = self.cb = None
        if new_api:
            self.setup_adc_sample = self._sample_new
            self.setup_adc_callback = self._cb_new
        else:
            self.setup_adc_sample = self._sample_old
            self.setup_adc_callback = self._cb_old

    def _sample_new(self, report_time, sample_time=0., sample_count=1, batch_num=1, minval=0., maxval=1.,
                    range_check_count=0):
        self.sample = ('new', report_time, sample_time, sample_count)

    def _cb_new(self, callback):
        self.cb = callback

    def _sample_old(self, sample_time, sample_count, minval=0., maxval=1., range_check_count=0):
        self.sample = ('old', sample_time, sample_count)

    def _cb_old(self, report_time, callback):
        self.cb = callback


class FakePins(object):
    def __init__(self, adc):
        self.adc, self.pins = adc, []

    def setup_pin(self, kind, pin):
        self.pins.append((kind, pin))
        return self.adc


class FakePrinter(object):
    def __init__(self, reactor, gcode, pins):
        self.reactor, self.gcode, self.pins = reactor, gcode, pins
        self.handlers = {}

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=KeyError):
        objs = {'gcode': self.gcode, 'pins': self.pins}
        if name in objs:
            return objs[name]
        if default is KeyError:
            raise KeyError(name)
        return default

    def load_object(self, config, name):
        assert name == 'query_adc'
        self.query_adc = getattr(self, 'query_adc', FakeQueryAdc())
        return self.query_adc

    def register_event_handler(self, event, cb):
        self.handlers.setdefault(event, []).append(cb)

    def send_event(self, event):
        for cb in self.handlers.get(event, []):
            cb()


class FakeQueryAdc(object):
    def __init__(self):
        self.adc = {}

    def register_adc(self, name, mcu_adc):
        self.adc[name] = mcu_adc


class ConfigError(Exception):
    pass


class FakeConfig(object):
    error = ConfigError

    def __init__(self, printer, values):
        self.printer, self.values = printer, dict(values)
        self.read = set()

    def get_printer(self):
        return self.printer

    def _get(self, key, default, conv):
        self.read.add(key)
        if key not in self.values:
            return default
        return conv(self.values[key])

    def get(self, key, default=None):
        return self._get(key, default, str)

    def getfloat(self, key, default=None, minval=None, maxval=None, above=None, below=None):
        return self._get(key, default, float)

    def getint(self, key, default=None, minval=None, maxval=None):
        return self._get(key, default, int)

    def getboolean(self, key, default=None):
        return self._get(key, default, lambda v: str(v).lower() in ('1', 'true', 'yes'))

    def getchoice(self, key, choices, default=None):
        v = self._get(key, default, str)
        if v not in choices:
            raise ConfigError('bad choice %s' % v)
        return choices[v]


# a complete [arco_ams]-compatible config section, 2026-11-06
VENDOR_SECTION = {
    'dev_port': '/dev/ttyACM1', 'auto_connect': 'false', 'fila_cut_x_pos': '319', 'fila_cut_x_pos_up': '1',
    'fila_cut_y_pos': '260', 'fila_exist_value': '0.476252', 'fila_empty_value': '0.249695',
    'fila_sensor_pin': 'MKS_THR:PA2', 'wait_max_velocity': '180', 'wait_line_width': '0.5', 'wait_timeout': '60',
    'switch_fila_zup_by_gcode': '0', 'stage': 'status',
}


class Rig(object):
    def __init__(self, values=None, present=True, frame=None, hello=b'', new_api=True, accept=None):
        self.reactor = FakeReactor()
        self.gcode = FakeGcode()
        self.adc = FakeAdc(new_api)
        self.pins = FakePins(self.adc)
        self.printer = FakePrinter(self.reactor, self.gcode, self.pins)
        self.present = {'/dev/ttyACM1': present}
        self.ports = []
        cfg = dict(VENDOR_SECTION)
        cfg.update(values or {})
        self.config = FakeConfig(self.printer, cfg)
        self.frame, self.hello, self.accept = frame, hello, accept

        def factory(reactor, path, unit, on_report, on_state):
            return link.SerialLink(reactor, path, unit=unit, on_report=on_report, on_state=on_state,
                                   opener=self.open_port, exists=lambda p: self.present.get(p, False))
        self.ams = arco_ams.ArcoAms(self.config, link_factory=factory)

    def open_port(self, path, baud):
        if not self.present.get(path):
            raise OSError(errno.ENOENT, 'no such device')
        p = FakePort(path, baud, frame=self.frame, hello=self.hello, accept=self.accept)
        self.ports.append(p)
        return p

    def ready(self):
        self.printer.send_event('klippy:ready')
        self.reactor.run_due()


class TestConfig(unittest.TestCase):
    def test_no_stage_line_says_at_the_start_that_the_ams_is_only_read(self):
        cfg = {k: v for k, v in VENDOR_SECTION.items() if k != 'stage'}
        rig = Rig()
        rig.config = FakeConfig(rig.printer, cfg)
        rig.gcode = FakeGcode()
        rig.printer = FakePrinter(rig.reactor, rig.gcode, rig.pins)
        rig.config = FakeConfig(rig.printer, cfg)
        rig.ams = arco_ams.ArcoAms(rig.config, link_factory=lambda *a, **k: link.SerialLink(
            a[0], a[1], unit=k['unit'], on_report=k['on_report'], on_state=k['on_state'],
            opener=rig.open_port, exists=lambda p: False))
        self.assertEqual(rig.ams.stage, 'status')            # the careful default stays
        rig.ready()
        said = [ln for ln in rig.gcode.out if "no 'stage' line" in ln]
        self.assertEqual(len(said), 1, rig.gcode.out)
        self.assertIn('stage: motion', said[0])

    def test_a_stage_line_says_nothing(self):
        for stage in ('status', 'motion'):
            rig = Rig({'stage': stage})
            rig.ready()
            self.assertFalse([ln for ln in rig.gcode.out if "'stage' line" in ln], rig.gcode.out)

    def test_vendor_section_copies_over_unchanged(self):
        rig = Rig()
        self.assertEqual(set(VENDOR_SECTION) - rig.config.read, set())   # every vendor key is consumed
        self.assertEqual(rig.ams.vendor['fila_cut_x_pos'], 319.0)
        self.assertEqual(rig.pins.pins, [('adc', 'MKS_THR:PA2')])
        self.assertIs(rig.printer.query_adc.adc['prz_adc'], rig.adc)      # QUERY_ADC NAME=prz_adc as before
        self.assertNotIn('PRINT_END', rig.gcode.cmds)                    # a macro on the printer

    def test_thresholds_must_be_ordered(self):
        with self.assertRaises(ConfigError):
            Rig({'fila_exist_value': '0.2', 'fila_empty_value': '0.4'})

    def test_both_adc_apis(self):
        new = Rig(new_api=True)
        self.assertEqual(new.adc.sample[0], 'new')
        new.adc.cb([(1.0, 0.30), (1.3, 0.25)])
        self.assertTrue(new.ams.sensor.present)          # low = filament
        old = Rig(new_api=False)
        self.assertEqual(old.adc.sample[0], 'old')
        old.adc.cb(1.0, 0.468)                           # the empty reading, 2026-11-06
        self.assertFalse(old.ams.sensor.present)

    def test_motion_commands_refuse(self):
        rig = Rig()
        for name in ('P1', 'P2', 'P0', 'T0', 'T15', 'P10'):
            with self.assertRaises(GcodeError):
                rig.gcode.run(name)
        rig.gcode.run('PRZ_PAUSE')                       # host hooks: harmless no-ops


class TestP114(unittest.TestCase):
    def test_status_line_format(self):
        rig = Rig(frame=status_frame(entry=0b0101, park=0b1111), hello=b'V-H16-I16-F26150')
        rig.ready()                                       # auto_connect false: nothing opened yet
        self.assertEqual(rig.ports, [])
        rig.gcode.run('P114')
        out = rig.gcode.out
        self.assertEqual(out[0], '+P114:0')
        self.assertIn('+AMSCONNECT:0', out)
        line = out[-2]
        self.assertTrue(line.startswith('{"dev_id": 255, "active_dev_id": 0, "dev_mode": 0, "cache_empty": 0'))
        st = json.loads(line)
        self.assertEqual(list(st), list(state.P114_KEYS))
        self.assertEqual((st['entry_state'], st['park_state'], st['mc_state'], st['ma_state']), (5, 15, 1, 1))
        self.assertEqual(out[-1], '+P114:1')
        self.assertEqual(bytes(rig.ports[0].tx), b'AT+SB=0SD')

    def test_second_p114_reuses_the_open_port(self):
        rig = Rig(frame=status_frame())
        rig.gcode.run('P114')
        rig.gcode.run('P114')
        self.assertEqual(len(rig.ports), 1)                # no re-init on every call (no bump)
        self.assertEqual(bytes(rig.ports[0].tx), b'AT+SB=0SDSD')
        self.assertEqual(rig.gcode.out.count('+AMSCONNECT:0'), 1)

    def test_no_device(self):
        rig = Rig(present=False)
        t0 = rig.reactor.t
        rig.gcode.run('P114')
        self.assertEqual(rig.gcode.out[0], '+P114:0')
        self.assertEqual(json.loads(rig.gcode.out[1])['entry_state'], -1)
        self.assertEqual(rig.gcode.out[2], '+P114:1')
        self.assertLess(rig.reactor.t - t0, 0.2)

    def test_silent_ams_times_out(self):
        rig = Rig(frame=None)
        t0 = rig.reactor.t
        rig.gcode.run('P114')
        self.assertEqual(json.loads(rig.gcode.out[-2])['entry_state'], -1)
        self.assertGreaterEqual(rig.reactor.t - t0, 0.5)
        self.assertLess(rig.reactor.t - t0, 0.7)

    def test_auto_connect(self):
        rig = Rig({'auto_connect': 'true'}, hello=b'V-H16-I16-F26150-SN1')
        rig.ready()
        self.assertEqual(len(rig.ports), 1)
        self.assertIsNone(rig.ams.units[0].version)          # nothing ends the line yet ...
        rig.reactor.pause(rig.reactor.t + 0.06)              # ... until it goes quiet
        self.assertEqual(rig.ams.units[0].version['sn'], 1)
        self.assertEqual(rig.gcode.out, ['+AMSCONNECT:0'])

    def test_p29_closes_and_stays_closed(self):
        rig = Rig(frame=status_frame())
        rig.gcode.run('P28')
        self.assertEqual(len(rig.ports), 1)
        rig.gcode.run('P29')
        self.assertTrue(rig.ports[0].closed)
        rig.reactor.pause(rig.reactor.t + 10)
        self.assertEqual(len(rig.ports), 1)


class TestPortRelease(unittest.TestCase):
    """ARCO_AMS_PORT: the ports go to an AMS firmware update and nothing in arco_ams opens them again"""

    def setUp(self):
        import tempfile
        self.release_file = os.path.join(tempfile.mkdtemp(), 'arco-ams-port.release')
        p = mock.patch.object(arco_ams, 'RELEASE_FILE', self.release_file)
        p.start()
        self.addCleanup(p.stop)

    def rig(self, ready=True):
        rig = Rig({'auto_connect': 'true', 'status_interval': '1'}, frame=status_frame())
        if ready:
            rig.ready()
            self.assertEqual(len(rig.ports), 1)
        return rig

    def test_the_status_names_the_port(self):
        rig = self.rig()
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['port'], '/dev/ttyACM1')

    def test_a_release_outlives_a_klipper_restart(self):
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='1', TIMEOUT='600')
        self.assertTrue(os.path.exists(self.release_file))
        again = self.rig(ready=False)                    # Klipper restarted while the update runs
        again.ready()
        self.assertEqual(again.ports, [])                # the port stays with the update
        self.assertTrue(again.ams.released)
        self.assertGreater(again.ams.get_status(again.reactor.t)['release_left'], 590.)
        again.gcode.run('ARCO_AMS_PORT', RELEASE='0')
        self.assertFalse(os.path.exists(self.release_file))
        again.reactor.pause(again.reactor.t + 1)
        self.assertEqual(len(again.ports), 1)

    def test_an_expired_release_is_ignored_and_removed(self):
        import time
        with open(self.release_file, 'w') as f:
            f.write('%.0f\n' % (time.time() - 5))
        rig = self.rig()
        self.assertFalse(rig.ams.released)
        self.assertFalse(os.path.exists(self.release_file))

    def test_taking_back_removes_the_file_also_without_a_release_here(self):
        import time
        rig = self.rig()
        with open(self.release_file, 'w') as f:
            f.write('%.0f\n' % (time.time() + 600))
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='0')
        self.assertFalse(os.path.exists(self.release_file))

    def test_release_keeps_the_port_closed(self):
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='1')
        self.assertTrue(rig.ports[0].closed)
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['port_released'])
        with self.assertRaises(GcodeError):
            rig.gcode.run('P28')
        rig.gcode.run('P114')                            # answers, but does not open the port
        self.assertFalse(rig.ams.ensure_open())
        rig.reactor.pause(rig.reactor.t + 30)            # status poll, re-open timer: nothing
        self.assertEqual(len(rig.ports), 1)
        self.assertNotIn('+AMSERROR:2', rig.gcode.out)   # a release is no "AMS gone"
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='0')
        rig.reactor.pause(rig.reactor.t + 1)
        self.assertEqual(len(rig.ports), 2)
        self.assertFalse(rig.ports[1].closed)
        self.assertFalse(rig.ams.get_status(rig.reactor.t)['port_released'])

    def test_the_timeout_brings_the_port_back(self):
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='1', TIMEOUT='60')
        left = rig.ams.get_status(rig.reactor.t)['release_left']
        self.assertAlmostEqual(left, 60., places=3)
        rig.reactor.pause(rig.reactor.t + 59)
        self.assertEqual(len(rig.ports), 1)
        rig.reactor.pause(rig.reactor.t + 2)
        self.assertEqual(len(rig.ports), 2)
        self.assertFalse(rig.ams.released)

    def test_refused_while_printing_or_moving(self):
        rig = self.rig()
        rig.ams.motion.printing = lambda: True
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_PORT', RELEASE='1')
        rig.ams.motion.printing = lambda: False
        rig.ams.motion.busy = True
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_PORT', RELEASE='1')
        self.assertFalse(rig.ports[0].closed)
        self.assertFalse(rig.ams.released)

    def test_a_tool_change_refuses_while_released(self):
        from arco_ams import motion
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='1')
        with self.assertRaises(motion.MotionError):
            rig.ams.motion.guard()
        self.assertEqual(len(rig.ports), 1)

    def test_taking_back_twice_is_harmless(self):
        rig = self.rig()
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='0')     # nothing released: no change
        self.assertEqual(len(rig.ports), 1)
        self.assertFalse(rig.ports[0].closed)


class TestStatusPoll(unittest.TestCase):
    """The AMS says nothing at idle, so the module asks for a status frame itself (2026-11-09: without
    a P114 poll the slots stayed unknown and the AMS 'not answering')"""

    def run_for(self, rig, secs, step=0.5):
        end = rig.reactor.t + secs
        while rig.reactor.t < end:
            rig.reactor.pause(rig.reactor.t + step)

    def test_asks_every_interval(self):
        rig = Rig({'auto_connect': 'true'}, frame=status_frame())
        rig.ready()
        self.assertFalse(rig.ams.get_status(0)['responsive'])
        self.run_for(rig, 1.5)
        self.assertTrue(rig.ams.get_status(0)['responsive'])       # the first ask a second after ready
        self.run_for(rig, 10)
        self.assertEqual(bytes(rig.ports[0].tx).count(b'SD'), 3)  # +1 s, +6 s, +11 s

    def test_quiet_while_a_sequence_runs_and_after_a_disconnect(self):
        rig = Rig({'auto_connect': 'true'}, frame=status_frame())
        rig.ready()
        rig.ams.motion.busy = True
        self.run_for(rig, 12)
        self.assertEqual(bytes(rig.ports[0].tx).count(b'SD'), 0)
        rig.ams.motion.busy = False
        self.run_for(rig, 5)
        n = bytes(rig.ports[0].tx).count(b'SD')
        self.assertEqual(n, 1)
        rig.printer.send_event('klippy:disconnect')
        self.run_for(rig, 12)
        self.assertEqual(bytes(rig.ports[0].tx).count(b'SD'), n)

    def test_quiet_ams_with_the_port_open_is_not_responsive(self):
        """no power on the AMS, USB still there: three unanswered asks and 'responsive' is gone, so LOAD_FILAMENT
        goes straight to the extruder (2026-11-17)"""
        rig = Rig({'auto_connect': 'true'}, frame=status_frame())
        rig.ready()
        self.run_for(rig, 1.5)
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['responsive'])
        rig.ports[0].frame = None                                  # asks go unanswered from now on
        self.run_for(rig, 10)
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['responsive'])   # two asks missed: not yet
        self.run_for(rig, 10)
        st = rig.ams.get_status(rig.reactor.t)
        self.assertFalse(st['responsive'])
        self.assertTrue(st['connected'])
        rig.ams.motion.busy = True                                  # a sequence reads its own frames
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['responsive'])
        rig.ams.motion.busy = False
        rig.ports[0].frame = status_frame()                         # back: the next ask answers
        self.run_for(rig, 6)
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['responsive'])

    def test_interval_zero_never_asks(self):
        rig = Rig({'auto_connect': 'true', 'status_interval': '0'}, frame=status_frame())
        rig.ready()
        self.run_for(rig, 12)
        self.assertEqual(bytes(rig.ports[0].tx).count(b'SD'), 0)

class TestReplug(unittest.TestCase):
    def test_unplug_and_back(self):
        rig = Rig(frame=status_frame())
        rig.gcode.run('P114')
        self.assertTrue(rig.ams.get_status(0)['responsive'])
        rig.ports[0].eof = True                            # USB gone: read returns b''
        rig.ports[0].rx.extend(b'x')
        rig.present['/dev/ttyACM1'] = False
        rig.reactor.pause(rig.reactor.t + 0.1)
        self.assertIn('+AMSERROR:2', rig.gcode.out)
        self.assertEqual(rig.ams.get_status(0)['entry_state'], -1)
        rig.present['/dev/ttyACM1'] = True
        rig.reactor.pause(rig.reactor.t + 2.5)             # retry timer re-opens
        self.assertEqual(len(rig.ports), 2)
        self.assertEqual(bytes(rig.ports[1].tx), b'AT+SB=0')


class TestWrites(unittest.TestCase):
    def test_partial_write_is_flushed_later(self):
        rig = Rig(frame=status_frame(), accept=[1, 0, 5, 5])
        rig.gcode.run('P114')
        self.assertEqual(bytes(rig.ports[0].tx), b'AT+SB=0SD')
        self.assertEqual(json.loads(rig.gcode.out[-2])['entry_state'], 15)

    def test_send_needs_allow_raw(self):
        rig = Rig(frame=status_frame())
        rig.gcode.run('P28')
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SEND', TOKEN='SB')
        rig2 = Rig({'allow_raw': 'true'}, frame=status_frame())
        rig2.gcode.run('P28')
        rig2.gcode.run('ARCO_AMS_SEND', TOKEN='SB')
        self.assertEqual(bytes(rig2.ports[0].tx), b'AT+SB=0SB')


class TestSensor(unittest.TestCase):
    def test_hysteresis(self):
        s = state.FilamentSensor(0.476252, 0.249695)
        self.assertAlmostEqual(s.threshold, 0.363, places=3)     # the midpoint
        self.assertFalse(s.update(0.36))                   # inside the band at start: unknown
        self.assertIsNone(s.present)
        self.assertFalse(s.update(0.468))                  # empty toolhead; first decision is no "change"
        self.assertFalse(s.present)
        self.assertFalse(s.update(0.35))                   # inside the band keeps the state
        self.assertFalse(s.present)
        self.assertTrue(s.update(0.25))
        self.assertTrue(s.present)

    def test_prz_adc(self):
        rig = Rig()
        with self.assertRaises(GcodeError):
            rig.gcode.run('PRZ_ADC')
        rig.adc.cb([(1.0, 0.20)])
        rig.gcode.run('PRZ_ADC')
        self.assertEqual(rig.gcode.out[0], 'fila_exist:True')
        self.assertTrue(rig.ams.get_status(0)['filament_present'])


class TestFramesVersion(unittest.TestCase):
    def test_version_line_split_across_reads(self):
        p = frames.StreamParser()
        self.assertEqual(p.feed(b'V-H16-I1'), [])
        self.assertEqual(p.feed(b'6-F26150'), [])          # digits may continue
        out = p.feed(status_frame())
        self.assertEqual([r['type'] for r in out], ['version', 'status'])
        self.assertEqual(out[0]['fw'], 26150)
        self.assertEqual(p.dropped, 0)

    def test_version_with_serial_and_crlf(self):
        p = frames.StreamParser()
        out = p.feed(b'V-H16-I16-F26150-SN1\r\n')
        self.assertEqual(out[0]['sn'], 1)
        self.assertEqual(p.dropped, 2)                     # a CR LF would show up here

    def test_flush_idle_releases_a_trailing_version_line(self):
        p = frames.StreamParser()
        self.assertEqual(p.feed(b'V-H16-I16-F26150'), [])
        out = p.flush_idle()
        self.assertEqual(out[0]['raw'], 'V-H16-I16-F26150')
        self.assertEqual(p.buf, bytearray())
        self.assertEqual(p.feed(b'V-H1'), [])
        self.assertEqual(p.flush_idle(), [])               # incomplete stays

    def test_reply_lines(self):
        # byte for byte as measured 2026-11-06
        p = frames.StreamParser()
        wire = (b'+MCM1:0,-1\n' + b'T1:0' + b'+PAUSE:7,1' + status_frame(entry=15, park=3)
                + b'+P2A1AP:0,-1\n' + b'B1:0' + b'V-H18-I18-F25328')
        out = p.feed(wire) + p.flush_idle()
        self.assertEqual([r['type'] for r in out], ['reply', 'reply', 'reply', 'status', 'reply', 'reply', 'version'])
        self.assertEqual(out[0]['name'], '+MCM1')
        self.assertEqual(out[0]['values'], [0, -1])
        self.assertEqual(out[2]['values'], [7, 1])
        self.assertEqual(p.dropped, 0)

    def test_lettered_pause_codes(self):
        p = frames.StreamParser()
        out = p.feed(b'+PAUSE:d,2' + b'T1:0' + status_frame()) + p.flush_idle()
        self.assertEqual([r['type'] for r in out], ['reply', 'reply', 'status'])
        self.assertEqual(out[0]['values'], ['d', 2])
        self.assertEqual(out[1]['values'], [0])
        self.assertEqual(p.dropped, 0)

    def test_reply_split_and_idle(self):
        p = frames.StreamParser()
        self.assertEqual(p.feed(b'+P2A1A'), [])
        self.assertEqual(p.feed(b'P:0,'), [])
        self.assertEqual(p.feed(b'-1'), [])                 # more digits could follow
        out = p.flush_idle()
        self.assertEqual(out[0]['values'], [0, -1])

    def test_not_a_version(self):
        p = frames.StreamParser()
        p.feed(b'V-X1' + status_frame())
        self.assertEqual(p.dropped, 4)


if __name__ == '__main__':
    unittest.main()
