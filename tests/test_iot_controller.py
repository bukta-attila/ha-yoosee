import asyncio
import struct
import subprocess
import unittest
import unittest.mock

from fake_iot import IOT_DEVICE, MATERIAL, TERM_ID, TOKEN, FakeCamera, FakeServer
from gwell import cloud, iot_media
from synth_av import HAVE_FFMPEG, av_blob
from test_controller import _Entry, _Hass, ctl
from yoosee_cloud.const import CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_LOGIN_REGION, CONF_P2P
from yoosee_cloud.login import account_to_dict

STREAM_HEAD = iot_media.V1_MAGIC + struct.pack("<BBHBBBBIHBBHHI", 0, 1, 0, 5, 0, 0, 1, 8000, 160, 1, 15, 1280, 0, 720)


def account(token):
    return cloud.P2PAccount(1, 2, 3, 4, 5, access_id=str(TERM_ID - (1 << 64)), access_token=token.hex())


class IotControllerTest(unittest.IsolatedAsyncioTestCase):
    async def open(self, stream, **kwargs):
        self.camera = FakeCamera(stream)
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

    async def test_failure_is_logged_once_and_recordings_are_refused(self):
        c = await self.open(b"", error=8000)
        with self.assertLogs("yoosee_cloud.controller", "WARNING") as logs:
            for _ in range(2):
                with self.assertRaisesRegex(ctl.GwellError, "offline"):
                    async for _ in c.live_stream():
                        pass
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Cam: live view failed: camera is offline (code 8000)", logs.output[0])
        with self.assertRaisesRegex(ctl.GwellError, "not supported yet"):
            await c.days()


if __name__ == "__main__":
    unittest.main()
