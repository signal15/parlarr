"""Stage-by-stage tests with an in-memory job and fake backends, plus the job-level layout,
SRT, column and path tests (PR-10 acceptance 6)."""

import contextlib
import shutil
import sys
import types
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.config import load_bootstrap
from parlarr.core.errors import ParlarrError
from parlarr.core.health import CheckResult
from parlarr.core.models import Cue, CueFlag, LitPair, Transcript, TranscriptSegment, Word
from parlarr.db.session import session_scope
from parlarr.jobs.context import BatchState, BudgetPaused, StageState
from parlarr.jobs.costs import UsageEntry
from parlarr.jobs.payloads import GeneratePayload, JobType, PauseReason, RequestedBy, StageStatus
from parlarr.pipeline.context import PipelineSnapshot, StageContext, WorkDir
from parlarr.pipeline.cuestore import load_cues
from parlarr.pipeline.models import PreparedCue, SourceChoice, SourcePlan
from parlarr.pipeline.stages.acquire import AcquireStage
from parlarr.pipeline.stages.clean import CleanStage
from parlarr.pipeline.stages.render import RenderStage
from parlarr.pipeline.stages.segment import SegmentStage
from parlarr.pipeline.stages.select import SelectStage
from parlarr.pipeline.stages.transcribe import TranscribeStage
from parlarr.pipeline.stages.translate import TranslateStage
from parlarr.pipeline.stages.verify import VerifyStage
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.sources.models import SourceError, TrackRef
from parlarr.transcribe import AudioInput, TranscriptionResult
from parlarr.translate.base import TokenUsage, TranslationError
from parlarr.translate.batch import BatchRequest, BatchResult, TranslatedCue
from tests.helpers import TESTS_DIR
from tests.plugins.jobs import make_job
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio


