"""Async engine and sessions for SQLite (aiosqlite, default) and PostgreSQL (asyncpg)."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

SQLITE_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
    "PRAGMA synchronous=NORMAL",
)

_engine: AsyncEngine | None = None
_sessions: async_sessionmaker[AsyncSession] | None = None


def _set_sqlite_pragmas(dbapi_connection: Any, record: Any) -> None:
    cursor = dbapi_connection.cursor()
    for pragma in SQLITE_PRAGMAS:
        cursor.execute(pragma)
    cursor.close()


def _connect_aiosqlite(*args: Any, **kwargs: Any) -> aiosqlite.Connection:
    """Create the aiosqlite connection SQLAlchemy would, guarded by ``_stop_once`` before it
    starts. Guarding it later, in a "connect" listener, leaves a window: SQLAlchemy's own
    connect listeners run first and await the connection, and a cancellation there terminates
    an unguarded connection, which hangs (issue #111)."""
    connection = aiosqlite.connect(*args, **kwargs)
    connection._thread.daemon = True  # as SQLAlchemy does when it creates the connection
    _stop_once(connection)
    return connection


def _guarded_connect(dialect: Any, record: Any, cargs: Any, cparams: dict[str, Any]) -> None:
    cparams["async_creator_fn"] = _connect_aiosqlite


def _stop_once(connection: Any) -> None:
    """Let an aiosqlite connection stop its worker thread only once (issue #82).

    When a task is cancelled twice in a query, SQLAlchemy terminates the connection: the second
    cancel force-closes it with ``stop()``, which queues "close the database, end the thread",
    while the shielded graceful ``close()`` still runs. That ``close()`` then calls ``stop()``
    again and waits for a thread that has already ended, so the task never finishes and the
    event loop can never close; or it starts after the force close and clears the database
    handle first, so the queued close skips it and the database stays open, write lock and
    all. Here a second ``stop()`` returns the first one's future, and ``close()`` after a
    ``stop()`` only waits for it: the queued stop closes the database.

    A connect cancelled while the worker thread opens the database drops the handle it opened
    (aiosqlite clears its own before the thread returns it), which leaves the database open
    until the garbage collector warns about it (issue #111). Every handle opened is kept here
    and closed on the worker thread just before it stops.
    """
    stop, close, connector = connection.stop, connection.close, connection._connector
    stopping: list[Any] = []  # the first stop()'s future (None outside an event loop)
    opened: list[Any] = []  # the sqlite3 handle the worker thread opened

    def connect_and_keep() -> Any:
        opened.append(connector())
        return opened[-1]

    def close_opened() -> None:
        for handle in opened:
            handle.close()  # a no-op on a handle that is already closed

    def stop_once() -> Any:
        if not stopping:
            connection._tx.put_nowait((None, close_opened))  # runs before the queued stop
            stopping.append(stop())
        return stopping[0]

    async def close_or_wait() -> None:
        if not stopping:
            await close()
        elif stopping[0] is not None:
            await stopping[0]

    connection._connector = connect_and_keep
    connection.stop, connection.close = stop_once, close_or_wait


def _private_sqlite_files(database: Path) -> None:
    """Create the database file 0600 whatever the umask, and tighten the database, -wal and
    -shm files an older version or a restore left readable: they hold every secret in plain
    text. SQLite creates -wal and -shm with the mode of the database file."""
    database.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(database, os.O_WRONLY | os.O_CREAT, 0o600))
    for path in (database, Path(f"{database}-wal"), Path(f"{database}-shm")):
        if path.exists():
            path.chmod(0o600)


def create_engine(url: str) -> AsyncEngine:
    """An engine with the connection settings of 01-architecture.md section 3.1."""
    parsed = sa.make_url(url)
    if parsed.get_backend_name() == "sqlite":
        if parsed.database and parsed.database != ":memory:":
            _private_sqlite_files(Path(parsed.database))
        engine = create_async_engine(url)
        sa.event.listen(engine.sync_engine, "do_connect", _guarded_connect)
        sa.event.listen(engine.sync_engine, "connect", _set_sqlite_pragmas)
        return engine
    # Naive timestamps are UTC, so server-side now() must be UTC too.
    return create_async_engine(
        url, pool_pre_ping=True, connect_args={"server_settings": {"timezone": "UTC"}}
    )


def init_engine(url: str) -> AsyncEngine:
    """Create the process-wide engine and session factory."""
    global _engine, _sessions
    _engine = create_engine(url)
    _sessions = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("database engine not initialised")
    return _engine


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """A session that commits on success and rolls back on error."""
    if _sessions is None:
        raise RuntimeError("database engine not initialised")
    async with _sessions() as session, session.begin():
        yield session


def dialect_insert(session: AsyncSession, table: Any) -> sqlite.Insert | postgresql.Insert:
    """The INSERT of the session's dialect, which has ``on_conflict_do_update`` and
    ``on_conflict_do_nothing``. A row that a background job and a request can both create is
    stored with one of them: a check-then-insert lets both writers pass the check, and the
    second insert fails on the unique key (issue #160)."""
    if session.get_bind().dialect.name == "postgresql":
        return postgresql.insert(table)
    return sqlite.insert(table)


async def dispose_engine(engine: AsyncEngine | None = None) -> None:
    """Dispose ``engine`` (default: the process-wide one); the module globals are cleared when
    they refer to it, so a second app in the same process (tests) keeps its own engine."""
    global _engine, _sessions
    engine = engine or _engine
    if engine is _engine:
        _engine = _sessions = None
    if engine is not None:
        await engine.dispose()
