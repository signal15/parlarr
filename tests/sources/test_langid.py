import pytest

from parlarr.core.languages import get_language
from parlarr.core.models import SourceCue
from parlarr.sources.langid import (
    detect,
    language_share,
    matches,
    most_common_language,
    require_language,
)
from tests.corpus import LANGUAGES, lines


def cues(texts: list[str]) -> list[SourceCue]:
    return [
        SourceCue(index=i, start_ms=i * 1000, end_ms=i * 1000 + 900, text=t)
        for i, t in enumerate(texts)
    ]


@pytest.mark.parametrize("language", LANGUAGES)
def test_detect_recognises_every_corpus_line(language: str) -> None:
    for line in lines(language):
        assert detect(line["text"]) == language, line["id"]
        assert detect(line["natural"]) == "en", line["id"]


@pytest.mark.parametrize("language", LANGUAGES)
def test_language_share_of_a_corpus_track_is_complete(language: str) -> None:
    assert language_share(cues([line["text"] for line in lines(language)]), language) == 1.0


def test_language_share_of_english_lines_tagged_spanish_is_low() -> None:
    english = cues([line["natural"] for line in lines("fr")])
    assert language_share(english, "es") < 0.7
    assert language_share(english, "en") == 1.0


def test_language_share_ignores_cues_without_letters() -> None:
    track = cues(["...", "♪ ♪", "Bonjour, c'est moi.", "12:30"])
    assert language_share(track, "fr") == 1.0
    assert language_share(cues(["...", "!!"]), "fr") == 0.0


def test_text_without_evidence_matches_on_script() -> None:
    french = get_language("fr")
    assert french is not None
    assert matches("Margaux !", french) is True
    assert matches("你好", french) is False
    assert matches("42", french) is None
    vietnamese = get_language("vi")
    assert vietnamese is not None and matches("Xin chào", vietnamese) is True


def test_detect_scripts_and_ties() -> None:
    assert detect("今日は雨ですね") == "ja"  # kana makes Han text Japanese
    assert detect("我找不到我的钥匙了") == "zh"
    assert detect("Margaux") is None  # a name carries no evidence
    assert detect("la") is None  # shared by several profiles
    assert detect("") is None


def test_most_common_language() -> None:
    assert most_common_language(["Where is it?", "I don't know.", "Margaux !"]) == "en"
    assert most_common_language(["Margaux"]) is None


def test_unknown_language_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown language"):
        require_language("xx-unknown")
    with pytest.raises(ValueError, match="unknown language"):
        language_share(cues(["Bonjour"]), "nope")
