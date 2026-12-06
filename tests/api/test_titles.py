"""Title overrides over HTTP: ``PUT /movies/{id}``, ``PUT /series/{id}`` and the bulk editors
(02-contracts.md section 13.1, PR-16 acceptance 1 and 2)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core import events
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.jobs import put_settings, wait_status

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def synced(
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> httpx2.AsyncClient:
    """One Sonarr and one Radarr connection, synced through POST /library/sync."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    response = await client.post("/api/v1/library/sync", json={"full": True})
    job = await wait_status(response.json()["id"], "completed", "failed", timeout=20)
    assert job.status == "completed", job.error_message
    return client


async def movies(client: httpx2.AsyncClient) -> dict[str, dict[str, Any]]:
    page = (await client.get("/api/v1/movies")).json()
    return {m["title"]: m for m in page["records"]}


async def test_title_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for path in ("/movies/1", "/movies/editor", "/series/1", "/series/editor"):
            response = await anon.put(f"/api/v1{path}", json={})
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized"), path


async def test_movie_override_changes_only_the_fields_sent(
    synced: httpx2.AsyncClient, event_log: type
) -> None:
    log = event_log(events.EventType.LIBRARY_ITEM_CHANGED)
    croissant = (await movies(synced))["Le Dernier Croissant"]
    url = f"/api/v1/movies/{croissant['id']}"

    set_language = await synced.put(url, json={"languageOverride": "Spanish"})
    assert set_language.status_code == 200, set_language.text
    body = set_language.json()
    assert (body["languageOverride"], body["effectiveLanguage"]) == ("es", "es")
    assert body["originalLanguage"] == "fr" and body["file"]["path"].endswith(".mkv")
    assert log.of(events.EventType.LIBRARY_ITEM_CHANGED)[-1] == {
        "kind": "movie",
        "id": croissant["id"],
        "change": "updated",
        "videoPath": None,
        "previousPath": None,
    }

    layout = (await synced.put(url, json={"layoutOverride": "column"})).json()
    assert (layout["languageOverride"], layout["layoutOverride"]) == ("es", "column")
    cleared = (await synced.put(url, json={"languageOverride": None})).json()
    assert (cleared["languageOverride"], cleared["effectiveLanguage"]) == (None, "fr")
    assert cleared["layoutOverride"] == "column"  # absent from the body: unchanged

    priority = [{"kind": "sidecar", "enabled": True}, {"kind": "whisper", "enabled": False}]
    with_priority = (await synced.put(url, json={"sourcePriorityOverride": priority})).json()
    assert with_priority["sourcePriorityOverride"] == priority
    emptied = (await synced.put(url, json={"sourcePriorityOverride": []})).json()
    assert emptied["sourcePriorityOverride"] is None  # empty = the connection's or global order

    events_before = len(log.of(events.EventType.LIBRARY_ITEM_CHANGED))
    unchanged = await synced.put(url, json={})
    assert unchanged.status_code == 200
    assert len(log.of(events.EventType.LIBRARY_ITEM_CHANGED)) == events_before


async def test_movie_override_validation(synced: httpx2.AsyncClient) -> None:
    croissant = (await movies(synced))["Le Dernier Croissant"]
    url = f"/api/v1/movies/{croissant['id']}"
    for body, field in (
        ({"languageOverride": "Klingonish"}, "languageOverride"),
        ({"layoutOverride": "sideways"}, "layoutOverride"),
        ({"sourcePriorityOverride": [{"kind": "telepathy", "enabled": True}]}, "kind"),
        (
            {"sourcePriorityOverride": [{"kind": "whisper", "enabled": True}] * 2},
            "only once",
        ),
        (
            {"sourcePriorityOverride": [{"kind": "ocr", "enabled": False}]},
            "must be enabled",
        ),
    ):
        response = await synced.put(url, json=body)
        assert (response.status_code, response.json()["code"]) == (422, "validation_error")
        assert field in str(response.json()["details"])
    missing = await synced.put("/api/v1/movies/999", json={"layoutOverride": "inline"})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    # SEC-20: an id beyond the 64-bit range is a 422, not a database overflow (500).
    for url, body in (
        (f"/api/v1/movies/{2**70}", {"layoutOverride": "inline"}),
        (f"/api/v1/series/{2**70}", {"layoutOverride": "inline"}),
        ("/api/v1/movies/editor", {"ids": [2**70], "layoutOverride": "inline"}),
        ("/api/v1/series/editor", {"ids": [0], "layoutOverride": "inline"}),
    ):
        response = await synced.put(url, json=body)
        assert (response.status_code, response.json()["code"]) == (422, "validation_error"), url
    assert (await movies(synced))["Le Dernier Croissant"]["layoutOverride"] is None


