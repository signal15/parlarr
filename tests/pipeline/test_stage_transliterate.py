"""Stage ``transliterate`` and line B in the translate and verify stages, with an in-memory job
and a fake translator (PR-22 acceptance 3 and 5)."""

from pathlib import Path
from typing import Any

import pytest

from parlarr.core.languages import get_language
from parlarr.core.models import Cue, CueFlag, LitPair
from parlarr.pipeline.context import PipelineSnapshot, StageContext
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages import transliterate as transliterate_stage
from parlarr.pipeline.stages.translate import TranslateStage
from parlarr.pipeline.stages.transliterate import TransliterateStage, line_b
from parlarr.pipeline.stages.verify import VerifyStage
from parlarr.translate.base import TokenUsage
from parlarr.translate.batch import BatchRequest, BatchResult, TranslatedCue
from parlarr.transliterate.base import LLM_HINT
from tests.corpus import lines
from tests.pipeline.test_stages import FakeJob, context, plan, snapshot
from tests.plugins.jobs import make_job
from tests.plugins.pipeline import Pipeline
from tests.transliterate.test_registry import hide_extra, needs_extra

pytestmark = pytest.mark.anyio


def snap(language: str, **sections: Any) -> PipelineSnapshot:
    learning = sections.pop("learning", {})
    return snapshot(
        languages={
            "native_language": "en",
            "learning_languages": [{"code": language} | learning],
        },
        **sections,
    )


def ctx_for(tmp_path: Path, language: str, **sections: Any) -> tuple[StageContext, FakeJob]:
    source_plan = plan().model_copy(update={"language": language})
    return context(tmp_path, snap=snap(language, **sections), source_plan=source_plan)


def corpus_cues(language: str) -> list[Cue]:
    return [
        Cue(
            index=n,
            start_ms=n * 2000,
            end_ms=n * 2000 + 1500,
            source=line["text"],
            tokens=line["tokens"],
            translit=line["translit"],
            lit=[LitPair(gloss=g, token=t) for g, t in line["lit"]],
            natural=line["natural"],
        )
        for n, line in enumerate(lines(language))
    ]


def warnings_of(language: str, snapshot_: PipelineSnapshot) -> tuple[Any, list[tuple[str, str]]]:
    found: list[tuple[str, str]] = []
    lang = get_language(language)
    assert lang is not None
    result = line_b(lang, snapshot_, lambda code, message: found.append((code, message)))
    return result, found


def test_line_b_follows_the_learning_language_settings() -> None:
    plan_b, warned = warnings_of("ru", snap("ru"))
    assert plan_b is not None and plan_b.scheme == "cyrillic.bgn_pcgn" and not warned
    assert plan_b.adapter is not None
    plan_b, _ = warnings_of("ru", snap("ru", learning={"scheme": "cyrillic.iso9"}))
    assert plan_b is not None and plan_b.scheme == "cyrillic.iso9"
    # The toggle is off, or the script needs no line B.
    assert warnings_of("ru", snap("ru", learning={"transliteration": False}))[0] is None
    assert warnings_of("fr", snap("fr"))[0] is None
    # A language that is not a learning language gets line B with its default scheme.
    plan_b, _ = warnings_of("ko", snap("fr"))
    assert plan_b is not None and plan_b.scheme == "ko.rr"
    # An unknown scheme falls back to the default with a warning.
    plan_b, warned = warnings_of("ru", snap("ru", learning={"scheme": "zh.pinyin_marks"}))
    assert plan_b is not None and plan_b.scheme == "cyrillic.bgn_pcgn"
    assert [code for code, _ in warned] == ["translit_scheme_unknown"]


def test_line_b_without_an_adapter_uses_the_llm_if_allowed() -> None:
    plan_b, warned = warnings_of("el", snap("el"))  # Greek: no library adapter exists
    assert plan_b is not None and plan_b.scheme == "llm.default" and plan_b.adapter is None
    assert not warned
    assert plan_b.spec().instructions == LLM_HINT
    off = snap("el", transliteration={"llm_fallback": False})
    assert warnings_of("el", off)[0] is None


