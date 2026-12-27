"""arco_ams with a second AMS unit (dev_port2): which unit gets which token, in which order -- against fakes only.

Slots count through both units on the host side (unit 1: slots 1..4, unit 2: slots 5..8). What channel number unit 2
expects on its own port is not known from a printer; second_unit_channels picks it (local: 1..4, the default;
global: 5..8). With one unit nothing may change: TestOneUnitUnchanged runs the same sequences against the driver as
it was before the second unit could move (commit BEFORE) and compares wire, console and G-code byte for byte.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams as base                                    # noqa: E402
from test_arco_ams import GcodeError, status_frame             # noqa: E402
import test_arco_ams_motion as tm                               # noqa: E402
import arco_ams                                                 # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEFORE = '077828a221f634789530932ac4ee25cc81820461'             # the driver before the second unit could move
PORT1, PORT2 = '/dev/ttyACM1', '/dev/ttyACM2'

REPLIES = dict(tm.REPLIES)
for _c in range(1, 9):                                          # 5..8 for second_unit_channels: global
    for _t in 'TBHGJ':
        REPLIES['%s%d' % (_t, _c)] = ('%s%d:0' % (_t, _c)).encode()


class UnitPort(base.FakePort):
    """one AMS unit on its own port: answers like ReplyPort, and notes (path, token) in the rig's log"""

    def __init__(self, rig, path, baud):
        base.FakePort.__init__(self, path, baud, frame=status_frame())
        self.rig = rig

    def write(self, data):
        n = base.FakePort.write(self, data)
        token = data[:n].decode()
        self.rig.log.append((self.path, token))
        if token in REPLIES and not self.rig.mute.get(self.path, {}).get(token):
            self.rx.extend(REPLIES[token])
            if token[0] == 'B' or token == 'CL':
                self.rx.extend(status_frame())                    # end-of-rollback frame (here: at once)
        return n


class Rig(tm.MotionRig):
    """MotionRig with up to two ports. pkg: the driver package to build (arco_ams, or the one from BEFORE)."""

    def __init__(self, two=True, values=None, present2=True, pkg=arco_ams, arrive_after=3):
        self.reactor = base.FakeReactor()
        self.reactor.register_callback = lambda cb, waketime=0: cb(self.reactor.t)
        self.gcode = tm.MotionGcode()
        self.adc = base.FakeAdc(True)
        self.pins = base.FakePins(self.adc)
        self.printer = tm.Rig2Printer(self.reactor, self.gcode, self.pins)
        self.printer.toolhead.get_position = lambda: [280., 300., 5., 0.]
        self.printer.macros.add('UNBOUND_AMS_CUT')
        cfg = dict(base.VENDOR_SECTION)
        cfg.update({'stage': 'motion'})
        if two:
            cfg['dev_port2'] = PORT2
        cfg.update(values or {})
        self.config = base.FakeConfig(self.printer, cfg)
        self.present = {PORT1: True, PORT2: present2}
        self.ports, self.mute, self.log = [], {}, []
        self.sent = []                                            # MotionRig.wire() is not used here
        self.catches = 0
        self.arrive_after = arrive_after
        self.on_cut = None
        lnk = pkg.link

        def factory(reactor, path, unit, on_report, on_state):
            return lnk.SerialLink(reactor, path, unit=unit, on_report=on_report, on_state=on_state,
                                  opener=self.open_port, exists=lambda p: self.present.get(p, False))
        self.ams = pkg.ArcoAms(self.config, link_factory=factory)
        self.adc.cb([(0., 0.47)])                                 # empty toolhead (high = empty)
        self.gcode.on_script = self.on_script

    def open_port(self, path, baud):
        p = UnitPort(self, path, baud)
        self.ports.append(p)
        return p

    def silence(self, path, token):
        self.mute.setdefault(path, {})[token] = True

    def on(self, path):
        """the tokens that went to one port (without the version query at open and the status asks)"""
        return [t for p, t in self.log if p == path and t not in ('AT+SB=0', 'SD')]

    def order(self):
        """every token in the order it went out, with the unit it went to"""
        return [(1 if p == PORT1 else 2, t) for p, t in self.log if t not in ('AT+SB=0', 'SD')]

    def clear(self):
        del self.log[:]
        del self.gcode.scripts[:]

    def errors(self):
        return [o for o in self.gcode.out if o.startswith('!!')]


