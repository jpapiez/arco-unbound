"""Questions to the panel (`get`) and their answers: the answers carry nothing of the question, so one question is
on the line at a time. A lost answer, a late one, one of the wrong kind, an error frame, the UART opened again --
none of them may hand a question the answer of another.   py -m pytest tests/test_panel_answers.py"""
import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from arcoscreen import ownpanel, tjc                       # noqa: E402
from test_ownpanel import make_screen, run                 # noqa: E402

T = 0.05            # s a question waits in these tests


def text(value):
    return tjc.parse_frame(b'\x70' + value.encode('utf-8'))


def number(value):
    return tjc.parse_frame(b'\x71' + int(value).to_bytes(4, 'little', signed=True))


class Base(unittest.TestCase):
    """the real writer task; a fake panel behind it answers each `get` from `answers` after `delay` seconds
    (a missing entry: the answer is lost)"""

    def setUp(self):
        asyncio.set_event_loop(asyncio.new_event_loop())     # a loop of its own, whatever the test before left
        self.tmp = tempfile.mkdtemp()
        self.s, self.panel, _, _ = make_screen(self.tmp)
        self.loop = asyncio.get_event_loop()
        self.written = []
        self.answers = {}
        self.delay = 0.005
        self.panel._write = self.write
        self.writer = self.loop.create_task(self.panel.run_writer())
        patch = mock.patch.object(ownpanel, 'ASK_QUIET', 0.1)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.writer.cancel()
        run(asyncio.sleep(0))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, data):                      # runs in the writer's executor thread
        cmd = data[:-3].decode('utf-8')
        self.written.append(cmd)
        if cmd.startswith('get '):
            reply = self.answers.get(cmd[4:])
            if reply is not None:
                frame, delay = reply if isinstance(reply, tuple) else (reply, self.delay)
                self.loop.call_soon_threadsafe(self.loop.call_later, delay, self.s.on_frame, frame)

    def wait(self, secs):
        run(asyncio.sleep(secs))

    def asked(self):
        return [c[4:] for c in self.written if c.startswith('get ')]


class PacedCommands(Base):
    def test_the_writer_rests_behind_a_slow_command(self):
        from arcoscreen.panel import Paced
        gone = Paced('fill 1,1,1,1,1', 0.0)
        gone.dropped = True
        for c in (Paced('page view', 0.3), gone, 'fill 2,2,2,2,2'):
            self.panel.command(c)
        self.wait(0.1)
        self.assertEqual(self.written, ['page view'])
        self.wait(0.4)
        self.assertEqual(self.written, ['page view', 'fill 2,2,2,2,2'])


class LostAnswer(Base):
    def test_lost_answer_never_shifts_the_next_question(self):
        """the first answer is lost: the second question gets its own answer (or none), never the first one's
        place -- before, it went to the first question and every later one was one behind"""
        got = {}
        self.answers['confirm.t_title.txt'] = text('title')
        self.s.get('boot.va_ver.txt', lambda v: got.setdefault('ver', v), timeout=T)
        self.s.get('confirm.t_title.txt', lambda v: got.setdefault('title', v), timeout=T)
        self.wait(T + 0.25)
        self.assertNotIn('ver', got)
        self.assertEqual(got.get('title'), 'title')

    def test_second_question_waits_for_the_first(self):
        self.s.get('boot.va_ver.txt', lambda v: None, timeout=T)
        self.s.get('confirm.t_title.txt', lambda v: None, timeout=T)
        self.wait(0.02)
        self.assertEqual(self.asked(), ['boot.va_ver.txt'])

    def test_ask_panel_gives_none_and_the_next_one_its_own(self):
        self.answers['boot.va_lang.val'] = number(2)

        async def both():
            return await asyncio.gather(self.s.ask_panel('boot.va_ver.txt', timeout=T),
                                        self.s.ask_panel('boot.va_lang.val', timeout=1.0))
        self.assertEqual(run(both()), [None, 2])
        self.assertEqual(self.s._getters, [])