def test_mandarin_llm_line_b_asks_for_pinyin_tone_marks() -> None:
    """spec: Mandarin line B is Pinyin with tone marks, cross-checked against the Unihan
    readings (issue #119); the prompt must say so."""
    plan_b, _ = warnings_of("zh", snap("zh"))
    assert plan_b is not None and plan_b.scheme == "zh.pinyin" and plan_b.adapter is not None
    instructions = plan_b.spec().instructions
    assert "Hanyu Pinyin with tone marks" in instructions
    assert "syllables of a token together" in instructions


def test_line_b_spec_carries_the_hint_and_stress_request() -> None:
    plain, _ = warnings_of("ru", snap("ru"))
    stressed, _ = warnings_of("ru", snap("ru", transliteration={"stress_marks": True}))
    assert plain is not None and stressed is not None
    assert "BGN/PCGN" in plain.spec().instructions
    assert plain.spec().scheme == "cyrillic.bgn_pcgn"
    assert not plain.spec().want_vocalized
    assert stressed.spec().want_vocalized
    assert "acute accent (U+0301) on the stressed vowel" in stressed.spec().instructions
    assert "ё where it is pronounced" in stressed.spec().instructions


def test_missing_extra_falls_back_with_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_extra(monkeypatch)
    plan_b, warned = warnings_of("yue", snap("yue", learning={"scheme": "yue.jyutping"}))
    assert plan_b is not None and plan_b.scheme == "llm.default" and plan_b.adapter is None
    assert [code for code, _ in warned] == ["translit_unavailable"]
    assert "'translit' extra" in warned[0][1]
    plan_b, warned = warnings_of("ja", snap("ja", transliteration={"llm_fallback": False}))
    assert plan_b is None
    assert "no line B" in warned[0][1]


async def test_stage_library_authority_and_mismatch_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transliterate_stage, "CHUNK", 3)  # two worker calls
    ctx, job = ctx_for(tmp_path, "ru")
    cues = corpus_cues("ru")
    cues[0] = cues[0].model_copy(update={"translit": ["Privyet,", "kak", "dela?"]})
    ctx.work.write_json("translated.json", cues)
    stage = TransliterateStage()
    assert stage.applies(ctx)
    data = await stage.run(ctx)
    assert data == {"scheme": "cyrillic.bgn_pcgn", "library": True, "cues": 4, "mismatches": 1}
    out = ctx.work.read_list("transliterated.json", Cue)
    assert out[0].translit == ["Privet,", "kak", "dela?"]  # the library wins
    assert out[3].translit == ["Spasibo,", "vsë", "bylo", "ochenʹ", "vkusno."]
    assert [CueFlag.TRANSLIT_MISMATCH in c.flags for c in out] == [True, False, False, False]
    assert ctx.work.valid("transliterated.json")
    assert job.messages[-2:] == ["3/4 cues", "4/4 cues"]


async def test_stage_carries_stress_marks_from_the_batch_files(tmp_path: Path) -> None:
    ctx, _ = ctx_for(tmp_path, "ru", transliteration={"stress_marks": True})
    cues = corpus_cues("ru")[:1]
    ctx.work.write_json("translated.json", cues)
    batch = TranslatedCue(
        i=0,
        tokens=cues[0].tokens,
        translit=cues[0].translit,
        vocalized=["Приве́т,", "как", "дела́?"],
        lit=cues[0].lit,
        natural=cues[0].natural,
        notes=[],
    )
    result = BatchResult(cues=[batch], usage=TokenUsage(), requests=1, model="m")
    ctx.work.write_json("translate/batch_000.json", result)
    await TransliterateStage().run(ctx)
    out = ctx.work.read_list("transliterated.json", Cue)
    assert out[0].translit == ["Privét,", "kak", "delá?"]
    assert CueFlag.TRANSLIT_MISMATCH not in out[0].flags


