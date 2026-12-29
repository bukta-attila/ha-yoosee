from __future__ import annotations

import asyncio
import logging
import secrets
import struct
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import export, local
from .cloud_devices import DeviceListError, fetch_device_list, parse_device_password
from .const import (
    CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_DEVICE_ID, CONF_LIVE, CONF_LOGIN_REGION, CONF_P2P, CONF_RTSP_PASSWORD,
    CONF_SOURCE, DAYLIST_IOT_DAYS, DAYLIST_SEARCH_DAYS, DISCOVERY_TTL_S, DOMAIN, EXPORT_TTL_S, IDLE_CALL_S, IDLE_CLIENT_S, KEYFRAME_TIMEOUT_S, LIST_TTL_PAST_S,
    LIST_TTL_TODAY_S, LIVE_AUDIO_WAIT_US, LIVE_GOP_MAX, LIVE_QUEUE, RTSP_FALLBACK_S, RTSP_SNAPSHOT_TIMEOUT_S, RTSP_TRANSPORTS, SOURCE_AUTO, SOURCE_CLOUD, SOURCE_LOCAL,
    SUBENTRY_CAMERA,
)
from .gwell import gute, iot_playback
from .gwell.audio import AacEncoder, AdtsReader
from .gwell.av import AudioUnit
from .gwell.client import Camera, GwellClient, GwellError, SessionExpired
from .gwell.flv import FlvMuxer
from .gwell.iot import is_iot_device
from .gwell.iot_call import IotCall
from .gwell.iot_session import IotAuthError, IotSession
from .gwell.playback import Unsupported, stream_fmp4, stream_live, units_fmp4
from .login import LoginFailed, LoginUnavailable, account_from_dict, account_login, account_to_dict, load_app_keys

_LOGGER = logging.getLogger(__name__)
LOGGED_UNITS = 20


def camera_subentries(entry: ConfigEntry) -> dict:
    return {s.subentry_id: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_CAMERA}


