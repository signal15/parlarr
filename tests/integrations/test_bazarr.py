"""Bazarr client, ``BazarrLookupImpl`` and the select/acquire path that uses it (02-contracts.md
section 11.3, 01-architecture.md section 4.4)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from parlarr.core.errors import ParlarrError
from parlarr.integrations import bazarr as bazarr_module
from parlarr.integrations.bazarr import BazarrClient, BazarrConfig, BazarrLookupImpl
from parlarr.integrations.connections import store
from parlarr.jobs.payloads import GeneratePayload
from parlarr.library.sync import LibrarySync
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages.acquire import AcquireStage
from parlarr.pipeline.stages.select import ConnectedBazarr, SelectStage, bazarr_lookup
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.sources.models import ProbeResult, SourceError, TrackRef
from parlarr.sources.read import MAX_SUBTITLE_BYTES
from tests.mocks.arr_library import ArrLibrary
from tests.mocks.bazarr import BazarrMock
from tests.pipeline.test_stages import context, plan, snapshot
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.integrations import BAZARR_KEY

pytestmark = pytest.mark.anyio

EPISODE = 112  # Les Escargots de Minuit S01E02, French audio only (no text track)
SERIES = 1
MOVIE = 1  # Le Dernier Croissant


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bazarr_module, "SEARCH_POLL_SECONDS", 0.01)
    # Generous enough for several polls on a loaded CI runner; each poll opens a new connection.
    monkeypatch.setattr(bazarr_module, "SEARCH_WAIT_SECONDS", 2.0)


def client(url: str, key: str = BAZARR_KEY, **config: object) -> BazarrClient:
    return BazarrClient(BazarrConfig.model_validate({"baseUrl": url, "apiKey": key, **config}))


async def test_check_reports_version_and_failures(bazarr_mock: BazarrMock, bazarr_url: str) -> None:
    ok = client(bazarr_url)
    wrong = client(bazarr_url, "wrong-key-0000")
    try:
        result = await ok.check()
        assert (result.ok, result.message) == (True, "Bazarr 1.5.0")
        rejected = await wrong.check()
        assert not rejected.ok and "rejected" in rejected.message
        bazarr_mock.fail("GET /api/system/status", status=200, body={"appName": "Sonarr"})
        assert (await ok.check()).message == "this is not a Bazarr server"
        bazarr_mock.fail("GET /api/system/status", kind="malformed")
        assert (await ok.check()).message == "Bazarr did not answer with JSON"
    finally:
        await ok.aclose()
        await wrong.aclose()
    assert all(c.headers["x-api-key"] == BAZARR_KEY for c in bazarr_mock.calls[:1])


async def test_subtitles_and_search(
    bazarr_mock: BazarrMock, bazarr_url: str, arr_library: ArrLibrary
) -> None:
    bazarr_mock.search_results |= {("movie", MOVIE, "fr"), ("episode", EPISODE, "fr")}
    bazarr = client(bazarr_url)
    try:
        assert await bazarr.movie_subtitles(MOVIE) == []
        assert await bazarr.movie_subtitles(999) is None  # Bazarr does not know the movie
        await bazarr.search_movie(MOVIE, "fr")
        assert await bazarr.movie_subtitles(MOVIE) == []  # the search job is still running
        (found,) = await bazarr.movie_subtitles(MOVIE) or []
        assert (found.language, found.forced, found.hi) == ("fr", False, False)
        assert found.path and Path(found.path).name.endswith(".fr.srt")
        bazarr_mock.search_lists = 1
        await bazarr.search_episode(SERIES, EPISODE, "fr")
        assert [s.language for s in await bazarr.episode_subtitles(EPISODE) or []] == ["fr"]
    finally:
        await bazarr.aclose()
    (patch,) = bazarr_mock.calls_to("PATCH", "/api/movies/subtitles")
    assert patch.query == {
        "radarrid": ["1"],
        "language": ["fr"],
        "forced": ["False"],
        "hi": ["False"],
    }


@pytest.fixture
async def synced(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> ArrLibrary:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    await LibrarySync().sync(None, full=False)
    return arr_library


def episode_path(library: ArrLibrary) -> Path:
    file = library.series[0].episodes[1].file
    assert file is not None
    return file.path.resolve()


async def test_lookup_searches_once_when_missing_and_finds_the_new_subtitle(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str
) -> None:
    lookup = BazarrLookupImpl()
    assert not await lookup.configured()
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    assert await lookup.configured()
    video = str(episode_path(synced))
    assert await lookup.subtitles_for(video, "fr", search=False) == []
    assert bazarr_mock.calls_to("PATCH", "*") == []  # previews never search
    bazarr_mock.search_results.add(("episode", EPISODE, "fr"))
    bazarr_mock.search_lists = 3  # Bazarr's search job finishes after the third poll
    checkpoints: list[None] = []

    async def checkpoint() -> None:
        checkpoints.append(None)

    lists_before = len(bazarr_mock.calls_to("GET", "/api/episodes"))
    (path,) = await lookup.subtitles_for(video, "fr", search=True, checkpoint=checkpoint)
    assert Path(path) == Path(video).with_name(Path(video).stem + ".fr.srt")
    (patch,) = bazarr_mock.calls_to("PATCH", "/api/episodes/subtitles")
    assert patch.query["seriesid"] == ["1"] and patch.query["episodeid"] == [str(EPISODE)]
    # One list before the search, then three polls with a checkpoint before each.
    assert len(bazarr_mock.calls_to("GET", "/api/episodes")) - lists_before == 4
    assert len(checkpoints) == 3
    assert await lookup.subtitles_for(video, "fr", search=True) == [path]  # no second search
    assert len(bazarr_mock.calls_to("PATCH", "*")) == 1
    assert (
        await lookup.subtitles_for(str(synced.media_root / "unknown.mkv"), "fr", search=True) == []
    )


async def test_lookup_stops_polling_at_the_deadline(
    synced: ArrLibrary,
    bazarr_mock: BazarrMock,
    bazarr_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A search that finds nothing: the lookup polls until SEARCH_WAIT_SECONDS, then gives up."""
    monkeypatch.setattr(bazarr_module, "SEARCH_WAIT_SECONDS", 0.05)
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    video = str(episode_path(synced))
    assert await BazarrLookupImpl().subtitles_for(video, "fr", search=True) == []
    assert len(bazarr_mock.calls_to("PATCH", "*")) == 1
    assert len(bazarr_mock.calls_to("GET", "/api/episodes")) >= 3  # first list plus polls


