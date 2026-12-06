"""Cost and time estimates (02-contracts.md section 12, spec section 1 lesson 10)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db import session as db_session
from parlarr.db.models.jobs import JobStage
from parlarr.db.models.library import Connection, Movie
from parlarr.db.models.pipeline import ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.integrations.bazarr import SEARCH_WAIT_SECONDS
from parlarr.library import estimates, overrides
from parlarr.library.estimates import ItemEstimate, estimate_item, estimate_items, total
from parlarr.pipeline import select
from parlarr.pipeline.cli import DEFAULT_AVG_CHARS
from parlarr.settings.sections.sources import SourceKind
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.service import get_service
from parlarr.sources import ocr
from parlarr.translate.cost import estimate_translation
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import make_job, put_settings, wait_status
from tests.plugins.recommendations import Library, add_output, make_library, store_probe

pytestmark = pytest.mark.anyio


async def estimate(path: str, language: str = "fr") -> ItemEstimate:
    async with session_scope() as session:
        return await estimate_item(path, language, session)


async def whisper_configured() -> None:
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})


async def test_cue_count_comes_from_the_accepted_text_track(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=1234)
    result = await estimate(media.path)
    assert result.cue_count == 1234 and result.source_kind is SourceKind.EMBEDDED
    assert result.cost_usd is not None and result.cost_usd > 0
    assert result.low_usd == pytest.approx(result.cost_usd * 0.7)
    assert result.high_usd == pytest.approx(result.cost_usd * 1.5)
    # No transcription for a text source: translation time only (default speed).
    assert result.duration_seconds == round(1234 * estimates.DEFAULT_TRANSLATE_S_PER_CUE)


async def test_runtime_fallback_and_whisper_time(library: Library) -> None:
    _, media = await library.movie("Invented Film", runtime_ms=6_000_000)  # 100 minutes
    assert media
    unplanned = await estimate(media.path)
    assert (unplanned.cue_count, unplanned.source_kind) == (1400, None)  # nothing configured
    await whisper_configured()
    planned = await estimate(media.path)
    assert planned.source_kind is SourceKind.WHISPER
    assert planned.duration_seconds == round(
        6000 * estimates.DEFAULT_TRANSCRIBE_FACTOR + 1400 * estimates.DEFAULT_TRANSLATE_S_PER_CUE
    )


async def bazarr_connection(**config: Any) -> None:
    async with session_scope() as session:
        session.add(Connection(kind="bazarr", name="Bazarr", enabled=True, config=config))


async def test_bazarr_is_not_assumed_and_its_search_wait_is_in_the_time(library: Library) -> None:
    """Issue #130: an enabled Bazarr connection no longer turns a file without text into a
    Hybrid estimate (the job runs Whisper unless a search finds a subtitle); the job's search
    for it adds its worst-case wait to the time, and only when the connection searches."""
    _, media = await library.movie("Invented Film")
    assert media
    await whisper_configured()
    whisper = await estimate(media.path)
    await bazarr_connection()  # search_on_missing defaults to True
    searched = await estimate(media.path)
    assert searched.source_kind is SourceKind.WHISPER
    assert (searched.cue_count, searched.cost_usd) == (whisper.cue_count, whisper.cost_usd)
    assert searched.duration_seconds == whisper.duration_seconds + round(SEARCH_WAIT_SECONDS)
    async with session_scope() as session:
        await session.execute(sa.update(Connection).values(config={"search_on_missing": False}))
    assert (await estimate(media.path)).duration_seconds == whisper.duration_seconds


async def test_no_bazarr_wait_when_bazarr_is_only_a_fallback(library: Library) -> None:
    """Issue #130: an accepted embedded track makes Hybrid the plan with that track as its
    reference; Bazarr comes later in the list, so the job only lists it (no search, no wait)."""
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=900)
    await whisper_configured()
    without = await estimate(media.path)
    await bazarr_connection()
    listed = await estimate(media.path)
    assert listed.source_kind is SourceKind.HYBRID
    assert listed == without


async def test_reference_cue_count_comes_before_the_runtime(library: Library) -> None:
    """Issue #130: a planned track whose own count is unknown uses its reference count (the
    most cues of another text track) rather than a count guessed from the runtime."""
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=900)
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, media.path)
        assert row is not None
        (verdict,) = row.verdicts["fr"]
        row.verdicts = {"fr": [verdict | {"cueCount": None, "referenceCueCount": 640}]}
    result = await estimate(media.path)
    assert (result.source_kind, result.cue_count) == (SourceKind.EMBEDDED, 640)


async def test_lesson2_ocr_only_when_enabled(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="image")
    asked: list[bool] = []

    async def installed() -> set[str]:
        asked.append(True)
        return {"fra"}

    monkeypatch.setattr(ocr, "tesseract_languages", installed)
    assert (await estimate(media.path)).source_kind is None  # OCR is off by default
    assert not asked  # tesseract is not asked when no list enables OCR
    priority = [
        {"kind": kind, "enabled": True}
        for kind in ("embedded", "sidecar", "bazarr", "hybrid", "whisper", "ocr")
    ]
    await put_settings("sources", priority=priority)
    assert (await estimate(media.path)).source_kind is SourceKind.OCR
    async with session_scope() as session:
        found = await estimate_items([(media.path, "fr")] * 3, session)
    assert [e.source_kind for e in found] == [SourceKind.OCR] * 3
    assert len(asked) == 2  # once per estimate_items call, not once per file


async def test_default_priority_plans_hybrid_with_transcription_and_fusion(
    library: Library,
) -> None:
    """Issue #95: with transcription configured, the default list (Hybrid first) runs Hybrid on a
    file with an accepted text track, so the estimate adds the transcription time and the fusion
    pass instead of reporting the text track with no transcription."""
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=800)
    text = await estimate(media.path)
    assert (text.source_kind, text.cue_count) == (SourceKind.EMBEDDED, 800)
    await whisper_configured()
    hybrid = await estimate(media.path)
    assert (hybrid.source_kind, hybrid.cue_count) == (SourceKind.HYBRID, 800)  # reference cues
    assert hybrid.duration_seconds == round(
        6000 * estimates.DEFAULT_TRANSCRIBE_FACTOR + 800 * estimates.DEFAULT_TRANSLATE_S_PER_CUE
    )
    fused = estimate_translation(
        cue_count=800,
        avg_chars=DEFAULT_AVG_CHARS,
        settings=get_service().get_cached(TranslationSettings),
        translit=False,
        hybrid=True,
        source_language="fr",
    )
    assert hybrid.cost_usd == pytest.approx(fused.cost_usd)
    assert (hybrid.cost_usd or 0) > (text.cost_usd or 0)


async def test_hybrid_disabled_plans_the_text_track(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=800)
    await whisper_configured()
    await put_settings("sources", priority=_order("hybrid", disabled=("hybrid", "ocr")))
    result = await estimate(media.path)
    assert result.source_kind is SourceKind.EMBEDDED
    assert result.duration_seconds == round(800 * estimates.DEFAULT_TRANSLATE_S_PER_CUE)
    await put_settings("sources", priority=_order("whisper"))
    assert (await estimate(media.path)).source_kind is SourceKind.WHISPER


async def test_title_then_connection_priority_overrides(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The estimate reads the same per-title and per-connection lists as the pipeline."""
    monkeypatch.setattr(select, "_lookup", overrides.lookup)
    movie, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full")
    await whisper_configured()
    assert (await estimate(media.path)).source_kind is SourceKind.HYBRID
    async with session_scope() as session:
        connection = await session.get(Connection, library.radarr_id)
        assert connection is not None
        connection.config = {**connection.config, "source_priority_override": _order("whisper")}
    assert (await estimate(media.path)).source_kind is SourceKind.WHISPER
    async with session_scope() as session:
        row = await session.get(Movie, movie)
        assert row is not None
        row.source_priority_override = _order("embedded")
    assert (await estimate(media.path)).source_kind is SourceKind.EMBEDDED


