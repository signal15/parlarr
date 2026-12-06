"""Lao, Khmer and Burmese (PR-23 acceptance 1): the national schemes on everyday words and
place names, with the LLM as the authority."""

import random
from collections.abc import Callable

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.sea import (
    BurmeseTransliterator,
    KhmerTransliterator,
    LaoTransliterator,
    romanize_burmese,
    romanize_khmer,
    romanize_lao,
)

LAO, KHMER, BURMESE = LaoTransliterator(), KhmerTransliterator(), BurmeseTransliterator()


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("ວຽງຈັນ", "viangchan"),  # ວ v, -ຽ- ia
        ("ຫຼວງພະບາງ", "louangphabang"),  # silent ຫ before ຼ, ວ as oua
        ("ສະຫວັນນະເຂດ", "savannakhét"),  # ເ é
        ("ຂອບໃຈ", "khopchai"),
        ("ເມືອງ", "muang"),
        ("ແກ້ວ", "kèo"),  # final ວ o, no cluster
        ("ບໍ່", "bo"),
        ("ຊ້າງ", "xang"),  # ຊ x
        ("ຍາວ", "gnao"),  # ຍ gn
        ("ໂຮງຮຽນ", "hônghian"),  # ໂ ô
        ("ຜົ້ງສາລີ", "phôngsali"),  # mai kon ô
        ("ຂວາງ", "khouang"),  # medial ວ ou
        ("ຫົວພັນ", "houaphan"),
        ("ໝາ", "ma"),  # ligature ໝ
        ("ສະບາຍດີ", "sabaydi"),  # final ຍ y
        ("ຫຼາຍໆ", "lay lay"),  # repetition mark
        ("ຂອບໃຈຫຼາຍໆ", "khopchailay lay"),  # the mark repeats only the syllable before it
        ("ໄຫ", "hai"),  # ຫ at the end of the word is a plain h, not silent
        ("ໂຫ", "hô"),
        ("ຈ\u0ecd\u0eb2ປາສັກ", "champasak"),  # sara am typed as niggahita + sara aa
        ("ຈຳປາສັກ", "champasak"),
        ("໒໐", "20"),
    ],
)
def test_lao_bgn_pcgn(word: str, expected: str) -> None:
    assert romanize_lao(word) == expected


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("ភ្នំពេញ", "phnumpénh"),  # cluster, o-series nikahit um, េ é
        ("សៀមរាប", "siĕmréab"),  # ៀ iĕ, o-series ា éa
        ("កណ្ដាល", "kândal"),  # the consonant before a coeng closes the syllable
        ("កំពត", "kâmpôt"),  # a-series âm, o-series ô
        ("ព្រះ", "preăh"),  # o-series reahmuk
        ("ក្រចេះ", "krâchéh"),
        ("កោះ", "kaôh"),
        ("តាកែវ", "takêv"),
        ("ព្រៃ", "prey"),  # o-series ៃ ey
        ("បាត់ដំបង", "bătdâmbâng"),  # bantoc shortens a
        ("ជ័យ", "choăy"),  # samyok sannya
        ("ប៉ៃលិន", "pailĭn"),  # muusikatoan: ប៉ is p
        ("ខ្មែរ", "khmêr"),
        ("កម្ពុជា", "kâmpŭchéa"),
        ("សួស្ដី", "suŏsdei"),
        ("ឧត្ដរ", "ŏtdâr"),  # independent vowel
        ("ពោធិ៍", "pou"),  # toandakhiat silences ធិ
        ("ថ្ងៃ។", "thngai."),  # a-series head keeps the cluster in the a-series
    ],
)
def test_khmer_ungegn(word: str, expected: str) -> None:
    assert romanize_khmer(word) == expected


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("မြန်မာ", "mranma"),  # medial r, asat final
        ("မင်္ဂလာပါ", "mangga.lapa"),  # kinzi
        ("ကျေးဇူးတင်ပါတယ်", "kye:ju:tangpatai"),  # high tone, ယ် ai
        ("နေကောင်းလား", "nekaung:la:"),
        ("ဘာလဲ", "bhalai:"),  # ဲ high tone
        ("ပြော", "prau:"),  # ော high tone
        ("ကျွန်တော်", "kywantau"),  # ော် low tone
        ("ထမင်း", "hta.mang:"),  # the bare consonant is creaky
        ("မှာ", "hma"),  # leading h
        ("ကို့", "kui."),  # creaky dot
        ("ကြိုက်", "kruik"),  # checked syllable: no tone
        ("ရှိ", "hri."),
        ("ပစ္စည်း", "paccany:"),  # stacked consonant
        ("ဆံ", "hcam"),  # anusvara
        ("ဥ", "u."),  # independent vowel
        ("၁၀။", "10."),
    ],
)
def test_burmese_mlcts(word: str, expected: str) -> None:
    assert romanize_burmese(word) == expected


