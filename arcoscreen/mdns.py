# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""A tiny mDNS responder for extra .local names (2026-11-09).

On the Arco, systemd-resolved answers mDNS for the host name only (unleashed.local). Arco Unbound also wants
`unbound.local` and the printer's name (`<name>.local`) to reach Mainsail. This module answers A queries for
those extra names on 224.0.0.251:5353, next to systemd-resolved (SO_REUSEADDR / SO_REUSEPORT), as user mks
(no sudo, nothing installed). It never answers for the host name itself, so the two never compete.

Scope: IPv4 A records, multicast replies (unicast when a query asks for it or comes from a port other than
5353, RFC 6762 5.4 / 6.7), two announcements at start and whenever the names or the address change.
No service records, no conflict probing (the names are ours on a home network).
Stdlib only.
"""
import asyncio
import logging
import socket
import struct
import unicodedata

log = logging.getLogger('arcoscreen.mdns')

GROUP, PORT = '224.0.0.251', 5353
TTL = 120
TYPE_A, TYPE_ANY, CLASS_IN = 1, 255, 1
CACHE_FLUSH, QU = 0x8000, 0x8000
BASE_NAMES = ('unbound',)


def slug(name):
    """'Mein Arco Ü' -> 'mein-arco-u'; '' when nothing ASCII is left (a purely Chinese name)"""
    text = unicodedata.normalize('NFKD', name or '')
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    out, dash = [], False
    for c in text:
        if 'a' <= c <= 'z' or '0' <= c <= '9':
            out.append(c)
            dash = False
        elif out and not dash:
            out.append('-')
            dash = True
    return ''.join(out).strip('-')[:63]


def encode_name(name):
    out = b''
    for label in name.rstrip('.').split('.'):
        raw = label.encode('ascii')
        out += bytes([len(raw)]) + raw
    return out + b'\x00'


def read_name(data, pos, depth=0):
    """(name, position after it); follows compression pointers"""
    labels = []
    while True:
        if pos >= len(data):
            raise ValueError('name runs past the packet')
        n = data[pos]
        if n == 0:
            return '.'.join(labels), pos + 1
        if n & 0xC0 == 0xC0:
            if depth > 8 or pos + 1 >= len(data):
                raise ValueError('bad pointer')
            target = ((n & 0x3F) << 8) | data[pos + 1]
            name, _ = read_name(data, target, depth + 1)
            labels.append(name)
            return '.'.join(l for l in labels if l), pos + 2
        labels.append(data[pos + 1:pos + 1 + n].decode('ascii', 'replace'))
        pos += 1 + n


def parse_query(data):
    """[(name lower-case, qtype, unicast wanted)] of a query packet; [] for responses or garbage"""
    if len(data) < 12:
        return []
    _, flags, qd = struct.unpack('!HHH', data[:6])
    if flags & 0x8000:                         # a response, not a query
        return []
    out, pos = [], 12
    try:
        for _ in range(qd):
            name, pos = read_name(data, pos)
            qtype, qclass = struct.unpack('!HH', data[pos:pos + 4])
            pos += 4
            out.append((name.lower().rstrip('.'), qtype, bool(qclass & QU)))
    except (ValueError, struct.error):
        return out
    return out


def build_response(names, ip, ttl=TTL):
    """an authoritative answer with one A record per name"""
    addr = socket.inet_aton(ip)
    answers = b''
    for name in names:
        answers += encode_name(name) + struct.pack('!HHIH', TYPE_A, CLASS_IN | CACHE_FLUSH, ttl, 4) + addr
    return struct.pack('!HHHHHH', 0, 0x8400, 0, len(names), 0, 0) + answers


def local_ip():
    """the IPv4 address the multicast route leaves from (no packet is sent)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((GROUP, PORT))
        ip = s.getsockname()[0]
        return None if ip.startswith('0.') else ip
    except OSError:
        return None
    finally:
        s.close()


