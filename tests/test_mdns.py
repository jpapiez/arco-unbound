"""arcoscreen/mdns.py: the extra .local names (unbound.local, the printer's name) via avahi or our own responder"""
import asyncio
import os
import socket
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from arcoscreen import mdns  # noqa: E402


def query(*names, qtype=mdns.TYPE_A, unicast=False):
    body = b''
    for n in names:
        body += mdns.encode_name(n) + struct.pack('!HH', qtype, mdns.CLASS_IN | (mdns.QU if unicast else 0))
    return struct.pack('!HHHHHH', 0, 0, len(names), 0, 0, 0) + body


class FakeTransport(object):
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def close(self):
        pass


class Names(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(mdns.slug('Mein Arco'), 'mein-arco')
        self.assertEqual(mdns.slug('  Drücker #2 '), 'drucker-2')
        self.assertEqual(mdns.slug('打印机'), '')                  # nothing ASCII left: no extra name
        self.assertEqual(mdns.slug('Arco_Unbound!!'), 'arco-unbound')

    def test_names_skip_the_host_name(self):
        r = mdns.Responder(hostname='unleashed', ip_func=lambda: '192.168.1.42')
        r.set_names('Mein Arco')
        self.assertEqual(r.names, ['unbound.local', 'mein-arco.local'])
        r.set_names('Unleashed')                                  # the host name is systemd-resolved's / avahi's
        self.assertEqual(r.names, ['unbound.local'])
        r.set_names('打印机')
        self.assertEqual(r.names, ['unbound.local'])


class Packets(unittest.TestCase):
    def test_parse_and_answer(self):
        q = mdns.parse_query(query('Unbound.local', 'other.local'))
        self.assertEqual(q, [('unbound.local', mdns.TYPE_A, False), ('other.local', mdns.TYPE_A, False)])
        self.assertEqual(mdns.parse_query(b'\x00' * 4), [])
        resp = mdns.build_response(['unbound.local'], '192.168.1.42')
        self.assertEqual(struct.unpack('!HHHHHH', resp[:12]), (0, 0x8400, 0, 1, 0, 0))
        name, pos = mdns.read_name(resp, 12)
        self.assertEqual(name, 'unbound.local')
        rtype, rclass, ttl, rdlen = struct.unpack('!HHIH', resp[pos:pos + 10])
        self.assertEqual((rtype, rclass & 0x7FFF, rdlen), (mdns.TYPE_A, mdns.CLASS_IN, 4))
        self.assertEqual(socket.inet_ntoa(resp[pos + 10:pos + 14]), '192.168.1.42')
        self.assertEqual(mdns.parse_query(resp), [])               # responses are not answered

    def test_responder_replies_multicast_or_unicast(self):
        asyncio.set_event_loop(asyncio.new_event_loop())      # the announcement is scheduled on the loop
        r = mdns.Responder(hostname='unleashed', ip_func=lambda: '192.168.1.42')
        r.transport = FakeTransport()
        r.set_names('Mein Arco')
        r.transport.sent.clear()
        r.datagram_received(query('mein-arco.local'), ('192.168.1.10', 5353))
        self.assertEqual(r.transport.sent[-1][1], (mdns.GROUP, mdns.PORT))
        r.datagram_received(query('mein-arco.local'), ('192.168.1.10', 40000))   # a one-shot resolver
        self.assertEqual(r.transport.sent[-1][1], ('192.168.1.10', 40000))
        n = len(r.transport.sent)
        r.datagram_received(query('unleashed.local'), ('192.168.1.10', 5353))   # not ours
        r.datagram_received(query('unbound.local', qtype=28), ('192.168.1.10', 5353))   # AAAA: no answer
        self.assertEqual(len(r.transport.sent), n)


class Switching(unittest.TestCase):
    def test_avahi_when_it_runs_else_our_own(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        state = {'avahi': False}
        p = mdns.Publisher(hostname='unleashed', ip_func=lambda: '192.168.1.42', avahi_check=lambda: state['avahi'])
        started, synced = [], []

        async def fake_start(loop=None):
            started.append(1)
            p.responder.transport = FakeTransport()

        async def fake_sync(names, ip):
            synced.append((list(names), ip))
        p.responder.start = fake_start
        p.avahi.sync = fake_sync
        p.set_printer_name('Mein Arco')
        run = asyncio.get_event_loop().run_until_complete
        run(p.start())
        self.assertEqual((p.mode, len(started)), ('own', 1))
        state['avahi'] = True                                      # tools/arco-mdns.sh install ran meanwhile
        run(p.check())
        self.assertEqual(p.mode, 'avahi')
        self.assertIsNone(p.responder.transport)                   # our responder stepped back
        self.assertEqual(synced[-1], (['unbound.local', 'mein-arco.local'], '192.168.1.42'))


if __name__ == '__main__':
    unittest.main()