class LateAnswer(Base):
    def test_late_answer_after_the_question_gave_up_is_dropped(self):
        got, none = {}, []
        self.answers['boot.va_ver.txt'] = (text('0.7.0'), T + 0.03)    # after its time, inside the quiet time
        self.answers['confirm.t_title.txt'] = text('title')
        self.s.get('boot.va_ver.txt', lambda v: got.setdefault('ver', v), timeout=T, none=lambda: none.append(1))
        self.s.get('confirm.t_title.txt', lambda v: got.setdefault('title', v), timeout=T)
        self.wait(T + 0.35)
        self.assertEqual(none, [1])
        self.assertNotIn('ver', got)
        self.assertEqual(got.get('title'), 'title')         # not '0.7.0'

    def test_answer_with_no_question_is_dropped(self):
        self.s.on_frame(text('stray'))
        got = []
        self.answers['boot.va_ver.txt'] = text('0.7.0')
        self.s.get('boot.va_ver.txt', got.append, timeout=T)
        self.wait(0.05)
        self.assertEqual(got, ['0.7.0'])

    def test_answer_before_the_question_was_written_is_not_its_own(self):
        got = []
        self.writer.cancel()                                # the question still waits in the write queue
        run(asyncio.sleep(0))
        self.s.get('boot.va_ver.txt', got.append, timeout=T)
        self.s.on_frame(text('old'))
        self.assertEqual(got, [])


class WrongKind(Base):
    def test_text_answer_is_not_given_to_a_number_question(self):
        got = []
        self.answers['boot.va_lang.val'] = number(3)
        self.s.get('boot.va_lang.val', got.append, timeout=1.0)
        self.wait(0.001)
        self.s.on_frame(text('0.7.0'))                     # a late text answer of some earlier question
        self.wait(0.05)
        self.assertEqual(got, [3])

    def test_number_answer_is_not_given_to_a_text_question(self):
        got = []
        self.answers['boot.va_ver.txt'] = text('0.7.0')
        self.s.get('boot.va_ver.txt', got.append, timeout=1.0)
        self.wait(0.001)
        self.s.on_frame(number(1))
        self.wait(0.05)
        self.assertEqual(got, ['0.7.0'])

    def test_kinds(self):
        self.assertEqual(ownpanel.answer_kind('boot.va_ver.txt'), 'string')
        self.assertEqual(ownpanel.answer_kind('files.h_scroll.val'), 'number')
        self.assertEqual(ownpanel.answer_kind('j0.val'), 'number')
        self.assertEqual(ownpanel.answer_kind('dp'), 'number')
        self.assertIsNone(ownpanel.answer_kind('sys0'))


class ErrorFrame(Base):
    def test_error_frame_ends_the_question_without_an_answer(self):
        got, none = [], []
        self.answers['nope.t0.txt'] = tjc.parse_frame(b'\x1a')
        self.answers['confirm.t_title.txt'] = text('title')
        start = time.monotonic()
        self.s.get('nope.t0.txt', got.append, timeout=5.0, none=lambda: none.append(time.monotonic() - start))
        after = []
        self.s.get('confirm.t_title.txt', after.append, timeout=5.0)
        self.wait(0.3)
        self.assertEqual(got, [])
        self.assertEqual(len(none), 1)
        self.assertLess(none[0], 1.0)                      # long before its 5 s
        self.assertEqual(after, ['title'])

    def test_error_frame_parsed(self):
        p = tjc.FrameParser()
        self.assertEqual([f.kind for f in p.feed(b'\x1a\xff\xff\xff')], ['invalid_variable'])

    def test_ask_panel_on_an_unknown_object(self):
        self.answers['nope.t0.txt'] = tjc.parse_frame(b'\x1a')
        self.assertIsNone(run(self.s.ask_panel('nope.t0.txt', timeout=5.0)))


