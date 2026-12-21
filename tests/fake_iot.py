import asyncio
import hashlib
import hmac
import struct
import time

import _support  # noqa: F401
from gwell import iot, iot_media, iot_playback, kcp
from gwell.crypto import RC5

TERM_ID = 0x8000000111223344
SESSION_ID = 0x1122334455667788
TOKEN = b"\x01\x81" + bytes(range(2, 64))
MATERIAL = bytes(range(100, 132))
IOT_DEVICE = 4300000001


class FakeServer(asyncio.DatagramProtocol):
    def __init__(self, token=TOKEN, kick=False, camera=None, error=0, foreign=False):
        self.token, self.kick, self.key, self.camera, self.error = token, kick, None, camera, error
        self.foreign = foreign
        self.receipts = []
        self.unacked = set()
        self.seen, self.heartbeat = [], asyncio.get_running_loop().create_future()

    def connection_made(self, transport):
        self.transport = transport
        self.port = transport.get_extra_info("sockname")[1]

    def send(self, addr, magic, ftype, peer, seq, opt, body, ref=None):
        plain = iot._plain(magic, ftype, peer, seq, opt, body)
        if ref is not None:
            struct.pack_into("<I", plain, 0x10, ref)
        wire = iot._seal(plain, self.key) if opt >> 16 & 3 else bytes(plain)
        self.transport.sendto(wire, addr)
        if ftype == iot.FT_INNER and opt & iot.OPT_NEED_ACK:
            self.unacked.add(seq)
            asyncio.get_running_loop().call_later(0.6, self.resend, addr, seq, wire)

    def resend(self, addr, seq, wire):
        if seq in self.unacked and not self.transport.is_closing():
            self.transport.sendto(wire, addr)
            asyncio.get_running_loop().call_later(0.6, self.resend, addr, seq, wire)

    def datagram_received(self, data, addr):
        if data[:1] == iot_media.MTP_MAGIC:
            self.camera.on_mtp(data, addr)
            return
        f = iot.decode(data, self.key)
        self.seen.append((f.type, bool(f.opt & iot.OPT_ACK), f.magic))
        if f.opt & iot.OPT_ACK:
            if f.type == iot.FT_INNER:
                self.unacked.discard(f.seq)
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
        elif f.type == iot.FT_CALLING:
            if not self.error:
                self.send(addr, f.magic, f.type, f.peer_id, f.seq, iot.OPT_SESSION | iot.OPT_ACK, bytes(8))
            link, caller, called = struct.unpack_from("<IQQ", f.body, 4)
            if self.error:
                self.send(addr, f.magic, iot.FT_CALL_ERROR, f.peer_id, 77, iot.OPT_SESSION | iot.OPT_NEED_ACK,
                          bytes(16) + struct.pack("<QIHH", called, 0, self.error, 0))
                return
            self.camera.ring(self, link, f.body[0x60:0x68])
            self.camera.called = struct.unpack_from("<I", f.body, 0x70)[0], f.body[0x78:0x98], f.body[0x98]
            relays = struct.pack("<QH", 0, 0) + struct.pack(">H", self.port) + bytes((127, 0, 0, 1))
            magic, peer, mode = (0x7F, 99, iot.OPT_STATIC) if self.foreign else (f.magic, f.peer_id, iot.OPT_SESSION)
            self.send(addr, magic, iot.FT_CALL_ROUTES, peer, 78, mode | iot.OPT_NEED_ACK,
                      struct.pack("<HHIQQ", 2, 0, link, caller, called) + bytes(0x48) + b"\x01\0" + relays)
        elif f.type == iot.FT_INNER and (request := iot_playback.parse_passthrough(f.body)):
            self.send(addr, f.magic, f.type, f.peer_id, f.seq, iot.OPT_SESSION | iot.OPT_ACK, bytes(8))
            for i, message in enumerate(self.camera.answer(request.message)):
                body = iot_playback.PASSTHROUGH.pack(0, request.src, request.dst, 500 + i, len(message)) + message
                opt = iot.OPT_SESSION | iot.OPT_NEED_ACK
                if iot.HEADER_LEN + len(body) > iot.MTU:
                    opt, body = opt | iot.OPT_COMPRESSED | len(body) << 1, qlz_literals(body)
                self.send(addr, f.magic, iot.FT_INNER, f.peer_id, 600 + i, opt, body)
        elif f.type == iot.FT_RECEIPT:
            self.receipts.append(iot_playback.parse_passthrough(f.body).msg_id)
        elif f.type == iot.FT_INNER:
            self.camera.hung_up = iot.parse_inner(f.body)
            self.camera.stop()


def qlz_literals(data):
    out = b"".join(struct.pack("<I", 1 << 31) + data[i:i + 31] for i in range(0, len(data), 31))
    return struct.pack("<BII", 0x4B, 9 + len(out), len(data)) + out


def stream_message(cmd, payload):
    message = iot_playback.build_msg(cmd, 0, payload)
    return iot_media.V1_MAGIC + struct.pack("<BBH", 0, 3, len(message)) + bytes(20) + message


def record_list(version, page, pages, pkg, records):
    head = iot_playback.LIST_HEAD.pack(version, pkg, page, pages, len(records), records[0][0] if records else 0, 1)
    return head + b"alarm".ljust(17, b"\0") + b"".join(
        iot_playback.LIST_ITEMS[version].pack(start - records[0][0], duration, 0) for start, duration in records)


