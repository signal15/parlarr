from pathlib import Path

import pytest

from parlarr.core.models import SourceCue
from parlarr.settings.sections.sources import QualityGateConfig, SourceKind, SourcesSettings
from parlarr.sources.gate import evaluate
from parlarr.sources.models import (
    ProbeResult,
    SidecarFormat,
    SidecarInfo,
    TrackInfo,
    TrackKind,
    TrackRef,
    TrackVerdict,
    VerdictCode,
)
from parlarr.sources.probe import probe
from parlarr.sources.read import read_cues
from tests.corpus import lines
from tests.synth.media import SynthMedia
from tests.synth.timeline import CUE_COUNT, FORCED

pytestmark = pytest.mark.anyio
VIDEO = "/media/Invented Film (2031).mkv"
GATE = QualityGateConfig()
C = VerdictCode


def sub(
    index: int,
    language: str | None = "fr",
    *,
    codec: str = "subrip",
    title: str | None = None,
    forced: bool = False,
    hint: int | None = None,
) -> TrackInfo:
    image = codec in ("hdmv_pgs_subtitle", "dvd_subtitle")
    return TrackInfo(
        index=index,
        kind=TrackKind.SUBTITLE,
        codec=codec,
        language=language,
        raw_language=language,
        title=title,
        forced=forced,
        default=False,
        hearing_impaired=False,
        is_text=not image,
        is_image=image,
        cue_count_hint=hint,
    )


def sidecar(suffix: str, language: str | None, **flags: bool) -> SidecarInfo:
    fmt = SidecarFormat(suffix.rsplit(".", 1)[1])
    image = fmt in (SidecarFormat.SUP, SidecarFormat.IDX, SidecarFormat.SUB)
    return SidecarInfo(
        path=VIDEO.removesuffix(".mkv") + "." + suffix,
        format=fmt,
        language=language,
        forced=flags.get("forced", False),
        hearing_impaired=flags.get("hearing_impaired", False),
        is_text=not image,
        is_image=image,
    )


def probe_of(*tracks: TrackInfo, sidecars: tuple[SidecarInfo, ...] = ()) -> ProbeResult:
    return ProbeResult(
        video_path=VIDEO,
        size=1,
        mtime_ns=1,
        duration_ms=None,
        format_name=None,
        tracks=list(tracks),
        sidecars=list(sidecars),
    )


def cues(count: int, language: str = "fr", field: str = "text") -> list[SourceCue]:
    corpus = lines(language)
    return [
        SourceCue(
            index=k, start_ms=k * 2000, end_ms=k * 2000 + 1600, text=corpus[k % len(corpus)][field]
        )
        for k in range(count)
    ]


def verdict_for(verdicts: list[TrackVerdict], key: str) -> TrackVerdict:
    return next(v for v in verdicts if v.ref.key() == key)


def codes(verdict: TrackVerdict) -> set[VerdictCode]:
    return {r.code for r in verdict.reasons}


def judge(
    result: ProbeResult,
    by_ref: dict[str, list[SourceCue]] | None,
    *,
    bilingual_split: bool = True,
    ocr_available: bool = False,
    read_errors: dict[str, str] | None = None,
) -> list[TrackVerdict]:
    return evaluate(
        result,
        "fr",
        by_ref,
        GATE,
        bilingual_split=bilingual_split,
        ocr_available=ocr_available,
        read_errors=read_errors,
    )


def test_lesson1_forced_disposition_rejected() -> None:
    result = probe_of(sub(2), sub(3, forced=True), sub(4, "en"))
    verdicts = judge(
        result,
        {"embedded:2": cues(28), "embedded:3": cues(28), "embedded:4": cues(28, field="natural")},
    )
    forced = verdict_for(verdicts, "embedded:3")
    assert not forced.accepted and forced.usable_as == "none"
    assert codes(forced) == {C.FORCED_FLAG}
    assert forced.reasons[0].message == "Marked as forced in the file"
    assert forced.label == "Embedded #3 · SubRip · French (forced)"
    assert verdict_for(verdicts, "embedded:2").accepted


