"""Backups of ``/config`` and staged restores (01-architecture.md section 11, SEC-60).

A backup is ``backups/parlarr_backup_<YYYYMMDD_HHMMSS>[_manual].zip`` holding ``manifest.json`` and
either ``parlarr.db`` (an SQLite online-backup snapshot) or, with PostgreSQL, one ``<table>.json``
per table of the schema (listed under ``tables`` in the manifest). Backups contain every secret
(API key, session secret, provider keys).

A restore never touches the live database: the archive is validated (member allowlist, no absolute
paths, ``..``, symlinks or duplicates, size caps, manifest, ``dbRevision`` known to this version,
SQLite integrity), copied to ``restore/pending.zip`` and applied by the next start before anything
opens the database (``apply_staged_restore``, start-up step 2). Jobs that would run again on their
own after the restore are cancelled first (``_stop_restored_jobs``).
"""

import asyncio
import itertools
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
import zlib
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, TextIO

import sqlalchemy as sa
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from parlarr import APP_NAME, __version__
from parlarr.core.config import BootstrapConfig, load_bootstrap
from parlarr.core.errors import Conflict, NotFound, ValidationFailed
from parlarr.core.models import CamelModel
from parlarr.core.paths import resolve_within
from parlarr.db import migrate
from parlarr.db.base import Base
from parlarr.db.models.jobs import Job, JobBatch, JobStage, ScheduledTask
from parlarr.db.session import create_engine, get_engine, session_scope
from parlarr.integrations.connections import KINDS
from parlarr.jobs import payloads, queue, scheduler
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import JobStatus, PauseReason, StageStatus, TaskPayload
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

NAME_RE = re.compile(r"parlarr_backup_(\d{8}_\d{6})(_manual)?\.zip")
SQLITE_MEMBERS = frozenset({"manifest.json", "parlarr.db"})
# Table -> member of a PostgreSQL backup: every table of the schema, parents first. Derived from
# the metadata (parlarr.db.models imports every model module) so a new table cannot be left out.
POSTGRES_TABLES = {table.name: f"{table.name}.json" for table in Base.metadata.sorted_tables}
POSTGRES_MEMBERS = frozenset({"manifest.json", *POSTGRES_TABLES.values()})
REQUIRED_TABLES = ("alembic_version", "app_state", "users", "jobs")
RESTORED_CODE = "restored"
RESTORED_MESSAGE = (
    "Stopped by a restore: the job was queued or running when the backup was made, and a restored "
    "job never runs again on its own. Retry it to run it again."
)
MAX_TOTAL_BYTES = 8 * 1024**3
FREE_SPACE_RESERVE = 1024**3
PENDING = "pending.zip"
CHUNK = 1024**2
EXPORT_CHUNK_ROWS = 1000


class RestoreRejected(ValidationFailed):
    """The archive is not a restorable Parlarr backup (422; nothing is staged)."""


class BackupResult(CamelModel):
    name: str
    size: int
    pruned: int


def is_sqlite(database_url: str) -> bool:
    return sa.make_url(database_url).get_backend_name() == "sqlite"


def database_type(database_url: str) -> str:
    return "sqlite" if is_sqlite(database_url) else "postgresql"


def _sqlite_path(database_url: str) -> Path:
    return Path(sa.make_url(database_url).database or "")


def created_at(name: str) -> datetime:
    """The UTC time encoded in a backup name."""
    match = NAME_RE.fullmatch(name)
    if match is None:
        raise ValueError(f"not a backup name: {name!r}")
    return datetime.strptime(match.group(1), "%Y%m%d_%H%M%S").replace(tzinfo=UTC)


def is_manual(name: str) -> bool:
    return name.endswith("_manual.zip")


# --- create, list, delete ---


def list_backups(config: BootstrapConfig) -> list[Path]:
    """Backup files, newest first (other files in the folder are ignored)."""
    if not config.backups_dir.is_dir():
        return []
    found = [
        path
        for path in config.backups_dir.iterdir()
        if NAME_RE.fullmatch(path.name) and path.is_file() and not path.is_symlink()
    ]
    return sorted(found, key=lambda path: created_at(path.name), reverse=True)


