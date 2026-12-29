from __future__ import annotations

import asyncio
import contextvars
import logging
import time

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.components.stream import CONF_RTSP_TRANSPORT, Stream
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import live_url
from .const import CONF_DEVICE_ID, DOMAIN, RTSP_SNAPSHOT_TTL_S, SNAPSHOT_TTL_S, SOURCE_LOCAL
from .controller import Controller, camera_subentries
from .gwell.client import GwellError
from .local import jpeg
from .login import LoginUnavailable

_LOGGER = logging.getLogger(__name__)
_HA_STREAM = contextvars.ContextVar("yoosee_ha_stream", default=False)
_PROVIDER_CHECK = contextvars.ContextVar("yoosee_provider_check", default=False)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    account = hass.data[DOMAIN][entry.entry_id]
    binary = get_ffmpeg_manager(hass).binary
    for sid, subentry in camera_subentries(entry).items():
        c = account.cameras.get(int(subentry.data[CONF_DEVICE_ID]))
        if c is None:
            continue
        c.ffmpeg = binary
        async_add_entities([YooseeCamera(c)], config_subentry_id=sid)


async def to_jpeg(ffmpeg: str, codec: str, picture: bytes) -> bytes | None:
    return await jpeg(ffmpeg, ["-f", codec, "-i", "pipe:0"], picture)


class YooseeCamera(Camera):
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_has_entity_name = True

    def __init__(self, ctrl: Controller) -> None:
        super().__init__()
        self._ctrl = ctrl
        self._attr_unique_id = f"{ctrl.entry.entry_id}_{ctrl.dev_id}"
        self._attr_name = None
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, self._attr_unique_id)}, name=ctrl.name,
                                            manufacturer="Yoosee")
        self._image: bytes | None = None
        self._image_at = 0.0
        self._image_lock = asyncio.Lock()
        self._image_seq = -1
        self._source = None
        self.stream_options = {CONF_RTSP_TRANSPORT: "udp"}

    async def stream_source(self) -> str | None:
        if _PROVIDER_CHECK.get():
            return live_url(self.hass, self._ctrl)
        url = await self._ctrl.rtsp_url(fresh=True)
        if url is None and self._ctrl.source == SOURCE_LOCAL:
            return None
        plain = url or live_url(self.hass, self._ctrl)
        if _HA_STREAM.get():
            return plain
        if self.stream and self.stream.source != plain:
            self.stream.update_source(plain)
        return live_url(self.hass, self._ctrl)

    async def _async_get_supported_webrtc_provider(self, fn):
        token = _PROVIDER_CHECK.set(True)
        try:
            return await super()._async_get_supported_webrtc_provider(fn)
        finally:
            _PROVIDER_CHECK.reset(token)

    async def async_create_stream(self) -> Stream | None:
        if self.stream and not self.stream.available:
            for output in self.stream.outputs().values():
                await self.stream.remove_provider(output)
        token = _HA_STREAM.set(True)
        try:
            return await super().async_create_stream()
        finally:
            _HA_STREAM.reset(token)

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        c = self._ctrl
        async with self._image_lock:
            async with c.rtsp_lock:
                if c.rtsp_live:
                    return self._image
                if url := await c.rtsp_url():
                    if self._image and time.monotonic() - self._image_at < RTSP_SNAPSHOT_TTL_S:
                        return self._image
                    image = await c.rtsp_snapshot(url)
                    if not image and not c.rtsp_live and await c.rtsp_moved() and (url := await c.rtsp_url()):
                        image = await c.rtsp_snapshot(url)
                    if image:
                        c.rtsp_ok()
                        self._log_source("local RTSP")
                        self._image, self._image_at = image, time.monotonic()
                        return image
                    if c.rtsp_live:
                        return self._image
                    _LOGGER.debug("snapshot over local RTSP failed")
                    c.rtsp_broken()
            if c.source == SOURCE_LOCAL:
                return self._image
            fresh = c.keyframe_seq == self._image_seq if c.live else time.monotonic() - self._image_at < SNAPSHOT_TTL_S
            if self._image and fresh:
                return self._image
            try:
                key = await c.snapshot_keyframe()
            except (GwellError, LoginUnavailable, OSError) as e:
                _LOGGER.debug("snapshot failed: %s", e)
                return self._image
            if key and (image := await to_jpeg(get_ffmpeg_manager(self.hass).binary, c.keyframe_codec, key)):
                self._log_source("cloud")
                self._image, self._image_at, self._image_seq = image, time.monotonic(), c.keyframe_seq
            else:
                _LOGGER.debug("snapshot from the cloud failed: %s", "no picture from the camera" if not key else "picture not decodable")
            return self._image

    def _log_source(self, source: str) -> None:
        if source != self._source:
            _LOGGER.debug("snapshots now from %s", source)
            self._source = source

    async def async_will_remove_from_hass(self) -> None:
        if self.stream:
            await self.stream.stop()
        await super().async_will_remove_from_hass()
