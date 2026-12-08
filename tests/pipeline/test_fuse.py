"""The ``fuse`` stage (02-contracts.md section 6.6): stage tests with an in-memory job and a fake
fuser, then hybrid jobs against the Whisper and LLM mocks (PR-18 acceptance 2 to 5, lessons 4,
5 and 7)."""

import asyncio
import contextlib
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa

from parlarr.core.models import CueFlag, SourceCue, Transcript, TranscriptSegment, Word
from parlarr.db.models.pipeline import CueSet
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.context import BudgetPaused
from parlarr.jobs.payloads import GeneratePayload, RequestedBy, StageStatus
from parlarr.pipeline.align import AlignedCue
from parlarr.pipeline.cuestore import load_cues
from parlarr.pipeline.models import PreparedCue, SourceChoice
from parlarr.pipeline.stages import fuse as fuse_stage
from parlarr.pipeline.stages.fuse import FuseStage, long_unheard_runs, warn_unheard
from parlarr.pipeline.stages.transcribe import clock
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import TrackRef
from parlarr.translate.base import TokenUsage, TranslationError
from parlarr.translate.fusion import FusedCue, FusionRequest, FusionResult, LlmFuser
from tests.mocks import llm_anthropic
from tests.mocks.llm_responder import fusion_cues
from tests.pipeline.test_stages import FakeJob, context, plan, snapshot
from tests.plugins.jobs import wait_status
from tests.plugins.pipeline import Pipeline
from tests.synth.timeline import script

pytestmark = pytest.mark.anyio

LOW = CueFlag.LOW_CONFIDENCE.value
UNHEARD = "hybrid_unheard"
FUSION_MODEL = "claude-test-review"  # a priced test model other than the translation model
SUBTITLES = [
    SourceCue(index=0, start_ms=1000, end_ms=2600, text="Salut Margaux, t'as vu mon vélo ?"),
    SourceCue(index=1, start_ms=3000, end_ms=4600, text="- Non.\n- Bah ouais, grave."),
    SourceCue(index=2, start_ms=5000, end_ms=9000, text="♪ La la la, on chante ♪"),
    SourceCue(index=3, start_ms=9400, end_ms=11000, text="Tu veux un café ?"),
]


def words(start: int, end: int, text: str) -> list[Word]:
    parts = text.split()
    step = (end - start) // len(parts)
    return [
        Word(start_ms=start + n * step, end_ms=start + (n + 1) * step, text=f" {p}")
        for n, p in enumerate(parts)
    ]


def transcript() -> Transcript:
    """Whisper misheard the name (cue 0), missed the dash and the slang (cue 1), skipped the
    song (cue 2), got cue 3 right and heard a line no subtitle has (at 20 s)."""
    heard = [
        (1100, 2300, "Salut Margot tas vu mon vélo"),
        (3100, 4400, "non bah ouais grave"),
        (9500, 10_000, "Tu veux un café ?"),
        (20_000, 20_600, "Attends-moi là-bas"),
    ]
    return Transcript(
        segments=[
            TranscriptSegment(start_ms=a, end_ms=b, text=f" {t}", words=words(a, b, t))
            for a, b, t in heard
        ]
    )


class FakeFuser:
    """Answers with the subtitle text; records requests; closes like LlmFuser."""

    instances: ClassVar[list[FakeFuser]] = []

    def __init__(self, settings: Any) -> None:
        self.requests: list[FusionRequest] = []
        self.closed = False
        self.fail_on: int | None = None
        FakeFuser.instances.append(self)

    async def fuse_batch(self, request: FusionRequest, *, checkpoint: Any) -> FusionResult:
        self.requests.append(request)
        if self.fail_on in [c.i for c in request.cues]:
            raise TranslationError("cue still invalid", code="translation_failed")
        return FusionResult(
            cues=[FusedCue(i=c.i, text=c.subtitle, notes=[]) for c in request.cues],
            usage=TokenUsage(input_tokens=20, output_tokens=5),
            requests=1,
            model="claude-test-model",
        )

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def fake_fuser(monkeypatch: pytest.MonkeyPatch) -> type[FakeFuser]:
    FakeFuser.instances = []
    monkeypatch.setattr(fuse_stage, "LlmFuser", FakeFuser)
    return FakeFuser


