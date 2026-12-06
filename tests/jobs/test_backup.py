"""Backups and staged restores (01-architecture.md section 11, PR-15 acceptance 1, 2 and 9,
SEC-60). The HTTP layer is covered by tests/api/test_backups.py."""

import io
import json
import os
import sqlite3
import stat
import struct
import warnings
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from parlarr import APP_NAME
from parlarr.api import auth
from parlarr.core.config import load_bootstrap
from parlarr.core.errors import Conflict
from parlarr.db import migrate
from parlarr.db.models.core import AppState, SettingsRow, User
from parlarr.db.models.jobs import Job, JobBatch, JobStage, ScheduledTask, UsageLedger
from parlarr.db.models.library import Connection
from parlarr.db.models.pipeline import CueRow, CueSet, GeneratedFile
from parlarr.db.session import get_engine, session_scope
from parlarr.jobs import maintenance, queue, scheduler
from parlarr.jobs.maintenance import backup
from parlarr.jobs.payloads import JobType, RequestedBy, TaskPayload
from tests.plugins.app import complete_setup, make_client, running_app
from tests.plugins.jobs import Clock, JobRunner, make_job, put_settings, wait_status

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _backup_format(request: pytest.FixtureRequest) -> None:
    """The database-backed tests use the SQLite backup format, except those named
    ``*postgres*``, which need PostgreSQL (``make test-postgres``)."""
    if "db_url" not in request.fixturenames:
        return
    sqlite = str(request.getfixturevalue("db_url")).startswith("sqlite")
    if sqlite == ("postgres" in request.function.__name__):
        pytest.skip("this test is for the other database's backup format")


def manifest(**overrides: object) -> bytes:
    data = {
        "appName": APP_NAME,
        "version": "0.1.0",
        "createdAt": "2026-03-10T12:00:00+00:00",
        "dbRevision": migrate.head(),
        "databaseType": "sqlite",
    }
    return json.dumps({**data, **overrides}).encode()


