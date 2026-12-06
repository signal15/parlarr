"""Connection and library tables: connections, series, seasons, episodes, movies, media_files.

Revision ID: pr12_library
Revises: pr09_jobs
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "pr12_library"
down_revision: str | None = "pr09_jobs"
branch_labels = None
depends_on = None

EMPTY_LIST = sa.text("'[]'")


def _ts(name: str, nullable: bool = True) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(), nullable=nullable)


def _json_list(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.JSON(), server_default=EMPTY_LIST, nullable=False)


def _connection_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["connection_id"],
        ["connections.id"],
        name=op.f(f"fk_{table}_connection_id_connections"),
        ondelete="CASCADE",
    )


def _title_columns() -> list[sa.Column[Any]]:
    """Columns shared by ``series`` and ``movies``."""
    return [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("arr_id", sa.Integer(), nullable=False),
        sa.Column("tmdb_id", sa.Integer(), nullable=True),
        sa.Column("imdb_id", sa.String(16), nullable=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("sort_title", sa.String(512), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("original_language", sa.String(8), nullable=True),
        sa.Column("monitored", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(32), nullable=True),
        _json_list("genres"),
        _json_list("tags"),
        sa.Column("rating", sa.Float(), nullable=True),
        sa.Column("votes", sa.Integer(), nullable=True),
        sa.Column("quality_profile", sa.String(128), nullable=True),
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("poster_url", sa.Text(), nullable=True),
        sa.Column("fanart_url", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("language_override", sa.String(8), nullable=True),
        sa.Column("layout_override", sa.String(8), nullable=True),
        sa.Column("source_priority_override", sa.JSON(), nullable=True),
        _ts("added_at"),
        _ts("synced_at", nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connections")),
        sa.UniqueConstraint("kind", "name", name="uq_connections_kind_name"),
    )
    op.create_index(op.f("ix_connections_kind"), "connections", ["kind"])

    op.create_table(
        "series",
        *_title_columns(),
        sa.Column("tvdb_id", sa.Integer(), nullable=True),
        sa.Column("network", sa.String(128), nullable=True),
        _connection_fk("series"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_series")),
        sa.UniqueConstraint("connection_id", "arr_id", name="uq_series_connection_id_arr_id"),
    )
    op.create_table(
        "movies",
        *_title_columns(),
        sa.Column("studio", sa.String(128), nullable=True),
        sa.Column("popularity", sa.Float(), nullable=True),
        sa.Column("has_file", sa.Boolean(), nullable=False),
        _connection_fk("movies"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_movies")),
        sa.UniqueConstraint("connection_id", "arr_id", name="uq_movies_connection_id_arr_id"),
    )
    op.create_table(
        "seasons",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=False),
        sa.Column("monitored", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["series.id"],
            name=op.f("fk_seasons_series_id_series"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seasons")),
        sa.UniqueConstraint(
            "series_id", "season_number", name="uq_seasons_series_id_season_number"
        ),
    )
    op.create_table(
        "media_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("arr_file_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("movie_id", sa.Integer(), nullable=True),
        sa.Column("series_id", sa.Integer(), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("quality", sa.String(64), nullable=True),
        _json_list("audio_languages"),
        _json_list("subtitle_languages"),
        sa.Column("runtime_ms", sa.BigInteger(), nullable=True),
        _ts("date_added"),
        _ts("synced_at", nullable=False),
        _connection_fk("media_files"),
        sa.ForeignKeyConstraint(
            ["movie_id"],
            ["movies.id"],
            name=op.f("fk_media_files_movie_id_movies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["series.id"],
            name=op.f("fk_media_files_series_id_series"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_files")),
        sa.UniqueConstraint("path", name=op.f("uq_media_files_path")),
        sa.UniqueConstraint(
            "connection_id", "kind", "arr_file_id", name="uq_media_files_connection_id_kind_file"
        ),
    )
    op.create_index(op.f("ix_media_files_movie_id"), "media_files", ["movie_id"])
    op.create_index(op.f("ix_media_files_series_id"), "media_files", ["series_id"])
    op.create_table(
        "episodes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("arr_id", sa.Integer(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=False),
        sa.Column("episode_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(512), nullable=True),
        _ts("air_date_utc"),
        sa.Column("monitored", sa.Boolean(), nullable=False),
        sa.Column("media_file_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["series.id"],
            name=op.f("fk_episodes_series_id_series"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_episodes_media_file_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_episodes")),
        sa.UniqueConstraint("series_id", "arr_id", name="uq_episodes_series_id_arr_id"),
    )
    op.create_index(op.f("ix_episodes_media_file_id"), "episodes", ["media_file_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_episodes_media_file_id"), table_name="episodes")
    op.drop_table("episodes")
    op.drop_index(op.f("ix_media_files_series_id"), table_name="media_files")
    op.drop_index(op.f("ix_media_files_movie_id"), table_name="media_files")
    op.drop_table("media_files")
    op.drop_table("seasons")
    op.drop_table("movies")
    op.drop_table("series")
    op.drop_index(op.f("ix_connections_kind"), table_name="connections")
    op.drop_table("connections")