class TestRoute(unittest.TestCase):
    def test_local_is_the_default(self):
        rig = Rig()
        self.assertEqual(rig.ams.second_unit_channels, 'local')
        self.assertEqual([rig.ams.route(s) for s in (1, 4, 5, 8)], [(0, 1), (0, 4), (1, 1), (1, 4)])
        self.assertEqual([rig.ams.slot_of(1, c) for c in (1, 4, -1, 0, 'd')], [5, 8, -1, 0, 'd'])
        self.assertEqual(rig.ams.slot_of(0, 3), 3)

    def test_global(self):
        rig = Rig(values={'second_unit_channels': 'global'})
        self.assertEqual([rig.ams.route(s) for s in (1, 4, 5, 8)], [(0, 1), (0, 4), (1, 5), (1, 8)])
        self.assertEqual(rig.ams.slot_of(1, 6), 6)

    def test_bad_choice_is_a_config_error(self):
        with self.assertRaises(base.ConfigError):
            Rig(values={'second_unit_channels': 'chain'})

    def test_slot_outside_the_units(self):
        rig = Rig()
        for slot in (0, 9, None, True):
            with self.assertRaises(arco_ams.motion.MotionError) as e:
                rig.ams.route(slot)
            self.assertIn('2 AMS units are configured (slots 1..8)', str(e.exception))
        one = Rig(two=False)
        with self.assertRaises(arco_ams.motion.MotionError) as e:
            one.ams.route(5)
        self.assertIn('one AMS unit is configured (slots 1..4)', str(e.exception))