async def test_connected_bazarr_searches_once_per_job(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str, tmp_path: Path
) -> None:
    """SelectStage may build the plan twice (transcription check failed); the second plan lists
    again but does not queue a second Bazarr search."""
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    probed = await probe.probe(episode_path(synced))
    lookup = await bazarr_lookup()
    assert isinstance(lookup, ConnectedBazarr)
    assert await lookup.find(probed, "fr", tmp_path, search=True) is None
    assert await lookup.find(probed, "fr", tmp_path, search=True) is None
    assert len(bazarr_mock.calls_to("PATCH", "*")) == 1


async def test_lookup_for_a_movie_lists_then_searches(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str
) -> None:
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    movie = synced.movie_by_id(MOVIE)
    assert movie is not None and movie.file is not None
    video = movie.file.path.resolve()
    listed = video.with_name(video.stem + ".es.srt")
    listed.unlink(missing_ok=True)  # the library files are hard links to the shared synthetic dir
    listed.write_text("1\n00:00:01,000 --> 00:00:02,000\nHola\n", encoding="utf-8")
    bazarr_mock.subtitles[("movie", MOVIE)] = [bazarr_mock.subtitle(listed, "es")]
    lookup = BazarrLookupImpl()
    assert await lookup.subtitles_for(str(video), "es", search=True) == [str(listed)]
    assert bazarr_mock.calls_to("PATCH", "*") == []  # Bazarr already had it
    bazarr_mock.search_results.add(("movie", MOVIE, "fr"))
    (found,) = await lookup.subtitles_for(str(video), "fr", search=True)
    assert Path(found) == video.with_name(video.stem + ".fr.srt")
    (patch,) = bazarr_mock.calls_to("PATCH", "/api/movies/subtitles")
    assert patch.query["radarrid"] == [str(MOVIE)] and patch.query["language"] == ["fr"]
    assert {c.query["radarrid[]"][0] for c in bazarr_mock.calls_to("GET", "/api/movies")} == {
        str(MOVIE)
    }