class Responder(asyncio.DatagramProtocol):
    def __init__(self, hostname=None, ip_func=local_ip):
        self.hostname = (hostname or socket.gethostname()).lower()
        self.ip_func = ip_func
        self.names = []                    # full names, 'unbound.local' ...
        self.transport = None
        self.ip = None

    # -- names -----------------------------------------------------------------------------------------------
    def set_names(self, printer_name=None):
        wanted = list(BASE_NAMES) + [slug(printer_name)]
        names = []
        for n in wanted:
            if n and n != self.hostname and n + '.local' not in names:
                names.append(n + '.local')
        if names != self.names:
            self.names = names
            log.info('mDNS names: %s', ', '.join(names) or '-')
            self.announce()

    def answer_for(self, questions):
        return [n for n in self.names
                if any(q == n and t in (TYPE_A, TYPE_ANY) for q, t, _ in questions)]

    # -- socket ----------------------------------------------------------------------------------------------
    async def start(self, loop=None):
        loop = loop or asyncio.get_event_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, 'SO_REUSEPORT'):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        sock.bind(('', PORT))
        mreq = struct.pack('4s4s', socket.inet_aton(GROUP), socket.inet_aton('0.0.0.0'))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setblocking(False)
        await loop.create_datagram_endpoint(lambda: self, sock=sock)

    def connection_made(self, transport):
        self.transport = transport
        self.announce()

    def datagram_received(self, data, addr):
        names = self.answer_for(parse_query(data))
        if not names:
            return
        ip = self.current_ip()
        if not ip:
            return
        packet = build_response(names, ip)
        unicast = addr[1] != PORT or any(u for _, _, u in parse_query(data))
        self.transport.sendto(packet, addr if unicast else (GROUP, PORT))

    def current_ip(self):
        ip = self.ip_func()
        if ip and ip != self.ip:
            self.ip = ip
        return ip

    def announce(self):
        """unsolicited answers (RFC 6762 8.3), twice a second apart"""
        if not self.transport or not self.names:
            return
        ip = self.current_ip()
        if not ip:
            return
        packet = build_response(self.names, ip)
        self.transport.sendto(packet, (GROUP, PORT))
        asyncio.get_event_loop().call_later(1.0, lambda: self.transport and self.transport.sendto(packet,
                                                                                                    (GROUP, PORT)))

    def check_ip(self):
        """call now and then: a new address (DHCP, another network) is announced"""
        old = self.ip
        if self.current_ip() != old and old is not None:
            log.info('mDNS address %s -> %s', old, self.ip)
            self.announce()


# -- avahi ---------------------------------------------------------------------------------------------------------
AVAHI_PID = '/run/avahi-daemon/pid'


def avahi_running(pid_file=AVAHI_PID):
    import os
    import shutil
    return os.path.exists(pid_file) and shutil.which('avahi-publish') is not None


class AvahiAliases(object):
    """one `avahi-publish -a -R <name> <ip>` per extra name (avahi keeps the record while the process lives)"""

    def __init__(self):
        self.procs = {}                    # name -> (ip, process)

    async def sync(self, names, ip):
        for name in list(self.procs):
            old_ip, proc = self.procs[name]
            if name not in names or old_ip != ip or proc.returncode is not None:
                self.kill(name)
        if not ip:
            return
        for name in names:
            if name not in self.procs:
                try:
                    proc = await asyncio.create_subprocess_exec(
                        'avahi-publish', '-a', '-R', name, ip,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    self.procs[name] = (ip, proc)
                except OSError as e:
                    log.warning('avahi-publish %s: %s', name, e)

    def kill(self, name):
        _, proc = self.procs.pop(name)
        if proc.returncode is None:
            proc.terminate()

    def stop(self):
        for name in list(self.procs):
            self.kill(name)


class Publisher(object):
    """the extra names through avahi when it runs (tools/arco-mdns.sh install), else through our own Responder;
    switches by itself when avahi comes or goes (check() once a minute)"""

    def __init__(self, hostname=None, ip_func=local_ip, avahi_check=avahi_running):
        self.responder = Responder(hostname, ip_func)
        self.avahi = AvahiAliases()
        self.avahi_check = avahi_check
        self.mode = None                   # 'avahi' / 'own'
        self.printer_name = None

    async def start(self):
        await self.check()

    def set_printer_name(self, name):
        self.printer_name = name
        self.responder.set_names(name)

    async def check(self):
        mode = 'avahi' if self.avahi_check() else 'own'
        if mode != self.mode:
            log.info('mDNS extra names through %s', 'avahi' if mode == 'avahi' else 'our own responder')
            if mode == 'avahi':
                if self.responder.transport:
                    self.responder.transport.close()
                    self.responder.transport = None
            else:
                self.avahi.stop()
                try:
                    await self.responder.start()
                except OSError as e:
                    log.warning('mDNS responder: %s', e)
            self.mode = mode
        self.responder.set_names(self.printer_name)
        if mode == 'avahi':
            await self.avahi.sync(self.responder.names, self.responder.current_ip())
        else:
            self.responder.check_ip()

    def stop(self):
        self.avahi.stop()
        if self.responder.transport:
            self.responder.transport.close()
