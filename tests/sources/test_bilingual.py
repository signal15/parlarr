from parlarr.core.models import SourceCue
from parlarr.sources.bilingual import split_bilingual
from tests.synth.timeline import script


def track(texts: list[str]) -> list[SourceCue]:
    return [
        SourceCue(index=i, start_ms=i * 2000, end_ms=i * 2000 + 1600, text=t)
        for i, t in enumerate(texts)
    ]


def zh_fr_track() -> list[SourceCue]:
    """Invented "Simplified Chinese & French" cues: the zh line, ASS \\N, then the fr line."""
    return track(
        [
            f"{z[2]['text']}\\N{f[2]['text']}"
            for z, f in zip(script("zh"), script("fr"), strict=True)
        ]
    )


def test_lesson3_bilingual_track_split() -> None:
    """Spec lesson 3: a bilingual zh\\Nfr track yields only the wanted language's lines."""
    cues = zh_fr_track()
    french = split_bilingual(cues, "fr")
    assert french is not None
    assert [c.text for c in french] == [line["text"] for _, _, line in script("fr")]
    assert [(c.index, c.start_ms, c.end_ms) for c in french] == [
        (c.index, c.start_ms, c.end_ms) for c in cues
    ]
    chinese = split_bilingual(cues, "zh")
    assert chinese is not None
    assert [c.text for c in chinese] == [line["text"] for _, _, line in script("zh")]


def test_monolingual_tracks_are_not_bilingual() -> None:
    assert split_bilingual(track([line["text"] for _, _, line in script("fr")]), "fr") is None
    dialogue = track(["- Salut Margaux !\n- Ça va ?", "- Tu viens ?\n- J'arrive."])
    assert split_bilingual(dialogue, "fr") is None
    # A Chinese track with Latin names is still one language.
    assert split_bilingual(track(["我叫Margaux。", "Yanis在哪里？"]), "zh") is None
    # Neither language is the wanted one.
    assert split_bilingual(zh_fr_track(), "en") is None
    assert split_bilingual(track(["...", "♪"]), "fr") is None


def test_single_line_cues_split_by_script_runs() -> None:
    cues = track(["你好 Bonjour, ça va ?", "谢谢 Merci beaucoup !", "再见 Salut, à demain."])
    french = split_bilingual(cues, "fr")
    assert french is not None
    assert [c.text for c in french] == ["Bonjour, ça va ?", "Merci beaucoup !", "Salut, à demain."]


def test_latin_bilingual_track_split_by_stopwords() -> None:
    cues = track(
        [
            "Where is my bike?\nOù est mon vélo ?",
            "I don't know.\nJe ne sais pas.",
            "Margaux!\nMargaux !",
            "It's raining again.\nIl pleut encore.",
        ]
    )
    english = split_bilingual(cues, "en")
    assert english is not None
    assert [c.text for c in english] == [
        "Where is my bike?",
        "I don't know.",
        "Margaux!\nMargaux !",
        "It's raining again.",
    ]


def test_few_mixed_cues_leave_the_track_alone() -> None:
    texts = [line["text"] for _, _, line in script("fr")]
    texts[3] = "出口\nSortie"  # one translated sign
    assert split_bilingual(track(texts), "fr") is None


def test_monolingual_swedish_and_italian_tracks_are_not_split() -> None:
    """Distinctive letters (ä, ö) and words other profiles share (lui, qui) are no evidence of a
    second language; these invented two-line cues used to lose lines or whole cues."""
    swedish = track(
        [
            "Det är min bil.\nHan är här.",
            "Vad gör ni?\nJag vet inte.",
            "Hon är borta.\nVi letar.",
            "Kom hit nu.\nVänta på mig!",
            "Tack så mycket.\nHej då!",
        ]
    )
    assert split_bilingual(swedish, "sv") is None
    italian = track(
        [
            "Andiamo via.\nLui è qui.",
            "Vieni qui!\nSubito.",
            "Dov'è lui?\nNon lo vedo.",
            "Aspetta qui.\nTorno presto.",
            "Va bene.\nA domani.",
        ]
    )
    assert split_bilingual(italian, "it") is None


def test_unprofiled_language_is_split_across_scripts() -> None:
    cues = track(["Det är min bil.\n这是我的车。", "Han är här.\n他在这里。", "Hej då!\n再见！"])
    swedish = split_bilingual(cues, "sv")
    assert swedish is not None
    assert [c.text for c in swedish] == ["Det är min bil.", "Han är här.", "Hej då!"]
