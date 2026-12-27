# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Minimal Moonraker JSON-RPC client over the local Unix socket (stdlib only).

Moonraker's Unix socket (printer_data/comms/moonraker.sock) speaks plain JSON-RPC 2.0, one message per
frame, frames terminated by ETX (0x03). No HTTP/WebSocket layer, no extra packages, no relay port.

Behaviour this client must keep:
* never block the read loop (all handlers are scheduled, not awaited inline)
* reconnect on ANY disconnect, abrupt or clean, with backoff; re-identify and re-subscribe
* tolerate Moonraker starting after us
"""
import asyncio
import itertools
import json
import logging

log = logging.getLogger('arcoscreen.moonraker')
ETX = b'\x03'


def encode(obj):
    return json.dumps(obj, separators=(',', ':')).encode('utf-8') + ETX


def split_frames(buf):
    """returns (messages, rest)"""
    msgs = []
    while True:
        i = buf.find(ETX)
        if i < 0:
            return msgs, buf
        chunk, buf = buf[:i], buf[i + 1:]
        if chunk.strip():
            try:
                msgs.append(json.loads(chunk.decode('utf-8')))
            except ValueError:
                log.warning('bad frame from moonraker: %r', chunk[:120])


# not a Moonraker method: our own notification when the socket closed
LOST = 'arcoscreen_moonraker_lost'


class Moonraker(object):
    LOST = LOST

    def __init__(self, sock_path, on_notify, on_connect=None, client_name='arcoscreen', version='0.1'):
        """on_notify(method, params) for every notification; on_connect() coroutine after each (re)connect"""
        self.sock_path = sock_path
        self.on_notify = on_notify
        self.on_connect = on_connect
        self.client_name = client_name
        self.version = version
        self._ids = itertools.count(1)
        self._pending = {}
        self._writer = None
        self.connected = asyncio.Event()

    async def call(self, method, params=None, timeout=10.0):
        if not self.connected.is_set():
            await asyncio.wait_for(self.connected.wait(), timeout)
        rid = next(self._ids)
        fut = asyncio.get_event_loop().create_future()
        self._pending[rid] = fut
        msg = {'jsonrpc': '2.0', 'method': method, 'id': rid}
        if params is not None:
            msg['params'] = params
        self._writer.write(encode(msg))
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def gcode(self, script, timeout=3600.0):
        """runs a gcode script; returns when Klipper finished it (Moonraker semantics)"""
        log.info('gcode: %s', script.replace('\n', ' | '))
        return await self.call('printer.gcode.script', {'script': script}, timeout=timeout)

    def gcode_nowait(self, script):
        """fire and forget (button presses must never block the UI loop)"""
        task = asyncio.ensure_future(self.gcode(script))
        task.add_done_callback(_log_task_error)
        return task

    def _dispatch(self, msg):
        if 'id' in msg and ('result' in msg or 'error' in msg):
            fut = self._pending.get(msg['id'])
            if fut and not fut.done():
                if 'error' in msg:
                    fut.set_exception(RuntimeError(msg['error'].get('message', str(msg['error']))))
                else:
                    fut.set_result(msg['result'])
            return
        method = msg.get('method')
        if method:
            try:
                self.on_notify(method, msg.get('params') or [])
            except Exception:
                log.exception('notify handler failed for %s', method)

    async def run(self):
        backoff = 1.0
        while True:
            try:
                reader, self._writer = await asyncio.open_unix_connection(self.sock_path)
            except (OSError, AttributeError) as e:
                log.info('moonraker not reachable (%s), retry in %.0fs', e, backoff)
                await asyncio.sleep(backoff)
                # a local socket: trying every 2 s costs nothing, and at boot Moonraker comes up about 25 s after
                # us -- an 8-10 s backoff made the display wait that much longer (2026-11-09)
                backoff = min(backoff * 2, 2.0)
                continue
            backoff = 1.0
            log.info('connected to moonraker at %s', self.sock_path)
            self.connected.set()
            hello = asyncio.ensure_future(self._hello())
            hello.add_done_callback(_log_task_error)
            buf = b''
            try:
                while True:
                    data = await reader.read(65536)
                    if not data:
                        break
                    msgs, buf = split_frames(buf + data)
                    for m in msgs:
                        self._dispatch(m)
            except (OSError, asyncio.IncompleteReadError) as e:
                log.warning('moonraker connection lost: %s', e)
            finally:
                self.connected.clear()
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError('moonraker disconnected'))
                self._pending.clear()
                try:
                    self._writer.close()
                except Exception:
                    pass
            log.info('moonraker disconnected, reconnecting')
            try:
                self.on_notify(LOST, [])               # the display shows it (no buttons work until we are back)
            except Exception as e:
                log.error('on_notify(%s): %s', LOST, e)
            await asyncio.sleep(1.0)

    async def _hello(self):
        await self.call('server.connection.identify', {
            'client_name': self.client_name, 'version': self.version, 'type': 'display', 'url': ''})
        if self.on_connect:
            await self.on_connect()


def _log_task_error(task):
    if not task.cancelled() and task.exception():
        log.error('task failed: %s', task.exception())