def sqlite_db(
    path: Path,
    *,
    tables: tuple[str, ...] = ("app_state", "users", "jobs"),
    revision: str | None = None,
) -> bytes:
    """A small SQLite file with alembic_version (head by default) and the given tables."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        db.execute("INSERT INTO alembic_version VALUES (?)", (revision or migrate.head(),))
        for table in tables:
            db.execute(f"CREATE TABLE {table} (id INTEGER)")
        db.commit()
    return path.read_bytes()


def write_zip(path: Path, members: dict[str, bytes], *, symlink: str | None = None) -> Path:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # duplicate names on purpose
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(zipfile.ZipInfo(name), data)
            if symlink is not None:
                info = zipfile.ZipInfo(symlink)
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, "/etc/passwd")
    return path


def valid_members(tmp_path: Path) -> dict[str, bytes]:
    return {"manifest.json": manifest(), "parlarr.db": sqlite_db(tmp_path / "ok.db")}


def nothing_staged() -> bool:
    restore_dir = load_bootstrap().restore_dir
    return not restore_dir.exists() or not any(restore_dir.iterdir())


async def test_backup_zip_holds_manifest_and_a_consistent_db(job_db: None, clock: Clock) -> None:
    """Acceptance 1 (format): manifest.json + parlarr.db (online-backup snapshot)."""
    async with session_scope() as session:
        session.add(AppState(key="marker", value="before the backup"))
    path = await backup.create_backup(manual=True)
    assert path.name == "parlarr_backup_20260310_120000_manual.zip"
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == ["manifest.json", "parlarr.db"]
        meta = json.loads(archive.read("manifest.json"))
        archive.extract("parlarr.db", path.parent / "check")
    assert meta["appName"] == APP_NAME and meta["databaseType"] == "sqlite"
    assert meta["dbRevision"] == migrate.head()
    with closing(sqlite3.connect(path.parent / "check" / "parlarr.db")) as db:
        assert db.execute("SELECT value FROM app_state WHERE key='marker'").fetchone() == (
            "before the backup",
        )
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".")]  # no temp files left
    with pytest.raises(Conflict):
        await backup.create_backup(manual=True)  # same second


async def test_backup_task_prunes_old_scheduled_backups_only(
    job_runner: JobRunner, clock: Clock
) -> None:
    await put_settings("general", backupRetentionDays=7)
    backups_dir = load_bootstrap().backups_dir
    backups_dir.mkdir(parents=True, exist_ok=True)
    old = [
        "parlarr_backup_20260301_120000.zip",  # 9 days: pruned
        "parlarr_backup_20260301_120000_manual.zip",  # manual: kept
        "parlarr_backup_20260305_120000.zip",  # 5 days: kept
    ]
    for name in old:
        (backups_dir / name).write_bytes(b"x")
    (backups_dir / "notes.txt").write_text("not a backup")
    maintenance.register()
    ref = await queue.enqueue(
        JobType.BACKUP, TaskPayload(), title="Backup", requested_by=RequestedBy.SCHEDULE
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.result is not None
    assert (job.result["name"], job.result["pruned"]) == ("parlarr_backup_20260310_120000.zip", 1)
    assert sorted(p.name for p in backups_dir.iterdir()) == [
        "notes.txt",
        "parlarr_backup_20260301_120000_manual.zip",
        "parlarr_backup_20260305_120000.zip",
        "parlarr_backup_20260310_120000.zip",
    ]


async def test_backup_interval_follows_the_general_setting(job_db: None) -> None:
    await put_settings("general", backupIntervalDays=3)
    maintenance.register()
    await scheduler.ensure_rows()
    async with session_scope() as session:
        row = await session.get(ScheduledTask, "backup")
    assert row is not None and row.interval_minutes == 3 * 24 * 60
    await put_settings("general", backupIntervalDays=5)
    await backup.sync_schedule()
    async with session_scope() as session:
        row = await session.get(ScheduledTask, "backup")
    assert row is not None and row.interval_minutes == 5 * 24 * 60


async def test_stage_and_apply_round_trip_restores_the_database(job_db: None) -> None:
    """Acceptance 1: a staged backup replaces the database at the next start."""
    async with session_scope() as session:
        session.add(AppState(key="marker", value="old"))
    path = await backup.create_backup(manual=False)
    async with session_scope() as session:
        (await session.get(AppState, "marker")).value = "new"  # type: ignore[union-attr]
    backup.stage_restore(path)
    config = load_bootstrap()
    assert (config.restore_dir / backup.PENDING).is_file()
    assert path.is_file()  # the stored backup stays
    await get_engine().dispose()
    db_path = config.config_dir / "parlarr.db"
    Path(f"{db_path}-wal").write_bytes(b"stale")  # must not be replayed into the restored file
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("restored the backup")
    assert not (config.restore_dir / backup.PENDING).exists()
    assert not Path(f"{db_path}-wal").exists()
    async with session_scope() as session:
        assert (
            await session.scalar(sa.select(AppState.value).where(AppState.key == "marker"))
        ) == ("old")
    assert await backup.apply_staged_restore(config) is None  # nothing staged


async def test_staged_restore_is_0600_under_umask_022(job_db: None) -> None:
    """Issue #96: the staged archive holds every secret, so it is 0600 whatever the umask, even
    when the stored backup it is copied from is readable by others."""
    path = await backup.create_backup(manual=False)
    path.chmod(0o644)
    previous = os.umask(0o022)
    try:
        backup.stage_restore(path)
    finally:
        os.umask(previous)
    pending = load_bootstrap().restore_dir / backup.PENDING
    assert stat.S_IMODE(pending.stat().st_mode) == 0o600
    assert [p.name for p in pending.parent.iterdir()] == [backup.PENDING]  # no temp file left


@pytest.mark.parametrize(
    ("members", "symlink", "reason"),
    [
        ({"../evil": b"x"}, None, "leaves the archive folder"),
        ({"/etc/cron.d/evil": b"x"}, None, "absolute path"),
        ({"C:/evil": b"x"}, None, "absolute path"),
        ({}, "parlarr.db.link", "symbolic link"),
        ({"notes.txt": b"x"}, None, "unexpected member"),
        ({"settings.json": b"[]"}, None, "unexpected member"),  # PostgreSQL member in SQLite
    ],
)
async def test_zip_slip_and_unknown_members_are_rejected_and_nothing_is_staged(
    job_db: None, tmp_path: Path, members: dict[str, bytes], symlink: str | None, reason: str
) -> None:
    """Acceptance 2."""
    source = write_zip(
        tmp_path / "crafted.zip", {**valid_members(tmp_path), **members}, symlink=symlink
    )
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup.stage_restore(source)
    assert nothing_staged()


async def test_duplicate_members_missing_members_and_non_zip_are_rejected(
    job_db: None, tmp_path: Path
) -> None:
    good = valid_members(tmp_path)
    duplicate = tmp_path / "duplicate.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(duplicate, "w") as archive:
            for name, data in [*good.items(), ("parlarr.db", b"second")]:
                archive.writestr(name, data)
    cases = {
        duplicate: "duplicate member",
        write_zip(tmp_path / "missing.zip", {"manifest.json": manifest()}): "lacks parlarr.db",
        tmp_path / "plain.zip": "not a zip archive",
    }
    (tmp_path / "plain.zip").write_text("just text")
    for source, reason in cases.items():
        with pytest.raises(backup.RestoreRejected, match=reason):
            backup.stage_restore(source)
    assert nothing_staged()


@pytest.mark.parametrize(
    ("meta", "reason"),
    [
        (manifest(dbRevision="pr99_from_the_future"), "newer than this"),
        (manifest(appName="Sonarr"), "not a Parlarr manifest"),
        (manifest(databaseType="postgresql"), "backup is for 'postgresql'"),
        (b"{not json", "not valid JSON"),
    ],
)
async def test_manifest_is_checked(job_db: None, tmp_path: Path, meta: bytes, reason: str) -> None:
    source = write_zip(tmp_path / "b.zip", {**valid_members(tmp_path), "manifest.json": meta})
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup.stage_restore(source)
    assert nothing_staged()


async def test_zip_bomb_declared_size_over_the_cap_or_free_space_is_rejected(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 9: the declared sizes are summed before anything is extracted."""
    source = write_zip(tmp_path / "bomb.zip", valid_members(tmp_path))
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(backup.RestoreRejected, match="8 GB limit or the free space"):
        backup.stage_restore(source)
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 8 * 1024**3)

    class Usage:
        free = backup.FREE_SPACE_RESERVE + 100  # 100 bytes above the 1 GB reserve

    monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: Usage)
    with pytest.raises(backup.RestoreRejected, match="8 GB limit or the free space"):
        backup.stage_restore(source)
    assert nothing_staged()