@pytest.mark.parametrize(
    ("adapter", "language", "scheme", "tokens", "expected"),
    [
        (LAO, "lo", "lo.bgn_pcgn", ["ສະບາຍດີ", "ລາວ"], ["sabaydi", "lao"]),
        (KHMER, "km", "km.ungegn", ["ភ្នំពេញ", "!"], ["phnumpénh", "!"]),
        (BURMESE, "my", "my.mlcts", ["မြန်မာ", "OK"], ["mranma", "OK"]),
    ],
)
def test_adapters(
    adapter: LaoTransliterator, language: str, scheme: str, tokens: list[str], expected: list[str]
) -> None:
    assert adapter.transliterate(tokens, language=language, scheme=scheme) == expected
    assert adapter.tokenize(" ".join(tokens)) == tokens
    assert not adapter.wants_vocalized(scheme, TransliterationSettings())
    assert "`translit`" in adapter.prompt_hint(scheme)
    assert adapter.agrees(expected[0].upper(), expected[0], scheme=scheme)


def test_lao_sentences_and_a_lone_repetition_mark() -> None:
    sample = LAO.tokenize("ສະບາຍດີ ຂອບໃຈ ຫຼາຍໆ")  # the settings preview's sample sentence
    assert LAO.transliterate(sample, language="lo", scheme="lo.bgn_pcgn") == [
        "sabaydi",
        "khopchai",
        "lay lay",
    ]
    assert LAO.transliterate(["ຂອບໃຈຫຼາຍ", "ໆ"], language="lo", scheme="lo.bgn_pcgn") == [
        "khopchailay",
        "lay",
    ]


@pytest.mark.parametrize(
    ("write", "first", "last"),
    [
        (romanize_lao, 0x0E81, 0x0EDF),
        (romanize_khmer, 0x1780, 0x17F9),
        (romanize_burmese, 0x1000, 0x109F),
    ],
)
def test_any_text_of_the_script_romanizes_without_raising(
    write: Callable[[str], str], first: int, last: int
) -> None:
    """One bad cue must not fail a job: seeded random strings from the script's block."""
    rng = random.Random(23)  # noqa: S311 - a reproducible test input, not a secret
    for _ in range(5000):
        text = "".join(chr(rng.randint(first, last)) for _ in range(rng.randint(1, 6)))
        assert isinstance(write(text), str), text


def test_llm_authority_and_agreement() -> None:
    tokens = ["ភ្នំពេញ"]
    library = KHMER.transliterate(tokens, language="km", scheme="km.ungegn")
    # Khmer compares consonants: the LLM's "Phnom Penh" agrees with "phnumpénh".
    assert registry.choose_line_b(tokens, ["Phnom Penh"], library, KHMER, "km.ungegn") == (
        ["Phnom Penh"],
        False,
    )
    assert registry.choose_line_b(tokens, ["Siem Reap"], library, KHMER, "km.ungegn")[1]
    assert BURMESE.agrees("mran-ma", "mranma", scheme="my.mlcts")
    assert not LAO.agrees("viangchan", "luang", scheme="lo.bgn_pcgn")