def hybrid_context(tmp_path: Path, **hybrid: Any) -> tuple[Any, FakeJob]:
    source_plan = plan(SourceKind.HYBRID).model_copy(
        update={
            "reference": SourceChoice(
                kind=SourceKind.SIDECAR, ref=TrackRef(origin="sidecar", path="x.srt"), label="x"
            )
        }
    )
    snap = snapshot(
        sources={"hybrid": {"batch_size": 5, **hybrid}},
        translation={"price_table": [{"provider": "anthropic", "model": "claude-haiku-5-5",
                     "input_per_mtok_usd": 0.1, "output_per_mtok_usd": 0.5}]},
    )  # fmt: skip
    ctx, job = context(tmp_path, snap=snap, source_plan=source_plan)
    ctx.work.write_json("transcript.json", transcript())
    ctx.work.write_json("source_cues.json", SUBTITLES)
    return ctx, job


def test_fuse_applies_to_hybrid_plans_only(tmp_path: Path) -> None:
    stage = FuseStage()
    ctx, _ = context(tmp_path)
    assert not stage.applies(ctx)
    ctx.plan = plan(SourceKind.HYBRID)
    assert stage.applies(ctx)


async def test_fused_cues_keep_subtitle_boundaries_with_word_timing_and_confidence(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    ctx, job = hybrid_context(tmp_path)
    summary = await FuseStage().run(ctx)
    cues = ctx.work.read_list("fused.json", PreparedCue)
    (fuser,) = fake_fuser.instances
    assert fuser.closed
    # Cues 1 and 3 have the same letters as heard (no request: the subtitle text, dashes
    # included, stays). Cue 2 was not heard at all.
    assert [[c.i for c in r.cues] for r in fuser.requests] == [[0]]
    assert [c.text for c in cues] == [*(s.text for s in SUBTITLES), "Attends-moi là-bas"]
    assert [c.index for c in cues] == [0, 1, 2, 3, 4]  # renumbered in time order
    first = cues[0]
    assert (first.start_ms, first.end_ms) == (1100, 2300)  # from the words
    assert first.original_text == SUBTITLES[0].text
    assert first.whisper_text == "Salut Margot tas vu mon vélo"
    song = cues[2]
    assert (song.start_ms, song.end_ms) == (5000, 9000)  # subtitle timing kept
    assert (song.confidence, song.whisper_text, song.flags) == (0.0, "", [LOW])
    assert cues[3].confidence == 1.0 and cues[3].flags == []
    extra = cues[4]
    assert (extra.confidence, extra.original_text, extra.flags) == (None, None, [LOW])
    assert extra.whisper_text == "Attends-moi là-bas"
    for cue in cues[:4]:
        assert cue.confidence is not None and 0.0 <= cue.confidence <= 1.0
        assert (LOW in cue.flags) is (cue.confidence < 0.75)
    assert summary == {
        "batches": 1,
        "cues": 5,
        "fusedCues": 1,
        "lowConfidence": sum(1 for c in cues if LOW in c.flags),
        "extraCues": 1,
        "unheardCues": 1,
    }
    assert [(u.task, u.model) for u in job.usage] == [("fusion", "claude-haiku-5-5")]
    assert [c for c, _ in job.warnings if c == UNHEARD] == []  # a lone unheard cue: no warning


async def test_threshold_minimum_duration_and_window_come_from_settings(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    ctx, _ = hybrid_context(tmp_path, min_confidence=0.0, max_offset_ms=10_000)
    ctx.snapshot.processing.segmentation.min_duration_ms = 3000
    await FuseStage().run(ctx)
    cues = ctx.work.read_list("fused.json", PreparedCue)
    assert len(cues) == 4  # the far line now belongs to cue 3 (10 s window)
    assert [LOW in c.flags for c in cues] == [False, False, False, False]
    assert (cues[0].start_ms, cues[0].end_ms) == (1100, 3050)  # stretched, 50 ms before cue 1
    assert (cues[2].start_ms, cues[2].end_ms) == (5000, 9000)  # unheard: subtitle timing
    assert "Attends-moi" in (cues[3].whisper_text or "")


async def test_budget_is_checked_before_every_batch_and_batches_resume(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    ctx, job = hybrid_context(tmp_path, batch_size=5, min_confidence=0.75)
    spans = [(30_000 + k * 2000, 31_500 + k * 2000) for k in range(12)]
    more = [
        SourceCue(index=10 + k, start_ms=a, end_ms=b, text=f"Ligne {k} ici")
        for k, (a, b) in enumerate(spans)
    ]
    heard = [
        TranscriptSegment(start_ms=a, end_ms=b, text=" x", words=words(a, b, f"Ligne {k} la"))
        for k, (a, b) in enumerate(spans)
    ]
    # Two consecutive cues Whisper did not hear, after the song (a lone unheard cue).
    quiet = [
        SourceCue(index=30, start_ms=60_000, end_ms=61_500, text="Chut."),
        SourceCue(index=31, start_ms=62_000, end_ms=63_500, text="Écoute."),
    ]
    ctx.work.write_json("source_cues.json", [*SUBTITLES, *more, *quiet])
    ctx.work.write_json("transcript.json", Transcript(segments=[*transcript().segments, *heard]))
    job.pause_on_budget_call = 2
    with pytest.raises(BudgetPaused):
        await FuseStage().run(ctx)
    assert job.warnings == []  # the paused run leaves no warning
    rows = job.batch_rows["fuse"]
    assert [r.status for r in rows] == [
        StageStatus.COMPLETED,
        StageStatus.PENDING,
        StageStatus.PENDING,
    ]
    assert ctx.work.valid_model("fuse/batch_000.json", FusionResult)
    assert job.budget[0] is not None and job.budget[0] > 0
    job.pause_on_budget_call = None
    await FuseStage().run(ctx)  # resumes from the first incomplete batch
    second = fake_fuser.instances[-1]
    # Inputs: cue 0 and cues 10-21 (cues 1 and 3 match exactly, cue 2 is unheard).
    assert [[c.i for c in r.cues] for r in second.requests] == [
        [14, 15, 16, 17, 18],
        [19, 20, 21],
    ]
    assert len(job.budget) == 4
    # Each check covers only the cues left; the paused one is repeated on resume.
    assert job.budget[0] > job.budget[1] == job.budget[2] > job.budget[3]
    cues = ctx.work.read_list("fused.json", PreparedCue)
    assert len(cues) == 19
    assert job.warnings == [
        (UNHEARD, "Whisper heard nothing from 01:00 to 01:03; the subtitle's 2 lines were used")
    ]  # the resumed run warns exactly once


def aligned_cue(index: int, start: int, end: int, *, heard: bool) -> AlignedCue:
    cue = SourceCue(index=index, start_ms=start, end_ms=end, text=f"Ligne {index}")
    said = words(start, end, cue.text) if heard else []
    return AlignedCue(
        cue=cue, words=said, whisper_text=cue.text if heard else "", agreement=float(heard)
    )


def test_a_single_unheard_cue_is_no_run() -> None:
    aligned = [
        aligned_cue(0, 0, 1000, heard=True),
        aligned_cue(1, 1000, 2000, heard=False),
        aligned_cue(2, 2000, 3000, heard=True),
    ]
    assert long_unheard_runs(aligned) == []


def test_two_runs_split_by_a_heard_cue_with_the_latest_end() -> None:
    aligned = [
        aligned_cue(0, 0, 9000, heard=False),  # ends after the next cue
        aligned_cue(1, 1000, 2000, heard=False),
        aligned_cue(2, 9500, 10_000, heard=True),
        aligned_cue(3, 11_000, 12_000, heard=False),
        aligned_cue(4, 12_500, 13_000, heard=False),
        aligned_cue(5, 13_500, 14_000, heard=False),
    ]
    assert long_unheard_runs(aligned) == [(0, 9000, 2), (11_000, 14_000, 3)]


def test_unheard_runs_sort_cues_by_time_first() -> None:
    aligned = [
        aligned_cue(2, 4000, 5000, heard=False),
        aligned_cue(0, 0, 1000, heard=False),
        aligned_cue(3, 6000, 7000, heard=True),
        aligned_cue(1, 2000, 3000, heard=False),
    ]
    assert long_unheard_runs(aligned) == [(0, 5000, 3)]


async def test_the_five_longest_unheard_stretches_are_named_and_the_rest_summed_up(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    """Seven runs of unheard cues, each split from the next by a heard cue: the five longest
    get a warning each, in time order; one more warning covers the other two."""
    ctx, job = hybrid_context(tmp_path)
    lengths = [3, 2, 5, 2, 4, 6, 3]  # cues per run, 2 s per cue: runs 2 and 4 (2 cues) are short
    cues: list[SourceCue] = []
    heard: list[TranscriptSegment] = []
    at = 60_000
    for run in lengths:
        for _ in range(run):
            cues.append(SourceCue(index=len(cues), start_ms=at, end_ms=at + 1500, text="Chut."))
            at += 2000
        text = f"Bon {len(cues)} alors"
        cues.append(SourceCue(index=len(cues), start_ms=at, end_ms=at + 1500, text=text))
        heard.append(
            TranscriptSegment(start_ms=at, end_ms=at + 1500, text=f" {text}",
                              words=words(at, at + 1500, text))
        )  # fmt: skip
        at += 30_000  # silence between runs keeps every heard word inside its own cue
    ctx.work.write_json("source_cues.json", cues)
    ctx.work.write_json("transcript.json", Transcript(segments=heard))
    summary = await FuseStage().run(ctx)
    messages = [m for c, m in job.warnings if c == UNHEARD]
    starts = [60_000 + sum(n * 2000 + 30_000 for n in lengths[:k]) for k in range(7)]
    named = [
        f"Whisper heard nothing from {clock(starts[k])} to "
        f"{clock(starts[k] + (lengths[k] - 1) * 2000 + 1500)}; the subtitle's {lengths[k]} lines "
        "were used"
        for k in (0, 2, 4, 5, 6)
    ]
    assert messages == [
        *named,
        "Whisper also heard nothing in 2 shorter stretches; the subtitle's 4 lines were used there",
    ]
    assert summary["unheardCues"] == sum(lengths)


def test_one_remaining_stretch_is_named_in_the_singular(tmp_path: Path) -> None:
    ctx, job = hybrid_context(tmp_path)
    aligned = [
        aligned_cue(k * 3 + n, (k * 3 + n) * 1000, (k * 3 + n) * 1000 + 900, heard=n == 2)
        for k in range(6)
        for n in range(3)
    ]  # six runs of two unheard cues, each followed by a heard cue
    warn_unheard(ctx, aligned)
    assert len(job.warnings) == 6
    assert job.warnings[-1] == (
        UNHEARD,
        "Whisper also heard nothing in 1 shorter stretch; the subtitle's 2 lines were used there",
    )


async def test_a_failed_batch_is_marked_and_raised(
    tmp_path: Path, fake_fuser: type[FakeFuser], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FakeFuser.__init__

    def failing(self: FakeFuser, settings: Any) -> None:
        original(self, settings)
        self.fail_on = 0

    monkeypatch.setattr(FakeFuser, "__init__", failing)
    ctx, job = hybrid_context(tmp_path)
    with pytest.raises(TranslationError):
        await FuseStage().run(ctx)
    assert job.batch_rows["fuse"][0].status is StageStatus.FAILED
    assert fake_fuser.instances[0].closed
    assert not ctx.work.exists("fused.json")


async def test_nothing_to_fuse_makes_no_request(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    ctx, _ = hybrid_context(tmp_path)
    ctx.work.write_json("transcript.json", Transcript())
    summary = await FuseStage().run(ctx)
    assert fake_fuser.instances[0].requests == []
    assert summary is not None and summary["batches"] == 0 and summary["unheardCues"] == 4
    cues = ctx.work.read_list("fused.json", PreparedCue)
    assert [c.text for c in cues] == [s.text for s in SUBTITLES]
    assert all(c.confidence == 0.0 and c.flags == [LOW] for c in cues)


async def test_a_stretched_cue_stops_short_of_the_next_one(
    tmp_path: Path, fake_fuser: type[FakeFuser]
) -> None:
    ctx, _ = hybrid_context(tmp_path)
    ctx.work.write_json(
        "source_cues.json",
        [
            SourceCue(index=0, start_ms=10_000, end_ms=10_800, text="Oui."),
            SourceCue(index=1, start_ms=10_900, end_ms=13_000, text="On y va tout de suite."),
        ],
    )
    heard = [(10_100, 10_300, "Oui"), (10_950, 12_600, "On y va tout de suite")]
    ctx.work.write_json(
        "transcript.json",
        Transcript(
            segments=[
                TranscriptSegment(start_ms=a, end_ms=b, text=f" {t}", words=words(a, b, t))
                for a, b, t in heard
            ]
        ),
    )
    await FuseStage().run(ctx)
    cues = ctx.work.read_list("fused.json", PreparedCue)
    # The 1000 ms minimum would end the first cue at 11100, over the second one.
    assert [(c.start_ms, c.end_ms) for c in cues] == [(10_100, 10_900), (10_950, 12_600)]


async def test_alignment_runs_off_the_event_loop(
    tmp_path: Path, fake_fuser: type[FakeFuser], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-37: a slow alignment (hostile reference) must not stall the API or other jobs."""
    real = fuse_stage.align

    def slow_align(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(fuse_stage, "align", slow_align)
    ctx, _ = hybrid_context(tmp_path)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    try:
        await FuseStage().run(ctx)
    finally:
        task.cancel()
    assert ticks >= 10


# --- hybrid jobs against the Whisper and LLM mocks ---


def fusion_requests(pipeline: Pipeline) -> list[list[dict[str, Any]]]:
    out = []
    for call in pipeline.anthropic.calls_to("POST", "/v1/messages"):
        cues = fusion_cues(llm_anthropic._text(call.json()["messages"][-1]["content"]))
        if cues:
            out.append(cues)
    return out


async def cue_set(job_id: int) -> list[Any]:
    async with session_scope() as session:
        row = await session.scalar(sa.select(CueSet).where(CueSet.job_id == job_id))
        assert row is not None and row.source_kind == "hybrid"
        return await load_cues(row.id, session)


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson5_hybrid_keeps_cues_whisper_skipped(pipeline: Pipeline) -> None:
    """Acceptance 2 and 4: Whisper skipped the first cues (a song); the hybrid output still has
    them, flagged low confidence, and every cue has a confidence in 0..1."""
    lines = script("fr")
    pipeline.whisper.drop = {0, 1, 2}
    media = pipeline.media("sidecar_only")
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "hybrid"
    cues = await cue_set(job.id)
    assert len(cues) == len(lines)
    for k in (0, 1, 2):
        assert cues[k].source == lines[k][2]["text"]
        assert (cues[k].confidence, cues[k].whisper_text) == (0.0, "")
        assert LOW in cues[k].flags
        assert (cues[k].start_ms, cues[k].end_ms) == lines[k][:2]
    for cue in cues:
        assert cue.confidence is not None and 0.0 <= cue.confidence <= 1.0
        assert (LOW in cue.flags) is (cue.confidence < 0.75)
    assert job.result["flagged_count"] >= 3
    text = media.video.with_name(f"{media.video.stem}.fr.learn.ass").read_text("utf-8-sig")
    assert lines[0][2]["tokens"][0] in text  # the skipped song cue is rendered
    assert fusion_requests(pipeline) == []  # every heard cue matched its subtitle exactly
    start, end = lines[0][0], max(line[1] for line in lines[:3])
    assert [w for w in job.warnings if w["code"] == UNHEARD] == [
        {
            "code": UNHEARD,
            "message": f"Whisper heard nothing from {clock(start)} to {clock(end)}; the "
            "subtitle's 3 lines were used",
            "stage": "fuse",
        }
    ]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_names_misheard_by_whisper_come_from_the_subtitle(pipeline: Pipeline) -> None:
    """Acceptance 3 (lesson 4): the fusion prompt carries both texts and the fused cue keeps
    the subtitle's spelling of the name; the fusion model is the one configured."""
    subtitle = script("fr")[0][2]["text"]  # "Salut Margaux, ..."
    misheard = subtitle.replace("Margaux", "Margot")
    pipeline.whisper.overrides = {0: misheard}
    models = {
        "translation": {"provider": "anthropic", "model": llm_anthropic.MODEL_ID},
        "fusion": {"provider": "anthropic", "model": FUSION_MODEL},
    }
    await pipeline.configure(translation={"models": models})
    media = pipeline.media("sidecar_only")
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    (request,) = fusion_requests(pipeline)
    assert request == [{"i": 0, "subtitle": subtitle, "whisper": misheard}]
    assert pipeline.anthropic.models[0] == FUSION_MODEL
    cue = (await cue_set(job.id))[0]
    assert "Margaux" in cue.source and cue.whisper_text == misheard
    assert cue.original_text == subtitle
    assert cue.confidence is not None and 0.75 < cue.confidence < 1.0


@contextlib.contextmanager
def hold_fusion(
    monkeypatch: pytest.MonkeyPatch, at_cue: int
) -> Iterator[tuple[asyncio.Event, asyncio.Event]]:
    """Hold the fuse batch that contains ``at_cue`` before its request is sent; the held call
    keeps checking in, so a restart can stop it."""
    reached, release = asyncio.Event(), asyncio.Event()
    original = LlmFuser.fuse_batch

    async def held(self: LlmFuser, request: FusionRequest, *, checkpoint: Any) -> FusionResult:
        if any(c.i == at_cue for c in request.cues):
            reached.set()
            while not release.is_set():
                await checkpoint()
                await asyncio.sleep(0.01)
        return await original(self, request, checkpoint=checkpoint)

    monkeypatch.setattr(LlmFuser, "fuse_batch", held)
    yield reached, release


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_killing_during_fuse_resumes_from_the_first_incomplete_batch(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 5 (lesson 7): batches of 5 cues; the job is stopped while the third batch is
    held and resumes there; the finished batches are not requested again."""
    lines = script("fr")
    pipeline.whisper.overrides = {k: f"{line['text']} euh" for k, (_, _, line) in enumerate(lines)}
    await pipeline.configure(sources={"hybrid": {"batch_size": 5}})
    media = pipeline.media("sidecar_only")
    with hold_fusion(monkeypatch, at_cue=10) as (reached, release):
        ref = await queue.enqueue_generate(
            GeneratePayload(video_path=str(media.video), language="fr"),
            title="fuse",
            requested_by=RequestedBy.API,
        )
        assert ref is not None
        await asyncio.wait_for(reached.wait(), 30)
        await pipeline.runner.restart(grace=1.0)  # the job checks in and goes back to the queue
        first = [c["i"] for request in fusion_requests(pipeline) for c in request]
        release.set()
        job = await wait_status(ref.id, "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert first == list(range(10))  # batches 0 and 1 finished before the stop
    sent = [c["i"] for request in fusion_requests(pipeline) for c in request]
    assert sent[: len(first)] == first
    assert sent[len(first) :] == list(range(10, 28))  # resumed at batch 2, nothing repeated
    assert len(await cue_set(job.id)) == len(lines)
