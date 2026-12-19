from __future__ import annotations

import ipaddress
import struct
from dataclasses import dataclass

from .crypto import GUTE_BASE_KEY, RC5

MAGIC = 0x7F
HEADER_LEN = 0x18
FT_LIST = 0x15
FT_LIST_RESP = 0x16
MODE_STATIC = 1
OPT_NO_CHECKSUM = 1 << 21
LIST_HOST = "list.iotvideo.cloudlinks.cn"
LIST_PORT = 51701
LIST_ENTRY_LEN = 0x24
MAX_DEVICE_ID_G = 1 << 32

_BASE = RC5(GUTE_BASE_KEY)


@dataclass(frozen=True)
class Frame:
    type: int
    peer_id: int
    frame_id: int
    opt: int
    body: bytes


@dataclass(frozen=True)
class Server:
    ip: str
    tag: int
    ports: tuple[int, ...]


def is_iot_device(device_id: int) -> bool:
    return device_id < 0 or device_id > MAX_DEVICE_ID_G


def _sealed_len(frame: bytes) -> int:
    length, opt = struct.unpack_from("<H", frame, 2)[0], struct.unpack_from("<I", frame, 0x14)[0]
    return length - (0x68 if opt >> 22 & 1 else HEADER_LEN) - (0x10 if opt >> 24 & 1 else 0)


def _checksum(plain: bytes) -> int:
    w = struct.unpack_from("<6I", plain, 0)
    value = (w[5] & 0xFFFFFF) ^ w[0] ^ w[1] ^ w[2] ^ w[3]
    for (word,) in struct.iter_unpack("<I", plain[HEADER_LEN:HEADER_LEN + _sealed_len(plain) // 4 * 4]):
        value ^= word
    return value


def _xor_id(f: bytearray) -> None:
    for i in range(8):
        f[4 + i] ^= f[0x0C + i]


def _frame_key(f: bytes) -> RC5:
    return RC5(bytes(f[:4]) + bytes(f[0x14:0x17]) + b"\0")


def encode(ftype: int, peer_id: int, body: bytes, *, frame_id: int = 0) -> bytes:
    f = bytearray(struct.pack("<BBHQIII", MAGIC, ftype, HEADER_LEN + len(body), peer_id, frame_id, 0,
                              MODE_STATIC << 16) + body)
    struct.pack_into("<I", f, 0x10, _checksum(f))
    key, end = _frame_key(f), HEADER_LEN + _sealed_len(f) // 8 * 8
    f[0x0C:0x14] = key.encrypt_block(bytes(f[0x0C:0x14]))
    f[HEADER_LEN:end] = key.encrypt_ecb(bytes(f[HEADER_LEN:end]))
    f[4:12] = _BASE.encrypt_block(bytes(f[4:12]))
    _xor_id(f)
    return bytes(f)


def decode(wire: bytes) -> Frame:
    if len(wire) < HEADER_LEN or wire[0] != MAGIC or struct.unpack_from("<H", wire, 2)[0] != len(wire):
        raise ValueError("not an IoTVideo frame")
    f = bytearray(wire)
    if f[0x16] & 3 != MODE_STATIC or _sealed_len(f) < 0:
        raise ValueError("unsupported IoTVideo frame")
    key, end = _frame_key(f), HEADER_LEN + _sealed_len(f) // 8 * 8
    _xor_id(f)
    f[4:12] = _BASE.decrypt_block(bytes(f[4:12]))
    f[0x0C:0x14] = key.decrypt_block(bytes(f[0x0C:0x14]))
    f[HEADER_LEN:end] = key.decrypt_ecb(bytes(f[HEADER_LEN:end]))
    peer_id, frame_id, checksum, opt = struct.unpack_from("<QIII", f, 4)
    if not opt & OPT_NO_CHECKSUM and checksum != _checksum(f):
        raise ValueError("IoTVideo frame checksum mismatch")
    return Frame(f[1], peer_id, frame_id, opt, bytes(f[HEADER_LEN:]))


def build_list(term_id: int) -> bytes:
    return encode(FT_LIST, term_id, b"\x01" + bytes(15))


def parse_list_resp(frame: Frame) -> list[Server]:
    b = frame.body
    if frame.type != FT_LIST_RESP or len(b) < 8 or len(b) < 8 + b[6] * LIST_ENTRY_LEN:
        raise ValueError("invalid IoTVideo server list")
    return [Server(str(ipaddress.IPv4Address(b[o:o + 4])), *struct.unpack_from(">H", b, o + 22),
                   struct.unpack_from(">5H", b, o + 24))
            for o in range(8, 8 + b[6] * LIST_ENTRY_LEN, LIST_ENTRY_LEN)]