def shrink_declared_size(path: Path, member: str, size: int) -> None:
    """Rewrite the uncompressed size of ``member`` in the central directory."""
    data = bytearray(path.read_bytes())
    offset = data.find(b"PK\x01\x02")
    while offset != -1:
        name_length = struct.unpack_from("<H", data, offset + 28)[0]
        name = data[offset + 46 : offset + 46 + name_length].decode()
        if name == member:
            struct.pack_into("<I", data, offset + 24, size)
        offset = data.find(b"PK\x01\x02", offset + 46)
    path.write_bytes(bytes(data))


async def test_member_larger_than_declared_aborts_extraction_and_removes_staging(
    job_db: None, tmp_path: Path
) -> None:
    """Acceptance 9: the bytes actually written are counted while extracting."""
    source = write_zip(tmp_path / "liar.zip", valid_members(tmp_path))
    shrink_declared_size(source, "parlarr.db", 16)
    with pytest.raises(backup.RestoreRejected, match=r"damaged|exceeds its size"):
        backup.stage_restore(source)
    assert nothing_staged()


def broken_index_db(path: Path) -> bytes:
    """A database whose index misses a row: PRAGMA integrity_check reports it."""
    sqlite_db(path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "CREATE TABLE t (a INTEGER); CREATE INDEX i ON t (a); INSERT INTO t VALUES (1);"
        )
        row = db.execute("SELECT * FROM sqlite_master WHERE name = 'i'").fetchone()
        db.execute("PRAGMA writable_schema = ON")
        db.execute("DELETE FROM sqlite_master WHERE name = 'i'")
        db.commit()
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO t VALUES (2)")  # not added to the forgotten index
        db.execute("PRAGMA writable_schema = ON")
        db.execute("INSERT INTO sqlite_master VALUES (?, ?, ?, ?, ?)", row)
        db.commit()
    return path.read_bytes()


@pytest.mark.parametrize(
    ("make_db", "reason"),
    [
        (lambda p: b"definitely not sqlite" * 100, "not a readable SQLite database"),
        (broken_index_db, "integrity check"),
        (lambda p: sqlite_db(p, tables=("app_state",)), "lacks the tables users"),
        (lambda p: sqlite_db(p, tables=("users",)), "lacks the tables app_state"),
        (lambda p: sqlite_db(p, tables=("app_state", "users")), "lacks the tables jobs"),
        (lambda p: sqlite_db(p, revision="pr99_future"), "revision this version does not know"),
    ],
)
async def test_restored_db_must_pass_integrity_check_and_have_the_core_tables(
    job_db: None, tmp_path: Path, make_db: object, reason: str
) -> None:
    """Acceptance 9 (SEC-60)."""
    db_bytes = make_db(tmp_path / "candidate.db")  # type: ignore[operator]
    source = write_zip(tmp_path / "b.zip", {"manifest.json": manifest(), "parlarr.db": db_bytes})
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup.stage_restore(source)
    assert nothing_staged()


async def test_db_without_alembic_version_is_rejected(job_db: None, tmp_path: Path) -> None:
    path = tmp_path / "noversion.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE app_state (k TEXT); CREATE TABLE users (id INTEGER);")
    source = write_zip(
        tmp_path / "b.zip", {"manifest.json": manifest(), "parlarr.db": path.read_bytes()}
    )
    with pytest.raises(backup.RestoreRejected, match="lacks the tables alembic_version"):
        backup.stage_restore(source)


async def test_a_staged_archive_that_no_longer_validates_is_discarded(job_db: None) -> None:
    config = load_bootstrap()
    config.restore_dir.mkdir(parents=True, exist_ok=True)
    (config.restore_dir / backup.PENDING).write_text("tampered")
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("discarded the staged restore")
    assert not (config.restore_dir / backup.PENDING).exists()


@pytest.mark.postgres
async def test_postgres_backup_exports_json_and_restore_imports_it(
    job_db: None, clock: Clock
) -> None:
    """PostgreSQL: one JSON member per table instead of the DB file."""
    await put_settings("general", instanceName="Before")
    async with session_scope() as session:
        session.add(AppState(key="api_key", value="a" * 32))
    path = await backup.create_backup(manual=True)
    with zipfile.ZipFile(path) as archive:
        assert set(archive.namelist()) == backup.POSTGRES_MEMBERS
        meta = json.loads(archive.read("manifest.json"))
        assert meta["databaseType"] == "postgresql"
        assert meta["tables"] == list(backup.POSTGRES_TABLES)
    await put_settings("general", instanceName="After")
    async with session_scope() as session:
        (await session.get(AppState, "api_key")).value = "b" * 32  # type: ignore[union-attr]
    backup.stage_restore(path)
    message = await backup.apply_staged_restore(load_bootstrap())
    assert message is not None and message.startswith("restored"), message
    async with session_scope() as session:
        assert (await session.get(AppState, "api_key")).value == "a" * 32  # type: ignore[union-attr]
        general = await session.get(SettingsRow, "general")
    assert general is not None and general.data["instance_name"] == "Before"


