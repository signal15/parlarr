"""Per-resource concurrency limits shared by every job (brief D6, 01-architecture.md
section 2.3).

One ``anyio.CapacityLimiter`` per ``Resource``, sized from the ``jobs`` settings section and
resized in place when it changes. Hold a limiter only around the one operation that needs it.
"""

import anyio

from parlarr.jobs.payloads import Resource
from parlarr.settings.sections.jobs import JobsSettings
from parlarr.settings.service import get_service

_limiters: dict[Resource, anyio.CapacityLimiter] = {}


def sizes(settings: JobsSettings) -> dict[Resource, int]:
    return {
        Resource.FFMPEG: settings.ffmpeg_limit,
        Resource.TRANSCRIPTION: settings.transcription_limit,
        Resource.TRANSLATION: settings.translation_limit,
    }


def configure(settings: JobsSettings) -> None:
    """Fresh limiters (call from the event loop that will use them)."""
    _limiters.clear()
    _limiters.update({r: anyio.CapacityLimiter(n) for r, n in sizes(settings).items()})


def resize(settings: JobsSettings) -> None:
    """Apply new sizes; holders keep their tokens, waiters start as soon as tokens free up."""
    for resource, total in sizes(settings).items():
        limiter(resource).total_tokens = total


def limiter(resource: Resource) -> anyio.CapacityLimiter:
    if not _limiters:
        configure(get_service().get_cached(JobsSettings))
    return _limiters[resource]
