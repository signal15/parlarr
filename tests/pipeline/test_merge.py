from pydantic import Field

from parlarr.core.models import CamelModel, LitPair, SourceCue
from parlarr.pipeline.merge import merge_batches


class PreparedCue(SourceCue):
    """Stand-in for pipeline.models.PreparedCue (PR-10, docs/design/02-contracts.md 6.4)."""

    original_text: str | None = None
    whisper_text: str | None = None
    confidence: float | None = None
    flags: list[str] = Field(default_factory=list)


class TranslatedCue(CamelModel):
    """Stand-in for translate.batch.TranslatedCue (PR-08, docs/design/02-contracts.md 4.2)."""

    i: int
    tokens: list[str]
    translit: list[str] | None = None
    vocalized: list[str] | None = None
    lit: list[LitPair]
    natural: str
    notes: list[str] = Field(default_factory=list)


PREPARED = [
    PreparedCue(index=0, start_ms=1000, end_ms=3000, text="Salut Margaux, t'as vu mon vélo ?"),
    PreparedCue(
        index=1,
        start_ms=3500,
        end_ms=5000,
        text="Il fait trop froid dans cet apartement.",
        confidence=0.8,
        flags=["low_confidence"],
        whisper_text="il fait trop froid dans cet appartement",
    ),
    PreparedCue(index=2, start_ms=6000, end_ms=7000, text="Tu veux un café ou un thé ?"),
]
SALUT = TranslatedCue.model_validate(
    {
        "i": 0,
        "tokens": ["Salut", "Margaux,", "t'as", "vu", "mon", "vélo", "?"],
        "lit": [["hi", 0], ["Margaux", 1], ["you", 2], ["have", 2], ["seen", 3], ["my", 4]],
        "natural": "Hi Margaux, have you seen my bike?",
    }
)
FROID = TranslatedCue.model_validate(
    {
        "i": 1,
        "tokens": ["Il", "fait", "trop", "froid", "dans", "cet", "appartement."],
        "lit": [["it", 0], ["makes", 1], ["too", 2], ["cold", 3], ["apartment", 6]],
        "natural": "It's way too cold in this apartment.",
        "notes": ["apartement → appartement (typo)"],
    }
)


def test_merge_attaches_timings_and_reports_missing() -> None:
    cues, missing = merge_batches(PREPARED, [FROID, SALUT], unspaced=False)
    assert [(c.index, c.start_ms, c.end_ms) for c in cues] == [(0, 1000, 3000), (1, 3500, 5000)]
    assert missing == [2]
    assert cues[0].source == "Salut Margaux, t'as vu mon vélo ?"
    assert cues[0].flags == []
    assert cues[0].original_text is None


def test_merge_source_fix_sets_flag_and_keeps_original_text() -> None:
    cues, _ = merge_batches(PREPARED, [FROID], unspaced=False)
    (froid,) = cues
    assert froid.flags == ["low_confidence", "source_fixed"]
    assert froid.original_text == "Il fait trop froid dans cet apartement."
    assert froid.whisper_text == "il fait trop froid dans cet appartement"
    assert froid.confidence == 0.8
    assert froid.notes == ["apartement → appartement (typo)"]


def test_merge_silent_source_fix_sets_flag_and_keeps_original_text() -> None:
    prepared = [PreparedCue(index=0, start_ms=0, end_ms=1000, text="Je sai pas")]
    translated = TranslatedCue.model_validate(
        {"i": 0, "tokens": ["Je", "sais", "pas"], "lit": [["I", 0]], "natural": "I don't know."}
    )
    (cue,), _ = merge_batches(prepared, [translated], unspaced=False)
    assert cue.flags == ["source_fixed"]
    assert cue.original_text == "Je sai pas"


def test_merge_whitespace_only_difference_is_not_a_source_fix() -> None:
    prepared = [PreparedCue(index=0, start_ms=0, end_ms=1000, text="Je  sais\npas ?")]
    translated = TranslatedCue.model_validate(
        {"i": 0, "tokens": ["Je", "sais", "pas", "?"], "lit": [["I", 0]], "natural": "No idea?"}
    )
    (cue,), _ = merge_batches(prepared, [translated], unspaced=False)
    assert cue.flags == []
    assert cue.original_text is None


def test_merge_prefers_fusion_original_text() -> None:
    prepared = [PREPARED[1].model_copy(update={"original_text": "Il fait trop froid ici."})]
    (froid,), _ = merge_batches(prepared, [FROID], unspaced=False)
    assert froid.original_text == "Il fait trop froid ici."


def test_merge_joins_unspaced_scripts_without_spaces() -> None:
    prepared = [PreparedCue(index=0, start_ms=0, end_ms=1000, text="今日は雨です")]
    translated = TranslatedCue.model_validate(
        {
            "i": 0,
            "tokens": ["今日", "は", "雨", "です"],
            "translit": ["kyō", "wa", "ame", "desu"],
            "lit": [["today", 0], ["rain", 2], ["is", 3]],
            "natural": "It's raining today.",
        }
    )
    (cue,), _ = merge_batches(prepared, [translated], unspaced=True)
    assert cue.source == "今日は雨です"
    assert cue.translit == ["kyō", "wa", "ame", "desu"]


def test_merge_treats_invalid_translation_as_missing() -> None:
    bad_index = SALUT.model_copy(update={"lit": [LitPair(gloss="hi", token=9)]})
    bad_translit = FROID.model_copy(update={"translit": ["only", "two"]})
    cues, missing = merge_batches(PREPARED, [bad_index, bad_translit], unspaced=False)
    assert cues == []
    assert missing == [0, 1, 2]


def test_merge_ignores_unknown_indices_and_keeps_the_last_translation() -> None:
    stray = SALUT.model_copy(update={"i": 7})
    retry = SALUT.model_copy(update={"natural": "Hey Margaux, seen my bike?"})
    cues, missing = merge_batches(PREPARED, [SALUT, stray, retry], unspaced=False)
    assert [c.index for c in cues] == [0]
    assert cues[0].natural == "Hey Margaux, seen my bike?"
    assert missing == [1, 2]