async def test_prune_ignores_recent_and_manual(
    tmp_path: Path, config_dir: Path, clock: Clock
) -> None:
    config = load_bootstrap()
    config.backups_dir.mkdir(parents=True)
    stamp = (clock.now - timedelta(days=30)).strftime("%Y%m%d_%H%M%S")
    (config.backups_dir / f"parlarr_backup_{stamp}.zip").write_bytes(b"x")
    (config.backups_dir / f"parlarr_backup_{stamp}_manual.zip").write_bytes(b"x")
    assert backup.prune(config, 28, clock.now) == 1
    assert [p.name for p in backup.list_backups(config)] == [f"parlarr_backup_{stamp}_manual.zip"]


async def test_byte_counter_aborts_a_member_that_streams_past_its_declared_size(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counter does not rely on zipfile stopping at the declared size."""
    source = write_zip(tmp_path / "b.zip", valid_members(tmp_path))
    real_open = zipfile.ZipFile.open

    def endless(self: zipfile.ZipFile, name: Any, *args: Any, **kwargs: Any) -> Any:
        if getattr(name, "filename", name) != "parlarr.db":
            return real_open(self, name, *args, **kwargs)
        return io.BytesIO(b"x" * (backup.CHUNK * 3))

    monkeypatch.setattr(zipfile.ZipFile, "open", endless)
    with pytest.raises(backup.RestoreRejected, match="exceeds its size"):
        backup.stage_restore(source)
    assert nothing_staged()


def test_helpers_reject_foreign_names_and_values(config_dir: Path) -> None:
    with pytest.raises(ValueError, match="not a backup name"):
        backup.created_at("parlarr.db")
    assert backup.list_backups(load_bootstrap()) == []  # no backups folder yet
    with pytest.raises(TypeError):
        backup._json_default(object())


async def test_a_failed_apply_keeps_the_staged_archive_and_the_current_database(
    job_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy that fails half-way (full disk, another filesystem) leaves the live database
    untouched and keeps restore/pending.zip, so the next start retries."""
    async with session_scope() as session:
        session.add(AppState(key="marker", value="old"))
    path = await backup.create_backup(manual=False)
    async with session_scope() as session:
        (await session.get(AppState, "marker")).value = "new"  # type: ignore[union-attr]
    backup.stage_restore(path)
    await get_engine().dispose()
    config = load_bootstrap()
    db_path = config.config_dir / "parlarr.db"
    before = db_path.read_bytes()

    def failing_copy(source: Any, target: Any, length: int = 0) -> None:
        target.write(source.read(100))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup.shutil, "copyfileobj", failing_copy)
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("could not apply the staged restore")
    assert (config.restore_dir / backup.PENDING).is_file()
    assert db_path.read_bytes() == before
    assert list(db_path.parent.glob(".parlarr.db*")) == []
    monkeypatch.undo()
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("restored the backup")
    async with session_scope() as session:
        assert (await session.get(AppState, "marker")).value == "old"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("member", "data", "reason"),
    [
        ("settings.json", b"not json", "not valid JSON"),
        ("settings.json", b"{}", "not a list of rows"),
        ("app_state.json", b"[1]", "not a list of rows"),
        ("settings.json", b'[{"section": "general", "bogus": 1}]', "unknown columns"),
        ("app_state.json", b'[{"value": "x"}]', "without its primary key"),
        ("app_state.json", b'[{"key": ["x"], "value": "x"}]', "invalid key value"),
        ("app_state.json", b'[{"key": true, "value": "x"}]', "invalid key value"),
        ("app_state.json", b'[{"key": null, "value": "x"}]', "invalid key value"),
        ("app_state.json", b'[{"key": "x", "value": 1}]', "invalid value value"),
        ("app_state.json", b'[{"key": "x"}]', "without value"),
        ("app_state.json", b'[{"key": "x", "value": "a\\u0000b"}]', "invalid value value"),
        ("app_state.json", b'[{"key": "x", "value": "\\ud800"}]', "invalid value value"),
        (
            "settings.json",
            b'[{"section": "general", "updated_at": "0001-01-01T00:00:00+14:00", "data": {}}]',
            "invalid updated_at value",
        ),
        ("app_state.json", b'[{"key": "' + b"x" * 65 + b'", "value": "x"}]', "invalid key value"),
        (
            "settings.json",
            b'[{"section": "general", "updated_at": "garbage", "data": {}}]',
            "invalid updated_at value",
        ),
        ("settings.json", b'[{"section": "general", "updated_at": 5, "data": {}}]', "updated_at"),
        ("settings.json", b'[{"section": "general", "data": null}]', "invalid data value"),
        ("connections.json", b'[{"id": 1}]', "row without config, kind, name"),
        (
            "connections.json",
            b'[{"id": 1, "kind": "sonarr", "name": "s", "enabled": "yes", "config": {}}]',
            "invalid enabled value",
        ),
        (
            "connections.json",
            b'[{"id": 1, "kind": "nope", "name": "s", "config": {}}]',
            "unknown kind 'nope'",
        ),
        (
            "connections.json",
            b'[{"id": 1, "kind": "sonarr", "name": "s", "config": {"apiKey": "k"}}]',
            "sonarr connection with an invalid config",
        ),
    ],
)
def test_postgres_json_members_are_checked(
    tmp_path: Path, member: str, data: bytes, reason: str
) -> None:
    for name in ("settings.json", "app_state.json", "connections.json"):
        (tmp_path / name).write_bytes(data if name == member else b"[]")
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup._check_postgres_rows(tmp_path)


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        self.sqlstate = sqlstate