@pytest.mark.parametrize(
    "title", ["Forced", "Signs", "French (Signs & Songs)", "FORCED subs", "Commentary"]
)
def test_lesson1_forced_title_rejected(title: str) -> None:
    verdicts = judge(
        probe_of(sub(2, title=title), sub(3)), {"embedded:2": cues(28), "embedded:3": cues(28)}
    )
    titled = verdict_for(verdicts, "embedded:2")
    assert not titled.accepted
    assert codes(titled) == {C.TITLE_KEYWORD}
    reason = titled.reasons[0]
    assert reason.params["keyword"] in ("forced", "signs", "commentary")
    assert reason.message == f'Title contains "{reason.params["keyword"]}"'


def test_title_keywords_match_whole_words_only() -> None:
    verdicts = judge(probe_of(sub(2, title="Designs of Unforced Errors")), {"embedded:2": cues(28)})
    assert verdicts[0].accepted


def test_forced_sidecar_rejected_by_name() -> None:
    result = probe_of(
        sidecars=(sidecar("fr.srt", "fr"), sidecar("fr.forced.srt", "fr", forced=True))
    )
    full, forced = (f"sidecar:{s.path}" for s in result.sidecars)
    verdicts = judge(result, {full: cues(28), forced: cues(6)})
    v = verdict_for(verdicts, forced)
    assert codes(v) == {C.FORCED_FLAG, C.TITLE_KEYWORD, C.LOW_CUE_RATIO, C.TOO_FEW_CUES}
    messages = {r.code: r.message for r in v.reasons}
    assert messages[C.FORCED_FLAG] == "Marked as forced in the file name"
    assert messages[C.TITLE_KEYWORD] == 'File name contains "forced"'
    assert v.label == "Sidecar · fr.forced.srt · SubRip · French (forced)"
    assert verdict_for(verdicts, full).accepted


@pytest.mark.parametrize(
    ("count", "reference", "ratio"),
    [
        pytest.param(254, 563, 0.451, id="spec-254-of-563"),
        pytest.param(len(FORCED), CUE_COUNT, 0.214, id="synthetic-6-of-28"),
    ],
)
def test_lesson1_partial_track_rejected_by_cue_ratio(
    count: int, reference: int, ratio: float
) -> None:
    """Spec lesson 1: a track with under 60 % of the cues of the most complete other track
    (254 French cues against 563 English ones) is forced or partial."""
    result = probe_of(sub(2), sub(3, "en"))
    verdicts = judge(
        result, {"embedded:2": cues(count), "embedded:3": cues(reference, field="natural")}
    )
    partial = verdict_for(verdicts, "embedded:2")
    assert not partial.accepted
    [reason] = [r for r in partial.reasons if r.code is C.LOW_CUE_RATIO]
    assert reason.params == {
        "cues": count,
        "referenceCues": reference,
        "ratio": ratio,
        "threshold": 0.6,
    }
    assert reason.message == (
        f"Only {count} cues against {reference} in the most complete other track "
        f"({ratio:.0%}, below 60%): probably forced or partial"
    )
    assert (partial.cue_count, partial.reference_cue_count) == (count, reference)
    assert codes(partial) - {C.LOW_CUE_RATIO, C.TOO_FEW_CUES} == set()


def test_cue_ratio_uses_hints_without_cues() -> None:
    result = probe_of(sub(2, hint=254), sub(3, "en", hint=563))
    verdicts = judge(result, None)
    assert C.LOW_CUE_RATIO in codes(verdict_for(verdicts, "embedded:2"))
    assert verdict_for(verdicts, "embedded:2").reference_cue_count == 563