class TestSecondUnitAlone(unittest.TestCase):
    """load, unload and change with slots of unit 2 only: unit 1 hears nothing"""

    def test_load(self):
        rig = Rig()
        rig.gcode.run('P1', T='6')
        self.assertEqual(rig.on(PORT2), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual(rig.on(PORT1), [])
        self.assertEqual([m for m in rig.markers() if not m.startswith('+AMSCONNECT')],
                         ['+P1START:0,6', '+P1Tn:0,6', '+T:0,6', '+MSG:1,0,-1,6', '+T:1,6', '+P1Tn:1,6',
                          '+MSG:1,1,-1,6', '+P1END:0,6'])               # the host's slot number everywhere
        self.assertEqual(rig.ams.motion.loaded, 6)
        self.assertEqual(rig.printer.extra['save_variables'].allVariables['arco_ams_loaded'], 6.)

    def test_load_global_numbering(self):
        rig = Rig(values={'second_unit_channels': 'global'})
        rig.gcode.run('P1', T='6')
        self.assertEqual(rig.on(PORT2), ['MC', 'T6', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual(rig.on(PORT1), [])

    def test_unload(self):
        rig = Rig()
        rig.gcode.run('P1', B='7')
        self.assertEqual(rig.on(PORT2), ['MC', 'AP', 'B3'])
        self.assertEqual(rig.on(PORT1), [])
        self.assertTrue(any(o.startswith('arco_ams: rollback of channel 7 finished') for o in rig.gcode.out))
        self.assertIn('+P1END:0,7', rig.gcode.out)

    def test_change_inside_unit_2(self):
        rig = Rig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 5
        rig.adc.cb([(0., 0.21)])
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T5')                                        # tool 5 = slot 6
        self.assertEqual(rig.on(PORT2), ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.on(PORT1), [])
        self.assertEqual(rig.ams.motion.loaded, 6)
        self.assertIn('+T:1,6', rig.gcode.out)

    def test_park_extrude_feed_and_j(self):
        rig = Rig()
        rig.gcode.run('P1', T='8')
        rig.clear()
        rig.gcode.run('ARCO_AMS_PARK')
        self.assertEqual(rig.on(PORT2), ['MC', 'H4', 'G4', 'RD', 'M0'])
        rig.gcode.run('P1', T='7')
        rig.clear()
        rig.gcode.run('ARCO_AMS_EXTRUDE', E='20')
        self.assertEqual(rig.on(PORT2), ['MC', 'T3', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        rig.clear()
        rig.gcode.locked = True
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        rig.gcode.run('ARCO_AMS_FEED', PRIMED='1')
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')
        self.assertEqual(rig.on(PORT2), ['MC', 'T3', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        rig.clear()
        rig.gcode.run('P1', J='6')
        self.assertEqual(rig.on(PORT2), ['J2'])
        self.assertEqual(rig.on(PORT1), [])


class TestAcrossUnits(unittest.TestCase):
    def test_change_from_unit_1_to_2_and_back(self):
        rig = Rig()
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P0', M='1')                                 # the print start: both units take MC
        rig.gcode.run('P2', A='1')
        self.assertEqual(rig.order(), [(1, 'MC'), (2, 'MC'), (1, 'AP'), (2, 'AP')])
        rig.ams.motion.loaded = 2
        rig.adc.cb([(0., 0.21)])
        rig.clear()
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T4')                                        # tool 4 = slot 5, the first of unit 2
        # unit 1 pulls slot 2 back, unit 2 feeds its slot 1; nobody goes to rest in the print
        self.assertEqual(rig.order(), [(1, 'H2'), (1, 'G2'), (2, 'T1'), (2, 'AT+EBLOCKCHECK'), (2, 'AT+EBLOCKEND')])
        self.assertEqual(rig.ams.motion.loaded, 5)
        self.assertIn('+MSG:1,1,2,5', rig.gcode.out)
        rig.clear()
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T1')                                        # back: tool 1 = slot 2
        self.assertEqual(rig.order(), [(2, 'H1'), (2, 'G1'), (1, 'T2'), (1, 'AT+EBLOCKCHECK'), (1, 'AT+EBLOCKEND')])
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.cuts(), ['UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0'])
        rig.clear()
        rig.gcode.run('P2', A='7')                                 # end of print: every unit to rest
        self.assertEqual(rig.order(), [(1, 'RD'), (1, 'M0'), (2, 'RD'), (2, 'M0')])

    def test_unit_2_gets_the_work_mode_before_its_first_change(self):
        rig = Rig()
        rig.printer.print_stats.state = 'printing'
        rig.silence(PORT2, 'MC')
        rig.gcode.run('P0', M='1')                                 # unit 2 silent at the start: reported only
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertIn('arco_ams: AMS unit 2 did not answer MC - going on', rig.gcode.out)
        rig.mute = {}
        rig.ams.motion.loaded = 1
        rig.adc.cb([(0., 0.21)])
        rig.clear()
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T5')                                        # slot 6
        self.assertEqual(rig.order()[:3], [(2, 'MC'), (1, 'H1'), (1, 'G1')])   # the mode first, before the cut
        self.assertEqual(rig.on(PORT2), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])

    def test_silent_unit_2_stops_the_change_before_the_cut(self):
        rig = Rig()
        rig.printer.print_stats.state = 'printing'
        rig.silence(PORT2, 'MC')
        rig.gcode.run('P0', M='1')
        rig.ams.motion.loaded = 1
        rig.adc.cb([(0., 0.21)])
        rig.clear()
        rig.gcode.run('T4')
        self.assertEqual(rig.cuts(), [])                           # nothing cut, nothing pulled back
        self.assertEqual(rig.on(PORT1), [])
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIn('!! arco_ams: T4: AMS unit 2 (slot 5) did not answer MC', rig.errors())

    def test_load_by_hand_across_units_is_the_change(self):
        rig = Rig()
        rig.printer.extra['extruder'] = tm.Status(target=0.)
        rig.gcode.run('P1', T='5', S='240')
        rig.clear()
        rig.gcode.run('P1', T='2', S='230')
        self.assertEqual(rig.order(), [(2, 'MC'), (1, 'MC'),           # both units into the work mode, old first
                                       (2, 'H1'), (2, 'G1'),           # unit 2 pulls slot 5 back into its buffer
                                       (1, 'T2'), (1, 'AT+EBLOCKCHECK'), (1, 'AT+EBLOCKEND'),
                                       (2, 'RD'), (2, 'M0'), (1, 'RD'), (1, 'M0')])   # both to rest
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_unload_all_reaches_both_units(self):
        rig = Rig()
        rig.ams.motion.loaded = 6
        rig.gcode.run('P2', A='2')
        self.assertEqual(rig.order(), [(1, 'MC'), (2, 'MC'), (1, 'AP'), (2, 'AP'), (1, 'CL'), (2, 'CL')])
        self.assertEqual(len(rig.cuts()), 1)
        out = '\n'.join(rig.gcode.out)
        self.assertIn('retract all of AMS unit 1 finished', out)
        self.assertIn('retract all of AMS unit 2 finished', out)
        self.assertIn('+P2A2:1,6', rig.gcode.out)

    def test_unload_of_a_slot_in_the_other_unit_only_rolls_back(self):
        rig = Rig()
        rig.ams.motion.loaded = 1
        rig.adc.cb([(0., 0.21)])
        rig.gcode.run('P1', B='5')
        self.assertEqual(rig.order(), [(2, 'MC'), (2, 'B1'), (2, 'RD'), (2, 'M0')])
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(rig.ams.motion.loaded, 1)

    def test_cutter_check_across_units(self):
        rig = Rig()
        rig.ams.motion.loaded = 2
        rig.adc.cb([(0., 0.21)])
        rig.gcode.run('P11', T='6')
        self.assertEqual(rig.order(), [(2, 'MC'), (1, 'MC'), (1, 'AP'), (2, 'T2'), (2, 'AP')])
        self.assertEqual(len(rig.cuts()), 2)

    def test_pause_from_unit_2_names_its_slot(self):
        rig = Rig(arrive_after=None)
        rig.ams.ensure_open(1)

        def chewed(script):
            if 'G1 E5 F150' in script:
                rig.ports[1].rx.extend(b'+PAUSE:d,1')               # unit 2 gives up on its slot 1
        rig.gcode.on_script = chewed
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='5')
        self.assertIn('+PAUSE:d', str(e.exception))
        self.assertIn('+PAUSE:d,-1,5', rig.gcode.out)
        self.assertEqual(rig.ams.ams_pause, ('d', 5))

    def test_pause_from_unit_2_does_not_stop_a_feed_of_unit_1(self):
        rig = Rig()
        rig.ams.ensure_open(1)
        sent = []

        def late(script):
            if 'G1 E5 F150' in script and not sent:
                sent.append(1)
                rig.ports[1].rx.extend(b'+PAUSE:7,1')               # slot 5, buffer full
            rig.on_script(script)
        rig.gcode.on_script = late
        rig.gcode.run('P1', T='1')
        self.assertIn('arco_ams: +PAUSE:7 for channel 5 ignored while feeding channel 1', rig.gcode.out)
        self.assertIn('+P1END:0,1', rig.gcode.out)


class TestMissingUnit(unittest.TestCase):
    def test_unit_2_not_connected(self):
        rig = Rig(present2=False)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='5')
        self.assertIn('AMS unit 2 (slot 5) is not connected', str(e.exception))
        self.assertEqual(rig.order(), [])                          # never unit 1 instead
        self.assertEqual(rig.gcode.scripts, [])                    # nothing heated, nothing moved

    def test_change_into_a_missing_unit_pauses_before_the_cut(self):
        rig = Rig(present2=False)
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.adc.cb([(0., 0.21)])
        rig.gcode.run('T4')
        self.assertEqual(rig.cuts(), [])
        self.assertEqual(rig.order(), [])
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIn('!! arco_ams: T4: AMS unit 2 (slot 5) is not connected', rig.errors())
        self.assertEqual(rig.ams.motion.loaded, 1)

    def test_unload_all_refuses_without_unit_2(self):
        rig = Rig(present2=False)
        rig.ams.motion.loaded = 2
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P2', A='2')
        self.assertIn('AMS unit 2', str(e.exception))
        self.assertEqual(rig.order(), [])
        self.assertEqual(rig.cuts(), [])

    def test_print_start_and_end_go_on_without_unit_2(self):
        rig = Rig(present2=False)
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P0', M='1')
        rig.gcode.run('P2', A='7')
        self.assertEqual(rig.order(), [(1, 'MC'), (1, 'RD'), (1, 'M0')])
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertIn('arco_ams: AMS unit 2 is not connected - MC not sent to it', rig.gcode.out)

    def test_silent_unit_2(self):
        rig = Rig()
        rig.silence(PORT2, 'MC')
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='7')
        self.assertIn('AMS unit 2 (slot 7) did not answer MC', str(e.exception))
        self.assertEqual(rig.on(PORT1), [])

    def test_slot_outside_the_units_refuses_before_anything_moves(self):
        rig = Rig()
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='9')
        self.assertIn('slot 9 does not exist', str(e.exception))
        one = Rig(two=False)
        with self.assertRaises(GcodeError) as e:
            one.gcode.run('P1', T='5')
        self.assertIn('slot 5 does not exist - one AMS unit is configured', str(e.exception))
        self.assertEqual(one.order(), [])
        self.assertEqual(one.gcode.scripts, [])


class TestRefillAndResume(unittest.TestCase):
    def watch_rig(self, loaded):
        rig = Rig()
        rig.job = {'state': 'printing', 'print_duration': 0.}
        rig.printer.print_stats.get_status = lambda e: dict(rig.job)
        rig.ams.watch.mode = 2
        rig.ams.watch.refill = True
        rig.ams.motion._loaded = loaded
        return rig

    def run_out(self, rig, unit, entry):
        rig.ams.units[unit].status = {'entry_state': entry, 'park_state': entry}
        for _ in range(4):
            rig.reactor.t += 0.5
            rig.adc.cb([(0., 0.21)])
            rig.ams.watch.check(rig.reactor.t)

    def actions(self, rig):
        return [s for s in rig.gcode.scripts if s.startswith('[cb] ')]

    def test_refill_inside_unit_2(self):
        rig = self.watch_rig(6)
        rig.ams.units[0].status = {'entry_state': 0b1111, 'park_state': 0b1111}
        self.run_out(rig, 1, 0b0100)                               # slot 6 (its 2nd) ran out, slot 7 has filament
        self.assertEqual(self.actions(rig), ['[cb] ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=7'])

    def test_refill_never_crosses_into_the_other_unit(self):
        rig = self.watch_rig(6)
        rig.ams.units[0].status = {'entry_state': 0b1111, 'park_state': 0b1111}   # unit 1 full
        self.run_out(rig, 1, 0)                                    # unit 2 empty
        self.assertEqual(self.actions(rig), [])
        self.assertTrue(any('no other slot has filament' in o for o in rig.gcode.out))

    def test_refeed_looks_at_the_slot_in_its_unit(self):
        rig = Rig()
        rig.ams.ensure_open(1)
        rig.printer.print_stats.state = 'paused'
        rig.ams.watch.mode = 1
        rig.ams.motion.loaded = 6
        rig.ams.units[0].status = {'entry_state': 0b1111, 'park_state': 0b1111}
        rig.ams.units[1].status = {'entry_state': 0b1101, 'park_state': 0b1101}   # its 2nd = slot 6 empty
        with self.assertRaises(arco_ams.motion.MotionError) as e:
            rig.ams.motion.refeed('MC')
        self.assertIn('slot 6 is still empty', str(e.exception))
        rig.ams.units[1].status = {'entry_state': 0b1111, 'park_state': 0b1111}
        rig.clear()
        rig.ams.motion.refeed('MC')
        self.assertEqual(rig.order(), [(2, 'MC'), (2, 'T2'), (2, 'AT+EBLOCKCHECK'), (2, 'AT+EBLOCKEND')])


class TestPortRelease(unittest.TestCase):
    def setUp(self):
        # (2026-12-14) the release is kept in arco_ams.RELEASE_FILE; a private file per test, never the real /tmp one
        old = arco_ams.RELEASE_FILE
        arco_ams.RELEASE_FILE = os.path.join(tempfile.mkdtemp(prefix='arco-ams-test-'), 'arco-ams-port.release')
        self.addCleanup(setattr, arco_ams, 'RELEASE_FILE', old)

    def test_both_ports_go_and_come_back(self):
        rig = Rig()
        rig.ams.ensure_open()
        rig.reactor.pause(rig.reactor.t + 0.1)
        self.assertEqual(sorted(p.path for p in rig.ports), [PORT1, PORT2])
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='1', TIMEOUT='60')
        self.assertTrue(all(p.closed for p in rig.ports))
        with self.assertRaises(arco_ams.motion.MotionError):
            rig.ams.motion.guard(5)
        rig.gcode.run('ARCO_AMS_PORT', RELEASE='0')
        rig.reactor.pause(rig.reactor.t + 1)
        self.assertEqual(sorted(p.path for p in rig.ports if not p.closed), [PORT1, PORT2])


