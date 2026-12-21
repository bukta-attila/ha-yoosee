import asyncio
import re
import struct
import unittest
import unittest.mock

from fake_iot import IOT_DEVICE, MATERIAL, SESSION_ID, TERM_ID, TOKEN, FakeCamera, FakeServer, record_list, stream_message
from gwell import iot, iot_call, iot_media, iot_playback
from gwell.av import AudioUnit, VideoUnit
from gwell.cloud import P2PAccount
from gwell.crypto import RC5
from gwell.iot_session import IotAuthError, IotError, IotSession

NOW_MS = 1700000000000
LIST = bytes.fromhex("7f152800c80ca6b0a612178d9f95f17aa449921600000100b403bcb04c02f4141b543c610e1bce3b")
LIST_RESP = bytes.fromhex(
    "7f16680034f5093373b8954d636c5ef971e310d6000001007dbfe834fa0cb292dda907fb3e7ee11379c8a84940465fb0"
    "696f953c4c62c37afcafc839edb9e19cf44fe96f23e6821879c8a84940465fb079c8a84940465fb05d84b73ae61f67e4"
    "22fc169ac2abb533")
DETECT = bytes.fromhex(
    "7f014400b055f7196b1b8b73e7cca0d369400ee800000100f4d06dbe2b7c3d0a3025468cd24ed4f9fcd4f19a43f516eefcd4"
    "f19a43f516eefcd4f19a43f516ee00000000")
CERTIFY = bytes.fromhex(
    "7f0ca400705dc3efa03b858e27c49425a260001534124d01275570c8d27f9280a57241cacb4b4978dd511f4c9204e9e405b2"
    "ad829a9b5624bc8737c17e2c160c080400000068e5cf8b01000000000000000000000101f79ac8c9cacbcccdcecfd0d1d2d3"
    "8b782f2297cb4e8fcf2799f8acc61535db60998f6b7968de6bafb373efd248b35bf5d78cbbdf688dd367e8910b74004e4c31"
    "331b24c28e20ddf52b3f67ea3500")
INIT = bytes.fromhex(
    "7ea63e00899f1f125b7115e4b4a75171bd02fe4d34120e006770f5ec353e3168e17242cb08cf36b71ebff24c557d90c41ebf"
    "f24c557d90c4010000008008")
HEART = bytes.fromhex(
    "7ea03000a1004943e88795ec9c3807200ef47e4534120a00e9d6e438c70835a36730b028faeb00ea9ae715acfa075c06")
CALLING = bytes.fromhex(
    "7ea4b100d14d8441c6d8ab3eec75ca2220ab4097080a0600915fc08263dc482bd17aa772ec3b0836a9e13184474898d7beae"
    "4bdaad9f0b12f47eb683fe95133b6c54bcd15ba53cbdf47eb683fe95133bf47eb683fe95133bf47eb683fe95133bf47eb683"
    "fe95133bf47eb683fe95133bf47eb683fe95133b7ef95e87d5b0afb39a6f42f9e01b36020e745908efb2e0b07b782018dc81"
    "8102f47eb683fe95133bac8ce99f11f155e9252c474bb9a183e902")


def fixed_rand(n):
    return b"\x34\x12" if n == 2 else bytes(range(200, 200 + n))


