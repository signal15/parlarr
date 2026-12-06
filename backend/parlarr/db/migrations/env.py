"""Alembic environment. Run through ``parlarr.db.migrate``, which passes an open connection."""

from alembic import context

import parlarr.db.models  # noqa: F401  # registers every table on Base.metadata
from parlarr.db.base import Base

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations with `parlarr db upgrade`, not the alembic CLI")

context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=connection.dialect.name == "sqlite",
)
with context.begin_transaction():
    context.run_migrations()