@needs_extra
@pytest.mark.parametrize("flag", [True, False])
async def test_polyphone_keeps_llm_reading(tmp_path: Path, flag: bool) -> None:
    """行路 "walk": the LLM reads 行 haang4 in context and that is line B; PyCantonese, given the
    character alone, says hong6 and the cue is flagged."""
    ctx, _ = ctx_for(tmp_path, "yue", transliteration={"flag_disagreements": flag})
    cue = Cue(
        index=0, start_ms=0, end_ms=1000, source="行路。", tokens=["行", "路", "。"],
        translit=["haang4", "lou6", "."], lit=[LitPair(gloss="walk", token=0)], natural="Walk.",
    )  # fmt: skip
    ctx.work.write_json("translated.json", [cue])
    data = await TransliterateStage().run(ctx)
    assert data is not None and data["mismatches"] == 1
    out = ctx.work.read_list("transliterated.json", Cue)[0]
    assert out.translit == ["haang4", "lou6", "."]
    assert (CueFlag.TRANSLIT_MISMATCH in out.flags) is flag


async def test_stage_without_the_extra_keeps_the_llm_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hide_extra(monkeypatch)
    ctx, _ = ctx_for(tmp_path, "ja")
    ctx.work.write_json("translated.json", corpus_cues("ja"))
    data = await TransliterateStage().run(ctx)
    cues = len(lines("ja"))
    assert data == {"scheme": "llm.default", "library": False, "cues": cues, "mismatches": 0}
    out = ctx.work.read_list("transliterated.json", Cue)
    assert [c.translit for c in out] == [line["translit"] for line in lines("ja")]


async def test_lesson6_line_b_stays_aligned_with_the_tokens(tmp_path: Path) -> None:
    """Lesson 6: one line B entry per source token, whatever the LLM returned."""
    for language in ("ru", "ko"):
        ctx, _ = ctx_for(tmp_path / language, language)
        cues = corpus_cues(language)
        cues[1] = cues[1].model_copy(update={"translit": None})  # e.g. the LLM left it out
        ctx.work.write_json("translated.json", cues)
        await TransliterateStage().run(ctx)
        for cue in ctx.work.read_list("transliterated.json", Cue):
            assert cue.translit is not None and len(cue.translit) == len(cue.tokens)


def test_stage_applies_only_with_line_b(tmp_path: Path) -> None:
    stage = TransliterateStage()
    assert not stage.applies(ctx_for(tmp_path, "ru", learning={"transliteration": False})[0])
    assert not stage.applies(ctx_for(tmp_path, "fr")[0])
    ctx, _ = ctx_for(tmp_path, "ru")
    ctx.plan = None
    assert not stage.applies(ctx)