def backup_path(config: BootstrapConfig, name: str) -> Path:
    """The file of a stored backup; only the backup name pattern is accepted (SEC-27)."""
    if not NAME_RE.fullmatch(name):
        raise NotFound(f"backup {name!r} does not exist")
    path = config.backups_dir / name
    if not path.is_file() or path.is_symlink():
        raise NotFound(f"backup {name!r} does not exist")
    return resolve_within(path, [config.backups_dir])


def _json_default(value: object) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")


def _write_zip(target: Path, members: dict[str, bytes | Path]) -> None:
    """Write the archive next to its final name, then rename it into place (CQ-26)."""
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in members.items():
                if isinstance(content, Path):
                    archive.write(content, arcname=name)
                else:
                    archive.writestr(name, content)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _write_sqlite_backup(target: Path, manifest: bytes, db_path: Path) -> None:
    """SQLite online backup (consistent while the app keeps writing), then the zip."""
    fd, snapshot = tempfile.mkstemp(dir=target.parent, prefix=".snapshot.", suffix=".db")
    os.close(fd)
    try:
        with (
            closing(sqlite3.connect(db_path)) as source,
            closing(sqlite3.connect(snapshot)) as copy,
        ):
            source.backup(copy)
        _write_zip(target, {"manifest.json": manifest, "parlarr.db": Path(snapshot)})
    finally:
        Path(snapshot).unlink(missing_ok=True)


def _append_rows(out: TextIO, rows: list[dict[str, Any]], first: bool) -> None:
    lines = (json.dumps(row, default=_json_default, ensure_ascii=False) for row in rows)
    out.write(("\n" if first else ",\n") + ",\n".join(lines))


async def _export_postgres(folder: Path) -> dict[str, bytes | Path]:
    """Every table's rows as a JSON list in ``folder/<table>.json`` (the PostgreSQL backup
    format), read in one REPEATABLE READ transaction so the members agree with each other while
    the app keeps writing. Rows are streamed in chunks, so a large cue table never sits in
    memory whole."""
    members: dict[str, bytes | Path] = {}
    async with get_engine().connect() as connection:
        if connection.dialect.name == "postgresql":
            await connection.execution_options(isolation_level="REPEATABLE READ")
        for table_name, file_name in POSTGRES_TABLES.items():
            table = Base.metadata.tables[table_name]
            result = await connection.stream(sa.select(table).order_by(*table.primary_key))
            members[file_name] = path = folder / file_name
            with path.open("w", encoding="utf-8") as out:
                out.write("[")
                first = True
                async for chunk in result.mappings().partitions(EXPORT_CHUNK_ROWS):
                    rows = [dict(row) for row in chunk]
                    await asyncio.to_thread(_append_rows, out, rows, first)
                    first = False
                out.write("\n]\n")
    return members


async def create_backup(*, manual: bool) -> Path:
    config = load_bootstrap()
    stamp = payloads.now().astimezone(UTC).strftime("%Y%m%d_%H%M%S")
    target = config.backups_dir / f"parlarr_backup_{stamp}{'_manual' if manual else ''}.zip"
    if target.exists():
        raise Conflict("a backup was created this second; try again in a moment")
    config.backups_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "appName": APP_NAME,
        "version": __version__,
        "createdAt": payloads.now().isoformat(),
        "dbRevision": await migrate.current(get_engine()),
        "databaseType": database_type(config.database_url),
    }
    if not is_sqlite(config.database_url):
        manifest["tables"] = list(POSTGRES_TABLES)
    manifest_bytes = json.dumps(manifest, indent=2).encode()
    if is_sqlite(config.database_url):
        db_path = _sqlite_path(config.database_url)
        await asyncio.to_thread(_write_sqlite_backup, target, manifest_bytes, db_path)
    else:
        with tempfile.TemporaryDirectory(dir=config.backups_dir, prefix=".export-") as folder:
            members = {"manifest.json": manifest_bytes, **await _export_postgres(Path(folder))}
            await asyncio.to_thread(_write_zip, target, members)
    return target


