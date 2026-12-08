"""Source selection: availability per kind, the priority walk, forced kinds and tracks,
disabled kinds, title overrides, the native reference track and the job-level outcome
(01-architecture.md section 4.4, spec section 4, lessons 1 and 2)."""

import contextlib
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.errors import ParlarrError
from parlarr.core.languages import get_language
from parlarr.core.models import SourceCue
from parlarr.db.models.jobs import JobStage
from parlarr.db.models.pipeline import ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.library import estimates
from parlarr.library.estimates import ItemEstimate, estimate_item
from parlarr.pipeline import select
from parlarr.pipeline.context import PipelineSnapshot
from parlarr.pipeline.select import TitleOverrides, build_plan, effective_priority
from parlarr.settings.sections.sources import SourceKind, SourcePriorityItem
from parlarr.sources import ocr, probe
from parlarr.sources.models import ProbeResult, TrackInfo, TrackKind, TrackRef, TrackVerdict
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory
from tests.synth.media import _sdh, write_srt
from tests.synth.timeline import FORCED, script

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

FRENCH = get_language("fr")


def snapshot(**sections: dict[str, Any]) -> PipelineSnapshot:
    data: dict[str, Any] = {name: {} for name in PipelineSnapshot.model_fields}
    data["languages"] = {"native_language": "en", "learning_languages": [{"code": "fr"}]}
    return PipelineSnapshot.model_validate(data | sections)


def priority(*disabled: SourceKind, ocr_on: bool = False) -> list[SourcePriorityItem]:
    return [
        SourcePriorityItem(
            kind=kind,
            enabled=kind not in disabled and (kind is not SourceKind.OCR or ocr_on),
        )
        for kind in SourceKind
    ]


async def plan_for(
    result: ProbeResult,
    tmp_path: Path,
    *,
    order: list[SourcePriorityItem] | None = None,
    transcription_ok: bool = False,
    snap: PipelineSnapshot | None = None,
    **kwargs: Any,
) -> select.SourcePlan:
    assert FRENCH is not None
    work_dir = kwargs.pop("work_dir", tmp_path / "work")
    tracks = work_dir / "tracks" if work_dir else None
    return await build_plan(
        result,
        FRENCH,
        order or priority(),
        snap or snapshot(),
        transcription_ok=transcription_ok,
        bazarr=kwargs.pop("bazarr", None),
        force_kind=kwargs.pop("force_kind", None),
        force_track=kwargs.pop("force_track", None),
        track_cues=await select.read_track_cues(result, tracks) if tracks else None,
        work_dir=tracks,
    )


def add_forced_sidecar(video: Path) -> Path:
    forced = [(a, b, line["text"]) for k, (a, b, line) in enumerate(script("fr")) if k in FORCED]
    path = video.with_name(f"{video.stem}.fr.forced.srt")
    write_srt(path, forced)
    return path


async def test_full_file_prefers_the_accepted_embedded_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    plan = await plan_for(
        await probe.probe(media.video),
        tmp_path,
        order=priority(SourceKind.HYBRID),
        transcription_ok=True,
    )
    assert plan.primary.kind is SourceKind.EMBEDDED
    assert plan.primary.ref == TrackRef(origin="embedded", stream_index=media.streams["fr"])
    assert [f.kind for f in plan.fallbacks] == [SourceKind.SIDECAR, SourceKind.WHISPER]
    reasons = {s.kind: s.reason for s in plan.skipped}
    assert reasons[SourceKind.HYBRID] == "disabled"
    assert reasons[SourceKind.BAZARR] == "no Bazarr connection is configured"
    assert reasons[SourceKind.OCR] == "disabled"
    assert plan.audio_stream_index == media.streams["audio"]
    assert plan.native_reference is None


