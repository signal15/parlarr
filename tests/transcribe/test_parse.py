import json
from typing import Any

import pytest

from parlarr.transcribe import TranscriptionError, parse_verbose_json
from parlarr.transcribe.parse import MAX_WORD_MS
from tests.helpers import TESTS_DIR

TRANSCRIPTS = TESTS_DIR / "fixtures" / "transcripts"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((TRANSCRIPTS / name).read_text(encoding="utf-8"))
    return data


def words_of(data: dict[str, Any], offset_ms: int = 0) -> list[tuple[int, int, str]]:
    transcript = parse_verbose_json(data, offset_ms=offset_ms)
    return [(w.start_ms, w.end_ms, w.text) for s in transcript.segments for w in s.words]


def test_nested_whispercpp_tokens_merge_into_words() -> None:
    transcript = parse_verbose_json(load("nested_words.json"))
    assert transcript.language == "fr"
    assert transcript.duration_ms == 6200
    first, second = transcript.segments
    assert first.text == "Salut Inès, tu viens ce soir ?"
    assert [w.text for w in first.words] == [
        " Salut",
        " Inès,",
        " tu",
        " viens",
        " ce",
        " soir",
        " ?",
    ]
    ines = first.words[1]
    assert (ines.start_ms, ines.end_ms, ines.probability) == (900, 1320, 0.64)
    assert [w.text for w in second.words] == [" Oui,", " j'arrive", " vers", " huit", " heures."]
    assert "".join(w.text for w in second.words).strip() == second.text
    assert (first.avg_logprob, first.no_speech_prob, first.compression_ratio) == (-0.31, 0.01, None)


def test_openai_top_level_words_are_assigned_to_segments_by_time() -> None:
    transcript = parse_verbose_json(load("openai_top_level_words.json"))
    first, second = transcript.segments
    assert [w.text for w in first.words] == [" Salut", " Inès,", " tu", " viens", " ce", " soir ?"]
    assert [w.text for w in second.words] == [" Oui,", " j'arrive", " vers", " huit", " heures."]
    for seg in transcript.segments:
        assert "".join(w.text for w in seg.words).strip() == seg.text
        assert all(w.probability is None for w in seg.words)
    assert first.compression_ratio == 1.12


@pytest.mark.parametrize(
    ("text", "bare", "expected"),
    [
        (" ¿Qué pasa? ¡Vamos!", ["Qué", "pasa", "Vamos"], [" ¿Qué", " pasa?", " ¡Vamos!"]),
        (
            " Il a dit « bonjour ».",
            ["Il", "a", "dit", "bonjour"],
            [" Il", " a", " dit", " « bonjour »."],
        ),
        (" *cris* Viens ici !", ["cris", "Viens", "ici"], [" *cris*", " Viens", " ici !"]),
        (" (rires) Viens.", ["rires", "Viens"], [" (rires)", " Viens."]),
        (' "Hello," she said.', ["Hello", "she", "said"], [' "Hello,"', " she", " said."]),
    ],
)
def test_top_level_words_keep_opening_punctuation(
    text: str, bare: list[str], expected: list[str]
) -> None:
    data = {
        "segments": [{"start": 0, "end": len(bare), "text": text}],
        "words": [{"word": word, "start": i, "end": i + 1} for i, word in enumerate(bare)],
    }
    restored = [word for _, _, word in words_of(data)]
    assert "".join(restored) == text
    assert restored == expected


@pytest.mark.parametrize(
    ("text", "second"),
    [("Oui, alors, viens.", " viens."), ("Oui, alors,   « viens ».", " « viens ».")],
)
def test_top_level_words_do_not_pick_up_missing_dialogue(text: str, second: str) -> None:
    data = {
        "segments": [{"start": 0, "end": 2, "text": text}],
        "words": [
            {"word": "Oui", "start": 0, "end": 0.5},
            {"word": "viens", "start": 1, "end": 2},
        ],
    }
    assert words_of(data) == [(0, 500, " Oui,"), (1000, 2000, second)]


