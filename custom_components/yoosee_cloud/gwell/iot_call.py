from __future__ import annotations

import asyncio
import logging
import os
import struct
import time
from collections.abc import AsyncIterator

from . import iot, iot_media, kcp
from .av import AudioUnit, VideoUnit
from .crypto import RC5
from .iot_session import IotError, IotSession

_LOGGER = logging.getLogger(__name__)

KCP_MTU = 888
KCP_WINDOW = 256
KCP_TICK_S = 0.01
ROUTES_TIMEOUT_S = 9.0
PATH_TIMEOUT_S = 8.0
ACCEPT_TIMEOUT_S = 12.0
ACCEPT_RESEND_S = 0.5
FAST_METERS = 4
METER_FAST_S = 0.1
METER_SLOW_S = 0.3
METER_LIVE_S = 2.0
KICK_AFTER_S = 3.0
IDLE_TIMEOUT_S = 15.0
QUEUE_RECORDS = 512
PENDING_CODES = (0, 8050)
CALL_ERRORS = {
    8000: "camera is offline",
    8001: "server does not know where the camera is connected",
    8002: "server does not know this camera",
    8060: "live view is disabled on the camera",
}


class IotCall:

    def __init__(self, session: IotSession, device_id: int) -> None:
        self._session = session
        self.device_id = device_id
        self.link_id = int.from_bytes(os.urandom(3), "little") or 1
        self._stream_id = int.from_bytes(os.urandom(4), "little") or 1
        self._mtp_key = os.urandom(8)
        self._key = RC5(self._mtp_key)
        self._param = iot_media.live_param()
        options = {"mtu": KCP_MTU, "snd_wnd": KCP_WINDOW, "rcv_wnd": KCP_WINDOW, "rcv_queue_limit": KCP_WINDOW}
        self._data = kcp.KCP(self.link_id, self._out, **options)
        self._control = kcp.KCP(self.link_id | 0x80000000, self._out, **options)
        self._data_reader = iot_media.RecordReader(self._key)
        self._control_reader = iot_media.RecordReader(self._key)
        loop = asyncio.get_running_loop()
        self._routes: asyncio.Future[iot.CallRoutes] = loop.create_future()
        self._path: asyncio.Future[tuple[tuple[str, int], bool]] = loop.create_future()
        self._accepted = loop.create_future()
        self._failed = loop.create_future()
        self._av: asyncio.Queue[bytes] = asyncio.Queue()
        self._candidates: list[tuple[tuple[str, int], bool]] = []
        self._round = 0
        self._tasks: list[asyncio.Task] = []

    async def open(self) -> None:
        self._session.calls[self.link_id] = self
        await self._session.call(link_id=self.link_id, device_id=self.device_id, mtp_key=self._mtp_key,
                                 stream_id=self._stream_id, param=self._param)
        _LOGGER.debug("call accepted by the server")
        routes = await self._wait(self._routes, ROUTES_TIMEOUT_S, "server sent no route to the camera")
        _LOGGER.debug("routes: lan %s, %d relay addresses", bool(routes.lan[1]), len(routes.relays))
        self._candidates = [(addr, True) for addr in routes.relays]
        if routes.lan[1] and routes.lan[0] != "0.0.0.0":
            self._candidates.insert(0, (routes.lan, False))
        if not self._candidates:
            raise IotError("server offered no route to the camera")
        self._tasks = [asyncio.create_task(self._meter_loop()), asyncio.create_task(self._kcp_loop())]
        _, relayed = await self._wait(self._path, PATH_TIMEOUT_S, "no route to the camera answered")
        _LOGGER.debug("connected over %s in round %d", "relay" if relayed else "lan", self._round)
        async with asyncio.timeout(ACCEPT_TIMEOUT_S) as limit:
            try:
                while not self._accepted.done():
                    self._control.send(iot_media.build_control(self._stream_id, iot_media.CMD_INIT, self._param))
                    await asyncio.wait([self._accepted, self._failed], timeout=ACCEPT_RESEND_S,
                                       return_when=asyncio.FIRST_COMPLETED)
                    self._check()
            except asyncio.CancelledError:
                if limit.expired():
                    raise IotError("camera did not answer the live view request") from None
                raise
        self._data.send(iot_media.build_control(self._stream_id, iot_media.CMD_START, self._param))
        _LOGGER.debug("live view accepted")

    async def units(self) -> AsyncIterator[VideoUnit | AudioUnit]:
        parser = iot_media.MediaParser()
        audio = None
        kicked = False
        last = time.monotonic()
        while True:
            try:
                data = await asyncio.wait_for(self._av.get(), 1)
            except TimeoutError:
                self._check()
                idle = time.monotonic() - last
                if idle > IDLE_TIMEOUT_S:
                    raise IotError("camera stopped sending the picture" if parser.version else "camera sent no picture") from None
                if not parser.version and not kicked and idle > KICK_AFTER_S:
                    kicked = True
                    _LOGGER.debug("no data yet, sending the extra start frame")
                    self._data.send(iot_media.build_kick(self._key))
                continue
            last = time.monotonic()
            for item in parser.feed(data):
                if isinstance(item, iot_media.StreamFormat):
                    audio = item.audio
                    _LOGGER.debug("stream v%d: video %s, audio %s, %s", parser.version, item.video, audio, item.detail)
                elif not isinstance(item, AudioUnit) or audio == "amr":
                    yield item

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._session.calls.pop(self.link_id, None):
            self._session.hang_up(self.link_id, self.device_id)

    def fail(self, error: IotError) -> None:
        if not self._failed.done():
            self._failed.set_result(error)

    def on_routes(self, routes: iot.CallRoutes) -> None:
        if not self._routes.done():
            self._routes.set_result(routes)

    def on_error(self, code: int) -> None:
        if code not in PENDING_CODES:
            self.fail(IotError(f"{CALL_ERRORS.get(code, 'camera refused the call')} (code {code})"))

    def _check(self) -> None:
        if self._failed.done():
            raise self._failed.result()

    async def _wait(self, future: asyncio.Future, timeout: float, message: str):
        await asyncio.wait([future, self._failed], timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        self._check()
        if not future.done():
            raise IotError(message)
        return future.result()

    def _send_mtp(self, payload: bytes, kind: int, addr: tuple[str, int], relayed: bool) -> None:
        kind |= iot_media.MTP_RELAY if relayed else iot_media.MTP_DIRECT
        self._session.sendto(iot_media.build_mtp(payload, kind, self.device_id if relayed else None), addr)

    def _out(self, data: bytes) -> None:
        if self._path.done():
            addr, relayed = self._path.result()
            self._send_mtp(data, 0, addr, relayed)

    async def _meter_loop(self) -> None:
        while True:
            self._round += 1
            live = self._path.done()
            for addr, relayed in [self._path.result()] if live else self._candidates:
                route = iot_media.ROUTE_RELAY if relayed else iot_media.ROUTE_LAN
                self._send_mtp(iot_media.build_meter(self.link_id, self._session.tid, self.device_id, self._round,
                                                     int(time.time() * 1000), route, self._stream_id, live),
                               iot_media.MTP_CONTROL, addr, relayed)
            if live:
                await asyncio.sleep(METER_LIVE_S)
            else:
                await asyncio.wait([self._path], timeout=METER_FAST_S if self._round < FAST_METERS else METER_SLOW_S)

    async def _kcp_loop(self) -> None:
        while True:
            if self._path.done():
                now = int(time.monotonic() * 1000) & 0xFFFFFFFF
                self._data.update(now)
                self._control.update(now)
                self._drain()
                if self._data.dead or self._control.dead:
                    self.fail(IotError("connection to the camera was lost"))
                    return
            await asyncio.sleep(KCP_TICK_S)

    def on_mtp(self, data: bytes, addr: tuple[str, int]) -> None:
        kind, payload = iot_media.parse_mtp(data)
        relayed = bool(kind & 0x60)
        if not kind & iot_media.MTP_CONTROL:
            self._control.input(payload)
            self._data.input(payload)
            self._drain()
        elif payload[1] == iot_media.METER_REQUEST:
            self._send_mtp(iot_media.meter_ack(payload), iot_media.MTP_CONTROL, addr, relayed)
        elif payload[1] == iot_media.METER_ACK and not self._path.done() and (addr, relayed) in self._candidates:
            self._path.set_result((addr, relayed))

    def _drain(self) -> None:
        try:
            while (message := self._control.recv()) is not None:
                self._on_records(self._control_reader.feed(message))
            while self._av.qsize() < QUEUE_RECORDS and (message := self._data.recv()) is not None:
                self._on_records(self._data_reader.feed(message))
        except (ValueError, struct.error) as e:
            self.fail(IotError(f"unreadable data from the camera ({e})"))

    def _on_records(self, records: list[tuple[int, bytes]]) -> None:
        for kind, body in records:
            if kind == iot_media.TLV_AV:
                self._av.put_nowait(body)
            elif kind == iot_media.TLV_CONTROL:
                stream_id, command, reason = struct.unpack_from("<3I", body)
                if stream_id != self._stream_id:
                    continue
                if command == iot_media.CMD_ACCEPT and not self._accepted.done():
                    self._accepted.set_result(None)
                elif command == iot_media.CMD_REJECT:
                    self.fail(IotError(f"camera refused the live view (reason {reason})"))
                elif command == iot_media.CMD_CLOSE:
                    self.fail(IotError("camera closed the live view"))
