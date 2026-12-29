from __future__ import annotations

import hmac
import logging
import secrets
from datetime import date, datetime, time, timedelta
from time import monotonic
from urllib.parse import quote

import voluptuous as vol
from aiohttp import web

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, EXPORT_MAX_S, EXPORT_URL, LIVE_URL, SOURCE_LOCAL, STREAM_URL, STREAM_URL_TTL_S
from .controller import Controller
from .gwell import fmp4, gute
from .gwell.client import GwellError
from .local import to_h264
from .login import LoginUnavailable

_LOGGER = logging.getLogger(__name__)


LIVE_TOKEN = secrets.token_urlsafe(32)

_TARGET = {vol.Optional("entry_id"): str, vol.Optional("device_id"): vol.Coerce(int)}


def _ctrl(hass: HomeAssistant, entry_id: str | None = None, device_id: int | None = None) -> Controller | None:
    for eid, account in hass.data.get(DOMAIN, {}).items():
        if entry_id and eid != entry_id:
            continue
        for dev, c in account.cameras.items():
            if device_id is None or dev == device_id:
                return c
    return None


def live_url(hass: HomeAssistant, c: Controller) -> str:
    api = hass.config.api
    scheme = "https" if api.use_ssl else "http"
    return f"{scheme}://127.0.0.1:{api.port}{LIVE_URL}/{c.entry.entry_id}/{c.dev_id}?auth={LIVE_TOKEN}"


def _descriptor(c: Controller, name: str) -> bytes:
    desc = bytes.fromhex(name)
    if not c.is_iot or len(desc) != gute.DESCRIPTOR_LEN:
        gute.parse_descriptor(desc)
    return desc


def _hms(t) -> str:
    return "%02d:%02d:%02d" % (t.hour, t.minute, t.second)


def _err(connection, msg_id, e: Exception) -> None:
    code = "login_unavailable" if isinstance(e, LoginUnavailable) else "camera_error"
    _LOGGER.debug("request failed: %s: %s", type(e).__name__, e)
    connection.send_error(msg_id, code, str(e))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cameras"})
@callback
def ws_cameras(hass, connection, msg):
    cams = []
    reg = er.async_get(hass)
    for eid, account in hass.data.get(DOMAIN, {}).items():
        for dev, c in account.cameras.items():
            live = c.live_camera or reg.async_get_entity_id("camera", DOMAIN, f"{eid}_{dev}")
            cams.append({"entry_id": eid, "device_id": dev, "name": c.name, "live_camera": live,
                         "codec": c.keyframe_codec})
    connection.send_result(msg["id"], {"cameras": cams})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/live_check", **_TARGET})
@websocket_api.async_response
async def ws_live_check(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    missing = (c is not None and not c.live_camera and c.source == SOURCE_LOCAL
               and await c.hub.address(c.dev_id, force=True) is None)
    connection.send_result(msg["id"], {"error": "not_local" if missing else None})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/days", **_TARGET})
@websocket_api.async_response
async def ws_days(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c is None:
        connection.send_error(msg["id"], "not_found", "no such camera")
        return
    try:
        days = await c.days()
    except (GwellError, LoginUnavailable, OSError) as e:
        _err(connection, msg["id"], e)
        return
    connection.send_result(msg["id"], {"days": [d.isoformat() for d in days]})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/recordings", vol.Required("date"): str, **_TARGET})
@websocket_api.async_response
async def ws_recordings(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c is None:
        connection.send_error(msg["id"], "not_found", "no such camera")
        return
    try:
        day = date.fromisoformat(msg["date"])
        recs = await c.recordings(day)
    except ValueError:
        connection.send_error(msg["id"], "invalid_format", "date must be YYYY-MM-DD")
        return
    except (GwellError, LoginUnavailable, OSError) as e:
        _err(connection, msg["id"], e)
        return
    segs = []
    for r in recs:
        end = r.end if r.end.date() == day else r.start.replace(hour=23, minute=59, second=59)
        segs.append([_hms(r.start), _hms(end), r.descriptor.hex(), r.rec_type])
    connection.send_result(msg["id"], {"segs": segs, "imgs": []})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/clip", vol.Required("name"): str,
                                  vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0, max=86400)),
                                  vol.Optional("h264", default=False): bool, **_TARGET})
@callback
def ws_clip(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c is None:
        connection.send_error(msg["id"], "not_found", "no such camera")
        return
    try:
        if msg["name"] != "live":
            _descriptor(c, msg["name"])
    except ValueError:
        connection.send_error(msg["id"], "invalid_format", "bad recording name")
        return
    path = f"{STREAM_URL}/{c.entry.entry_id}/{c.dev_id}/{msg['name']}?offset={msg['offset']}" + ("&h264=1" if msg["h264"] else "")
    url = async_sign_path(hass, path, timedelta(seconds=STREAM_URL_TTL_S),
                          refresh_token_id=connection.refresh_token_id)
    connection.send_result(msg["id"], {"url": url})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/stop", **_TARGET})
@websocket_api.async_response
async def ws_stop(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c and not c.exporting:
        await c.stop_stream()
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/note", vol.Required("text"): vol.All(str, vol.Length(max=500)), **_TARGET})
@callback
def ws_note(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg["device_id"]) if "device_id" in msg else None
    _LOGGER.debug("browser: %s%s", f"{c.dev_id} " if c else "", msg["text"])
    connection.send_result(msg["id"])


def _job(hass, connection, c: Controller) -> dict | None:
    job = c.job
    if job is None:
        return None
    out = job.as_dict()
    if job.state == "done":
        path = f"{EXPORT_URL}/{c.entry.entry_id}/{c.dev_id}/{job.id}"
        out["url"] = async_sign_path(hass, path, timedelta(seconds=STREAM_URL_TTL_S),
                                     refresh_token_id=connection.refresh_token_id)
    return out


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/export", vol.Required("date"): str,
                                  vol.Required("start"): vol.All(int, vol.Range(min=0, max=86399)),
                                  vol.Required("seconds"): vol.All(int, vol.Range(min=1, max=EXPORT_MAX_S)),
                                  **_TARGET})