async def test_lookup_skips_forced_outside_roots_and_respects_search_on_missing(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str, tmp_path: Path
) -> None:
    await store.create(
        "bazarr",
        "Bazarr",
        True,
        {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY, "searchOnMissing": False},
    )
    video = episode_path(synced)
    forced = video.with_name(video.stem + ".fr.forced.srt")
    forced.unlink(missing_ok=True)  # the library files are hard links to the shared synthetic dir
    forced.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    outside = tmp_path / "elsewhere.fr.srt"
    outside.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    bazarr_mock.subtitles[("episode", EPISODE)] = [
        bazarr_mock.subtitle(forced, "fr", forced=True),
        {**bazarr_mock.subtitle(video, "fr"), "path": str(outside)},
    ]
    bazarr_mock.search_results.add(("episode", EPISODE, "fr"))
    assert await BazarrLookupImpl().subtitles_for(str(video), "fr", search=True) == []
    assert bazarr_mock.calls_to("PATCH", "*") == []  # search_on_missing is off


async def test_lookup_survives_an_unreachable_bazarr(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str
) -> None:
    await store.create(
        "bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": "wrong-key-0000"}
    )
    assert (
        await BazarrLookupImpl().subtitles_for(str(episode_path(synced)), "fr", search=True) == []
    )


