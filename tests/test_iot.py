import asyncio
import hashlib
import hmac
import struct
import unittest
import unittest.mock

import _support  # noqa: F401
from gwell import iot
from gwell.cloud import P2PAccount, material_hash
from gwell.crypto import RC5
from gwell.iot_session import IotError, IotSession

TERM_ID = 0x8000000111223344
SESSION_ID = 0x1122334455667788
TOKEN = b"\x01\x81" + bytes(range(2, 64))
MATERIAL = bytes(range(100, 132))
NOW_MS = 1700000000000
IOT_DEVICE = 4300000001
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

    def test_damaged_frames_are_rejected(self):
        for wire in (LIST[:-1], b"", LIST[:-1] + b"\0", INIT):
            with self.assertRaises(ValueError):
                iot.decode(wire)


class FakeServer(asyncio.DatagramProtocol):
    def __init__(self, token=TOKEN, kick=False):
        self.token, self.kick, self.key = token, kick, None
        self.seen, self.heartbeat = [], asyncio.get_running_loop().create_future()

    def connection_made(self, transport):
        self.transport = transport
        self.port = transport.get_extra_info("sockname")[1]

    def send(self, addr, magic, ftype, peer, seq, opt, body, ref=None):
        plain = iot._plain(magic, ftype, peer, seq, opt, body)
        if ref is not None:
            struct.pack_into("<I", plain, 0x10, ref)
        self.transport.sendto(iot._seal(plain, self.key) if opt >> 16 & 3 else bytes(plain), addr)

    def datagram_received(self, data, addr):
        f = iot.decode(data, self.key)
        self.seen.append((f.type, bool(f.opt & iot.OPT_ACK), f.magic))
        if f.opt & iot.OPT_ACK:
            return
        resp = f.magic, f.type + 1, f.peer_id, 1000 + len(self.seen)
        if f.type == iot.FT_LIST:
            entry = bytes((127, 0, 0, 1)) + bytes(16) + struct.pack(">HH5H", 0x100, 0x6603, *[self.port] * 5) + bytes(2)
            self.send(addr, *resp, iot.OPT_STATIC, bytes(6) + b"\x01\0" + entry)
        elif f.type == iot.FT_DETECT:
            self.send(addr, *resp, 0, f.body[:12] + bytes(20))
        elif f.type == iot.FT_CERTIFY:
            auth = f.body[-iot.AUTH_LEN:]
            mac = hmac.new(self.token[48:], struct.pack("<II", f.seq, f.ref) + auth[:16] + self.token[:48], hashlib.md5)
            code = 0 if mac.digest() == auth[-16:] else 4
            self.send(addr, f.magic, f.type, f.peer_id, f.seq, iot.OPT_STATIC | iot.OPT_ACK, struct.pack("<HHI", 0, code, 0))
            if not code:
                self.send(addr, *resp, iot.OPT_STATIC | iot.OPT_RESP | iot.OPT_NEED_ACK,
                          struct.pack("<HHQ", 0, 0, SESSION_ID) + f.body[4:40], f.seq)
                self.key = RC5(MATERIAL)
        elif f.type == iot.FT_INIT_INFO:
            device = struct.pack("<QBBH16s", IOT_DEVICE, 2, 1, 870, b"")
            self.send(addr, *resp, iot.OPT_SESSION | iot.OPT_RESP | iot.OPT_NEED_ACK,
                      struct.pack("<4H", 1, 0, 1, 0) + device, f.seq)
        elif f.type == iot.FT_HEARTBEAT:
            self.send(addr, *resp, iot.OPT_SESSION | iot.OPT_RESP, struct.pack("<H", 0) + bytes(7) + b"\x23" + bytes(6), f.seq)
            if self.kick:
                self.send(addr, f.magic, iot.FT_KICKOFF, f.peer_id, 5, iot.OPT_SESSION, bytes(8))
            elif not self.heartbeat.done():
                self.heartbeat.set_result(f.body)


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
        with self.assertRaisesRegex(IotError, "code 4"):
            await self.sign_in(session)

    async def test_takeover_closes_the_session(self):
        _, session = await self.open(kick=True)
        await self.sign_in(session)
        with self.assertRaisesRegex(IotError, "another sign-in"):
            await asyncio.wait_for(asyncio.shield(session.closed), 2)


if __name__ == "__main__":
    unittest.main()
