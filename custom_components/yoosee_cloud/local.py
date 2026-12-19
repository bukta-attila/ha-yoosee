from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from urllib.parse import quote

from .const import DISCOVERY_PORT, DISCOVERY_TIMEOUT_S, RTSP_PORT

_LOGGER = logging.getLogger(__name__)

LOGGED_ERRORS = 20
ERROR = re.compile(r"error|fail|could not|invalid|missing|timed out|refused|unauthorized|denied|not found|consider", re.I)
PROBE = b"\x01\x00\x00\x00"
REPLY = b"\x02\x00\x00\x00"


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


async def _log_errors(stream: asyncio.StreamReader, url: str) -> None:
    shown = 0
    while line := await stream.readline():
        text = line.decode(errors="replace").replace(url, "<rtsp url>").strip()
        if shown < LOGGED_ERRORS and (text.startswith("Stream #") or ERROR.search(text)):
            shown += 1
            _LOGGER.debug("ffmpeg: %s", text)


async def rtsp_ts(ffmpeg: str, url: str) -> AsyncIterator[bytes]:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-rtsp_transport", "udp", "-timeout", "3000000",
        "-analyzeduration", "500000", "-probesize", "32768", "-i", url,
        "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac",
        "-f", "mpegts", "pipe:1", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    size = 0
    errors = asyncio.create_task(_log_errors(proc.stderr, url))
    try:
        while chunk := await proc.stdout.read(65536):
            size += len(chunk)
            yield chunk
    finally:
        if proc.returncode is None:
            proc.kill()
        await errors
        _LOGGER.debug("local RTSP ended with code %s after %d bytes", await proc.wait(), size)


async def jpeg(ffmpeg: str, source: list[str], data: bytes | None = None) -> bytes | None:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", *source, "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg",
        "pipe:1", stdin=asyncio.subprocess.PIPE if data else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, errors = await asyncio.wait_for(proc.communicate(data), 10)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        _LOGGER.debug("snapshot timed out")
        return None
    if not out:
        _LOGGER.debug("snapshot failed: %s", errors.decode(errors="replace").replace(source[-1], "<source>").strip()[-500:])
    return out or None


async def rtsp_jpeg(ffmpeg: str, url: str) -> bytes | None:
    return await jpeg(ffmpeg, ["-rtsp_transport", "udp", "-timeout", "3000000", "-analyzeduration", "500000", "-probesize", "32768",
                                "-allowed_media_types", "video", "-i", url])