@pytest.mark.parametrize(
    ("exc", "discard"),
    [
        (OverflowError("date value out of range"), True),
        (sa.exc.DBAPIError("insert", None, _PgError("22021"), True), True),  # NUL in text
        (sa.exc.DBAPIError("insert", None, _PgError("23505"), True), True),
        (sa.exc.DBAPIError("connect", None, _PgError("08006"), True), False),
        (sa.exc.DBAPIError("insert", None, Exception(), True), False),
        (OSError(28, "No space left on device"), False),
        # A value the column type's processor refuses (enabled="yes" on PostgreSQL).
        (sa.exc.StatementError("bad", "insert", None, TypeError("Not a boolean value")), True),
        (sa.exc.StatementError("io", "insert", None, OSError(5, "I/O error")), False),
    ],
)
def test_only_content_faults_discard_the_staged_archive(exc: Exception, discard: bool) -> None:
    assert backup._content_fault(exc) is discard


def test_integer_values_must_be_ints_in_range() -> None:
    column = sa.Column("id", sa.Integer, primary_key=True)
    assert backup._value_ok(column, 1)
    assert not backup._value_ok(column, True)  # a bool passes isinstance(int)
    assert not backup._value_ok(column, "1")
    assert not backup._value_ok(column, 2**31)
    assert backup._value_ok(sa.Column("n", sa.BigInteger), 2**31)