class LineBTranslator:
    """Answers every cue with whitespace tokens, filling translit/vocalized when asked."""

    def __init__(self) -> None:
        self.requests: list[BatchRequest] = []

    def _answer(self, request: BatchRequest) -> BatchResult:
        self.requests.append(request)
        spec = request.translit
        cues = []
        for c in request.cues:
            tokens = c.text.split()
            cues.append(
                TranslatedCue(
                    i=c.i,
                    tokens=tokens,
                    translit=["?" + t for t in tokens] if spec else None,
                    vocalized=list(tokens) if spec and spec.want_vocalized else None,
                    lit=[LitPair(gloss="x", token=0)],
                    natural=f"[{c.text}]",
                    notes=[],
                )
            )
        return BatchResult(cues=cues, usage=TokenUsage(input_tokens=1), requests=1, model="m")

    async def translate_batch(self, request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        return self._answer(request)

    async def review_batch(self, request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        return self._answer(request)

    async def aclose(self) -> None:
        return None


def ru_prepared() -> list[PreparedCue]:
    return [
        PreparedCue(index=n, start_ms=n * 2000, end_ms=n * 2000 + 1500, text=line["text"])
        for n, line in enumerate(lines("ru"))
    ]


async def test_translate_stage_asks_for_line_b(tmp_path: Path) -> None:
    ctx, job = ctx_for(tmp_path, "ru")
    ctx.work.write_json("prepared.json", ru_prepared())
    translator = LineBTranslator()
    ctx._translator = translator  # type: ignore[assignment]
    await TranslateStage().run(ctx)
    spec = translator.requests[0].translit
    assert spec is not None and spec.scheme == "cyrillic.bgn_pcgn" and not spec.want_vocalized
    assert "BGN/PCGN" in spec.instructions
    assert ctx.work.read_list("translated.json", Cue)[0].translit == ["?Привет,", "?как", "?дела?"]
    with_b = job.budget[0]
    # Toggle off: no line B is requested and the estimate is smaller.
    ctx, job = ctx_for(tmp_path / "off", "ru", learning={"transliteration": False})
    ctx.work.write_json("prepared.json", ru_prepared())
    translator = LineBTranslator()
    ctx._translator = translator  # type: ignore[assignment]
    await TranslateStage().run(ctx)
    assert translator.requests[0].translit is None
    assert with_b is not None and job.budget[0] is not None and job.budget[0] < with_b


async def test_translate_stage_warns_about_a_missing_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hide_extra(monkeypatch)
    ctx, job = ctx_for(tmp_path, "yue")
    ctx.work.write_json(
        "prepared.json", [PreparedCue(index=0, start_ms=0, end_ms=900, text="你 好")]
    )
    translator = LineBTranslator()
    ctx._translator = translator  # type: ignore[assignment]
    await TranslateStage().run(ctx)
    spec = translator.requests[0].translit
    assert spec is not None and spec.scheme == "llm.default" and spec.instructions == LLM_HINT
    assert [code for code, _ in job.warnings] == ["translit_unavailable"]
    await TranslateStage().run(ctx)  # resumed with every batch on disk: no second warning
    assert len(job.warnings) == 1


async def test_verify_gives_reviewed_cues_line_b(job_db: None, tmp_path: Path) -> None:
    row = await make_job("running", type="generate", lane="media")
    source_plan = plan().model_copy(update={"language": "ru"})
    ctx, _ = context(tmp_path, snap=snap("ru"), job_id=row.id, source_plan=source_plan)
    prepared = ru_prepared()[:2]
    ctx.work.write_json("prepared.json", prepared)
    first = corpus_cues("ru")[0]
    ctx.work.write_json("transliterated.json", [first])  # cue 1 is missing: it is reviewed
    ctx.work.write_json("translated.json", [])
    translator = LineBTranslator()
    ctx._translator = translator  # type: ignore[assignment]
    await VerifyStage().run(ctx)
    assert translator.requests[0].translit is not None  # the review asks for line B too
    verified = {c.index: c for c in ctx.work.read_list("verified.json", Cue)}
    assert verified[0].translit == first.translit
    # The library's line B replaces the review model's ("?Я", ...): library authority.
    assert verified[1].translit == ["Ya", "ne", "znayu,", "gde", "moy", "telefon."]
    assert CueFlag.TRANSLIT_MISMATCH in verified[1].flags


def dialogue(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig")
    return "\n".join(line for line in text.splitlines() if line.startswith("Dialogue:"))


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_cyrillic_job_writes_line_b_and_the_toggle_removes_it(pipeline: Pipeline) -> None:
    """PR-22 acceptance 6."""
    for enabled in (True, False):
        learning = {"code": "ru", "transliteration": enabled}
        await pipeline.configure(
            languages={"native_language": "en", "learning_languages": [learning]}
        )
        media = pipeline.media(language="ru")
        job = await pipeline.generate(media.video, language="ru")
        assert job.status == "completed", (job.error_code, job.error_message)
        text = dialogue(media.video.with_name(f"{media.video.stem}.ru.learn.ass"))
        assert ("Privet," in text) is enabled
        assert ("znayu," in text) is enabled
        assert "Привет," in text  # line A either way


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_job_without_the_extra_falls_back_to_the_llm(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-22 acceptance 5: Japanese without the translit extra uses the LLM's line B, warns and
    completes."""
    hide_extra(monkeypatch)
    await pipeline.configure(
        languages={"native_language": "en", "learning_languages": [{"code": "ja"}]}
    )
    media = pipeline.media(language="ja")
    job = await pipeline.generate(media.video, language="ja")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert [w["code"] for w in job.warnings or []] == ["translit_unavailable"]
    text = dialogue(media.video.with_name(f"{media.video.stem}.ja.learn.ass"))
    assert "kyō" in text  # the corpus (LLM) reading of 今日
