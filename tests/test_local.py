import asyncio
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _support
from gwell.audio import AAC_CONFIG
from gwell.av import VideoUnit
from gwell.flv import FlvMuxer
from gwell.fmp4 import Fmp4Muxer, codec_from_init
from synth_av import FRAME_US, HAVE_FFMPEG, h264_units, hevc_units
from test_controller import _Entry, _Hass, ctl
from test_fmp4 import aac_frames
from yoosee_cloud import local
from yoosee_cloud.const import CONF_RTSP_PASSWORD, CONF_SOURCE
from yoosee_cloud.login import LoginUnavailable

DEV = 10000001


def _reply(dev: int) -> bytes:
    return b"\x02\x00\x00\x00" + bytes(12) + dev.to_bytes(4, "little") + bytes(96)


class _Responder(asyncio.DatagramProtocol):
    def __init__(self, replies):
        self.replies = replies
        self.probes = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data == local.PROBE:
            self.probes += 1
            for r in self.replies:
                self.transport.sendto(r, addr)


async def _responder(replies):
    t, p = await asyncio.get_running_loop().create_datagram_endpoint(lambda: _Responder(replies),
                                                                      local_addr=("127.0.0.1", 0))
    return t, p, t.get_extra_info("sockname")


class DiscoverTest(unittest.TestCase):
    def test_finds_device_and_stops_early(self):
        async def run():
            t, p, addr = await _responder([b"junk", b"\x02\x00\x00\x00" + bytes(4), _reply(7), _reply(DEV)])
            try:
                t0 = time.monotonic()
                found = await local.discover(DEV, timeout=2, target=addr)
                return found, time.monotonic() - t0, p.probes
            finally:
                t.close()

        found, took, probes = asyncio.run(run())
        self.assertEqual(found, {7: "127.0.0.1", DEV: "127.0.0.1"})
        self.assertLess(took, 1)
        self.assertEqual(probes, 1)

    def test_timeout_without_reply(self):
        async def run():
            t, _, addr = await _responder([])
            try:
                return await local.discover(DEV, timeout=0.2, target=addr)
            finally:
                t.close()

        self.assertEqual(asyncio.run(run()), {})

    def test_rtsp_url_quotes_password(self):
        self.assertEqual(local.rtsp_url("10.0.0.5", "a@b/c d"), "rtsp://admin:a%40b%2Fc%20d@10.0.0.5:554/onvif1")


class LiveTest(unittest.TestCase):
    def test_keeps_video_without_first_keyframe(self):
        with tempfile.TemporaryDirectory() as d:
            src, ffmpeg = Path(d, "in.ts"), Path(d, "ffmpeg")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=10",
                            "-f", "lavfi", "-i", "sine=d=10", "-c:v", "libx264", "-g", "50", "-bf", "0",
                            "-bsf:v", "noise=drop=lt(n\\,10)", "-c:a", "aac", src], check=True)
            ffmpeg.write_text('#!/bin/sh\nshift 9\nexec ffmpeg "$@"\n')
            ffmpeg.chmod(0o755)

            async def run():
                return b"".join([c async for c in local.rtsp_ts(str(ffmpeg), str(src), "udp")])

            with self.assertLogs("yoosee_cloud.local", "DEBUG") as logs:
                data = asyncio.run(run())
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width", "-of", "csv=p=0", "-"],
                                 input=data, capture_output=True, check=True).stdout.decode()
        self.assertIn("h264,640", out)
        self.assertIn("aac", out)
        self.assertRegex("\n".join(logs.output), r"rtsp udp: first video packet after [\d.]+ s")

    def _script(self, body):
        async def run():
            with tempfile.TemporaryDirectory() as d:
                ffmpeg = Path(d, "ffmpeg")
                ffmpeg.write_text("#!/bin/sh\n" + body)
                ffmpeg.chmod(0o755)
                with mock.patch.object(local, "RTSP_VIDEO_WAIT_S", 0.3):
                    return [c async for c in local.rtsp_ts(str(ffmpeg), "rtsp://x", "udp")]

        return asyncio.run(run())

    def test_sound_without_video_is_no_picture(self):
        self.assertEqual(self._script("echo 'Stream mapping:' >&2\nsleep 1\necho sound\n"), [])

    def test_waits_for_the_keyframe_once_video_packets_arrive(self):
        self.assertEqual(self._script("echo 'Stream mapping:' >&2\necho '0,          0,          0,     9000,      812, 0x1f' >&2\n"
                                      "sleep 1\necho video\n"), [b"video\n"])


