"""Style fingerprint of each generated .ass file: generated_files.style_hash (issue #134).

Revision ID: pr134_style_hash
Revises: pr17_rules
"""

import sqlalchemy as sa
from alembic import op

revision = "pr134_style_hash"
down_revision: str | None = "pr17_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL for SRT files and for outputs written before this revision: never compared.
    with op.batch_alter_table("generated_files") as batch:
        batch.add_column(sa.Column("style_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("generated_files") as batch:
        batch.drop_column("style_hash")
