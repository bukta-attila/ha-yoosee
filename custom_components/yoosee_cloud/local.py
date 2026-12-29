from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from urllib.parse import quote

from .const import DISCOVERY_PORT, DISCOVERY_TIMEOUT_S, RTSP_PORT, RTSP_VIDEO_WAIT_S
from .gwell.audio import stderr_tail
from .gwell.fmp4 import codec_from_init

_LOGGER = logging.getLogger(__name__)

LOGGED_ERRORS = 20
ERROR = re.compile(r"error|fail|could not|invalid|missing|timed out|refused|unauthorized|denied|not found|consider", re.I)
VIDEO_PACKET = re.compile(r"0, +-?\d+, +-?\d+, ")
PROBE = b"\x01\x00\x00\x00"
REPLY = b"\x02\x00\x00\x00"
RTSP_AUTH = re.compile(r'(Authorization: Basic |response=)("[^"]*"|\S+)')


class _Listener(asyncio.DatagramProtocol):
    def __init__(self, found: dict[int, str], want: int | None, done: asyncio.Event) -> None:
        self.found = found
        self.want = want
        self.done = done

    def datagram_received(self, data: bytes, addr) -> None:
        if len(data) >= 20 and data[:4] == REPLY:
            dev = int.from_bytes(data[16:20], "little")
            self.found[dev] = addr[0]
            if dev == self.want:
                self.done.set()


async def discover(want: int | None = None, timeout: float = DISCOVERY_TIMEOUT_S,
                   target: tuple[str, int] = ("255.255.255.255", DISCOVERY_PORT)) -> dict[int, str]:
    found: dict[int, str] = {}
    done = asyncio.Event()
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _Listener(found, want, done), local_addr=("0.0.0.0", 0), allow_broadcast=True)
    try:
        transport.sendto(PROBE, target)
        try:
            await asyncio.wait_for(done.wait(), timeout)
        except TimeoutError:
            pass
    finally:
        transport.close()
    return found


def rtsp_url(host: str, password: str) -> str:
    return f"rtsp://admin:{quote(password, safe='')}@{host}:{RTSP_PORT}/onvif1"


async def _watch(proc: asyncio.subprocess.Process, url: str, transport: str) -> None:
    shown = 0
    started = time.monotonic()
    timer = None
    while line := await proc.stderr.readline():
        text = line.decode(errors="replace").replace(url, "<rtsp url>").strip()
        if text == "Stream mapping:":
            timer = asyncio.get_running_loop().call_later(RTSP_VIDEO_WAIT_S, proc.kill)
        elif timer and VIDEO_PACKET.match(text):
            timer.cancel()
            _LOGGER.debug("rtsp %s: first video packet after %.1f s", transport, time.monotonic() - started)
        elif shown < LOGGED_ERRORS and (text.startswith("Stream #") or ERROR.search(text)):
            shown += 1
            _LOGGER.debug("ffmpeg: %s", text)
    if timer:
        timer.cancel()


async def rtsp_ts(ffmpeg: str, url: str, transport: str) -> AsyncIterator[bytes]:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-rtsp_transport", transport, "-timeout", "3000000",
        "-analyzeduration", "500000", "-probesize", "32768", "-i", url,
        "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac",
        "-f", "mpegts", "pipe:1",
        "-map", "0:v:0", "-c", "copy", "-copyinkf", "-frames:v", "1", "-f", "framecrc", "pipe:2", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    size = 0
    errors = asyncio.create_task(_watch(proc, url, transport))
    try:
        while chunk := await proc.stdout.read(65536):
            size += len(chunk)
            yield chunk
    finally:
        if proc.returncode is None:
            proc.kill()
        await errors
        _LOGGER.debug("local RTSP over %s ended with code %s after %d bytes", transport, await proc.wait(), size)


def _has_moov(data: bytes) -> bool:
    i = 0
    while i + 8 <= len(data):
        end = i + int.from_bytes(data[i:i + 4], "big")
        if data[i + 4:i + 8] == b"moov":
            return end <= len(data)
        i = end
    return False