async def _source(mux, codec, units, closed=None, aac=()):
    aac = list(aac)
    try:
        for i, u in enumerate(units):
            for out in mux.feed(VideoUnit(i * FRAME_US, u, i == 0, codec)):
                yield out[0] if isinstance(out, tuple) else out
            while aac and aac[0][0] <= i * FRAME_US:
                out = mux.feed_audio(*aac.pop(0))
                for x in [out] if isinstance(out, bytes) else out or ():
                    yield x
        if isinstance(mux, Fmp4Muxer):
            for out in mux.flush():
                yield out
    finally:
        if closed is not None:
            closed.append(True)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class H264Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    async def convert(self, chunks, fmt):
        out = [c async for c in local.to_h264("ffmpeg", chunks, fmt, "Cam")]
        probe = await asyncio.to_thread(
            subprocess.run, ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                             "stream=codec_name,width,height,start_time,nb_read_frames", "-of", "csv=p=0", "-"],
            input=b"".join(out), capture_output=True, check=True)
        return codec_from_init(out[0]), probe.stdout.decode().strip()

    async def test_converts_hevc_playback_and_live(self):
        units = hevc_units(2, "640x360")
        codec, probe = await self.convert(_source(Fmp4Muxer(start_s=30), "hevc", units), "mp4")
        self.assertTrue(codec.startswith("avc1"))
        self.assertEqual(probe, "h264,640,360,30.000000,30")
        codec, probe = await self.convert(_source(FlvMuxer(), "hevc", units), "flv")
        self.assertTrue(codec.startswith("avc1"))
        self.assertRegex(probe, r"^h264,640,360,[\d.]+,30$")

    async def test_converts_local_rtsp_with_and_without_sound(self):
        async def ts(sound):
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=3", "-f", "lavfi", "-i", "sine=r=8000:d=3",
                "-map", "0:v", *(("-map", "1:a") if sound else ()), "-c:v", "libx264", "-g", "20", "-bf", "0", "-c:a", "aac", "-f", "mpegts", "pipe:1",
                stdout=asyncio.subprocess.PIPE)
            while chunk := await proc.stdout.read(65536):
                yield chunk
            await proc.wait()

        for sound in (True, False):
            _, probe = await self.convert(ts(sound), "mpegts")
            self.assertRegex(probe, r"h264,640,360,[\d.]+,30")
            self.assertEqual("aac" in probe, sound)

    async def test_logs_the_conversion(self):
        with self.assertLogs("yoosee_cloud.local", "DEBUG") as logs:
            await self.convert(_source(Fmp4Muxer(), "hevc", hevc_units(4, "640x360")), "mp4")
        self.assertRegex(logs.output[-1], r"Cam: h264 conversion of hvc1\S* ended with code 0 after [\d.]+ s, [1-9]\d+ bytes in, "
                                          r"[1-9]\d+ bytes out, 3\.\d s of video, [\d.]+x real time, ffmpeg: no errors")

    async def test_logs_ffmpeg_errors(self):
        async def broken():
            try:
                yield b"hvc1" + bytes(5000)
            finally:
                closed.append(True)

        closed = []
        with self.assertLogs("yoosee_cloud.local", "DEBUG") as logs:
            out = [c async for c in local.to_h264("ffmpeg", broken(), "mp4", "Cam")]
        self.assertEqual((out, closed), ([], [True]))
        self.assertRegex(logs.output[-1], r"Cam: h264 conversion of hevc ended with code [1-9]\d* after [\d.]+ s, 5004 bytes in, "
                                          r"0 bytes out, 0\.0 s of video, 0\.00x real time, ffmpeg: .*Invalid data")

    async def test_keeps_the_sound(self):
        aac = await aac_frames()
        for mux, fmt in ((Fmp4Muxer(), "mp4"), (FlvMuxer(), "flv")):
            mux.audio = AAC_CONFIG
            out = [c async for c in local.to_h264("ffmpeg", _source(mux, "hevc", hevc_units(2, "640x360"), aac=aac), fmt, "Cam")]
            self.assertRegex(codec_from_init(out[0]), r"^avc1\.\w+,mp4a\.40\.2$")
            probe = await asyncio.to_thread(
                subprocess.run, ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "a", "-show_entries",
                                 "stream=codec_name,sample_rate,channels,nb_read_frames", "-of", "csv=p=0", "-"],
                input=b"".join(out), capture_output=True, check=True)
            codec, rate, channels, frames = probe.stdout.decode().strip().split(",")
            self.assertEqual((codec, rate, channels), ("aac", "16000", "1"))
            self.assertGreater(int(frames), 25)

    async def test_first_chunk_holds_the_whole_init(self):
        spawn = asyncio.create_subprocess_exec

        async def trickle(*args, **kwargs):
            proc = await spawn(*args, **kwargs)
            read = proc.stdout.read
            proc.stdout.read = lambda n: read(min(n, 16))
            return proc

        with mock.patch("asyncio.create_subprocess_exec", trickle):
            out = [c async for c in local.to_h264("ffmpeg", _source(Fmp4Muxer(), "hevc", hevc_units(2, "640x360")), "mp4", "Cam")]
        self.assertTrue(codec_from_init(out[0]).startswith("avc1"))

    async def test_keeps_h264(self):
        units = h264_units(2, "640x360")
        want = b"".join([c async for c in _source(Fmp4Muxer(), "h264", units)])
        with mock.patch("asyncio.create_subprocess_exec") as spawn:
            got = b"".join([c async for c in local.to_h264("ffmpeg", _source(Fmp4Muxer(), "h264", units), "mp4", "Cam")])
        self.assertEqual(got, want)
        spawn.assert_not_called()

    async def test_stops_ffmpeg_and_source_on_close(self):
        procs, closed, spawn = [], [], asyncio.create_subprocess_exec

        async def record(*args, **kwargs):
            procs.append(await spawn(*args, **kwargs))
            return procs[-1]

        gen = local.to_h264("ffmpeg", _source(FlvMuxer(), "hevc", hevc_units(6, "640x360") * 100, closed), "flv", "Cam")
        with mock.patch("asyncio.create_subprocess_exec", record):
            await anext(gen)
            await gen.aclose()
        self.assertEqual(procs[0].returncode, -9)
        self.assertEqual(closed, [True])


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.addr = "192.168.1.50"
        self.real = local.discover

        async def fake(want=None, **kw):
            self.calls.append(want)
            return {want: self.addr} if self.addr else {}

        local.discover = fake
        self.addCleanup(setattr, local, "discover", self.real)

    def _ctrl(self, source=None, password="pw"):
        spec = {"title": "Cam"}
        if source:
            spec[CONF_SOURCE] = source
        if password:
            spec[CONF_RTSP_PASSWORD] = password
        account = ctl.Account(_Hass(), _Entry({}, {DEV: spec}))
        return account, account.cameras[DEV]

    def test_cloud_only_skips_discovery(self):
        _, c = self._ctrl("cloud")
        self.assertIsNone(asyncio.run(c.rtsp_url()))
        self.assertEqual(self.calls, [])

    def test_auto_uses_rtsp_and_caches_address(self):
        _, c = self._ctrl()

        async def run():
            return await c.rtsp_url(), await c.rtsp_url()

        self.assertEqual(asyncio.run(run()), (local.rtsp_url(self.addr, "pw"),) * 2)
        self.assertEqual(self.calls, [DEV])

    def test_discovers_right_after_boot(self):
        _, c = self._ctrl()
        with mock.patch.object(ctl.time, "monotonic", return_value=5.0):
            self.assertEqual(asyncio.run(c.rtsp_url()), local.rtsp_url(self.addr, "pw"))

    def test_auto_falls_back_when_not_found(self):
        self.addr = None
        _, c = self._ctrl("auto")
        self.assertIsNone(asyncio.run(c.rtsp_url()))

    def test_cloud_password_when_empty(self):
        account, c = self._ctrl(password=None)

        async def pw(dev):
            return "cloudpw"

        account.password = pw
        self.assertEqual(asyncio.run(c.rtsp_url()), local.rtsp_url(self.addr, "cloudpw"))

        async def fail(dev):
            raise LoginUnavailable("down")

        account.password = fail
        self.assertIsNone(asyncio.run(c.rtsp_url()))

    def test_broken_rtsp(self):
        _, auto = self._ctrl("auto")
        auto.rtsp_broken()
        self.assertIsNone(asyncio.run(auto.rtsp_url()))
        auto._rtsp_failed_at -= 301
        self.addr = "192.168.1.51"
        self.assertEqual(asyncio.run(auto.rtsp_url()), local.rtsp_url("192.168.1.51", "pw"))
        auto.rtsp_ok()
        self.assertIsNone(auto._rtsp_failed_at)

        _, only = self._ctrl("local")
        only.rtsp_broken()
        self.calls.clear()
        self.assertEqual(asyncio.run(only.rtsp_url()), local.rtsp_url("192.168.1.51", "pw"))
        self.assertEqual(self.calls, [DEV])

    def test_moved(self):
        _, c = self._ctrl()

        async def run():
            await c.rtsp_url()
            same = await c.rtsp_moved()
            self.addr = "192.168.1.52"
            moved = await c.rtsp_moved()
            self.addr = None
            return same, moved, await c.rtsp_moved()

        self.assertEqual(asyncio.run(run()), (False, True, False))

    def _live_source(self, source, chunks):
        _, c = self._ctrl(source)
        self.tried = []

        async def rtsp(ffmpeg, url, transport):
            self.tried.append(transport)
            for chunk in chunks if isinstance(chunks, list) else chunks.get(transport, []):
                yield chunk

        async def cloud():
            yield b"cloud"

        async def run():
            with mock.patch.object(local, "rtsp_ts", rtsp), mock.patch.object(c, "live_stream", cloud):
                gen, fmt, name = await c.live_source()
                return [chunk async for chunk in gen], fmt, name

        self.again = lambda: asyncio.run(run())
        return c, asyncio.run(run())

    def test_live_source_tries_tcp_and_remembers_it(self):
        for source in ("auto", "local"):
            chunks = {"tcp": [b"a"]}
            with self.assertLogs("yoosee_cloud.controller", "DEBUG") as logs:
                c, got = self._live_source(source, chunks)
            self.assertEqual(got, ([b"a"], "mpegts", "local RTSP"))
            self.assertIsNone(c._rtsp_failed_at)
            self.assertRegex("\n".join(logs.output), rf"(?s)camera {DEV}: live view has no video over rtsp udp after .*"
                                                     rf"camera {DEV}: live view has video over rtsp tcp after")
            self.again()
            self.assertEqual(self.tried, ["udp", "tcp", "tcp"])
            chunks.clear()
            chunks["udp"] = [b"b"]
            self.assertEqual(self.again()[0], [b"b"])
            self.assertEqual(self.tried[3:], ["tcp", "udp"])

    def test_snapshot_tries_tcp_and_remembers_it(self):
        _, c = self._ctrl()
        tried = []

        async def snapshot(ffmpeg, url, transport):
            tried.append(transport)
            return b"jpg" if transport == "tcp" else None

        async def run():
            return await c.rtsp_snapshot("rtsp://x"), await c.rtsp_snapshot("rtsp://x")

        with mock.patch.object(local, "rtsp_jpeg", snapshot):
            self.assertEqual(asyncio.run(run()), (b"jpg", b"jpg"))
        self.assertEqual(tried, ["udp", "tcp", "tcp"])

    def test_live_source_keeps_working_rtsp(self):
        c, got = self._live_source("auto", [b"a", b"b"])
        self.assertEqual(got, ([b"a", b"b"], "mpegts", "local RTSP"))
        self.assertIsNone(c._rtsp_failed_at)
        self.assertEqual(c.rtsp_live, 0)

    def test_live_source_uses_cloud_when_rtsp_has_no_picture(self):
        c, got = self._live_source("auto", [])
        self.assertEqual(got, ([b"cloud"], "flv", "cloud"))
        self.assertIsNotNone(c._rtsp_failed_at)
        self.assertEqual(c.rtsp_live, 0)

    def test_live_source_never_uses_cloud_when_local_only(self):
        _, got = self._live_source("local", [])
        self.assertEqual(got, ([], "mpegts", "local RTSP"))
        self.assertEqual(self.tried, ["udp", "tcp"])

    def test_live_source_never_uses_cloud_when_local_camera_is_gone(self):
        self.addr = None
        with self.assertLogs("yoosee_cloud.controller", "DEBUG") as logs:
            _, got = self._live_source("local", [b"a"])
        self.assertEqual(got, ([], "mpegts", "local RTSP"))
        self.assertEqual(self.tried, [])
        self.assertIn(f"camera {DEV}: no local live view, no address or password, local only", "\n".join(logs.output))

    def test_rtsp_stream_skips_when_snapshot_just_failed(self):
        _, c = self._ctrl("auto")
        started = []

        async def rtsp(ffmpeg, url, transport):
            started.append(url)
            yield b"a"

        async def run():
            with mock.patch.object(local, "rtsp_ts", rtsp):
                async with c.rtsp_lock:
                    task = asyncio.ensure_future(anext(c.rtsp_stream("rtsp://x"), None))
                    await asyncio.sleep(0)
                    c.rtsp_broken()
                return await task

        self.assertIsNone(asyncio.run(run()))
        self.assertEqual(started, [])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class RtspSnapshotTest(unittest.IsolatedAsyncioTestCase):
    async def test_logs_the_rtsp_exchange_without_the_password(self):
        async def answer(reader, writer):
            while request := (await reader.readuntil(b"\r\n\r\n")).decode():
                cseq = request.split("CSeq: ")[1].split("\r\n")[0]
                status = ("200 OK" if request.startswith("OPTIONS") else "400 Bad Request" if "Authorization" in request
                          else '401 Unauthorized\r\nWWW-Authenticate: Digest realm="cam", nonce="n1"')
                writer.write(f"RTSP/1.0 {status}\r\nCSeq: {cseq}\r\n\r\n".encode())

        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            with self.assertLogs("yoosee_cloud.local", "DEBUG") as logs:
                self.assertIsNone(await local.rtsp_jpeg("ffmpeg", local.rtsp_url("127.0.0.1", "s3cret").replace(":554", f":{port}"), "udp"))
        finally:
            server.close()
        text = "\n".join(logs.output)
        self.assertIn("< RTSP/1.0 401 Unauthorized", text)
        self.assertIn('> Authorization: Digest username="admin", realm="cam"', text)
        self.assertIn("response=<hidden>", text)
        self.assertIn("< RTSP/1.0 400 Bad Request", text)
        self.assertIn("snapshot failed: [in#0", text)
        self.assertNotIn("s3cret", text)


if __name__ == "__main__":
    unittest.main()
