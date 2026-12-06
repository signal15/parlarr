"""Types shared by the transcription backends (docs/design/02-contracts.md section 3)."""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit

from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel, Transcript, TranscriptSegment

ProgressFn = Callable[[float, str], None]
CheckpointFn = Callable[[], Awaitable[None]]
# Hallucination-filtering hook (spec lesson 5): the pipeline passes ``segment.filter_segments``
# bound to its config. Transcription itself never decides what is a hallucination.
SegmentFilter = Callable[[Sequence[TranscriptSegment]], list[TranscriptSegment]]


class TranscriptionError(Exception):
    """``code`` is ``transcription_failed``, ``extra_missing`` or ``unsupported_response``;
    ``retryable`` is true for timeouts, 5xx answers and connection errors."""

    code: str = "transcription_failed"
    retryable: bool = False

    def __init__(
        self, message: str, *, code: str = "transcription_failed", retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class AudioInput:
    path: Path | None  # extracted chunk (upload mode); None in shared-path mode
    # Original video (local path). The caller (the job pipeline) passes a path it has already
    # checked with core.paths.resolve_within against the library roots; shared-path mode sends
    # it, mapped, to the server.
    source_path: Path
    start_ms: int  # chunk start in the video; added to every returned time
    end_ms: int


class TranscriptionResult(CamelModel):
    transcript: Transcript  # absolute times (ms)
    audio_ms: int
    model: str


class Transcriber(Protocol):
    name: Literal["remote_whisper", "local_whisper"]
    max_chunk_bytes: int | None  # None = no size limit (local, shared-path)

    async def leaves_local_network(self) -> bool: ...
    async def check(self) -> CheckResult: ...
    async def transcribe(
        self,
        audio: AudioInput,
        *,
        language: str | None,
        progress: ProgressFn,
        checkpoint: CheckpointFn,
    ) -> TranscriptionResult: ...
    async def aclose(self) -> None: ...


def apply_filter(transcript: Transcript, segment_filter: SegmentFilter | None) -> Transcript:
    if segment_filter is None:
        return transcript
    return transcript.model_copy(update={"segments": segment_filter(transcript.segments)})


async def leaves_local_network(url: str) -> bool:
    """True if any resolved address of url's host is public (not loopback/private/link-local/ULA).

    ``.local`` (mDNS) names count as local. A host that cannot be resolved counts as leaving
    the network, so the privacy notice errs on the side of showing.
    """
    host = urlsplit(url if "//" in url else f"//{url}").hostname
    if not host or host == "localhost" or host.endswith((".local", ".localhost")):
        return False
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError, UnicodeError:  # unresolvable, or not a valid IDNA name (a..b)
            return True
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    for ip in addresses:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_global:
            return True
    return False
