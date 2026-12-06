"""PR-03 subcommands: db, apikey, auth reset, settings schema, openapi."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from parlarr import cli
from parlarr.api import auth
from parlarr.db import migrate
from parlarr.db.session import dispose_engine, init_engine


def run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def db(config_dir: Path, db_url: str) -> str:
    return db_url


def test_db_upgrade_current_downgrade(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    head = migrate.head()
    assert run(["db", "current"], capsys)[1].startswith("current revision: none")
    assert f"current revision: {head}" in run(["db", "upgrade"], capsys)[1]
    assert f"current revision: {head} (head: {head})" in run(["db", "current"], capsys)[1]
    assert "current revision: none" in run(["db", "downgrade", "base"], capsys)[1]
    assert f"current revision: {head}" in run(["db", "upgrade", head], capsys)[1]


def test_apikey_prints_and_regenerates(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    code, first, _ = run(["apikey"], capsys)
    assert code == 0
    key = first.strip()
    assert re.fullmatch(r"[0-9a-f]{32}", key)
    assert run(["apikey"], capsys)[1].strip() == key  # stable
    _, regenerated, err = run(["apikey", "--regenerate"], capsys)
    assert re.fullmatch(r"[0-9a-f]{32}", regenerated.strip())
    assert regenerated.strip() != key
    assert "restarts" in err
    assert run(["apikey"], capsys)[1].strip() == regenerated.strip()


def test_auth_reset_removes_the_user_and_revokes_cookies(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    async def with_db[T](action: Callable[[], Awaitable[T]]) -> T:
        engine = init_engine(db)
        try:
            await migrate.upgrade_to_head(engine)
            return await action()
        finally:
            await dispose_engine()

    async def create_user() -> str:
        await auth.save_user("admin", auth.hash_password("whatever1"))
        state = await auth.load_state()
        assert state.user is not None
        return auth.make_session(state, state.user, 3600)

    cookie = asyncio.run(with_db(create_user))
    code, out, _ = run(["auth", "reset"], capsys)
    assert code == 0
    assert "Removed 1 user(s)" in out
    assert asyncio.run(with_db(auth.load_state)).setup_required

    async def recreate() -> auth.AuthState:
        # The new user may reuse the old id and epoch; the rotated secret still rejects it.
        await auth.save_user("admin", auth.hash_password("whatever1"))
        return await auth.load_state()

    state = asyncio.run(with_db(recreate))
    assert state.user is not None
    assert not auth.session_valid(state, cookie)
    assert auth.session_valid(state, auth.make_session(state, state.user, 3600))


def test_settings_schema_json_and_markdown(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["settings", "schema"], capsys)
    assert code == 0
    data = json.loads(out)
    assert {"general", "ui"} <= {s["name"] for s in data["sections"]}
    _, markdown, _ = run(["settings", "schema", "--format", "markdown"], capsys)
    assert markdown.startswith("# Settings reference")
    assert "| `sessionDays` |" in markdown


def test_openapi(tmp_path: Path, config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = run(["openapi"], capsys)
    assert json.loads(out)["info"]["title"] == "Parlarr"
    target = tmp_path / "openapi.json"
    assert run(["openapi", "--output", str(target)], capsys)[1] == ""
    assert "/api/v1/settings/schema" in json.loads(target.read_text())["paths"]


def test_bad_environment_is_a_usage_error(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PARLARR_DATABASE_URL", "mysql://nope")
    with pytest.raises(SystemExit) as info:
        cli.main(["apikey"])
    assert info.value.code == 2
    assert "PARLARR_DATABASE_URL" in capsys.readouterr().err
