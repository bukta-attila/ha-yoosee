from __future__ import annotations

import asyncio
import logging
import os
import socket
import struct
import time
from dataclasses import replace

from . import iot
from .client import GwellError
from .cloud import P2PAccount
from .crypto import RC5
from .iot_media import MTP_MAGIC, mtp_link

_LOGGER = logging.getLogger(__name__)
_NAMES = {v: k[3:].lower() for k, v in vars(iot).items() if k.startswith("FT_")}
_NAMES.update({t + 1: _NAMES[t] + "_resp" for t in (iot.FT_DETECT, iot.FT_CERTIFY, iot.FT_LIST, iot.FT_HEARTBEAT, iot.FT_INIT_INFO)})

RESEND_S = 0.6
LIST_TIMEOUT_S = 5.0
DETECT_TIMEOUT_S = 5.0
CERTIFY_TIMEOUT_S = 10.0
INIT_TIMEOUT_S = 18.0
HEARTBEAT_RESEND_S = 2.0
HEARTBEAT_TIMEOUT_S = 20.0
HEARTBEAT_INTERVAL_S = 50
CALL_TIMEOUT_S = 6.0
AUTH_CODES = (1, 4)


class IotError(GwellError):
    pass


class IotAuthError(IotError):
    pass


class IotSession(asyncio.DatagramProtocol):

    def __init__(self, account: P2PAccount, *, list_host: str = iot.LIST_HOST, list_port: int = iot.LIST_PORT) -> None:
        if not account.access_id or not account.access_token:
            raise IotError("account has no IoTVideo credentials")
        self._tid = iot.term_id(account.access_id)
        self._token = bytes.fromhex(account.access_token)
        self._list = (list_host, list_port)
        self._seq = struct.unpack("<I", os.urandom(4))[0]
        self._pending: dict[int, tuple[int, asyncio.Future, bool]] = {}
        self._transport: asyncio.DatagramTransport | None = None
        self._heartbeat: asyncio.Task | None = None
        self._key: RC5 | None = None
        self._session_id = 0
        self._server: tuple[str, int] | None = None
        self.devices: list[iot.Device] = []
        self.srv_id = 0
        self.calls: dict[int, object] = {}
        self._call_lock = asyncio.Lock()
        self._ip = ""
        self._port = 0
        self.heartbeat_interval = HEARTBEAT_INTERVAL_S
        self.closed: asyncio.Future = asyncio.get_running_loop().create_future()

    @property
    def tid(self) -> int:
        return self._tid

    @property
    def alive(self) -> bool:
        return self._heartbeat is not None and not self.closed.done()

    def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self._transport.is_closing():
            self._transport.sendto(data, addr)

    async def call(self, **params) -> None:
        seq = self._next_seq()
        wire = iot.build_calling(self._session_id, self._key, seq, tid=self._tid, ip=self._ip, port=self._port, **params)
        async with self._call_lock:
            await self._request(wire, [self._server], iot.FT_CALLING, seq, CALL_TIMEOUT_S, ack_only=True)

    def hang_up(self, link_id: int, device_id: int) -> None:
        if self.alive:
            self.sendto(iot.build_hangup(self._session_id, self._key, self._next_seq(), link_id=link_id, tid=self._tid,
                                         device_id=device_id), self._server)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", 0))
        try:
            await self._login(loop)
            self._ip = await asyncio.to_thread(_local_ip, self._server)
        except (OSError, ValueError, struct.error) as e:
            self.close()
            raise IotError(f"IoTVideo sign-in failed ({type(e).__name__})") from e
        except BaseException:
            self.close()
            raise
        self._port = self._transport.get_extra_info("sockname")[1]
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
        _LOGGER.debug("server list: %d servers, ports %s", len(servers), [s.ports for s in servers])
        seq = self._next_seq()
        _, self._server = await self._request(iot.build_detect(self._tid, seq, _now_ms()),
                                              [(s.ip, s.ports[0]) for s in servers],
                                              iot.FT_DETECT, seq, DETECT_TIMEOUT_S)
        self.srv_id = next((s.srv_id for s in servers if s.ip == self._server[0]), 0)
        _LOGGER.debug("using server %d, port %d", self.srv_id, self._server[1])
        seq, material = self._next_seq(), os.urandom(32)
        frame, _ = await self._request(iot.build_certify(self._tid, self._token, seq, _now_ms(), material),
                                       [self._server], iot.FT_CERTIFY, seq, CERTIFY_TIMEOUT_S)
        error, session_id = iot.parse_certify_resp(frame.body)
        if error:
            raise IotAuthError(f"IoTVideo server refused the account (code {error})")
        self._key, self._session_id = RC5(material), session_id
        seq = self._next_seq()
        frame, _ = await self._request(iot.build_init_info(session_id, self._key, seq), [self._server],
                                       iot.FT_INIT_INFO, seq, INIT_TIMEOUT_S)
        error, self.devices = iot.parse_init_info_resp(frame.body)
        if error:
            raise IotError(f"IoTVideo sign-in refused (code {error})")
        _LOGGER.debug("signed in, %d cameras: %s", len(self.devices),
                      [f"online {d.online} status {d.status} server {d.srv_id}" for d in self.devices])

    async def _keep_alive(self) -> None:
        counter = 0
        try:
            while True:
                counter += 1
                seq = self._next_seq()
                frame, _ = await self._request(
                    iot.build_heartbeat(self._session_id, self._key, seq, counter, self._ip, self._port), [self._server],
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
                       resend: float = RESEND_S, *, ack_only: bool = False) -> tuple[iot.Frame, tuple[str, int]]:
        future = asyncio.get_running_loop().create_future()
        self._pending[ftype] = seq, future, ack_only
        try:
            async with asyncio.timeout(timeout):
                attempt = 0
                while True:
                    attempt += 1
                    _LOGGER.debug("send 0x%02x %s, try %d, %d bytes to %d addresses", ftype, _NAMES[ftype], attempt, len(wire),
                                  len(addrs))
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
        for _, future, _ in self._pending.values():
            if not future.done():
                future.set_exception(error)
        for call in list(self.calls.values()):
            call.fail(error)
        if not self.closed.done():
            self.closed.set_exception(error)
            self.closed.exception()
        self.close()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if data[:1] == MTP_MAGIC:
            if call := self.calls.get(mtp_link(data)):
                call.on_mtp(data, addr)
            return
        try:
            frame = iot.decode(data, self._key)
        except ValueError as e:
            _LOGGER.debug("dropped packet: %s (%s, %d bytes)", e, data[:2].hex(), len(data))
            return
        if frame.magic == iot.MAGIC_SESSION:
            foreign = frame.peer_id != self._session_id
        else:
            foreign = frame.peer_id != self._tid and frame.type == iot.FT_KICKOFF
            frame = replace(frame, peer_id=self._tid)
        if foreign:
            _LOGGER.debug("dropped frame 0x%02x for another session", frame.type)
            return
        _LOGGER.debug("got 0x%02x %s%s, seq %d, %d bytes, magic 0x%02x, flags 0x%08x", frame.type,
                      _NAMES.get(frame.type, ""), " ack" if frame.opt & iot.OPT_ACK else "", frame.seq, len(frame.body), frame.magic, frame.opt)
        if frame.needs_ack:
            self._transport.sendto(iot.build_ack(frame, self._key), addr)
        if frame.type == iot.FT_KICKOFF:
            self._fail(IotError("IoTVideo session was taken over by another sign-in"))
            return
        ack = bool(frame.opt & iot.OPT_ACK)
        if not ack and frame.type in (iot.FT_CALL_ROUTES, iot.FT_CALL_ERROR, iot.FT_INNER):
            self._on_call_frame(frame)
            return
        seq, future, ack_only = self._pending.get(frame.type if ack else frame.type - 1, (0, None, False))
        if future is None or future.done():
            if not ack and future is None:
                _LOGGER.debug("ignored frame 0x%02x, %d bytes", frame.type, len(frame.body))
            return
        if ack:
            code = struct.unpack_from("<H", frame.body, 2)[0]
            if frame.seq == seq and code:
                error = IotAuthError if frame.type == iot.FT_CERTIFY and code in AUTH_CODES else IotError
                future.set_exception(error(f"IoTVideo server rejected step 0x{frame.type:02x} (code {code})"))
            elif frame.seq == seq and ack_only:
                future.set_result((frame, addr))
        elif not frame.opt & iot.OPT_RESP or frame.ref == seq:
            future.set_result((frame, addr))

    def _on_call_frame(self, frame: iot.Frame) -> None:
        try:
            if frame.type == iot.FT_CALL_ROUTES:
                routes = iot.parse_call_routes(frame.body)
                if call := self.calls.get(routes.link_id):
                    call.on_routes(routes)
            elif frame.type == iot.FT_CALL_ERROR:
                device_id, code = iot.parse_call_error(frame.body)
                _LOGGER.debug("call status %d", code)
                for call in list(self.calls.values()):
                    if call.device_id == device_id:
                        call.on_error(code)
            elif (inner := iot.parse_inner(frame.body)) and inner[0] in iot.INNER_ENDINGS:
                if call := self.calls.get(inner[1]):
                    call.fail(IotError(f"camera ended the call (reason {inner[0]}, code {inner[2]})"))
        except (ValueError, IndexError, struct.error) as e:
            _LOGGER.debug("unreadable IoTVideo call frame 0x%02x, %d bytes (%s)", frame.type, len(frame.body), e)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _local_ip(server: tuple[str, int]) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(server)
        return s.getsockname()[0]
