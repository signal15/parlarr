"""Indic scripts (PR-23 acceptance 1 and 2): IAST, ISO 15919, Harvard-Kyoto and ITRANS per
script, Hindi-type schwa deletion on fixed examples, and the corpus golden. Issue #119: Bengali
through Devanagari (nukta letters, ba, schwa deletion), ISO 15919 values for the Dravidian scripts
and Sinhala, Malayalam chillus, Sinhala letters the library lacks, and no dotted circle in line
B. Issue #173: Oriya wa (ୱ) and IAST y for ୟ, Gujarati schwa deletion, and a leftover letter kept
and logged instead of dropped. Every sentence is invented."""

import logging
import unicodedata

import pytest
from fastapi import FastAPI

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import indic, registry
from parlarr.transliterate.indic import IndicTransliterator, delete_schwa, romanize
from tests.helpers import Golden
from tests.plugins.app import SetupDone, make_client
from tests.transliterate.test_registry import corpus_golden, needs_extra

INDIC = IndicTransliterator()
VIRAMA = "्"


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("कल", "kal"),  # final schwa
        ("बहुत", "bahut"),
        ("समझना", "samajhnā"),  # V C_a C V
        ("लड़का", "laṛkā"),  # nukta consonant
        ("कमरा", "kamrā"),
        ("बचपन", "bacpan"),  # never two neighbouring schwas
        ("अपना", "apnā"),  # after an independent vowel
        ("सरकार", "sarkār"),
        ("जनता", "jantā"),
        ("इमारत", "imārat"),  # the next consonant has lost its vowel: keep
        ("नमस्ते", "namaste"),  # before a conjunct: keep
        ("पुस्तक", "pustak"),  # second part of a conjunct: keep
        ("मित्र", "mitra"),  # final conjunct ending in r keeps its a
        ("समुद्र", "samudra"),
        ("वाक्य", "vākya"),
        ("शब्द", "śabd"),  # other final conjuncts drop it
        ("न", "na"),  # one syllable
        ("संभव", "saṃbhav"),  # anusvara counts as a vowel on the left
    ],
)
def test_hindi_schwa_deletion(word: str, expected: str) -> None:
    assert INDIC.transliterate([word], language="hi", scheme="indic.iast") == [
        expected.replace("ṛ", "r̤")  # the library writes ड़ as r̤ in IAST
    ]


def test_schwa_deletion_adds_viramas() -> None:
    assert delete_schwa("कमरा") == "कम" + VIRAMA + "रा"
    assert delete_schwa("कल।") == "कल" + VIRAMA + "।"  # punctuation after the word
    assert delete_schwa("") == ""


def test_schwa_deletion_only_for_hindi_type_languages() -> None:
    assert romanize("कल", language="sa", scheme="indic.iast") == "kala"  # Sanskrit keeps it
    assert romanize("कल", language="ne", scheme="indic.iast") == "kal"
    assert romanize("करतो", language="mr", scheme="indic.iast") == "karto"
    assert romanize("ਸਤ ਸ੍ਰੀ ਅਕਾਲ", language="pa", scheme="indic.iast") == "sat srī akāl"
    assert romanize("ਪੱਕਾ", language="pa", scheme="indic.iast") == "pakkā"  # addak
    assert romanize("আমি ভাত খাই", language="bn", scheme="indic.iast") == "āmi bhāt khāi"
    assert romanize("ଘର", language="or", scheme="indic.iast") == "ghara"  # Oriya keeps it
    assert romanize("કેમ", language="gu", scheme="indic.iast") == "kem"


