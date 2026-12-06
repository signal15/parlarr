"""Cyrillic schemes (PR-22 acceptance 1): fixed expectations per scheme and language, stress
marks only from the LLM's stressed forms, and the corpus golden."""

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.cyrillic import CyrillicTransliterator
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden

ADAPTER = CyrillicTransliterator()
# An invented Russian sentence.
SENTENCE = ["Объявление:", "Юля", "и", "Эдуард", "съели", "щи", "у", "подъезда."]


def run(tokens: list[str], scheme: str, language: str = "ru", **kwargs: object) -> list[str]:
    return ADAPTER.transliterate(tokens, language=language, scheme=scheme, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        (
            "cyrillic.bgn_pcgn",
            ["Obʺyavleniye:", "Yulya", "i", "Eduard", "sʺyeli", "shchi", "u", "podʺyezda."],
        ),
        (
            "cyrillic.scientific",
            ["Obʺjavlenie:", "Julja", "i", "Èduard", "sʺeli", "šči", "u", "podʺezda."],
        ),
        ("cyrillic.iso9", ["Obʺâvlenie:", "Ûlâ", "i", "Èduard", "sʺeli", "ŝi", "u", "podʺezda."]),
    ],
)
def test_russian_sentence_per_scheme(scheme: str, expected: list[str]) -> None:
    assert run(SENTENCE, scheme) == expected


def test_bgn_pcgn_ye_and_capitals() -> None:
    # ye/yë at the start of a word and after vowels, й, ъ, ь; e/ë after consonants.
    assert run(["Ёлка", "моё", "Пойдём", "ЩИ", "Щи", "Я"], "cyrillic.bgn_pcgn") == [
        "Yëlka",
        "moyë",
        "Poydëm",
        "SHCHI",
        "Shchi",
        "Ya",
    ]


def test_stress_marks_appear_only_with_stressed_forms() -> None:
    tokens = ["Привет,", "все", "хорошо."]
    stressed = ["Приве\u0301т,", "всё", "хорошо\u0301."]
    assert run(tokens, "cyrillic.bgn_pcgn") == ["Privet,", "vse", "khorosho."]
    assert run(tokens, "cyrillic.bgn_pcgn", vocalized=stressed) == ["Privét,", "vsë", "khoroshó."]
    assert run(tokens, "cyrillic.iso9", vocalized=stressed) == ["Privét,", "vsë", "horošó."]
    # A stressed form of a different word is ignored.
    assert run(["Привет"], "cyrillic.bgn_pcgn", vocalized=["Здра\u0301вствуй"]) == ["Privet"]
    assert run(["Привет", "мир"], "cyrillic.bgn_pcgn", vocalized=["Приве\u0301т"]) == [
        "Privét",
        "mir",
    ]


def test_stressed_forms_are_requested_only_when_enabled() -> None:
    assert ADAPTER.wants_vocalized("cyrillic.bgn_pcgn", TransliterationSettings(stress_marks=True))
    assert not ADAPTER.wants_vocalized("cyrillic.bgn_pcgn", TransliterationSettings())


@pytest.mark.parametrize(
    ("language", "scheme", "tokens", "expected"),
    [
        ("uk", "bgn_pcgn", "Згорани Їжак Київ м’ясо Юрій", "Zghorany Yizhak Kyiv miaso Yurii"),
        ("uk", "scientific", "Київ м’ясо гора", "Kyjiv mʺjaso hora"),
        ("be", "bgn_pcgn", "Ўзбек пад’езд Беларусь", "Wzbek padʺyezd Belarusʹ"),
        ("be", "scientific", "Ўзбек горад", "Ŭzbek horad"),
        ("bg", "bgn_pcgn", "България щастие ъгъл", "Balgaria shtastie agal"),
        ("bg", "scientific", "щастие ъгъл", "štastie ăgăl"),
        ("sr", "bgn_pcgn", "Београд Ђорђе Љубљана", "Beograd Đorđe Ljubljana"),
        ("sr", "scientific", "Џеп ћерка", "Džep ćerka"),
        ("mk", "bgn_pcgn", "Ѓорѓи Ќе Џеб ѕвезда", "Gjorgji Kje Dzheb dzvezda"),
        ("mk", "scientific", "Ѓорѓи Ќе", "Ǵorǵi Ḱe"),
        ("mk", "iso9", "Ѓорѓи Џеб", "Ǵorǵi D\u0302eb"),
        ("kk", "bgn_pcgn", "Қазақстан әке Өмір", "Qazaqstan äke Ömīr"),
        ("kk", "iso9", "Қазақстан әке Ұлы", "Ķazaķstan a\u030bke U\u0307ly"),
        ("kk", "scientific", "Қазақ", "Ķazaķ"),
        ("ky", "bgn_pcgn", "Бишкек үй көл миң", "Bishkek üy köl ming"),
        ("tg", "bgn_pcgn", "Ҷумъа ҳафта ёр ғӯрӣ", "Jumʺa hafta yor ghūrī"),
        ("mn", "bgn_pcgn", "Монгол ёс өдөр үүр", "Mongol yos ödör üür"),
    ],
)
def test_language_tables(language: str, scheme: str, tokens: str, expected: str) -> None:
    assert run(tokens.split(), f"cyrillic.{scheme}", language) == expected.split()


def test_unknown_language_uses_the_russian_table_and_keeps_other_text() -> None:
    assert run(["Да!", "OK", "2024"], "cyrillic.bgn_pcgn", language="xx") == ["Da!", "OK", "2024"]


def test_agrees_ignores_case_marks_and_punctuation() -> None:
    assert ADAPTER.agrees("ochen’", "ochenʹ", scheme="cyrillic.bgn_pcgn")
    assert ADAPTER.agrees("Privét,", "privet", scheme="cyrillic.bgn_pcgn")
    assert not ADAPTER.agrees("Poydyom", "Poydëm", scheme="cyrillic.bgn_pcgn")


def test_prompt_hint_and_tokenize() -> None:
    for scheme in ADAPTER.schemes:
        assert "`translit`" in ADAPTER.prompt_hint(scheme.id)
    assert ADAPTER.tokenize("Привет, как дела?") == ["Привет,", "как", "дела?"]


def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("ru"), "transliterate/ru.json")