class Account:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._lock = asyncio.Lock()
        self._list: dict | None = None
        self._addr_lock = asyncio.Lock()
        self._addrs: dict[int, str] = {}
        self._addr_at: float | None = None
        self._iot: IotSession | None = None
        self._iot_lock = asyncio.Lock()
        self._iot_users = 0
        self.connecting = asyncio.Lock()
        self._gwell: GwellClient | None = None
        self.options = dict(entry.options)
        subentries = camera_subentries(entry)
        self.subentry_state = {sid: dict(s.data) for sid, s in subentries.items()}
        self.cameras = {int(s.data[CONF_DEVICE_ID]): Controller(self, int(s.data[CONF_DEVICE_ID]), s)
                        for s in subentries.values()}

    async def account(self, force: bool = False):
        d = self.entry.data
        acc = None if force else account_from_dict(d.get(CONF_P2P))
        if acc is None or not acc.access_id or not acc.access_token:
            keys = await asyncio.to_thread(load_app_keys, self.entry.options)
            try:
                acc = await account_login(keys, d[CONF_ACCOUNT], d[CONF_ACCOUNT_PASSWORD], d[CONF_LOGIN_REGION])
            except LoginFailed:
                _LOGGER.warning("Yoosee sign-in was rejected, asking for the password again")
                self.entry.async_start_reauth(self.hass)
                raise
            self.hass.config_entries.async_update_entry(self.entry, data={**d, CONF_P2P: account_to_dict(acc)})
        return acc

    async def device_list(self, force: bool = False) -> dict:
        async with self._lock:
            if self._list is None or force:
                keys = await asyncio.to_thread(load_app_keys, self.entry.options)
                d = self.entry.data
                for relogin in (False, True):
                    acc = await self.account(relogin)
                    try:
                        self._list = await fetch_device_list(acc, keys, d[CONF_ACCOUNT], d[CONF_LOGIN_REGION])
                        break
                    except DeviceListError:
                        if relogin:
                            raise
                        _LOGGER.debug("camera list refused, signing in again")
            return self._list

    async def password(self, dev_id: int) -> str:
        acc = await self.account()
        return parse_device_password(await self.device_list(), dev_id, acc.legacy_user_id or "")

    async def address(self, dev_id: int, force: bool = False) -> str | None:
        async with self._addr_lock:
            if force or self._addr_at is None or time.monotonic() - self._addr_at > DISCOVERY_TTL_S:
                try:
                    found = await local.discover(dev_id)
                except OSError as e:
                    _LOGGER.debug("discovery failed: %s", e)
                    found = {}
                if self._addr_at is None or self._addrs.get(dev_id) != found.get(dev_id):
                    _LOGGER.debug("local network: %d cameras answered, this one %s", len(found), dev_id in found)
                self._addrs.pop(dev_id, None)
                self._addrs.update(found)
                self._addr_at = time.monotonic()
            return self._addrs.get(dev_id)

    async def _iot_sign_in(self) -> IotSession:
        session = IotSession(await self.account())
        try:
            await session.start()
        except IotAuthError:
            session = IotSession(await self.account(force=True))
            await session.start()
        return session

    @asynccontextmanager
    async def iot_session(self) -> AsyncIterator[IotSession]:
        self._iot_users += 1
        try:
            async with self._iot_lock:
                if self._iot is None or not self._iot.alive:
                    self._iot = await self._iot_sign_in()
            yield self._iot
        finally:
            self._iot_users -= 1
            if not self._iot_users and self._iot:
                self._iot.close()
                self._iot = None

    async def iot_units(self, dev_id: int, playback: bytes | None = None) -> AsyncIterator:
        async with self.iot_session() as session:
            call = IotCall(session, dev_id, playback)
            try:
                await call.open()
                async for unit in call.units():
                    yield unit
            finally:
                await call.close()

    async def gwell(self) -> GwellClient:
        async with self.connecting:
            if self._gwell and (self._gwell.alive or any(c.media for c in self._gwell.cameras.values())):
                return self._gwell
            if self._gwell:
                await self._gwell.stop()
                self._gwell = None
            for force in (False, True):
                c = GwellClient(await self.account(force))
                try:
                    await c.start()
                except SessionExpired:
                    if force:
                        raise
                    continue
                self._gwell = c
                return c
        raise GwellError("unreachable")

    async def gwell_idle(self) -> None:
        async with self.connecting:
            if self._gwell and not self._gwell.cameras:
                await self._gwell.stop()
                self._gwell = None

    async def shutdown(self) -> None:
        for c in self.cameras.values():
            await c.shutdown()
        await self.gwell_idle()


async def _empty() -> AsyncIterator[bytes]:
    return
    yield