@pytest.mark.parametrize(
    ("text", "iast", "iso"),
    [
        ("કેમ", "kem", "kēm"),  # final schwa
        ("આભાર", "ābhār", "ābhār"),
        ("કરજો", "karjo", "karjō"),  # V C_a C V
        ("તમે કેમ છો", "tame kem cho", "tamē kēm chō"),
        ("મિત્ર", "mitra", "mitra"),  # final conjunct ending in r keeps its a
        ("શબ્દ", "śabd", "śabd"),  # other final conjuncts drop it, as in Hindi
        ("નમસ્તે", "namaste", "namastē"),  # before a conjunct: keep
        ("ન", "na", "na"),  # one syllable
    ],
)
def test_gujarati_schwa_deletion(text: str, iast: str, iso: str) -> None:
    """Issue #173: Gujarati drops the inherent a like Hindi (kem, not kema)."""
    assert "gu" in indic.SCHWA_DELETION
    assert romanize(text, language="gu", scheme="indic.iast") == iast
    assert romanize(text, language="gu", scheme="indic.iso15919") == iso


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        ("indic.iast", ["bhubaneśvara", "svāgata", "biśva", "vā"]),
        ("indic.iso15919", ["bhubanēśvara", "svāgata", "biśva", "vā"]),
        ("indic.hk", ["bhubanezvara", "svAgata", "bizva", "vA"]),
        ("indic.itrans", ["bhubaneshvara", "svAgata", "bishva", "vA"]),
    ],
)
def test_oriya_wa_reads_as_v(scheme: str, expected: list[str]) -> None:
    """Issue #173: the library has no ୱ (U+0B71), the letter Oriya writes for wa, and line B
    lost it (bhubaneśra, sāgata, biś)."""
    tokens = ["ଭୁବନେଶ୍ୱର", "ସ୍ୱାଗତ", "ବିଶ୍ୱ", "ୱା"]
    assert INDIC.transliterate(tokens, language="or", scheme=scheme) == expected


def test_oriya_ya_is_y_in_iast() -> None:
    """Issue #173: ୟ is y in IAST (the library writes ISO 15919's ẏ); ISO 15919 keeps ẏ."""
    assert romanize("ପ୍ରିୟ ୟା", language="or", scheme="indic.iast") == "priya yā"
    assert romanize("ପ୍ରିୟ", language="or", scheme="indic.iso15919") == "priẏa"


def test_hindi_nukta_r_matches_the_docstring() -> None:
    """Issue #119: IAST has ṛ for the vowel ऋ, so ड़ is r̤ there and ṛ in ISO 15919."""
    assert romanize("लड़का", language="hi", scheme="indic.iast") == "lar̤kā"
    assert romanize("लड़का", language="hi", scheme="indic.iso15919") == "laṛkā"
    assert "lar̤kā" in (indic.__doc__ or "")
    assert "laṛkā" not in (indic.__doc__ or "")


DECOMPOSED_YA = "য়"  # য + nukta, how most keyboards type য়
DECOMPOSED_RA = "ড়"  # ড + nukta: ড়


@pytest.mark.parametrize(
    ("text", "iast", "iso"),
    [
        ("আমার বাড়ি নদীর পাশে।", "āmār bār̤i nadīr pāśe.", "āmār bāṛi nadīr pāśē."),
        (f"বা{DECOMPOSED_RA}ি", "bār̤i", "bāṛi"),  # decomposed nukta
        ("বাংলায়", "bāṃlāẏ", "bāṁlāẏ"),  # precomposed য়
        (f"বাংলা{DECOMPOSED_YA}", "bāṃlāẏ", "bāṁlāẏ"),
        ("আষাঢ়", "āṣār̤h", "āṣāṛh"),  # ঢ়
        ("বলি", "bali", "bali"),  # ব is ba: Bengali has no va
        ("জল কলম সব", "jal kalam sab", "jal kalam sab"),  # final schwa
        ("কলকাতা দেখছি", "kalkātā dekhchi", "kalkātā dēkhchi"),  # V C_a C V
        ("সত্য শব্দ বন্ধ", "satya śabda bandha", "satya śabda bandha"),  # after a conjunct
        ("উৎসব", "utsab", "utsab"),  # khanda ta
        ("না", "nā", "nā"),  # one syllable
    ],
)
def test_bengali(text: str, iast: str, iso: str) -> None:
    assert romanize(text, language="bn", scheme="indic.iast") == iast
    assert romanize(text, language="bn", scheme="indic.iso15919") == iso


