from typing import Any

import pytest
from pydantic import ValidationError

from parlarr.core.models import Transcript, TranscriptSegment, Word
from parlarr.pipeline.segment import (
    OPEN_TAG_EXTRA_MS,
    OPEN_TAG_MAX_CHARS_FACTOR,
    batch_ranges,
    filter_segments,
    segment_transcript,
)
from parlarr.settings.sections import processing
from parlarr.settings.sections.processing import (
    HallucinationConfig,
    ProcessingSettings,
    SegmentationConfig,
)
from parlarr.transcribe import parse_verbose_json
from tests.synth import timeline
from tests.transcribe.test_parse import STRETCHED

SEG = SegmentationConfig()
HALL = HallucinationConfig()


def word(text: str, start: float, end: float) -> Word:
    return Word(start_ms=round(start * 1000), end_ms=round(end * 1000), text=text)


def segment(text: str, start: float = 0.0, end: float = 1.0, **extra: object) -> TranscriptSegment:
    return TranscriptSegment.model_validate(
        {"start_ms": round(start * 1000), "end_ms": round(end * 1000), "text": text, **extra}
    )


def spoken(text: str, start: float, step: float = 0.3, **extra: object) -> TranscriptSegment:
    """A segment whose words (with Whisper's leading spaces) follow each other every ``step`` s."""
    words = [
        word(" " + w, start + k * step, start + k * step + step * 0.8)
        for k, w in enumerate(text.split())
    ]
    return TranscriptSegment(
        start_ms=words[0].start_ms,
        end_ms=words[-1].end_ms,
        text=" " + text,
        words=words,
        **extra,
    )


def texts(transcript_segments: list[TranscriptSegment]) -> list[str]:
    return [c.text for c in segment_transcript(Transcript(segments=transcript_segments), SEG, HALL)]


# --- the prototype's _selfcheck() cases ---------------------------------------------------------


def test_selfcheck_gap_splits_and_junk_dropped() -> None:
    seg = TranscriptSegment(
        start_ms=0,
        end_ms=2500,
        text=" Bonjour. Ça va ?",
        words=[word(" Bonjour.", 0.0, 0.5), word(" Ça", 2.0, 2.2), word(" va ?", 2.2, 2.5)],
    )
    cues = segment_transcript(
        Transcript(segments=[seg, segment("Sous-titrage ST' 501", 3, 4)]), SEG, HALL
    )
    assert [c.text for c in cues] == ["Bonjour.", "Ça va ?"]


def test_selfcheck_min_duration_applied() -> None:
    seg = TranscriptSegment(
        start_ms=0,
        end_ms=2500,
        text=" Bonjour. Ça va ?",
        words=[word(" Bonjour.", 0.0, 0.5), word(" Ça", 2.0, 2.2), word(" va ?", 2.2, 2.5)],
    )
    cues = segment_transcript(Transcript(segments=[seg]), SEG, HALL)
    assert (cues[0].start_ms, cues[0].end_ms) == (0, 1000)


# --- lesson 5 -------------------------------------------------------------------------------


def test_lesson5_compression_ratio_does_not_drop_dialogue() -> None:
    # Whisper flags a whole 30-second window of heated dialogue with a high compression_ratio.
    lines = [
        "Tu vas me rendre mon vélo maintenant",
        "Non mais tu rigoles ou quoi",
        "Je te jure que je vais appeler Inès",
        "Vas-y appelle-la je m'en fiche",
    ]
    window = [spoken(t, 7.5 * k, compression_ratio=3.1) for k, t in enumerate(lines)]
    assert len(filter_segments(window, HALL)) == 4
    assert " ".join(texts(window)) == " ".join(lines)


def test_lesson5_exact_repeats_collapsed() -> None:
    loop = [spoken("On y va, on y va.", 3.0 * k) for k in range(3)]
    assert texts([*loop, spoken("Allez !", 12)]) == ["On y va, on y va.", "Allez !"]


def test_lesson5_repeats_collapsed_only_when_enabled() -> None:
    loop = [spoken("On y va.", 3.0 * k) for k in range(3)]
    kept = filter_segments(loop, HallucinationConfig(collapse_repeats=False))
    assert len(kept) == 3