class FakeJob:
    """An in-memory JobContext that records what the stage did."""

    job_type = JobType.GENERATE
    attempt = 0
    title = "Invented"

    def __init__(self, root: Path, payload: GeneratePayload, job_id: int = 1) -> None:
        self.job_id, self.payload, self.root = job_id, payload, root
        self.snapshot: dict[str, Any] | None = None
        self.batch_rows: dict[str, list[BatchState]] = {}
        self.batch_costs: dict[tuple[str, int], int | None] = {}  # set_batch cost_microusd
        self.usage: list[UsageEntry] = []
        self.budget: list[int | None] = []
        self.warnings: list[tuple[str, str]] = []
        self.messages: list[str] = []
        self.pause_on_budget_call: int | None = None

    @property
    def work_dir(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    async def save_snapshot(self, data: dict[str, Any]) -> None:
        self.snapshot = data

    def progress(self, **kwargs: Any) -> None:
        self.messages.append(kwargs["message"])

    async def checkpoint(self) -> None:
        return None

    def resource(self, name: object) -> contextlib.AbstractAsyncContextManager[None]:
        return contextlib.nullcontext()

    async def ensure_budget(self, estimate_microusd: int | None, model: str | None = None) -> None:
        self.budget.append(estimate_microusd)
        if self.pause_on_budget_call == len(self.budget):
            raise BudgetPaused(PauseReason.BUDGET_JOB)

    async def record_usage(self, entry: UsageEntry) -> int | None:
        self.usage.append(entry)
        return entry.cost_microusd

    def warn(self, code: str, message: str, *, stage: str | None = None) -> None:
        self.warnings.append((code, message))

    async def stages(self) -> list[StageState]:
        return []

    async def init_stages(self, stages: Sequence[str]) -> None:
        return None

    async def set_stage(self, stage: str, status: StageStatus, **kwargs: Any) -> None:
        return None

    async def batches(self, stage: str) -> list[BatchState]:
        return list(self.batch_rows.get(stage, []))

    async def plan_batches(self, stage: str, ranges: Sequence[tuple[int, int]]) -> list[BatchState]:
        if stage not in self.batch_rows:
            self.batch_rows[stage] = [
                BatchState(
                    batch_index=i,
                    status=StageStatus.PENDING,
                    first_item=a,
                    last_item=b,
                    attempt=0,
                )
                for i, (a, b) in enumerate(ranges)
            ]
        return list(self.batch_rows[stage])

    async def set_batch(self, stage: str, index: int, status: StageStatus, **kwargs: Any) -> None:
        if stage == "translate" and status is StageStatus.COMPLETED:
            # lesson 7: the batch file exists before its row says completed
            assert (self.root / f"translate/batch_{index:03d}.json").is_file()
        if "cost_microusd" in kwargs:
            self.batch_costs[stage, index] = kwargs["cost_microusd"]
        rows = self.batch_rows[stage]
        rows[index] = rows[index].model_copy(update={"status": status})


def snapshot(**sections: dict[str, Any]) -> PipelineSnapshot:
    data: dict[str, Any] = {name: {} for name in PipelineSnapshot.model_fields}
    data["languages"] = {"native_language": "en", "learning_languages": [{"code": "fr"}]}
    data["translation"] = {"batch_size": 5, "concurrency": 2}
    return PipelineSnapshot.model_validate(data | sections)


def plan(kind: SourceKind = SourceKind.SIDECAR, ref: TrackRef | None = None) -> SourcePlan:
    return SourcePlan(
        language="fr",
        primary=SourceChoice(kind=kind, ref=ref, label="Invented track"),
        reference=None,
        native_reference=None,
        audio_stream_index=None,
        fallbacks=[],
        skipped=[],
        verdicts=[],
    )


def context(
    tmp_path: Path,
    *,
    snap: PipelineSnapshot | None = None,
    payload: GeneratePayload | None = None,
    job_id: int = 1,
    source_plan: SourcePlan | None = None,
) -> tuple[StageContext, FakeJob]:
    payload = payload or GeneratePayload(video_path=str(tmp_path / "Invented Film (2021).mkv"))
    job = FakeJob(tmp_path / "work", payload, job_id)
    ctx = StageContext(job, payload, snap or snapshot(), WorkDir(job.work_dir), trusted=True)
    ctx.plan = source_plan or plan()
    return ctx, job


def prepared(count: int) -> list[PreparedCue]:
    return [
        PreparedCue(index=i, start_ms=i * 2000, end_ms=i * 2000 + 1500, text=f"Bonjour numéro {i}")
        for i in range(count)
    ]


def answer(cue_input: Any, natural: str | None = None) -> TranslatedCue:
    tokens = cue_input.text.split()
    return TranslatedCue(
        i=getattr(cue_input, "i", None) if hasattr(cue_input, "i") else cue_input.index,
        tokens=tokens,
        translit=None,
        vocalized=None,
        lit=[LitPair(gloss=t.lower(), token=n) for n, t in enumerate(tokens)],
        natural=natural if natural is not None else f"[{cue_input.text}]",
        notes=[],
    )


class FakeTranslator:
    def __init__(self, fail_on: int | None = None) -> None:
        self.requests: list[list[int]] = []
        self.reviews: list[list[int]] = []
        self.fail_on = fail_on
        self.review_natural: dict[int, str] = {}
        self.review_no_gloss: dict[int, int] = {}  # cue -> how many review answers have no gloss
        self.review_missing: set[int] = set()  # cues the review answers leave out
        self.review_blank_translit: set[int] = set()  # cues answered with a blank translit

    async def translate_batch(self, request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        self.requests.append([c.i for c in request.cues])
        if self.fail_on in self.requests[-1]:
            raise TranslationError("cue still invalid", code="translation_failed")
        return BatchResult(
            cues=[answer(c) for c in request.cues], usage=TokenUsage(input_tokens=10), requests=1,
            model="claude-test-model",
        )  # fmt: skip

    async def review_batch(self, request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        self.reviews.append([c.i for c in request.cues])
        cues = [answer(c, self.review_natural.get(c.i)) for c in request.cues]
        cues = [
            c.model_copy(update={"translit": ["", *c.tokens[1:]]})
            if c.i in self.review_blank_translit
            else c
            for c in cues
        ]
        asked = {c.i: sum(c.i in r for r in self.reviews) for c in request.cues}
        return BatchResult(
            cues=[
                c.model_copy(update={"lit": []})
                if asked[c.i] <= self.review_no_gloss.get(c.i, 0)
                else c
                for c in cues
                if c.i not in self.review_missing
            ],
            usage=TokenUsage(input_tokens=5),
            requests=1,
            model="claude-test-review",
        )

    async def aclose(self) -> None:
        return None


async def test_segment_and_clean_stages_remove_asterisk_sound_descriptions(
    tmp_path: Path,
) -> None:
    ctx, _ = context(tmp_path, source_plan=plan(SourceKind.WHISPER))
    segments = [
        TranscriptSegment(start_ms=1000, end_ms=2000, text=" *bruit*"),
        TranscriptSegment(start_ms=5000, end_ms=7000, text=" *cris* Viens ici !"),
    ]
    ctx.work.write_json("transcript.json", Transcript(segments=segments))
    assert await SegmentStage().run(ctx) == {"cues": 2}
    assert await CleanStage().run(ctx) == {"cues": 1, "dropped": 1}
    (cue,) = ctx.work.read_list("prepared.json", PreparedCue)
    assert (cue.text, cue.start_ms, cue.end_ms) == ("Viens ici !", 5000, 7000)
    assert cue.flags == [CueFlag.SDH_STRIPPED.value]


async def test_translate_stage_batches_budget_and_resume(tmp_path: Path) -> None:
    ctx, job = context(tmp_path)
    ctx.work.write_json("prepared.json", prepared(12))
    translator = FakeTranslator()
    ctx._translator = translator
    data = await TranslateStage().run(ctx)
    assert data == {"batches": 3, "cues": 12, "missing": []}
    assert sorted(translator.requests) == [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9], [10, 11]]
    assert len(job.budget) == 3 and job.budget[0] is not None
    assert job.budget[0] > job.budget[-1]  # estimate of the remaining cues only
    assert [u.task for u in job.usage] == ["translation"] * 3
    assert "batch 3/3" in job.messages
    assert len(ctx.work.read_list("translated.json", Cue)) == 12
    # Resume: batch 1's file is damaged, the others are kept.
    (ctx.work.root / "translate/batch_001.json").write_text("{not json")
    translator.requests.clear()
    await TranslateStage().run(ctx)
    assert translator.requests == [[5, 6, 7, 8, 9]]


async def test_translate_stage_pauses_before_a_batch_and_fails_a_batch(tmp_path: Path) -> None:
    ctx, job = context(tmp_path, snap=snapshot(translation={"batch_size": 5, "concurrency": 1}))
    ctx.work.write_json("prepared.json", prepared(12))
    ctx._translator = FakeTranslator()
    job.pause_on_budget_call = 2
    with pytest.raises(BudgetPaused):  # not wrapped in an exception group
        await TranslateStage().run(ctx)
    assert [b.status for b in job.batch_rows["translate"]] == [
        StageStatus.COMPLETED, StageStatus.PENDING, StageStatus.PENDING,
    ]  # fmt: skip
    job.pause_on_budget_call = None
    ctx._translator = FakeTranslator(fail_on=6)
    with pytest.raises(TranslationError):
        await TranslateStage().run(ctx)
    assert job.batch_rows["translate"][1].status is StageStatus.FAILED


async def test_verify_stage_reviews_flags_and_stores(job_db: None, tmp_path: Path) -> None:
    row = await make_job("running", type="generate", lane="media")
    ctx, job = context(tmp_path, job_id=row.id)
    cues = prepared(3)
    ctx.work.write_json("prepared.json", cues)
    good = [answer(c) for c in cues]
    swapped = answer(cues[2]).model_copy(update={"tokens": ["Tout", "autre", "chose"]})
    translated = [
        Cue(
            index=t.i, start_ms=c.start_ms, end_ms=c.end_ms, source=" ".join(t.tokens),
            tokens=t.tokens, lit=t.lit, natural=t.natural,
        )
        for t, c in zip([good[0], swapped], [cues[0], cues[2]], strict=True)
    ]  # fmt: skip
    ctx.work.write_json("translated.json", translated)  # cue 1 missing, cue 2 contaminated
    translator = FakeTranslator()
    ctx._translator = translator

    async def contaminated(request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        translator.reviews.append([c.i for c in request.cues])
        out = [answer(c) for c in request.cues]
        out = [o.model_copy(update={"tokens": ["Tout", "autre", "chose"]}) if o.i == 2 else o
               for o in out]  # fmt: skip
        return BatchResult(cues=out, usage=TokenUsage(), requests=1, model="m")

    translator.review_batch = contaminated
    data = await VerifyStage().run(ctx)
    assert translator.reviews == [[1, 2]]
    assert data is not None and data["reviewed"] == 2
    verified = {c.index: c for c in ctx.work.read_list("verified.json", Cue)}
    assert set(verified) == {0, 1, 2}
    assert CueFlag.CONTAMINATION_SUSPECT in verified[2].flags  # lesson 7 guard
    assert CueFlag.CONTAMINATION_SUSPECT not in verified[1].flags
    assert [u.task for u in job.usage] == ["review"]
    assert ctx.cue_set_id == data["cueSetId"]


async def test_verify_stage_fails_on_unresolved_cues(job_db: None, tmp_path: Path) -> None:
    """D-A10: a cue still broken after the review passes fails the job; nothing is dropped."""
    row = await make_job("running", type="generate", lane="media")
    ctx, _ = context(tmp_path, job_id=row.id)
    ctx.work.write_json("prepared.json", prepared(2))
    ctx.work.write_json("translated.json", [])
    translator = FakeTranslator()
    translator.review_natural = {1: "  "}  # empty translation again
    ctx._translator = translator
    with pytest.raises(ParlarrError) as caught:
        await VerifyStage().run(ctx)
    assert caught.value.code == "validation_failed"
    assert "cues 1 " in caught.value.message
    assert translator.reviews == [[0, 1], [1], [1]]


def translated_cues(cues: list[PreparedCue], no_gloss: set[int]) -> list[Cue]:
    """The translate stage's output, with an empty lit for the cues in ``no_gloss``."""
    out = []
    for c in cues:
        t = answer(c)
        out.append(
            Cue(
                index=c.index, start_ms=c.start_ms, end_ms=c.end_ms, source=" ".join(t.tokens),
                tokens=t.tokens, lit=[] if c.index in no_gloss else t.lit, natural=t.natural,
            )
        )  # fmt: skip
    return out


async def test_verify_stage_asks_again_until_the_review_gives_a_gloss(
    job_db: None, tmp_path: Path
) -> None:
    """Issue #13: cues still blocked after the first review pass are asked again, alone."""
    row = await make_job("running", type="generate", lane="media")
    ctx, job = context(tmp_path, job_id=row.id)
    cues = prepared(4)
    ctx.work.write_json("prepared.json", cues)
    ctx.work.write_json("translated.json", translated_cues(cues[:3], no_gloss={1}))  # 3 missing
    translator = FakeTranslator()
    translator.review_no_gloss = {1: 1}  # the first review answer has no gloss either
    ctx._translator = translator
    data = await VerifyStage().run(ctx)
    assert translator.reviews == [[1, 3], [1]]
    assert [u.task for u in job.usage] == ["review", "review"]
    assert len(job.budget) == 2 and job.budget[0] > job.budget[1]  # the cues of each pass
    verified = {c.index: c for c in ctx.work.read_list("verified.json", Cue)}
    assert set(verified) == {0, 1, 2, 3} and verified[1].lit
    assert CueFlag.NEEDS_GLOSS not in verified[1].flags
    assert data is not None and data["reviewed"] == 2 and data["needsGloss"] == 0
    assert job.warnings == []


async def test_verify_stage_pauses_before_a_later_review_pass(job_db: None, tmp_path: Path) -> None:
    row = await make_job("running", type="generate", lane="media")
    ctx, job = context(tmp_path, job_id=row.id)
    cues = prepared(2)
    ctx.work.write_json("prepared.json", cues)
    ctx.work.write_json("translated.json", translated_cues(cues, no_gloss={1}))
    translator = FakeTranslator()
    translator.review_no_gloss = {1: 99}
    ctx._translator = translator
    job.pause_on_budget_call = 2
    with pytest.raises(BudgetPaused):
        await VerifyStage().run(ctx)
    assert translator.reviews == [[1]]
    assert not ctx.work.exists("verified.json")


async def test_verify_stage_flags_a_few_cues_still_without_a_gloss(
    job_db: None, tmp_path: Path
) -> None:
    """Issue #12: up to max(5, 2 %) of the cues may still lack a gloss after the last pass: the
    gloss line is left out, the cue is flagged needs_gloss and reported, the cue set is saved."""
    row = await make_job("running", type="generate", lane="media")
    ctx, job = context(tmp_path, job_id=row.id)
    cues = prepared(10)
    ctx.work.write_json("prepared.json", cues)
    glossless = {1, 3, 4, 6, 8}
    ctx.work.write_json("translated.json", translated_cues(cues, no_gloss=glossless))
    translator = FakeTranslator()
    translator.review_no_gloss = dict.fromkeys(glossless, 99)
    ctx._translator = translator
    data = await VerifyStage().run(ctx)
    assert translator.reviews == [sorted(glossless)] * 3
    assert [u.task for u in job.usage] == ["review"] * 3
    verified = {c.index: c for c in ctx.work.read_list("verified.json", Cue)}
    assert {i for i, c in verified.items() if CueFlag.NEEDS_GLOSS in c.flags} == glossless
    assert all(verified[i].lit == [] and verified[i].natural for i in glossless)
    assert data is not None and data["needsGloss"] == 5
    assert job.warnings == [
        (
            "needs_gloss",
            "Lines flagged for review, without a gloss: cues 1, 3, 4, 6, 8."
            " Add the missing lines in Review, then re-render.",
        )
    ]
    async with session_scope() as session:
        stored = await load_cues(data["cueSetId"], session)
    assert [c.index for c in stored if CueFlag.NEEDS_GLOSS in c.flags] == sorted(glossless)


async def test_verify_stage_names_the_missing_line_in_its_warning(
    job_db: None, tmp_path: Path
) -> None:
    """A cue that keeps a blank transliteration loses its transliteration line, not its
    glosses, and the warning says which line each flagged cue is missing."""
    row = await make_job("running", type="generate", lane="media")
    ctx, job = context(tmp_path, job_id=row.id)
    cues = prepared(4)
    ctx.work.write_json("prepared.json", cues)
    translated = translated_cues(cues, no_gloss={1})
    translated[2] = translated[2].model_copy(update={"translit": ["", *translated[2].tokens[1:]]})
    ctx.work.write_json("translated.json", translated)
    translator = FakeTranslator()
    translator.review_no_gloss = {1: 99}
    translator.review_blank_translit = {2}
    ctx._translator = translator
    data = await VerifyStage().run(ctx)
    verified = {c.index: c for c in ctx.work.read_list("verified.json", Cue)}
    assert (verified[1].lit, verified[1].translit) == ([], None)
    assert verified[2].lit and verified[2].translit is None
    assert all(CueFlag.NEEDS_GLOSS in verified[i].flags for i in (1, 2))
    assert data is not None and data["needsGloss"] == 2
    assert job.warnings == [
        (
            "needs_gloss",
            "Lines flagged for review, without a gloss: cues 1; without a transliteration:"
            " cues 2. Add the missing lines in Review, then re-render.",
        )
    ]


async def test_verify_stage_fails_when_too_many_cues_lack_a_gloss(
    job_db: None, tmp_path: Path
) -> None:
    row = await make_job("running", type="generate", lane="media")
    ctx, _ = context(tmp_path, job_id=row.id)
    cues = prepared(10)
    ctx.work.write_json("prepared.json", cues)
    glossless = {0, 1, 2, 3, 4, 5}  # 6 > max(5, 2 % of 10)
    ctx.work.write_json("translated.json", translated_cues(cues, no_gloss=glossless))
    translator = FakeTranslator()
    translator.review_no_gloss = dict.fromkeys(glossless, 99)
    ctx._translator = translator
    with pytest.raises(ParlarrError) as caught:
        await VerifyStage().run(ctx)
    assert caught.value.code == "validation_failed"
    assert caught.value.message.startswith("cues 0, 1, 2, 3, 4, 5 failed verification")
    assert len(translator.reviews) == 3
    assert not ctx.work.exists("verified.json")


async def test_verify_stage_fails_on_a_missing_cue_next_to_a_glossless_one(
    job_db: None, tmp_path: Path
) -> None:
    """Structural issues are never filled in: a cue no review answer brings back fails the job,
    even when the other unresolved cue only lacks a gloss."""
    row = await make_job("running", type="generate", lane="media")
    ctx, _ = context(tmp_path, job_id=row.id)
    cues = prepared(3)
    ctx.work.write_json("prepared.json", cues)
    ctx.work.write_json("translated.json", translated_cues(cues[:2], no_gloss={1}))
    translator = FakeTranslator()
    translator.review_no_gloss = {1: 99}
    translator.review_missing = {2}
    ctx._translator = translator
    with pytest.raises(ParlarrError) as caught:
        await VerifyStage().run(ctx)
    assert caught.value.code == "validation_failed"
    assert caught.value.message.startswith("cues 1, 2 failed verification")
    assert translator.reviews == [[1, 2]] * 3


def verified(ctx: StageContext) -> None:
    ctx.work.write_json(
        "verified.json",
        [
            Cue(
                index=0, start_ms=0, end_ms=1500, source="Bonjour Inès",
                tokens=["Bonjour", "Inès"],
                lit=[LitPair(gloss="hello", token=0), LitPair(gloss="Inès", token=1)],
                natural="Hello Inès",
            )
        ],
    )  # fmt: skip


async def test_render_stage_both_layouts_and_srt(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = types.ModuleType("parlarr.renderer.column")
    calls: list[str] = []

    def render_column(cues: Sequence[Cue], style: Any, **kwargs: Any) -> str:
        calls.append(kwargs["language"].code)
        return "[Script Info]\nTitle: fake column\n"

    fake.render_column = render_column
    monkeypatch.setitem(sys.modules, "parlarr.renderer.column", fake)
    snap = snapshot(media_management={"srt_fallback": True}, output_style={"layout": "both"})
    ctx, _ = context(tmp_path, snap=snap)
    verified(ctx)
    data = await RenderStage().run(ctx)
    assert data is not None and data["layout"] == "both"
    assert set(data["files"]) == {"inline", "column", "srt"}
    column = ctx.work.path(data["files"]["column"]["name"]).read_bytes()
    assert column == "﻿[Script Info]\nTitle: fake column\n".encode()
    assert calls == ["fr"]
    srt = ctx.work.path(data["files"]["srt"]["name"]).read_text(encoding="utf-8")
    assert srt.splitlines()[2:5] == ["Bonjour Inès", "hello Inès", "Hello Inès"]
    assert data["files"]["srt"]["target"].endswith("Invented Film (2021).fr.learn.srt")


async def test_render_stage_inline_uses_the_font_overrides(job_db: None, tmp_path: Path) -> None:
    """Issue #49: output_style.fonts reaches the default (inline) layout."""
    snap = snapshot(output_style={"fonts": {"fr": "Invented Serif"}})
    ctx, _ = context(tmp_path, snap=snap)
    verified(ctx)
    data = await RenderStage().run(ctx)
    assert data is not None and set(data["files"]) == {"inline"}
    inline = ctx.work.path(data["files"]["inline"]["name"]).read_text(encoding="utf-8-sig")
    assert "Learn,,0,0,0,,{\\fnInvented Serif}" in inline


async def test_render_stage_column_unavailable(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "parlarr.renderer.column", None)  # import fails
    ctx, _ = context(tmp_path, payload=GeneratePayload(video_path=str(tmp_path / "v.mkv"),
                                                       layout="column"))  # fmt: skip
    verified(ctx)
    with pytest.raises(ParlarrError) as caught:
        await RenderStage().run(ctx)
    assert caught.value.code == "layout_unavailable"


class FakeTranscriber:
    name = "remote_whisper"

    def __init__(self, max_chunk_bytes: int | None) -> None:
        self.max_chunk_bytes = max_chunk_bytes
        self.calls: list[tuple[int, int]] = []

    async def check(self) -> CheckResult:
        return CheckResult(ok=False, message="server down")

    async def transcribe(self, audio: AudioInput, **kwargs: Any) -> TranscriptionResult:
        assert audio.path is not None and audio.path.is_file()
        self.calls.append((audio.start_ms, audio.end_ms))
        kwargs["progress"](0.5, "half")
        middle = (audio.start_ms + audio.end_ms) // 2  # outside the overlaps
        word = Word(start_ms=middle, end_ms=middle + 300, text=" Salut")
        segment = TranscriptSegment(
            start_ms=word.start_ms, end_ms=word.end_ms, text=" Salut", words=[word]
        )
        transcript = Transcript(language="fr", duration_ms=None, segments=[segment])
        return TranscriptionResult(transcript=transcript, audio_ms=1000, model="whisper-1")

    async def aclose(self) -> None:
        return None


async def test_lesson5_transcriber_gets_the_hallucination_filter(tmp_path: Path) -> None:
    """The transcriber built for a job filters every chunk with ``pipeline.segment``'s rules:
    letterless and credit-junk segments go, compression ratio alone drops nothing."""
    snap = snapshot(transcription={"backend": "remote", "remote": {"base_url": "http://w.local"}})
    ctx, _ = context(tmp_path, snap=snap)
    transcriber = await ctx.transcriber()
    assert transcriber is not None
    segments = [
        TranscriptSegment(start_ms=0, end_ms=900, text=" ...", words=[]),
        TranscriptSegment(start_ms=1000, end_ms=1900, text=" Sous-titrage ST' 501", words=[]),
        TranscriptSegment(
            start_ms=2000, end_ms=2900, text=" Arrête de crier !", words=[], compression_ratio=3.1
        ),
    ]
    kept = transcriber._filter(segments)
    assert [s.text for s in kept] == [" Arrête de crier !"]
    await ctx.aclose()


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_transcribe_stage_one_batch_per_chunk(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory("audio_only")
    ctx, job = context(
        tmp_path,
        payload=GeneratePayload(video_path=str(media.video), language="fr"),
        source_plan=plan(SourceKind.WHISPER),
    )
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    transcriber = FakeTranscriber(max_chunk_bytes=34_000 * 25)  # 25 s of FLAC per chunk
    ctx._transcriber = transcriber
    data = await TranscribeStage().run(ctx)
    assert data is not None and data["chunks"] == len(transcriber.calls) == 3
    assert [b.status for b in job.batch_rows["transcribe"]] == [StageStatus.COMPLETED] * 3
    assert len(ctx.work.read_model("transcript.json", Transcript).segments) == 3
    assert [u.audio_ms for u in job.usage] == [1000] * 3
    assert any(m.startswith("transcribing") for m in job.messages)
    transcriber.calls.clear()
    (ctx.work.root / "transcript/chunk_002.json").unlink()
    await TranscribeStage().run(ctx)
    assert len(transcriber.calls) == 1  # only the chunk whose file is gone


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_select_stage_rebuilds_without_whisper_when_its_check_fails(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory("audio_only")
    snap = snapshot(transcription={"backend": "remote", "remote": {"base_url": "http://w.local"}})
    ctx, job = context(
        tmp_path, snap=snap, payload=GeneratePayload(video_path=str(media.video), language="fr")
    )
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    ctx._transcriber = FakeTranscriber(None)
    with pytest.raises(ParlarrError) as caught:
        await SelectStage().run(ctx)
    assert "whisper: the transcription server check failed" in caught.value.message
    assert job.warnings == [("transcription_unavailable", "server down")]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_acquire_stage_splits_a_bilingual_track(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory()
    ref = TrackRef(origin="embedded", stream_index=media.streams["zh_fr"])
    result = await probe.probe(media.video)
    from parlarr.pipeline.select import evaluate

    verdicts = evaluate(result, "fr", snapshot(), None, None, ocr_ok=False)
    source = plan(SourceKind.EMBEDDED, ref).model_copy(update={"verdicts": verdicts})
    ctx, _ = context(
        tmp_path, source_plan=source, payload=GeneratePayload(video_path=str(media.video))
    )
    ctx.work.write_json("probe.json", result)
    data = await AcquireStage().run(ctx)
    assert data == {"cues": 28, "artefacts": ["source_cues.json"]}
    texts = [c.text for c in ctx.work.read_list("source_cues.json", PreparedCue)]
    assert texts[0] == "Salut Margaux, t'as vu mon vélo ?"  # the French half only
    shutil.rmtree(ctx.work.root / "tracks")
    media.video.unlink()  # the chosen source is gone: the stage fails, no other source (D-A9)
    with pytest.raises(SourceError) as caught:
        await AcquireStage().run(ctx)
    assert caught.value.code in ("file_missing", "unreadable")


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_bazarr_download_flows_from_select_to_acquire(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    """A lookup that follows the BazarrLookup protocol (download into ``work_dir``) produces a
    reference that acquire accepts and reads."""
    from parlarr.pipeline import select as selection
    from tests.synth.media import write_srt

    media = synth_media_factory("audio_only")
    folders: list[Path | None] = []

    class Bazarr:
        async def find(
            self, result: Any, language: str, work_dir: Path | None, *, search: bool
        ) -> TrackRef:
            assert work_dir is not None and work_dir.is_dir()
            folders.append(work_dir)
            path = work_dir / "bazarr.fr.srt"
            write_srt(path, [(1000, 2500, "Bonjour tout le monde"), (3000, 4000, "Ça va ?")])
            return TrackRef(origin="bazarr", path=str(path))

    ctx, _ = context(tmp_path, payload=GeneratePayload(video_path=str(media.video), language="fr"))
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    selection.set_bazarr_lookup(Bazarr())
    try:
        selected = await SelectStage().run(ctx)
    finally:
        selection.set_bazarr_lookup(None)
    assert selected is not None and selected["source"] == SourceKind.BAZARR
    assert folders == [ctx.work.root / "tracks"]
    data = await AcquireStage().run(ctx)
    assert data == {"cues": 2, "artefacts": ["source_cues.json"]}
    texts = [c.text for c in ctx.work.read_list("source_cues.json", PreparedCue)]
    assert texts == ["Bonjour tout le monde", "Ça va ?"]


async def test_acquire_stage_ocr_and_native_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from parlarr.core.models import SourceCue
    from parlarr.pipeline.stages import acquire
    from parlarr.sources.models import ProbeResult

    image = TrackRef(origin="embedded", stream_index=6)
    english = TrackRef(origin="embedded", stream_index=4)
    seen: list[str] = []

    async def ocr(ref: TrackRef, probe: Any, language: str, work_dir: Path, config: Any,
                  **kwargs: Any) -> list[SourceCue]:  # fmt: skip
        kwargs["progress"](0.5, "reading pictures")
        seen.append(f"ocr:{ref.key()}:{language}")
        return [SourceCue(index=0, start_ms=0, end_ms=900, text="BONJOUR MARGAUX")]

    async def read(ref: TrackRef, probe: Any, work_dir: Path) -> list[SourceCue]:
        seen.append(f"read:{ref.key()}")
        return [SourceCue(index=0, start_ms=0, end_ms=900, text="Hello Margaux")]

    monkeypatch.setattr(acquire, "ocr_track", ocr)
    monkeypatch.setattr(acquire, "read_cues", read)
    source = plan(SourceKind.OCR, image).model_copy(update={"native_reference": english})
    ctx, job = context(tmp_path, source_plan=source)
    empty = ProbeResult(video_path=str(tmp_path / "v.mkv"), size=1, mtime_ns=1, duration_ms=1,
                        format_name=None, tracks=[], sidecars=[])  # fmt: skip
    ctx.work.write_json("probe.json", empty)
    data = await AcquireStage().run(ctx)
    assert data == {
        "cues": 1, "referenceCues": 1, "artefacts": ["source_cues.json", "native_reference.json"],
    }  # fmt: skip
    assert seen == ["ocr:embedded:6:fr", "read:embedded:4"]
    assert "reading pictures" in job.messages

    async def nothing(*args: Any, **kwargs: Any) -> list[SourceCue]:
        return []

    monkeypatch.setattr(acquire, "ocr_track", nothing)
    with pytest.raises(SourceError, match="has no French cues"):
        await AcquireStage().run(ctx)


# --- job level ---


def dialogue_lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8-sig")
    return [line for line in text.splitlines() if line.startswith("Dialogue:")]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_job_writes_both_layouts_and_srt(pipeline: Pipeline) -> None:
    fonts = load_bootstrap().config_dir / "fonts"
    shutil.copytree(TESTS_DIR / "fixtures" / "fonts", fonts)
    await pipeline.configure(media_management={"library_roots": [str(pipeline.root)],
                                               "srt_fallback": True})  # fmt: skip
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr", layout="both")
    assert job.status == "completed", (job.error_code, job.error_message)
    base = media.video.with_suffix("")
    inline = Path(f"{base}.fr.learn.inline.ass")
    column = Path(f"{base}.fr.learn.column.ass")
    srt = Path(f"{base}.fr.learn.srt")
    assert job.result is not None
    assert job.result["outputs"] == [str(inline), str(column), str(srt)]
    assert len(dialogue_lines(inline)) == 28
    assert "\\pos(" in column.read_text(encoding="utf-8-sig")
    block = srt.read_text(encoding="utf-8").split("\n\n")[0].splitlines()
    assert block[2:] == ["Salut Margaux, t'as vu mon vélo ?", "hi Margaux you have seen my bike",
                         "Hi Margaux, have you seen my bike?"]  # fmt: skip
    assert "{" not in srt.read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_job_completes_and_flags_a_line_the_models_never_gloss(pipeline: Pipeline) -> None:
    """Issues #13 and #12: the translate stage's repair requests and the three review passes
    all answer cue 3 without a gloss. The job still completes: the line is written without its
    gloss line, flagged needs_gloss, counted in the result and named in a warning."""
    await pipeline.configure(media_management={"library_roots": [str(pipeline.root)]})
    pipeline.anthropic.no_gloss = {3: 99}
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    assert job.result["needs_gloss_count"] == 1
    assert [w["code"] for w in job.warnings or []] == ["needs_gloss"]
    # One request and two repair requests in the translate stage and in each review pass.
    assert pipeline.translated_cues().count(3) == 3 * 4
    (inline,) = job.result["outputs"]
    lines = [line.split(",", 9)[9].split("\\N") for line in dialogue_lines(Path(inline))]
    assert sorted(len(cue) for cue in lines) == [2] + [3] * 27  # source and translation only
    async with session_scope() as session:
        stored = await load_cues(job.result["cue_set_id"], session)
    (flagged,) = [c for c in stored if CueFlag.NEEDS_GLOSS in c.flags]
    assert (flagged.index, flagged.lit) == (3, [])


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_api_job_outside_the_roots_fails_cli_job_runs(pipeline: Pipeline) -> None:
    media = pipeline.media()
    await pipeline.configure(media_management={"library_roots": [str(pipeline.root / "other")]})
    job = await pipeline.generate(media.video, language="fr")
    assert (job.status, job.error_code) == ("failed", "path_not_allowed")
    cli = await pipeline.generate(media.video, language="fr", requested_by=RequestedBy.CLI)
    assert cli.status == "completed", (cli.error_code, cli.error_message)