def test_postgres_json_members_accept_valid_rows(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_bytes(
        b'[{"section": "general", "updated_at": "2026-03-10T12:00:00+00:00", "data": {"a": 1}}]'
    )
    (tmp_path / "app_state.json").write_bytes(b'[{"key": "k", "value": "v", "updated_at": null}]')
    (tmp_path / "connections.json").write_bytes(
        b'[{"id": 1, "kind": "sonarr", "name": "s", "enabled": false,'
        b' "config": {"baseUrl": "http://sonarr:8989"}}]'
    )
    with pytest.raises(backup.RestoreRejected, match="invalid updated_at value"):
        backup._check_postgres_rows(tmp_path)  # app_state.updated_at is not nullable
    (tmp_path / "app_state.json").write_bytes(b'[{"key": "k", "value": "v"}]')
    backup._check_postgres_rows(tmp_path)


def sqlite_db_with_connection(path: Path, kind: str, config: str) -> bytes:
    sqlite_db(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE connections (kind TEXT, config TEXT)")
        db.execute("INSERT INTO connections VALUES (?, ?)", (kind, config))
        db.commit()
    return path.read_bytes()


@pytest.mark.parametrize(
    ("kind", "config", "reason"),
    [
        ("nope", "{}", "unknown kind 'nope'"),
        ("radarr", '{"apiKey": "k"}', "radarr connection with an invalid config"),
        ("radarr", "not json", "config is not JSON"),
        ("radarr", '{"baseUrl": "http://radarr:7878"}', None),
    ],
)
async def test_restored_db_connections_must_load(
    job_db: None, tmp_path: Path, kind: str, config: str, reason: str | None
) -> None:
    """A connection the Connect tab could not read is rejected before it is staged."""
    db_bytes = sqlite_db_with_connection(tmp_path / "candidate.db", kind, config)
    source = write_zip(tmp_path / "b.zip", {"manifest.json": manifest(), "parlarr.db": db_bytes})
    if reason is None:
        backup.stage_restore(source)
        assert not nothing_staged()
        return
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup.stage_restore(source)
    assert nothing_staged()


async def test_an_environmental_failure_while_extracting_keeps_the_staged_archive(
    job_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An OSError during start-up extraction (EIO, a failing disk_usage) is reported, not raised,
    and pending.zip stays for the next start."""
    path = await backup.create_backup(manual=False)
    backup.stage_restore(path)
    config = load_bootstrap()

    def failing_disk_usage(path: Any) -> Any:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(backup.shutil, "disk_usage", failing_disk_usage)
    for _ in range(2):
        message = await backup.apply_staged_restore(config)
        assert message is not None and message.startswith("could not apply the staged restore")
        assert (config.restore_dir / backup.PENDING).is_file()
    assert [p.name for p in config.restore_dir.iterdir()] == [backup.PENDING]


async def test_a_data_error_while_applying_discards_the_staged_archive(
    job_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error caused by the archive's content would fail at every start: it is discarded."""
    path = await backup.create_backup(manual=False)
    backup.stage_restore(path)
    config = load_bootstrap()

    def bad_data(*args: Any) -> None:
        raise ValueError("Invalid isoformat string")

    monkeypatch.setattr(backup, "_replace_sqlite", bad_data)
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("discarded the staged restore: ValueError")
    assert nothing_staged()


@pytest.mark.postgres
async def test_postgres_restore_rejects_a_damaged_json_member_and_discards_it(
    job_db: None, tmp_path: Path
) -> None:
    path = await backup.create_backup(manual=True)
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    source = write_zip(tmp_path / "b.zip", {**members, "settings.json": b"not json"})
    with pytest.raises(backup.RestoreRejected, match=r"settings\.json is not valid JSON"):
        backup.stage_restore(source)
    assert nothing_staged()
    config = load_bootstrap()
    (config.restore_dir / backup.PENDING).write_bytes(source.read_bytes())  # staged by hand
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("discarded the staged restore")
    assert not (config.restore_dir / backup.PENDING).exists()


@pytest.mark.postgres
async def test_postgres_refusing_a_value_discards_the_staged_archive(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A value the checks would reject but that reached pending.zip anyway (staged by an older
    version): PostgreSQL refuses the NUL with a plain DBAPIError in SQLSTATE class 22."""
    path = await backup.create_backup(manual=True)
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    bad = b'[{"key": "x", "value": "a\\u0000b", "updated_at": "2026-03-10T12:00:00"}]'
    source = write_zip(tmp_path / "b.zip", {**members, "app_state.json": bad})
    config = load_bootstrap()
    config.restore_dir.mkdir(parents=True, exist_ok=True)
    (config.restore_dir / backup.PENDING).write_bytes(source.read_bytes())
    await get_engine().dispose()
    monkeypatch.setattr(backup, "_check_postgres_rows", lambda staging: None)
    message = await backup.apply_staged_restore(config)
    assert message is not None and message.startswith("discarded the staged restore: DBAPIError")
    assert not (config.restore_dir / backup.PENDING).exists()


async def _import_replaces_every_table_and_resets_ids(tmp_path: Path) -> None:
    """Rows added after the backup go, changed and deleted rows come back, and new ids continue
    after the restored ones (the PostgreSQL sequences are reset)."""
    connections = Connection.__table__
    async with get_engine().begin() as connection:
        await connection.execute(
            sa.insert(connections),
            [{"id": i, "name": n, "kind": "k", "config": {}} for i, n in ((1, "a"), (2, "b"))],
        )
    staging = await _export(tmp_path)
    async with get_engine().begin() as connection:
        await connection.execute(
            sa.update(connections).where(connections.c.id == 1).values(name="x")
        )
        await connection.execute(sa.delete(connections).where(connections.c.id == 2))
        await connection.execute(sa.insert(connections).values(id=7, name="c", kind="k", config={}))
    await _import(staging)
    async with get_engine().begin() as connection:
        rows = (
            await connection.execute(sa.select(connections.c.id, connections.c.name).order_by("id"))
        ).all()
        assert [tuple(row) for row in rows] == [(1, "a"), (2, "b")]
        result = await connection.execute(
            sa.insert(connections).values(name="d", kind="k", config={})
        )
        assert result.inserted_primary_key == (3,)


async def _export(tmp_path: Path) -> Path:
    staging = tmp_path / "staging"
    staging.mkdir()
    await backup._export_postgres(staging)
    return staging


async def _import(staging: Path) -> None:
    await get_engine().dispose()
    await backup._import_postgres(load_bootstrap(), staging)


async def test_json_import_replaces_every_table(job_db: None, tmp_path: Path) -> None:
    await _import_replaces_every_table_and_resets_ids(tmp_path)


@pytest.mark.postgres
async def test_postgres_import_replaces_every_table_and_resets_sequences(
    job_db: None, tmp_path: Path
) -> None:
    await _import_replaces_every_table_and_resets_ids(tmp_path)


# --- issue #120: complete PostgreSQL backups; restored jobs never run again on their own ---

FUTURE = datetime(2100, 1, 1, tzinfo=UTC)
VIDEO = "/media/Invented Show/S01E01.mkv"
RESTARTABLE = ("queued", "running", "budget_paused")
GENERATE: dict[str, Any] = {"type": "generate", "lane": "media", "payload": {"video_path": VIDEO}}


async def test_json_format_covers_every_table_of_the_migrated_schema(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fails when a table is added without reaching the PostgreSQL backup format."""
    monkeypatch.setattr(backup, "EXPORT_CHUNK_ROWS", 2)  # several chunks per table
    async with get_engine().connect() as connection:
        names = await connection.run_sync(lambda sync: set(sa.inspect(sync).get_table_names()))
    tables = names - {"alembic_version"}
    assert set(backup.POSTGRES_TABLES) == tables
    assert {"manifest.json", *(f"{name}.json" for name in tables)} == backup.POSTGRES_MEMBERS
    assert {"users", "generated_files", "jobs", "cue_sets", "cues"} <= tables
    members = await backup._export_postgres(tmp_path)
    assert set(members) == set(backup.POSTGRES_TABLES.values())
    assert json.loads((tmp_path / "jobs.json").read_bytes()) == []
    async with session_scope() as session:
        session.add_all(AppState(key=f"k{n}", value="v") for n in range(3))
    await backup._export_postgres(tmp_path)  # a table of several rows is one JSON list
    assert len(json.loads((tmp_path / "app_state.json").read_bytes())) == 3


async def _seed_jobs_and_outputs() -> dict[str, int]:
    """One job per state that matters, and the rows the old PostgreSQL format left out (output
    registry, cue set and cues, cost ledger). All content is invented."""
    jobs = {
        "queued": await make_job("queued", **GENERATE, not_before=FUTURE, active_key="q" * 64),
        "running": await make_job("running", type="backup", active_key="r" * 64),
        "user_paused": await make_job("paused", pause_reason="user", active_key="u" * 64),
        "budget_paused": await make_job(
            "paused", pause_reason="budget_daily", not_before=FUTURE, active_key="b" * 64
        ),
        "completed": await make_job("completed", **GENERATE),
    }
    ids = {name: job.id for name, job in jobs.items()}
    async with session_scope() as session:
        session.add(JobStage(job_id=ids["running"], stage="backup", position=0, status="running"))
        session.add(
            JobBatch(
                job_id=ids["running"],
                stage="backup",
                batch_index=0,
                status="running",
                first_item=0,
                last_item=9,
            )
        )
        cue_set = CueSet(
            video_path=VIDEO,
            language="fr",
            job_id=ids["completed"],
            source_kind="embedded",
            source_detail={},
            cue_count=1,
            is_current=True,
        )
        session.add(cue_set)
        await session.flush()
        session.add(
            CueRow(cue_set_id=cue_set.id, idx=0, start_ms=0, end_ms=900, data={"text": "Salut"})
        )
        session.add(
            GeneratedFile(
                path="/media/Invented Show/S01E01.fr.ass",
                video_path=VIDEO,
                language="fr",
                kind="ass",
                layout="inline",
                sha256="0" * 64,
                size=10,
                video_size=100,
                video_mtime_ns=1,
                job_id=ids["completed"],
                cue_set_id=cue_set.id,
            )
        )
        session.add(
            UsageLedger(
                job_id=ids["completed"], task="translate", provider="openai", model="invented"
            )
        )
    return ids


async def _vandalise(username: str) -> None:
    """What happens between the backup and the restore: a different login, lost outputs."""
    async with session_scope() as session:
        await session.execute(sa.update(User).values(username="intruder"))
        await session.execute(sa.delete(GeneratedFile))
        await session.execute(sa.delete(CueSet))
        await session.execute(sa.delete(UsageLedger))
        await session.execute(sa.delete(Job))
    async with session_scope() as session:
        assert await session.scalar(sa.select(User).where(User.username == username)) is None


async def _assert_restored(ids: dict[str, int], username: str) -> None:
    async with session_scope() as session:
        assert await session.scalar(sa.select(User.username)) == username
        output = await session.scalar(sa.select(GeneratedFile))
        assert output is not None and output.job_id == ids["completed"]
        assert output.cue_set_id is not None
        assert await session.scalar(sa.select(sa.func.count()).select_from(CueRow)) == 1
        assert await session.scalar(sa.select(UsageLedger.job_id)) == ids["completed"]
        jobs = {name: await session.get(Job, job_id) for name, job_id in ids.items()}
        units = [
            *await session.scalars(sa.select(JobStage.status)),
            *await session.scalars(sa.select(JobBatch.status)),
        ]
    for name in RESTARTABLE:
        job = jobs[name]
        assert job is not None
        assert (job.status, job.error_code, job.active_key) == ("cancelled", "restored", None)
        assert job.error_message == backup.RESTORED_MESSAGE
        assert job.finished_at is not None and job.pause_reason is None
    assert jobs["user_paused"] is not None and jobs["user_paused"].status == "paused"
    assert jobs["completed"] is not None and jobs["completed"].status == "completed"
    assert units == ["pending", "pending"]  # the interrupted stage and batch, as crash recovery


async def _seed_tasks(ids: dict[str, int]) -> None:
    """The backup task was running when the backup was made (it always is); another task's last
    run had finished."""
    async with session_scope() as session:
        await session.execute(sa.delete(ScheduledTask))
        session.add(
            ScheduledTask(
                name="backup",
                interval_minutes=60,
                last_status="running",
                last_job_id=ids["running"],
                last_started_at=FUTURE,
            )
        )
        session.add(
            ScheduledTask(
                name="cleanup",
                interval_minutes=60,
                last_status="completed",
                last_job_id=ids["completed"],
                last_finished_at=FUTURE,
            )
        )


def _keep_work_dirs(ids: dict[str, int]) -> Path:
    """Work dirs the replaced database kept, with the restored jobs' ids (another video's
    artefacts), and an entry that is not a job's."""
    root = load_bootstrap().work_dir
    for job_id in ids.values():
        (root / str(job_id)).mkdir(parents=True, exist_ok=True)
        (root / str(job_id) / "audio.flac").write_bytes(b"invented")
    (root / "notes").mkdir(exist_ok=True)
    return root


async def _assert_tasks_and_work_dirs(root: Path) -> None:
    async with session_scope() as session:
        tasks = {t.name: t for t in await session.scalars(sa.select(ScheduledTask))}
    assert tasks["backup"].last_status == "cancelled"  # its job was stopped without an event
    assert tasks["backup"].last_finished_at is not None
    assert (tasks["cleanup"].last_status, tasks["cleanup"].last_finished_at) == (
        "completed",
        FUTURE,
    )
    assert sorted(p.name for p in root.iterdir()) == ["notes"]


async def test_json_format_restores_every_table_and_stops_restartable_jobs(
    job_db: None, tmp_path: Path
) -> None:
    """The PostgreSQL format's export and start-up import, on SQLite."""
    async with session_scope() as session:
        session.add(User(username="admin", password_hash="invented-hash"))
    ids = await _seed_jobs_and_outputs()
    await _seed_tasks(ids)
    staging = await _export(tmp_path)
    await _vandalise("admin")
    root = _keep_work_dirs(ids)
    await _import(staging)
    await _assert_restored(ids, "admin")
    await _assert_tasks_and_work_dirs(root)


async def _backup_restore_round_trip() -> None:
    async with session_scope() as session:
        session.add(User(username="admin", password_hash="invented-hash"))
    ids = await _seed_jobs_and_outputs()
    await _seed_tasks(ids)
    path = await backup.create_backup(manual=True)
    await _vandalise("admin")
    root = _keep_work_dirs(ids)
    backup.stage_restore(path)
    await get_engine().dispose()
    message = await backup.apply_staged_restore(load_bootstrap())
    assert message is not None and message.startswith("restored"), message
    await _assert_restored(ids, "admin")
    await _assert_tasks_and_work_dirs(root)


async def test_sqlite_restore_stops_restartable_jobs(job_db: None, clock: Clock) -> None:
    await _backup_restore_round_trip()


@pytest.mark.postgres
async def test_postgres_backup_restores_every_table_and_stops_restartable_jobs(
    job_db: None, clock: Clock
) -> None:
    """The audit's finding: users, jobs and generated_files were missing from the restore."""
    await _backup_restore_round_trip()


async def _http_restore_brings_back_login_outputs_and_stops_jobs() -> None:
    """Through the API and a restart: the backed-up login works again, the outputs are Parlarr's
    again, and the jobs queued or running at backup time stay stopped after the start-up."""
    async with running_app() as app:
        done = await complete_setup(app)
        ids = await _seed_jobs_and_outputs()
        async with make_client(app, api_key=done.api_key) as client:
            name = (await client.post("/api/v1/system/backups")).json()["name"]
            await _vandalise(done.username)
            restored = await client.post(f"/api/v1/system/backups/{name}/restore")
            assert restored.status_code == 200, restored.text
    async with running_app() as app:
        async with make_client(app) as client:
            login = await client.post(
                "/login", data={"username": done.username, "password": done.password}
            )
            assert login.status_code == 303
            assert auth.SESSION_COOKIE in login.headers.get("set-cookie", "")
        async with make_client(app, api_key=done.api_key) as client:
            for job in RESTARTABLE:
                response = await client.get(f"/api/v1/jobs/{ids[job]}")
                body = response.json()
                assert response.status_code == 200, body
                assert (body["status"], body["errorCode"]) == ("cancelled", "restored"), body
            paused = (await client.get(f"/api/v1/jobs/{ids['user_paused']}")).json()
            assert paused["status"] == "paused"
        await _assert_restored(ids, done.username)


async def test_restore_over_http_brings_back_login_outputs_and_stops_jobs(db_url: str) -> None:
    await _http_restore_brings_back_login_outputs_and_stops_jobs()


@pytest.mark.postgres
async def test_postgres_restore_over_http_brings_back_login_outputs_and_stops_jobs(
    db_url: str,
) -> None:
    await _http_restore_brings_back_login_outputs_and_stops_jobs()


def _postgres_archive(tmp_path: Path, tables: object, members: tuple[str, ...]) -> Path:
    content = dict.fromkeys(members, b"[]")
    meta = manifest(databaseType="postgresql", tables=tables)
    return write_zip(tmp_path / "pg.zip", {"manifest.json": meta, **content})


@pytest.mark.parametrize(
    ("tables", "members", "reason"),
    [
        (None, ("users.json",), "does not list the backup's tables"),
        (["app_state", "users", "jobs", "nope"], (), "tables this version does not know"),
        (["app_state", "jobs"], ("app_state.json", "jobs.json"), "lacks the tables users"),
        (
            ["app_state", "users", "jobs"],
            ("app_state.json", "users.json"),
            "do not match the tables its manifest lists",
        ),
        (
            ["app_state", "users", "jobs"],
            ("app_state.json", "users.json", "jobs.json", "cues.json"),
            "do not match the tables its manifest lists",
        ),
    ],
)
def test_postgres_members_must_match_the_manifest_tables(
    config_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tables: object,
    members: tuple[str, ...],
    reason: str,
) -> None:
    monkeypatch.setenv("PARLARR_DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/db")
    source = _postgres_archive(tmp_path, tables, members)
    with pytest.raises(backup.RestoreRejected, match=reason):
        backup.stage_restore(source)
    assert nothing_staged()


def test_postgres_backup_of_an_older_revision_may_lack_newer_tables(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backup made before a table existed lists only its own tables; the restore empties the
    rest."""
    monkeypatch.setenv("PARLARR_DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/db")
    core = ("app_state", "users", "jobs")
    source = _postgres_archive(tmp_path, list(core), tuple(f"{name}.json" for name in core))
    backup.stage_restore(source)
    assert (load_bootstrap().restore_dir / backup.PENDING).is_file()


def test_float_values_must_be_numbers() -> None:
    column = sa.Column("progress", sa.Float)
    assert backup._value_ok(column, 0.5)
    assert backup._value_ok(column, 1)
    assert not backup._value_ok(column, "0.5")
    assert not backup._value_ok(column, True)
