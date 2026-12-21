import asyncio
import json
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import _support
from fake_gwell import DEV_ID, AvSource, FakeCamera, FakeServer
from gwell import cloud, gute
from gwell.crypto import entry_pwd, gw_encode_password
from synth_av import HAVE_FFMPEG, av_blob
from test_controller import _Entry, _Hass, ctl
from yoosee_cloud import export
from yoosee_cloud.const import CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_LOGIN_REGION, CONF_P2P
from yoosee_cloud.login import account_to_dict


def _rec(h, m, s, dur):
    t = datetime(2026, 11, 17, h, m, s)
    return gute.Recording(t, dur, "A", gute.build_descriptor(t))


def _probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                        "-of", "json", str(path)], capture_output=True, check=True, timeout=30)
    return json.loads(r.stdout)


class PiecesTest(unittest.TestCase):
    def test_cuts_and_spans(self):
        a, b = _rec(10, 0, 0, 300), _rec(10, 5, 0, 300)
        got = export.pieces([b, a], datetime(2026, 11, 17, 10, 3, 0), datetime(2026, 11, 17, 10, 6, 0))
        self.assertEqual(got, [(a.descriptor, 180, 120), (b.descriptor, 0, 60)])

    def test_skips_gaps_and_slivers(self):
        a = _rec(10, 0, 0, 300)
        self.assertEqual(export.pieces([a], datetime(2026, 11, 17, 11, 0), datetime(2026, 11, 17, 11, 5)), [])
        self.assertEqual(export.pieces([a], datetime(2026, 11, 17, 10, 4, 59, 500000),
                                       datetime(2026, 11, 17, 10, 6)), [])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class ExportTest(unittest.TestCase):
    def test_ffmpeg_error_is_reported(self):
        async def chunks():
            yield b"not a video"
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(export.ExportError, "with code \\d+: .*Invalid data"):
                asyncio.run(export.write_part("ffmpeg", chunks(), Path(td) / "a.mp4", 5, lambda s: None))

    def test_join_error_is_reported(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(export.ExportError, r"join the parts, code [1-9]\d*: .*a\.mp4"):
            asyncio.run(export.join("ffmpeg", [Path(td, "a.mp4")], Path(td, "out.mp4")))

    def test_export_two_recordings(self):
        asyncio.run(asyncio.wait_for(self._run(), 120))

    async def _run(self):
        acc = cloud.P2PAccount(0x81000001, 11, 22, 33, 44, "1", "2", "3", "ab" * 64, "HU")
        pw = "offline-test-pw"
        cam = FakeCamera(gw_encode_password(entry_pwd(pw)), AvSource(av_blob()))
        await cam.start()
        srv = FakeServer(acc, cam)
        await srv.start()
        real = ctl.GwellClient
        ctl.GwellClient = lambda a, d, p: real(a, d, p, hosts=("127.0.0.1",), listsrv_port=srv.port)
        real_fetch, real_parse = ctl.fetch_device_list, ctl.parse_device_password

        async def fake_fetch(*a):
            return {}

        ctl.fetch_device_list, ctl.parse_device_password = fake_fetch, lambda *a: pw
        tmp = tempfile.TemporaryDirectory()
        hass = _Hass()
        hass.config = type("C", (), {"path": staticmethod(lambda *p: str(Path(tmp.name, *p)))})()
        entry = _Entry({CONF_ACCOUNT: "x", CONF_ACCOUNT_PASSWORD: "y", CONF_LOGIN_REGION: "HU",
                        CONF_P2P: account_to_dict(acc)}, {DEV_ID: {"title": "Cam"}})
        account = ctl.Account(hass, entry)
        c = account.cameras[DEV_ID]
        try:
            recs = await c.recordings(date(2026, 11, 17))
            first, second = sorted(recs, key=lambda r: r.start)
            start = first.end - timedelta(seconds=7)
            job = await c.export(start, int((second.start - start).total_seconds()) + 5)
            self.assertEqual([p[2] for p in job.parts], [7, 5])
            self.assertTrue(c.exporting)
            while job.state == "running":
                await asyncio.sleep(0.2)
            self.assertEqual(job.state, "done")
            self.assertEqual(job.done, 12)
            self.assertEqual(job.size, job.file.stat().st_size)
            info = _probe(job.file)
            self.assertAlmostEqual(float(info["format"]["duration"]), 12, delta=1.5)
            self.assertIn("video", {s["codec_type"] for s in info["streams"]})
            self.assertEqual(sorted(p.name for p in job.dir.iterdir()), [job.file.name])
            self.assertFalse(c.exporting)
            self.assertEqual(c._streams, 0)
            await c.export_drop()
            self.assertIsNone(c.job)
            self.assertFalse(job.file.exists())
            self.assertTrue(job.task.done())
            with self.assertRaises(ctl.GwellError):
                await c.export(datetime(2026, 11, 17, 3, 0), 60)
        finally:
            await account.shutdown()
            ctl.GwellClient = real
            ctl.fetch_device_list, ctl.parse_device_password = real_fetch, real_parse
            srv.close()
            cam.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
