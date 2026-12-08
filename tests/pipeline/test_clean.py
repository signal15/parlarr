import pytest
from pydantic import Field

from parlarr.core.models import SourceCue
from parlarr.pipeline.clean import clean_cues, is_music, strip_sdh
from parlarr.settings.sections.processing import DEFAULT_JUNK_PATTERNS, CleaningConfig


class PreparedCue(SourceCue):
    """Stand-in for pipeline.models.PreparedCue (PR-10, docs/design/02-contracts.md 6.4)."""

    original_text: str | None = None
    whisper_text: str | None = None
    confidence: float | None = None
    flags: list[str] = Field(default_factory=list)


def cue(index: int, text: str, flags: list[str] | None = None) -> PreparedCue:
    return PreparedCue(
        index=index, start_ms=index * 1000, end_ms=index * 1000 + 900, text=text, flags=flags or []
    )


def clean(cues: list[PreparedCue], **config: bool) -> list[PreparedCue]:
    return clean_cues(cues, CleaningConfig(**config), DEFAULT_JUNK_PATTERNS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("♪ La nuit tombe sur la ville ♪", True, id="lyrics"),
        pytest.param("♪ Je marche seule\n♪ dans la nuit", True, id="lyrics-two-lines"),
        pytest.param("♪♪", True, id="notes-only"),
        pytest.param("Tu entends ? ♪", True, id="ends-with-note"),
        pytest.param("Tu entends la musique ?", False, id="dialogue"),
        pytest.param("- Salut !\n♪ la la la ♪", False, id="dialogue-and-lyrics"),
        pytest.param("", False, id="empty"),
    ],
)
def test_is_music(text: str, expected: bool) -> None:
    assert is_music(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("[porte qui claque] Yanis, arrête !", "Yanis, arrête !", id="bracket-tag"),
        pytest.param("(soupir) Bon, d'accord.", "Bon, d'accord.", id="paren-tag"),
        pytest.param("MARGAUX: T'as vu mon vélo ?", "T'as vu mon vélo ?", id="speaker"),
        pytest.param(
            "- INÈS: Salut.\n- YANIS: Salut !", "- Salut.\n- Salut !", id="speakers-with-dashes"
        ),
        pytest.param("[RIRES]\nC'est ouf.", "C'est ouf.", id="tag-line-removed"),
        pytest.param("Note: c'est fermé.", "Note: c'est fermé.", id="mixed-case-label-kept"),
        pytest.param("Il est 8:30.", "Il est 8:30.", id="time-kept"),
        pytest.param("[musique]", "", id="only-tag"),
        pytest.param("*bruit*", "", id="only-asterisk-tag"),
        pytest.param("*bruit de pas*", "", id="asterisk-tag-several-words"),
        pytest.param("*cris* Viens ici !", "Viens ici !", id="asterisk-tag-first"),
        pytest.param("Viens ici ! *rires*", "Viens ici !", id="asterisk-tag-last"),
        pytest.param("Allez. *rires* Viens.", "Allez. Viens.", id="asterisk-tag-inside"),
        pytest.param("-*rires*\n- Arrête !", "- Arrête !", id="asterisk-tag-with-dash"),
        pytest.param("C'est de la m*rde !", "C'est de la m*rde !", id="masked-word-kept"),
        pytest.param("What the f*** is this", "What the f*** is this", id="masked-end-kept"),
        pytest.param("p*tain de m*rde", "p*tain de m*rde", id="two-masked-words-kept"),
    ],
)
def test_strip_sdh(text: str, expected: str) -> None:
    assert strip_sdh(text) == expected


def test_clean_drops_music_by_default_and_keeps_indices() -> None:
    cues = [cue(0, "Salut."), cue(1, "♪ La nuit tombe ♪"), cue(2, "Ça va ?")]
    assert [c.index for c in clean(cues)] == [0, 2]


def test_clean_keeps_and_flags_music_when_asked() -> None:
    (kept,) = clean([cue(1, "♪ La nuit tombe ♪")], keep_music=True)
    assert kept.flags == ["music"]
    assert kept.text == "♪ La nuit tombe ♪"


def test_clean_drops_credits_unless_disabled() -> None:
    cues = [cue(0, "Sous-titres réalisés par la communauté d'Amara.org"), cue(1, "Salut.")]
    assert [c.index for c in clean(cues)] == [1]
    assert [c.index for c in clean(cues, drop_credits=False)] == [0, 1]


def test_clean_strips_sdh_and_flags_it() -> None:
    (c,) = clean([cue(0, "[sonnerie] MARGAUX: Allô ?", flags=["low_confidence"])])
    assert c.text == "Allô ?"
    assert c.flags == ["low_confidence", "sdh_stripped"]


def test_clean_keeps_sdh_when_asked() -> None:
    (c,) = clean([cue(0, "[sonnerie] Allô ?")], keep_sdh=True)
    assert (c.text, c.flags) == ("[sonnerie] Allô ?", [])


def test_clean_drops_cues_left_empty() -> None:
    cues = [cue(0, "[musique]"), cue(1, "..."), cue(2, "  \n  "), cue(3, "Oui."), cue(4, "*bruit*")]
    assert [c.index for c in clean(cues)] == [3]


def test_clean_strips_asterisk_tag_and_keeps_cue_times() -> None:
    original = cue(2, "*cris* Viens ici !")
    (c,) = clean([original])
    assert (c.text, c.flags) == ("Viens ici !", ["sdh_stripped"])
    assert (c.start_ms, c.end_ms) == (original.start_ms, original.end_ms)
    (kept,) = clean([original], keep_sdh=True)
    assert (kept.text, kept.flags) == ("*cris* Viens ici !", [])


def test_clean_removes_empty_lines_inside_a_cue() -> None:
    (c,) = clean([cue(0, "Salut.\n\n  \nÇa va ?")])
    assert c.text == "Salut.\nÇa va ?"


def test_clean_returns_unchanged_cues_as_they_are() -> None:
    original = cue(0, "Salut.")
    (c,) = clean([original])
    assert c is original
