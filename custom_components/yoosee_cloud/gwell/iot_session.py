from __future__ import annotations

import asyncio
import os
import socket
import struct
import time

from . import iot
from .cloud import P2PAccount
from .crypto import RC5

RESEND_S = 0.6
LIST_TIMEOUT_S = 5.0
DETECT_TIMEOUT_S = 5.0
CERTIFY_TIMEOUT_S = 10.0
INIT_TIMEOUT_S = 18.0
HEARTBEAT_RESEND_S = 2.0
HEARTBEAT_TIMEOUT_S = 20.0
HEARTBEAT_INTERVAL_S = 50


class IotError(Exception):
    pass


class IotSession(asyncio.DatagramProtocol):

    def __init__(self, account: P2PAccount, *, list_host: str = iot.LIST_HOST, list_port: int = iot.LIST_PORT) -> None:
        if not account.access_id or not account.access_token:
            raise IotError("account has no IoTVideo credentials")
        self._tid = iot.term_id(account.access_id)
        self._token = bytes.fromhex(account.access_token)
        self._list = (list_host, list_port)
        self._seq = struct.unpack("<I", os.urandom(4))[0]
        self._pending: dict[int, tuple[int, asyncio.Future]] = {}
        self._transport: asyncio.DatagramTransport | None = None
        self._heartbeat: asyncio.Task | None = None
        self._key: RC5 | None = None
        self._session_id = 0
        self._server: tuple[str, int] | None = None
        self.devices: list[iot.Device] = []
        self.heartbeat_interval = HEARTBEAT_INTERVAL_S
        self.closed: asyncio.Future = asyncio.get_running_loop().create_future()

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", 0))
        try:
            await self._login(loop)
        except (OSError, ValueError, struct.error) as e:
            self.close()
            raise IotError(f"IoTVideo sign-in failed ({type(e).__name__})") from e
        except BaseException:
            self.close()
            raise
        self._heartbeat = asyncio.create_task(self._keep_alive())

    def close(self) -> None:
        if self._heartbeat:
            self._heartbeat.cancel()
        if self._transport:
            self._transport.close()
        if not self.closed.done():
            self.closed.set_result(None)

    async def _login(self, loop: asyncio.AbstractEventLoop) -> None:
        host, port = self._list
        infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
        seq = self._next_seq()
        frame, _ = await self._request(iot.build_list(self._tid, seq), [i[4] for i in infos],
                                       iot.FT_LIST, seq, LIST_TIMEOUT_S)
        servers = iot.parse_list_resp(frame.body)
        seq = self._next_seq()
        _, self._server = await self._request(iot.build_detect(self._tid, seq, _now_ms()),
                                              [(s.ip, s.ports[0]) for s in servers],
                                              iot.FT_DETECT, seq, DETECT_TIMEOUT_S)
        seq, material = self._next_seq(), os.urandom(32)
        frame, _ = await self._request(iot.build_certify(self._tid, self._token, seq, _now_ms(), material),
                                       [self._server], iot.FT_CERTIFY, seq, CERTIFY_TIMEOUT_S)
        error, session_id = iot.parse_certify_resp(frame.body)
        if error:
            raise IotError(f"IoTVideo server refused the account (code {error})")
        self._key, self._session_id = RC5(material), session_id
        seq = self._next_seq()
        frame, _ = await self._request(iot.build_init_info(session_id, self._key, seq), [self._server],
                                       iot.FT_INIT_INFO, seq, INIT_TIMEOUT_S)
        error, self.devices = iot.parse_init_info_resp(frame.body)
        if error:
            raise IotError(f"IoTVideo sign-in refused (code {error})")

    async def _keep_alive(self) -> None:
        ip = await asyncio.to_thread(_local_ip, self._server)
        port = self._transport.get_extra_info("sockname")[1]
        counter = 0
        try:
            while True:
                counter += 1
                seq = self._next_seq()
                frame, _ = await self._request(
                    iot.build_heartbeat(self._session_id, self._key, seq, counter, ip, port), [self._server],
                    iot.FT_HEARTBEAT, seq, HEARTBEAT_TIMEOUT_S, HEARTBEAT_RESEND_S)
                if len(frame.body) > 9 and 10 <= frame.body[9] <= 60:
                    self.heartbeat_interval = frame.body[9]
                await asyncio.sleep(self.heartbeat_interval)
        except IotError as e:
            self._fail(e)

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFFFFFF
        return self._seq

    async def _request(self, wire: bytes, addrs: list, ftype: int, seq: int, timeout: float,
                       resend: float = RESEND_S) -> tuple[iot.Frame, tuple[str, int]]:
        future = asyncio.get_running_loop().create_future()
        self._pending[ftype] = seq, future
        try:
            async with asyncio.timeout(timeout):
                while True:
                    for addr in addrs:
                        self._transport.sendto(wire, addr)
                    done, _ = await asyncio.wait([future], timeout=resend)
                    if done:
                        return future.result()
        except TimeoutError:
            raise IotError(f"no answer from the IoTVideo server (step 0x{ftype:02x})") from None
        finally:
            del self._pending[ftype]

    def _fail(self, error: IotError) -> None:
        for _, future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        if not self.closed.done():
            self.closed.set_exception(error)
            self.closed.exception()
        self.close()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            frame = iot.decode(data, self._key)
        except ValueError:
            return
        if frame.peer_id != (self._session_id if frame.magic == iot.MAGIC_SESSION else self._tid):
            return
        if frame.needs_ack:
            self._transport.sendto(iot.build_ack(frame, self._key), addr)
        if frame.type == iot.FT_KICKOFF:
            self._fail(IotError("IoTVideo session was taken over by another sign-in"))
            return
        ack = bool(frame.opt & iot.OPT_ACK)
        seq, future = self._pending.get(frame.type if ack else frame.type - 1, (0, None))
        if future is None or future.done():
            return
        if ack:
            code = struct.unpack_from("<H", frame.body, 2)[0]
            if frame.seq == seq and code:
                future.set_exception(IotError(f"IoTVideo server rejected step 0x{frame.type:02x} (code {code})"))
        elif not frame.opt & iot.OPT_RESP or frame.ref == seq:
            future.set_result((frame, addr))


def _now_ms() -> int:
    return int(time.time() * 1000)


def _local_ip(server: tuple[str, int]) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(server)
        return s.getsockname()[0]