@pytest.mark.parametrize(
    ("word", "library", "llm"),
    [
        ("ছিল", "chil", "chila"),  # said chhilo: the spelling does not show the final o
        ("করল", "karal", "karla"),
        ("বলত", "balat", "balta"),
        ("হল", "hal", "hala"),
        ("ভাল", "bhāl", "bhāla"),
        ("বড়", "bar̤", "bar̤a"),
        ("ছোট", "choṭ", "choṭa"),
    ],
)
def test_bengali_spoken_final_vowel_keeps_the_llm_reading(
    word: str, library: str, llm: str
) -> None:
    """The library drops every final inherent vowel; Bengali has LLM authority, so line B keeps
    the LLM's reading and the cue is flagged."""
    assert INDIC.transliterate([word], language="bn", scheme="indic.iast") == [library]
    assert registry.choose_line_b([word], [llm], [library], INDIC, "indic.iast", language="bn") == (
        [llm],
        True,
    )


def test_bengali_ascii_schemes() -> None:
    assert INDIC.transliterate(["বাড়ি", "শব্দ"], language="bn", scheme="indic.hk") == [
        "bAr3i",
        "zabda",
    ]
    assert INDIC.transliterate(["বাড়ি", "শব্দ"], language="bn", scheme="indic.itrans") == [
        "bA.Di",
        "shabda",
    ]


@pytest.mark.parametrize(
    ("language", "text", "iso", "iast"),
    [
        # ISO 15919 tells short e and o from long ē and ō; IAST cannot.
        ("ta", "நான் தமிழ் பேசுகிறேன்", "nāṉ tamiḻ pēcukiṟēṉ", "nāṉ tamiḻ pecukiṟeṉ"),
        ("ta", "கொடு கோடு", "koṭu kōṭu", "kòṭu koṭu"),
        ("te", "నేను తెలుగు మాట్లాడతాను", "nēnu telugu māṭlāḍatānu", "nenu tèlugu māṭlāḍatānu"),
        ("kn", "ನನಗೆ ಕನ್ನಡ ಬೇಕು", "nanage kannaḍa bēku", "nanagè kannaḍa beku"),
        # ള is ḷ and ഴ is ḻ in both schemes
        ("ml", "കേരളം മഴ", "kēraḷaṁ maḻa", "keraḷaṃ maḻa"),
        ("si", "ගෙදර ගේ ළමයා", "gedara gē ḷamayā", "gèdara ge ḷamayā"),
    ],
)
def test_dravidian_and_sinhala(language: str, text: str, iso: str, iast: str) -> None:
    assert romanize(text, language=language, scheme="indic.iso15919") == iso
    assert romanize(text, language=language, scheme="indic.iast") == iast


@pytest.mark.parametrize(
    ("text", "iso"),
    [
        ("ഞാൻ അവൾ അവർ കാൽ", "ñān avaḷ avar kāl"),  # chillus
        ("പൂർണ്ണം", "pūrṇṇaṁ"),
        ("മൗനം", "maunaṁ"),  # the au sign of the reformed spelling
    ],
)
def test_malayalam_chillus(text: str, iso: str) -> None:
    assert romanize(text, language="ml", scheme="indic.iso15919") == iso


@pytest.mark.parametrize(
    ("text", "iso", "hk"),
    [
        ("කැමති", "kæmati", "kaemati"),  # æ
        ("ඇයි", "æyi", "aeyi"),
        ("කෑම", "kǣma", "kaema"),  # ǣ
        ("හඳ අඹ", "han̆da am̆ba", "handa amba"),  # prenasalised letters
        ("ෆෝන්", "fōn", "fon"),
    ],
)
def test_sinhala_letters_the_library_lacks(text: str, iso: str, hk: str) -> None:
    assert romanize(text, language="si", scheme="indic.iso15919") == iso
    assert romanize(text, language="si", scheme="indic.hk") == hk