def test_lesson5_letterless_and_credit_junk_dropped() -> None:
    segments = [
        segment("...", 0, 1),
        segment(" ♪ ♪", 1, 2),
        segment(" 1, 2, 3 !", 2, 3),
        segment(" Sous-titrage ST' 501", 3, 4),
        segment(" Sous-titres réalisés par la communauté d'Amara.org", 4, 5),
        segment(" Merci d'avoir regardé cette vidéo !", 5, 6),
        segment(" Thanks for watching!", 6, 7),
        segment(" Untertitel im Auftrag des ZDF, 2021", 7, 8),
        segment(" Tamara, viens voir.", 8, 9),
    ]
    assert [s.text for s in filter_segments(segments, HALL)] == [" Tamara, viens voir."]


def test_lesson5_no_speech_needs_low_logprob_too() -> None:
    silent = segment(" Hmm.", no_speech_prob=0.9, avg_logprob=-1.5)
    quiet_but_confident = segment(" Oui.", no_speech_prob=0.9, avg_logprob=-0.2)
    unscored = segment(" Non.")
    kept = filter_segments([silent, quiet_but_confident, unscored], HALL)
    assert [s.text for s in kept] == [" Oui.", " Non."]


# --- segmentation rules ---------------------------------------------------------------------


def test_segment_breaks_on_max_chars() -> None:
    long = "Je ne crois pas que ce soit une bonne idée de partir maintenant sans prévenir personne"
    seg = SegmentationConfig(max_chars_per_line=20, max_lines=2, max_duration_ms=60_000)
    cues = segment_transcript(Transcript(segments=[spoken(long, 0)]), seg, HALL)
    assert all(len(c.text) <= 40 for c in cues)
    assert " ".join(c.text for c in cues) == long


def test_segment_breaks_on_max_duration() -> None:
    slow = spoken("un deux trois quatre cinq six sept huit", 0, step=0.7)
    seg = SegmentationConfig(max_duration_ms=2000)
    cues = segment_transcript(Transcript(segments=[slow]), seg, HALL)
    assert len(cues) == 3
    assert all(c.end_ms - c.start_ms <= 2000 for c in cues)


def test_segment_breaks_after_sentence_end_past_min_chars() -> None:
    text = "Salut Margaux, t'as vu mon vélo ? Non, j'sais pas où il est."
    assert texts([spoken(text, 0)]) == [
        "Salut Margaux, t'as vu mon vélo ?",
        "Non, j'sais pas où il est.",
    ]
    short = "Oui. Non. Peut-être."
    assert texts([spoken(short, 0)]) == [short]


def test_segment_gap_split_is_configurable() -> None:
    seg = TranscriptSegment(
        start_ms=0, end_ms=2000, text=" a b", words=[word(" Oui", 0, 0.4), word(" non", 1.0, 1.4)]
    )
    transcript = Transcript(segments=[seg])
    assert len(segment_transcript(transcript, SEG, HALL)) == 1
    assert len(segment_transcript(transcript, SegmentationConfig(gap_split_ms=500), HALL)) == 2


def test_segment_min_duration_never_reaches_next_cue() -> None:
    seg = TranscriptSegment(
        start_ms=0,
        end_ms=1500,
        text=" Oui. Non.",
        words=[word(" Oui.", 0, 0.15), word(" Non.", 1.0, 1.2)],
    )
    cues = segment_transcript(Transcript(segments=[seg]), SEG, HALL)
    # Stretched to at most 50 ms before the next cue; the last cue gets the full minimum.
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 950), (1000, 2000)]


def test_segment_indices_are_consecutive() -> None:
    cues = segment_transcript(
        Transcript(segments=[spoken("Oui.", 0), spoken("Non.", 5), spoken("Si.", 10)]), SEG, HALL
    )
    assert [c.index for c in cues] == [0, 1, 2]


def test_segment_joins_bare_words_with_spaces() -> None:
    seg = TranscriptSegment(
        start_ms=0,
        end_ms=1000,
        text="Tu veux un café",
        words=[word(w, k * 0.2, k * 0.2 + 0.1) for k, w in enumerate(["Tu", "veux", "un", "café"])],
    )
    assert texts([seg]) == ["Tu veux un café"]