def prune(config: BootstrapConfig, retention_days: int, now: datetime) -> int:
    """Delete scheduled backups older than the retention; manual backups are kept."""
    cutoff = now - timedelta(days=retention_days)
    removed = 0
    for path in list_backups(config):
        if not is_manual(path.name) and created_at(path.name) < cutoff:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


async def run(ctx: JobContext) -> BackupResult:
    """Task ``backup``: a scheduled backup (manual when started with "Run now"), then
    retention."""
    manual = isinstance(ctx.payload, TaskPayload) and ctx.payload.manual
    path = await create_backup(manual=manual)
    ctx.progress(stage="backup", stage_progress=0.9, overall=0.9, message="Backup written")
    general = get_service().get_cached(GeneralSettings)
    pruned = await asyncio.to_thread(
        prune, load_bootstrap(), general.backup_retention_days, payloads.now()
    )
    return BackupResult(name=path.name, size=path.stat().st_size, pruned=pruned)


_synced_days: int | None = None


def interval_minutes() -> int:
    """The task's default interval (start-up registration); later changes go through
    ``sync_schedule``."""
    global _synced_days
    _synced_days = get_service().get_cached(GeneralSettings).backup_interval_days
    return _synced_days * 24 * 60


async def sync_schedule() -> None:
    """Apply a changed ``general.backup_interval_days`` to the ``backup`` task (called on
    ``settings.updated`` for ``general``); other general changes leave the task alone."""
    global _synced_days
    days = get_service().get_cached(GeneralSettings).backup_interval_days
    if days == _synced_days:
        return
    async with session_scope() as session:
        row = await session.get(ScheduledTask, "backup")
    if row is not None and "backup" in scheduler.tasks():
        await scheduler.update_task("backup", interval_minutes=days * 24 * 60, enabled=row.enabled)
    _synced_days = days


# --- restore ---


def _known_revisions() -> set[str]:
    script = ScriptDirectory.from_config(migrate.alembic_config())
    return {revision.revision for revision in script.walk_revisions()}


def _check_members(
    archive: zipfile.ZipFile, allowed: frozenset[str], required: frozenset[str]
) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    names = [info.filename for info in infos]
    if len(names) != len(set(names)):
        raise RestoreRejected("the archive contains duplicate member names")
    for info in infos:
        name = info.filename
        parts = PurePosixPath(name.replace("\\", "/")).parts
        if name.startswith(("/", "\\")) or PureWindowsPath(name).drive:
            raise RestoreRejected(f"member {name!r} has an absolute path")
        if ".." in parts:
            raise RestoreRejected(f"member {name!r} leaves the archive folder")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise RestoreRejected(f"member {name!r} is a symbolic link")
        if name not in allowed:
            raise RestoreRejected(f"unexpected member {name!r}")
    missing = sorted(required - set(names))
    if missing:
        raise RestoreRejected(f"the archive lacks {', '.join(missing)}")
    return infos


