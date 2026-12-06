"""Pipeline tables (revision ``pr10_pipeline``, 01-architecture.md section 3.3):
``probe_results``, ``cue_sets``, ``cues``, ``generated_files``. They join library rows by
``video_path`` (D-A4), never by a foreign key into PR-12 tables."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from parlarr.db.base import Base, Timestamps, UtcDateTime, utcnow


class ProbeResultRow(Base):
    __tablename__ = "probe_results"

    video_path: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    size: Mapped[int] = mapped_column(sa.BigInteger)
    mtime_ns: Mapped[int] = mapped_column(sa.BigInteger)
    duration_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    data: Mapped[dict[str, Any]] = mapped_column(sa.JSON)  # sources.models.ProbeResult
    verdicts: Mapped[dict[str, Any]] = mapped_column(
        sa.JSON, default=dict, server_default=sa.text("'{}'")
    )  # {language: [TrackVerdict]}
    probed_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class CueSet(Base):
    """One generated set of cues; exactly one current set per ``(video_path, language)``."""

    __tablename__ = "cue_sets"
    __table_args__ = (
        sa.Index("ix_cue_sets_video_path_language_current", "video_path", "language", "is_current"),
        sa.Index(
            "uq_cue_sets_video_path_language_current",
            "video_path",
            "language",
            unique=True,
            sqlite_where=sa.text("is_current"),
            postgresql_where=sa.text("is_current"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    video_path: Mapped[str] = mapped_column(sa.Text)
    language: Mapped[str] = mapped_column(sa.String(8))
    job_id: Mapped[int | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    source_kind: Mapped[str] = mapped_column(sa.String(16))
    source_detail: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    cue_count: Mapped[int]
    is_current: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, server_default=sa.func.now()
    )
    edited_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    rendered_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class CueRow(Base):
    __tablename__ = "cues"

    cue_set_id: Mapped[int] = mapped_column(
        sa.ForeignKey("cue_sets.id", ondelete="CASCADE"), primary_key=True
    )
    idx: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    start_ms: Mapped[int] = mapped_column(sa.BigInteger)
    end_ms: Mapped[int] = mapped_column(sa.BigInteger)
    data: Mapped[dict[str, Any]] = mapped_column(sa.JSON)  # core.models.Cue
    edited: Mapped[bool] = mapped_column(default=False, server_default=sa.false())


class GeneratedFile(Timestamps, Base):
    """Every file Parlarr wrote (01-architecture.md section 5)."""

    __tablename__ = "generated_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(sa.Text, unique=True)
    video_path: Mapped[str] = mapped_column(sa.Text, index=True)
    language: Mapped[str] = mapped_column(sa.String(8))
    kind: Mapped[str] = mapped_column(sa.String(8))  # ass, srt
    layout: Mapped[str | None] = mapped_column(sa.String(8))  # inline, column; NULL for srt
    sha256: Mapped[str] = mapped_column(sa.String(64))
    size: Mapped[int] = mapped_column(sa.BigInteger)
    video_size: Mapped[int] = mapped_column(sa.BigInteger)
    video_mtime_ns: Mapped[int] = mapped_column(sa.BigInteger)
    # outputs.style_fingerprints()[layout] at write time; NULL for SRT and older rows
    # (never compared)
    style_hash: Mapped[str | None] = mapped_column(sa.String(64))
    job_id: Mapped[int | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    cue_set_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("cue_sets.id", ondelete="SET NULL")
    )
