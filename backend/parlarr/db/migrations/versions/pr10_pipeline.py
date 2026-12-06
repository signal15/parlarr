"""Pipeline tables: probe_results, cue_sets, cues, generated_files.

Revision ID: pr10_pipeline
Revises: pr12_library
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "pr10_pipeline"
down_revision: str | None = "pr12_library"
branch_labels = None
depends_on = None


def _ts(name: str, nullable: bool = True) -> sa.Column[Any]:
    default = None if nullable else sa.func.now()
    return sa.Column(name, sa.DateTime(), server_default=default, nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "probe_results",
        sa.Column("video_path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("verdicts", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("probed_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("video_path", name=op.f("pk_probe_results")),
    )

    op.create_table(
        "cue_sets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("video_path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("source_detail", sa.JSON(), nullable=False),
        sa.Column("cue_count", sa.Integer(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        _ts("created_at", nullable=False),
        _ts("edited_at"),
        _ts("rendered_at"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_cue_sets_job_id_jobs"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cue_sets")),
    )
    op.create_index(
        "ix_cue_sets_video_path_language_current",
        "cue_sets",
        ["video_path", "language", "is_current"],
    )
    # Exactly one current set per (video_path, language) (01-architecture.md section 3.3).
    op.create_index(
        "uq_cue_sets_video_path_language_current",
        "cue_sets",
        ["video_path", "language"],
        unique=True,
        sqlite_where=sa.text("is_current"),
        postgresql_where=sa.text("is_current"),
    )

    op.create_table(
        "cues",
        sa.Column("cue_set_id", sa.Integer(), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.BigInteger(), nullable=False),
        sa.Column("end_ms", sa.BigInteger(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("edited", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(
            ["cue_set_id"],
            ["cue_sets.id"],
            name=op.f("fk_cues_cue_set_id_cue_sets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cue_set_id", "idx", name=op.f("pk_cues")),
    )

    op.create_table(
        "generated_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("video_path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("layout", sa.String(8), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("video_size", sa.BigInteger(), nullable=False),
        sa.Column("video_mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("cue_set_id", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False),
        _ts("updated_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_generated_files_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cue_set_id"],
            ["cue_sets.id"],
            name=op.f("fk_generated_files_cue_set_id_cue_sets"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generated_files")),
        sa.UniqueConstraint("path", name=op.f("uq_generated_files_path")),
    )
    op.create_index(op.f("ix_generated_files_video_path"), "generated_files", ["video_path"])


def downgrade() -> None:
    op.drop_index(op.f("ix_generated_files_video_path"), table_name="generated_files")
    op.drop_table("generated_files")
    op.drop_table("cues")
    op.drop_index("uq_cue_sets_video_path_language_current", table_name="cue_sets")
    op.drop_index("ix_cue_sets_video_path_language_current", table_name="cue_sets")
    op.drop_table("cue_sets")
    op.drop_table("probe_results")
