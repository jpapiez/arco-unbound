"""scripts/ams-update.py: which device it talks to, before anything is written.

The AMS on the given port must answer the version query with the expected model; any other device or another
model gets nothing but that query. Without an answer the AMS may be waiting in its update mode -- then only
--resume goes on.   py tests/test_ams_update.py"""
import importlib.util
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('ams_update', os.path.join(ROOT, 'scripts', 'ams-update.py'))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class Device(object):
    """a unit on the port: answers the version query while its firmware runs, and the ready reply once it waits
    in its update mode (what a test needs, nothing more)"""

    def __init__(self, version=b'V-H18-I18-F25328', waiting=False):
        self.version, self.waiting = version, waiting
        self.sent = []

    def port(self, name):
        return FakePort(self)


class FakePort(object):
    def __init__(self, dev):
        self.dev, self.rx, self.out = dev, tool.Replies(), b''

    def write(self, data):
        self.dev.sent.append(bytes(data))
        if data == b'AT+SB=0' and not self.dev.waiting and self.dev.version:
            self.out += self.dev.version
        elif data == tool.UPDATE_MODE:
            self.dev.waiting = True
        elif data == tool.REBOOT and self.dev.waiting:
            self.out += tool.wire(tool.REPLY_READY)

    def read_all(self, timeout):
        data, self.out = self.out, b''
        return data

    def wait(self, cmd, timeout):
        got, self.out = self.rx.feed(self.out), b''
        for c, st in got:
            if c == cmd:
                return st
        return None

    def close(self):
        pass


class EnterUpdateMode(unittest.TestCase):
    def setUp(self):
        for target, attr, new in ((tool.time, 'sleep', lambda s: None), (tool, 'find_port', lambda: 'PORT'),
                                  (tool, 'log', lambda msg: None)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def test_the_expected_model_is_asked_for_its_update_mode(self):
        dev = Device()
        p = tool.enter_update_mode(dev.port, (18, 18))
        self.assertIsNotNone(p)
        self.assertEqual(dev.sent[0], b'AT+SB=0')
        self.assertIn(tool.UPDATE_MODE, dev.sent)
        self.assertEqual(dev.sent[-1], tool.REBOOT)

    def test_another_model_gets_only_the_version_query(self):
        dev = Device(version=b'V-H16-I16-F26150')
        with self.assertRaises(tool.Refused):
            tool.enter_update_mode(dev.port, (18, 18))
        self.assertEqual(dev.sent, [b'AT+SB=0'])

    def test_a_silent_device_is_left_alone_without_resume(self):
        dev = Device(version=None)
        with self.assertRaises(tool.Refused):
            tool.enter_update_mode(dev.port, (18, 18))
        self.assertEqual(dev.sent, [b'AT+SB=0'])

    def test_resume_reaches_an_ams_waiting_in_its_update_mode(self):
        dev = Device(waiting=True)
        p = tool.enter_update_mode(dev.port, (18, 18), resume=True)
        self.assertIsNotNone(p)
        self.assertNotIn(tool.UPDATE_MODE, dev.sent)          # it is there already: no request
        self.assertEqual(dev.sent[-1], tool.REBOOT)

    def test_resume_still_checks_a_running_firmware(self):
        dev = Device(version=b'V-H16-I16-F26150')
        with self.assertRaises(tool.Refused):
            tool.enter_update_mode(dev.port, (18, 18), resume=True)
        self.assertEqual(dev.sent, [b'AT+SB=0'])


class OnlyThePortGiven(unittest.TestCase):
    def test_find_port_never_looks_elsewhere(self):
        with mock.patch.object(tool, 'TARGET', '/dev/serial/by-id/not-there'):
            self.assertIsNone(tool.find_port())

    def test_command_line_needs_port_and_model(self):
        with mock.patch.object(sys, 'argv', ['ams-update.py', '--flash', 'fw.bin']), \
                mock.patch.object(tool, 'flash') as flash:
            with self.assertRaises(SystemExit):
                tool.main()
            flash.assert_not_called()
        with mock.patch.object(sys, 'argv', ['ams-update.py', '--flash', 'fw.bin', 'PORT', '--expect', 'H18-I18',
                                             '--resume']), mock.patch.object(tool, 'flash') as flash:
            tool.main()
            flash.assert_called_once_with('fw.bin', 'PORT', (18, 18), resume=True)


if __name__ == '__main__':
    unittest.main()