class FrameTest(unittest.TestCase):
    def test_device_family(self):
        self.assertFalse(iot.is_iot_device(4294967296))
        self.assertTrue(iot.is_iot_device(4294967297))

    def test_requests_match_reference_encoder(self):
        key = RC5(MATERIAL)
        self.assertEqual(iot.build_list(TERM_ID), LIST)
        self.assertEqual(iot.build_detect(TERM_ID, 7, NOW_MS), DETECT)
        self.assertEqual(iot.build_certify(TERM_ID, TOKEN, 7, NOW_MS, MATERIAL, fixed_rand), CERTIFY)
        self.assertEqual(iot.build_init_info(SESSION_ID, key, 8, fixed_rand), INIT)
        self.assertEqual(iot.build_heartbeat(SESSION_ID, key, 9, 1, "192.0.2.10", 40000, fixed_rand), HEART)

    def test_calling_matches_reference_encoder(self):
        wire = iot.build_calling(
            SESSION_ID, RC5(bytes(range(32))), 7, link_id=0xABCDEF, tid=TERM_ID, device_id=IOT_DEVICE, ip="192.0.2.10",
            port=40000, mtp_key=bytes(range(64, 72)), stream_id=0x01020304, conn_type=iot.CALL_LIVE,
            param=iot_media.live_param(),
            rand=lambda n: bytes(range(9, 9 + n)))
        self.assertEqual(wire, CALLING)

    def test_playback_calling_differs_only_in_the_stream_block(self):
        key, param = RC5(bytes(range(32))), iot_playback.build_playback_param(1766140200123, 1766140205123)
        bodies = [iot.decode(iot.build_calling(
            SESSION_ID, key, 7, link_id=1, tid=TERM_ID, device_id=IOT_DEVICE, ip="192.0.2.10", port=40000, mtp_key=bytes(8),
            stream_id=5, conn_type=conn, param=p), key).body
            for conn, p in ((iot.CALL_LIVE, iot_media.live_param()), (iot.CALL_PLAYBACK, param))]
        self.assertEqual(bodies[0][:0x70], bodies[1][:0x70])
        self.assertEqual(bodies[1][0x70:], struct.pack("<II", 2, 1) + param + b"\x40")

    def test_rc5_64_known_vector(self):
        self.assertEqual(iot.rc5_64_encrypt(bytes(range(24)), bytes(range(16)), 24).hex(),
                         "a46772820edbce0235abea32ae7178da")

    def test_server_list(self):
        self.assertEqual(iot.parse_list_resp(iot.decode(LIST_RESP).body), [
            iot.Server("192.0.2.1", 0x0366, (28800, 28800, 28801, 26600, 28802)),
            iot.Server("192.0.2.2", 0x036A, (8443, 8443, 28801, 26600, 28802))])

    def test_response_without_checksum(self):
        frame = iot.decode(bytes.fromhex("7f0d2800568fd6c0074a497e0116810a0511cce500002100f29f3773cebfd2f47c9633bb233e1d18"))
        self.assertEqual((frame.type, frame.peer_id, frame.body), (0x0D, TERM_ID, bytes(range(16))))

    def test_compressed_frame(self):
        packed = (bytes.fromhex("491c1b") + struct.pack("<I", 0x80000100) + b"abcdefgh"
                  + struct.pack("<H", 0xCB << 5 | 6 << 2) + b"tail-bytes!")
        key = RC5(MATERIAL)
        wires = [iot._seal(iot._plain(iot.MAGIC_SESSION, iot.FT_INNER, SESSION_ID, 5,
                                      iot.OPT_SESSION | iot.OPT_COMPRESSED | size << 1, packed), key) for size in (27, 26)]
        frame = iot.decode(wires[0], key)
        self.assertEqual((frame.body, frame.opt), (b"abcdefghabcdefghtail-bytes!", iot.OPT_SESSION))
        with self.assertRaises(ValueError):
            iot.decode(wires[1], key)

    def test_damaged_frames_are_rejected(self):
        for wire in (LIST[:-1], b"", LIST[:-1] + b"\0", INIT):
            with self.assertRaises(ValueError):
                iot.decode(wire)


class SessionTest(unittest.IsolatedAsyncioTestCase):
    async def open(self, **kwargs):
        transport, server = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: FakeServer(**kwargs), local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        account = P2PAccount(1, 2, 3, 4, 5, access_id=str(TERM_ID - (1 << 64)), access_token=TOKEN.hex())
        session = IotSession(account, list_host="127.0.0.1", list_port=server.port)
        self.addCleanup(session.close)
        return server, session

    async def sign_in(self, session):
        with unittest.mock.patch("gwell.iot_session.os.urandom", lambda n: MATERIAL[:n]):
            await session.start()

    async def test_sign_in_and_heartbeat(self):
        server, session = await self.open()
        await self.sign_in(session)
        self.assertEqual(session.devices, [iot.Device(IOT_DEVICE, True, 2, 870, bytes(16))])
        body = await asyncio.wait_for(server.heartbeat, 2)
        self.assertEqual(struct.unpack_from("<I", body, 20)[0], 1)
        await asyncio.sleep(0.05)
        self.assertEqual(session.heartbeat_interval, 35)
        self.assertEqual(server.seen, [
            (iot.FT_LIST, False, 0x7F), (iot.FT_DETECT, False, 0x7F), (iot.FT_CERTIFY, False, 0x7F),
            (0x0D, True, 0x7F), (iot.FT_INIT_INFO, False, 0x7E), (0xA7, True, 0x7E), (iot.FT_HEARTBEAT, False, 0x7E)])

    async def test_wrong_token_is_reported(self):
        _, session = await self.open(token=bytes(64))
        with self.assertRaisesRegex(IotAuthError, "code 4"):
            await self.sign_in(session)

    async def test_takeover_closes_the_session(self):
        _, session = await self.open(kick=True)
        await self.sign_in(session)
        with self.assertRaisesRegex(IotError, "another sign-in"):
            await asyncio.wait_for(asyncio.shield(session.closed), 2)