async def _resume(first: bytes, gen: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    try:
        yield first
        async for chunk in gen:
            yield chunk
    finally:
        await gen.aclose()


class Controller:
    def __init__(self, account: Account, dev_id: int, subentry) -> None:
        self.hub = account
        self.hass = account.hass
        self.entry = account.entry
        self.subentry = subentry
        self.dev_id = dev_id
        self._device_password: str | None = None
        self.client: Camera | None = None
        self._lock = asyncio.Lock()
        self._cache: dict[str, tuple[float, object]] = {}
        self._last_use = time.monotonic()
        self._active: asyncio.Task | None = None
        self._streams = 0
        self._idle_task: asyncio.Task | None = None
        self.state = "idle"
        self._live: asyncio.Task | None = None
        self._subs: set[asyncio.Queue] = set()
        self._head: bytes | None = None
        self._gop: list[bytes] = []
        self._gop_size = 0
        self.keyframe: bytes | None = None
        self.keyframe_codec = "h264"
        self.keyframe_seq = 0
        self.ffmpeg = "ffmpeg"
        self._rtsp_failed_at: float | None = None
        self.rtsp_lock = asyncio.Lock()
        self.rtsp_live = 0
        self.rtsp_transport = RTSP_TRANSPORTS[0]
        self._rtsp_snapshot: asyncio.Task | None = None
        self._live_error: str | None = None
        self.job: export.Export | None = None

    @property
    def name(self) -> str:
        return self.subentry.title or str(self.dev_id)

    @property
    def is_iot(self) -> bool:
        return is_iot_device(self.dev_id)

    @property
    def live_camera(self) -> str | None:
        return self.subentry.data.get(CONF_LIVE)

    @property
    def source(self) -> str:
        return self.subentry.data.get(CONF_SOURCE, SOURCE_AUTO)

    @property
    def _rtsp_paused(self) -> bool:
        failed = self._rtsp_failed_at
        return self.source == SOURCE_AUTO and failed is not None and time.monotonic() - failed < RTSP_FALLBACK_S

    async def rtsp_url(self, fresh: bool = False) -> str | None:
        if self.source == SOURCE_CLOUD or self._rtsp_paused:
            return None
        if not (host := await self.hub.address(self.dev_id, force=fresh or bool(self._rtsp_failed_at))):
            return None
        password = self.subentry.data.get(CONF_RTSP_PASSWORD)
        if not password:
            try:
                password = await self.hub.password(self.dev_id)
            except LoginUnavailable as e:
                _LOGGER.debug("no device password for rtsp: %s", e)
                return None
        return local.rtsp_url(host, password)

    async def rtsp_moved(self) -> bool:
        old = self.hub._addrs.get(self.dev_id)
        return await self.hub.address(self.dev_id, force=True) not in (None, old)

    def rtsp_ok(self) -> None:
        if self._rtsp_failed_at:
            _LOGGER.info("camera %s: local live view works again", self.dev_id)
        self._rtsp_failed_at = None

    def rtsp_broken(self) -> None:
        if not self._rtsp_failed_at:
            _LOGGER.warning("camera %s: no picture over local RTSP, %s", self.dev_id,
                            "using the cloud" if self.source == SOURCE_AUTO else "will retry")
        self._rtsp_failed_at = time.monotonic()

    @property
    def exporting(self) -> bool:
        return self.job is not None and self.job.state == "running"

    @property
    def live(self) -> bool:
        return self._live is not None and not self._live.done()

    def _busy(self) -> bool:
        return self._active is not None and not self._active.done()

    async def _client(self) -> Camera:
        self._last_use = time.monotonic()
        async with self._lock:
            if self.client and self.client.alive:
                return self.client
            if self.client:
                await self.client.close()
                self.client = None
            self.state = "connecting"
            try:
                if self._device_password is None:
                    self._device_password = await self.hub.password(self.dev_id)
                gw = await self.hub.gwell()
            except Exception:
                self.state = "error"
                raise
            self.client = gw.camera(self.dev_id, self._device_password)
            self.state = "ready"
            self._ensure_idle_watch()
            return self.client

    def _ensure_idle_watch(self) -> None:
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = self.entry.async_create_background_task(self.hass, self._idle_watch(), "yoosee idle")

    async def _idle_watch(self) -> None:
        while self.client:
            await asyncio.sleep(10)
            idle = time.monotonic() - self._last_use
            c = self.client
            if c is None or self._streams:
                continue
            if c.media and idle > IDLE_CALL_S:
                await c.media.close()
            if idle > IDLE_CLIENT_S:
                async with self._lock:
                    if self.client is c and not self._streams:
                        await c.close()
                        self.client = None
                        self.state = "idle"
                await self.hub.gwell_idle()

    def _cached(self, key: str, ttl: float):
        hit = self._cache.get(key)
        return hit[1] if hit and time.monotonic() - hit[0] < ttl else None

    async def days(self) -> list[date]:
        if (hit := self._cached("days", LIST_TTL_TODAY_S)) is not None:
            return hit
        today = dt_util.now().date()
        if self.is_iot:
            found = [datetime.fromtimestamp(r.start_ms / 1000, UTC).date() for r in await self._iot_records(
                iot_playback.CMD_DATE_LIST, today - timedelta(days=DAYLIST_IOT_DAYS), today)]
        else:
            found = await (await self._client()).day_list(today, DAYLIST_SEARCH_DAYS)
        days = sorted(set(found))
        self._cache["days"] = (time.monotonic(), days)
        _LOGGER.debug("recordings on %d days", len(days))
        return days

    async def recordings(self, day: date) -> list[gute.Recording]:
        key = "rec:" + day.isoformat()
        ttl = LIST_TTL_TODAY_S if day >= dt_util.now().date() else LIST_TTL_PAST_S
        if (hit := self._cached(key, ttl)) is not None:
            return hit
        if self.is_iot:
            found = [gute.Recording(dt_util.as_local(datetime.fromtimestamp(r.start_ms / 1000, UTC)).replace(tzinfo=None),
                                    r.duration_ms // 1000, r.rec_type, struct.pack("<Q", r.start_ms))
                     for r in await self._iot_records(iot_playback.CMD_LIST, day, day)]
        else:
            found = await (await self._client()).record_list(day)
        recs = sorted(found, key=lambda r: r.start)
        self._cache[key] = (time.monotonic(), recs)
        _LOGGER.debug("%d recordings on %s", len(recs), day)
        return recs

    async def _iot_records(self, cmd: int, first: date, last: date) -> list[iot_playback.Record]:
        start, end = (int(dt_util.start_of_local_day(d).timestamp() * 1000) for d in (first, last + timedelta(days=1)))
        async with self.hub.iot_session() as session:
            return await session.records(self.dev_id, cmd, start, end)

    async def stop_stream(self, old: asyncio.Task | None = None) -> None:
        old = old or self._active
        if old and not old.done() and old is not asyncio.current_task():
            old.cancel()
            await asyncio.wait([old], timeout=5)

    async def stop_live(self) -> None:
        task = self._live
        if task and not task.done():
            task.cancel()
            await asyncio.wait([task], timeout=5)

    async def _media(self):
        c = await self._client()
        for attempt in (0, 1):
            try:
                return await c.call()
            except GwellError:
                if attempt:
                    raise
                if c.media:
                    await c.media.close()

    async def stream(self, descriptor: bytes, offset_s: int = 0) -> AsyncIterator[bytes]:
        old = self._active
        me = asyncio.current_task()
        self._active = me
        self._streams += 1
        try:
            if old:
                await self.stop_stream(old)
            await self.stop_live()
            if self.is_iot:
                file_ms, = struct.unpack("<Q", descriptor)
                param = iot_playback.build_playback_param(file_ms, file_ms + offset_s * 1000)
                gen = units_fmp4(self.hub.iot_units(self.dev_id, param), offset_s, self.ffmpeg)
            else:
                gen = stream_fmp4(await self._media(), descriptor, offset_s, ffmpeg=self.ffmpeg)
            self.state = "streaming"
            try:
                async for chunk in gen:
                    self._last_use = time.monotonic()
                    yield chunk
            finally:
                await gen.aclose()
        finally:
            self._streams -= 1
            if self._active is me:
                self._active = None
                self.state = "ready" if self.client else "idle"

    async def export(self, start: datetime, seconds: int) -> export.Export:
        await self.export_drop()
        parts = export.pieces(await self.recordings(start.date()), start, start + timedelta(seconds=seconds))
        if not parts:
            raise GwellError("no recording in range")
        job = export.Export(secrets.token_hex(8), start, sum(p[2] for p in parts),
                            Path(self.hass.config.path(f".{DOMAIN}")) / str(self.dev_id), parts)
        self.job = job
        _LOGGER.debug("export %s from %s, %d s in %d parts", job.id, start, job.seconds, len(parts))
        job.task = self.entry.async_create_background_task(self.hass, self._export(job), "yoosee export")
        return job

    async def _export(self, job: export.Export) -> None:
        files = []
        try:
            await asyncio.to_thread(export.reset_dir, job.dir)
            base = 0
            for i, (desc, off, dur) in enumerate(job.parts):
                files.append(job.dir / f"{job.id}.{i}.mp4")
                gen = self.stream(desc, off)
                try:
                    await export.write_part(self.ffmpeg, gen, files[-1], dur,
                                            lambda s, b=base, d=dur: setattr(job, "done", b + min(s, d)))
                finally:
                    await gen.aclose()
                base += dur
            await export.join(self.ffmpeg, files, job.file)
            job.size = (await asyncio.to_thread(job.file.stat)).st_size
            job.done, job.state = job.seconds, "done"
            _LOGGER.debug("export %s done, %d bytes", job.id, job.size)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            _LOGGER.warning("camera %s: export failed: %s", self.dev_id, e)
            job.state = "error"
        finally:
            for f in files + [job.file.with_suffix(".txt")]:
                await asyncio.to_thread(f.unlink, True)
        if job.state != "done":
            return
        await asyncio.sleep(EXPORT_TTL_S)
        if self.job is job:
            self.job = None
        await asyncio.to_thread(job.file.unlink, True)

    async def export_drop(self) -> None:
        job, self.job = self.job, None
        if job is None:
            return
        _LOGGER.debug("export %s removed while %s", job.id, job.state)
        if job.task and not job.task.done():
            job.task.cancel()
            await asyncio.wait([job.task], timeout=10)
        await asyncio.to_thread(job.file.unlink, True)

    def _rtsp_transports(self) -> list[str]:
        return sorted(RTSP_TRANSPORTS, key=lambda t: t != self.rtsp_transport)

    def _rtsp_works(self, what: str, transport: str, started: float) -> None:
        _LOGGER.debug("camera %s: %s has video over rtsp %s after %.1f s", self.dev_id, what, transport, time.monotonic() - started)
        self.rtsp_transport = transport

    def _rtsp_no_video(self, what: str, transport: str, started: float) -> None:
        _LOGGER.debug("camera %s: %s has no video over rtsp %s after %.1f s", self.dev_id, what, transport, time.monotonic() - started)

    async def _rtsp_jpeg(self, url: str) -> bytes | None:
        try:
            async with asyncio.timeout(RTSP_SNAPSHOT_TIMEOUT_S):
                for transport in self._rtsp_transports():
                    started = time.monotonic()
                    if image := await local.rtsp_jpeg(self.ffmpeg, url, transport):
                        self._rtsp_works("snapshot", transport, started)
                        return image
                    self._rtsp_no_video("snapshot", transport, started)
        except TimeoutError:
            _LOGGER.debug("camera %s: snapshot over rtsp timed out", self.dev_id)
        return None

    async def rtsp_snapshot(self, url: str) -> bytes | None:
        if self.rtsp_live:
            return None
        self._rtsp_snapshot = asyncio.create_task(self._rtsp_jpeg(url))
        try:
            return await self._rtsp_snapshot
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return None
        finally:
            self._rtsp_snapshot = None

    async def rtsp_stream(self, url: str) -> AsyncIterator[bytes]:
        self.rtsp_live += 1
        try:
            if self._rtsp_snapshot:
                self._rtsp_snapshot.cancel()
            async with self.rtsp_lock:
                if self._rtsp_paused:
                    return
            for transport in self._rtsp_transports():
                started = time.monotonic()
                _LOGGER.debug("camera %s: live view tries rtsp %s", self.dev_id, transport)
                found = False
                async for chunk in local.rtsp_ts(self.ffmpeg, url, transport):
                    if not found:
                        found = True
                        self._rtsp_works("live view", transport, started)
                    yield chunk
                if found:
                    return
                self._rtsp_no_video("live view", transport, started)
        finally:
            self.rtsp_live -= 1

    async def live_source(self) -> tuple[AsyncIterator[bytes], str, str]:
        why = "no address or password" if self.source == SOURCE_LOCAL else None
        if url := await self.rtsp_url():
            gen = self.rtsp_stream(url)
            async for first in gen:
                return _resume(first, gen), "mpegts", "local RTSP"
            if self.source != SOURCE_LOCAL:
                self.rtsp_broken()
            why = "no video"
        if why:
            _LOGGER.debug("camera %s: no local live view, %s, %s", self.dev_id, why,
                          "local only" if self.source == SOURCE_LOCAL else "using the cloud")
        if self.source == SOURCE_LOCAL:
            return _empty(), "mpegts", "local RTSP"
        return self.live_stream(), "flv", "cloud"

    async def live_stream(self) -> AsyncIterator[bytes]:
        if self._busy():
            raise GwellError("playback in progress")
        q: asyncio.Queue = asyncio.Queue(LIVE_QUEUE)
        if self.live:
            if self._head:
                q.put_nowait((self._head, None))
            for t in self._gop:
                q.put_nowait((t, bool(t is self._gop[0])))
        else:
            self._live = self.entry.async_create_background_task(self.hass, self._run_live(), "yoosee live")
        self._subs.add(q)
        self._streams += 1
        started = False
        try:
            while True:
                item = await q.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                data, key = item
                if key is False and not started:
                    continue
                started = started or bool(key)
                self._last_use = time.monotonic()
                yield data
        finally:
            self._subs.discard(q)
            self._streams -= 1
            if not self._subs and self._live and not self._live.done():
                self._live.cancel()

    def _send(self, item) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                _LOGGER.debug("live consumer too slow, dropped")
                self._subs.discard(q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)

    def _emit(self, data: bytes, key: bool | None) -> None:
        if key:
            self._gop, self._gop_size = [data], len(data)
        elif key is False and self._gop and self._gop_size + len(data) <= LIVE_GOP_MAX:
            self._gop.append(data)
            self._gop_size += len(data)
        elif key is False:
            self._gop, self._gop_size = [], 0
        self._send((data, key))

    async def _run_live(self) -> None:
        self._head, self._gop, self._gop_size = None, [], 0
        self.keyframe = None
        mux = FlvMuxer()
        enc = None
        pending = []
        units = 0
        end = None

        def on_aac(pts: int, aac: bytes) -> None:
            if (data := mux.feed_audio(pts, aac)) is not None:
                self._emit(data, False)

        try:
            gen = self.hub.iot_units(self.dev_id) if self.is_iot else stream_live(await self._media())
            self.state = "streaming"
            try:
                async for unit in gen:
                    self._last_use = time.monotonic()
                    units += 1
                    if units <= LOGGED_UNITS:
                        data = unit.frames[0] if isinstance(unit, AudioUnit) else unit.data
                        _LOGGER.debug("%s %d: pts %d, %d bytes, %s", type(unit).__name__, units, unit.pts, len(data),
                                      data[:32].hex())
                    if isinstance(unit, AudioUnit):
                        if enc is None and mux.head is None:
                            enc = AdtsReader(unit, on_aac) if unit.codec == "aac" else AacEncoder(self.ffmpeg, on_aac)
                            mux.audio = await enc.start()
                        if mux.audio:
                            enc.feed(unit)
                        continue
                    pending.append(unit)
                    if enc is None and mux.head is None and unit.pts - pending[0].pts < LIVE_AUDIO_WAIT_US:
                        continue
                    for u in pending:
                        for data, key in mux.feed(u):
                            if key is None:
                                self._head = mux.head
                            elif key:
                                self.keyframe = b"".join(b"\0\0\0\1" + n for n in mux.params) + u.data
                                self.keyframe_codec = u.codec
                                if self._live_error:
                                    _LOGGER.info("camera %s: live view works again", self.name)
                                self._live_error = None
                                self.keyframe_seq += 1
                            self._emit(data, key)
                    pending.clear()
                    if mux.unsupported:
                        raise Unsupported(mux.unsupported)
            finally:
                await gen.aclose()
                if enc:
                    await enc.close()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            if str(e) != self._live_error:
                _LOGGER.warning("camera %s: live view failed: %s", self.name, e)
            self._live_error = str(e)
            end = e
        finally:
            subs, self._subs = self._subs, set()
            for q in subs:
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(end)
            self._head, self._gop, self._gop_size = None, [], 0
            if self._active is None:
                self.state = "ready" if self.client else "idle"

    async def snapshot_keyframe(self) -> bytes | None:
        if self.live and self.keyframe:
            return self.keyframe
        seq = self.keyframe_seq
        gen = self.live_stream()
        try:
            async with asyncio.timeout(KEYFRAME_TIMEOUT_S):
                async for _ in gen:
                    if self.keyframe_seq != seq:
                        break
        except TimeoutError:
            pass
        finally:
            await gen.aclose()
        key = self.keyframe if self.keyframe_seq != seq else None
        if self._live and not self._live.done() and not self._subs:
            await self.stop_live()
        c = self.client
        if c and c.media and not c.media.closed and not self._streams:
            await c.media.close()
        return key

    async def shutdown(self) -> None:
        await self.export_drop()
        await self.stop_stream()
        await self.stop_live()
        if self._idle_task:
            self._idle_task.cancel()
        if self.client:
            await self.client.close()
            self.client = None