# -- one unit: byte for byte as before ------------------------------------------------------------------------------
def _load_before():
    """the driver at BEFORE as package arco_ams_before (git archive into a temp folder); None without git"""
    tmp = tempfile.mkdtemp(prefix='arco_ams_before_')
    try:
        archive = os.path.join(tmp, 'before.zip')
        r = subprocess.run(['git', '-C', ROOT, 'archive', '--format=zip', '-o', archive, BEFORE,
                            'klippy-extras/arco_ams'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return None, None
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        pkg_dir = os.path.join(tmp, 'arco_ams_before')
        shutil.move(os.path.join(tmp, 'klippy-extras', 'arco_ams'), pkg_dir)
        spec = importlib.util.spec_from_file_location('arco_ams_before', os.path.join(pkg_dir, '__init__.py'),
                                                      submodule_search_locations=[pkg_dir])
        mod = importlib.util.module_from_spec(spec)
        sys.modules['arco_ams_before'] = mod
        spec.loader.exec_module(mod)
        return mod, tmp
    except (OSError, ImportError, zipfile.BadZipFile):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None


def _loaded(rig, slot):
    rig.ams.motion.loaded = slot
    rig.adc.cb([(0., 0.21)])


# every sequence that puts a token on the wire, with one unit
SCENARIOS = {
    'load': lambda r: r.gcode.run('P1', T='2'),
    'load_slow': lambda r: (setattr(r, 'arrive_after', 25), r.gcode.run('P1', T='3')),
    'unload': lambda r: r.gcode.run('P1', B='1'),
    'unload_all': lambda r: (setattr(r.ams.motion, 'loaded', 2), r.gcode.run('P2', A='2')),
    'rollback_only': lambda r: (_loaded(r, 4), r.gcode.run('P1', B='2')),
    'swap': lambda r: (r.gcode.run('P1', T='4', S='250'), r.gcode.run('P1', T='2', S='230')),
    'park': lambda r: (r.gcode.run('P1', T='3'), r.gcode.run('ARCO_AMS_PARK')),
    'extrude': lambda r: (r.gcode.run('P1', T='2'), r.gcode.run('ARCO_AMS_EXTRUDE', E='50')),
    'feed': lambda r: (r.gcode.run('P1', T='4'), setattr(r.gcode, 'locked', True),
                       r.gcode.run('ARCO_AMS_FEED', ENABLE='1'), r.gcode.run('ARCO_AMS_FEED', PRIMED='1'),
                       r.gcode.run('ARCO_AMS_FEED', ENABLE='0')),
    'cutter': lambda r: r.gcode.run('P11', T='1'),
    'cutter_loaded': lambda r: (_loaded(r, 2), r.gcode.run('P11', T='3')),
    'print': lambda r: (setattr(r.printer.print_stats, 'state', 'printing'), r.gcode.run('P0', M='1'),
                        r.gcode.run('P2', A='1'), r.gcode.run('T0'), r.gcode.run('ARCO_AMS_PREPARE', FLUSH='50'),
                        r.gcode.run('T3'), r.gcode.run('P2', A='7')),
    'print_single_colour': lambda r: (setattr(r.printer.print_stats, 'state', 'printing'), r.gcode.run('P0', M='2'),
                                      r.gcode.run('T1')),
    'j': lambda r: r.gcode.run('P1', J='3'),
    'refeed': lambda r: (r.ams.ensure_open(), setattr(r.printer.print_stats, 'state', 'paused'),
                         setattr(r.ams.motion, 'loaded', 2), r.ams.motion.refeed('MC')),
    'paused_load': lambda r: (setattr(r.printer.print_stats, 'state', 'paused'), setattr(r.ams.watch, 'mode', 2),
                              r.gcode.run('P1', T='1')),
}


def _run(pkg, name):
    rig = Rig(two=False, pkg=pkg)
    try:
        SCENARIOS[name](rig)
        error = None
    except GcodeError as e:
        error = str(e)
    return rig.order(), list(rig.gcode.out), list(rig.gcode.scripts), error


KEPT_STATE = re.compile(r'^(SAVE|RESTORE)_GCODE_STATE NAME=arco_ams_(load|unload|park|cutter_check|purge)$')


CHANGE_STATE = 'SAVE_GCODE_STATE NAME=arco_ams_change'


def split_change_opening(scripts):
    """On purpose since 2026-12-14: the change saves its state on a line of its own and runs M83, the retract and
    the purge temperature inside its undo. The drivers before sent the four in one script; split like that, the
    lines are the same."""
    out = []
    for s in scripts:
        if s.startswith(CHANGE_STATE + '\n'):
            out.extend([CHANGE_STATE, s[len(CHANGE_STATE) + 1:]])
        else:
            out.append(s)
    return out


WIPE_IN, WIPE_OUT = 'G1 X140.00 Y295.00 F8000\n', '\nG1 Y300.00 F8000'


def wipe_as_before(script):
    """without the way onto and off the wiper, which changed on purpose (test_way_out_of_back_row)"""
    return script.replace(WIPE_IN, '').replace(WIPE_OUT, '')


def _as_before(scripts):
    """The sequences by hand were reworked on 2026-11-27, on purpose: they give the G-code state back (two more
    lines each), the load sets its target with M104 on the way and waits at the chute, the unload sets the nozzle
    back before the rollback. What must stay as it was with one unit is WHAT is sent: the same lines, apart from
    those. Their order is pinned down in test_arco_ams_motion. Since 2026-12-23 the way before and after the wipe
    differs, on purpose (test_way_out_of_back_row)."""
    return sorted(wipe_as_before(s) for s in split_change_opening(scripts)
                  if not KEPT_STATE.match(s) and not re.match(r'^M104 S\d+$', s))


class TestOneUnitUnchanged(unittest.TestCase):
    before = tmp = None

    @classmethod
    def setUpClass(cls):
        cls.before, cls.tmp = _load_before()

    @classmethod
    def tearDownClass(cls):
        sys.modules.pop('arco_ams_before', None)
        for name in [n for n in sys.modules if n.startswith('arco_ams_before.')]:
            sys.modules.pop(name, None)
        if cls.tmp:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_same_wire_console_and_gcode_as_before(self):
        if self.before is None:
            self.skipTest('git or commit %s not available' % BEFORE[:7])
        for name in SCENARIOS:
            with self.subTest(name):
                old, new = _run(self.before, name), _run(arco_ams, name)
                if name == 'paused_load':
                    # on purpose since 2026-11-27: a load in a paused print ends at rest (RD, M0) and says so,
                    # where it kept the work mode before (the slot turned red a minute later)
                    self.assertEqual(new[0][-2:], [(1, 'RD'), (1, 'M0')])
                    new = (new[0][:-2], [x for x in new[1] if 'the print is paused' not in x], new[2], new[3])
                    old = (old[0], [x for x in old[1] if 'the print is paused' not in x], old[2], old[3])
                self.assertEqual(new[0], old[0], 'tokens')
                self.assertEqual(new[1], old[1], 'console')
                self.assertEqual(_as_before(new[2]), _as_before(old[2]), 'G-code')
                self.assertEqual(new[3], old[3], 'error')

    def test_fixed_sequences(self):
        """the same without git: the token sequences the motion tests pin down"""
        want = {
            'load': ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'],
            'unload': ['MC', 'AP', 'B1'],
            'unload_all': ['MC', 'AP', 'CL'],
            'swap': ['MC', 'T4', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0',
                     'MC', 'H4', 'G4', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'],
            'cutter': ['MC', 'T1', 'AP'],
            'cutter_loaded': ['MC', 'AP', 'T3', 'AP'],
            'j': ['J3'],
        }
        for name, tokens in want.items():
            with self.subTest(name):
                order = _run(arco_ams, name)[0]
                self.assertEqual([t for _, t in order], tokens)
                self.assertEqual({u for u, _ in order}, {1})


if __name__ == '__main__':
    unittest.main()
