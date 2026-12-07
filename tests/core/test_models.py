import pytest
from pydantic import ValidationError

from parlarr.core.models import (
    Cue,
    CueFlag,
    LitPair,
    SourceCue,
    Transcript,
    TranscriptSegment,
    Word,
)

# Invented dialogue, not taken from any film.
TOKENS = ["Je", "ne", "sais", "pas", "."]


def cue(**overrides: object) -> Cue:
    data: dict[str, object] = {
        "index": 0,
        "startMs": 1000,
        "endMs": 2500,
        "source": "Je ne sais pas.",
        "tokens": TOKENS,
        "lit": [["I", 0], ["don't", 3], ["know", 2]],
        "natural": "I don't know.",
    }
    data.update(overrides)
    return Cue.model_validate(data)


def test_cue_round_trips_with_camel_case_aliases() -> None:
    c = cue(translit=None, confidence=0.9, flags=[CueFlag.SOURCE_FIXED], originalText="Je sais pas")
    dumped = c.model_dump(mode="json")
    assert dumped["startMs"] == 1000
    assert dumped["originalText"] == "Je sais pas"
    assert dumped["flags"] == ["source_fixed"]
    assert "start_ms" not in dumped
    assert Cue.model_validate(dumped) == c


def test_cue_accepts_snake_case_field_names() -> None:
    c = Cue(
        index=1,
        start_ms=0,
        end_ms=10,
        source="Salut",
        tokens=["Salut"],
        lit=[LitPair(gloss="Hi", token=0)],
        natural="Hi",
    )
    assert c.end_ms == 10
    assert c.notes == [] and c.flags == [] and c.translit is None


def test_lit_pair_serialises_as_array_and_accepts_both_forms() -> None:
    c = cue(lit=[["I", 0], {"gloss": "know", "token": 2}])
    assert c.model_dump(mode="json")["lit"] == [["I", 0], ["know", 2]]
    assert c.model_dump_json().count('["I",0]') == 1
    assert LitPair.model_validate(("x", 1)) == LitPair(gloss="x", token=1)


def test_lit_pair_rejects_wrong_arity() -> None:
    with pytest.raises(ValidationError, match="two-item array"):
        LitPair.model_validate(["only gloss"])


def test_lesson6_every_lit_index_must_point_at_a_token() -> None:
    """Spec lesson 6: word alignment is the core data, so every gloss index is validated."""
    cue(lit=[["full stop", 4]])  # the last index is fine
    with pytest.raises(ValidationError, match="out of range for 5 tokens"):
        cue(lit=[["ghost", 5]])
    with pytest.raises(ValidationError):
        cue(lit=[["negative", -1]])


def test_lesson6_one_to_many_and_many_to_one_alignments_are_valid() -> None:
    c = cue(lit=[["it", 0], ["is", 0], ["not", 1], ["not", 3]])
    assert [p.token for p in c.lit] == [0, 0, 1, 3]


def test_translit_must_match_token_count() -> None:
    cue(translit=["zhə", "nə", "sɛ", "pa", "."])
    with pytest.raises(ValidationError, match="translit has 2 items but there are 5 tokens"):
        cue(translit=["zhə", "nə"])


def test_tokens_must_not_be_empty() -> None:
    with pytest.raises(ValidationError):
        cue(tokens=[], lit=[])


@pytest.mark.parametrize(("start", "end"), [(1000, 1000), (2000, 1000), (-1, 10)])
def test_cue_timing_must_be_ordered_and_non_negative(start: int, end: int) -> None:
    with pytest.raises(ValidationError):
        cue(startMs=start, endMs=end)


def test_confidence_is_a_probability() -> None:
    with pytest.raises(ValidationError):
        cue(confidence=1.5)


def test_cue_index_is_non_negative() -> None:
    with pytest.raises(ValidationError):
        cue(index=-1)


def test_source_cue_normalises_line_breaks() -> None:
    sc = SourceCue(index=0, start_ms=0, end_ms=1, text="一\\Nun\r\ndeux\rtrois\u2028quatre")
    assert sc.text == "一\nun\ndeux\ntrois\nquatre"
    with pytest.raises(ValidationError):
        SourceCue(index=0, start_ms=5, end_ms=5, text="x")


def test_transcript_parses_whisper_style_payload() -> None:
    t = Transcript.model_validate(
        {
            "language": "fr",
            "durationMs": 4000,
            "segments": [
                {
                    "startMs": 0,
                    "endMs": 1200,
                    "text": " Bonjour à tous.",
                    "avgLogprob": -0.2,
                    "noSpeechProb": 0.01,
                    "compressionRatio": 1.1,
                    "words": [{"startMs": 0, "endMs": 400, "text": "Bonjour", "probability": 0.98}],
                }
            ],
        }
    )
    assert t.segments[0].words[0] == Word(start_ms=0, end_ms=400, text="Bonjour", probability=0.98)
    assert TranscriptSegment(start_ms=5, end_ms=5, text="").words == []
    with pytest.raises(ValidationError):
        Word(start_ms=0, end_ms=1, text="x", probability=1.2)


def test_cue_flag_values() -> None:
    assert {f.value for f in CueFlag} == {
        "low_confidence",
        "source_fixed",
        "translit_mismatch",
        "contamination_suspect",
        "music",
        "sdh_stripped",
        "needs_gloss",
    }


def test_json_schema_describes_lit_pairs_as_arrays_in_responses() -> None:
    schema = Cue.model_json_schema(mode="serialization")
    assert schema["$defs"]["LitPair"]["prefixItems"] == [{"type": "string"}, {"type": "integer"}]
    required = {"index", "startMs", "endMs", "source", "tokens", "lit", "natural"}
    assert set(Cue.model_json_schema()["required"]) == required
