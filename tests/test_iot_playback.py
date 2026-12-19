import struct
import unittest

import _support  # noqa: F401
from gwell import iot_playback as pb

FILE_MS = 1766140200123
DEVICE = 0x00000001_1C00_2A7B
TID = 0x0123456789ABCDEF


def _type(name: bytes) -> bytes:
    return name.ljust(17, b"\0")


class MessageTest(unittest.TestCase):
    def test_header_layout(self):
        self.assertEqual(pb.build_msg(pb.CMD_LIST, 0x11223344, b"\xaa"), bytes.fromhex("0010000044332211aa"))

    def test_parse(self):
        self.assertEqual(pb.parse_msg(bytes.fromhex("0010000078563412") + b"xy"), pb.Message(16, 0x12345678, b"xy"))

    def test_short(self):
        with self.assertRaises(ValueError):
            pb.parse_msg(b"\0" * 7)


class PlaybackParamTest(unittest.TestCase):
    def test_offsets(self):
        p = pb.build_playback_param(FILE_MS, FILE_MS + 5000)
        self.assertEqual(len(p), 32)
        self.assertEqual(struct.unpack_from("<BQQHI", p), (0, FILE_MS + 5000, FILE_MS, 0, 1000))
        self.assertEqual(p[23:], bytes(9))


class ListRequestTest(unittest.TestCase):
    def test_recordings_use_version_3(self):
        r = pb.build_list_request(pb.CMD_LIST, 1000, 2000, 1)
        self.assertEqual(r, b"\x03" + struct.pack("<QQII", 1000, 2000, pb.PER_PAGE, 1) + bytes(17) + b"\x01")

    def test_days_use_version_2(self):
        r = pb.build_list_request(pb.CMD_DATE_LIST, 1000, 2000, 0)
        self.assertEqual(r, b"\x02" + struct.pack("<QQII", 1000, 2000, pb.PER_PAGE, 0) + bytes(17))


class ListResponseTest(unittest.TestCase):
    def test_v3_page(self):
        head = b"\x03" + struct.pack("<IIIIQ", pb.LAST_PACKAGE, 0, 3, 2, FILE_MS) + b"\x02"
        types = _type(b"normal") + _type(b"alarm")
        items = struct.pack("<QIB", 0, 60000, 0) + struct.pack("<QIB", 61000, 30500, 1)
        self.assertEqual(len(head), 26)
        self.assertEqual(pb.parse_list(head + types + items), pb.RecordPage(0, 3, pb.LAST_PACKAGE, [
            pb.Record(FILE_MS, 60000, "normal"), pb.Record(FILE_MS + 61000, 30500, "alarm")]))

    def test_v2_middle_package(self):
        head = b"\x02" + struct.pack("<IIIIQ", 0, 1, 2, 1, FILE_MS) + b"\x01"
        page = pb.parse_list(head + _type(b"A") + struct.pack("<IIB", 500, 1000, 0))
        self.assertEqual(page, pb.RecordPage(1, 2, 0, [pb.Record(FILE_MS + 500, 1000, "A")]))

    def test_empty(self):
        page = pb.parse_list(b"\x03" + struct.pack("<IIIIQ", pb.LAST_PACKAGE, 4, 0, 0, 0) + b"\x00")
        self.assertEqual(page, pb.RecordPage(4, 0, pb.LAST_PACKAGE, []))

    def test_date_list(self):
        day = 86400000
        head = b"\x02" + struct.pack("<IIIIQ", pb.LAST_PACKAGE, 0, 1, 2, 1766102400000) + b"\x00"
        page = pb.parse_list(head + struct.pack("<IIB", 0, 0, 0) + struct.pack("<IIB", day, 0, 0))
        self.assertEqual([r.start_ms for r in page.records], [1766102400000, 1766102400000 + day])

    def test_truncated_and_version(self):
        head = b"\x03" + struct.pack("<IIIIQ", 0, 0, 1, 1, 0) + b"\x00"
        with self.assertRaises(ValueError):
            pb.parse_list(head + bytes(12))
        with self.assertRaises(ValueError):
            pb.parse_list(b"\x04" + head[1:])


class PassthroughTest(unittest.TestCase):
    def test_body_layout_matches_frame_offsets(self):
        msg = pb.build_msg(pb.CMD_LIST, 9, b"\x03")
        frame = bytes(0x18) + pb.build_passthrough_body(DEVICE, TID, 0x55, msg)
        self.assertEqual(struct.unpack_from("<I", frame, 0x18)[0], 2)
        self.assertEqual(struct.unpack_from("<Q", frame, 0x1C)[0], DEVICE)
        self.assertEqual(struct.unpack_from("<Q", frame, 0x24)[0], TID)
        self.assertEqual(struct.unpack_from("<I", frame, 0x2C)[0], 0x55)
        self.assertEqual(struct.unpack_from("<H", frame, 0x30)[0], len(msg))
        self.assertEqual(frame[0x34:], msg)

    def test_negative_device_id(self):
        body = pb.build_passthrough_body(-2, TID, 1, b"")
        self.assertEqual(struct.unpack_from("<Q", body, 4)[0], 0xFFFFFFFFFFFFFFFE)

    def test_parse_camera_reply_and_receipt(self):
        msg = bytes.fromhex("0010000009000000") + b"\x03"
        p = pb.parse_passthrough(struct.pack("<IQQIH2x", 0, TID, DEVICE, 77, len(msg)) + msg)
        self.assertEqual(p, pb.Passthrough(TID, DEVICE, 77, msg))
        self.assertEqual(pb.build_receipt_body(p), struct.pack("<IQQIH2x", 0, DEVICE, TID, 77, 0))

    def test_inner_message_is_not_passthrough(self):
        self.assertIsNone(pb.parse_passthrough(struct.pack("<IQQIH2x", 1, 0, 0, 0, 0) + bytes(16)))

    def test_truncated(self):
        with self.assertRaises(ValueError):
            pb.parse_passthrough(struct.pack("<IQQIH2x", 0, 0, 0, 0, 9) + b"x")


if __name__ == "__main__":
    unittest.main()
