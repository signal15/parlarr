"""Job tables (revision ``pr09_jobs``, 01-architecture.md section 3.3): ``jobs``,
``job_stages``, ``job_batches``, ``blocklist``, ``usage_ledger``, ``scheduled_tasks``."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from parlarr.db.base import Base, Timestamps, UtcDateTime, utcnow

_ZERO = sa.text("0")


def _counter() -> Mapped[int]:
    return mapped_column(sa.BigInteger, default=0, server_default=_ZERO)


class Job(Timestamps, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        sa.Index("ix_jobs_lane_status_priority_id", "lane", "status", "priority", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(sa.String(32), index=True)
    lane: Mapped[str] = mapped_column(sa.String(16))
    status: Mapped[str] = mapped_column(sa.String(16))
    priority: Mapped[int] = mapped_column(default=0, server_default=_ZERO)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON)
    # sha256 hex of the dedupe key while queued/running/paused; NULL once terminal.
    active_key: Mapped[str | None] = mapped_column(sa.String(64), unique=True)
    video_path: Mapped[str | None] = mapped_column(sa.Text, index=True)
    language: Mapped[str | None] = mapped_column(sa.String(8))
    title: Mapped[str] = mapped_column(sa.String(512))
    requested_by: Mapped[str] = mapped_column(sa.String(16))
    # True while a CLI process runs the job in the foreground (run_inline); a claim clears it.
    inline: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    attempt: Mapped[int] = mapped_column(default=0, server_default=_ZERO)
    max_attempts: Mapped[int] = mapped_column(default=3, server_default=sa.text("3"))
    not_before: Mapped[datetime | None] = mapped_column(UtcDateTime)
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    pause_requested: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    pause_reason: Mapped[str | None] = mapped_column(sa.String(32))
    budget_override: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    current_stage: Mapped[str | None] = mapped_column(sa.String(32))
    progress: Mapped[float] = mapped_column(sa.Float, default=0.0, server_default=_ZERO)
    progress_message: Mapped[str | None] = mapped_column(sa.Text)
    eta_s: Mapped[int | None]
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        sa.JSON, default=list, server_default=sa.text("'[]'")
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON)
    cost_microusd: Mapped[int] = _counter()
    input_tokens: Mapped[int] = _counter()
    output_tokens: Mapped[int] = _counter()
    cached_tokens: Mapped[int] = _counter()
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, index=True)


class JobStage(Base):
    __tablename__ = "job_stages"

    job_id: Mapped[int] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    stage: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    position: Mapped[int]
    status: Mapped[str] = mapped_column(sa.String(16))
    attempt: Mapped[int] = mapped_column(default=0, server_default=_ZERO)
    progress: Mapped[float] = mapped_column(sa.Float, default=0.0, server_default=_ZERO)
    message: Mapped[str | None] = mapped_column(sa.Text)
    error: Mapped[str | None] = mapped_column(sa.Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class JobBatch(Base):
    __tablename__ = "job_batches"

    job_id: Mapped[int] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    stage: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    batch_index: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    status: Mapped[str] = mapped_column(sa.String(16))
    # Inclusive cue index range, or chunk start/end ms for `transcribe`.
    first_item: Mapped[int]
    last_item: Mapped[int]
    attempt: Mapped[int] = mapped_column(default=0, server_default=_ZERO)
    input_tokens: Mapped[int] = _counter()
    output_tokens: Mapped[int] = _counter()
    cached_tokens: Mapped[int] = _counter()
    cost_microusd: Mapped[int] = _counter()
    error: Mapped[str | None] = mapped_column(sa.Text)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, server_default=sa.func.now()
    )


class BlocklistEntry(Base):
    """``language`` NULL = all languages. A partial unique index admits one such row per path
    (NULLs are distinct in the plain unique constraint on both databases, D-A22)."""

    __tablename__ = "blocklist"
    __table_args__ = (
        sa.UniqueConstraint("video_path", "language", name="uq_blocklist_video_path_language"),
        sa.Index(
            "uq_blocklist_video_path_all_languages",
            "video_path",
            unique=True,
            sqlite_where=sa.text("language IS NULL"),
            postgresql_where=sa.text("language IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    video_path: Mapped[str] = mapped_column(sa.Text)
    language: Mapped[str | None] = mapped_column(sa.String(8))
    job_id: Mapped[int | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    reason: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, server_default=sa.func.now()
    )


class UsageLedger(Base):
    """One row per billed provider call (or per job stage summary for transcription)."""

    __tablename__ = "usage_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    task: Mapped[str] = mapped_column(sa.String(16))
    provider: Mapped[str] = mapped_column(sa.String(32))
    model: Mapped[str] = mapped_column(sa.String(128))
    input_tokens: Mapped[int] = _counter()
    output_tokens: Mapped[int] = _counter()
    cached_input_tokens: Mapped[int] = _counter()
    cache_write_tokens: Mapped[int] = _counter()
    audio_ms: Mapped[int] = _counter()
    cost_microusd: Mapped[int | None] = mapped_column(sa.BigInteger)  # NULL = price unknown
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, server_default=sa.func.now(), index=True
    )


class ScheduledTask(Base):
    __tablename__ = "scheduled_tasks"

    name: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    interval_minutes: Mapped[int]
    enabled: Mapped[bool] = mapped_column(default=True, server_default=sa.true())
    last_started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_status: Mapped[str | None] = mapped_column(sa.String(16))
    last_job_id: Mapped[int | None]