async def test_editor_sets_layout_on_three_movies_in_one_request(
    synced: httpx2.AsyncClient,
) -> None:
    """Acceptance 2."""
    before = await movies(synced)
    chosen = ["Belaya Lodka", "El Faro de Papel", "Le Dernier Croissant"]
    ids = [before[name]["id"] for name in chosen]
    response = await synced.put(
        "/api/v1/movies/editor", json={"ids": ids, "layoutOverride": "column"}
    )
    assert response.status_code == 200, response.text
    assert [(m["title"], m["layoutOverride"]) for m in response.json()] == [
        (name, "column") for name in chosen
    ]
    after = await movies(synced)
    assert {name: m["layoutOverride"] for name, m in after.items()} == {
        "Belaya Lodka": "column",
        "Der Kleine Uhrmacher": None,
        "El Faro de Papel": "column",
        "Le Dernier Croissant": "column",
        "The Quiet Lighthouse": None,
    }

    # Partial: the language changes, the layout stays; an unknown id changes nothing.
    language = await synced.put(
        "/api/v1/movies/editor", json={"ids": ids[:2], "languageOverride": "fr"}
    )
    assert [(m["languageOverride"], m["layoutOverride"]) for m in language.json()] == [
        ("fr", "column"),
        ("fr", "column"),
    ]
    unknown = await synced.put(
        "/api/v1/movies/editor", json={"ids": [ids[2], 998, 999], "layoutOverride": None}
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")
    assert "998, 999" in unknown.json()["message"]
    assert (await movies(synced))["Le Dernier Croissant"]["layoutOverride"] == "column"
    for body in ({"ids": []}, {"ids": list(range(1, 1002))}, {"layoutOverride": "inline"}):
        response = await synced.put("/api/v1/movies/editor", json=body)
        assert response.status_code == 422, body


async def test_series_override_and_editor(synced: httpx2.AsyncClient) -> None:
    series = {s["title"]: s for s in (await synced.get("/api/v1/series")).json()["records"]}
    bento = series["Tokyo Bento Club"]
    one = await synced.put(f"/api/v1/series/{bento['id']}", json={"languageOverride": "ja"})
    assert one.status_code == 200, one.text
    assert (one.json()["languageOverride"], one.json()["episodeFileCount"]) == ("ja", 1)
    ids = [s["id"] for s in series.values()]
    bulk = await synced.put("/api/v1/series/editor", json={"ids": ids, "layoutOverride": "both"})
    assert bulk.status_code == 200, bulk.text
    assert [(s["title"], s["layoutOverride"], s["languageOverride"]) for s in bulk.json()] == [
        ("Les Escargots de Minuit", "both", None),
        ("Tokyo Bento Club", "both", "ja"),
    ]
    detail = (await synced.get(f"/api/v1/series/{bento['id']}")).json()
    assert detail["layoutOverride"] == "both"
    assert (await synced.put("/api/v1/series/999", json={})).status_code == 404


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_language_override_changes_the_probe_language(synced: httpx2.AsyncClient) -> None:
    """Acceptance 1: the override reaches resolve_language through the registered lookup."""
    await put_settings(
        "languages",
        nativeLanguage="en",
        learningLanguages=[{"code": "es"}, {"code": "fr"}],
    )
    # Whisper counts as available once configured (no request is made), so every language has
    # a plan to report.
    await put_settings("transcription", backend="remote", remote={"baseUrl": "http://127.0.0.1:9"})
    faro = (await movies(synced))["El Faro de Papel"]
    path = faro["file"]["path"]

    async def probe_language() -> str | None:
        response = await synced.get("/api/v1/probe", params={"videoPath": path})
        assert response.status_code == 200, response.text
        language: str | None = response.json()["language"]
        return language

    assert await probe_language() == "es"  # the original language is a learning language
    url = f"/api/v1/movies/{faro['id']}"
    assert (await synced.put(url, json={"languageOverride": "fr"})).status_code == 200
    assert await probe_language() == "fr"
    assert (await synced.put(url, json={"languageOverride": None})).status_code == 200
    assert await probe_language() == "es"
