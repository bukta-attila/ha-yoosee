import asyncio
import struct
import subprocess
import tempfile
import unittest
import unittest.mock
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fake_iot import IOT_DEVICE, MATERIAL, TERM_ID, TOKEN, FakeCamera, FakeServer
from gwell import cloud, iot_media
from synth_av import FRAME_US, HAVE_FFMPEG, adts_frames, av_blob, frame, h264_units, hevc_units, trafs
from test_controller import _Entry, _Hass, ctl
from yoosee_cloud.const import CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_LOGIN_REGION, CONF_P2P
from yoosee_cloud.login import account_to_dict

STREAM_HEAD = iot_media.V1_MAGIC + struct.pack("<BBHBBBBIHBBHHI", 0, 1, 0, 5, 0, 0, 1, 8000, 160, 1, 15, 1280, 0, 720)

HEVC_HEAD = STREAM_HEAD[:18] + b"\5" + STREAM_HEAD[19:]
AAC_HEAD = STREAM_HEAD[:8] + b"\4" + STREAM_HEAD[9:12] + struct.pack("<IH", 16000, 1024) + STREAM_HEAD[18:]
AAC_US = 64000


def _ms(t):
    return round(t.timestamp() * 1000)


def account(token):
    return cloud.P2PAccount(1, 2, 3, 4, 5, access_id=str(TERM_ID - (1 << 64)), access_token=token.hex())


class IotControllerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    async def open(self, stream, camera=None, **kwargs):
        self.camera = FakeCamera(stream, **camera or {})
        transport, server = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: FakeServer(camera=self.camera, **kwargs), local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        self.addCleanup(self.camera.stop)
        real = ctl.IotSession
        self.login = unittest.mock.AsyncMock(return_value=account(TOKEN))
        for patch in (
            unittest.mock.patch.object(ctl, "IotSession",
                                       lambda a: real(a, list_host="127.0.0.1", list_port=server.port)),
            unittest.mock.patch.object(ctl, "account_login", self.login),
            unittest.mock.patch("os.urandom", lambda n: MATERIAL[:n]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        entry = _Entry({CONF_ACCOUNT: "x", CONF_ACCOUNT_PASSWORD: "y", CONF_LOGIN_REGION: "HU",
                        CONF_P2P: account_to_dict(account(bytes(64)))}, {IOT_DEVICE: {"title": "Cam"}})
        self.account = ctl.Account(_Hass(), entry)
        return self.account.cameras[IOT_DEVICE]

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_live_view_with_expired_token(self):
        c = await self.open(STREAM_HEAD + av_blob(6))
        chunks = []
        gen = c.live_stream()
        async with asyncio.timeout(30):
            async for chunk in gen:
                chunks.append(chunk)
                if len(chunks) > 60:
                    break
        await gen.aclose()
        await asyncio.wait([c._live])
        self.login.assert_awaited_once()
        self.assertEqual(self.camera.hung_up[0], 0)
        self.assertIsNone(self.account._iot)
        self.assertIn(b"\x08", {x[:1] for x in chunks})
        probe = await asyncio.to_thread(
            subprocess.run, ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries",
                             "stream=codec_name,width,height,nb_read_frames", "-of", "csv=p=0", "-"],
            input=b"".join(chunks), capture_output=True)
        codec, width, height, frames = probe.stdout.decode().strip().split(",")
        self.assertEqual((codec, width, height), ("h264", "1280", "720"))
        self.assertGreater(int(frames), 15)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_aac_sound_in_live_and_playback(self):
        sound = adts_frames(6)
        stream = AAC_HEAD + b"".join(frame(u, i * FRAME_US, sound[i * FRAME_US // AAC_US:(i + 1) * FRAME_US // AAC_US],
                                           i * FRAME_US // AAC_US * AAC_US) for i, u in enumerate(h264_units(6)))
        start = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)
        c = await self.open(stream, {"records": [(_ms(start), 6000)]})
        chunks = []
        gen = c.live_stream()
        async with asyncio.timeout(30):
            async for chunk in gen:
                chunks.append(chunk)
                if len(chunks) > 60:
                    break
        await gen.aclose()
        await asyncio.wait([c._live])
        live = b"".join(chunks)
        rec, = await c.recordings(date(2026, 11, 17))
        async with asyncio.timeout(30):
            play = b"".join([chunk async for chunk in c.stream(rec.descriptor)])
        self.assertIn(bytes((0xAF, 0, 0x14, 0x08)), live)
        self.assertIn(b"mp4a", play)
        for data in (live, play):
            self.assertIn(sound[10][7:], data)
            probe = await asyncio.to_thread(
                subprocess.run, ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "a", "-show_entries",
                                 "stream=codec_name,sample_rate,channels,nb_read_frames", "-of", "csv=p=0", "-"],
                input=data, capture_output=True)
            codec, rate, channels, frames = probe.stdout.decode().strip().split(",")
            self.assertEqual((codec, rate, channels), ("aac", "16000", "1"))
            self.assertGreater(int(frames), 25)

    async def test_days_and_recordings(self):
        c = await self.open(b"", {"days": [_ms(datetime(2026, 11, d, tzinfo=UTC)) for d in (15, 17)], "records": [
            (_ms(datetime(2026, 11, 17, h, 30, 5, 250000, tzinfo=UTC)), 60_900) for h in (4, 5, 23)]})
        self.assertEqual(await c.days(), [date(2026, 11, 15), date(2026, 11, 17)])
        recs = await c.recordings(date(2026, 11, 17))
        self.assertEqual([(r.start, r.duration, r.rec_type) for r in recs], [
            (datetime(2026, 11, 17, h, 30, 5, 250000), 60, "alarm") for h in (0, 18)])
        self.assertEqual(struct.unpack("<Q", recs[0].descriptor)[0], _ms(datetime(2026, 11, 17, 5, 30, 5, 250000, UTC)))
        self.assertIs(await c.recordings(date(2026, 11, 17)), recs)
        self.assertEqual(len(self.camera.requests), 2)
        self.assertIsNone(self.account._iot)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_playback_stops_live_and_exports(self):
        start = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)
        c = await self.open(STREAM_HEAD + av_blob(6), {"records": [(_ms(start), 6000)]})
        live = c.live_stream()
        await anext(live)
        rec, = await c.recordings(date(2026, 11, 17))
        self.assertTrue(c.live)
        async with asyncio.timeout(30):
            data = b"".join([chunk async for chunk in c.stream(rec.descriptor, 2)])
        self.assertFalse(c.live)
        await live.aclose()
        self.assertEqual(self.camera.played, (_ms(start), _ms(start) + 2000))
        self.assertEqual(self.camera.hung_up[0], 0)
        self.assertEqual((c.state, c._active, self.account._iot), ("idle", None, None))
        self.assertEqual(data[4:8], b"ftyp")
        self.assertIn(b"mp4a", data)
        self.assertEqual(sum(n for _, n in trafs(data)[1]), 90)
        self.assertEqual(trafs(data)[1][0][0], 2 * 90000)

        with tempfile.TemporaryDirectory() as tmp:
            c.hass.config = unittest.mock.Mock(path=lambda name: str(Path(tmp) / name))
            job = await c.export(rec.start + timedelta(seconds=1), 4)
            while job.state == "running":
                await asyncio.wait([job.task], timeout=0.1)
            self.assertEqual(job.state, "done")
            self.assertGreater(job.size, 1000)
            self.assertEqual(self.camera.played[1], _ms(start) + 1000)
            await c.export_drop()

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_hevc_snapshot_and_export(self):
        start = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)
        stream = HEVC_HEAD + b"".join(frame(u, i * FRAME_US) for i, u in enumerate(hevc_units(3, "640x360")))
        c = await self.open(stream, {"records": [(_ms(start), 3000)]})
        async with asyncio.timeout(30):
            key = await c.snapshot_keyframe()
        self.assertEqual(c.keyframe_codec, "hevc")
        self.assertEqual(await self.probe(key, "-f", "hevc"), ["hevc,[0][0][0][0],640,360"])

        with tempfile.TemporaryDirectory() as tmp:
            c.hass.config = unittest.mock.Mock(path=lambda name: str(Path(tmp) / name))
            job = await c.export((await c.recordings(date(2026, 11, 17)))[0].start, 2)
            while job.state == "running":
                await asyncio.wait([job.task], timeout=0.1)
            self.assertEqual(job.state, "done")
            self.assertEqual(await self.probe(job.file.read_bytes()), ["hevc,hvc1,640,360"])
            await c.export_drop()

    async def probe(self, data, *args):
        r = await asyncio.to_thread(
            subprocess.run, ["ffprobe", "-v", "error", *args, "-select_streams", "v", "-show_entries",
                             "stream=codec_name,codec_tag_string,width,height", "-of", "csv=p=0", "-"],
            input=data, capture_output=True)
        return r.stdout.decode().split()

    async def test_unknown_codec_is_a_camera_error(self):
        head = bytearray(STREAM_HEAD)
        head[18] = 3
        video = b"\0\0\0\1\x26\1" + bytes(50)
        c = await self.open(bytes(head) + b"".join(frame(video, i * 1_000_000, ()) for i in range(4)))
        with self.assertRaisesRegex(ctl.GwellError, "codec 3 is not supported"):
            async for _ in c.stream(struct.pack("<Q", 1000)):
                pass
        self.assertIsNone(self.account._iot)

    async def test_failure_is_logged_once(self):
        c = await self.open(b"", error=8000)
        with self.assertLogs("yoosee_cloud.controller", "WARNING") as logs:
            for _ in range(2):
                with self.assertRaisesRegex(ctl.GwellError, "offline"):
                    async for _ in c.live_stream():
                        pass
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Cam: live view failed: camera is offline (code 8000)", logs.output[0])


if __name__ == "__main__":
    unittest.main()
