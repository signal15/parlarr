"""Connection and library tables (revision ``pr12_library``, 01-architecture.md section 3.3):
``connections``, ``series``, ``seasons``, ``episodes``, ``movies``, ``media_files``.

Per-track probe data is not stored here (D-A3): it lives in PR-10's ``probe_results``, keyed by
video path. ``media_files.path`` is the local real path, the join key with job and output tables.
"""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from parlarr.db.base import Base, Timestamps, UtcDateTime, utcnow

_EMPTY_LIST = sa.text("'[]'")


def _json_list() -> Mapped[list[Any]]:
    return mapped_column(sa.JSON, default=list, server_default=_EMPTY_LIST)


def _connection_fk() -> Mapped[int]:
    return mapped_column(sa.ForeignKey("connections.id", ondelete="CASCADE"))


class Connection(Timestamps, Base):
    """One outbound integration (Connect tab); ``config`` is the kind's model dump, secrets
    included."""

    __tablename__ = "connections"
    __table_args__ = (sa.UniqueConstraint("kind", "name", name="uq_connections_kind_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(32), index=True)
    name: Mapped[str] = mapped_column(sa.String(128))
    enabled: Mapped[bool] = mapped_column(default=True, server_default=sa.true())
    config: Mapped[dict[str, Any]] = mapped_column(sa.JSON)


class _Title:
    """Columns shared by ``series`` and ``movies``."""

    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = _connection_fk()
    arr_id: Mapped[int]
    tmdb_id: Mapped[int | None]
    imdb_id: Mapped[str | None] = mapped_column(sa.String(16))
    title: Mapped[str] = mapped_column(sa.String(512))
    sort_title: Mapped[str] = mapped_column(sa.String(512))
    year: Mapped[int | None]
    path: Mapped[str] = mapped_column(sa.Text)
    original_language: Mapped[str | None] = mapped_column(sa.String(8))
    monitored: Mapped[bool]
    status: Mapped[str | None] = mapped_column(sa.String(32))
    genres: Mapped[list[str]] = _json_list()
    tags: Mapped[list[str]] = _json_list()
    rating: Mapped[float | None] = mapped_column(sa.Float)
    votes: Mapped[int | None]
    quality_profile: Mapped[str | None] = mapped_column(sa.String(128))
    overview: Mapped[str | None] = mapped_column(sa.Text)
    poster_url: Mapped[str | None] = mapped_column(sa.Text)
    fanart_url: Mapped[str | None] = mapped_column(sa.Text)
    # Hash of the fields that signal file changes; incremental sync refetches files only when
    # it changes.
    fingerprint: Mapped[str | None] = mapped_column(sa.String(64))
    # Title overrides (D-A6): written by PR-16, the priority widget is PR-18's.
    language_override: Mapped[str | None] = mapped_column(sa.String(8))
    layout_override: Mapped[str | None] = mapped_column(sa.String(8))
    source_priority_override: Mapped[list[dict[str, Any]] | None] = mapped_column(sa.JSON)
    added_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Series(_Title, Base):
    __tablename__ = "series"
    __table_args__ = (
        sa.UniqueConstraint("connection_id", "arr_id", name="uq_series_connection_id_arr_id"),
    )

    tvdb_id: Mapped[int | None]
    network: Mapped[str | None] = mapped_column(sa.String(128))


class Movie(_Title, Base):
    __tablename__ = "movies"
    __table_args__ = (
        sa.UniqueConstraint("connection_id", "arr_id", name="uq_movies_connection_id_arr_id"),
    )

    studio: Mapped[str | None] = mapped_column(sa.String(128))
    popularity: Mapped[float | None] = mapped_column(sa.Float)
    has_file: Mapped[bool]


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (
        sa.UniqueConstraint(
            "series_id", "season_number", name="uq_seasons_series_id_season_number"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(sa.ForeignKey("series.id", ondelete="CASCADE"))
    season_number: Mapped[int]
    monitored: Mapped[bool]


class MediaFile(Base):
    """One video file known to an *arr app (``kind`` ``movie`` or ``episode``)."""

    __tablename__ = "media_files"
    __table_args__ = (
        sa.UniqueConstraint(
            "connection_id", "kind", "arr_file_id", name="uq_media_files_connection_id_kind_file"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = _connection_fk()
    arr_file_id: Mapped[int]
    kind: Mapped[str] = mapped_column(sa.String(8))
    movie_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("movies.id", ondelete="CASCADE"), index=True
    )
    series_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("series.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(sa.Text, unique=True)
    size: Mapped[int] = mapped_column(sa.BigInteger)
    quality: Mapped[str | None] = mapped_column(sa.String(64))
    audio_languages: Mapped[list[str]] = _json_list()
    subtitle_languages: Mapped[list[str]] = _json_list()
    runtime_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    date_added: Mapped[datetime | None] = mapped_column(UtcDateTime)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (
        sa.UniqueConstraint("series_id", "arr_id", name="uq_episodes_series_id_arr_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(sa.ForeignKey("series.id", ondelete="CASCADE"))
    arr_id: Mapped[int]
    season_number: Mapped[int]
    episode_number: Mapped[int]
    title: Mapped[str | None] = mapped_column(sa.String(512))
    air_date_utc: Mapped[datetime | None] = mapped_column(UtcDateTime)
    monitored: Mapped[bool]
    media_file_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"), index=True
    )
