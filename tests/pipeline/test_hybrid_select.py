"""Hybrid availability and its subtitle reference in ``select`` (01-architecture.md section 4.4,
spec section 4 item 1, PR-18 acceptance 1, 6 and 7, lesson 1)."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core.errors import ParlarrError
from parlarr.db.models.jobs import JobStage
from parlarr.db.session import session_scope
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.sources.models import ProbeResult, TrackRef
from tests.mocks.arr_library import ArrLibrary
from tests.pipeline.test_select import add_forced_sidecar, plan_for, priority
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]


def order(*kinds: SourceKind, disabled: tuple[SourceKind, ...] = ()) -> list[Any]:
    """``kinds`` first in that order, then the rest in the default order."""
    rest = [k for k in SourceKind if k not in kinds]
    default = {item.kind: item for item in priority(*disabled)}
    return [default[k] for k in (*kinds, *rest)]


async def test_hybrid_with_an_accepted_sidecar_uses_it_as_reference(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    """Acceptance 1: Whisper and an accepted sidecar give a hybrid plan with the sidecar as
    reference; without transcription the default order falls through to the sidecar."""
    media = synth_media_factory("sidecar_only")
    result = await probe.probe(media.video)
    plan = await plan_for(result, tmp_path, transcription_ok=True)
    assert plan.primary.kind is SourceKind.HYBRID
    assert plan.reference is not None and plan.reference.kind is SourceKind.SIDECAR
    sidecar = str(media.sidecars["fr.srt"])
    assert plan.reference.ref == TrackRef(origin="sidecar", path=sidecar)
    assert plan.primary.label == f"Whisper + {plan.reference.label}"
    assert [f.kind for f in plan.fallbacks] == [SourceKind.SIDECAR, SourceKind.WHISPER]

    down = await plan_for(result, tmp_path, transcription_ok=False)
    assert down.primary.kind is SourceKind.SIDECAR and down.reference is None
    reasons = {s.kind: s.reason for s in down.skipped}
    assert reasons[SourceKind.HYBRID] == "transcription is not configured"


async def test_custom_order_without_transcription_takes_the_first_available_kind(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    custom = order(SourceKind.HYBRID, SourceKind.WHISPER, SourceKind.SIDECAR)
    plan = await plan_for(result, tmp_path, order=custom, transcription_ok=False)
    assert plan.primary.kind is SourceKind.SIDECAR
    assert [s.kind for s in plan.skipped][:2] == [SourceKind.HYBRID, SourceKind.WHISPER]
    # With transcription the custom order makes the sidecar (listed before embedded) the
    # reference.
    plan = await plan_for(result, tmp_path, order=custom, transcription_ok=True)
    assert plan.primary.kind is SourceKind.HYBRID
    assert plan.reference is not None and plan.reference.kind is SourceKind.SIDECAR


async def test_reference_follows_the_list_order_of_text_kinds(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    plan = await plan_for(result, tmp_path, transcription_ok=True)
    assert plan.reference is not None
    assert plan.reference.ref == TrackRef(origin="embedded", stream_index=media.streams["fr"])


async def test_disabled_kind_is_never_the_reference(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    """Acceptance 6 (selection): a disabled embedded kind is skipped as a reference too."""
    media = synth_media_factory()
    result = await probe.probe(media.video)
    plan = await plan_for(
        result, tmp_path, order=priority(SourceKind.EMBEDDED), transcription_ok=True
    )
    assert plan.reference is not None and plan.reference.kind is SourceKind.SIDECAR
    none_enabled = priority(SourceKind.EMBEDDED, SourceKind.SIDECAR, SourceKind.BAZARR)
    plan = await plan_for(result, tmp_path, order=none_enabled, transcription_ok=True)
    assert plan.primary.kind is SourceKind.WHISPER
    reasons = {s.kind: s.reason for s in plan.skipped}
    assert reasons[SourceKind.HYBRID] == (
        "no enabled text subtitle source has an accepted French track"
        " (embedded: disabled; sidecar: disabled; bazarr: disabled)"
    )


async def test_lesson1_hybrid_reference_never_forced_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    """A forced (partial) track is never the hybrid reference: with only a forced sidecar,
    hybrid is unavailable and the reasons say why; with a full track that one is used."""
    media = synth_media_factory("audio_only")
    add_forced_sidecar(media.video)
    result = await probe.probe(media.video)
    plan = await plan_for(result, tmp_path, transcription_ok=True)
    assert plan.primary.kind is SourceKind.WHISPER and plan.reference is None
    hybrid = {s.kind: s.reason for s in plan.skipped}[SourceKind.HYBRID]
    assert hybrid.startswith("no enabled text subtitle source has an accepted French track")
    assert "Marked as forced in the file name" in hybrid

    full = synth_media_factory()  # forced embedded track and forced sidecar next to full ones
    plan = await plan_for(await probe.probe(full.video), tmp_path, transcription_ok=True)
    assert plan.reference is not None
    assert plan.reference.ref == TrackRef(origin="embedded", stream_index=full.streams["fr"])
    forced = [
        TrackRef(origin="embedded", stream_index=full.streams["fr_forced"]),
        TrackRef(origin="sidecar", path=str(full.sidecars["fr.forced.srt"])),
    ]
    assert plan.reference.ref not in forced


async def test_bazarr_can_supply_the_reference(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory("audio_only")
    downloaded = tmp_path / "work" / "tracks" / "bazarr.fr.srt"
    calls: list[Path | None] = []

    class Bazarr:
        async def find(
            self, result: ProbeResult, language: str, work_dir: Path | None, *, search: bool
        ) -> TrackRef:
            calls.append(work_dir)
            return TrackRef(origin="bazarr", path=str(downloaded))

    plan = await plan_for(
        await probe.probe(media.video), tmp_path, bazarr=Bazarr(), transcription_ok=True
    )
    assert plan.primary.kind is SourceKind.HYBRID
    assert plan.reference is not None and plan.reference.kind is SourceKind.BAZARR
    assert plan.primary.label == "Whisper + Bazarr · bazarr.fr.srt"


async def test_forced_hybrid_kind_without_transcription_fails(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path, force_kind=SourceKind.HYBRID)
    assert caught.value.code == "source_unavailable"
    assert caught.value.message.endswith("hybrid: transcription is not configured")


async def test_forced_hybrid_kind_without_a_text_track_fails_with_the_reason(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    """Issue #37: a forced Hybrid source never falls back to Whisper alone; the error names the
    same-language image track Hybrid cannot use."""
    media = synth_media_factory("image_only")
    result = await probe.probe(media.video)
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path, force_kind=SourceKind.HYBRID, transcription_ok=True)
    assert caught.value.code == "source_unavailable"
    message = caught.value.message
    assert "hybrid: no enabled text subtitle source has an accepted French track" in message
    assert "PGS" in message and "need OCR" in message
    assert "bazarr: no Bazarr connection is configured" in message


async def test_job_with_whisper_down_falls_through_to_the_sidecar(pipeline: Pipeline) -> None:
    """Acceptance 1 at the job level: the transcription check fails, so select rebuilds the
    plan without Whisper and the default order reaches the sidecar."""
    media = pipeline.media("sidecar_only")
    pipeline.whisper.fail("GET *", times=None)  # the server check answers HTTP 500
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "sidecar"
    assert [w["code"] for w in job.warnings or []] == ["transcription_unavailable"]
    assert pipeline.whisper.calls_to("POST", "/v1/audio/transcriptions") == []


REORDERED = [
    {"kind": "hybrid", "enabled": True},
    {"kind": "sidecar", "enabled": True},
    {"kind": "embedded", "enabled": False},
    {"kind": "bazarr", "enabled": True},
    {"kind": "whisper", "enabled": True},
    {"kind": "ocr", "enabled": False},
]


async def test_settings_reorder_and_toggle_are_saved(app: FastAPI, setup_done: SetupDone) -> None:
    """Acceptance 6 over HTTP: PUT /settings/sources stores the new order and the toggles; a
    list without every kind is refused; the route needs the API key."""
    async with make_client(app, api_key=setup_done.api_key) as http:
        current = (await http.get("/api/v1/settings/sources")).json()
        assert current["hybrid"]["minConfidence"] == 0.75
        body = current | {"priority": REORDERED, "hybrid": current["hybrid"] | {"batchSize": 10}}
        response = await http.put("/api/v1/settings/sources", json=body)
        assert response.status_code == 200, response.text
        saved = (await http.get("/api/v1/settings/sources")).json()
        assert saved["priority"] == REORDERED
        assert saved["hybrid"]["batchSize"] == 10
        bad = await http.put("/api/v1/settings/sources", json=body | {"priority": REORDERED[:2]})
        assert bad.status_code == 422
        schema = (await http.get("/api/v1/settings/schema")).json()
        sources = next(s for s in schema["sections"] if s["name"] == "sources")["schema"]
        assert sources["properties"]["priority"]["x-widget"] == "source-priority"
        assert sources["properties"]["hybrid"]["x-group"] == "Hybrid"
    async with make_client(app) as anon:
        assert (await anon.get("/api/v1/settings/sources")).status_code == 401
        assert (await anon.put("/api/v1/settings/sources", json=body)).status_code == 401


async def test_disabled_kind_is_never_used_by_a_job(pipeline: Pipeline) -> None:
    """Acceptance 6 at the job level: embedded is disabled, so the hybrid reference is the
    sidecar although the file has an accepted embedded track."""
    await pipeline.configure(sources={"priority": REORDERED})
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "hybrid"
    async with session_scope() as session:
        select = await session.get(JobStage, (job.id, "select"))
    assert select is not None
    assert select.data["label"] == "Whisper + Sidecar · fr.srt · SubRip · French"
    assert {"kind": "embedded", "reason": "disabled"} in select.data["skipped"]


@pytest.fixture
async def synced(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> httpx2.AsyncClient:
    await media_management(roots=[arr_library.media_root])
    await add_connection("radarr", radarr_url)
    async with make_client(app, api_key=setup_done.api_key) as http:
        response = await http.post("/api/v1/library/sync", json={"full": True})
        job = await wait_status(response.json()["id"], "completed", "failed", timeout=20)
        assert job.status == "completed", job.error_message
    return make_client(app, api_key=setup_done.api_key)


async def test_title_then_connection_then_global_priority(synced: httpx2.AsyncClient) -> None:
    """Acceptance 7: the title's override wins over its connection's, which wins over
    ``sources.priority`` (01-architecture.md section 4.4), seen through GET /probe."""
    await put_settings(
        "languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}, {"code": "es"}]
    )
    await put_settings("transcription", backend="remote", remote={"baseUrl": "http://127.0.0.1:9"})
    async with synced as http:
        page = (await http.get("/api/v1/movies")).json()
        film = next(m for m in page["records"] if m["title"] == "Le Dernier Croissant")
        path = film["file"]["path"]

        async def primary() -> str:
            response = await http.get("/api/v1/probe", params={"videoPath": path})
            assert response.status_code == 200, response.text
            kind: str = response.json()["plan"]["primary"]["kind"]
            return kind

        assert await primary() == "hybrid"  # global default order

        (connection,) = (await http.get("/api/v1/connections")).json()
        config = connection["config"] | {
            "sourcePriorityOverride": [
                {"kind": "sidecar", "enabled": True},
                {"kind": "hybrid", "enabled": True},
            ]
        }
        body = {"name": connection["name"], "enabled": True, "config": config}
        response = await http.put(f"/api/v1/connections/{connection['id']}", json=body)
        assert response.status_code == 200, response.text
        assert await primary() == "sidecar"

        url = f"/api/v1/movies/{film['id']}"
        title = {"sourcePriorityOverride": [{"kind": "whisper", "enabled": True}]}
        assert (await http.put(url, json=title)).status_code == 200
        assert await primary() == "whisper"

        assert (await http.put(url, json={"sourcePriorityOverride": None})).status_code == 200
        assert await primary() == "sidecar"
        config["sourcePriorityOverride"] = None
        body["config"] = config
        response = await http.put(f"/api/v1/connections/{connection['id']}", json=body)
        assert response.status_code == 200, response.text
        assert await primary() == "hybrid"