async def test_disabled_kind_is_never_used(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    plan = await plan_for(
        await probe.probe(media.video), tmp_path, order=priority(SourceKind.EMBEDDED)
    )
    assert plan.primary.kind is SourceKind.SIDECAR
    assert plan.primary.ref is not None and plan.primary.ref.path == str(media.sidecars["fr.srt"])
    assert {s.kind: s.reason for s in plan.skipped}[SourceKind.EMBEDDED] == "disabled"


async def test_lesson1_select_skips_forced_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory("audio_only")
    add_forced_sidecar(media.video)
    result = await probe.probe(media.video)
    plan = await plan_for(result, tmp_path, transcription_ok=True)
    assert plan.primary.kind is SourceKind.WHISPER
    sidecar = {s.kind: s.reason for s in plan.skipped}[SourceKind.SIDECAR]
    assert "Marked as forced in the file name" in sidecar
    no_whisper = snapshot(transcription={"backend": "none"})
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path, snap=no_whisper)
    assert caught.value.code == "source_unavailable"
    assert "Marked as forced in the file name" in caught.value.message
    assert "whisper: transcription is not configured" in caught.value.message


async def test_lesson2_ocr_used_only_when_enabled(
    synth_media_factory: SynthFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def installed() -> set[str]:
        return {"eng", "fra"}

    monkeypatch.setattr(ocr, "tesseract_languages", installed)
    media = synth_media_factory("image_only")
    result = await probe.probe(media.video)
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path)  # OCR is off by default
    assert "ocr: disabled" in caught.value.message
    plan = await plan_for(result, tmp_path, order=priority(ocr_on=True))
    assert plan.primary.kind is SourceKind.OCR
    assert plan.primary.ref == TrackRef(origin="embedded", stream_index=media.streams["pgs"])

    async def missing() -> None:
        return None

    monkeypatch.setattr(ocr, "tesseract_languages", missing)
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path, order=priority(ocr_on=True))
    assert "ocr: OCR needs tesseract with French language data" in caught.value.message