def _extract(source: Path, staging: Path, config: BootstrapConfig) -> dict[str, Any]:
    """Validate ``source`` and extract it into ``staging``; returns the manifest."""
    sqlite = is_sqlite(config.database_url)
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError) as exc:
        raise RestoreRejected("the file is not a zip archive") from exc
    with archive:
        if sqlite:
            infos = _check_members(archive, SQLITE_MEMBERS, SQLITE_MEMBERS)
        else:  # the members must match the manifest's table list (checked below)
            infos = _check_members(archive, POSTGRES_MEMBERS, frozenset({"manifest.json"}))
        # Zip bombs: the declared sizes against the cap and the free space, before extracting.
        declared = sum(info.file_size for info in infos)
        free = shutil.disk_usage(config.config_dir).free - FREE_SPACE_RESERVE
        if declared > MAX_TOTAL_BYTES or declared > free:
            raise RestoreRejected(
                f"the archive unpacks to {declared} bytes, more than the 8 GB limit or the free "
                "space on the config volume"
            )
        try:
            for info in infos:
                written = 0
                with archive.open(info) as member, (staging / info.filename).open("xb") as out:
                    while chunk := member.read(CHUNK):
                        written += len(chunk)
                        if written > info.file_size:
                            raise RestoreRejected(f"member {info.filename!r} exceeds its size")
                        out.write(chunk)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as exc:
            raise RestoreRejected(f"the archive is damaged or unsupported: {exc}") from exc
    try:
        manifest = json.loads((staging / "manifest.json").read_bytes())
    except ValueError as exc:
        raise RestoreRejected("manifest.json is not valid JSON") from exc
    if not isinstance(manifest, dict) or manifest.get("appName") != APP_NAME:
        raise RestoreRejected(f"manifest.json is not a {APP_NAME} manifest")
    if manifest.get("databaseType") != database_type(config.database_url):
        raise RestoreRejected(
            f"the backup is for {manifest.get('databaseType')!r}, this instance uses "
            f"{database_type(config.database_url)!r}"
        )
    if manifest.get("dbRevision") not in _known_revisions():
        raise RestoreRejected(
            f"the backup's database revision {manifest.get('dbRevision')!r} is newer than this "
            f"{APP_NAME} version or unknown"
        )
    if sqlite:
        _check_sqlite(staging / "parlarr.db")
    else:
        _check_postgres_tables(manifest, {info.filename for info in infos})
        _check_postgres_rows(staging)
    return manifest


def _check_postgres_tables(manifest: dict[str, Any], names: set[str]) -> None:
    """A PostgreSQL backup holds one member per table its manifest lists. A backup made at an
    older revision lacks the tables added since (the restore leaves them empty); a table this
    version does not know, or a missing core table, rejects it."""
    tables = manifest.get("tables")
    if not isinstance(tables, list) or not all(isinstance(name, str) for name in tables):
        raise RestoreRejected("manifest.json does not list the backup's tables")
    if unknown := sorted(set(tables) - POSTGRES_TABLES.keys()):
        raise RestoreRejected(f"the backup has tables this version does not know: {unknown}")
    if missing := [name for name in REQUIRED_TABLES[1:] if name not in tables]:
        raise RestoreRejected(f"the backup lacks the tables {', '.join(missing)}")
    if names != {"manifest.json", *(POSTGRES_TABLES[name] for name in tables)}:
        raise RestoreRejected("the archive's members do not match the tables its manifest lists")


def _check_sqlite(path: Path) -> None:
    try:
        with closing(sqlite3.connect(path)) as db:
            result = db.execute("PRAGMA integrity_check").fetchall()
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            revision = None
            if "alembic_version" in tables:
                revision = db.execute("SELECT version_num FROM alembic_version").fetchone()
            connections = []
            if "connections" in tables:  # absent at revisions before PR-12
                connections = db.execute("SELECT kind, config FROM connections").fetchall()
    except sqlite3.DatabaseError as exc:
        raise RestoreRejected("parlarr.db is not a readable SQLite database") from exc
    if result != [("ok",)]:
        raise RestoreRejected("parlarr.db fails the SQLite integrity check")
    missing = [name for name in REQUIRED_TABLES if name not in tables]
    if missing:
        raise RestoreRejected(f"parlarr.db lacks the tables {', '.join(missing)}")
    if revision is None or revision[0] not in _known_revisions():
        raise RestoreRejected("parlarr.db has a database revision this version does not know")
    for kind, config in connections:
        try:
            data = json.loads(config)
        except TypeError, ValueError:
            raise RestoreRejected("parlarr.db has a connection whose config is not JSON") from None
        _check_connection("parlarr.db", kind, data)


def _check_connection(member: str, kind: object, config: object) -> None:
    """A restored connection must load the way ``integrations.connections`` reads every stored
    row, with no fallback: an unknown kind or an invalid config would make the Connect tab and
    every library sync fail with no way to fix it from the UI."""
    info = KINDS.get(kind) if isinstance(kind, str) else None
    if info is None:
        raise RestoreRejected(f"{member} has a connection of an unknown kind {kind!r}")
    try:
        info.model.model_validate(config)
    except ValidationError as exc:
        raise RestoreRejected(f"{member} has a {kind} connection with an invalid config") from exc