def test_reference_ignores_forced_tracks() -> None:
    result = probe_of(sub(2), sub(3, forced=True))
    verdicts = judge(result, {"embedded:2": cues(30), "embedded:3": cues(500)})
    assert verdict_for(verdicts, "embedded:2").reference_cue_count is None
    assert verdict_for(verdicts, "embedded:2").accepted


def test_lesson1_mostly_other_language_rejected() -> None:
    """A track tagged French whose text is English is rejected with a readable reason."""
    verdicts = judge(probe_of(sub(2)), {"embedded:2": cues(28, field="natural")})
    wrong = verdicts[0]
    assert not wrong.accepted and codes(wrong) == {C.WRONG_LANGUAGE}
    reason = wrong.reasons[0]
    assert reason.params == {"share": 0.0, "threshold": 0.7, "detected": "en"}
    assert reason.message == "Mostly English: only 0% of cues look French (at least 70% needed)"
    assert wrong.language_share == 0.0


def test_too_few_cues_rejected() -> None:
    verdicts = judge(probe_of(sub(2)), {"embedded:2": cues(5)})
    assert codes(verdicts[0]) == {C.TOO_FEW_CUES}
    assert verdicts[0].reasons[0].message == "Only 5 cues (at least 20 needed)"


@pytest.mark.parametrize(
    ("result", "key", "kind"),
    [
        pytest.param(
            probe_of(sub(6, codec="hdmv_pgs_subtitle")), "embedded:6", "PGS", id="pgs-embedded"
        ),
        pytest.param(
            probe_of(sub(7, codec="dvd_subtitle")), "embedded:7", "VobSub", id="vobsub-embedded"
        ),
        pytest.param(
            probe_of(sidecars=(sidecar("fr.sup", "fr"),)),
            f"sidecar:{VIDEO[:-4]}.fr.sup",
            "PGS",
            id="pgs-sidecar",
        ),
        pytest.param(
            probe_of(sidecars=(sidecar("fr.idx", "fr"), sidecar("fr.sub", "fr"))),
            f"sidecar:{VIDEO[:-4]}.fr.idx",
            "VobSub",
            id="vobsub-sidecar",
        ),
    ],
)
def test_lesson2_image_track_needs_ocr(result: ProbeResult, key: str, kind: str) -> None:
    """Spec lesson 2: image subtitles are not text; they are usable only through OCR."""
    without = judge(result, {})
    assert [v.ref.key() for v in without] == [key]  # the .sub of a VobSub pair is not repeated
    assert not without[0].accepted and without[0].usable_as == "none"
    assert codes(without[0]) == {C.IMAGE_NEEDS_OCR, C.OCR_UNAVAILABLE}
    assert without[0].reasons[0].message == f"Image-based subtitles ({kind}) need OCR"
    [with_ocr] = judge(result, {}, ocr_available=True)
    assert not with_ocr.accepted and with_ocr.usable_as == "ocr"
    assert codes(with_ocr) == {C.IMAGE_NEEDS_OCR}


def test_lesson2_ocr_off_by_default() -> None:
    """OCR is an optional source, disabled in the default priority list."""
    priority = {item.kind: item.enabled for item in SourcesSettings().priority}
    assert priority[SourceKind.OCR] is False
    assert all(enabled for kind, enabled in priority.items() if kind is not SourceKind.OCR)


def test_forced_image_track_is_not_usable_for_ocr() -> None:
    [v] = judge(probe_of(sub(6, codec="hdmv_pgs_subtitle", forced=True)), {}, ocr_available=True)
    assert v.usable_as == "none"