@pytest.mark.integration
async def test_select_asks_bazarr_searches_and_acquire_reads_the_rediscovered_sidecar(
    synced: ArrLibrary, bazarr_mock: BazarrMock, bazarr_url: str, tmp_path: Path
) -> None:
    """Acceptance 2: no local text track → Bazarr is asked, searches, and the subtitle it wrote
    next to the video becomes the source; acquire copies it into the work folder."""
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    bazarr_mock.search_results.add(("episode", EPISODE, "fr"))
    video = episode_path(synced)
    snap = snapshot(media_management={"library_roots": [str(synced.media_root.resolve())]})
    ctx, _ = context(
        tmp_path, snap=snap, payload=GeneratePayload(video_path=str(video), language="fr")
    )
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(video))
    selected = await SelectStage().run(ctx)
    assert selected is not None and selected["source"] == SourceKind.BAZARR
    skipped = {s["kind"]: s["reason"] for s in selected["skipped"]}
    assert "no accepted" in skipped["embedded"] and "no accepted" in skipped["sidecar"]
    sidecar = video.with_name(video.stem + ".fr.srt")
    assert ctx.plan is not None and ctx.plan.primary.ref is not None
    assert ctx.plan.primary.ref.path == str(sidecar) and sidecar.is_file()
    data = await AcquireStage().run(ctx)
    assert data == {"cues": 28, "artefacts": ["source_cues.json"]}
    assert (ctx.work.root / "tracks" / "bazarr.srt").is_file()
    assert not list((ctx.work.root / "tracks").glob("*.parlarr-tmp"))  # atomic copy
    assert ctx.work.read_list("source_cues.json", PreparedCue)[0].text


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_probe_preview_plans_bazarr_without_searching(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    sonarr_url: str,
    bazarr_mock: BazarrMock,
    bazarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    """GET /probe with Bazarr enabled plans the subtitle Bazarr lists, as the job would, and
    never asks Bazarr to search."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await LibrarySync().sync(None, full=False)
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    video = episode_path(arr_library)
    params = {"videoPath": str(video), "language": "fr"}
    bazarr_mock.search_results.add(("episode", EPISODE, "fr"))
    async with make_client(app, api_key=setup_done.api_key) as http:
        # Nothing listed and no other source: no plan, and the preview does not search.
        assert (await http.get("/api/v1/probe", params=params)).json()["plan"] is None
        sidecar = video.with_name(video.stem + ".fr.srt")
        sidecar.unlink(
            missing_ok=True
        )  # the library files are hard links to the shared synthetic dir
        sidecar.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
        bazarr_mock.subtitles[("episode", EPISODE)] = [bazarr_mock.subtitle(sidecar, "fr")]
        response = await http.get("/api/v1/probe", params=params)
    assert response.status_code == 200, response.text
    primary = response.json()["plan"]["primary"]
    assert (primary["kind"], primary["ref"]["path"]) == ("bazarr", str(sidecar))
    assert bazarr_mock.calls_to("PATCH", "*") == []


async def test_select_without_bazarr_connection_says_so(synced: ArrLibrary, tmp_path: Path) -> None:
    video = episode_path(synced)
    ctx, _ = context(tmp_path, payload=GeneratePayload(video_path=str(video), language="fr"))
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(video))
    # Whisper is not configured either, so nothing is available; the reason names Bazarr.
    with pytest.raises(ParlarrError, match="bazarr: no Bazarr connection is configured"):
        await SelectStage().run(ctx)


@pytest.mark.parametrize("case", ["outside_roots", "oversized"])
async def test_acquire_refuses_an_outside_or_oversized_bazarr_file(
    tmp_path: Path, case: str
) -> None:
    """A path outside the library roots, or a file just over MAX_SUBTITLE_BYTES (SEC-37), is
    refused before anything is copied into the work folder."""
    media = tmp_path / "media"
    media.mkdir()
    if case == "outside_roots":
        stray = tmp_path / "stray.fr.srt"
        stray.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    else:
        stray = media / "huge.fr.srt"
        with stray.open("wb") as handle:
            handle.truncate(MAX_SUBTITLE_BYTES + 1)  # sparse: no real disk use
    snap = snapshot(media_management={"library_roots": [str(media)]})
    ref = TrackRef(origin="bazarr", path=str(stray))
    ctx, _ = context(tmp_path, snap=snap, source_plan=plan(SourceKind.BAZARR, ref))
    ctx.work.write_json(
        "probe.json",
        ProbeResult(
            video_path=str(tmp_path / "x.mkv"),
            size=1,
            mtime_ns=1,
            duration_ms=None,
            format_name=None,
            tracks=[],
            sidecars=[],
        ),
    )
    with pytest.raises(SourceError) as caught:
        await AcquireStage().run(ctx)
    assert caught.value.code == "unreadable"
    assert not list((ctx.work.root / "tracks").glob("*bazarr*"))


async def test_connection_test_endpoint(
    app: FastAPI, setup_done: SetupDone, bazarr_mock: BazarrMock, bazarr_url: str
) -> None:
    """Acceptance 5 over HTTP for the Bazarr kind (subtitles category)."""
    async with make_client(app, api_key=setup_done.api_key) as http:
        config = {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY}
        ok = await http.post("/api/v1/connections/test", json={"kind": "bazarr", "config": config})
        assert ok.json() == {"ok": True, "message": "Bazarr 1.5.0", "details": {"version": "1.5.0"}}
        body = {"kind": "bazarr", "name": "B", "config": config | {"apiKey": "wrong-key-0000"}}
        created = (await http.post("/api/v1/connections", json=body)).json()
        assert created["category"] == "subtitles" and created["config"]["apiKey"] is None
        failed = (await http.post(f"/api/v1/connections/{created['id']}/test")).json()
        assert failed["ok"] is False and "wrong-key-0000" not in str(failed)
