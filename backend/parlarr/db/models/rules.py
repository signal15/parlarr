"""Auto-generate rules and recommendations (revision ``pr17_rules``, 01-architecture.md section
3.3). ``recommendations`` rows point at ``movies``/``series`` by ``(title_kind, title_id)``
without a foreign key (two parent tables); ``library.recommend.refresh`` removes stale rows."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from parlarr.db.base import Base, Timestamps, UtcDateTime, utcnow

_EMPTY_LIST = sa.text("'[]'")


def _json_list() -> Mapped[list[Any]]:
    return mapped_column(sa.JSON, default=list, server_default=_EMPTY_LIST)


class AutoRule(Timestamps, Base):
    __tablename__ = "auto_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(128))
    enabled: Mapped[bool]
    on_import: Mapped[bool]  # run on media.imported
    scheduled: Mapped[bool]  # run in the auto_generate task
    kinds: Mapped[list[str]] = mapped_column(sa.JSON)  # subset of ["movie", "series"]
    # Empty list = any.
    connection_ids: Mapped[list[int]] = _json_list()
    languages: Mapped[list[str]] = _json_list()
    tags: Mapped[list[str]] = _json_list()
    quality_profiles: Mapped[list[str]] = _json_list()
    episode_scope: Mapped[str] = mapped_column(sa.String(16))  # all, latest_season, new_only
    layout: Mapped[str | None] = mapped_column(sa.String(8))  # NULL = settings default
    max_cost_usd_per_item: Mapped[float | None] = mapped_column(sa.Float)
    max_items_per_run: Mapped[int] = mapped_column(default=20, server_default=sa.text("20"))
    last_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class RecommendationRow(Base):
    __tablename__ = "recommendations"
    __table_args__ = (
        sa.UniqueConstraint(
            "title_kind", "title_id", "language", name="uq_recommendations_title_language"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_kind: Mapped[str] = mapped_column(sa.String(8))  # movie, series
    title_id: Mapped[int]
    language: Mapped[str] = mapped_column(sa.String(8))
    score: Mapped[float] = mapped_column(sa.Float)  # 0..100
    factors: Mapped[list[dict[str, Any]]] = mapped_column(sa.JSON)  # list[ScoreFactor]
    estimate: Mapped[dict[str, Any]] = mapped_column(sa.JSON)  # ItemEstimate
    computed_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    notified: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
