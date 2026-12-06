import asyncio
import gc
import os
import stat
import warnings
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import anyio
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.util import await_

from parlarr.db import migrate, session
from parlarr.db.base import UtcDateTime
from parlarr.db.models.core import AppState, SettingsRow

pytestmark = pytest.mark.anyio


async def test_sqlite_pragmas(tmp_path: Path) -> None:
    engine = session.create_engine(f"sqlite+aiosqlite:///{tmp_path}/sub/dir/parlarr.db")
    try:
        async with engine.connect() as connection:
            values = [
                (await connection.execute(sa.text(f"PRAGMA {name}"))).scalar()
                for name in ("journal_mode", "busy_timeout", "foreign_keys", "synchronous")
            ]
    finally:
        await engine.dispose()
    assert values == ["wal", 5000, 1, 1]  # synchronous 1 = NORMAL
    assert (tmp_path / "sub" / "dir" / "parlarr.db").is_file()  # parent directories created


@pytest.fixture
def umask_022() -> Iterator[None]:
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def modes(database: Path) -> dict[str, int]:
    files = (database, Path(f"{database}-wal"), Path(f"{database}-shm"))
    return {path.name: stat.S_IMODE(path.stat().st_mode) for path in files}


async def write_once(database: Path) -> dict[str, int]:
    """Open the database through create_engine, write, and report the modes while the -wal
    and -shm files exist (SQLite removes them when the last connection closes)."""
    engine = session.create_engine(f"sqlite+aiosqlite:///{database}")
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE IF NOT EXISTS t (x INTEGER)"))
            await connection.execute(sa.text("INSERT INTO t VALUES (1)"))
        async with engine.connect():
            return modes(database)
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("umask_022")
async def test_sqlite_files_are_created_0600_under_umask_022(tmp_path: Path) -> None:
    """Issue #96: the database holds every secret in plain text."""
    found = await write_once(tmp_path / "parlarr.db")
    assert found == {"parlarr.db": 0o600, "parlarr.db-wal": 0o600, "parlarr.db-shm": 0o600}


@pytest.mark.usefixtures("umask_022")
async def test_existing_readable_sqlite_files_are_tightened_at_startup(tmp_path: Path) -> None:
    database = tmp_path / "parlarr.db"
    for path in (database, Path(f"{database}-wal"), Path(f"{database}-shm")):
        path.touch(mode=0o644)  # what an older version left, or a restore
        path.chmod(0o644)
    session.create_engine(f"sqlite+aiosqlite:///{database}")  # no connection needed
    assert set(modes(database).values()) == {0o600}
    assert set((await write_once(database)).values()) == {0o600}


async def test_writers_cancelled_twice_leave_no_task_behind(tmp_path: Path) -> None:
    """Issue #82: a task cancelled twice in a query left SQLAlchemy's shielded graceful close of
    the aiosqlite connection waiting forever, so the event loop could never finish closing."""
    engine = session.create_engine(f"sqlite+aiosqlite:///{tmp_path}/parlarr.db")
    sessions = async_sessionmaker(engine)

    async def writer() -> None:
        while True:
            async with sessions() as s, s.begin():
                await s.execute(sa.text("INSERT INTO t (v) VALUES (1)"))

    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE t (v INTEGER)"))
        before = asyncio.all_tasks()
        for delay in (0.0, 0.001, 0.002, 0.005) * 3:
            tasks = [asyncio.create_task(writer()) for _ in range(4)]
            await asyncio.sleep(0.02)
            for task in tasks:
                task.cancel()
            await asyncio.sleep(delay)
            for task in tasks:
                task.cancel()  # as a shutdown timeout does to tasks it already cancelled
            await asyncio.gather(*tasks, return_exceptions=True)
        with anyio.fail_after(5):
            while left := asyncio.all_tasks() - before:
                await asyncio.sleep(0.01)
        assert not left
        async with sessions() as s, s.begin():  # and no write lock is left behind
            await s.execute(sa.text("INSERT INTO t (v) VALUES (2)"))
    finally:
        await engine.dispose()
    assert leaked_handles() == []