class Reopen(Base):
    def open_two(self):
        self.got, self.none = [], []
        self.s.get('boot.va_ver.txt', self.got.append, timeout=5.0, none=lambda: self.none.append('ver'))
        self.s.get('confirm.t_title.txt', self.got.append, timeout=5.0, none=lambda: self.none.append('title'))
        self.wait(0.02)
        self.assertEqual(self.asked(), ['boot.va_ver.txt'])

    def test_open_questions_end_after_uart_back(self):
        self.open_two()
        self.s.uart_back()
        self.assertEqual(self.none, ['ver', 'title'])
        self.assertFalse(any(q.expr in ('boot.va_ver.txt', 'confirm.t_title.txt') for q in self.s._getters))
        self.s.on_frame(text('0.7.0'))                     # an old answer that still comes: nobody takes it
        self.wait(0.3)
        self.assertEqual(self.got, [])
        self.assertNotIn('confirm.t_title.txt', self.asked())     # the queued one was never written

    def test_open_questions_end_after_a_panel_restart(self):
        self.open_two()
        self.s.boot_bar_start = lambda: None               # its loop would spin with the tests' sleep
        self.s.on_frame(tjc.Frame('ready', b''))
        self.assertEqual(self.none, ['ver', 'title'])
        self.wait(0.3)
        self.assertEqual(self.got, [])
        self.assertNotIn('confirm.t_title.txt', self.asked())

    def restarted(self, version, lost=0):
        """the display was flashed over the USB page and starts again; `lost`: its first answers get lost"""
        self.s.boot_bar_start = lambda: None
        self.s.FW_ASK_AGAIN = 0.05
        self.s.settings.set('theme', 0)
        self.s.note_panel_fw('0.7.5')
        old = self.s.map_bed()
        self.answers['boot.va_theme.val'] = number(0)
        with mock.patch.object(ownpanel, 'ASK_TIMEOUT', T), mock.patch.object(self.s.get.__func__, '__defaults__', (T, None)):
            self.s.on_frame(tjc.Frame('ready', b''))
            self.s.on_frame(tjc.Frame('ready', b''))               # it says so twice
            self.assertEqual(self.s.map_bed(), old)
            self.wait(0.12 * lost)
            self.answers['boot.va_ver.txt'] = text(version)
            self.wait(0.6)
        return old

    def test_a_flashed_panel_is_asked_for_its_new_version(self):
        """the USB update put 0.7.6 on the display and the host went on as with 0.7.5: the Move page lost its lines, the
        host painted them back in the older map's scale (2026-12-27)"""
        old = self.restarted('0.7.6')
        self.assertEqual(self.s.panel_fw, '0.7.6')
        self.assertNotEqual(self.s.map_bed(), old)
        self.assertLess(self.asked().index('boot.va_ver.txt'), self.asked().index('boot.va_theme.val'))   # first of all

    def test_a_lost_answer_is_asked_for_again(self):
        self.restarted('0.7.6', lost=2)
        self.assertEqual(self.s.panel_fw, '0.7.6')

    def test_a_panel_that_only_restarted_keeps_its_version(self):
        old = self.restarted('0.7.5')
        self.assertEqual((self.s.panel_fw, self.s.map_bed()), ('0.7.5', old))

    def test_ask_panel_returns_at_once_after_uart_back(self):
        async def ask():
            task = asyncio.ensure_future(self.s.ask_panel('boot.va_ver.txt', timeout=5.0))
            await asyncio.sleep(0.02)
            start = time.monotonic()
            self.s.uart_back()
            return await task, time.monotonic() - start
        value, took = run(ask())
        self.assertIsNone(value)
        self.assertLess(took, 0.5)

    def test_unwritten_question_left_by_ask_panel_is_not_sent(self):
        self.writer.cancel()
        run(asyncio.sleep(0))
        self.assertIsNone(run(self.s.ask_panel('boot.va_ver.txt', timeout=T)))
        self.assertEqual(self.s._getters, [])


class NormalCase(Base):
    def test_all_answers_come(self):
        """as before: every question gets its own answer, in order, and quickly"""
        self.answers.update({'boot.va_theme.val': number(1), 'boot.va_lang.val': number(4),
                             'boot.va_ver.txt': text('0.7.0'), 'settings.h_dim.val': number(60)})
        got = []
        start = time.monotonic()
        for expr in ('boot.va_theme.val', 'boot.va_lang.val', 'boot.va_ver.txt', 'settings.h_dim.val'):
            self.s.get(expr, lambda v, e=expr: got.append((e, v)))
        while len(got) < 4 and time.monotonic() - start < 2.0:
            self.wait(0.005)
        self.assertEqual(got, [('boot.va_theme.val', 1), ('boot.va_lang.val', 4), ('boot.va_ver.txt', '0.7.0'),
                               ('settings.h_dim.val', 60)])
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(self.s._getters, [])

    def test_init_panel_asks_theme_and_language(self):
        self.answers.update({'boot.va_theme.val': number(1), 'boot.va_lang.val': number(1)})
        self.s.fresh_boot = lambda: False
        self.s.init_panel()
        self.wait(0.1)
        self.assertEqual(self.asked(), ['boot.va_theme.val', 'boot.va_lang.val'])
        self.assertEqual(self.s.theme, 1)
        self.assertEqual(self.s.lang, ownpanel.LANGS[1])

    def test_ask_panel_value(self):
        self.answers['boot.va_ver.txt'] = text('0.7.0')
        self.assertEqual(run(self.s.ask_panel('boot.va_ver.txt')), '0.7.0')


if __name__ == '__main__':
    unittest.main()