def test_nested_and_top_level_forms_give_the_same_word_starts() -> None:
    nested = [s for s, _, _ in words_of(load("nested_words.json"))]
    top = [s for s, _, _ in words_of(load("openai_top_level_words.json"))]
    assert nested == [*top[:6], 2600, *top[6:]]  # OpenAI has no separate " ?" token


def test_without_words() -> None:
    data = load("openai_top_level_words.json")
    del data["words"]
    transcript = parse_verbose_json(data)
    assert [s.text for s in transcript.segments] == [
        "Salut Inès, tu viens ce soir ?",
        "Oui, j'arrive vers huit heures.",
    ]
    assert all(not s.words for s in transcript.segments)
    assert (transcript.segments[1].start_ms, transcript.segments[1].end_ms) == (3400, 6000)


def test_offset_is_added_to_every_time_but_not_to_the_duration() -> None:
    transcript = parse_verbose_json(load("nested_words.json"), offset_ms=60_000)
    assert transcript.segments[0].start_ms == 60_500
    assert transcript.segments[0].words[0].start_ms == 60_520
    assert transcript.duration_ms == 6200


def test_top_level_words_without_segments_form_one_segment() -> None:
    data = {
        "language": "fr",
        "text": "Bonjour Yanis.",
        "segments": [],
        "words": [
            {"word": "Bonjour", "start": 0.1, "end": 0.5},
            {"word": "Yanis", "start": 0.6, "end": 1.0},
        ],
    }
    (segment,) = parse_verbose_json(data).segments
    assert (segment.start_ms, segment.end_ms, segment.text) == (100, 1000, "Bonjour Yanis.")
    assert [w.text for w in segment.words] == [" Bonjour", " Yanis."]


def test_unspaced_script_tokens_stay_separate() -> None:
    data = {
        "language": "japanese",
        "segments": [
            {
                "start": 0.0,
                "end": 1.0,
                "text": " 明日、行きます。",
                "words": [
                    {"word": " 明日", "start": 0.0, "end": 0.3},
                    {"word": "、", "start": 0.3, "end": 0.35},
                    {"word": "行きます", "start": 0.35, "end": 0.8},
                    {"word": "。", "start": 0.8, "end": 0.8},
                ],
            }
        ],
    }
    transcript = parse_verbose_json(data)
    assert transcript.language == "ja"
    words = [w.text for w in transcript.segments[0].words]
    assert words == [" 明日、", "行きます。"]


def test_values_are_normalised() -> None:
    data = {
        "language": "fr",
        "segments": [
            {
                "start": 2.0,
                "end": 1.5,  # end before start: clamped
                "text": " Allez.",
                "no_speech_prob": 1.2,
                "words": [
                    {"word": " Allez.", "start": 2.0, "end": 1.9, "probability": 1.0000001},
                    {"word": "  ", "start": 2.0, "end": 2.1, "probability": 0.5},
                ],
            },
            {"start": 0.0, "end": 1.0, "text": "Avant."},
        ],
    }
    transcript = parse_verbose_json(data)
    assert [s.text for s in transcript.segments] == ["Avant.", "Allez."]
    seg = transcript.segments[1]
    assert (seg.start_ms, seg.end_ms, seg.no_speech_prob) == (2000, 2000, 1.0)
    assert [(w.start_ms, w.end_ms, w.probability) for w in seg.words] == [(2000, 2000, 1.0)]


@pytest.mark.parametrize(
    ("language", "code"),
    [("french", "fr"), ("fr", "fr"), ("Portuguese", "pt"), ("klingon", None), (None, None)],
)
def test_language_name_or_code(language: str | None, code: str | None) -> None:
    assert parse_verbose_json({"language": language, "segments": []}).language == code


