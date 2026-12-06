"""Job tables: jobs, job_stages, job_batches, blocklist, usage_ledger, scheduled_tasks.

Revision ID: pr09_jobs
Revises: pr03_core
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "pr09_jobs"
down_revision: str | None = "pr03_core"
branch_labels = None
depends_on = None

ZERO = sa.text("0")


def _ts(name: str, nullable: bool = True) -> sa.Column[Any]:
    default = None if nullable else sa.func.now()
    return sa.Column(name, sa.DateTime(), server_default=default, nullable=nullable)


def _counter(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.BigInteger(), server_default=ZERO, nullable=False)


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("lane", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("priority", sa.Integer(), server_default=ZERO, nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("active_key", sa.String(64), nullable=True),
        sa.Column("video_path", sa.Text(), nullable=True),
        sa.Column("language", sa.String(8), nullable=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("requested_by", sa.String(16), nullable=False),
        sa.Column("inline", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=ZERO, nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        _ts("not_before"),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("pause_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("pause_reason", sa.String(32), nullable=True),
        sa.Column("budget_override", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("current_stage", sa.String(32), nullable=True),
        sa.Column("progress", sa.Float(), server_default=ZERO, nullable=False),
        sa.Column("progress_message", sa.Text(), nullable=True),
        sa.Column("eta_s", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("warnings", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        _counter("cost_microusd"),
        _counter("input_tokens"),
        _counter("output_tokens"),
        _counter("cached_tokens"),
        _ts("started_at"),
        _ts("finished_at"),
        _ts("created_at", nullable=False),
        _ts("updated_at", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint("active_key", name=op.f("uq_jobs_active_key")),
    )
    op.create_index("ix_jobs_lane_status_priority_id", "jobs", ["lane", "status", "priority", "id"])
    op.create_index(op.f("ix_jobs_type"), "jobs", ["type"])
    op.create_index(op.f("ix_jobs_video_path"), "jobs", ["video_path"])
    op.create_index(op.f("ix_jobs_finished_at"), "jobs", ["finished_at"])

    op.create_table(
        "job_stages",
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=ZERO, nullable=False),
        sa.Column("progress", sa.Float(), server_default=ZERO, nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        _ts("started_at"),
        _ts("finished_at"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_job_stages_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("job_id", "stage", name=op.f("pk_job_stages")),
    )

    op.create_table(
        "job_batches",
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("batch_index", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("first_item", sa.Integer(), nullable=False),
        sa.Column("last_item", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=ZERO, nullable=False),
        _counter("input_tokens"),
        _counter("output_tokens"),
        _counter("cached_tokens"),
        _counter("cost_microusd"),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("updated_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_job_batches_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("job_id", "stage", "batch_index", name=op.f("pk_job_batches")),
    )

    op.create_table(
        "blocklist",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("video_path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(8), nullable=True),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        _ts("created_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_blocklist_job_id_jobs"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blocklist")),
        sa.UniqueConstraint(
            "video_path", "language", name=op.f("uq_blocklist_video_path_language")
        ),
    )
    op.create_index(
        "uq_blocklist_video_path_all_languages",
        "blocklist",
        ["video_path"],
        unique=True,
        sqlite_where=sa.text("language IS NULL"),
        postgresql_where=sa.text("language IS NULL"),
    )

    op.create_table(
        "usage_ledger",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("task", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        _counter("input_tokens"),
        _counter("output_tokens"),
        _counter("cached_input_tokens"),
        _counter("cache_write_tokens"),
        _counter("audio_ms"),
        sa.Column("cost_microusd", sa.BigInteger(), nullable=True),
        _ts("created_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_usage_ledger_job_id_jobs"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_ledger")),
    )
    op.create_index(op.f("ix_usage_ledger_created_at"), "usage_ledger", ["created_at"])

    op.create_table(
        "scheduled_tasks",
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        _ts("last_started_at"),
        _ts("last_finished_at"),
        _ts("next_run_at"),
        sa.Column("last_status", sa.String(16), nullable=True),
        sa.Column("last_job_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_scheduled_tasks")),
    )


def downgrade() -> None:
    op.drop_table("scheduled_tasks")
    op.drop_index(op.f("ix_usage_ledger_created_at"), table_name="usage_ledger")
    op.drop_table("usage_ledger")
    op.drop_index("uq_blocklist_video_path_all_languages", table_name="blocklist")
    op.drop_table("blocklist")
    op.drop_table("job_batches")
    op.drop_table("job_stages")
    for name in ("finished_at", "video_path", "type"):
        op.drop_index(op.f(f"ix_jobs_{name}"), table_name="jobs")
    op.drop_index("ix_jobs_lane_status_priority_id", table_name="jobs")
    op.drop_table("jobs")