class DroppedPacketTest(unittest.IsolatedAsyncioTestCase):
    async def test_first_drops_show_the_bytes_then_only_a_count(self):
        session = IotSession(P2PAccount(1, 2, 3, 4, 5, access_id="1", access_token=TOKEN.hex()))
        session._key = RC5(MATERIAL)

        def damaged(ftype, opt, body):
            f = iot._plain(iot.MAGIC_SESSION, ftype, SESSION_ID, 7, opt, body)
            f[0x10] ^= 1
            return iot._seal(f, session._key)
        body = bytes(range(40))
        with self.assertLogs("gwell.iot_session", "DEBUG") as logs:
            for _ in range(20):
                session.datagram_received(damaged(iot.FT_INNER, iot.OPT_SESSION, body), ("127.0.0.1", 1))
            session.datagram_received(damaged(iot.FT_CERTIFY + 1, iot.OPT_STATIC, body), ("127.0.0.1", 1))
            session.datagram_received(b"\x70\x01" + bytes(6), ("127.0.0.1", 1))
        lines = [x.split(":", 2)[2] for x in logs.output]
        what = "dropped packet: IoTVideo frame checksum mismatch (7eb9, 64 bytes)"
        self.assertEqual(lines[0], lines[2])
        self.assertRegex(lines[0], rf"^{re.escape(what)}, type 0xb9, seq 7, flags 0x00020000, ref 0x[0-9a-f]{{8}}, "
                                   rf"checksum 0x[0-9a-f]{{8}}, body {body.hex()}$")
        self.assertEqual(lines[3:6], [f"{what}, {n} times so far" for n in (4, 8, 16)])
        self.assertEqual(lines[6], "dropped packet: IoTVideo frame checksum mismatch (7e0d, 64 bytes), sign-in frame, bytes not logged")
        self.assertEqual(lines[7], "dropped packet: not an IoTVideo frame (7001, 8 bytes), raw 7001000000000000")
        self.assertEqual(len(lines), 8)


KEY_PICTURE = b"\0\0\0\1\x67abc\0\0\0\1\x68de\0\0\0\1\x65" + bytes(range(256)) * 60
PICTURE = b"\0\0\0\1\x41" + bytes(700)
SOUND = (b"\x3c" + bytes(31), b"\x3c" + bytes(range(31)))


def v1_stream():
    head = iot_media.V1_MAGIC + struct.pack("<BBHBBBBIHBBHHI", 0, 1, 0, 5, 0, 0, 1, 8000, 160, 1, 15, 1920, 0, 1080)

    def frame(video, pts, sounds=()):
        return (iot_media.V1_MAGIC + struct.pack("<BBHIQQ", 0, 0, len(sounds), len(video), pts, pts)
                + b"".join(struct.pack("<H", len(x)) for x in sounds) + b"".join(sounds) + video)
    return head + frame(KEY_PICTURE, 1000, SOUND) + b"junk" + frame(PICTURE, 67000)


def v2_stream():
    def rtc(kind, payload):
        return struct.pack("<HHI", kind, 0, len(payload)) + payload

    def data(flags, count, pts, payload, source=1):
        return rtc(0x80, struct.pack("<BBBBIQ", flags, 0, source, count, 0, pts) + payload)

    def part(kind, offset, payload):
        return rtc(kind, struct.pack("<III", 9, offset, 0) + payload)
    formats = (struct.pack("<BBBBHHfBB6x", 0, 1, 1, 0, 1920, 1080, 15.0, 1, 0)
               + struct.pack("<BBBBIHBBBB6x", 0, 2, 1, 0, 8000, 160, 1, 16, 5, 0))
    key = data(6, 0, 1000, KEY_PICTURE)
    sound = b"".join(struct.pack("<HIH", len(x), i * 20000, 0) + x for i, x in enumerate(SOUND))
    return (rtc(0x81, b"\0\x02" + formats) + part(0xF0, len(key), key[:4000]) + data(1, 2, 1000, sound)
            + part(0xF1, 4000, key[4000:8000]) + b"??" + part(0xF2, 8000, key[8000:])
            + data(2, 0, 2000, PICTURE, source=2) + data(2, 0, 67000, PICTURE))


