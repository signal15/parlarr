"""Core tables (revision ``pr03_core``): ``app_state``, ``users``, ``settings``."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from parlarr.db.base import Base, Timestamps, UtcDateTime, utcnow


class AppState(Base):
    """Key/value state that is not a user setting (api_key, session_secret, instance_id,
    setup_wizard_completed)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    value: Mapped[str] = mapped_column(sa.Text)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, server_default=sa.func.now()
    )


class User(Timestamps, Base):
    """The single UI user (the application enforces at most one row)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(sa.String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(sa.Text)
    # Signed into the session cookie; incremented to revoke every issued cookie.
    session_epoch: Mapped[int] = mapped_column(default=0, server_default="0")


class SettingsRow(Base):
    """One settings section: the full model dump, secrets included."""

    __tablename__ = "settings"

    section: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, server_default=sa.func.now()
    )