def test_bilingual_track_accepted_after_split() -> None:
    zh, fr = lines("zh"), lines("fr")
    texts = [f"{zh[k % len(zh)]['text']}\n{fr[k % len(fr)]['text']}" for k in range(28)]
    bilingual = [
        SourceCue(index=k, start_ms=k * 2000, end_ms=k * 2000 + 1600, text=t)
        for k, t in enumerate(texts)
    ]
    result = probe_of(sub(5, "zh", codec="ass", title="Simplified Chinese & French"))
    [v] = judge(result, {"embedded:5": bilingual})
    assert v.accepted and v.bilingual and v.usable_as == "text"
    assert codes(v) == {C.BILINGUAL_SPLIT}
    assert v.reasons[0].message == "Bilingual track: only its French lines are used"
    [off] = judge(result, {"embedded:5": bilingual}, bilingual_split=False)
    assert not off.accepted and C.WRONG_LANGUAGE in codes(off)


def test_metadata_only_language_tags() -> None:
    result = probe_of(
        sub(2, "en", title="English"),
        sub(3, "zh", codec="ass", title="Simplified Chinese & French"),
        sub(4, None),
        sub(5),
    )
    verdicts = judge(result, None)
    english = verdict_for(verdicts, "embedded:2")
    assert not english.accepted
    assert [r.message for r in english.reasons] == ["Tagged English, not French"]
    assert verdict_for(verdicts, "embedded:3").accepted
    assert verdict_for(verdicts, "embedded:3").bilingual
    untagged = verdict_for(verdicts, "embedded:4")
    assert codes(untagged) == {C.LANGUAGE_UNTAGGED} and not untagged.accepted
    assert verdict_for(verdicts, "embedded:5").accepted
    [no_split] = judge(
        probe_of(sub(3, "zh", title="Simplified Chinese & French")), None, bilingual_split=False
    )
    assert codes(no_split) == {C.WRONG_LANGUAGE}


@pytest.mark.parametrize(
    "title",
    [
        "日本語 / Français",  # the native name (issue #175)
        "Japanese & French",
        "JA / FR",  # ISO 639-1
        "jpn+fre",  # ISO 639-2/B
        "Japonais (FRA)",  # ISO 639-2/T
        "FRANÇAIS",  # casefolded
    ],
)
def test_lesson3_bilingual_title_names_the_target_by_name_or_code(title: str) -> None:
    [v] = judge(probe_of(sub(3, "ja", title=title)), None)
    assert v.accepted and v.bilingual and codes(v) == {C.BILINGUAL_SPLIT}, title


@pytest.mark.parametrize(
    "title",
    ["Japanese", "Infrared", "Fraction", "Freestyle", "Frenchmen", "jpn-frx"],
)
def test_title_naming_the_target_inside_a_word_is_no_bilingual_hint(title: str) -> None:
    [v] = judge(probe_of(sub(3, "ja", title=title)), None)
    assert not v.accepted and not v.bilingual and codes(v) == {C.WRONG_LANGUAGE}, title
    assert v.reasons[0].message == "Tagged Japanese, not French"


@pytest.mark.parametrize(
    ("title", "target"),
    [
        ("English (HI)", "hi"),  # the hearing-impaired tag, not Hindi
        ("English SDH / HI", "hi"),
        ("No subtitles", "no"),  # a word, not Norwegian
        ("This is English", "is"),  # not Icelandic
        ("English (he/him)", "he"),  # a list, but "him" is no language: not Hebrew
        ("Timing per scene", "fa"),  # "per" is ISO 639-2/B Persian
        ("English - may differ", "ms"),  # "may" is ISO 639-2/B Malay
        ("English (UK)", "uk"),  # a region qualifier, not Ukrainian
        ("English - UK", "uk"),
        ("English [ID]", "id"),  # not Indonesian
        ("English (CA)", "ca"),  # not Catalan
    ],
)
def test_code_that_is_a_word_or_tag_is_no_bilingual_hint(title: str, target: str) -> None:
    [v] = evaluate(
        probe_of(sub(3, "en", title=title)),
        target,
        None,
        GATE,
        bilingual_split=True,
        ocr_available=False,
    )
    assert not v.accepted and not v.bilingual and codes(v) == {C.WRONG_LANGUAGE}, title