async def test_forced_kind_has_no_fallback(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    plan = await plan_for(result, tmp_path, force_kind=SourceKind.SIDECAR, transcription_ok=True)
    assert plan.primary.kind is SourceKind.SIDECAR
    assert plan.fallbacks == []
    with pytest.raises(ParlarrError) as caught:
        await plan_for(result, tmp_path, force_kind=SourceKind.WHISPER)
    assert caught.value.message.endswith("whisper: transcription is not configured")


async def test_forced_track_is_used_even_when_the_gate_rejects_it(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    forced = TrackRef(origin="embedded", stream_index=media.streams["fr_forced"])
    plan = await plan_for(result, tmp_path, force_track=forced)
    assert plan.primary.ref == forced
    verdict = next(v for v in plan.verdicts if v.ref == forced)
    assert not verdict.accepted
    with pytest.raises(ParlarrError, match="not a embedded text track"):
        await plan_for(result, tmp_path, force_track=TrackRef(origin="embedded", stream_index=99))


async def test_bazarr_lookup_supplies_a_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory("audio_only")
    downloaded = tmp_path / "work" / "tracks" / "bazarr.fr.srt"

    class Bazarr:
        async def find(
            self, result: ProbeResult, language: str, work_dir: Path | None, *, search: bool
        ) -> TrackRef:
            assert language == "fr"
            assert work_dir == downloaded.parent  # the tracks/ folder acquire reads from
            return TrackRef(origin="bazarr", path=str(downloaded))

    plan = await plan_for(await probe.probe(media.video), tmp_path, bazarr=Bazarr())
    assert plan.primary.kind is SourceKind.BAZARR
    assert plan.primary.label == "Bazarr · bazarr.fr.srt"


class RecordingBazarr:
    """Has a subtitle for every file and records the ``search`` flag of each lookup."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.searches: list[bool] = []

    async def find(
        self, result: ProbeResult, language: str, work_dir: Path | None, *, search: bool
    ) -> TrackRef:
        self.searches.append(search)
        return TrackRef(origin="bazarr", path=str(self.path))


@pytest.mark.parametrize(
    ("variant", "transcription_ok", "kind", "searches"),
    [
        ("full", False, SourceKind.EMBEDDED, [False]),  # a display-only fallback: listed only
        ("full", True, SourceKind.HYBRID, [False]),  # embedded is the reference
        ("audio_only", False, SourceKind.BAZARR, [True]),  # the primary
        ("audio_only", True, SourceKind.HYBRID, [True, False]),  # the reference, then a fallback
    ],
)
async def test_bazarr_is_searched_only_as_the_primary_or_hybrid_reference(
    synth_media_factory: SynthFactory,
    tmp_path: Path,
    variant: str,
    transcription_ok: bool,
    kind: SourceKind,
    searches: list[bool],
) -> None:
    """Issue #130: listing the fallbacks never lets the lookup search (or wait for a search)."""
    media = synth_media_factory(variant)
    bazarr = RecordingBazarr(tmp_path / "bazarr.fr.srt")
    plan = await plan_for(
        await probe.probe(media.video), tmp_path, bazarr=bazarr, transcription_ok=transcription_ok
    )
    assert plan.primary.kind is kind
    assert bazarr.searches == searches
    assert SourceKind.BAZARR in {c.kind for c in plan.fallbacks} or kind is SourceKind.BAZARR


def verdict(ref: TrackRef, cue_count: int | None) -> TrackVerdict:
    return TrackVerdict(
        ref=ref,
        language="fr",
        accepted=True,
        usable_as="text",
        reasons=[],
        cue_count=cue_count,
        reference_cue_count=None,
        language_share=None,
        bilingual=False,
        label="Invented track",
        provisional=cue_count is None,
    )


async def stored_verdicts(video_path: str, language: str) -> list[TrackVerdict]:
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, video_path)
        assert row is not None
        return [TrackVerdict.model_validate(v) for v in row.verdicts[language]]


async def test_save_verdicts_keeps_the_cue_count_a_job_read(job_db: None) -> None:
    """Issue #130: a preview that judges an embedded track on metadata (no count) keeps the
    stored count; a count of its own (a sidecar read again) replaces it, and stored verdicts
    an older version wrote are simply replaced."""
    embedded = TrackRef(origin="embedded", stream_index=2)
    sidecar = TrackRef(origin="sidecar", path="/invented/film.fr.srt")
    async with session_scope() as session:
        session.add(ProbeResultRow(video_path="/invented/film.mkv", size=1, mtime_ns=1, data={}))
    hinted = verdict(embedded, 28).model_copy(update={"provisional": True})  # a count hint
    await select.save_verdicts("/invented/film.mkv", "fr", [hinted, verdict(sidecar, 30)])
    await select.save_verdicts(
        "/invented/film.mkv", "fr", [verdict(embedded, None), verdict(sidecar, 31)]
    )
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, "/invented/film.mkv")
        assert row is not None
        saved = [TrackVerdict.model_validate(v) for v in row.verdicts["fr"]]
        row.verdicts = {"fr": [{"written": "by an older version"}]}
    assert [(v.cue_count, v.provisional) for v in saved] == [(28, True), (31, False)]
    await select.save_verdicts("/invented/film.mkv", "fr", [verdict(embedded, None)])
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, "/invented/film.mkv")
        assert row is not None and row.verdicts["fr"][0]["cueCount"] is None


