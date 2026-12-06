"""Async wrappers around ffmpeg and ffprobe: argument lists, never a shell, always a timeout."""

import asyncio
import contextlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
_STDERR_TAIL = 2000


class FfmpegError(RuntimeError):
    """A tool failed to start, exited non-zero (``returncode``) or timed out (``returncode``
    is ``None``). ``stderr`` holds the end of its error output."""

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True, slots=True)
class RunResult:
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True, slots=True)
class FfmpegCapabilities:
    version: str
    has_libass: bool  # the ``subtitles`` and ``ass`` filters exist only when built with libass
    subtitle_encoders: frozenset[str]
    subtitle_decoders: frozenset[str]
    filters: frozenset[str]


async def run(
    args: Sequence[str], *, timeout: float, cwd: str | os.PathLike[str] | None = None
) -> RunResult:
    """Run ``args`` (program first) without a shell and with stdin closed.

    Raises ``FfmpegError`` on a non-zero exit, a missing program or when ``timeout`` seconds
    pass; the process is killed on timeout and on cancellation.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
    except OSError as exc:
        raise FfmpegError(f"cannot start {args[0]}: {exc.strerror}") from exc
    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate()
    except TimeoutError:
        raise FfmpegError(f"{args[0]} timed out after {timeout:g} s") from None
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode != 0:
        tail = stderr.decode(errors="replace")[-_STDERR_TAIL:]
        raise FfmpegError(
            f"{args[0]} exited with status {process.returncode}",
            returncode=process.returncode,
            stderr=tail,
        )
    return RunResult(stdout, stderr)


async def probe(path: str | os.PathLike[str], *, timeout: float = 60.0) -> dict[str, Any]:
    """ffprobe's JSON description (format, streams, chapters) of a local file."""
    # The file: prefix stops a path such as "http:x" or "concat:a|b" being read as a protocol.
    result = await run(
        [
            FFPROBE,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            "-i",
            "file:" + os.fspath(path),
        ],
        timeout=timeout,
    )
    data: dict[str, Any] = json.loads(result.stdout)
    return data


def _listing(text: str) -> list[list[str]]:
    """``[flags, name, ...]`` rows of an ``ffmpeg -encoders/-decoders/-filters`` listing.

    Skips the header, the ``X.. = meaning`` legend and the ``------`` separator, which older
    ffmpeg releases do not print.
    """
    rows = (line.split() for line in text.splitlines())
    return [row for row in rows if len(row) >= 2 and row[1] != "="]


def _subtitle_codecs(text: str) -> frozenset[str]:
    return frozenset(row[1] for row in _listing(text) if row[0].startswith("S"))


async def capabilities(*, timeout: float = 30.0) -> FfmpegCapabilities:
    """What the installed ffmpeg can do: version, libass, subtitle codecs and filters."""

    async def listing(option: str) -> str:
        result = await run([FFMPEG, "-hide_banner", option], timeout=timeout)
        return result.stdout.decode(errors="replace")

    # One after another: a failing listing then leaves no sibling ffmpeg process running.
    version = await listing("-version")
    encoders = await listing("-encoders")
    decoders = await listing("-decoders")
    filters_text = await listing("-filters")
    words = version.split()
    filters = frozenset(row[1] for row in _listing(filters_text))
    return FfmpegCapabilities(
        version=words[words.index("version") + 1] if "version" in words else "unknown",
        has_libass={"ass", "subtitles"} <= filters,
        subtitle_encoders=_subtitle_codecs(encoders),
        subtitle_decoders=_subtitle_codecs(decoders),
        filters=filters,
    )