def leaked_handles() -> list[str]:
    """Collect garbage now and report the database handles it found open, so a leak fails the
    test that caused it rather than whichever test the garbage collector next runs in."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        gc.collect()
    return [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)]


class AbortConnectError(Exception):
    pass


async def test_connection_cancelled_in_a_connect_listener_does_not_hang(tmp_path: Path) -> None:
    """Issue #111: SQLAlchemy's own connect listeners run before ours and await the new
    connection. A cancellation there terminated it before it was guarded against a second
    stop(): the graceful close then waited forever for a worker thread that had ended. This
    listener runs first and replays that race: a close() in flight, then a force close."""
    engine = session.create_engine(f"sqlite+aiosqlite:///{tmp_path}/parlarr.db")

    async def close_while_force_closed(connection: Any) -> None:
        closing = asyncio.create_task(connection.close())
        await asyncio.sleep(0)  # the close is queued on the worker thread
        connection.stop()  # the force close of a second cancel
        with anyio.fail_after(5):  # a bound on failure only: the close ends at once
            await closing

    def first_listener(dbapi_connection: Any, record: Any) -> None:
        await_(close_while_force_closed(record.driver_connection))
        raise AbortConnectError  # the connection is closed: let the pool terminate it

    sa.event.listen(engine.sync_engine, "connect", first_listener, insert=True)
    try:
        with pytest.raises(AbortConnectError):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()
    assert leaked_handles() == []


async def test_cancelled_connect_closes_the_database_it_opened(tmp_path: Path) -> None:
    """Issue #111: a connect cancelled while the worker thread opened the database dropped the
    handle, open, for the garbage collector to warn about in some later test."""
    connection = session._connect_aiosqlite(f"{tmp_path}/parlarr.db")

    async def connect() -> None:
        await connection

    task = asyncio.create_task(connect())
    await asyncio.sleep(0)  # the worker thread is opening the database
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await anyio.to_thread.run_sync(connection._thread.join)  # the cancel stopped the thread
    assert leaked_handles() == []


async def test_session_scope_commits_and_rolls_back(db_url: str) -> None:
    engine = session.init_engine(db_url)
    try:
        await migrate.upgrade_to_head(engine)
        async with session.session_scope() as s:
            s.add(SettingsRow(section="ui", data={"theme": "light"}))

        async def failing_write() -> None:
            async with session.session_scope() as s:
                s.add(AppState(key="k", value="v"))
                raise RuntimeError("abort")

        with pytest.raises(RuntimeError, match="abort"):
            await failing_write()
        async with session.session_scope() as s:
            row = await s.get(SettingsRow, "ui")
            assert row is not None
            assert row.data == {"theme": "light"}
            assert row.updated_at.tzinfo is UTC
            assert await s.get(AppState, "k") is None
        assert session.get_engine() is engine
    finally:
        await session.dispose_engine()
    with pytest.raises(RuntimeError):
        session.get_engine()
    with pytest.raises(RuntimeError):
        async with session.session_scope():
            pass


async def test_server_default_timestamps_are_utc(engine: AsyncEngine) -> None:
    await migrate.upgrade_to_head(engine)
    async with engine.begin() as connection:
        await connection.execute(sa.text("INSERT INTO app_state (key, value) VALUES ('raw', 'x')"))
        stamp = (
            await connection.execute(
                sa.select(sa.column("updated_at", UtcDateTime()))
                .select_from(sa.table("app_state"))
                .where(sa.column("key") == "raw")
            )
        ).scalar_one()
    assert stamp.tzinfo is UTC
    assert abs(stamp - datetime.now(UTC)) < timedelta(minutes=5)


def test_utc_datetime_round_trip() -> None:
    column = UtcDateTime()
    dialect = sa.create_engine("sqlite://").dialect
    aware = datetime(2026, 1, 1, 12, tzinfo=timezone(timedelta(hours=2)))
    stored = column.process_bind_param(aware, dialect)
    assert stored == datetime(2026, 1, 1, 10)
    assert column.process_result_value(stored, dialect) == datetime(2026, 1, 1, 10, tzinfo=UTC)
    assert column.process_result_value("2026-01-01 10:00:00", dialect) == datetime(
        2026, 1, 1, 10, tzinfo=UTC
    )
    assert column.process_bind_param(None, dialect) is None
    assert column.process_result_value(None, dialect) is None