@pytest.mark.parametrize(
    "data",
    [
        {"text": "Bonjour."},  # plain json format: the server ignored verbose_json
        {"segments": "nope"},
        {"segments": [{"text": "no times"}]},
        {"segments": [{"start": "soon", "end": 1}]},
        {"segments": [], "words": [{"word": "x"}]},
        {"segments": [{"start": 1e400, "end": 1}]},  # response.json() gives inf
        {"segments": [{"start": 10**400, "end": 1}]},  # an int float() cannot hold
        {"segments": [{"start": 0, "end": 1}], "words": [{"word": "a", "start": 10**400}]},
        {"segments": [], "duration": 10**400},
        {"segments": [{"start": 0, "end": float("inf")}]},
        {"segments": [{"start": 0, "end": 1, "avg_logprob": float("nan")}]},
        {"segments": [{"start": 0, "end": 1, "words": [{"word": " a", "start": "inf", "end": 1}]}]},
        {"segments": [{"start": 0, "end": 1, "words": ["hi"]}]},
        {"segments": ["hi"]},
        {"segments": [{"start": 0, "end": 1}], "words": "abc"},
        {"segments": [{"start": 0, "end": 1}], "words": ["hi"]},
        {"segments": [], "duration": "x"},
    ],
)
def test_unsupported_responses(data: dict[str, Any]) -> None:
    with pytest.raises(TranscriptionError) as info:
        parse_verbose_json(data)
    assert info.value.code == "unsupported_response"
    assert not info.value.retryable


def test_top_level_word_missing_from_the_text_gets_a_space() -> None:
    data = {
        "segments": [{"start": 0, "end": 1, "text": "Bonjour."}],
        "words": [
            {"word": "Salut", "start": 0.0, "end": 0.4},
            {"word": "Bonjour", "start": 0.5, "end": 0.9},
        ],
    }
    words = parse_verbose_json(data).segments[0].words
    assert [w.text for w in words] == [" Salut", " Bonjour."]


def test_words_both_nested_and_top_level_are_not_doubled() -> None:
    data = load("nested_words.json")
    data["words"] = [w for s in data["segments"] for w in s["words"]]
    assert words_of(data) == words_of(load("nested_words.json"))


# A whisper.cpp segment whose first token was timed from the start of the silence before it.
STRETCHED: dict[str, Any] = {
    "language": "french",
    "segments": [
        {
            "start": 100.0,
            "end": 117.5,
            "text": " Alors on y va maintenant.",
            "words": [
                {"word": " Al", "start": 100.0, "end": 116.2},
                {"word": "ors", "start": 116.2, "end": 116.4},
                {"word": " on", "start": 116.4, "end": 116.6},
                {"word": " y", "start": 116.6, "end": 116.8},
                {"word": " va", "start": 116.8, "end": 117.0},
                {"word": " maintenant", "start": 117.0, "end": 117.4},
                {"word": ".", "start": 117.4, "end": 117.5},
            ],
        }
    ],
}


def test_a_stretched_first_word_keeps_its_end_and_lasts_max_word_ms() -> None:
    assert MAX_WORD_MS == 2000
    assert words_of(STRETCHED)[:2] == [(114400, 116400, " Alors"), (116400, 116600, " on")]


def test_a_word_exactly_max_word_ms_long_keeps_its_start() -> None:
    data = {
        "segments": [
            {
                "start": 1.0,
                "end": 5.9,
                "text": " Bon ben voilà",
                "words": [
                    {"word": " Bon", "start": 1.0, "end": 3.0},
                    {"word": " ben", "start": 3.0, "end": 5.5},
                    {"word": " voilà", "start": 5.5, "end": 5.9},
                ],
            }
        ]
    }
    assert words_of(data) == [(1000, 3000, " Bon"), (3500, 5500, " ben"), (5500, 5900, " voilà")]


def test_top_level_words_are_capped_too() -> None:
    data = {
        "text": "Alors on y va.",
        "segments": [{"start": 10.0, "end": 16.0, "text": "Alors on y va."}],
        "words": [
            {"word": "Alors", "start": 10.0, "end": 15.0},
            {"word": "on", "start": 15.0, "end": 15.3},
        ],
    }
    assert words_of(data) == [(13000, 15000, " Alors"), (15000, 15300, " on")]


def test_segments_without_words_are_not_capped() -> None:
    data = {"segments": [{"start": 0.0, "end": 9.0, "text": " Bah ouais, grave."}]}
    (seg,) = parse_verbose_json(data).segments
    assert (seg.start_ms, seg.end_ms, seg.words) == (0, 9000, [])
