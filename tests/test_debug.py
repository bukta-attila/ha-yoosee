import logging
import sys
import types
import unittest.mock

from fake_iot import IOT_DEVICE
from synth_av import HAVE_FFMPEG, av_blob
from test_iot_controller import STREAM_HEAD, IotControllerTest as Base
from yoosee_cloud import controller as ctl

const, loader = types.ModuleType("homeassistant.const"), types.ModuleType("homeassistant.loader")
const.__version__ = "2026.12.0"
loader.async_get_integration = unittest.mock.AsyncMock(return_value=types.SimpleNamespace(version="1.0.2"))
with unittest.mock.patch.dict(sys.modules, {"homeassistant.const": const, "homeassistant.loader": loader}):
    from yoosee_cloud import debug

DEVICE = {"devId": str(IOT_DEVICE), "devName": "Nappali", "model": "GW_X1", "devIp": "203.0.113.9",
          "gwell": {"secretKey": "very-secret", "version": "13.1"}}


class DebugTest(unittest.IsolatedAsyncioTestCase):
    open = Base.open

    async def report(self, stream, **kwargs):
        c = await self.open(stream, **kwargs)
        c.subentry.title = "Nappali"
        self.account.entry.data.update(account="someone@example.com", account_password="hunter2-pw")
        debug._recorder.lines.clear()
        debug.start_recording()
        self.addCleanup(debug._PACKAGE.setLevel, logging.NOTSET)
        chunks = 0
        try:
            async for _ in c.live_stream():
                chunks += 1
                if chunks > 30:
                    break
        except ctl.GwellError:
            pass
        hass = types.SimpleNamespace(data={"yoosee_cloud": {"e1": self.account}})
        device_list = unittest.mock.AsyncMock(return_value={"data": {"deviceList": [DEVICE]}})
        with unittest.mock.patch.object(ctl, "fetch_device_list", device_list):
            text = await debug.debug_log(hass, c)
        for secret in (str(IOT_DEVICE), "Nappali", "203.0.113.9", "127.0.0.1", "very-secret", "someone@example.com",
                       "hunter2-pw", str(self.account.entry.data["p2p_session"]["access_token"])):
            self.assertNotIn(secret, text)
        return text

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_working_camera(self):
        text = await self.report(STREAM_HEAD + av_blob(6))
        for part in ("IoTVideo, 10 digit id", '"model": "GW_X1"', '"version": "13.1"', "signed in, 1 cameras", "relays 1 udp",
                     "connected over relay 0", "stream v1: video h264", "VideoUnit"):
            self.assertIn(part, text)

    async def test_refused_call(self):
        text = await self.report(b"", error=8000)
        self.assertIn("call status 8000", text)
        self.assertIn("camera is offline (code 8000)", text)

    def test_details_stay_out_of_the_home_assistant_log(self):
        debug.start_recording()
        self.addCleanup(debug._PACKAGE.setLevel, logging.NOTSET)
        log = logging.getLogger("yoosee_cloud.gwell.iot_call")
        root = logging.getLogger()
        seen = []
        handler = logging.Handler()
        handler.emit = lambda record: seen.append(record.getMessage())
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        log.debug("detail")
        log.warning("problem")
        self.assertEqual(seen, ["problem"])
        debug._PACKAGE.setLevel(logging.DEBUG)
        log.debug("wanted")
        self.assertEqual(seen, ["problem", "wanted"])
        self.assertEqual([line.split(": ")[1] for line in list(debug._recorder.lines)[-3:]], ["detail", "problem", "wanted"])
        logging.getLogger("asyncio").error("Task failed in custom_components/yoosee_cloud/api.py")
        logging.getLogger("other").error("unrelated")
        self.assertIn("Task failed", debug._recorder.lines[-1])

    def test_mask(self):
        self.assertEqual(debug._mask("/live?auth=abc-1&x=2", {}), "/live?auth=<hidden>&x=2")
        self.assertEqual(debug._mask("a 1234567 12345678 10.0.0.7:80 1.2.3", {"1234567": "<hidden>"}),
                         "a <hidden> 12345678 <ip>:80 1.2.3")


if __name__ == "__main__":
    unittest.main()
