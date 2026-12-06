"""Single head; upgrade → downgrade → upgrade on SQLite and PostgreSQL (build plan 1.4)."""

import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.ext.asyncio import AsyncEngine

from parlarr.db import migrate
from parlarr.db.base import Base

pytestmark = pytest.mark.anyio

CORE_TABLES = {"app_state", "users", "settings"}


async def tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        names = await connection.run_sync(lambda c: sa.inspect(c).get_table_names())
    return set(names) - {"alembic_version"}


def test_single_head_and_readable_revision_ids() -> None:
    assert migrate.heads() == [migrate.head()]
    for path in (migrate.MIGRATIONS_DIR / "versions").glob("pr*.py"):
        text = path.read_text()
        assert re.search(rf'^revision = "{path.stem}"$', text, re.MULTILINE), path.name
        assert "down_revision" in text


async def test_upgrade_downgrade_upgrade(engine: AsyncEngine) -> None:
    assert await migrate.current(engine) is None
    await migrate.upgrade_to_head(engine)
    assert await migrate.current(engine) == migrate.head()
    assert await tables(engine) >= CORE_TABLES
    await migrate.downgrade(engine, "base")
    assert await migrate.current(engine) is None
    assert await tables(engine) == set()
    await migrate.upgrade_to_head(engine)
    assert await migrate.current(engine) == migrate.head()
    assert await tables(engine) >= CORE_TABLES


async def test_migrations_match_the_models(engine: AsyncEngine) -> None:
    """No drift: autogenerate against head finds nothing to change."""
    await migrate.upgrade_to_head(engine)

    def diff(connection: sa.Connection) -> list[object]:
        return list(compare_metadata(MigrationContext.configure(connection), Base.metadata))

    async with engine.connect() as connection:
        assert await connection.run_sync(diff) == []


def test_alembic_cli_is_refused(tmp_path: Path) -> None:
    from alembic import command

    with pytest.raises(RuntimeError, match="parlarr db upgrade"):
        command.upgrade(migrate.alembic_config(None), "head")