def test_segment_joins_unspaced_script_words_without_spaces() -> None:
    seg = TranscriptSegment(
        start_ms=0,
        end_ms=1000,
        text="今日は雨です",
        words=[
            word("今日", 0, 0.2),
            word("は", 0.2, 0.3),
            word("雨", 0.3, 0.5),
            word("です", 0.5, 0.8),
        ],
    )
    assert texts([seg]) == ["今日は雨です"]


def test_segment_without_word_timings_becomes_one_cue() -> None:
    assert texts([segment(" Bah ouais, grave.", 4, 6)]) == ["Bah ouais, grave."]


def words_segment(*words: Word) -> TranscriptSegment:
    return TranscriptSegment(
        start_ms=words[0].start_ms,
        end_ms=words[-1].end_ms,
        text="".join(w.text for w in words),
        words=list(words),
    )


def test_segment_keeps_an_asterisk_description_in_one_cue() -> None:
    # Long word timings would split the description at max_duration_ms (7 s) into three pieces.
    seg = words_segment(
        word(" *Bruit", 0, 9),
        word(" de", 9, 18),
        word(" bruit*", 18, 27),
        word(" Viens", 27.2, 27.6),
    )
    assert texts([seg]) == ["*Bruit de bruit*", "Viens"]


def test_segment_masked_word_does_not_hold_a_cue_open() -> None:
    seg = SegmentationConfig(max_duration_ms=2000)

    def split(text: str) -> list[str]:
        slow = spoken(text, 0, step=0.7)
        return [c.text for c in segment_transcript(Transcript(segments=[slow]), seg, HALL)]

    masked = split("Quelle m*rde un deux trois quatre cinq six")
    assert masked == ["Quelle m*rde un", "deux trois quatre", "cinq six"]
    # A real opening asterisk at the same place holds the cue open.
    assert split("Quelle *rires un deux trois quatre cinq six") == [
        "Quelle *rires un deux trois quatre cinq six"
    ]


def test_segment_unclosed_asterisk_holds_a_cue_open_for_a_limited_time() -> None:
    limit = SEG.max_duration_ms + OPEN_TAG_EXTRA_MS
    # Words 4 s apart: without the open description every one would be a cue of its own.
    seg = words_segment(
        word(" *bruit", 0, 1), *(word(" la", k * 5, k * 5 + 1) for k in range(1, 13))
    )
    cues = segment_transcript(Transcript(segments=[seg]), SEG, HALL)
    assert cues[0].text == "*bruit" + " la" * 7
    assert SEG.max_duration_ms < cues[0].end_ms - cues[0].start_ms <= limit
    assert [c.text for c in cues[1:]] == ["la"] * 5


@pytest.mark.parametrize(
    "later",
    [
        # Zero-length timings: the time limit is never reached.
        [word(" la", 1, 1) for _ in range(2000)],
        # Timings that go backwards from the opening asterisk.
        [word(" la", k * 0.02, k * 0.02) for k in range(2000)],
    ],
    ids=["zero-length", "backwards"],
)
def test_segment_unclosed_asterisk_holds_a_cue_open_for_limited_characters(
    later: list[Word],
) -> None:
    limit = SEG.max_chars_per_line * SEG.max_lines * OPEN_TAG_MAX_CHARS_FACTOR
    seg = words_segment(word(" *a", 60, 60), *later)
    cues = segment_transcript(Transcript(segments=[seg]), SEG, HALL)
    assert len(cues) > 1
    assert all(len(c.text) <= limit for c in cues)
    assert limit - 3 <= len(cues[0].text) <= limit


@pytest.mark.parametrize("language", ["fr", "ja"])
def test_segment_golden_from_invented_corpus(golden: Any, language: str) -> None:
    """The synthetic timeline's corpus lines as bare Whisper words (as the remote API returns
    them), segmented with the default settings."""
    segments = [
        TranscriptSegment(
            start_ms=start,
            end_ms=end,
            text=line["text"],
            words=[
                Word(start_ms=a, end_ms=b, text=w)
                for a, b, w in timeline.words(language, start, end, line)
            ],
        )
        for start, end, line in timeline.script(language, 12)
    ]
    cues = segment_transcript(Transcript(language=language, segments=segments), SEG, HALL)
    text = "\n".join(c.model_dump_json() for c in cues) + "\n"
    golden.check(text, f"segment/{language}.jsonl")


