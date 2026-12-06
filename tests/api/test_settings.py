"""Settings over HTTP: schema, masked secrets, merge rules, validation, test dispatch."""

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import anyio
import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api import testers
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.settings import sections
from tests.plugins.app import complete_setup, make_client, running_app

pytestmark = pytest.mark.anyio

SECRET = "sk-live-0123456789abcdef"


@pytest.fixture
def secret_section(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """A section with a SecretStr field, discovered like any module under settings/sections."""
    extra = tmp_path / "extra_sections"
    extra.mkdir()
    (extra / "zz_vault.py").write_text(
        "from pydantic import SecretStr\n"
        "from parlarr.core.models import CamelModel\n"
        "NAME, TITLE, TAB, ORDER = 'zz_vault', 'Vault', 'translation', 90\n"
        "class VaultSettings(CamelModel):\n"
        "    url: str = 'http://localhost:8000'\n"
        "    api_key: SecretStr | None = None\n"
        "MODEL = VaultSettings\n"
    )
    monkeypatch.setattr(sections, "__path__", [*sections.__path__, str(extra)])
    yield
    import sys

    sys.modules.pop("parlarr.settings.sections.zz_vault", None)


@pytest.fixture
async def vault_client(
    db_url: str, secret_section: None
) -> AsyncIterator[tuple[FastAPI, httpx2.AsyncClient]]:
    async with running_app() as app:
        done = await complete_setup(app)
        async with make_client(app, api_key=done.api_key) as client:
            yield app, client


async def test_schema_lists_every_section_with_ui_hints(
    vault_client: tuple[FastAPI, httpx2.AsyncClient],
) -> None:
    """Acceptance 7 (the extra module needed no registry edit)."""
    _, client = vault_client
    body = (await client.get("/api/v1/settings/schema")).json()
    assert body["tabs"][0] == "general"
    names = [section["name"] for section in body["sections"]]
    assert {"general", "ui", "zz_vault"} <= set(names)
    for section in body["sections"]:
        schema = section["schema"]
        assert schema["x-section"] == section["name"]
        assert {"x-tab", "x-order", "x-title"} <= set(schema)
    vault = next(s for s in body["sections"] if s["name"] == "zz_vault")["schema"]
    assert vault["properties"]["apiKey"]["x-secret"] is True


async def test_secret_round_trip(
    vault_client: tuple[FastAPI, httpx2.AsyncClient], caplog: pytest.LogCaptureFixture
) -> None:
    """Acceptance 6."""
    app, client = vault_client
    caplog.set_level(logging.DEBUG)
    initial = (await client.get("/api/v1/settings/zz_vault")).json()
    assert initial == {"url": "http://localhost:8000", "apiKey": None, "apiKeySet": False}

    saved = await client.put("/api/v1/settings/zz_vault", json={"apiKey": SECRET})
    assert saved.json() == {"url": "http://localhost:8000", "apiKey": None, "apiKeySet": True}
    kept = await client.put("/api/v1/settings/zz_vault", json={"url": "http://localhost:8000/v2"})
    assert kept.json()["apiKeySet"] is True
    # Another origin without the secret: refused, so the stored key never goes to a new host.
    moved = await client.put("/api/v1/settings/zz_vault", json={"url": "http://nas:9000"})
    assert (moved.status_code, moved.json()["code"]) == (422, "validation_error")
    assert moved.json()["details"][0]["loc"] == ["body", "apiKey"]
    moved = await client.put(
        "/api/v1/settings/zz_vault", json={"url": "http://nas:9000", "apiKey": SECRET}
    )
    assert moved.json()["apiKeySet"] is True
    echoed = await client.put("/api/v1/settings/zz_vault", json=moved.json())  # UI echoes nulls
    assert echoed.json()["apiKeySet"] is True
    reread = (await client.get("/api/v1/settings/zz_vault")).json()
    assert reread == {"url": "http://nas:9000", "apiKey": None, "apiKeySet": True}

    logging.getLogger("parlarr.test").warning("provider rejected key %s", SECRET)
    log_file = app.state.config.logs_dir / "parlarr.log"
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert SECRET not in log_file.read_text()
    assert SECRET not in caplog.text

    cleared = await client.put("/api/v1/settings/zz_vault", json={"apiKey": ""})
    assert cleared.json()["apiKeySet"] is False
    for response in (saved, kept, moved, echoed, cleared):
        assert SECRET not in response.text


async def test_put_validates_with_the_error_shape(
    vault_client: tuple[FastAPI, httpx2.AsyncClient],
) -> None:
    _, client = vault_client
    response = await client.put("/api/v1/settings/general", json={"sessionDays": 999})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["details"][0]["loc"] == ["body", "sessionDays"]
    assert set(body["details"][0]) == {"loc", "msg", "type"}
    bad_body = await client.put("/api/v1/settings/general", content=b"[1, 2]")
    assert bad_body.status_code == 422
    unknown = await client.get("/api/v1/settings/nope")
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")


async def test_put_refuses_unknown_top_level_keys(
    vault_client: tuple[FastAPI, httpx2.AsyncClient],
) -> None:
    """Issue #122: a body wrapped in the section name used to reset the section to defaults."""
    _, client = vault_client
    remote = {"backend": "remote", "remote": {"baseUrl": "http://192.168.1.50:8080"}}
    saved = await client.put("/api/v1/settings/transcription", json=remote)
    assert saved.status_code == 200, saved.text
    wrapped = await client.put("/api/v1/settings/transcription", json={"transcription": remote})
    assert (wrapped.status_code, wrapped.json()["code"]) == (422, "validation_error")
    body = wrapped.json()
    assert body["message"] == (
        "Unknown key in settings section 'transcription': transcription. Send the section's "
        "fields at the top level of the body."
    )
    assert body["details"] == [
        {"loc": ["body", "transcription"], "msg": "Unknown field", "type": "extra_forbidden"}
    ]
    current = (await client.get("/api/v1/settings/transcription")).json()
    assert current["remote"]["baseUrl"] == "http://192.168.1.50:8080"  # nothing was reset
    typo = await client.put("/api/v1/settings/general", json={"sessionDay": 5, "apiKeySet": 1})
    assert [d["loc"][1] for d in typo.json()["details"]] == ["sessionDay", "apiKeySet"]
    # What GET returns (camelCase, with the <secret>Set flags) and snake_case names round-trip.
    vault = (await client.get("/api/v1/settings/zz_vault")).json()
    assert (await client.put("/api/v1/settings/zz_vault", json=vault)).status_code == 200
    snake = await client.put("/api/v1/settings/general", json={"session_days": 7})
    assert snake.json()["sessionDays"] == 7
    missing = await client.put("/api/v1/settings/nope", json={"x": 1})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")


async def test_put_general_and_ui(vault_client: tuple[FastAPI, httpx2.AsyncClient]) -> None:
    _, client = vault_client
    general = await client.put("/api/v1/settings/general", json={"instanceName": "Den"})
    assert general.json()["instanceName"] == "Den"
    assert general.json()["sessionDays"] == 30  # omitted fields keep their values
    ui = await client.put("/api/v1/settings/ui", json={"theme": "light", "timeFormat": "12h"})
    assert (ui.json()["theme"], ui.json()["timeFormat"]) == ("light", "12h")
    init = await client.get("/initialize.json")  # local client, no session: 401
    assert init.status_code == 401


async def test_log_level_follows_general_setting(
    vault_client: tuple[FastAPI, httpx2.AsyncClient],
) -> None:
    _, client = vault_client
    root = logging.getLogger()
    await client.put("/api/v1/settings/general", json={"logLevel": "debug"})
    with anyio.fail_after(2):
        while root.level != logging.DEBUG:
            await anyio.lowlevel.checkpoint()
    await client.put("/api/v1/settings/general", json={"logLevel": None})
    with anyio.fail_after(2):
        while root.level != logging.INFO:
            await anyio.lowlevel.checkpoint()


async def test_section_test_dispatch(
    vault_client: tuple[FastAPI, httpx2.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = vault_client
    seen: list[CamelModel] = []

    async def tester(model: CamelModel) -> CheckResult:
        seen.append(model)
        return CheckResult(ok=True, message="reachable", details={"status": 200})

    monkeypatch.setitem(testers.SECTION_TESTERS, "zz_vault", tester)
    await client.put("/api/v1/settings/zz_vault", json={"apiKey": SECRET})
    edited = {"url": "http://localhost:8000/edited"}
    response = await client.post("/api/v1/settings/zz_vault/test", json=edited)
    assert response.json() == {"ok": True, "message": "reachable", "details": {"status": 200}}
    tested = seen[0]
    assert tested.url == "http://localhost:8000/edited"
    assert tested.api_key.get_secret_value() == SECRET
    # Test against another host without re-entering the key: refused, the tester never runs.
    elsewhere = await client.post("/api/v1/settings/zz_vault/test", json={"url": "http://evil"})
    assert (elsewhere.status_code, elsewhere.json()["code"]) == (422, "validation_error")
    assert len(seen) == 1
    stored = (await client.get("/api/v1/settings/zz_vault")).json()
    assert stored["url"] == "http://localhost:8000"  # testing does not save
    no_tester = await client.post("/api/v1/settings/ui/test", json={})
    assert (no_tester.status_code, no_tester.json()["code"]) == (404, "not_found")
    unknown = await client.post("/api/v1/settings/nope/test", json={})
    assert unknown.status_code == 404


async def test_section_test_answers_pass_through_the_redactor(
    vault_client: tuple[FastAPI, httpx2.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #133: a server that echoes the key it was sent does not reach the browser."""
    _, client = vault_client

    async def tester(model: CamelModel) -> CheckResult:
        key = model.api_key.get_secret_value()
        return CheckResult(ok=False, message=f"bad key {key}", details={"sent": key})

    monkeypatch.setitem(testers.SECTION_TESTERS, "zz_vault", tester)
    await client.put("/api/v1/settings/zz_vault", json={"apiKey": SECRET})
    response = await client.post("/api/v1/settings/zz_vault/test", json={})
    assert response.json() == {"ok": False, "message": "bad key ***", "details": {"sent": "***"}}


async def test_vad_switch_shows_only_for_the_local_backend(
    vault_client: tuple[FastAPI, httpx2.AsyncClient],
) -> None:
    """Issue #133: remote servers ignore ``vad`` (their option goes in ``remote.extraFields``),
    so the switch is shown for the local backend only."""
    _, client = vault_client
    body = (await client.get("/api/v1/settings/schema")).json()
    schema = next(s for s in body["sections"] if s["name"] == "transcription")["schema"]
    assert schema["properties"]["vad"]["x-show-if"] == {"field": "backend", "equals": "local"}
    extra = schema["$defs"]["RemoteTranscriptionConfig"]["properties"]["extraFields"]
    assert "voice activity detection" in extra["description"]