@pytest.mark.parametrize(
    ("language", "title", "target"),
    [
        ("fr", "French (CA)", "ca"),
        ("fr", "fr-CA", "ca"),  # BCP 47 language-region
        ("en", "EN-FR", "fr"),  # read as the BCP 47 tag en-FR: no French named
        ("es", "Spanish (AR)", "ar"),
        ("nl", "Dutch (BE)", "be"),
    ],
)
def test_region_qualifier_is_no_bilingual_hint(language: str, title: str, target: str) -> None:
    [v] = evaluate(
        probe_of(sub(3, language, title=title)),
        target,
        None,
        GATE,
        bilingual_split=True,
        ocr_available=False,
    )
    assert not v.accepted and not v.bilingual and codes(v) == {C.WRONG_LANGUAGE}, title


@pytest.mark.parametrize("title", ["EN - FR", "English (US) - FR", "EN -FR"])
def test_dash_between_codes_with_spaces_separates_a_language_list(title: str) -> None:
    [v] = evaluate(
        probe_of(sub(3, "en", title=title)),
        "fr",
        None,
        GATE,
        bilingual_split=True,
        ocr_available=False,
    )
    assert v.accepted and v.bilingual and codes(v) == {C.BILINGUAL_SPLIT}, title


@pytest.mark.parametrize("title", ["English / Hindi", "EN / HIN", "en+hin"])
def test_hindi_named_by_name_or_code_still_counts(title: str) -> None:
    [v] = evaluate(
        probe_of(sub(3, "en", title=title)),
        "hi",
        None,
        GATE,
        bilingual_split=True,
        ocr_available=False,
    )
    assert v.accepted and v.bilingual, title


def test_native_name_in_a_script_without_spaces_needs_no_word_boundary() -> None:
    track = sub(3, "zh", title="中文&日本語字幕")  # "Chinese & Japanese subtitles"
    [v] = evaluate(probe_of(track), "ja", None, GATE, bilingual_split=True, ocr_available=False)
    assert v.accepted and v.bilingual
    [no] = evaluate(probe_of(track), "ko", None, GATE, bilingual_split=True, ocr_available=False)
    assert not no.accepted and codes(no) == {C.WRONG_LANGUAGE}


def test_untagged_track_accepted_when_content_passes() -> None:
    [v] = judge(probe_of(sub(2, None)), {"embedded:2": cues(28)})
    assert v.accepted and codes(v) == {C.LANGUAGE_UNTAGGED}
    assert v.label == "Embedded #2 · SubRip · Unknown language"
    [english] = judge(probe_of(sub(2, None)), {"embedded:2": cues(28, field="natural")})
    assert not english.accepted


def test_mislabelled_track_judged_by_content() -> None:
    [v] = judge(probe_of(sub(2, "en")), {"embedded:2": cues(28)})
    assert v.accepted and v.language_share == 1.0


def test_empty_and_unreadable_tracks() -> None:
    result = probe_of(sub(2), sub(3), sub(4))
    verdicts = judge(
        result, {"embedded:2": [], "embedded:4": cues(28)}, read_errors={"embedded:3": "bad header"}
    )
    empty, broken = verdict_for(verdicts, "embedded:2"), verdict_for(verdicts, "embedded:3")
    assert codes(empty) == {C.EMPTY} and not empty.accepted
    assert codes(broken) == {C.UNREADABLE} and not broken.accepted
    assert broken.reasons[0].params == {"error": "bad header"}
    assert broken.reasons[0].message == "Could not be read: bad header"


def test_reject_forced_can_be_disabled() -> None:
    config = QualityGateConfig(reject_forced=False, reject_title_keywords=[])
    result = probe_of(sub(2, forced=True, title="Forced"), sub(3))
    verdicts = evaluate(
        result,
        "fr",
        {"embedded:2": cues(28), "embedded:3": cues(28)},
        config,
        bilingual_split=True,
        ocr_available=False,
    )
    assert verdict_for(verdicts, "embedded:2").accepted


