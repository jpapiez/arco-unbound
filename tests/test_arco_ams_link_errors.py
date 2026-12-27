"""arco_ams link: errors while opening the port must stay inside SerialLink (no exception into the reactor)."""
import importlib
import sys
import types
import unittest
from unittest import mock

from arco_ams import link

NEVER = 9.0e99


class FakeTermiosError(Exception):
    """stands in for termios.error: derives from Exception, not from OSError"""


class FakeReactor(object):
    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.fds = {}

    def monotonic(self):
        return 100.

    def register_timer(self, cb, when=NEVER):
        return [cb, when]

    def update_timer(self, t, when):
        t[1] = when

    def register_fd(self, fd, cb):
        self.fds[fd] = cb
        return fd

    def unregister_fd(self, handle):
        del self.fds[handle]


def failing_opener(path, baud):
    raise FakeTermiosError(5, 'Input/output error')


class LinkOpenErrorTest(unittest.TestCase):
    def setUp(self):
        # load link.py against a termios whose error class is FakeTermiosError (works on Windows, too)
        fake = types.ModuleType('termios')
        fake.error = FakeTermiosError
        patcher = mock.patch.dict(sys.modules, {'termios': fake})
        patcher.start()
        self.addCleanup(self._restore, patcher)
        self.link = importlib.reload(link)

    @staticmethod
    def _restore(patcher):
        patcher.stop()
        importlib.reload(link)

    def make(self, states):
        return self.link.SerialLink(FakeReactor(), '/dev/ttyACM1', opener=failing_opener, exists=lambda p: True,
                                    on_state=lambda l, is_open, reason: states.append(is_open))

    def test_termios_error_on_open_is_caught(self):
        states = []
        sl = self.make(states)
        self.assertFalse(sl._open())
        self.assertIsNone(sl.port)
        self.assertEqual(sl.open_errors, 1)
        self.assertEqual(states, [])

    def test_tick_keeps_retrying(self):
        sl = self.make([])
        sl.enabled = True
        self.assertEqual(sl._tick(10.), 10. + sl.RETRY)
        self.assertEqual(sl._tick(12.), 12. + sl.RETRY)
        self.assertFalse(sl.is_open)
        self.assertEqual(sl.open_errors, 2)


if __name__ == '__main__':
    unittest.main()