@pytest.mark.parametrize(
    ("language", "text", "iast"),
    [
        ("pa", "ਸ਼ੇਰ ਖ਼ਬਰ ਫ਼ਲ", "śer k͟habar fal"),  # precomposed
        ("pa", "ਸ਼ੇਰ ਖ਼ਬਰ ਫ਼ਲ", "śer k͟habar fal"),
        ("or", "ବଡ଼ ପଢ଼", "bar̤a par̤ha"),
        ("or", "ବଡ଼ ପଢ଼", "bar̤a par̤ha"),  # decomposed
        ("hi", "पढ़ना", "par̤hnā"),  # precomposed ढ़, which the library drops
    ],
)
def test_nukta_letters_in_either_form(language: str, text: str, iast: str) -> None:
    assert romanize(text, language=language, scheme="indic.iast") == iast


_BLOCKS = {
    "hi": 0x0900, "mr": 0x0900, "ne": 0x0900, "sa": 0x0900, "bn": 0x0980, "pa": 0x0A00,
    "gu": 0x0A80, "or": 0x0B00, "ta": 0x0B80, "te": 0x0C00, "kn": 0x0C80, "ml": 0x0D00,
    "si": 0x0D80,
}  # fmt: skip


@pytest.mark.parametrize("language", sorted(_BLOCKS))
@pytest.mark.parametrize("scheme", ["indic.iast", "indic.iso15919", "indic.hk", "indic.itrans"])
def test_no_lone_mark_and_no_lost_letter_in_line_b(language: str, scheme: str) -> None:
    """Every assigned character of the language's block, a sign after a consonant, decomposed
    and composed: line B is never left with an Indic combining mark (a dotted circle on screen),
    and an Indic character it keeps is one the input had (issue #173: a letter the library
    cannot map is kept, not dropped). A letter alone never vanishes."""
    base = _BLOCKS[language]
    consonant = "ක" if language == "si" else chr(base + 0x15)
    words, letters = [], []
    for code in range(base, base + 0x80):
        char = chr(code)
        category = unicodedata.category(char)
        if category != "Cn":
            word = consonant + char if category.startswith("M") else char + consonant
            words += [word, unicodedata.normalize("NFD", word)]
        if category.startswith("L"):
            letters.append(char)
    text = " ".join(words)
    out = romanize(text, language=language, scheme=scheme)
    kept = {c for c in out if 0x0900 <= ord(c) <= 0x0DFF}
    assert not {c for c in kept if unicodedata.category(c).startswith("M")}
    assert kept <= set(text)
    assert all(romanize(letter, language=language, scheme=scheme) for letter in letters)


def test_leftover_letter_is_kept_and_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    """Issue #173: the library has no Gujarati candra o (ઑ); line B keeps it instead of silently
    dropping it, and the gap is logged once. A mark it cannot read is dropped, also logged."""
    indic._log_unmapped.cache_clear()
    with caplog.at_level(logging.WARNING, logger=indic.__name__):
        assert romanize("ઑફિસ", language="gu", scheme="indic.iast") == "ઑphis"
        assert romanize("ઑફિસ ઑ", language="gu", scheme="indic.iast") == "ઑphis ઑ"
        assert romanize("कॉल", language="hi", scheme="indic.iast") == "kal"  # candra o sign
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "indic-transliteration has no indic.iast form for U+0A91 GUJARATI VOWEL CANDRA O; "
        "line B keeps the character",
        "indic-transliteration has no indic.iast form for U+0949 DEVANAGARI VOWEL SIGN CANDRA O; "
        "line B drops the mark",
    ]


ZWJ, ZWNJ = "\u200d", "\u200c"


