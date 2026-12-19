from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from urllib.parse import quote

from .const import DISCOVERY_PORT, DISCOVERY_TIMEOUT_S, RTSP_PORT

_LOGGER = logging.getLogger(__name__)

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


async def rtsp_ts(ffmpeg: str, url: str) -> AsyncIterator[bytes]:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-nostdin", "-loglevel", "error", "-rtsp_transport", "udp", "-timeout", "3000000",
        "-analyzeduration", "500000", "-probesize", "32768", "-i", url, "-c:v", "copy", "-c:a", "aac",
        "-f", "mpegts", "pipe:1", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    size = 0
    try:
        while chunk := await proc.stdout.read(65536):
            size += len(chunk)
            yield chunk
    finally:
        if proc.returncode is None:
            proc.kill()
        _LOGGER.debug("local RTSP ended with code %s after %d bytes", await proc.wait(), size)


async def jpeg(ffmpeg: str, source: list[str], data: bytes | None = None) -> bytes | None:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", *source, "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg",
        "pipe:1", stdin=asyncio.subprocess.PIPE if data else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), 10)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    return out or None


async def rtsp_jpeg(ffmpeg: str, url: str) -> bytes | None:
    return await jpeg(ffmpeg, ["-rtsp_transport", "udp", "-timeout", "3000000", "-analyzeduration", "500000", "-probesize", "32768",
                                "-allowed_media_types", "video", "-i", url])
