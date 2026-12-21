import json
import logging
import types
import unittest.mock

from fake_iot import IOT_DEVICE
from synth_av import HAVE_FFMPEG, av_blob
from test_iot_controller import STREAM_HEAD, IotControllerTest as Base
from yoosee_cloud import controller as ctl
from yoosee_cloud import diagnostics

DEVICE = {"devId": str(IOT_DEVICE), "devName": "Nappali", "model": "GW_X1", "devIp": "203.0.113.9", "deviceCate": "7", "linkType": 2,
          "devFunCode": 3, "properties": 1025, "gwell": {"secretKey": "very-secret", "version": "13.1", "devConfig": 9}}


class DiagnosticsTest(unittest.IsolatedAsyncioTestCase):
    open = Base.open

    async def report(self, stream, **kwargs):
        c = await self.open(stream, **kwargs)
        c.subentry.title = "Nappali"
        self.account.entry.data.update(account="someone@example.com", account_password="hunter2-pw")
        diagnostics._recorder.lines.clear()
        diagnostics.start_recording()
        self.addCleanup(diagnostics._PACKAGE.setLevel, logging.NOTSET)
        chunks = 0
        try:
            async for _ in c.live_stream():
                chunks += 1
                if chunks > 30:
                    break
        except ctl.GwellError:
            pass
        logging.getLogger("yoosee_cloud.gwell.iot_session").debug(
            "ignored frame 0xb9, 40 bytes, body 02000000%s", IOT_DEVICE.to_bytes(8, "little").hex())
        logging.getLogger("yoosee_cloud.api").debug(f"browser: {IOT_DEVICE} Nappali rtsp://admin:pw@203.0.113.9:554/onvif1")
        entries = types.SimpleNamespace(async_entries=lambda domain: [self.account.entry])
        hass = types.SimpleNamespace(data={"yoosee_cloud": {"e1": self.account}}, config_entries=entries)
        device_list = unittest.mock.AsyncMock(return_value={"data": {"deviceList": [DEVICE]}})
        with unittest.mock.patch.object(ctl, "fetch_device_list", device_list):
            report = await diagnostics.async_get_config_entry_diagnostics(hass, self.account.entry)
        text = json.dumps(report)
        self.assertIn("browser: <camera 1> <camera 1> rtsp://<hidden>", text)
        self.assertIn("body 02000000<camera 1>", text)
        for secret in (str(IOT_DEVICE), "Nappali", "203.0.113.9", "127.0.0.1", "very-secret", "someone@example.com",
                       "hunter2-pw", str(self.account.entry.data["p2p_session"]["access_token"]),
                       IOT_DEVICE.to_bytes(8, "little").hex()):
            self.assertNotIn(secret, text)
        return report, text

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    async def test_working_camera(self):
        report, text = await self.report(STREAM_HEAD + av_blob(6))
        for part in ('"type": "IoTVideo", "id_digits": 10', '"model": "GW_X1"', '"version": "13.1", "devConfig": 9',
                     '"deviceCate": "7", "linkType": 2, "devFunCode": 3, "properties": 1025', "signed in, 1 cameras", "relays 1 udp",
                     "connected over relay 0", "stream v1: video h264", "VideoUnit"):
            self.assertIn(part, text)

    async def test_refused_call(self):
        report, text = await self.report(b"", error=8000)
        self.assertIn("call status 8000", text)
        self.assertEqual(report["cameras"][0]["last_live_error"], "camera is offline (code 8000)")
        self.assertIn("live view failed", report["problems"][-1])
        self.assertIn("camera is offline (code 8000)", text)

    def test_ids_inside_logged_bytes_are_masked(self):
        secrets = {str(IOT_DEVICE): "<camera 1>", "-42": "<hidden>"}
        body = (IOT_DEVICE.to_bytes(8, "little") + (-42 & (1 << 64) - 1).to_bytes(8, "little")).hex()
        self.assertEqual(diagnostics._mask(f"camera {IOT_DEVICE}, body ff{body}ff", secrets),
                         "camera <camera 1>, body ff<camera 1><hidden>ff")

    def test_details_stay_out_of_the_home_assistant_log(self):
        diagnostics.start_recording()
        self.addCleanup(diagnostics._PACKAGE.setLevel, logging.NOTSET)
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
        diagnostics._PACKAGE.setLevel(logging.DEBUG)
        log.debug("wanted")
        self.assertEqual(seen, ["problem", "wanted"])
        self.assertEqual([line.split(": ")[1] for line in list(diagnostics._recorder.lines)[-3:]], ["detail", "problem", "wanted"])
        logging.getLogger("asyncio").error("Task failed in custom_components/yoosee_cloud/api.py")
        logging.getLogger("other").error("unrelated")
        self.assertIn("Task failed", diagnostics._recorder.lines[-1])
        kept = len(diagnostics._recorder.lines)
        for line in ("got 0x27 mesg ack, 0 bytes, flags 0x00000000", "send 0x21 heartbeat, try 1, 44 bytes", "marker ch3/sub1"):
            log.debug(line)
        self.assertEqual(len(diagnostics._recorder.lines), kept)
        log.debug("send 0x27 mesg, try 2, 52 bytes")
        self.assertEqual(len(diagnostics._recorder.lines), kept + 1)

    def test_mask(self):
        self.assertEqual(diagnostics._mask("/live?auth=abc-1&x=2", {}), "/live?auth=<hidden>&x=2")
        self.assertEqual(diagnostics._mask("a 1234567 12345678 10.0.0.7:80 1.2.3", {"1234567": "<hidden>"}),
                         "a <hidden> 12345678 <ip>:80 1.2.3")
        self.assertEqual(diagnostics._mask("ffmpeg:yoosee_cloud_01AB_1234567#audio=opus", {"1234567": "<camera 1>"}),
                         "ffmpeg:yoosee_cloud_01AB_<camera 1>#audio=opus")


if __name__ == "__main__":
    unittest.main()