@pytest.mark.parametrize(
    ("language", "word"),
    [
        ("si", f"ශ්{ZWJ}රී"),  # yansaya/rakaransaya form
        ("bn", f"র{ZWJ}্যাব"),  # ra-phala, not reph
        ("hi", f"क्{ZWJ}ष"),  # half form instead of the conjunct
        ("ml", f"ന്{ZWJ}"),  # old chillu spelling
        ("hi", f"क्{ZWNJ}ष"),  # explicit virama
    ],
)
@pytest.mark.parametrize("scheme", ["indic.iast", "indic.iso15919", "indic.hk", "indic.itrans"])
def test_joiners_never_reach_line_b(language: str, word: str, scheme: str) -> None:
    out = romanize(word, language=language, scheme=scheme)
    assert out
    assert not set(out) & {"{", "}", ZWJ, ZWNJ}


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        ("indic.iast", ["namaste,", "āp", "kahām̐", "haiṃ."]),
        ("indic.iso15919", ["namastē,", "āp", "kahām̐", "haiṁ."]),
        ("indic.hk", ["namaste,", "Ap", "kahA~", "haiM."]),
        ("indic.itrans", ["namaste,", "Ap", "kahA.N", "haiM."]),
    ],
)
def test_hindi_per_scheme(scheme: str, expected: list[str]) -> None:
    """Invented line "नमस्ते, आप कहाँ हैं।" in every scheme; danda becomes a full stop."""
    tokens = ["नमस्ते,", "आप", "कहाँ", "हैं।"]
    assert INDIC.transliterate(tokens, language="hi", scheme=scheme) == expected


@pytest.mark.parametrize(
    ("language", "word", "iast"),
    [
        ("ta", "வணக்கம்", "vaṇakkam"),  # through Devanagari: unvoiced stops stay unvoiced
        ("ta", "நன்றி", "naṉṟi"),
        ("te", "నమస్కారం", "namaskāraṃ"),
        ("kn", "ನಮಸ್ಕಾರ", "namaskāra"),
        ("ml", "നമസ്കാരം", "namaskāraṃ"),
        ("gu", "નમસ્તે", "namaste"),
        ("or", "ନମସ୍କାର", "namaskāra"),
        ("si", "ආයුබෝවන්", "āyubovan"),
    ],
)
def test_other_scripts(language: str, word: str, iast: str) -> None:
    assert romanize(word, language=language, scheme="indic.iast") == iast


def test_tamil_letters_in_ascii_schemes() -> None:
    assert romanize("நன்றி", language="ta", scheme="indic.hk") == "nanri"
    assert romanize("நன்றி", language="ta", scheme="indic.itrans") == "nanri"


def test_metadata_and_agreement() -> None:
    assert not INDIC.wants_vocalized("indic.iast", TransliterationSettings())
    assert "inherent a" in INDIC.prompt_hint("indic.iso15919")
    assert "Gujarati kem" in INDIC.prompt_hint("indic.iast")
    assert INDIC.tokenize("कल हम") == ["कल", "हम"]
    assert INDIC.agrees("kahāṃ", "kahām̐", scheme="indic.iast")  # nasal marks fold alike
    assert not INDIC.agrees("kala", "kal", scheme="indic.iast")


@needs_extra
def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("hi"), "transliterate/hi.json")


@needs_extra
@pytest.mark.anyio
async def test_preview_endpoint_reads_oriya_wa_and_gujarati_schwa(
    app: FastAPI, setup_done: SetupDone
) -> None:
    """Issue #173 at the layer users reach: the transliteration preview of the settings page."""
    async with make_client(app, api_key=setup_done.api_key) as client:
        cases = [
            ("or", "ଭୁବନେଶ୍ୱର ସ୍ୱାଗତ ପ୍ରିୟ", ["bhubaneśvara", "svāgata", "priya"]),
            ("gu", "તમે કેમ છો? આભાર, કરજો.", ["tame", "kem", "cho?", "ābhār,", "karjo."]),
        ]
        for language, text, expected in cases:
            response = await client.post(
                "/api/v1/transliteration/preview",
                json={"language": language, "scheme": "indic.iast", "text": text},
            )
            assert response.status_code == 200, response.text
            assert response.json()["translit"] == expected
