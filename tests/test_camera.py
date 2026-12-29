import asyncio
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import _support
from test_controller import _Entry, _Hass, ctl
from yoosee_cloud import local
from yoosee_cloud.const import CONF_RTSP_PASSWORD, CONF_SOURCE

DEV = 10000001
LIVE_URL = "http://127.0.0.1:8123/live"


def _camera_module():
    class Base:
        async def _async_get_supported_webrtc_provider(self, fn):
            return await fn(self.hass, self)

    names = {
        "homeassistant.components": {},
        "homeassistant.components.camera": {"Camera": Base, "CameraEntityFeature": types.SimpleNamespace(STREAM=2)},
        "homeassistant.components.ffmpeg": {"get_ffmpeg_manager": lambda hass: types.SimpleNamespace(binary=hass.ffmpeg)},
        "homeassistant.components.stream": {"CONF_RTSP_TRANSPORT": "rtsp_transport", "Stream": object},
        "homeassistant.helpers": {},
        "homeassistant.helpers.device_registry": {"DeviceInfo": dict},
        "homeassistant.helpers.entity_platform": {"AddEntitiesCallback": object},
        "yoosee_cloud.api": {"live_url": lambda hass, ctrl: LIVE_URL},
    }
    mods = {}
    for name, attrs in names.items():
        mods[name] = types.ModuleType(name)
        vars(mods[name]).update(attrs)
    with mock.patch.dict(sys.modules, mods):
        from yoosee_cloud import camera
    return camera


camera = _camera_module()


class LiveBeforeSnapshotTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pid = Path(tmp.name, "pid")
        ffmpeg = Path(tmp.name, "ffmpeg")
        ffmpeg.write_text(f'#!/bin/sh\necho $$ > {self.pid}.new\nmv {self.pid}.new {self.pid}\nexec sleep 8\n')
        ffmpeg.chmod(0o755)
        self.found = []

        async def discover(want=None, **kw):
            self.found.append(want)
            return {want: "192.168.1.50"}

        async def rtsp(ffmpeg, url, *args):
            self.assertFalse(self._running())
            yield b"live"

        for name, fake in (("discover", discover), ("rtsp_ts", rtsp)):
            patch = mock.patch.object(local, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        account = ctl.Account(_Hass(), _Entry({}, {DEV: {CONF_SOURCE: "auto", CONF_RTSP_PASSWORD: "pw"}}))
        self.c = account.cameras[DEV]
        self.c.ffmpeg = str(ffmpeg)
        self.c.snapshot_keyframe = mock.AsyncMock()
        self.cam = camera.YooseeCamera(self.c)
        self.cam.hass = types.SimpleNamespace(ffmpeg=str(ffmpeg))
        self.cam._image, self.cam._image_at = b"old", -1000.0

    def _running(self):
        try:
            os.kill(int(self.pid.read_text()), 0)
        except ProcessLookupError:
            return False
        return True

    async def _snapshot(self):
        task = asyncio.create_task(self.cam.async_camera_image())
        async with asyncio.timeout(5):
            while not self.pid.exists():
                await asyncio.sleep(0.01)
        return task

    async def test_live_view_stops_a_slow_snapshot(self):
        snap = await self._snapshot()
        started = time.monotonic()
        gen, _, source = await self.c.live_source()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(source, "local RTSP")
        self.assertEqual([x async for x in gen], [b"live"])
        self.assertEqual(await snap, b"old")
        self.assertIsNone(self.c._rtsp_failed_at)
        self.assertEqual(self.found, [DEV])
        self.c.snapshot_keyframe.assert_not_called()
        self.assertEqual(self.c.rtsp_live, 0)

    async def test_cancelled_snapshot_stops_ffmpeg(self):
        snap = await self._snapshot()
        snap.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await snap
        self.assertFalse(self._running())
        self.assertFalse(self.c.rtsp_lock.locked())
        self.assertIsNone(self.c._rtsp_failed_at)


class LateLocalCameraTest(unittest.IsolatedAsyncioTestCase):
    async def test_webrtc_works_when_the_camera_appears_after_start(self):
        found = {}

        async def provider(hass, cam):
            return "go2rtc" if await cam.stream_source() else None

        account = ctl.Account(_Hass(), _Entry({}, {DEV: {CONF_SOURCE: "local", CONF_RTSP_PASSWORD: "pw"}}))
        cam = camera.YooseeCamera(account.cameras[DEV])
        cam.hass, cam.stream = types.SimpleNamespace(), None
        with mock.patch.object(local, "discover", mock.AsyncMock(side_effect=lambda want: dict(found))) as discover:
            self.assertEqual(await cam._async_get_supported_webrtc_provider(provider), "go2rtc")
            discover.assert_not_called()
            self.assertIsNone(await cam.stream_source())
            found[DEV] = "192.168.1.50"
            self.assertEqual(await cam.stream_source(), LIVE_URL)


if __name__ == "__main__":
    unittest.main()