async def test_unprobed_file_plans_with_its_sidecar_subtitles(library: Library) -> None:
    """Issue #95: without a stored probe a directory listing finds the sidecar next to the
    video (no ffprobe), so the estimate plans with it instead of falling back to Whisper."""
    _, media = await library.movie("Invented Film")
    assert media
    video = Path(media.path)
    await add_output(video)  # Parlarr's own .fr.learn.ass is never taken for a sidecar
    await whisper_configured()
    assert (await estimate(media.path)).source_kind is SourceKind.WHISPER
    sidecar = video.with_name(f"{video.stem}.fr.srt")
    sidecar.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    assert (await estimate(media.path)).source_kind is SourceKind.HYBRID
    await put_settings("sources", priority=_order("sidecar"))
    assert (await estimate(media.path)).source_kind is SourceKind.SIDECAR


async def test_unprobed_file_in_a_missing_folder(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    Path(media.path).unlink()
    Path(media.path).parent.rmdir()
    await whisper_configured()
    assert (await estimate(media.path)).source_kind is SourceKind.WHISPER


async def test_lesson1_forced_sidecar_is_never_the_estimated_reference(library: Library) -> None:
    """Spec lesson 1: a forced sidecar found by the listing is rejected by the gate, so the
    estimate plans Whisper, not Hybrid with the forced track as reference."""
    _, media = await library.movie("Invented Film")
    assert media
    video = Path(media.path)
    forced = video.with_name(f"{video.stem}.fr.forced.srt")
    forced.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    await whisper_configured()
    assert (await estimate(media.path)).source_kind is SourceKind.WHISPER


def _order(first: str, *, disabled: tuple[str, ...] = ("ocr",)) -> list[dict[str, Any]]:
    """The default list with ``first`` moved to the top (OCR off unless asked)."""
    kinds = [first, *(k.value for k in SourceKind if k.value != first)]
    return [{"kind": kind, "enabled": kind not in disabled} for kind in kinds]


async def test_unknown_price(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await put_settings(
        "translation", models={"translation": {"provider": "anthropic", "model": "invented-model"}}
    )
    result = await estimate(media.path)
    assert (result.cost_usd, result.low_usd, result.high_usd) == (None, None, None)
    assert result.cue_count == 1400


async def test_speed_factors_come_from_history(library: Library) -> None:
    _, media = await library.movie("Invented Film", runtime_ms=6_000_000)
    _, done = await library.movie("Invented Earlier Film")
    assert media and done
    await store_probe(Path(done.path), duration_ms=3_000_000)  # 3,000 s of audio
    job = await make_job(
        "completed",
        type="generate",
        lane="media",
        video_path=done.path,
        result={"cue_count": 600},
    )
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with session_scope() as session:
        for position, (stage, seconds) in enumerate((("transcribe", 600), ("translate", 120))):
            session.add(
                JobStage(
                    job_id=job.id,
                    stage=stage,
                    position=position,
                    status="completed",
                    started_at=start,
                    finished_at=start + timedelta(seconds=seconds),
                )
            )
    async with session_scope() as session:
        speeds = await estimates.history_speeds(session)
    assert speeds == estimates.Speeds(transcribe_factor=0.2, translate_s_per_cue=0.2)
    await whisper_configured()
    assert (await estimate(media.path)).duration_seconds == round(6000 * 0.2 + 1400 * 0.2)


async def test_transliteration_adds_a_line(library: Library) -> None:
    _, media = await library.movie("Invented Film", language="ja", audio=["ja"])
    assert media
    await put_settings("languages", learningLanguages=[{"code": "ja", "transliteration": False}])
    plain = await estimate(media.path, "ja")
    await put_settings("languages", learningLanguages=[{"code": "ja", "transliteration": True}])
    romanised = await estimate(media.path, "ja")
    assert (romanised.cost_usd or 0) > (plain.cost_usd or 0)


async def test_many_items_and_total(library: Library) -> None:
    _, first = await library.movie("Invented One")
    _, second = await library.movie("Invented Two", runtime_ms=None)
    assert first and second
    async with session_scope() as session:
        found = await estimate_items([(first.path, "fr"), (second.path, None)], session)
    assert [e.cue_count for e in found] == [1400, 1400]
    summed = total(found)
    assert summed.cue_count == 2800
    assert summed.cost_usd == pytest.approx(sum(e.cost_usd or 0 for e in found))
    unknown = total([*found, found[0].model_copy(update={"cost_usd": None})])
    assert unknown.cost_usd is None and unknown.duration_seconds == 3 * found[0].duration_seconds
    assert total([]).source_kind is None


async def test_queries_do_not_grow_with_the_file_count(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The priority overrides are read in bulk, not one lookup per file (no N+1)."""
    monkeypatch.setattr(select, "_lookup", overrides.lookup)
    files = [(await library.movie(f"Invented {n}"))[1] for n in range(6)]
    paths = [(f.path, "fr") for f in files if f]
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(args[2])

    engine = db_session._engine
    assert engine is not None
    sa.event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        sizes = []
        for some in (paths[:2], paths):
            statements.clear()
            async with session_scope() as session:
                await estimate_items(some, session)
            sizes.append(len(statements))
    finally:
        sa.event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert sizes[0] == sizes[1]


async def test_http_estimate_and_recommendation_share_the_hybrid_plan(
    app: FastAPI, setup_done: SetupDone, tmp_path: Path
) -> None:
    """Issue #95 over HTTP: POST /estimate plans Hybrid for a film with a full text track once
    transcription is configured, and the recommendation's cost and time are that estimate."""
    library = await make_library(tmp_path / "media")
    movie, media = await library.movie("Invented French Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=700)
    await whisper_configured()
    async with make_client(app, api_key=setup_done.api_key) as client:
        response = await client.post("/api/v1/estimate", json={"movieIds": [movie]})
        assert response.status_code == 200, response.text
        [item] = response.json()["items"]
        assert (item["estimate"]["sourceKind"], item["estimate"]["cueCount"]) == ("hybrid", 700)
        run = await client.post("/api/v1/system/tasks/recommendations_refresh/run")
        assert run.status_code == 200, run.text
        job = await wait_status(run.json()["id"], "completed", "failed")
        assert job.status == "completed", job.error_message
        records = (await client.get("/api/v1/recommendations")).json()["records"]
    [film] = [r for r in records if r["titleId"] == movie]
    assert film["estimate"] == item["estimate"]
    cost = next(f for f in film["factors"] if f["name"] == "cost")
    assert f"${item['estimate']['costUsd']:.2f}" in cost["explanation"]
