from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .gwell.audio import stderr_tail


class ExportError(Exception):
    pass


@dataclass
class Export:
    id: str
    start: datetime
    seconds: int
    dir: Path
    parts: list[tuple[bytes, int, int]] = field(default_factory=list)
    done: float = 0.0
    state: str = "running"
    size: int = 0
    task: asyncio.Task | None = None

    @property
    def file(self) -> Path:
        return self.dir / f"{self.id}.mp4"

    def as_dict(self) -> dict:
        return {"id": self.id, "start": self.start.isoformat(), "seconds": self.seconds,
                "done": round(self.done, 1), "state": self.state, "size": self.size}


def pieces(recs, start: datetime, end: datetime) -> list[tuple[bytes, int, int]]:
    out = []
    for r in sorted(recs, key=lambda r: r.start):
        a, b = max(start, r.start), min(end, r.end)
        if b - a >= timedelta(seconds=1):
            out.append((r.descriptor, int((a - r.start).total_seconds()), int((b - a).total_seconds())))
    return out


def reset_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


async def write_part(ffmpeg: str, chunks: AsyncIterator[bytes], path: Path, seconds: int,
                     progress: Callable[[float], None]) -> None:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "mov", "-i", "pipe:0", "-t", str(seconds),
        "-c", "copy", "-progress", "pipe:1", "-nostats", "-y", str(path),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    errors = asyncio.ensure_future(proc.stderr.read())

    async def watch() -> None:
        async for line in proc.stdout:
            if line.startswith(b"out_time_us="):
                with suppress(ValueError):
                    progress(max(0, int(line[12:])) / 1e6)

    w = asyncio.ensure_future(watch())
    try:
        async for chunk in chunks:
            if proc.returncode is not None:
                break
            try:
                proc.stdin.write(chunk)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                break
        with suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.close()
        await asyncio.wait_for(proc.wait(), 30)
        await w
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        w.cancel()
    if proc.returncode != 0 or not path.exists():
        detail = " | ".join((await errors).decode(errors="replace").split("\n")[-4:]).strip(" |") or "no output"
        raise ExportError(f"ffmpeg failed on {path.name} with code {proc.returncode}: {detail}")
    errors.cancel()


async def join(ffmpeg: str, parts: list[Path], out: Path) -> None:
    lst = out.with_suffix(".txt")
    await asyncio.to_thread(lst.write_text, "".join("file '%s'\n" % p.name for p in parts))
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
        "-c", "copy", "-movflags", "+faststart", "-y", str(out),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    errors = await stderr_tail(proc.stderr)
    if await proc.wait() != 0:
        raise ExportError(f"ffmpeg could not join the parts, code {proc.returncode}: {errors or 'no output'}")
