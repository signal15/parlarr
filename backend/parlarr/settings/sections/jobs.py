"""Settings section ``jobs``: worker lanes, resource limits, retries and history retention
(01-architecture.md sections 2.3 and 6.2)."""

from typing import Annotated

from pydantic import ConfigDict, Field, JsonValue

from parlarr.core.models import CamelModel

NAME = "jobs"
TITLE = "Queue"
TAB = "general"
ORDER = 20

_QUEUE: dict[str, JsonValue] = {"x-group": "Queue"}
_ADVANCED: dict[str, JsonValue] = {**_QUEUE, "x-advanced": True}
RetryDelay = Annotated[int, Field(ge=0, le=7 * 86400)]  # up to a week


class JobsSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    max_concurrent_jobs: int = Field(
        2,
        ge=1,
        le=8,
        description="Subtitle generation jobs that run at once.",
        json_schema_extra=_QUEUE,
    )
    probe_workers: int = Field(
        2, ge=1, le=8, description="Media probe jobs that run at once.", json_schema_extra=_ADVANCED
    )
    ffmpeg_limit: int = Field(
        2,
        ge=1,
        le=8,
        description="ffmpeg and ffprobe processes that run at once, across all jobs.",
        json_schema_extra=_ADVANCED,
    )
    transcription_limit: int = Field(
        1,
        ge=1,
        le=8,
        description="Transcription requests that run at once, across all jobs.",
        json_schema_extra=_ADVANCED,
    )
    translation_limit: int = Field(
        4,
        ge=1,
        le=32,
        description="Translation (LLM) requests that run at once, across all jobs.",
        json_schema_extra=_ADVANCED,
    )
    max_attempts: int = Field(
        3,
        ge=1,
        le=10,
        description="Attempts before a job that keeps failing with a temporary error is marked "
        "failed.",
        json_schema_extra=_ADVANCED,
    )
    retry_delays_s: list[RetryDelay] = Field(
        default_factory=lambda: [60, 300, 1800],
        min_length=1,
        max_length=10,
        description="Wait before each retry of a temporary failure; the last value repeats.",
        json_schema_extra={**_ADVANCED, "x-unit": "s"},
    )
    cancel_grace_s: int = Field(
        30,
        ge=5,
        le=300,
        description="How long a running job may take to stop after Cancel before it is stopped "
        "forcibly.",
        json_schema_extra={**_ADVANCED, "x-unit": "s"},
    )
    history_retention_days: int = Field(
        90,
        ge=7,
        le=3650,
        description="Finished jobs older than this are removed from the history by the cleanup "
        "task.",
        json_schema_extra=_QUEUE,
    )


MODEL = JobsSettings
