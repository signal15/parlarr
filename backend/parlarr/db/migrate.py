"""Programmatic Alembic (no alembic.ini): upgrade, downgrade, current revision, heads."""

from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["connection"] = connection
    return config


def heads() -> list[str]:
    return list(ScriptDirectory.from_config(alembic_config()).get_heads())


def head() -> str:
    found = heads()
    if len(found) != 1:
        raise RuntimeError(f"expected one migration head, found {found}")
    return found[0]


async def _run(engine: AsyncEngine, operation: str, revision: str) -> None:
    def run(connection: Connection) -> None:
        getattr(command, operation)(alembic_config(connection), revision)

    async with engine.begin() as connection:
        await connection.run_sync(run)


async def upgrade_to_head(engine: AsyncEngine) -> None:
    await _run(engine, "upgrade", "head")


async def upgrade(engine: AsyncEngine, revision: str = "head") -> None:
    await _run(engine, "upgrade", revision)


async def downgrade(engine: AsyncEngine, revision: str) -> None:
    await _run(engine, "downgrade", revision)


async def current(engine: AsyncEngine) -> str | None:
    def get(connection: Connection) -> Any:
        return MigrationContext.configure(connection).get_current_revision()

    async with engine.connect() as connection:
        revision: str | None = await connection.run_sync(get)
        return revision