class ControlTest(unittest.TestCase):
    def test_live_records_are_those_proven_on_cameras(self):
        tail = ("040302010%d000000000000000100000001000000" "02" + "00" * 22 + "db36" + "00" * 13 + "0000" "0100" "0000" + "00" * 8)
        for command, head in ((iot_media.CMD_INIT, "03024c00"), (iot_media.CMD_START, "03004c00")):
            self.assertEqual(iot_media.build_control(0x01020304, command, iot.CALL_LIVE, iot_media.live_param()).hex(),
                             head + tail % command)

    def test_playback_records(self):
        param = iot_playback.build_playback_param(1000, 6000)
        record = iot_media.build_control(5, iot_media.CMD_INIT, iot.CALL_PLAYBACK, param)
        self.assertEqual(struct.unpack_from("<5I", record, 4), (5, 1, 0, 2, 1))
        self.assertEqual(record[24:56], param)

    def test_user_records_are_decrypted(self):
        key = RC5(bytes(8))
        record = struct.pack("<BBH", iot_media.TLV_USER, 0, 20) + key.encrypt_ecb(bytes(range(16)))
        self.assertEqual(iot_media.RecordReader(key).feed(record), [(iot_media.TLV_USER, bytes(range(16)))])


class MediaTest(unittest.TestCase):
    def test_messages_in_the_stream(self):
        over = iot_playback.Message(iot_playback.CMD_END_OF_FILE, 0, bytes(range(16)))
        user = struct.pack("<BBHI", 0, 17, 0, 0) + over.payload
        v1 = v1_stream() + stream_message(over.cmd, over.payload) + iot_media.V1_MAGIC + struct.pack("<BBH", 0, 2, 24) + user
        v2 = v2_stream() + struct.pack("<HHI", 0x82, 0, 24) + user
        for stream, count in ((v1, 2), (v2, 1)):
            parser = iot_media.MediaParser()
            items = [x for i in range(0, len(stream), 5) for x in parser.feed(stream[i:i + 5])]
            self.assertEqual(items[-count:], [over] * count)
            self.assertEqual(len([x for x in items if isinstance(x, VideoUnit)]), 2)

    def test_both_stream_versions_in_any_chunking(self):
        for version, stream in ((1, v1_stream()), (2, v2_stream())):
            for size in (1, 7, 1300, len(stream)):
                parser = iot_media.MediaParser()
                items = [x for i in range(0, len(stream), size) for x in parser.feed(stream[i:i + size])]
                self.assertEqual(parser.version, version)
                self.assertEqual((items[0].video, items[0].audio), ("h264", "amr"))
                self.assertIn("1920x1080 15 fps", items[0].detail)
                self.assertEqual([x for x in items if isinstance(x, VideoUnit)], [
                    VideoUnit(1000, KEY_PICTURE, True, "h264"), VideoUnit(67000, PICTURE, False, "h264")])
                self.assertEqual([f for x in items if isinstance(x, AudioUnit) for f in x.frames], list(SOUND))

    def test_damaged_stream_does_not_raise(self):
        for stream in (v1_stream(), v2_stream()):
            for i in range(4, 200):
                broken = bytearray(stream)
                broken[i] ^= 0xFF
                iot_media.MediaParser().feed(bytes(broken))

    def test_route_list_keeps_both_udp_port_orders(self):
        entry = bytes(8) + struct.pack("<HH", 0, 0x1234) + bytes((192, 0, 2, 1))
        tcp = bytes(8) + struct.pack("<HH", 4, 443) + bytes((192, 0, 2, 2))
        body = bytearray(struct.pack("<HHI", 2, 0, 7) + bytes(0x58) + b"\x02\0" + entry + tcp)
        body[0x42:0x44], body[0x4C:0x50] = struct.pack("<H", 5000), bytes((192, 0, 2, 9))
        self.assertEqual(iot.parse_call_routes(bytes(body)), iot.CallRoutes(
            7, ("192.0.2.9", 5000), (("192.0.2.1", 0x3412), ("192.0.2.1", 0x1234), ("192.0.2.2", 443)), 2, 1, 1))