async def test_save_verdicts_never_replaces_a_job_verdict_with_a_provisional_one(
    job_db: None,
) -> None:
    """Issue #175: a job read the bilingual track and accepted it; a later preview judging the
    same track on metadata (provisional, rejected) leaves the job's verdict in place. A final
    verdict replaces a final one, and a provisional one replaces a provisional one."""
    video = "/invented/film.mkv"
    bilingual = TrackRef(origin="embedded", stream_index=3)
    other = TrackRef(origin="embedded", stream_index=4)
    async with session_scope() as session:
        session.add(ProbeResultRow(video_path=video, size=1, mtime_ns=1, data={}))
    job = verdict(bilingual, 28).model_copy(update={"bilingual": True})
    await select.save_verdicts(video, "fr", [job, verdict(other, None)])
    preview = verdict(bilingual, None).model_copy(update={"accepted": False, "usable_as": "none"})
    rejected = verdict(other, None).model_copy(update={"accepted": False, "usable_as": "none"})
    await select.save_verdicts(video, "fr", [preview, rejected])
    kept, replaced = await stored_verdicts(video, "fr")
    assert kept == job
    assert (replaced.accepted, replaced.provisional) == (False, True)
    final = job.model_copy(update={"accepted": False, "cue_count": 27})
    await select.save_verdicts(video, "fr", [final, rejected])
    assert (await stored_verdicts(video, "fr"))[0] == final


async def test_save_verdicts_lets_a_provisional_sidecar_verdict_replace_a_final_one(
    job_db: None,
) -> None:
    """A sidecar is keyed by its path alone: Bazarr may replace a rejected partial file with a
    full one at the same path without changing the video, so a preview's provisional verdict on
    the new content replaces the job's final rejection."""
    video = "/invented/film.mkv"
    sidecar = TrackRef(origin="sidecar", path="/invented/film.fr.srt")
    async with session_scope() as session:
        session.add(ProbeResultRow(video_path=video, size=1, mtime_ns=1, data={}))
    job = verdict(sidecar, 3).model_copy(update={"accepted": False, "usable_as": "none"})
    await select.save_verdicts(video, "fr", [job])
    preview = verdict(sidecar, 30).model_copy(update={"provisional": True})
    await select.save_verdicts(video, "fr", [preview])
    assert await stored_verdicts(video, "fr") == [preview]


