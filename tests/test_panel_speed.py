"""How fast the display is served: no idle time between two commands, and a message of the panel is passed on at once.
Both cost every page of every design up to a quarter of a second (2026-12-27).   py -m pytest tests/test_panel_speed.py"""
import asyncio
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import __main__ as main, own_hmi, panel as panel_mod              # noqa: E402


class Clock(object):
    """an event loop's time that only sleeping moves"""

    def __init__(self):
        self.now = 100.0

    def time(self):
        return self.now

    async def sleep(self, secs):
        self.now += max(secs, 0.0)


class Writer(unittest.TestCase):
    def send(self, cmds):
        """[(moment, command)] of the writer, without the time the computer itself needs"""
        clock, out = Clock(), []
        p = panel_mod.Panel(lambda b: out.append((clock.now - 100.0, b)), own_hmi.OBJECTS, own_hmi.PAGES)
        for c in cmds:
            p.queue.put_nowait(c)

        async def get(queue=p.queue):
            if queue.empty():
                raise asyncio.CancelledError
            return queue.get_nowait()
        p.queue = types.SimpleNamespace(get=get)
        with mock.patch.object(panel_mod.asyncio, 'sleep', clock.sleep), \
                mock.patch.object(panel_mod.asyncio, 'get_event_loop', lambda: clock):
            task = p.run_writer()
            try:
                while True:
                    task.send(None)
            except (asyncio.CancelledError, StopIteration):
                pass
        return out

    def test_the_line_is_never_idle_and_never_far_behind(self):
        """longer commands: written before the line has run dry, and never more than AHEAD before their time"""
        out = self.send(['fill 100,100,%d,20,1234' % (100 + n) for n in range(200)])
        self.assertEqual(len(out), 200)
        due = 0.0
        for at, data in out:
            self.assertLessEqual(at, due + 1e-9)
            self.assertLess(due - at, panel_mod.AHEAD + 0.004)
            due += len(data) / panel_mod.LINE

    def test_short_values_keep_their_pace(self):
        out = self.send(['a.val=%d' % (n % 10) for n in range(200)])
        self.assertGreater(out[-1][0], 199 * 0.002 - panel_mod.AHEAD)
        self.assertLess(out[-1][0], 199 * 0.002 + 0.001)              # was 199 * 3.9 ms on the printer

    def test_a_command_with_a_rest_keeps_it(self):
        out = self.send([panel_mod.Paced('page home', 0.3), 'a.val=1'])
        self.assertGreater(out[1][0] - out[0][0], 0.299)


class Pack(unittest.TestCase):
    """several stored drawings with one click (display 0.7.7): each click that draws waits 16.7 ms"""
    pack = staticmethod(panel_mod.pack)

    def test_neighbours_share_a_click(self):
        self.assertEqual(self.pack(['c_dr=2', 'click m_dr,1', 'c_dr=8', 'click m_dr,1', 'c_dr=11', 'click m_dr,1', 't_a.txt="x"']),
                         ['t_a.txt="x"', 'c_d1=8', 'c_d2=11', 'c_dr=2', 'click m_dr,1'])

    def test_another_drawing_keeps_its_place(self):
        cmds = ['c_dr=2', 'click m_dr,1', 'fill 1,1,2,2,0', 'c_dr=8', 'click m_dr,1']
        self.assertEqual(self.pack(cmds), cmds)

    def test_keys_ground_then_component_then_symbol(self):
        def key(k):
            return ['b_%d.bco=n_aa' % k, 'c_fk=%d' % k, 'click m_88,1', 'ref b_%d' % k, 'doevents', 'c_fk=%d' % (200 + k), 'click m_88,1']
        self.assertEqual(self.pack(key(4) + key(5)),
                         ['b_4.bco=n_aa', 'b_5.bco=n_aa', 'c_f1=5', 'c_fk=4', 'click m_88,1', 'ref b_4', 'ref b_5', 'doevents',
                          'c_f1=205', 'c_fk=204', 'click m_88,1'])

    def test_never_more_than_the_panel_takes(self):
        out = self.pack([c for k in range(1, 20) for c in ('c_dr=%d' % k, 'click m_dr,1')])
        self.assertEqual(sum(c.startswith('click') for c in out), 3)
        self.assertFalse(any(c.startswith('c_d8') for c in out))
        self.assertEqual(sorted(int(c.split('=')[1]) for c in out if '=' in c), list(range(1, 20)))

    def test_two_places_and_questions_stay_apart(self):
        ask = panel_mod.Tracked('get t_a.txt')
        cmds = ['c_dr=2', 'click m_dr,1', 'c_fk=3', 'click m_88,1', ask, 'c_fk=4', 'click m_88,1']
        self.assertEqual(self.pack(cmds), cmds)
        self.assertIs(self.pack(cmds)[4], ask)

    def test_twice_is_once(self):
        once = self.pack(['c_dr=2', 'click m_dr,1', 'c_dr=8', 'click m_dr,1'])
        self.assertEqual(self.pack(once + ['c_dr=9', 'click m_dr,1']), once + ['c_dr=9', 'click m_dr,1'])

    def test_the_writer_packs_only_for_a_display_that_can(self):
        for can, clicks in ((True, 1), (False, 3)):
            sent = []
            loop = asyncio.new_event_loop()
            self.addCleanup(loop.close)
            asyncio.set_event_loop(loop)
            p = panel_mod.Panel(sent.append, own_hmi.OBJECTS, own_hmi.PAGES, pace=0)
            p.packs = lambda: can
            for k in (1, 2, 3):
                p.command('c_dr=%d' % k)
                p.command('click m_dr,1')

            async def go():
                task = asyncio.ensure_future(p.run_writer())
                await asyncio.sleep(0.05)
                task.cancel()
            loop.run_until_complete(go())
            self.assertEqual(sum(b.startswith(b'click') for b in sent), clicks)


class Reader(unittest.TestCase):
    def test_a_message_of_the_panel_is_passed_on_at_once(self):
        class Port(object):
            """like pyserial: read(n) waits for n bytes, `timeout` at most"""

            def __init__(self, *a, timeout=None):
                self.data, self.timeout, self.cond = b'', timeout, threading.Condition()

            def feed(self, data):
                with self.cond:
                    self.data += data
                    self.cond.notify_all()

            @property
            def in_waiting(self):
                return len(self.data)

            def read(self, n):
                with self.cond:
                    self.cond.wait_for(lambda: len(self.data) >= n, self.timeout)
                    out, self.data = self.data[:n], self.data[n:]
                    return out

            def close(self):
                pass
        got = []
        loop = types.SimpleNamespace(call_soon_threadsafe=lambda f, *a: f(*a), call_later=lambda *a: None)
        with mock.patch.dict(sys.modules, serial=types.SimpleNamespace(Serial=Port)):
            link = main.SerialLink('x', 115200, lambda d: got.append((time.monotonic(), d)), loop)
        self.addCleanup(link.close)
        took = []
        for n in range(5):
            time.sleep(0.01)
            t = time.monotonic()
            link.ser.feed(b'@home:ams\xff\xff\xff')
            while b''.join(d for _, d in got).count(b'\xff\xff\xff') <= n and time.monotonic() - t < 1.0:
                time.sleep(0.001)
            took.append(got[-1][0] - t)
        self.assertEqual(b''.join(d for _, d in got), b'@home:ams\xff\xff\xff' * 5)
        self.assertLess(sorted(took)[2], 0.05, took)                  # the middle one: a busy computer may be late once


if __name__ == '__main__':
    unittest.main()