class CallTest(SessionTest):
    test_sign_in_and_heartbeat = test_wrong_token_is_reported = test_takeover_closes_the_session = None

    async def watch(self, camera, count=3, **kwargs):
        server, session = await self.open(camera=camera, **kwargs)
        self.addCleanup(camera.stop)
        await self.sign_in(session)
        call = iot_call.IotCall(session, IOT_DEVICE)
        items = []
        try:
            async with asyncio.timeout(10):
                await call.open()
                units = call.units()
                while len(items) < count:
                    items.append(await anext(units))
        finally:
            await call.close()
        await asyncio.sleep(0.05)
        self.assertEqual(camera.hung_up, (0, call.link_id, iot.HANGUP_CODE))
        self.assertEqual(session.calls, {})
        return items

    def check_items(self, items):
        self.assertEqual([x.data for x in items if isinstance(x, VideoUnit)], [KEY_PICTURE, PICTURE])
        self.assertEqual([f for x in items if isinstance(x, AudioUnit) for f in x.frames], list(SOUND))

    async def test_live_over_lossy_relay(self):
        camera = FakeCamera(v1_stream(), drop_every=5)
        self.check_items(await self.watch(camera))
        self.assertTrue(camera.metered)

    async def test_second_stream_version(self):
        self.check_items(await self.watch(FakeCamera(v2_stream()), count=4))

    async def test_camera_that_needs_the_extra_start_frame(self):
        with unittest.mock.patch.object(iot_call, "KICK_AFTER_S", 0.5):
            self.check_items(await self.watch(FakeCamera(v1_stream(), wait_for_kick=True)))

    async def test_routes_sent_without_the_session(self):
        self.check_items(await self.watch(FakeCamera(v1_stream()), foreign=True))

    async def test_unreadable_stream_ends_with_a_reason(self):
        noise = FakeCamera(iot_media.V1_MAGIC + b"\xee" * 3_000_000)
        with (unittest.mock.patch.object(iot_call, "IDLE_TIMEOUT_S", 1.5),
              self.assertLogs("gwell.iot_call", "DEBUG") as logs,
              self.assertRaisesRegex(IotError, "sent no picture")):
            await self.watch(noise)
        self.assertIn("call ended while waiting for the picture", logs.output[-1])

    async def test_dropped_audio_is_logged_once(self):
        stream = bytearray(v1_stream())
        stream[8] = 1
        with self.assertLogs("gwell.iot_call", "DEBUG") as logs:
            items = await self.watch(FakeCamera(bytes(stream)), count=2)
        self.assertEqual([x.data for x in items], [KEY_PICTURE, PICTURE])
        dropped = [x for x in logs.output if "dropped alaw audio" in x]
        self.assertEqual(dropped, [f"DEBUG:gwell.iot_call:dropped alaw audio: pts 1000, frames of [32, 32] bytes, {SOUND[0].hex()}"])
        self.assertRegex(logs.output[-1], r"records by type \{.*\}, 1 audio units dropped$")

    async def test_routes_tried_are_logged(self):
        with self.assertLogs("gwell.iot_call", "DEBUG") as logs:
            self.check_items(await self.watch(FakeCamera(v1_stream())))
        self.assertTrue(any(re.search(r"trying (lan|relay) \d+ private port \d+", x) for x in logs.output))
        self.assertRegex(logs.output[-1], r"call ended while streaming in round \d+:")

    async def test_refusal_is_reported(self):
        with self.assertRaisesRegex(IotError, "reason 7"):
            await self.watch(FakeCamera(b"", reject=True))

    async def test_offline_camera_is_reported(self):
        with self.assertRaisesRegex(IotError, "offline"):
            await self.watch(FakeCamera(b""), error=8000)

    async def query(self, camera, cmd=iot_playback.CMD_LIST):
        server, session = await self.open(camera=camera)
        await self.sign_in(session)
        try:
            return server, await session.records(IOT_DEVICE, cmd, 1000, 900_000_000)
        finally:
            await asyncio.sleep(0.05)
            self.assertEqual(session._queries, {})

    async def test_recording_list_in_packages_and_pages(self):
        records = [(1000 + i * 60_000, 59_000) for i in range(200)]
        camera = FakeCamera(b"", records=records)
        with self.assertLogs("gwell.iot_session", "DEBUG") as logs:
            server, found = await self.query(camera)
        first = iot_playback.LIST_ITEMS[3].pack(0, 59_000, 0).hex()
        self.assertTrue(any(re.search(rf"recording list: page 0 of 3, package 0, 30 entries, start \w+{first}$", x)
                            for x in logs.output))
        self.assertEqual(found, [iot_playback.Record(*r, "alarm") for r in records])
        self.assertEqual([r[3] for r in camera.requests], [0, 1, 2])
        self.assertEqual(server.receipts, [500, 501, 500, 501, 500, 501])

    async def test_recording_list_too_big_for_one_frame(self):
        records = [(1000 + i * 60_000, 59_000) for i in range(80)]
        server, found = await self.query(FakeCamera(b"", records=records, package=80))
        self.assertEqual(found, [iot_playback.Record(*r, "alarm") for r in records])
        self.assertEqual(server.receipts, [500])

    async def test_empty_recording_list(self):
        self.assertEqual((await self.query(FakeCamera(b"")))[1], [])

    async def test_unreadable_list_is_logged_whole(self):
        camera = FakeCamera(b"", records=[(1000, 59_000)])
        answer = camera.answer
        camera.answer = lambda message: [x[:-3] for x in answer(message)]
        with (self.assertLogs("gwell.iot_session", "DEBUG") as logs,
              self.assertRaisesRegex(IotError, "unreadable recording list")):
            await self.query(camera)
        payload = record_list(3, 0, 1, iot_playback.LAST_PACKAGE, [(1000, 59_000)])[:-3].hex()
        self.assertIn(f"DEBUG:gwell.iot_session:recording list: unreadable (truncated record list), {payload}", logs.output)

    async def test_list_error_is_reported(self):
        with self.assertRaisesRegex(IotError, "day list \\(code 20142\\)"):
            await self.query(FakeCamera(b"", list_error=20142), iot_playback.CMD_DATE_LIST)

    async def test_silent_camera_is_reported(self):
        camera = FakeCamera(b"")
        camera.answer = lambda message: []
        with (unittest.mock.patch("gwell.iot_session.QUERY_TIMEOUT_S", 0.1),
              self.assertRaisesRegex(IotError, "did not send the recording list")):
            await self.query(camera)

    async def play(self, camera):
        server, session = await self.open(camera=camera)
        self.addCleanup(camera.stop)
        await self.sign_in(session)
        call = iot_call.IotCall(session, IOT_DEVICE, iot_playback.build_playback_param(1000, 6000))
        try:
            async with asyncio.timeout(10):
                await call.open()
                return [x async for x in call.units()]
        finally:
            await call.close()

    async def test_playback_stops_at_the_end_of_the_file(self):
        camera = FakeCamera(v1_stream())
        with self.assertLogs("gwell.iot_call", "DEBUG") as logs:
            self.check_items(await self.play(camera))
        self.assertEqual(camera.played, (1000, 6000))
        self.assertTrue(any("file begins" in x for x in logs.output))
        self.assertTrue(any("playback ended while streaming, code 0" in x for x in logs.output))

    async def test_unplayable_recording_is_reported(self):
        with self.assertRaisesRegex(IotError, "could not play the recording \\(code 20137\\)"):
            await self.play(FakeCamera(b"", play_error=20137))

    async def test_slow_consumer_is_not_a_silent_camera(self):
        server, session = await self.open(camera=(camera := FakeCamera(v1_stream())))
        self.addCleanup(camera.stop)
        await self.sign_in(session)
        call = iot_call.IotCall(session, IOT_DEVICE, iot_playback.build_playback_param(1000, 1000))
        items = []
        try:
            with unittest.mock.patch.object(iot_call, "IDLE_TIMEOUT_S", 1):
                await call.open()
                async for item in call.units():
                    items.append(item)
                    await asyncio.sleep(1.2 if len(items) < 3 else 0)
        finally:
            await call.close()
        self.check_items(items)


if __name__ == "__main__":
    unittest.main()