def _naive_utc(value: str) -> datetime:
    """Parse an exported timestamp the way the import stores it: the columns hold naive UTC
    (UtcDateTime). Raises ValueError or OverflowError (an aware year-1 value) on a bad one."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _value_ok(column: sa.Column[Any], value: object) -> bool:
    """Whether ``value`` from a JSON member fits ``column``, so the import cannot fail on it."""
    if value is None:
        return bool(column.nullable)
    kind = column.type.impl if isinstance(column.type, sa.TypeDecorator) else column.type
    if isinstance(kind, sa.Boolean):
        return isinstance(value, bool)
    if isinstance(kind, sa.DateTime):
        if not isinstance(value, str):
            return False
        try:
            _naive_utc(value)
        except ValueError, OverflowError:
            return False
        return True
    if isinstance(kind, sa.Float):
        return isinstance(value, int | float) and not isinstance(value, bool)
    if isinstance(kind, sa.Integer):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        return isinstance(kind, sa.BigInteger) or -(2**31) <= value < 2**31
    if isinstance(kind, sa.String):  # also Text
        if not isinstance(value, str) or (kind.length is not None and len(value) > kind.length):
            return False
        try:  # PostgreSQL text cannot hold a NUL or a lone surrogate
            value.encode()
        except UnicodeEncodeError:
            return False
        return "\x00" not in value
    return True  # a JSON column holds any value


def _check_postgres_rows(staging: Path) -> None:
    """Each JSON member must be a list of rows whose keys are columns of its table, that carry the
    primary key and every required column, and whose values fit their column types; connections
    must also load (``_check_connection``)."""
    tables = Base.metadata.tables
    for table_name, file_name in POSTGRES_TABLES.items():
        if not (staging / file_name).is_file():
            continue  # not in this backup (``_check_postgres_tables``)
        try:
            rows = json.loads((staging / file_name).read_bytes())
        except ValueError as exc:
            raise RestoreRejected(f"{file_name} is not valid JSON") from exc
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise RestoreRejected(f"{file_name} is not a list of rows")
        table = tables[table_name]
        columns = {column.name for column in table.columns}
        key = {column.name for column in table.primary_key.columns}
        required = {
            column.name
            for column in table.columns
            if not column.nullable and column.default is None and column.server_default is None
        }
        for row in rows:
            if not row.keys() <= columns or not key <= row.keys():
                raise RestoreRejected(
                    f"{file_name} has a row with unknown columns or without its primary key"
                )
            if missing := sorted(required - row.keys()):
                raise RestoreRejected(f"{file_name} has a row without {', '.join(missing)}")
            for name, value in row.items():
                if not _value_ok(table.columns[name], value):
                    raise RestoreRejected(f"{file_name} has a row with an invalid {name} value")
            if table_name == "connections":
                _check_connection(file_name, row["kind"], row["config"])


def stage_restore(source: Path, *, move: bool = False) -> None:
    """Validate ``source`` and stage it as ``restore/pending.zip`` (applied at the next start).
    Raises ``RestoreRejected``; on any failure the staging is removed and nothing is staged."""
    config = load_bootstrap()
    config.restore_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=config.restore_dir, prefix=".staging-"))
    try:
        _extract(source, staging, config)
        # mkstemp creates the file 0600 whatever the umask, and copyfile keeps that mode: the
        # archive holds every secret until the next start applies it.
        fd, tmp = tempfile.mkstemp(dir=config.restore_dir, prefix=f".{PENDING}.", suffix=".tmp")
        os.close(fd)
        try:
            if move:
                os.replace(source, tmp)
            else:
                shutil.copyfile(source, tmp)
            os.replace(tmp, config.restore_dir / PENDING)
        finally:
            Path(tmp).unlink(missing_ok=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _load_rows(path: Path) -> list[Any]:
    rows: list[Any] = json.loads(path.read_bytes())
    return rows


async def _insert_rows(connection: AsyncConnection, table: sa.Table, rows: list[Any]) -> None:
    """Insert validated JSON rows; timestamps are parsed, and consecutive rows with the same keys
    go in one executemany (a hand-edited row may omit optional columns)."""
    for row in rows:
        for name, value in row.items():
            column = table.columns[name]
            kind = column.type.impl if isinstance(column.type, sa.TypeDecorator) else column.type
            if isinstance(kind, sa.DateTime) and isinstance(value, str):
                row[name] = _naive_utc(value)
    for _, group in itertools.groupby(rows, key=lambda row: tuple(row)):
        await connection.execute(sa.insert(table), list(group))


async def _reset_sequences(connection: AsyncConnection) -> None:
    """PostgreSQL: rows inserted with explicit ids do not advance the id sequences."""
    for table in Base.metadata.sorted_tables:
        for column in table.primary_key:
            sequence = await connection.scalar(
                sa.select(sa.func.pg_get_serial_sequence(table.name, column.name))
            )
            if sequence:
                top = await connection.scalar(sa.select(sa.func.max(column)))
                await connection.execute(sa.select(sa.func.setval(sequence, (top or 0) + 1, False)))


async def _stop_restored_jobs(connection: AsyncConnection) -> None:
    """Cancel every restored job that would run again on its own: queued and running ones, and
    those paused until a budget window resets (long over when an old backup comes back). A
    restored generate job would spend money and a restored task would repeat itself; the user
    retries what should run (issue #120). Their interrupted stages and batches go back to pending,
    as crash recovery does. No job event is published, so the scheduled tasks those jobs ran for
    are marked cancelled here, or the Tasks page would show them running until their next run."""
    restartable = sa.or_(
        Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        sa.and_(
            Job.status == JobStatus.PAUSED,
            Job.pause_reason.in_([PauseReason.BUDGET_DAILY, PauseReason.BUDGET_MONTHLY]),
        ),
    )
    now = payloads.now()
    await connection.execute(
        sa.update(ScheduledTask)
        .where(ScheduledTask.last_job_id.in_(sa.select(Job.id).where(restartable)))
        .values(last_status=JobStatus.CANCELLED, last_finished_at=now)
    )
    for unit in (JobStage, JobBatch):
        await connection.execute(
            sa.update(unit)
            .where(
                unit.job_id.in_(sa.select(Job.id).where(restartable)),
                unit.status == StageStatus.RUNNING,
            )
            .values(status=StageStatus.PENDING)
        )
    await connection.execute(
        sa.update(Job)
        .where(restartable)
        .values(
            **queue.terminal_values(JobStatus.CANCELLED),
            updated_at=now,
            pause_reason=None,
            error_code=RESTORED_CODE,
            error_message=RESTORED_MESSAGE,
        )
    )


def _clear_work_dirs(root: Path) -> None:
    """Delete every ``<job id>`` work dir: they belong to the database being replaced, and a
    restored job with the same id would otherwise resume from another video's artefacts. Without
    its dir the runner runs a retried job's stages again. Other entries are left alone."""
    if root.is_dir():
        for entry in root.iterdir():
            if entry.name.isdigit() and entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)


