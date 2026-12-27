"""arco_ams stage "motion": the measured sequences, against fakes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import test_arco_ams as base                    # noqa: E402
from test_arco_ams import GcodeError, status_frame   # noqa: E402
import arco_ams                                 # noqa: E402
from arco_ams import link                       # noqa: E402

# AMS answers as measured 2026-11-06
REPLIES = {'MC': b'+MCM1:0,-1\n', 'MA': b'+MAM2:0,-1\n', 'AP': b'+P2A1AP:0,-1\n', 'CL': b'+P2A2CL:0,-1\n',
           'M0': b'+M0:0,-1\n', 'RD': b'+P1S0RD:0,-1\n'}
for _c in range(1, 5):
    for _t in 'TBHGJ':
        REPLIES['%s%d' % (_t, _c)] = ('%s%d:0' % (_t, _c)).encode()


class ReplyPort(base.FakePort):
    sent = None

    def write(self, data):
        n = base.FakePort.write(self, data)
        token = data[:n].decode()
        ReplyPort.sent.append(token)
        if token in REPLIES and not self.mute.get(token):
            self.rx.extend(REPLIES[token])
            if token[0] == 'B' or token == 'CL':
                self.rx.extend(status_frame())                # end-of-rollback frame (here: at once)
        return n


class Gcmd(base.FakeGcmd):
    def get_int(self, name, default=None, minval=None, maxval=None):
        v = self.params.get(name, default)
        return None if v is None else int(v)

    def get_float(self, name, default=None, minval=None, maxval=None, above=None, below=None):
        v = self.params.get(name, default)
        return None if v is None else float(v)


class MotionGcode(base.FakeGcode):
    def __init__(self):
        base.FakeGcode.__init__(self)
        self.scripts = []
        self.on_script = None
        self.locked = False                 # a G-code command (a macro) is running: gcode.get_mutex().test()

    def get_mutex(self):
        return self

    def test(self):
        return self.locked

    def run_script_from_command(self, script):
        self.scripts.append(script)
        if self.on_script:
            self.on_script(script)

    def run_script(self, script):
        self.scripts.append('[cb] ' + script)

    def respond_info(self, msg, log=True):
        self.out.append(msg)

    def run(self, name, **params):
        self.cmds[name](Gcmd(self, params))


class Toolhead(object):
    def __init__(self):
        self.homed = 'xyz'

    def wait_moves(self):
        pass

    def get_status(self, eventtime):
        return {'homed_axes': self.homed}


class PrintStats(object):
    def __init__(self):
        self.state = 'standby'

    def get_status(self, eventtime):
        return {'state': self.state}


class MotionPrinter(base.FakePrinter):
    def __init__(self, reactor, gcode, pins):
        base.FakePrinter.__init__(self, reactor, gcode, pins)
        self.toolhead, self.print_stats, self.macros = Toolhead(), PrintStats(), set()

    def lookup_object(self, name, default=KeyError):
        objs = {'gcode': self.gcode, 'pins': self.pins, 'toolhead': self.toolhead, 'print_stats': self.print_stats}
        if name in objs:
            return objs[name]
        if name.startswith('gcode_macro ') and name[12:] in self.macros:
            return object()
        if default is KeyError:
            raise KeyError(name)
        return default


class Status(object):
    def __init__(self, **kw):
        self.kw = kw

    def get_status(self, eventtime):
        return dict(self.kw)


class SaveVariables(object):
    def __init__(self):
        self.allVariables = {}


class Rig2Printer(MotionPrinter):
    def __init__(self, reactor, gcode, pins):
        MotionPrinter.__init__(self, reactor, gcode, pins)
        self.extra = {
            'gcode_move': Status(gcode_position=[150., 150., 0.6, 100.]),
            'extruder': Status(target=245.),
            'fan_generic cooling_fan': Status(speed=0.6),
            'output_pin fan_assist': Status(value=1.0),
            'gcode_macro GLOBAL_PARAM': Status(g_spitting_start_x=123., g_bottom_y=322., g_wipemouth_start_x=140.,
                                              g_extruder_temperature=220.),
            'save_variables': SaveVariables(),
        }

    def lookup_object(self, name, default=KeyError):
        if name in self.extra:
            return self.extra[name]
        return MotionPrinter.lookup_object(self, name, default)


class MotionRig(object):
    def __init__(self, cut_macro=True, arrive_after=3, values=None):
        self.reactor = base.FakeReactor()
        self.reactor.register_callback = lambda cb, waketime=0: cb(self.reactor.t)
        self.gcode = MotionGcode()
        self.adc = base.FakeAdc(True)
        self.pins = base.FakePins(self.adc)
        self.printer = Rig2Printer(self.reactor, self.gcode, self.pins)
        self.printer.toolhead.get_position = lambda: [280., 300., 5., 0.]
        if cut_macro:
            self.printer.macros.add('UNBOUND_AMS_CUT')
        cfg = dict(base.VENDOR_SECTION)
        cfg.update({'stage': 'motion'})
        cfg.update(values or {})
        self.config = base.FakeConfig(self.printer, cfg)
        self.ports, self.mute = [], {}
        ReplyPort.sent = self.sent = []
        self.catches = 0
        self.arrive_after = arrive_after
        self.on_cut = None

        def factory(reactor, path, unit, on_report, on_state):
            return link.SerialLink(reactor, path, unit=unit, on_report=on_report, on_state=on_state,
                                   opener=self.open_port, exists=lambda p: True)
        self.ams = arco_ams.ArcoAms(self.config, link_factory=factory)
        self.adc.cb([(0., 0.47)])                       # empty toolhead (high = empty)
        self.gcode.on_script = self.on_script

    def open_port(self, path, baud):
        p = ReplyPort(path, baud, frame=status_frame())
        p.mute = self.mute
        self.ports.append(p)
        return p

    def on_script(self, script):
        if 'G1 E5 F150' in script:                      # the "catch" push while the AMS feeds
            self.catches += 1
            if self.arrive_after is not None and self.catches >= self.arrive_after:
                self.adc.cb([(0., 0.21)])               # filament at the toolhead
        elif script.startswith('UNBOUND_AMS_CUT'):
            self.adc.cb([(0., 0.47)])                   # cut: the toolhead sensor clears
            if self.on_cut:
                self.on_cut()
        elif script == 'G28':
            self.printer.toolhead.homed = 'xyz'
        elif script.startswith('SAVE_VARIABLE'):
            kv = dict(p.split('=') for p in script.split()[1:])
            self.printer.extra['save_variables'].allVariables[kv['VARIABLE']] = float(kv['VALUE'])

    def wire(self):
        return [t for t in self.sent if t != 'AT+SB=0']

    def markers(self):
        return [o for o in self.gcode.out if o.startswith('+')]

    def cuts(self):
        return [s for s in self.gcode.scripts if s.startswith('UNBOUND_AMS_CUT')]

    def joined(self):
        return '\n'.join(self.gcode.scripts)


class TestManual(unittest.TestCase):
    def test_load(self):
        rig = MotionRig()
        rig.gcode.run('P1', T='2')
        # no J<n> (unanswered at idle); RD + M0 at the end: the AMS stops watching its buffer (else +PAUSE:7, red)
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual([m for m in rig.markers() if not m.startswith('+AMSCONNECT')],
                         ['+P1START:0,2', '+P1Tn:0,2', '+T:0,2', '+MSG:1,0,-1,2', '+T:1,2', '+P1Tn:1,2',
                          '+MSG:1,1,-1,2', '+P1END:0,2'])           # EBLOCKEND (+MSG:1,1) after the purge
        self.assertEqual(rig.catches, 3)
        self.assertEqual(rig.ams.get_status(0)['loaded'], 2)

    def test_load_purges_at_the_chute(self):
        # without the purge nothing drew the filament, the AMS fed on and turned the slot red (+PAUSE:7, test
        # printer 2026-11-16): the load now ends like a first load in a print -- chute, prime + first load, wipe
        rig = MotionRig()
        at_purge = []

        def watch(script):
            if script.startswith('G1 E140.00'):
                at_purge.append(list(rig.wire()))
            rig.on_script(script)
        rig.gcode.on_script = watch
        rig.gcode.run('P1', T='1')
        # the purge lies between EBLOCKCHECK and EBLOCKEND (sent back to back before it,
        # the slot turned red with +PAUSE:c, test printer 2026-11-16)
        self.assertEqual(at_purge, [['MC', 'T1', 'AT+EBLOCKCHECK']])
        self.assertEqual(rig.wire()[-3:], ['AT+EBLOCKEND', 'RD', 'M0'])
        j = rig.joined()
        self.assertIn('arco_ams: purge 140.0 mm', '\n'.join(rig.gcode.out))     # 60 prime + 80 first load
        self.assertIn('G1 E140.00 F250', j)
        feed, purge = j.index('G1 E5 F150'), j.index('G1 E140.00')
        self.assertLess(feed, purge)
        self.assertIn('+P1END:0,1', rig.gcode.out)

    def test_load_heats_to_the_given_temperature_and_remembers_it(self):
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        rig.gcode.run('P1', T='3', S='250')                     # display: PETG 240 + 10
        self.assertIn('M109 S250', rig.gcode.scripts)
        self.assertIn('SAVE_VARIABLE VARIABLE=arco_ams_temp3 VALUE=250', rig.gcode.scripts)
        self.assertTrue(any(s.startswith('M104 S0') for s in rig.gcode.scripts))   # back to the target before

    def test_unload_heats_like_the_load_of_that_slot(self):
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        rig.gcode.run('P1', T='2', S='260')
        rig.gcode.scripts[:] = []
        rig.gcode.run('P1', B='2')
        self.assertIn('M109 S260', rig.gcode.scripts)            # remembered for slot 2
        self.assertEqual(rig.gcode.scripts.count('M104 S0'), 1)
        self.assertEqual(rig.gcode.scripts[0], 'SAVE_GCODE_STATE NAME=arco_ams_unload')
        self.assertEqual(rig.gcode.scripts[-1], 'RESTORE_GCODE_STATE NAME=arco_ams_unload')

    def test_unload_sets_the_nozzle_back_before_the_rollback(self):
        """2026-11-27: the nozzle stayed at the unload temperature until the rollback was over (about 50 s, over
        the bed at the cutter). Now it goes back once the strand is out of the head, before B<n> is sent."""
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        rig.gcode.run('P1', T='2', S='260')
        rig.gcode.scripts[:] = []
        del rig.sent[:]
        seen, plain = [], rig.gcode.on_script

        def on_script(script):
            plain(script)
            if script == 'M104 S0':
                seen.append(list(rig.wire()))
        rig.gcode.on_script = on_script
        rig.gcode.run('P1', B='2')
        self.assertEqual(seen, [['MC', 'AP']])                    # after the cut and AP, before B2
        self.assertEqual(rig.wire(), ['MC', 'AP', 'B2'])

    def test_a_failed_unload_does_not_leave_the_nozzle_hot(self):
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        rig.gcode.run('P1', T='2', S='260')
        rig.gcode.scripts[:] = []
        rig.on_cut = lambda: rig.adc.cb([(0., 0.21)])            # the strand still hangs on the hotend piece
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', B='2')
        temps = [s for s in rig.gcode.scripts if s.startswith(('M104', 'M109'))]
        self.assertEqual((temps[0], temps[-1]), ('M109 S260', 'M104 S0'))
        self.assertIn('RESTORE_GCODE_STATE NAME=arco_ams_unload', rig.gcode.scripts)

    def test_load_times_out(self):
        rig = MotionRig(arrive_after=None)
        t0 = rig.reactor.t
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1')
        self.assertIn('+PAUSE:7,-1,1', rig.gcode.out)
        self.assertGreaterEqual(rig.reactor.t - t0, 120)         # 2 x wait_timeout: T is sent a second time
        self.assertEqual(rig.wire().count('T1'), 2)
        self.assertIsNone(rig.ams.motion.loaded)

    def test_second_t_after_a_slow_first_feed(self):
        rig = MotionRig(arrive_after=25)                        # 25 pushes x 3.3 s: beyond the first 60 s
        rig.gcode.run('P1', T='2')
        self.assertEqual(rig.wire().count('T2'), 2)
        self.assertIn('arco_ams: channel 2 not at the toolhead after 60 s - feeding again', rig.gcode.out)
        self.assertIn('+P1END:0,2', rig.gcode.out)

    def test_ams_error_during_the_feed_stops_at_once(self):
        rig = MotionRig(arrive_after=None)
        rig.ams.ensure_open()
        t0 = rig.reactor.t

        def chewed(script):
            if 'G1 E5 F150' in script:
                rig.ports[0].rx.extend(b'+PAUSE:d,2')        # the AMS gives up on slot 2
        rig.gcode.on_script = chewed
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='2')
        self.assertIn('+PAUSE:d', str(e.exception))
        self.assertIn('+PAUSE:d,-1,2', rig.gcode.out)
        self.assertLess(rig.reactor.t - t0, 10)                 # not 2 x 60 s

    def test_late_pause_for_the_previous_channel_is_ignored(self):
        rig = MotionRig()
        rig.ams.ensure_open()
        sent = []

        def late(script):
            if 'G1 E5 F150' in script and not sent:
                sent.append(1)
                rig.ports[0].rx.extend(b'+PAUSE:7,2')        # 60 s after channel 2 was loaded
            rig.on_script(script)
        rig.gcode.on_script = late
        rig.gcode.run('P1', T='1')
        self.assertIn('+P1END:0,1', rig.gcode.out)
        self.assertIn('arco_ams: +PAUSE:7 for channel 2 ignored while feeding channel 1', rig.gcode.out)

    def test_unload_cuts_at_the_back(self):
        rig = MotionRig()
        rig.printer.toolhead.homed = ''
        rig.gcode.run('P1', B='1')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'B1'])
        self.assertEqual(rig.gcode.scripts[0], 'G28')
        self.assertIn('G1 X312.00 Y260.00', rig.joined())        # 7 mm short of the lever, on the cutter line
        self.assertEqual(rig.cuts(), ['UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0'])
        self.assertNotIn('Y322', rig.joined().replace(' ', ''))   # never the back-right corner
        self.assertEqual([m for m in rig.markers() if not m.startswith('+AMSCONNECT')],
                         ['+P1START:0,1', '+P1Bn:0,1', '+Zero:0,1', '+Zero:1,1', '+Cut:0,1', '+Cut:1,1',
                          '+B:0,1', '+B:1,1', '+P1Bn:1,1', '+P1END:0,1'])
        self.assertNotIn('PRZ_', rig.joined())                   # no firmware macros

    def test_load_homes_first_when_unhomed(self):
        rig = MotionRig()
        rig.printer.toolhead.homed = ''
        rig.gcode.run('P1', T='1')
        self.assertEqual(rig.gcode.scripts[0], 'G28')
        self.assertEqual(rig.wire()[:2], ['MC', 'T1'])
        m = [x for x in rig.markers() if not x.startswith('+AMSCONNECT')]
        self.assertLess(m.index('+Zero:1,1'), m.index('+P1Tn:0,1'))   # homed before the feed starts

    def test_load_heats_on_the_way_and_waits_at_the_chute(self):
        """2026-11-27: the heat-up was waited for where the head stood (after a homing the middle of the bed); the
        nozzle dripped there and the catch pushes of the feed went onto the bed. Now: target set, to the chute,
        waited for there, then the feed. Still hot before the first push."""
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)               # cold after a restart
        rig.gcode.run('P1', T='1')
        s = rig.gcode.scripts
        self.assertEqual(s[:2], ['SAVE_GCODE_STATE NAME=arco_ams_load', 'M104 S230'])   # the printer's default + 10
        chute = next(i for i, x in enumerate(s) if x.startswith('G1 X') and x.count('G1 ') == 3)
        wait = s.index('M109 S230')
        push = next(i for i, x in enumerate(s) if 'G1 E5 F150' in x)
        self.assertLess(chute, wait)
        self.assertLess(wait, push)
        self.assertEqual(s[-1], 'RESTORE_GCODE_STATE NAME=arco_ams_load')    # the caller's modes come back
        self.assertIn('+P1END:0,1', rig.gcode.out)

    def test_a_failed_load_gives_the_gcode_state_back(self):
        rig = MotionRig(arrive_after=None)                              # the feed never arrives
        with self.assertRaises(GcodeError):
            rig.gcode.run('P1', T='1')
        self.assertEqual(rig.gcode.scripts[0], 'SAVE_GCODE_STATE NAME=arco_ams_load')
        # the state comes back, then the nozzle goes back to its target (idle_after_failure, 2026-11-27)
        self.assertEqual(rig.gcode.scripts[-2:], ['RESTORE_GCODE_STATE NAME=arco_ams_load', 'M104 S245'])

    def hop(self, top, z, zmax=None):
        rig = MotionRig()
        rig.ams.print_max_z = top
        rig.printer.extra['gcode_move'] = Status(position=[10., 20., z, 0.], gcode_position=[10., 20., z, 0.])
        if zmax is not None:
            plain = rig.ams.motion.status
            rig.ams.motion.status = lambda name: ({'homed_axes': 'xyz', 'axis_maximum': [300., 300., zmax, 0.]}
                                                  if name == 'toolhead' else plain(name))
        rig.ams.motion.hop_up()
        return rig.gcode.scripts[-1]

    def test_the_hop_clears_the_highest_part_of_the_print(self):
        """2026-11-27: printing object by object, a finished object stands higher than the layer being printed;
        the hop of a colour change was 1 mm above the nozzle and the way to the cutter could lead across it"""
        self.assertEqual(self.hop(0., 30.), 'G91\nG1 Z1.00 F600\nG90')        # no print: the plain hop
        self.assertEqual(self.hop(80., 30.), 'G91\nG1 Z51.00 F600\nG90')      # 1 mm above the 80 mm object
        self.assertEqual(self.hop(42.4, 42.4), 'G91\nG1 Z1.00 F600\nG90')     # layer by layer: as before
        self.assertEqual(self.hop(42.4, 42.8), 'G91\nG1 Z1.00 F600\nG90')     # on the slicer's own z hop
        self.assertEqual(self.hop(80., 30., zmax=60.), 'G91\nG1 Z29.50 F600\nG90')   # never past the Z travel
        self.assertEqual(self.hop(0., 59.9, zmax=60.), 'G91\nG1 Z0.00 F600\nG90')

    def test_unload_waits_for_the_rollback_to_finish(self):
        rig = MotionRig()
        rig.gcode.run('P1', B='1')
        self.assertTrue(any(o.startswith('arco_ams: rollback of channel 1 finished') for o in rig.gcode.out))
        self.assertIsNone(rig.ams.motion.ams_moving)

    def test_unload_all(self):
        rig = MotionRig()
        rig.ams.motion.loaded = 2
        rig.gcode.run('P2', A='2')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'CL'])
        self.assertIn('+P2A2:0,2', rig.gcode.out)
        self.assertIn('+P2A2:1,2', rig.gcode.out)

    def test_no_cutter_macro_refuses_before_moving_filament(self):
        rig = MotionRig(cut_macro=False)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', B='1')
        self.assertIn('UNBOUND_AMS_CUT', str(e.exception))
        self.assertNotIn('B1', rig.wire())
        self.assertNotIn('AP', rig.wire())

    def test_cutter_check(self):
        rig = MotionRig()
        rig.gcode.run('P11', T='1')
        self.assertEqual(rig.wire(), ['MC', 'T1', 'AP'])
        self.assertEqual(len(rig.cuts()), 1)
        self.assertEqual(rig.gcode.out[-1], '+P11:1,1')
        self.assertIsNone(rig.ams.motion.loaded)

    def test_cutter_check_with_filament_loaded_cuts_that_first(self):
        rig = MotionRig()
        rig.adc.cb([(0., 0.21)])
        rig.ams.motion.loaded = 2
        rig.gcode.run('P11', T='1')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'T1', 'AP'])
        self.assertEqual(len(rig.cuts()), 2)

    def test_cutter_check_first_cut_must_clear_before_loading(self):
        # test printer 2026-11-07: the sensor was still covered after the first cut; the check went on and cut again
        rig = MotionRig()
        rig.adc.cb([(0., 0.21)])
        rig.ams.motion.loaded = 2
        rig.on_cut = lambda: rig.adc.cb([(0., 0.21)])
        with self.assertRaises(GcodeError):
            rig.gcode.run('P11', T='1')
        self.assertEqual(rig.wire(), ['MC', 'AP', 'RD', 'M0'])   # stopped before T1, then the AMS to rest
        self.assertIn('+PAUSE:8,2,1', rig.gcode.out)

    def test_cutter_check_fails_when_the_sensor_stays_covered(self):
        rig = MotionRig()
        rig.on_cut = lambda: rig.adc.cb([(0., 0.21)])           # the blade did not sever it
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P11', T='1')
        self.assertIn('+PAUSE:8,1,1', rig.gcode.out)
        self.assertIn('check the cutter', str(e.exception))

    def test_unanswered_token(self):
        rig = MotionRig()
        rig.mute['MC'] = True
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('P1', T='1')
        self.assertIn('did not answer MC', str(e.exception))

    def test_modes(self):
        rig = MotionRig()
        rig.gcode.run('P0', M='1')
        rig.gcode.run('P0', M='3')                              # runout mode: host only
        rig.gcode.run('P2', A='1')
        self.assertEqual(rig.wire(), ['MC', 'AP'])
        rig.gcode.run('P2', S='0')                              # meaning not known yet: said, not raised
        self.assertTrue(any('not known yet - ignored' in o for o in rig.gcode.out))
        self.assertEqual(rig.wire(), ['MC', 'AP'])

    def test_extrude_with_the_ams_feeding(self):
        """2026-11-21: 100 mm from the display's filament page, the AMS feeding like in the load's purge"""
        rig = MotionRig()
        rig.gcode.run('P1', T='2')
        del rig.sent[:]
        at_extrude = []

        def watch(script):
            if script.startswith('M83\nG1 E100.00'):
                at_extrude.append(list(rig.wire()))
            rig.on_script(script)
        rig.gcode.on_script = watch
        rig.gcode.run('ARCO_AMS_EXTRUDE', E='100')
        # T2 although the filament is in the head: with MC + EBLOCKCHECK alone the AMS fed nothing, with T<n> in
        # front it fed along (test printer, 2026-11-22); why is not known
        self.assertEqual(at_extrude, [['MC', 'T2', 'AT+EBLOCKCHECK']])  # the extrusion inside the feeding phase
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual(rig.catches, 3)                                # no catch pushes: the sensor was covered
        self.assertIn('M83\nG1 E100.00 F300', rig.gcode.scripts)
        self.assertIn('arco_ams: extrude 100.0 mm, slot 2 feeding', rig.gcode.out)
        self.assertFalse(rig.ams.motion.busy)

    def test_extrude_ends_the_feeding_also_when_it_fails(self):
        rig = MotionRig()
        rig.gcode.run('P1', T='1')
        del rig.sent[:]

        def cold(script):
            if script.startswith('M83\nG1 E'):
                raise GcodeError('Extrude below minimum temp')
            rig.on_script(script)
        rig.gcode.on_script = cold
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='50')
        self.assertEqual(rig.wire()[-3:], ['AT+EBLOCKEND', 'RD', 'M0'])   # the AMS does not keep watching its buffer
        self.assertFalse(rig.ams.motion.busy)

    def test_extrude_refuses_without_a_known_slot_or_filament(self):
        rig = MotionRig()
        with self.assertRaises(GcodeError) as e:                    # nothing loaded through the AMS
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')
        self.assertIn('load it on the AMS page', str(e.exception))
        rig.gcode.run('P1', T='3')
        rig.adc.cb([(0., 0.47)])                                    # the toolhead sensor sees nothing
        del rig.sent[:]
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')
        self.assertIn('no filament at the toolhead sensor', str(e.exception))
        rig.adc.cb([(0., 0.21)])
        rig.printer.extra['extruder'] = Status(target=0., temperature=25.)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')
        self.assertIn('heat it to 170 C first', str(e.exception))
        self.assertEqual(rig.wire(), [])                            # the AMS was never touched
        rig.printer.extra['extruder'] = Status(target=220., temperature=220.)
        rig.printer.print_stats.state = 'printing'
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_EXTRUDE', E='10')

    def test_feed_for_a_macro(self):
        """2026-11-23: a test pattern printed by a macro got one and a half fields out of the slack in the tube,
        the second run nothing -- the work mode alone (MA) does not make the AMS feed. ARCO_AMS_FEED opens what
        ARCO_AMS_EXTRUDE opens and leaves it open while the macro prints"""
        rig = MotionRig()
        rig.gcode.run('P1', T='4')
        del rig.sent[:]
        catches = rig.catches
        rig.gcode.locked = True                                     # the macro is running
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK'])
        self.assertEqual(rig.catches, catches)                      # the sensor is covered: nothing is pushed
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 4)
        self.assertIn('arco_ams: slot 4 feeding until ARCO_AMS_FEED ENABLE=0', rig.gcode.out)
        self.assertFalse(rig.ams.motion.busy)
        for _ in range(12):                                         # a minute of printing: left alone
            rig.reactor.pause(rig.reactor.t + 5.5)
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK'])
        self.assertNotIn('[cb] ARCO_AMS_FEED ENABLE=0', rig.gcode.scripts)
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 0)
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')                  # a clean-up that asks twice
        self.assertEqual(len(rig.wire()), 6)
        self.assertTrue(any('nothing to end' in o for o in rig.gcode.out))
        self.assertFalse(rig.ams.motion.busy)

    def test_purge_inside_the_feeding(self):
        """2026-11-23: the Z offset test heats over the chute and purges there before its prime line"""
        rig = MotionRig()
        rig.gcode.run('P1', T='4')
        del rig.sent[:]
        rig.gcode.locked = True
        with self.assertRaises(GcodeError) as e:                    # unfed it would pull against the AMS
            rig.gcode.run('ARCO_AMS_PURGE', LENGTH='30')
        self.assertIn('ARCO_AMS_FEED ENABLE=1 first', str(e.exception))
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        start = len(rig.gcode.scripts)
        rig.gcode.run('ARCO_AMS_PURGE', LENGTH='30', TEMP='240')
        scripts = rig.gcode.scripts[start:]
        pos, _ = rig.ams.motion.positions()
        at_chute = scripts.index('G1 X%.2f Y%.2f F4000' % (pos['purge_x'], pos['purge_y']))
        heat = scripts.index('M109 S240')
        self.assertLess(heat, at_chute)                             # heated at the chute, the ooze falls in there
        self.assertTrue(any(s.startswith('G1 E30.00 F') for s in scripts[heat:]))
        self.assertTrue(any('G1 X%.2f Y%.2f F8000' % (pos['wipe_x'], pos['purge_y']) in s for s in scripts))  # wiped
        self.assertIn('arco_ams: purge 30.0 mm at the chute, slot 4 feeding', rig.gcode.out)
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK'])  # the phase stays open for the macro
        self.assertFalse(rig.ams.motion.busy)
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')

    def test_feed_waits_for_the_nozzle_before_it_opens_the_phase(self):
        """test printer, 2026-11-27 23:57: the phase was opened, then the nozzle heated for 39 s with nothing
        drawn -- +PAUSE:c after 21 s, and the test printed three and a half fields out of the slack"""
        rig = MotionRig()
        rig.gcode.run('P1', T='4')
        del rig.sent[:]
        rig.gcode.locked = True
        start = len(rig.gcode.scripts)
        sent = []

        def spy(script):
            if script.startswith('M109'):
                sent.append(list(rig.wire()))               # what had gone to the AMS when the wait began
            rig.on_script(script)
        rig.gcode.on_script = spy
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1', TEMP='240')
        scripts = rig.gcode.scripts[start:]
        pos, _ = rig.ams.motion.positions()
        onto = 'G1 X%.2f Y%.2f F' % (pos['purge_x'], pos['purge_y'])
        at_chute = [i for i, x in enumerate(scripts) if onto in x][0]
        self.assertLess(at_chute, scripts.index('M109 S240'))       # heated at the chute
        self.assertEqual(sent, [[]])                                # ... with nothing said to the AMS yet
        self.assertEqual(rig.wire(), ['MC', 'T4', 'AT+EBLOCKCHECK'])
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 4)
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')

    def test_a_pause_from_the_ams_while_it_feeds_for_a_macro_is_said(self):
        rig = MotionRig()
        rig.gcode.run('P1', T='4')
        rig.gcode.locked = True
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feed_lost'], '')
        rig.ports[0].rx.extend(b'+PAUSE:c,4')
        rig.reactor.pause(rig.reactor.t + 2.)
        st = rig.ams.get_status(rig.reactor.t)
        self.assertEqual(st['feed_lost'], 'c')
        self.assertEqual((st['fail_key'], st['fail_cmd']), ('ams_pause', 'ARCO_AMS_FEED'))
        self.assertTrue(any('while it feeds slot 4 for a macro' in o for o in rig.gcode.out))
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)           # no print to pause
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')                  # the next feeding starts clean
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feed_lost'], '')
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')

    def test_feed_primed_closes_the_phase_and_keeps_feeding(self):
        # the way a print is fed after a colour change: EBLOCKEND once filament has been drawn, RD + M0 at the end
        rig = MotionRig()
        rig.gcode.run('P1', T='2')
        del rig.sent[:]
        rig.gcode.locked = True
        rig.gcode.run('ARCO_AMS_FEED', PRIMED='1')                  # nothing open yet
        self.assertEqual(rig.wire(), [])
        self.assertTrue(any('PRIMED=1 ignored' in o for o in rig.gcode.out))
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        rig.gcode.run('ARCO_AMS_FEED', PRIMED='1')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 2)
        rig.gcode.run('ARCO_AMS_FEED', PRIMED='1')                  # once is enough
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])

    def test_feed_ends_by_itself_when_the_macro_is_gone(self):
        # a macro that stops with an error never reaches ENABLE=0; left feeding, the AMS turns the slot red (+PAUSE:7)
        rig = MotionRig()
        rig.gcode.run('P1', T='1')
        del rig.sent[:]
        rig.gcode.locked = True
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        rig.gcode.locked = False                                    # the macro is gone, the printer idle
        t0 = rig.reactor.t
        rig.reactor.pause(t0 + 6.)                                  # first look
        self.assertNotIn('[cb] ARCO_AMS_FEED ENABLE=0', rig.gcode.scripts)
        rig.reactor.pause(t0 + 12.)                                 # second look
        self.assertIn('[cb] ARCO_AMS_FEED ENABLE=0', rig.gcode.scripts)
        self.assertTrue(any('ended without ARCO_AMS_FEED ENABLE=0' in o for o in rig.gcode.out))
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='0')                  # what the callback runs
        self.assertEqual(rig.wire(), ['MC', 'T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        n = len(rig.gcode.scripts)
        rig.reactor.pause(rig.reactor.t + 30.)
        self.assertEqual(len(rig.gcode.scripts), n)                 # and then it is quiet

    def test_feed_steps_back_when_a_print_job_starts(self):
        rig = MotionRig()
        rig.gcode.run('P1', T='1')
        del rig.sent[:]
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        rig.printer.print_stats.state = 'printing'                  # its start G-code sets the work mode itself
        rig.reactor.pause(rig.reactor.t + 6.)
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 0)
        self.assertEqual(rig.wire(), ['MC', 'T1', 'AT+EBLOCKCHECK'])
        self.assertNotIn('[cb] ARCO_AMS_FEED ENABLE=0', rig.gcode.scripts)

    def test_feed_refuses(self):
        rig = MotionRig()
        with self.assertRaises(GcodeError) as e:                    # neither ENABLE nor PRIMED
            rig.gcode.run('ARCO_AMS_FEED')
        self.assertIn('needs ENABLE=1, ENABLE=0 or PRIMED=1', str(e.exception))
        with self.assertRaises(GcodeError) as e:                    # nothing loaded through the AMS
            rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assertIn('load it on the AMS page', str(e.exception))
        rig.gcode.run('P1', T='3')
        rig.adc.cb([(0., 0.47)])                                    # the toolhead sensor sees nothing
        del rig.sent[:]
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assertIn('no filament at the toolhead sensor', str(e.exception))
        self.assertEqual(rig.wire(), [])                            # the AMS was never touched
        self.assertEqual(rig.ams.get_status(rig.reactor.t)['feeding'], 0)
        rig.adc.cb([(0., 0.21)])
        rig.printer.print_stats.state = 'printing'
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        self.assertIn('not for a running print', str(e.exception))
        rig.printer.print_stats.state = 'standby'
        rig.gcode.locked = True
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')
        rig.gcode.run('ARCO_AMS_FEED', ENABLE='1')                  # twice: said, nothing more on the wire
        self.assertEqual(rig.wire(), ['MC', 'T3', 'AT+EBLOCKCHECK'])
        self.assertTrue(any('slot 3 is feeding already' in o for o in rig.gcode.out))
        self.assertFalse(rig.ams.motion.busy)

    def test_load_of_another_slot_is_the_change(self):
        """2026-11-23: slot 4 in the head, Load on slot 2 -> cut, back into the buffer, feed, purge"""
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        rig.gcode.run('P1', T='4', S='250')
        del rig.sent[:]
        rig.gcode.scripts[:] = []
        rig.gcode.run('P1', T='2', S='230')
        self.assertEqual(rig.wire(), ['MC', 'H4', 'G4', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertNotIn('B4', rig.wire())                          # not rolled back onto the spool
        j = rig.joined()
        self.assertLess(j.index('M109 S250'), j.index('G1 E-2 F1800'))   # hot for both before the first retract
        self.assertEqual(rig.cuts(), ['UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0'])
        self.assertIn('arco_ams: slot 4 -> 2 at 250 C (the change of a print, at idle)', rig.gcode.out)
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertEqual(rig.gcode.scripts[-2:], ['M104 S0', 'SAVE_VARIABLE VARIABLE=arco_ams_temp2 VALUE=230'])
        # back to the target before (the change itself returns to the one it found, the hot one)
        self.assertIn('+P1END:0,2', rig.gcode.out)
        self.assertFalse(rig.ams.motion.busy)

    def test_load_in_a_paused_print_rests_the_ams_until_the_resume(self):
        """field report, 2026-11-26: after a failed change / a clog the way out is a load by hand in the pause.
        The AMS kept its work mode for the resume then -- and a minute later it reported +PAUSE:7 and turned the
        slot red, because a paused print draws nothing (test printer, 2026-11-27). Now it rests like after a load
        at idle, and RESUME gives the work mode back (TestRefeedOnResume)"""
        rig = MotionRig()
        rig.printer.print_stats.state = 'paused'
        rig.ams.watch.mode = 1
        rig.gcode.run('P1', T='2', S='230')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND', 'RD', 'M0'])
        self.assertIn('arco_ams: the print is paused - the AMS rests until RESUME gives it the work mode back',
                      rig.gcode.out)
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertTrue(rig.ams.motion.work_mode_due)
        rig = MotionRig()
        rig.printer.print_stats.state = 'paused'
        rig.ams.watch.mode = 2                                    # single colour with refill: its own mode
        rig.gcode.run('P1', T='1', S='230')
        self.assertEqual(rig.wire()[0], 'MA')
        self.assertEqual(rig.wire()[-2:], ['RD', 'M0'])
        rig = MotionRig()                                         # at idle nothing is owed
        rig.gcode.run('P1', T='1', S='230')
        self.assertFalse(rig.ams.motion.work_mode_due)

    def test_park_into_the_buffer(self):
        """2026-11-23: only steps 1-3 of a change -- cut, G<n> into the buffer, the rest into the chute"""
        rig = MotionRig()
        rig.printer.extra['extruder'] = Status(target=0.)
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_PARK')
        self.assertIn('nothing to park', str(e.exception))
        rig.gcode.run('P1', T='3', S='240')
        del rig.sent[:]
        rig.gcode.scripts[:] = []
        rig.gcode.run('ARCO_AMS_PARK')
        self.assertEqual(rig.wire(), ['MC', 'H3', 'G3', 'RD', 'M0'])
        j = rig.joined()
        self.assertIn('M109 S240', j)                               # the slot's remembered temperature
        self.assertEqual(rig.cuts(), ['UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0'])
        self.assertLess(j.index('UNBOUND_AMS_CUT'), j.index('G1 E20.00 F250'))   # the cut piece into the chute
        self.assertIn('G1 X140.00 Y322.00 F8000', j)                # wiped
        self.assertIsNone(rig.ams.motion.loaded)
        self.assertTrue(rig.gcode.scripts[-2].startswith('M104 S0\n'))   # the target and the fans from before
        self.assertEqual(rig.gcode.scripts[-1], 'RESTORE_GCODE_STATE NAME=arco_ams_park')
        self.assertFalse(rig.ams.motion.busy)
        rig.gcode.run('P1', T='1')                                  # the next load starts as a plain load
        self.assertEqual(rig.ams.motion.loaded, 1)

    def test_end_of_print(self):
        rig = MotionRig()
        rig.gcode.run('P2', A='7')                              # PRINT_END
        self.assertEqual(rig.wire(), ['RD', 'M0'])
        self.assertEqual(rig.cuts(), [])                         # no cut, no travel


class TestColourChange(unittest.TestCase):
    def test_change_in_print(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.gcode.run('P10', S='2')
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='78.7', TEMP='220')
        rig.gcode.run('T1')                                     # tool 1 = channel 2
        self.assertEqual(rig.wire(), ['H1', 'G1', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        j = rig.joined()
        self.assertNotIn('PG1', j)                              # none of the firmware's PG macros
        self.assertIn('M104 S240', j)                           # heats for the purge (+20) while it cuts ...
        self.assertIn('M109 S240', j)                           # ... and is hot before it extrudes
        self.assertLess(j.index('M104 S240'), j.index('UNBOUND_AMS_CUT'))
        self.assertEqual(rig.cuts(), ['UNBOUND_AMS_CUT X=319.00 Y=260.00 LIFT=0'])
        self.assertIn('G1 X140.00 Y295.00 F12000\nG1 X138.00 Y322.00 F12000\nG1 X123.00 Y322.00 F12000', j)  # via the waiting point
        # purge kick (ends right of the chute), then straight right onto the wiper
        self.assertIn('G1 X138.00 F12000\nG1 X123.00 F4000\nG1 X138.00 F12000', j)
        self.assertNotIn('G1 X140.00 Y295.00 F8000', j)
        wipe = j[j.rindex('G1 X140.00 Y322.00 F8000'):]
        self.assertTrue(wipe.startswith('G1 X140.00 Y322.00 F8000\nG1 X200.00 F8000'))
        self.assertEqual(wipe.count('G1 X200.00 F8000'), 4)               # 4 strokes out ...
        self.assertEqual(wipe.count('G1 X140.00 F8000'), 3)               # ... 3 back, it leaves on the right
        self.assertIn('arco_ams: purge 138.7 mm (prime 60 + flush 78.7)', rig.gcode.out)
        self.assertIn('G1 E138.70 F250', j)                     # ONE portion
        self.assertEqual(j.count('G4 P5000'), 1)                # ONE cooling
        self.assertIn('M104 S220', j)                           # back to the incoming filament's temperature
        self.assertIn('M106 S153\nM106 P2 S255', j)             # fans as they were (0.6 / 1.0)
        self.assertIn('G1 X150.000 Y150.000 F12000\nG1 Z0.600 F600', j)   # back over the part, then down
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertIsNone(rig.ams.motion.next_flush)            # consumed

    def test_loaded_slot_with_an_empty_head_loads_again(self):
        """field report, 2026-11-25: slot 1 ran out, the print was cancelled, the next print's T0 met loaded == 1
        and sent nothing -- the empty-start check stopped it after 90 s. Now it loads like a first load."""
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1                                 # the toolhead sensor reads empty (0.47)
        rig.gcode.run('T0')
        self.assertEqual(rig.wire(), ['T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # no H/G: nothing to pull back
        self.assertEqual(rig.cuts(), [])
        self.assertIn('arco_ams: slot 1 counts as loaded but the toolhead is empty - loading it again', rig.gcode.out)
        self.assertTrue(any('first load' in o for o in rig.gcode.out))
        self.assertEqual(rig.ams.motion.loaded, 1)
        del rig.sent[:]
        rig.gcode.run('T0')                                       # now the head has it: nothing to do
        self.assertEqual(rig.wire(), [])

    def test_tool_map_from_the_display(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.gcode.run('ARCO_AMS_MAP', RESET='1', T0='3', T1='1')
        self.assertEqual(rig.ams.get_status(0)['tool_map'], {'0': 3, '1': 1})
        rig.gcode.run('T0')                                     # mapped: tool 0 -> channel 3
        self.assertEqual(rig.ams.motion.loaded, 3)
        rig.gcode.run('ARCO_AMS_MAP', RESET='1')
        self.assertEqual(rig.ams.get_status(0)['tool_map'], {})

    def test_purge_temperature_is_capped(self):
        rig = MotionRig()
        rig.ams.motion.loaded = 1
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='245')
        rig.gcode.run('T1')
        self.assertIn('M109 S250', rig.joined())                # 245 + 20 capped at 250
        self.assertIn('M104 S245', rig.joined())

    def test_failed_cut_stops_the_change_before_the_feed(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.adc.cb([(0., 0.21)])
        rig.ams.motion.loaded = 1
        rig.on_cut = lambda: rig.adc.cb([(0., 0.21)])           # strand still hangs on the hotend piece
        rig.gcode.run('T1')
        self.assertIn('+PAUSE:8,1,1', rig.gcode.out)
        self.assertNotIn('T2', rig.wire())                      # no feed against a stuck strand
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')

    def test_bucket_fallback_without_prepare(self):
        rig = MotionRig()
        rig.ams.motion.loaded = 1
        rig.gcode.run('P10', S='1')
        rig.gcode.run('T1')
        self.assertIn('arco_ams: purge 170.0 mm (prime 60 + flush 110.0)', rig.gcode.out)
        self.assertEqual(rig.joined().count('G4 P5000'), 2)     # 170 mm > 140 mm: two portions of 85

    def test_first_load_has_nothing_to_cut(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('T0')
        self.assertEqual(rig.wire(), ['T1', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(rig.cuts(), [])
        self.assertIn('+MSG:1,0,-1,1', rig.gcode.out)
        self.assertIn('arco_ams: purge 140.0 mm (prime 60 + first load 80.0)', rig.gcode.out)

    def test_unknown_filament_in_the_head_refuses(self):
        rig = MotionRig()
        rig.adc.cb([(0., 0.21)])                                # filament there, but no channel known
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('T0')
        # (2026-12-01) P1 B<n> refuses an unknown slot itself now: unload by hand / all, or name the slot
        self.assertIn('ARCO_AMS_SET_LOADED SLOT=<n>', str(e.exception))
        self.assertEqual(rig.wire(), [])                         # nothing cut, nothing fed
        self.assertEqual([s for s in rig.gcode.scripts if s.startswith(('G1', 'G91', 'SAVE_GCODE'))], [])

    def test_loaded_channel_is_kept_across_a_restart(self):
        rig = MotionRig()
        rig.gcode.run('P1', T='1')
        self.assertEqual(rig.printer.extra['save_variables'].allVariables['arco_ams_loaded'], 1.)
        rig.ams.motion._loaded = None                           # a restart forgets ...
        rig.printer.send_event('klippy:ready')                  # ... and klippy:ready reads it back
        self.assertEqual(rig.ams.motion.loaded, 1)
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T1')                                     # so the change retracts channel 1 properly
        self.assertIn('G1', rig.wire())

    def test_silent_h_is_tolerated(self):
        rig = MotionRig()
        rig.mute['H1'] = True                                   # as seen at idle on the test printer
        rig.ams.motion.loaded = 1
        rig.gcode.run('ARCO_AMS_PREPARE', FLUSH='20', TEMP='220')
        rig.gcode.run('T1')
        self.assertIn('arco_ams: no answer to H1 - going on (the retract G1 must answer)', rig.gcode.out)
        self.assertEqual(rig.ams.motion.loaded, 2)

    def test_silent_g_stops_the_change(self):
        rig = MotionRig()
        rig.mute['G1'] = True
        rig.ams.motion.loaded = 1
        with self.assertRaises(GcodeError):
            rig.gcode.run('T1')
        self.assertNotIn('T2', rig.wire())

    def test_status_lists_the_replies(self):
        rig = MotionRig()
        rig.gcode.run('P0', M='1')
        rig.gcode.run('ARCO_AMS_STATUS')
        self.assertIn('reply #1 +MCM1:0,-1', rig.gcode.out[-1])

    def test_same_tool_is_a_no_op(self):
        rig = MotionRig()
        rig.ams.motion.loaded = 1
        rig.adc.cb([(0., 0.21)])                    # its filament is in the head (empty head: loaded again, above)
        rig.gcode.run('T0')
        self.assertEqual(rig.wire(), [])

    def test_end_of_print_with_a_silent_ams_does_not_pause(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.ensure_open()
        rig.mute['RD'] = True                                   # the AMS does not answer
        rig.gcode.run('P2', A='7')
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertTrue(any('end of print not acknowledged' in o for o in rig.gcode.out))
        self.assertFalse(rig.ams.motion.busy)

    def test_standalone_print_ignores_t0(self):
        # Orca sends T0 after UNBOUND_PRINT_START MULTI=0; without an AMS that used to pause every print
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.gcode.run('P0', M='3')
        rig.gcode.run('T0')
        self.assertEqual(rig.wire(), [])
        self.assertNotIn('PAUSE', rig.gcode.scripts)
        self.assertFalse(rig.ams.motion.busy)

    def test_failure_in_print_pauses_instead_of_aborting(self):
        rig = MotionRig(arrive_after=None)
        rig.printer.print_stats.state = 'printing'
        rig.ams.motion.loaded = 1
        rig.gcode.run('T1')                                     # no GcodeError: the print must survive
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertIn('+PAUSE:7,-1,2', rig.gcode.out)
        self.assertFalse(rig.ams.motion.busy)

    def test_ams_pause_outside_a_sequence(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.ams.ensure_open()
        rig.ports[0].rx.extend(b'+PAUSE:7,1')
        rig.reactor.pause(rig.reactor.t + 0.2)                  # idle flush ends the unterminated reply
        self.assertIn('+PAUSE:7,-1,1', rig.gcode.out)
        self.assertEqual(rig.ams.ams_pause, (7, 1))
        self.assertIn('[cb] PAUSE', rig.gcode.scripts)


class TestTooWarm(unittest.TestCase):
    """the AMS does not print above 45 °C (the dryer's heat): at the print start MC goes unanswered, then the AMS
    pushes +PAUSE:f,0 (test printer, 2026-11-19); arco_ams waits, tries MC again and resumes by itself"""

    def start(self):
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        rig.mute['MC'] = True
        rig.gcode.run('P0', M='1')                               # the print start: no answer -> pause
        self.assertEqual(rig.gcode.scripts[-1], 'PAUSE')
        self.assertEqual(rig.ams.mode_pending, 'MC')
        rig.printer.print_stats.state = 'paused'
        rig.gcode.run('P2', A='1')                               # the rest of the start macro still runs
        rig.ports[0].rx.extend(b'+PAUSE:f,0')
        rig.reactor.pause(rig.reactor.t + 0.2)
        return rig

    def test_waits_and_resumes_once_the_ams_takes_the_mode(self):
        rig = self.start()
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['hot'])
        self.assertTrue(any('above 45 °C' in o for o in rig.gcode.out), rig.gcode.out)
        self.assertNotIn('[cb] PAUSE', rig.gcode.scripts)        # already paused: no second PAUSE
        del rig.sent[:]
        rig.gcode.run('_UNBOUND_AMS_COOL_CHECK')                 # still warm: no answer, still waiting
        self.assertEqual(rig.wire(), ['MC'])
        self.assertNotIn('RESUME', rig.gcode.scripts)
        self.assertTrue(rig.ams.get_status(rig.reactor.t)['hot'])
        rig.mute['MC'] = False                                   # cooled down
        del rig.sent[:]
        rig.gcode.run('_UNBOUND_AMS_COOL_CHECK')
        self.assertEqual(rig.wire(), ['MC', 'AP'])               # the mode, then P2 A1 as at the print start
        self.assertEqual(rig.gcode.scripts[-1], 'RESUME')
        self.assertFalse(rig.ams.get_status(rig.reactor.t)['hot'])
        self.assertIsNone(rig.ams.mode_pending)
        self.assertFalse(rig.ams.motion.busy)

    def test_the_timer_asks_for_the_check(self):
        rig = self.start()
        t0 = rig.reactor.t
        rig.reactor.pause(t0 + 59.)
        self.assertNotIn('[cb] _UNBOUND_AMS_COOL_CHECK', rig.gcode.scripts)
        rig.reactor.pause(t0 + 61.)
        self.assertIn('[cb] _UNBOUND_AMS_COOL_CHECK', rig.gcode.scripts)

    def test_a_cancelled_print_ends_the_wait(self):
        rig = self.start()
        rig.printer.print_stats.state = 'cancelled'
        del rig.sent[:]
        rig.gcode.run('_UNBOUND_AMS_COOL_CHECK')
        self.assertEqual(rig.wire(), [])
        self.assertNotIn('RESUME', rig.gcode.scripts)
        self.assertFalse(rig.ams.get_status(rig.reactor.t)['hot'])

    def test_no_wait_outside_a_print(self):
        rig = MotionRig()
        rig.ams.ensure_open()
        rig.ports[0].rx.extend(b'+PAUSE:e,0')
        rig.reactor.pause(rig.reactor.t + 0.2)
        self.assertFalse(rig.ams.get_status(rig.reactor.t)['hot'])


class TestPositions(unittest.TestCase):
    def test_defaults_come_from_the_config(self):
        rig = MotionRig()
        pos, src = rig.ams.motion.positions()
        self.assertEqual((pos['cut_x'], pos['cut_y'], pos['purge_x'], pos['purge_y'], pos['wipe_x']),
                         (319., 260., 123., 322., 140.))
        self.assertEqual((src['cut_x'], src['cut_y'], src['purge_x']), ('config', 'config', 'config'))

    def test_set_from_the_head_and_saved(self):
        rig = MotionRig()
        rig.gcode.run('ARCO_AMS_SET_CUT')                       # head at X 280 -> the lever
        rig.gcode.run('ARCO_AMS_SET_PURGE', X='125.5', Y='323')
        pos, src = rig.ams.motion.positions()
        self.assertEqual((pos['cut_x'], pos['purge_x'], pos['purge_y']), (280., 125.5, 323.))
        self.assertEqual((src['cut_x'], src['purge_x']), ('saved', 'saved'))
        self.assertEqual(pos['cut_y'], 260.)                    # the cut stays on its own line

    def test_implausible_positions_are_refused(self):
        rig = MotionRig()
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_CUT', X='150')          # not at the right end of X
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_PURGE', X='120', Y='200')   # not at the back

    def test_goto(self):
        rig = MotionRig()
        rig.gcode.run('ARCO_AMS_GOTO', WHAT='cut')
        self.assertIn('G1 X312.00 Y260.00 F3000', rig.joined())   # slowly; head starts at Y300 -> via the wait point
        self.assertIn('G1 X140.00 Y295.00 F3000', rig.joined())
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_SET_CUT', X='319', Y='322')   # the corner that has no room
        rig.printer.toolhead.homed = ''
        with self.assertRaises(GcodeError):
            rig.gcode.run('ARCO_AMS_GOTO', WHAT='purge')

    def test_goto_leaves_the_chute_to_the_right_first(self):      # 2026-12-26
        for x, first in ((123., 'G1 X138.00 F3000\n'), (118., 'G1 X138.00 F3000\n'), (140., ''), (60., '')):
            for what in ('wait', 'cut'):
                rig = MotionRig()
                rig.printer.toolhead.get_position = lambda x=x: [x, 322., 5., 0.]
                rig.gcode.run('ARCO_AMS_GOTO', WHAT=what)
                self.assertIn('G90\n' + first + 'G1 X140.00 Y295.00 F3000', rig.joined(), (x, what))

    def test_goto_is_refused_while_a_print_runs(self):            # 2026-12-25
        rig = MotionRig()
        rig.printer.print_stats.state = 'printing'
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('ARCO_AMS_GOTO', WHAT='cut')
        self.assertIn('ARCO_AMS_GOTO refused - a print is running', str(e.exception))
        self.assertNotIn('G1 X', rig.joined())                    # nothing moved
        rig.printer.print_stats.state = 'paused'
        rig.gcode.run('ARCO_AMS_GOTO', WHAT='cut')                # allowed in a pause, as the other hand commands are
        self.assertIn('G1 X312.00 Y260.00 F3000', rig.joined())


class FakePauseResume(object):
    cmd_RESUME_help = 'Resume the print'

    def __init__(self):
        self.paused, self.resumed = True, 0

    def cmd_RESUME(self, gcmd):
        self.resumed += 1
        self.paused = False

    def get_status(self, eventtime):
        return {'is_paused': self.paused}


class TestRefeedOnResume(unittest.TestCase):
    """field report, 2026-11-25: a spool ran out, a new one went into the slot, RESUME printed on with an
    empty toolhead. RESUME (Klipper's, under the macros' BASE_RESUMEPRINT) now feeds the slot again first."""

    def rig(self, mode=1, loaded=2):
        rig = MotionRig()
        pr = FakePauseResume()
        rig.printer.extra['pause_resume'] = pr
        cmds = rig.gcode.cmds

        def register(name, func, desc=None):
            if func is None:
                return cmds.pop(name, None)
            assert name not in cmds, name
            cmds[name] = func
        rig.gcode.register_command = register
        # as Klipper keeps it: an extended command is stored as `lambda params: origfunc(...)`, and the RESUME
        # macro's rename_existing wraps that lambda once more (test printer, 2026-11-25: the bare method was never there)
        klipper = (lambda f: (lambda params: f(params)))
        cmds['BASE_RESUMEPRINT'] = klipper(klipper(pr.cmd_RESUME))
        rig.gcode.base_gcode_handlers = cmds
        rig.ams._hook_resume()
        rig.ams.ensure_open()
        rig.printer.print_stats.state = 'paused'
        rig.ams.watch.mode = mode
        rig.ams.motion.loaded = loaded
        return rig, pr

    def test_empty_head_feeds_the_slot_then_resumes(self):
        rig, pr = self.rig()
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])   # no RD + M0: the print draws
        self.assertEqual(pr.resumed, 1)
        j = rig.joined()
        self.assertIn('M109 S245', j)                                # the print's nozzle target
        self.assertIn('G1 E140.00', j)                               # prime + first load: the old rest goes out too
        self.assertIn('G1 X140.00 Y322.00 F8000', j)                 # wiped
        self.assertTrue(j.index('SAVE_GCODE_STATE NAME=arco_ams_refeed') < j.index('RESTORE_GCODE_STATE NAME=arco_ams_refeed'))
        self.assertEqual(rig.ams.motion.loaded, 2)
        self.assertFalse(rig.ams.motion.busy)

    # -- RESUME after a load by hand in the pause left the AMS at rest (2026-11-27) ----------------------------
    def rested(self, mode):
        rig, pr = self.rig(mode=mode)
        rig.adc.cb([(0., 0.21)])                                  # the head holds filament: no refeed
        rig.ams.motion.work_mode_due = True
        return rig, pr

    def test_resume_gives_a_multi_colour_job_its_work_mode_back(self):
        rig, pr = self.rested(1)
        rig.gcode.run('BASE_RESUMEPRINT')
        # the work mode alone feeds nothing: the slot is asked for, inside a feed phase that draws something
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        j = rig.joined()
        self.assertIn('G1 E10.00', j)                             # resume_purge 8, never less than the phase needs
        self.assertNotIn('G1 E140.00', j)                         # not the whole load of an empty head
        self.assertIn('G1 X140.00 Y322.00 F8000', j)              # wiped
        self.assertEqual(pr.resumed, 1)
        self.assertFalse(rig.ams.motion.work_mode_due)
        self.assertEqual(rig.cuts(), [])
        rig.gcode.run('BASE_RESUMEPRINT')                         # a later resume of the same job: nothing more
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])

    def test_resume_gives_a_single_colour_job_its_own(self):
        rig, pr = self.rested(2)
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MA', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertEqual(pr.resumed, 1)

    def test_a_silent_ams_keeps_the_print_paused(self):
        rig, pr = self.rested(1)
        rig.mute['MC'] = True
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('still paused', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertTrue(rig.ams.motion.work_mode_due)             # the next RESUME tries again
        self.assertFalse(rig.ams.motion.busy)

    def test_the_refeed_brings_the_work_mode_itself(self):
        rig, pr = self.rig()                                      # the head is empty: the refeed runs
        rig.ams.motion.work_mode_due = True
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), ['MC', 'T2', 'AT+EBLOCKCHECK', 'AT+EBLOCKEND'])
        self.assertFalse(rig.ams.motion.work_mode_due)

    def test_nothing_is_owed_after_a_plain_pause(self):
        rig, pr = self.rig()
        rig.adc.cb([(0., 0.21)])
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire(), [])
        self.assertEqual(pr.resumed, 1)

    def test_single_colour_refill_mode_keeps_its_work_mode(self):
        rig, pr = self.rig(mode=2)
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual(rig.wire()[0], 'MA')

    def test_slot_still_empty_stays_paused(self):
        rig, pr = self.rig()
        rig.ams.units[0].status = {'entry_state': 0b1101, 'park_state': 0b1101}     # slot 2 without filament
        with self.assertRaises(GcodeError) as e:
            rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('slot 2 is still empty at the AMS', str(e.exception))
        self.assertEqual(pr.resumed, 0)
        self.assertEqual(rig.wire(), [])
        self.assertFalse(rig.ams.motion.busy)

    def test_cold_nozzle_heats_to_the_temperature_of_the_pause(self):
        rig, pr = self.rig()
        rig.ams.motion.pause_temp = 230.
        rig.printer.extra['extruder'] = Status(target=0.)             # the heater went off during the pause
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertIn('M109 S230', rig.joined())

    def test_nothing_extra_when_the_head_has_filament_or_no_ams_mode(self):
        rig, pr = self.rig()
        rig.adc.cb([(0., 0.21)])                                     # filament at the toolhead
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual((rig.wire(), pr.resumed), ([], 1))
        rig, pr = self.rig(mode=3)                                   # standalone: M600 does the loading
        rig.gcode.run('BASE_RESUMEPRINT')
        self.assertEqual((rig.wire(), pr.resumed), ([], 1))


class TestStages(unittest.TestCase):
    def test_status_stage_still_refuses(self):
        rig = base.Rig()
        with self.assertRaises(GcodeError):
            rig.gcode.run('T0')

    def test_unknown_commands_refuse_in_motion_too(self):
        rig = MotionRig()
        for name in ('P3', 'P8', 'P12', 'P100'):
            with self.assertRaises(GcodeError):
                rig.gcode.run(name)


class TestWatch(unittest.TestCase):
    """P6: runout and empty start during a print (arco_ams/watch.py)"""

    def rig(self, macro=True, name='UNBOUND_FILA_EMPTY'):
        rig = MotionRig()
        if macro:
            rig.printer.macros.add(name)
        rig.job = {'state': 'printing', 'print_duration': 0.}
        rig.printer.print_stats.get_status = lambda e: dict(rig.job)
        return rig

    def tick(self, rig, dt=0.5, value=None):
        rig.reactor.t += dt
        if value is not None:
            rig.adc.cb([(0., value)])
        rig.ams.watch.check(rig.reactor.t)

    def actions(self, rig):
        return [s for s in rig.gcode.scripts if s.startswith('[cb] ')]

    def test_runout_after_the_delay(self):
        rig = self.rig()
        rig.gcode.run('P0', M='1')
        self.tick(rig, value=0.21)                              # filament seen -> armed
        self.tick(rig, value=0.47)                              # empty ...
        self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), [])                 # ... 0.5 s: not yet (runout_delay 1.5)
        for _ in range(3):
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), ['[cb] UNBOUND_FILA_EMPTY MODE=1'])
        for _ in range(5):
            self.tick(rig, value=0.47)
        self.assertEqual(len(self.actions(rig)), 1)             # once, not every tick

    def test_runout_reaches_the_old_macro_name(self):
        # an AddOn.cfg written before the rename (2026-11-19) still has ARCO_FILA_EMPTY
        rig = self.rig(name='ARCO_FILA_EMPTY')
        rig.gcode.run('P0', M='1')
        self.tick(rig, value=0.21)
        for _ in range(5):
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), ['[cb] ARCO_FILA_EMPTY MODE=1'])

    def test_a_flicker_is_not_a_runout(self):
        rig = self.rig()
        self.tick(rig, value=0.21)
        for v in (0.47, 0.47, 0.21, 0.47, 0.47, 0.21):
            self.tick(rig, value=v)
        self.assertEqual(self.actions(rig), [])

    def test_a_sequence_owns_the_sensor(self):
        rig = self.rig()
        self.tick(rig, value=0.21)
        rig.ams.motion.busy = True                              # a tool change cuts and retracts on purpose
        for _ in range(10):
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), [])

    def test_empty_start(self):
        rig = self.rig()
        rig.gcode.run('P0', M='3')
        for d in (30., 60., 89.):
            rig.job['print_duration'] = d
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), [])
        rig.job['print_duration'] = 90.
        self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), ['[cb] UNBOUND_FILA_EMPTY MODE=3'])
        self.assertTrue(any('no filament reached the toolhead sensor' in o for o in rig.gcode.out))

    def test_paused_or_idle_does_nothing_and_a_new_job_starts_fresh(self):
        rig = self.rig()
        rig.gcode.run('P0', M='1')
        self.tick(rig, value=0.21)
        rig.job['state'] = 'paused'
        for _ in range(5):
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), [])
        rig.job['state'] = 'complete'
        self.tick(rig)
        self.assertFalse(rig.ams.watch.seen)
        self.assertEqual(rig.ams.watch.mode, 0)

    def test_without_the_macro_it_pauses(self):
        rig = self.rig(macro=False)
        self.tick(rig, value=0.21)
        for _ in range(4):
            self.tick(rig, value=0.47)
        self.assertEqual(self.actions(rig), ['[cb] PAUSE'])

    # -- auto-refill (P8) -----------------------------------------------------------------------------------
    def refill_rig(self, entry=0b0011, park=0b0011, on=True, mode=2):
        rig = self.rig()
        rig.ams.watch.mode = mode
        rig.ams.watch.refill = on
        rig.ams.motion._loaded = 1
        rig.ams.units[0].status = {'entry_state': entry, 'park_state': park}
        return rig

    def spool_runs_out(self, rig, entry=0b0010, park=0b0010, ticks=4):
        rig.ams.units[0].status = {'entry_state': entry, 'park_state': park}
        for _ in range(ticks):
            self.tick(rig, value=0.21)                          # the head still has filament

    def test_refill_changes_to_the_next_slot_once(self):
        rig = self.refill_rig()
        self.tick(rig, value=0.21)
        self.assertEqual(self.actions(rig), [])
        rig.ams.units[0].status = {'entry_state': 0b0010, 'park_state': 0b0010}
        self.tick(rig, value=0.21)                              # 0.5 s: not yet (refill_delay 1.0)
        self.assertEqual(self.actions(rig), [])
        self.spool_runs_out(rig)
        self.assertEqual(self.actions(rig), ['[cb] ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=2'])
        self.assertTrue(any('auto-refill from slot 2' in o for o in rig.gcode.out))
        self.spool_runs_out(rig)
        self.assertEqual(len(self.actions(rig)), 1)             # once per run-out spool
        self.assertEqual(rig.ams.watch.get_status()['refills'], 1)

    def test_refill_wraps_around_and_skips_empty_slots(self):
        rig = self.refill_rig(entry=0b1001, park=0b1001)
        rig.ams.motion._loaded = 4
        self.spool_runs_out(rig, entry=0b0001, park=0b0001)
        self.assertEqual(self.actions(rig), ['[cb] ARCO_AMS_PREPARE FLUSH=0\n_ARCO_AMS_REFILL SLOT=1'])

    def test_refill_without_a_spare_slot_leaves_it_to_the_runout(self):
        rig = self.refill_rig(entry=0b0001, park=0b0001)
        self.spool_runs_out(rig, entry=0, park=0)
        self.assertEqual(self.actions(rig), [])
        self.assertTrue(any('no other slot has filament' in o for o in rig.gcode.out))

    def test_refill_off_or_other_modes_do_nothing(self):
        for kw in ({'on': False}, {'mode': 1}, {'mode': 3}):
            rig = self.refill_rig(**kw)
            self.spool_runs_out(rig)
            self.assertEqual(self.actions(rig), [], kw)

    def test_refill_in_work_mode_1_goes_by_the_colours_the_file_uses(self):
        """2026-12-25: P0 M1 only says that the slicer's project lists several filaments"""
        for colours, mode, acts in ((1, 1, True), (2, 1, False), (0, 1, False), (1, 3, False), (1, 0, False),
                                    (2, 2, True), (0, 2, True)):
            rig = self.refill_rig(mode=mode)
            rig.printer.extra['unbound_filecheck'] = Status(colours=colours, filaments=[['#000000', 'PETG']] * 4 if mode == 1 else [])
            self.spool_runs_out(rig)
            self.assertEqual(len(self.actions(rig)), int(acts), (colours, mode))

    def test_refill_waits_while_a_sequence_runs_or_paused(self):
        rig = self.refill_rig()
        rig.ams.motion.busy = True
        self.spool_runs_out(rig)
        rig.ams.motion.busy = False
        rig.job['state'] = 'paused'
        self.spool_runs_out(rig)
        self.assertEqual(self.actions(rig), [])

    def test_refill_command_and_status(self):
        rig = self.refill_rig(on=False)
        rig.gcode.run('ARCO_AMS_REFILL', ENABLE='1')
        self.assertTrue(rig.ams.watch.refill)
        self.assertIn('SAVE_VARIABLE VARIABLE=arco_ams_refill VALUE=1', rig.gcode.scripts)
        rig.ams.units[0].status = None
        self.assertTrue(rig.ams.get_status(0.)['refill'])
        moved = []
        rig.printer.extra['arco_virtual_pins'] = pins = Status()
        pins.follow = lambda name, value: moved.append((name, value))
        rig.gcode.run('ARCO_AMS_REFILL', ENABLE='0')
        self.assertFalse(rig.ams.watch.refill)
        rig.gcode.run('ARCO_AMS_REFILL')                        # only asks
        self.assertEqual(moved, [('AMS_Refill', 0)])            # the switch in Mainsail follows

    def test_stale_reading_decides_nothing(self):
        rig = self.rig()
        self.tick(rig, value=0.21)
        rig.adc.cb([(0., 0.47)])                                # the last sample, then the ADC goes quiet
        self.tick(rig, dt=4.0)                                  # 4 s later: stale, nothing decided on it
        for _ in range(10):
            self.tick(rig, dt=1.0)
        self.assertEqual(self.actions(rig), [])
        self.assertIsNone(rig.ams.watch.empty_since)


class TestWipeAcceleration(unittest.TestCase):
    """the wipe after a purge reverses on the brush at most at WIPE_ACCEL, like the homing and _UNBOUND_WIPE"""

    def wipe(self, accel):
        rig = MotionRig()
        toolhead = {'homed_axes': 'xyz'}
        if accel is not None:
            toolhead['max_accel'] = accel
        rig.printer.toolhead.get_status = lambda eventtime: toolhead
        pos, _ = rig.ams.motion.positions()
        start = len(rig.gcode.scripts)
        rig.ams.motion.wipe(pos)
        return chr(10).join(rig.gcode.scripts[start:]).split(chr(10))

    def test_a_higher_limit_is_lowered_for_the_strokes_and_comes_back(self):
        lines = self.wipe(40000.)
        self.assertEqual(lines[0], 'SET_VELOCITY_LIMIT ACCEL=%d' % arco_ams.motion.WIPE_ACCEL)
        self.assertEqual(lines[-1], 'SET_VELOCITY_LIMIT ACCEL=40000')
        self.assertTrue(all(x.startswith('G1 X') for x in lines[1:-2]))
        self.assertEqual(lines[-2], 'G1 Y300.00 F8000')            # out of the back row (2026-12-23)
        self.assertEqual(len(lines) - 3, 1 + 2 * 4 - 1)             # onto the wiper, 4 out and 3 back

    def test_a_lower_limit_is_left_alone(self):
        for accel in (arco_ams.motion.WIPE_ACCEL, 8000., None):               # also a toolhead that names no limit
            lines = self.wipe(accel)
            self.assertFalse(any('SET_VELOCITY_LIMIT' in x for x in lines), accel)


if __name__ == '__main__':
    unittest.main()