class FakeCamera:
    def __init__(self, stream, *, wait_for_kick=False, reject=False, drop_every=0, days=(), records=(), list_error=0,
                 play_error=0, package=30):
        self.days, self.records, self.list_error, self.play_error = days, records, list_error, play_error
        self.package = package
        self.played = self.called = None
        self.requests = []
        self.source, self.wait_for_kick, self.reject, self.drop_every = stream, wait_for_kick, reject, drop_every
        self.hung_up = self.task = self.addr = None
        self.sent = self.metered = 0

    def ring(self, server, link, mtp_key):
        self.stop()
        self.task, self.stream, self.held = None, self.source, b""
        self.server, self.link, self.key = server, link, RC5(mtp_key)
        self.started = self.kicked = False
        options = {"mtu": 1400, "snd_wnd": 256, "rcv_wnd": 256, "rcv_queue_limit": 256}
        self.data = kcp.KCP(link, self.out, **options)
        self.control = kcp.KCP(link | 0x80000000, self.out, **options)

    def answer(self, message):
        cmd, msg_id = message[1], struct.unpack_from("<I", message, 4)[0]
        if self.list_error:
            return [iot_playback.build_msg(iot_playback.CMD_ERROR, msg_id, struct.pack("<Q", self.list_error))]
        version, start, end, count, page = struct.unpack_from("<BQQII", message, 8)
        self.requests.append((cmd, start, end, page))
        entries = [(d, 0) for d in self.days] if cmd == iot_playback.CMD_DATE_LIST else self.records
        entries = [e for e in entries if start <= e[0] < end]
        pages, entries = -(-len(entries) // count), entries[page * count:(page + 1) * count]
        parts = [entries[:self.package], entries[self.package:]] if len(entries) > self.package else [entries]
        return [iot_playback.build_msg(cmd, msg_id, record_list(
            version, page, pages, iot_playback.LAST_PACKAGE if i == len(parts) - 1 else i, part))
            for i, part in enumerate(parts)]

    def play(self, conn_type, param):
        if conn_type != iot.CALL_PLAYBACK:
            assert param[0] == 2
            return
        assert self.called == (conn_type, param, param[0] | 0x40)
        _, play_ms, file_ms, _, speed = struct.unpack_from("<BQQHI", param)
        assert speed == 1000
        self.played = file_ms, play_ms
        over = stream_message(iot_playback.CMD_END_OF_FILE, struct.pack("<QII", file_ms, self.play_error, 0))
        begin = stream_message(iot_playback.CMD_STREAM_BEGIN, struct.pack("<QQ17s", file_ms, file_ms + 6000, b"alarm"))
        self.stream = over if self.play_error else begin + self.stream + over + begin + self.stream

    def stop(self):
        if self.task:
            self.task.cancel()

    def frame(self, payload, kind):
        self.server.transport.sendto(iot_media.build_mtp(payload, kind, TERM_ID), self.addr)

    def out(self, data):
        self.sent += 1
        if not self.drop_every or self.sent % self.drop_every:
            self.frame(data, iot_media.MTP_RELAY | iot_media.MTP_DIRECT)

    def on_mtp(self, data, addr):
        kind, payload = iot_media.parse_mtp(data)
        assert struct.unpack_from("<Q", data, 6)[0] == IOT_DEVICE
        self.addr = addr
        if kind & iot_media.MTP_CONTROL:
            if payload[1] == iot_media.METER_REQUEST:
                self.frame(iot_media.meter_ack(payload), iot_media.MTP_CONTROL | iot_media.MTP_RELAY)
                self.frame(iot_media.build_meter(self.link, IOT_DEVICE, TERM_ID, 1, 5, 0, 1, False),
                           iot_media.MTP_CONTROL | iot_media.MTP_RELAY)
            else:
                self.metered += 1
            self.task = self.task or asyncio.create_task(self.run())
            return
        self.data.input(payload)
        self.control.input(payload)

    def reply(self, channel, body, command, reason=0):
        record = bytearray(b"\x03\x00\x4c\x00" + body)
        struct.pack_into("<II", record, 8, command, reason)
        channel.send(bytes(record))

    async def run(self):
        control, data = iot_media.RecordReader(self.key), iot_media.RecordReader(self.key)
        wire, accepted = [], False
        while True:
            now = int(time.monotonic() * 1000) & 0xFFFFFFFF
            self.data.update(now)
            self.control.update(now)
            while (message := self.control.recv()) is not None:
                for _, body in control.feed(message):
                    assert struct.unpack_from("<I", body, 4)[0] == iot_media.CMD_INIT
                    if self.reject:
                        self.reply(self.control, body, iot_media.CMD_REJECT, 7)
                    elif not accepted:
                        accepted = True
                        self.play(struct.unpack_from("<I", body, 12)[0], body[20:52])
                        self.reply(self.data, body, iot_media.CMD_START)
                        self.reply(self.control, body, iot_media.CMD_ACCEPT)
            while (message := self.data.recv()) is not None:
                for kind, body in data.feed(message):
                    self.started |= kind == iot_media.TLV_CONTROL
                    self.kicked |= kind == iot_media.TLV_AV and body == bytes(28)
            if self.started and self.wait_for_kick and not self.kicked and self.stream[:1]:
                head, self.stream = self.stream[:28], self.stream[28:]
                self.data.send(struct.pack("<BBH", iot_media.TLV_AV, 0, 32) + self.key.encrypt_ecb(head))
                self.held, self.stream = self.stream, b""
            if self.kicked and self.held:
                self.stream, self.held = self.held, b""
            if self.started and self.stream:
                wire, self.stream = [self.stream[i:i + 1300] for i in range(0, len(self.stream), 1300)], b""
            while wire and len(self.data.snd_queue) < 64:
                part = wire.pop(0)
                self.data.send(struct.pack("<BBH", iot_media.TLV_AV, 0, 4 + len(part)) + self.key.encrypt_ecb(part))
            await asyncio.sleep(0.005)