async def _import_postgres(config: BootstrapConfig, staging: Path) -> None:
    """Replace every table with the backup's rows in one transaction: children are emptied
    first, then parents are filled first. Tables the backup lacks (added after it was made) stay
    empty."""
    engine = create_engine(config.database_url)
    try:
        await migrate.upgrade_to_head(engine)
        async with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                await connection.execute(sa.delete(table))
            for table_name, file_name in POSTGRES_TABLES.items():
                if (staging / file_name).is_file():
                    # ponytail: one table's rows in memory at a time; stream the JSON if the cue
                    # tables of very large libraries make that too big.
                    rows = await asyncio.to_thread(_load_rows, staging / file_name)
                    await _insert_rows(connection, Base.metadata.tables[table_name], rows)
            if connection.dialect.name == "postgresql":
                await _reset_sequences(connection)
            await _stop_restored_jobs(connection)
            # Last step before the commit: a failed deletion rolls the import back.
            await asyncio.to_thread(_clear_work_dirs, config.work_dir)
    finally:
        await engine.dispose()


async def _prepare_sqlite(config: BootstrapConfig, restored: Path) -> None:
    """Migrate the staged SQLite file and cancel its restartable jobs before it replaces the
    live database, so a failure here leaves the live file untouched."""
    url = sa.make_url(config.database_url).set(database=str(restored))
    engine = create_engine(url.render_as_string(hide_password=False))
    try:
        await migrate.upgrade_to_head(engine)
        async with engine.begin() as connection:
            await _stop_restored_jobs(connection)
    finally:
        await engine.dispose()