def test_hearing_impaired_is_informational() -> None:
    result = probe_of(sidecars=(sidecar("fr.sdh.srt", "fr", hearing_impaired=True),))
    [v] = judge(result, {f"sidecar:{VIDEO[:-4]}.fr.sdh.srt": cues(28)})
    assert v.accepted and codes(v) == {C.HEARING_IMPAIRED}
    assert v.label == "Sidecar · fr.sdh.srt · SubRip · French (SDH)"


def test_verdict_json_is_camel_case() -> None:
    [v] = judge(probe_of(sub(2), sub(3, "en")), {"embedded:2": cues(10), "embedded:3": cues(28)})[
        :1
    ]
    data = v.model_dump(mode="json")
    assert {"usableAs", "cueCount", "referenceCueCount", "languageShare"} <= set(data)
    assert data["ref"] == {"origin": "embedded", "streamIndex": 2, "path": None}
    assert {"code": "low_cue_ratio"}.items() <= data["reasons"][-1].items()


@pytest.mark.integration
async def test_gate_on_the_synthetic_file(synth_media: SynthMedia, tmp_path: Path) -> None:
    """Probe, read every text track and sidecar, then gate them for French."""
    result = await probe(synth_media.video)
    refs = [TrackRef(origin="embedded", stream_index=t.index) for t in result.tracks if t.is_text]
    refs += [TrackRef(origin="sidecar", path=s.path) for s in result.sidecars if s.is_text]
    by_ref = {ref.key(): await read_cues(ref, result, tmp_path) for ref in refs}
    verdicts = evaluate(result, "fr", by_ref, GATE, bilingual_split=True, ocr_available=False)
    s, side = (
        synth_media.streams,
        {k: f"sidecar:{p.resolve()}" for k, p in synth_media.sidecars.items()},
    )
    get = {v.ref.key(): v for v in verdicts}
    assert side["fr.sub"] not in get  # the .idx stands for the VobSub pair
    assert get[f"embedded:{s['fr']}"].accepted and get[f"embedded:{s['fr']}"].usable_as == "text"
    forced = get[f"embedded:{s['fr_forced']}"]
    assert {C.FORCED_FLAG, C.TITLE_KEYWORD, C.LOW_CUE_RATIO} <= codes(
        forced
    ) and not forced.accepted
    assert (forced.cue_count, forced.reference_cue_count) == (6, 28)
    assert C.WRONG_LANGUAGE in codes(get[f"embedded:{s['en']}"])
    bilingual = get[f"embedded:{s['zh_fr']}"]
    assert bilingual.accepted and bilingual.bilingual and C.BILINGUAL_SPLIT in codes(bilingual)
    for key in (f"embedded:{s['pgs']}", f"embedded:{s['vobsub']}", side["fr.sup"], side["fr.idx"]):
        assert codes(get[key]) == {C.IMAGE_NEEDS_OCR, C.OCR_UNAVAILABLE}, key
    assert get[side["fr.srt"]].accepted
    assert {C.FORCED_FLAG, C.LOW_CUE_RATIO} <= codes(get[side["fr.forced.srt"]])
    assert codes(get[side["es.srt"]]) == {C.WRONG_LANGUAGE}  # English text tagged Spanish
    assert {C.WRONG_LANGUAGE, C.HEARING_IMPAIRED} <= codes(get[side["en.sdh.srt"]])
    spanish = evaluate(result, "es", by_ref, GATE, bilingual_split=True, ocr_available=False)
    es_sidecar = next(v for v in spanish if v.ref.key() == side["es.srt"])
    assert not es_sidecar.accepted and es_sidecar.reasons[0].params["detected"] == "en"
    assert all(v.reasons or v.accepted for v in verdicts)
    assert all(r.message and "{" not in r.message for v in verdicts for r in v.reasons)
