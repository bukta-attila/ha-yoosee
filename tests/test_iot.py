import unittest

import _support  # noqa: F401
from gwell import iot

TERM_ID = 0x8000000111223344
LIST = bytes.fromhex("7f152800c80ca6b0a612178d9f95f17aa449921600000100b403bcb04c02f4141b543c610e1bce3b")
LIST_RESP = bytes.fromhex(
    "7f16680034f5093373b8954d636c5ef971e310d6000001007dbfe834fa0cb292dda907fb3e7ee11379c8a84940465fb0"
    "696f953c4c62c37afcafc839edb9e19cf44fe96f23e6821879c8a84940465fb079c8a84940465fb05d84b73ae61f67e4"
    "22fc169ac2abb533")


class IotTest(unittest.TestCase):
    def test_device_family(self):
        self.assertFalse(iot.is_iot_device(4294967296))
        self.assertTrue(iot.is_iot_device(4294967297))

    def test_list_request(self):
        self.assertEqual(iot.build_list(TERM_ID), LIST)
        frame = iot.decode(LIST)
        self.assertEqual((frame.type, frame.peer_id), (iot.FT_LIST, TERM_ID))

    def test_list_response(self):
        self.assertEqual(iot.parse_list_resp(iot.decode(LIST_RESP)), [
            iot.Server("192.0.2.1", 0x6603, (28800, 28800, 28801, 26600, 28802)),
            iot.Server("192.0.2.2", 0x6A03, (8443, 8443, 28801, 26600, 28802))])

    def test_response_without_checksum(self):
        frame = iot.decode(bytes.fromhex("7f0d2800568fd6c0074a497e0116810a0511cce500002100f29f3773cebfd2f47c9633bb233e1d18"))
        self.assertEqual((frame.type, frame.peer_id, frame.body), (0x0D, TERM_ID, bytes(range(16))))

    def test_damaged_frames_are_rejected(self):
        for wire in (LIST[:-1], b"", LIST[:-1] + b"\0"):
            with self.assertRaises(ValueError):
                iot.decode(wire)


if __name__ == "__main__":
    unittest.main()