def _replace_sqlite(restored: Path, db_path: Path) -> None:
    """Copy next to the database, fsync, then swap atomically: the live file is never written to,
    so a failed copy (full disk, another filesystem) leaves it intact."""
    tmp = db_path.with_name(f".{db_path.name}.restore")
    try:
        with restored.open("rb") as source, tmp.open("wb") as target:
            shutil.copyfileobj(source, target, CHUNK)
            target.flush()
            os.fsync(target.fileno())
        for suffix in ("-wal", "-shm"):  # a stale WAL would be replayed into the restored database
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
        os.replace(tmp, db_path)
    finally:
        tmp.unlink(missing_ok=True)


def _content_fault(exc: Exception) -> bool:
    """Whether ``exc`` comes from the staged archive's content, so retrying it cannot succeed: a
    rejection, a bad value, or a database error in SQLSTATE class 22 (data exception) or 23
    (integrity violation). asyncpg reports some of those (a NUL byte) as a plain DBAPIError."""
    if isinstance(exc, RestoreRejected | ValueError | TypeError | OverflowError):
        return True
    if not isinstance(exc, sa.exc.DBAPIError):
        # SQLAlchemy wraps a value its type processor refuses (TypeError "Not a boolean value").
        orig = exc.orig if isinstance(exc, sa.exc.StatementError) else None
        return isinstance(orig, Exception) and _content_fault(orig)
    if isinstance(exc, sa.exc.DataError | sa.exc.IntegrityError):
        return True
    cause = getattr(exc.orig, "__cause__", None)
    state = getattr(exc.orig, "sqlstate", None) or getattr(cause, "sqlstate", None)
    return isinstance(state, str) and state[:2] in ("22", "23")


async def apply_staged_restore(config: BootstrapConfig) -> str | None:
    """Start-up step 2: apply ``restore/pending.zip`` before anything opens the database.

    Returns a message for the log (logging is not set up yet) and never raises; returns None when
    nothing was staged. A staged archive whose content is at fault (it no longer validates, or the
    database refuses its data) is discarded. Any other failure (an unreachable PostgreSQL, a full
    disk, a failed copy) keeps the current data and keeps the archive, so the next start retries
    it; staging another backup replaces it.
    """
    pending = config.restore_dir / PENDING
    if not pending.is_file():
        return None
    staging: Path | None = None
    try:
        staging = Path(tempfile.mkdtemp(dir=config.restore_dir, prefix=".staging-"))
        manifest = await asyncio.to_thread(_extract, pending, staging, config)
        if is_sqlite(config.database_url):
            db_path = _sqlite_path(config.database_url)
            await _prepare_sqlite(config, staging / "parlarr.db")
            # Before the swap: a failed deletion leaves the live database in place.
            await asyncio.to_thread(_clear_work_dirs, config.work_dir)
            await asyncio.to_thread(_replace_sqlite, staging / "parlarr.db", db_path)
        else:
            await _import_postgres(config, staging)
    except Exception as exc:
        if not _content_fault(exc):
            return (
                f"could not apply the staged restore, kept the current data and {pending.name} "
                f"to retry at the next start: {exc!r}"
            )
        pending.unlink(missing_ok=True)
        reason = exc.message if isinstance(exc, RestoreRejected) else repr(exc)
        return f"discarded the staged restore: {reason}"
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    pending.unlink(missing_ok=True)
    created, version = manifest.get("createdAt"), manifest.get("version")
    return f"restored the backup created {created} by version {version}"
