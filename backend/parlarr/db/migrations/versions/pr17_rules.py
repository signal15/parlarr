"""Auto-generate rules and recommendations: auto_rules, recommendations.

Revision ID: pr17_rules
Revises: pr10_pipeline
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "pr17_rules"
down_revision: str | None = "pr10_pipeline"
branch_labels = None
depends_on = None

EMPTY_LIST = sa.text("'[]'")


def _ts(name: str, nullable: bool = True, server_default: bool = False) -> sa.Column[Any]:
    default = sa.func.now() if server_default else None
    return sa.Column(name, sa.DateTime(), server_default=default, nullable=nullable)


def _json_list(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.JSON(), server_default=EMPTY_LIST, nullable=False)


def upgrade() -> None:
    op.create_table(
        "auto_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("on_import", sa.Boolean(), nullable=False),
        sa.Column("scheduled", sa.Boolean(), nullable=False),
        sa.Column("kinds", sa.JSON(), nullable=False),
        _json_list("connection_ids"),
        _json_list("languages"),
        _json_list("tags"),
        _json_list("quality_profiles"),
        sa.Column("episode_scope", sa.String(16), nullable=False),
        sa.Column("layout", sa.String(8), nullable=True),
        sa.Column("max_cost_usd_per_item", sa.Float(), nullable=True),
        sa.Column("max_items_per_run", sa.Integer(), server_default=sa.text("20"), nullable=False),
        _ts("last_run_at"),
        _ts("created_at", nullable=False, server_default=True),
        _ts("updated_at", nullable=False, server_default=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auto_rules")),
    )
    op.create_table(
        "recommendations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title_kind", sa.String(8), nullable=False),
        sa.Column("title_id", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("factors", sa.JSON(), nullable=False),
        sa.Column("estimate", sa.JSON(), nullable=False),
        _ts("computed_at", nullable=False),
        _ts("first_seen_at", nullable=False),
        sa.Column("notified", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recommendations")),
        sa.UniqueConstraint(
            "title_kind", "title_id", "language", name="uq_recommendations_title_language"
        ),
    )


def downgrade() -> None:
    op.drop_table("recommendations")
    op.drop_table("auto_rules")