class _Output:
    def __init__(self) -> None:
        self.size = 0
        self.start: float | None = None
        self.end = 0.0
        self._scale = 0
        self._buf = b""
        self._skip = 0

    def feed(self, data: bytes) -> bytes:
        self.size += len(data)
        cut = min(self._skip, len(data))
        self._skip -= cut
        self._buf += data[cut:]
        while len(self._buf) >= 8:
            size, kind = int.from_bytes(self._buf[:4], "big"), self._buf[4:8]
            if size < 8:
                self._buf, self._skip = b"", 1 << 62
            elif kind in (b"moov", b"moof") and len(self._buf) < size:
                break
            else:
                if kind in (b"moov", b"moof"):
                    self._read(self._buf[:size])
                self._skip = max(0, size - len(self._buf))
                self._buf = self._buf[size:]
        return data

    def _read(self, box: bytes) -> None:
        if (i := box.find(b"mdhd")) > 0:
            self._scale = int.from_bytes(box[i + (24 if box[i + 4] else 16):][:4], "big")
        i = box.find(b"tfhd")
        while i > 0:
            if box[i + 8:i + 12] == b"\0\0\0\1" and self._scale and (j := box.find(b"tfdt", i)) > 0:
                self.end = int.from_bytes(box[j + 8:j + (16 if box[j + 4] else 12)], "big") / self._scale
                self.start = self.end if self.start is None else self.start
            i = box.find(b"tfhd", i + 4)

    @property
    def seconds(self) -> float:
        return self.end - self.start if self.start is not None else 0.0


async def to_h264(ffmpeg: str, chunks: AsyncIterator[bytes], fmt: str, name: str) -> AsyncIterator[bytes]:
    proc = feed = None
    sent = 0
    out = _Output()
    try:
        async for first in chunks:
            break
        else:
            return
        codec = codec_from_init(first) or ("hevc" if b"hvc1" in first else fmt)
        if codec.startswith("avc1"):
            yield first
            async for chunk in chunks:
                yield chunk
            return
        _LOGGER.debug("camera %s: converting %s video to h264", name, codec)
        started = time.monotonic()
        ts = fmt == "mpegts"
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-probesize", "500000" if ts else "32", "-analyzeduration", "500000" if ts else "0", "-copyts",
            "-f", fmt, "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "ultrafast",
            "-tune", "zerolatency", "-c:a", "copy", *(("-bsf:a", "aac_adtstoasc") if ts else ()), "-f", "mp4", "-avoid_negative_ts", "disabled", "-frag_duration", "500000",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof+frag_discont", "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        errors = asyncio.ensure_future(stderr_tail(proc.stderr))

        async def pump() -> None:
            nonlocal sent
            try:
                with suppress(BrokenPipeError, ConnectionResetError):
                    proc.stdin.write(first)
                    sent = len(first)
                    async for chunk in chunks:
                        await proc.stdin.drain()
                        proc.stdin.write(chunk)
                        sent += len(chunk)
            finally:
                proc.stdin.close()

        feed = asyncio.ensure_future(pump())
        init = b""
        while not _has_moov(init) and (chunk := await proc.stdout.read(65536)):
            init += chunk
        if _has_moov(init):
            yield out.feed(init)
            while chunk := await proc.stdout.read(65536):
                yield out.feed(chunk)
        if feed.done():
            feed.result()
    finally:
        if proc and proc.returncode is None:
            proc.kill()
        if feed:
            feed.cancel()
            await asyncio.wait([feed])
        if proc:
            await proc.wait()
            took = time.monotonic() - started
            _LOGGER.debug("camera %s: h264 conversion of %s ended with code %s after %.1f s, %d bytes in, %d bytes out, "
                          "%.1f s of video, %.2fx real time, ffmpeg: %s", name, codec, proc.returncode, took, sent, out.size,
                          out.seconds, out.seconds / took if took else 0, await errors or "no errors")
        await chunks.aclose()


def _rtsp_exchange(lines: list[str]) -> list[str]:
    out, sending = [], False
    for line in lines:
        if line.endswith("] Sending:"):
            sending = True
        elif sending and line == "--":
            sending = False
        elif sending and line:
            out.append("> " + RTSP_AUTH.sub(r"\1<hidden>", line))
        elif "] line='" in line and line.endswith("'") and not line.endswith("line=''"):
            out.append("< " + line.split("] line='", 1)[1][:-1])
    return out


async def jpeg(ffmpeg: str, source: list[str], data: bytes | None = None, loglevel: str = "error") -> bytes | None:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", loglevel, *source, "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg",
        "pipe:1", stdin=asyncio.subprocess.PIPE if data else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, errors = await asyncio.wait_for(proc.communicate(data), 10)
    except TimeoutError:
        _LOGGER.debug("snapshot timed out")
        return None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if not out:
        lines = errors.decode(errors="replace").replace(source[-1], "<source>").replace("\r", "").splitlines()
        if exchange := _rtsp_exchange(lines):
            _LOGGER.debug("rtsp exchange: %s", " | ".join(exchange))
        _LOGGER.debug("snapshot failed: %s", "\n".join(line for line in lines if loglevel == "error" or ERROR.search(line) and "] line='" not in line)[-500:])
    return out or None


async def rtsp_jpeg(ffmpeg: str, url: str, transport: str) -> bytes | None:
    return await jpeg(ffmpeg, ["-rtsp_transport", transport, "-timeout", "3000000", "-analyzeduration", "500000", "-probesize", "32768",
                                "-allowed_media_types", "video", "-i", url], loglevel="trace")