# --- batching -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "size", "expected"),
    [
        pytest.param(10, 4, [(0, 3), (4, 7), (8, 9)], id="remainder"),
        pytest.param(8, 4, [(0, 3), (4, 7)], id="exact"),
        pytest.param(3, 40, [(0, 2)], id="one-batch"),
        pytest.param(0, 40, [], id="empty"),
    ],
)
def test_batch_ranges(count: int, size: int, expected: list[tuple[int, int]]) -> None:
    assert batch_ranges(count, size) == expected


def test_batch_ranges_rejects_zero_size() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        batch_ranges(5, 0)


# --- settings section ------------------------------------------------------------------------


def test_processing_section_constants_and_defaults() -> None:
    assert (processing.NAME, processing.TAB, processing.ORDER) == ("processing", "sources", 20)
    assert processing.MODEL is ProcessingSettings
    s = ProcessingSettings()
    assert s.segmentation.model_dump(by_alias=False) == {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "min_duration_ms": 1000,
        "max_duration_ms": 7000,
        "gap_split_ms": 800,
        "sentence_end_min_chars": 25,
    }
    assert (s.hallucination.no_speech_prob, s.hallucination.avg_logprob) == (0.6, -1.0)
    assert s.hallucination.collapse_repeats
    assert (s.cleaning.keep_music, s.cleaning.keep_sdh, s.cleaning.drop_credits) == (
        False,
        False,
        True,
    )
    assert (s.verify.min_source_similarity, s.verify.duplicate_run_length) == (0.5, 4)


def test_processing_section_uses_camel_case_and_ignores_unknown_fields() -> None:
    s = ProcessingSettings.model_validate(
        {"segmentation": {"maxCharsPerLine": 30, "removedField": 1}, "oldSection": True}
    )
    assert s.segmentation.max_chars_per_line == 30
    schema = ProcessingSettings.model_json_schema(by_alias=True)
    assert "gapSplitMs" in schema["$defs"]["SegmentationConfig"]["properties"]


def test_processing_section_rejects_invalid_junk_pattern() -> None:
    with pytest.raises(ValidationError, match="invalid regular expression"):
        HallucinationConfig(junk_patterns=["(unclosed"])


def test_junk_patterns_match_separately() -> None:
    # Each pattern is compiled on its own: a leading inline flag and a repeated group name are
    # valid, and both still match at run time.
    hall = HallucinationConfig(junk_patterns=["(?i)amara", "(?P<w>abonnez)", "(?P<w>like)"])
    kept = filter_segments([segment("Amara.org"), segment("Abonnez-vous"), segment("Salut")], hall)
    assert [s.text for s in kept] == ["Salut"]


def test_music_notes_are_junk_unless_keep_music() -> None:
    lyrics = [segment("♪ La nuit tombe ♪"), segment("Salut", 1, 2)]
    assert [s.text for s in filter_segments(lyrics, HALL)] == ["Salut"]
    kept = filter_segments(lyrics, HALL, keep_music=True)
    assert [s.text for s in kept] == ["♪ La nuit tombe ♪", "Salut"]
    transcript = Transcript(segments=[segment("♪ La nuit tombe ♪")])
    assert segment_transcript(transcript, SEG, HALL) == []
    (cue,) = segment_transcript(transcript, SEG, HALL, keep_music=True)
    assert cue.text == "♪ La nuit tombe ♪"


def test_a_stretched_first_word_stays_with_its_sentence() -> None:
    """A first token timed from the start of the silence before it used to become a cue of its
    own lasting 16 s; parse_verbose_json caps it at MAX_WORD_MS, so the sentence is one cue."""
    cues = segment_transcript(parse_verbose_json(STRETCHED), SEG, HALL)
    assert [(c.text, c.start_ms, c.end_ms) for c in cues] == [
        ("Alors on y va maintenant.", 114400, 117500)
    ]