@websocket_api.async_response
async def ws_export(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c is None:
        connection.send_error(msg["id"], "not_found", "no such camera")
        return
    try:
        start = datetime.combine(date.fromisoformat(msg["date"]), time()) + timedelta(seconds=msg["start"])
        await c.export(start, msg["seconds"])
    except ValueError:
        connection.send_error(msg["id"], "invalid_format", "date must be YYYY-MM-DD")
        return
    except (GwellError, LoginUnavailable, OSError) as e:
        _err(connection, msg["id"], e)
        return
    connection.send_result(msg["id"], {"job": _job(hass, connection, c)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/export_status", **_TARGET})
@callback
def ws_export_status(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    connection.send_result(msg["id"], {"job": _job(hass, connection, c) if c else None})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/export_delete", **_TARGET})
@websocket_api.async_response
async def ws_export_delete(hass, connection, msg):
    c = _ctrl(hass, msg.get("entry_id"), msg.get("device_id"))
    if c:
        await c.export_drop()
    connection.send_result(msg["id"], {})


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    for cmd in (ws_cameras, ws_live_check, ws_days, ws_recordings, ws_clip, ws_stop, ws_export, ws_export_status, ws_export_delete,
                ws_note):
        websocket_api.async_register_command(hass, cmd)


async def _serve(request: web.Request, gen, label: str, live: bool = False) -> web.StreamResponse:
    log = _LOGGER.debug if live else _LOGGER.info
    started = monotonic()
    size = 0
    _LOGGER.debug("%s: requested", label)
    try:
        try:
            first = await gen.__anext__()
        except StopAsyncIteration:
            log("%s: no video", label)
            return web.Response(status=502, text="no video")
        except (GwellError, LoginUnavailable, OSError) as e:
            log("%s failed: %s", label, e)
            return web.Response(status=502, text=str(e))
        _LOGGER.debug("%s: first data after %.1f s", label, monotonic() - started)
        headers = {"Content-Type": "video/x-flv", "Cache-Control": "no-store"}
        if first[4:8] == b"ftyp":
            headers = {"Content-Type": "video/mp4", "Cache-Control": "no-store",
                       "X-Codecs": fmp4.codec_from_init(first) or "avc1.42E01E"}
        resp = web.StreamResponse(headers=headers)
        await resp.prepare(request)
        try:
            await resp.write(first)
            size = len(first)
            async for chunk in gen:
                await resp.write(chunk)
                size += len(chunk)
            await resp.write_eof()
        except (ConnectionResetError, GwellError) as e:
            _LOGGER.debug("%s: stream ended: %s", label, type(e).__name__ if isinstance(e, OSError) else e)
        return resp
    finally:
        _LOGGER.debug("%s: closed after %.1f s, %d bytes", label, monotonic() - started, size)
        await gen.aclose()


class StreamView(HomeAssistantView):
    url = STREAM_URL + "/{entry_id}/{device_id}/{name}"
    name = f"api:{DOMAIN}:stream"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str, device_id: str, name: str) -> web.StreamResponse:
        hass = request.app["hass"]
        try:
            c = _ctrl(hass, entry_id, int(device_id))
            desc = c and name != "live" and _descriptor(c, name)
            offset = max(0, min(86400, int(request.query.get("offset", "0"))))
        except ValueError:
            return web.Response(status=400)
        if c is None:
            return web.Response(status=404)
        if name == "live":
            gen, fmt, source = await c.live_source()
            return await _serve(request, to_h264(c.ffmpeg, gen, fmt, c.name), "h264 live view (%s)" % source, live=True)
        if c.exporting:
            return web.Response(status=409, text="export in progress")
        gen = c.stream(desc, offset)
        if request.query.get("h264"):
            gen = to_h264(c.ffmpeg, gen, "mp4", c.name)
        return await _serve(request, gen, "playback %s offset %d" % (name, offset))


class ExportView(HomeAssistantView):
    url = EXPORT_URL + "/{entry_id}/{device_id}/{job_id}"
    name = f"api:{DOMAIN}:export"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str, device_id: str, job_id: str) -> web.StreamResponse:
        c = _ctrl(request.app["hass"], entry_id, int(device_id)) if device_id.isdigit() else None
        job = c and c.job
        if not job or job.id != job_id or job.state != "done":
            return web.Response(status=404)
        name = "%s %s.mp4" % (c.name, job.start.strftime("%Y-%m-%d %H.%M"))
        return web.FileResponse(job.file, headers={
            "Content-Type": "video/mp4", "Cache-Control": "no-store",
            "Content-Disposition": "attachment; filename*=UTF-8''%s" % quote(name)})


class LiveView(HomeAssistantView):
    url = LIVE_URL + "/{entry_id}/{device_id}"
    name = f"api:{DOMAIN}:live"
    requires_auth = False

    async def get(self, request: web.Request, entry_id: str, device_id: str) -> web.StreamResponse:
        token = request.query.get("auth", "")
        if not hmac.compare_digest(token.encode(), LIVE_TOKEN.encode()) or not device_id.isdigit():
            return web.Response(status=404)
        c = _ctrl(request.app["hass"], entry_id, int(device_id))
        if c is None:
            return web.Response(status=404)
        gen, _, source = await c.live_source()
        return await _serve(request, gen, "live view (%s)" % source, live=True)