async def test_each_track_read_takes_the_ffmpeg_slot_after_a_checkpoint(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    seen: list[str] = []

    async def checkpoint() -> None:
        seen.append("checkpoint")

    @contextlib.asynccontextmanager
    async def limiter() -> AsyncIterator[None]:
        seen.append("enter")
        yield
        seen.append("exit")

    cues, errors = await select.read_track_cues(
        result, tmp_path, checkpoint=checkpoint, limiter=limiter
    )
    reads = len(cues) + len(errors)
    assert reads > 1
    assert seen == ["checkpoint", "enter", "exit"] * reads


async def test_reference_mode_picks_the_native_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    snap = snapshot(translation={"reference_mode": True})
    plan = await plan_for(await probe.probe(media.video), tmp_path, snap=snap)
    assert plan.native_reference == TrackRef(origin="embedded", stream_index=media.streams["en"])


async def test_metadata_only_plan_reads_no_track(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    plan = await plan_for(await probe.probe(media.video), tmp_path, work_dir=None)
    assert plan.primary.kind is SourceKind.EMBEDDED
    assert not (tmp_path / "work").exists()


@pytest.fixture
def overrides() -> Iterator[dict[str, TitleOverrides]]:
    table: dict[str, TitleOverrides] = {}

    async def lookup(video_path: str, session: AsyncSession) -> TitleOverrides:
        return table.get(video_path, TitleOverrides())

    select.set_title_override_lookup(lookup)
    yield table
    select.set_title_override_lookup(select._no_overrides)


async def test_effective_priority_order(overrides: dict[str, TitleOverrides], job_db: None) -> None:
    default = priority()
    title = priority(SourceKind.EMBEDDED)
    connection = priority(SourceKind.SIDECAR)
    async with session_scope() as session:
        assert await effective_priority("/v.mkv", session, default) == default
        overrides["/v.mkv"] = TitleOverrides(connection_priority=connection)
        assert await effective_priority("/v.mkv", session, default) == connection
        overrides["/v.mkv"] = TitleOverrides(title_priority=title, connection_priority=connection)
        assert await effective_priority("/v.mkv", session, default) == title


async def test_job_uses_whisper_when_only_a_forced_track_exists(pipeline: Pipeline) -> None:
    """Acceptance 2: select rejects the forced track and uses Whisper; without Whisper the job
    fails with source_unavailable listing both reasons."""
    media = pipeline.media("audio_only")
    add_forced_sidecar(media.video)
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "whisper"
    assert len(pipeline.whisper.calls_to("POST", "/v1/audio/transcriptions")) == 1
    async with session_scope() as session:
        stage = await session.get(JobStage, (job.id, "select"))
    assert stage is not None
    assert any("forced" in s["reason"] for s in stage.data["skipped"] if s["kind"] == "sidecar")
    (warning,) = [w for w in job.warnings or [] if w["code"] == "hybrid_skipped"]
    assert "Marked as forced in the file name" in warning["message"]

    await pipeline.configure(transcription={"backend": "none"})
    failed = await pipeline.generate(media.video, language="fr", regenerate=True)
    assert failed.status == "failed"
    assert failed.error_code == "source_unavailable"
    assert "Marked as forced in the file name" in (failed.error_message or "")
    assert "transcription is not configured" in (failed.error_message or "")
    async with session_scope() as session:
        rows = await session.scalars(sa.select(JobStage).where(JobStage.job_id == failed.id))
        status = {row.stage: row.status for row in rows}
    assert status["select"] == "failed"


def _moved_first(kind: SourceKind | None) -> list[dict[str, Any]]:
    order = [kind] if kind else []
    order += [k for k in SourceKind if k is not kind]
    return [{"kind": k.value, "enabled": k is not SourceKind.OCR} for k in order]


_SELECTED = {
    ("full", None): SourceKind.HYBRID,
    ("sidecar_only", None): SourceKind.HYBRID,
    ("audio_only", None): SourceKind.WHISPER,
    ("full", SourceKind.SIDECAR): SourceKind.SIDECAR,
    ("sidecar_only", SourceKind.SIDECAR): SourceKind.SIDECAR,
    ("audio_only", SourceKind.SIDECAR): SourceKind.WHISPER,
}


@pytest.mark.parametrize("variant", ["full", "sidecar_only", "audio_only"])
@pytest.mark.parametrize("first", [None, SourceKind.SIDECAR], ids=["default", "sidecar-first"])
async def test_lesson10_estimate_plans_the_kind_the_job_selects(
    pipeline: Pipeline, variant: str, first: SourceKind | None
) -> None:
    """Issue #95: the estimate's source kind is the kind the generate job selects, before and
    after the file's probe is stored; a Hybrid job costs within the estimate's bounds (its
    transcription and fusion pass included)."""
    await pipeline.configure(sources={"priority": _moved_first(first)})
    media = pipeline.media(variant)
    path = str(media.video.resolve())

    async def estimate() -> ItemEstimate:
        async with session_scope() as session:
            return await estimate_item(path, "fr", session)

    unprobed = await estimate()  # no stored probe: the sidecars from a directory listing
    await select.probe_video(media.video)  # what a library probe job stores
    probed = await estimate()
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    kind = SourceKind(job.result["source_kind"])
    assert kind is _SELECTED[variant, first]
    assert unprobed.source_kind is kind and probed.source_kind is kind
    # Issue #37: Hybrid ranks above Whisper here, so a Whisper job says why Hybrid was not used.
    hybrid_skipped = [w for w in job.warnings or [] if w["code"] == "hybrid_skipped"]
    assert len(hybrid_skipped) == (kind is SourceKind.WHISPER)
    if kind in (SourceKind.HYBRID, SourceKind.WHISPER):  # the transcription time is included
        assert probed.duration_seconds > probed.cue_count * estimates.DEFAULT_TRANSLATE_S_PER_CUE
    if kind is SourceKind.HYBRID:
        cost = job.result["cost_usd"]
        assert probed.low_usd is not None and probed.high_usd is not None
        assert probed.low_usd <= cost <= probed.high_usd, (probed, cost)


# --- the coverage reference of a Whisper job (issue #38) ---


def subtitle(index: int, language: str, title: str | None = None, **flags: bool) -> TrackInfo:
    return TrackInfo(
        index=index,
        kind=TrackKind.SUBTITLE,
        codec="subrip",
        language=language,
        raw_language=language,
        title=title,
        forced=flags.get("forced", False),
        default=False,
        hearing_impaired=flags.get("hearing_impaired", False),
        is_text=True,
        is_image=False,
    )


def lines(field: str, count: int = 28) -> list[SourceCue]:
    """The synthetic timeline's French ``text`` or English ``natural`` lines."""
    return [
        SourceCue(index=k, start_ms=a, end_ms=b, text=line[field])
        for k, (a, b, line) in enumerate(script("fr", count))
    ]


def coverage_reference(
    *tracks: tuple[TrackInfo, list[SourceCue]], language: str = "fr"
) -> tuple[str, list[Any]] | None:
    """Gate a hand-built probe holding ``tracks`` (in order) and choose its reference."""
    result = ProbeResult(
        video_path="/media/movies/Invented Film (2021).mkv",
        size=1,
        mtime_ns=1,
        duration_ms=60_000,
        format_name="matroska",
        tracks=[track for track, _ in tracks],
        sidecars=[],
    )
    cues = {f"embedded:{track.index}": track_cues for track, track_cues in tracks}
    snap = snapshot()
    verdicts = select.evaluate(result, language, snap, cues, {}, ocr_ok=False)
    junk = snap.processing.hallucination.junk_patterns
    return select.coverage_reference(result, verdicts, cues, language, junk)


def test_coverage_reference_prefers_a_full_track_then_the_language_then_dialogue() -> None:
    forced = subtitle(2, "fr", forced=True)
    signs = subtitle(3, "fr", title="Signs")
    english = subtitle(4, "en", title="English")
    french = subtitle(5, "fr", title="Français")
    sdh = subtitle(6, "en", "English SDH", hearing_impaired=True)
    # A forced track or one titled with a gate keyword is partial, whatever its language or size.
    chosen = coverage_reference(
        (forced, lines("text")), (signs, lines("text")), (english, lines("natural", 10))
    )
    assert chosen is not None and chosen[0].startswith("Embedded #4 ")
    # The job's language wins over more cues in another language; the cue times are kept.
    chosen = coverage_reference((english, lines("natural")), (french, lines("text", 12)))
    assert chosen is not None and chosen[0].startswith("Embedded #5 ")
    assert [(c.start_ms, c.end_ms) for c in chosen[1]] == [
        (c.start_ms, c.end_ms) for c in lines("text", 12)
    ]
    # Otherwise the most dialogue after cleaning: the synthetic SDH track keeps 23 of 28 cues,
    # so a plain 28-cue track beats it although the SDH track comes first.
    sdh_text = _sdh([(c.start_ms, c.end_ms, c.text) for c in lines("natural")])
    sdh_cues = [
        c.model_copy(update={"text": t})
        for c, (_, _, t) in zip(lines("natural"), sdh_text, strict=True)
    ]
    chosen = coverage_reference((sdh, sdh_cues))
    assert chosen is not None and len(chosen[1]) == 23
    chosen = coverage_reference((sdh, sdh_cues), (english, lines("natural")))
    assert chosen is not None and chosen[0].startswith("Embedded #4 ") and len(chosen[1]) == 28
    # Any language will do when it is the only one; no dialogue left means no reference.
    assert coverage_reference((english, lines("natural")), language="ja") is not None
    tags = [c.model_copy(update={"text": "[door slams]"}) for c in lines("text")]
    assert coverage_reference((french, tags)) is None
    assert coverage_reference() is None
