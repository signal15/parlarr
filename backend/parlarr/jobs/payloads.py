"""Job enums, payload models and the jobs package's time source (02-contracts.md sections 8.1
and 8.2, 01-architecture.md section 4.1).

Every job type and payload exists here so that later PRs can enqueue jobs before their handlers
exist: a job without a registered handler waits in the queue.
"""

import time
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from typing import Literal

from pydantic import Field

from parlarr.core.models import CamelModel
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import TrackRef


def now() -> datetime:
    """Aware UTC now. Every time-dependent jobs module reads the clock through this function so
    tests can freeze it (the ``clock`` fixture, 04-testing.md section 5.4)."""
    return datetime.now(UTC)


def monotonic() -> float:
    return time.monotonic()


class JobType(StrEnum):
    GENERATE = "generate"
    PROBE = "probe"
    LIBRARY_SYNC = "library_sync"
    AUTO_GENERATE = "auto_generate"
    RECOMMENDATIONS_REFRESH = "recommendations_refresh"
    BACKUP = "backup"
    UPDATE_CHECK = "update_check"
    CLEANUP = "cleanup"
    USAGE_PING = "usage_ping"
    MODEL_CHECK = "model_check"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})
ACTIVE = frozenset({JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.PAUSED})


class Lane(StrEnum):
    MEDIA = "media"
    PROBE = "probe"
    SYSTEM = "system"


class Resource(StrEnum):
    FFMPEG = "ffmpeg"
    TRANSCRIPTION = "transcription"
    TRANSLATION = "translation"


class Priority(IntEnum):
    LOW = -10
    NORMAL = 0
    HIGH = 10


class RequestedBy(StrEnum):
    UI = "ui"
    API = "api"
    WEBHOOK = "webhook"
    RULE = "rule"
    SCHEDULE = "schedule"
    CLI = "cli"
    SYSTEM = "system"


class PauseReason(StrEnum):
    USER = "user"
    BUDGET_JOB = "budget_job"
    BUDGET_DAILY = "budget_daily"
    BUDGET_MONTHLY = "budget_monthly"
    PRICE_UNKNOWN = "price_unknown"
    MODEL_UNAVAILABLE = "model_unavailable"  # a model the provider no longer offers


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


class GeneratePayload(CamelModel):
    video_path: str
    language: str | None = None
    layout: LayoutMode | None = None  # None = title override, else output_style.layout
    source: SourceKind | None = None  # force a kind
    track: TrackRef | None = None  # force a track
    regenerate: bool = False  # explicit user regenerate (may replace own files)
    from_cue_set_id: int | None = None  # re-render only
    title_kind: Literal["movie", "episode"] | None = None
    title_id: int | None = None  # movies.id / episodes.id
    rule_id: int | None = None


class ProbePayload(CamelModel):
    video_path: str
    languages: list[str] = Field(
        default_factory=list
    )  # gate verdicts to compute (default: learning languages)


class LibrarySyncPayload(CamelModel):
    connection_id: int | None = None  # None = all enabled sonarr/radarr connections
    full: bool = False
    series_arr_id: int | None = None  # single-item sync (webhooks)
    movie_arr_id: int | None = None


class AutoGeneratePayload(CamelModel):
    trigger: Literal["import", "schedule", "manual"]
    rule_id: int | None = None  # None = all enabled rules for the trigger
    media_file_id: int | None = None  # import trigger


class TaskPayload(CamelModel):
    manual: bool = False


# Lane and payload model per type (01-architecture.md section 4.1).
JOB_TYPES: dict[JobType, tuple[Lane, type[CamelModel]]] = {
    JobType.GENERATE: (Lane.MEDIA, GeneratePayload),
    JobType.PROBE: (Lane.PROBE, ProbePayload),
    JobType.LIBRARY_SYNC: (Lane.SYSTEM, LibrarySyncPayload),
    JobType.AUTO_GENERATE: (Lane.SYSTEM, AutoGeneratePayload),
    JobType.RECOMMENDATIONS_REFRESH: (Lane.SYSTEM, TaskPayload),
    JobType.BACKUP: (Lane.SYSTEM, TaskPayload),
    JobType.UPDATE_CHECK: (Lane.SYSTEM, TaskPayload),
    JobType.CLEANUP: (Lane.SYSTEM, TaskPayload),
    JobType.USAGE_PING: (Lane.SYSTEM, TaskPayload),
    JobType.MODEL_CHECK: (Lane.SYSTEM, TaskPayload),
}


def dedupe_key(job_type: JobType, payload: CamelModel) -> str | None:
    """The default dedupe key of 01-architecture.md section 4.9 (None = no dedupe).

    Task-payload jobs use ``task:<job type>``: each scheduled task of section 2.3 that takes a
    ``TaskPayload`` is named after its job type.
    """
    match payload:
        case GeneratePayload():
            return f"generate:{payload.video_path}:{payload.language or 'auto'}"
        case ProbePayload():
            return f"probe:{payload.video_path}"
        case LibrarySyncPayload():
            connection = "all" if payload.connection_id is None else payload.connection_id
            return f"library_sync:{connection}"
        case TaskPayload():
            return f"task:{job_type}"
    return None
