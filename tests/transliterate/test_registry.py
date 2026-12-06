"""Registry, scheme catalogue and the line B choice (02-contracts.md section 5)."""

import importlib.util
import json
import sys
from collections.abc import Sequence

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.base import LLM_SCHEME, SchemeInfo, TranslitAuthority, fold
from tests.corpus import lines
from tests.helpers import GOLDEN_DIR

EXTRA_MODULES = (
    "pycantonese",
    "sudachipy",
    "sudachidict_core",
    "pythainlp",
    "indic_transliteration",
)
EXTRA_INSTALLED = all(importlib.util.find_spec(m) is not None for m in EXTRA_MODULES)
needs_extra = pytest.mark.skipif(not EXTRA_INSTALLED, reason="the translit extra is not installed")

# 02-contracts.md section 5, rows of PR-22 (default first).
CONTRACT = {
    **dict.fromkeys(
        ("ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn"),
        (("cyrillic.bgn_pcgn", "cyrillic.scientific", "cyrillic.iso9"), "library"),
    ),
    "ko": (("ko.rr",), "library"),
    "zh": (("zh.pinyin",), "llm"),  # FIX-TRANSLIT (#119): Unihan readings cross-check
    "yue": (("yue.jyutping",), "llm"),
    "ja": (("ja.hepburn", "ja.kunrei", "ja.hiragana", "ja.katakana"), "llm"),
    # PR-23
    "ar": (("ar.ala_lc", "ar.practical"), "llm"),
    "he": (("he.sbl", "he.practical"), "llm"),
    "th": (("th.rtgs",), "library"),
    "lo": (("lo.bgn_pcgn",), "llm"),
    "km": (("km.ungegn",), "llm"),
    "my": (("my.mlcts",), "llm"),
    **dict.fromkeys(
        ("hi", "mr", "ne", "sa", "bn", "pa", "gu", "or"),
        (("indic.iast", "indic.iso15919", "indic.hk", "indic.itrans"), "library"),
    ),
    # FIX-TRANSLIT (#119): ISO 15919 first, it tells short e and o from long ē and ō
    **dict.fromkeys(
        ("ta", "te", "kn", "ml", "si"),
        (("indic.iso15919", "indic.iast", "indic.hk", "indic.itrans"), "library"),
    ),
}


def corpus_golden(language: str) -> str:
    """The library output of every scheme for every corpus line of ``language`` (JSON)."""
    adapter = registry.get(language)
    assert adapter is not None
    schemes = []
    for scheme in adapter.schemes:
        rows = [
            f'  "{line["id"]}": '
            + json.dumps(
                adapter.transliterate(
                    line["tokens"],
                    language=language,
                    scheme=scheme.id,
                    vocalized=line["vocalized"],  # the LLM's vowel marks (ar, he)
                ),
                ensure_ascii=False,
            )
            for line in lines(language)
        ]
        schemes.append(f' "{scheme.id}": {{\n' + ",\n".join(rows) + "\n }")
    return "{\n" + ",\n".join(schemes) + "\n}\n"  # one line per corpus line


def hide_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Act as if the translit extra were not installed (a None entry in sys.modules hides a
    module from find_spec and import)."""
    for module in EXTRA_MODULES:
        monkeypatch.setitem(sys.modules, module, None)


@pytest.fixture
def without_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_extra(monkeypatch)


class Adapter:
    """A stand-in adapter: agrees when the folded strings are equal."""

    languages = frozenset({"xx"})
    schemes = (SchemeInfo("xx.test", "Test", "", ("xx",)),)
    default_scheme = "xx.test"

    def __init__(self, authority: TranslitAuthority) -> None:
        self.authority = authority

    def prompt_hint(self, scheme: str) -> str:
        return ""

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return False

    def tokenize(self, text: str) -> list[str]:
        return text.split()

    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]:
        return list(tokens)

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)


def test_adapters_follow_the_contract_table() -> None:
    assert set(registry.ADAPTERS) == set(CONTRACT)
    for language, (ids, authority) in CONTRACT.items():
        cls = registry._adapter_class(registry.ADAPTERS[language])
        assert {s.id for s in cls.schemes} == set(ids), language
        assert registry.DEFAULT_SCHEMES.get(language, cls.default_scheme) == ids[0], language
        assert cls.authority == authority
        assert language in cls.languages
        assert all(language in s.languages for s in cls.schemes)


@needs_extra
def test_schemes_for_lists_the_language_default_first() -> None:
    for language, (ids, _) in CONTRACT.items():
        assert tuple(s.id for s in registry.schemes_for(language)) == ids, language
        assert registry.resolve_scheme(language, None) == ids[0], language
    # The Dravidian scripts and Sinhala default to ISO 15919; IAST stays available.
    assert registry.resolve_scheme("ml", None) == "indic.iso15919"
    assert registry.resolve_scheme("ml", "indic.iast") == "indic.iast"
    assert registry.resolve_scheme("hi", None) == "indic.iast"


def test_cyrillic_and_korean_need_no_extra(without_extra: None) -> None:
    assert registry.availability("ru") == registry.Availability(True, None)
    assert registry.get("ko") is not None
    for language in ("ar", "he", "lo", "km", "my"):  # PR-23's in-house writers
        assert registry.availability(language) == registry.Availability(True, None), language
    assert registry.schemes_for("uk")[0].id == "cyrillic.bgn_pcgn"
    # Mandarin's reading table is package data, not part of the extra.
    assert registry.availability("zh") == registry.Availability(True, None)
    assert registry.schemes_for("zh")[0].id == "zh.pinyin"


def test_missing_extra_falls_back_to_the_llm_scheme(without_extra: None) -> None:
    for language in ("yue", "ja", "th", "hi", "ta"):
        assert registry.availability(language) == registry.Availability(False, "translit")
        assert registry.get(language) is None
        assert registry.schemes_for(language) == [LLM_SCHEME]
        assert registry.resolve_scheme(language, "ja.kunrei") == "llm.default"


@needs_extra
def test_installed_extra_offers_the_library_schemes() -> None:
    assert registry.availability("ja") == registry.Availability(True, None)
    assert registry.resolve_scheme("ja", "ja.kunrei") == "ja.kunrei"
    assert registry.get("yue") is registry.get("yue")  # one instance per adapter


def test_languages_without_an_adapter() -> None:
    assert registry.availability("el") == registry.Availability(False, None)
    assert registry.schemes_for("el") == [LLM_SCHEME]  # Greek needs line B: the LLM writes it
    assert registry.resolve_scheme("zh", "zh.pinyin_marks") == "zh.pinyin"  # unknown: default
    assert registry.resolve_scheme("el", None) == "llm.default"
    assert registry.schemes_for("fr") == []  # Latin script: no line B
    assert registry.resolve_scheme("fr", "cyrillic.iso9") is None
    assert registry.schemes_for("xx-unknown") == []


def test_resolve_scheme_keeps_a_valid_choice_else_the_default() -> None:
    assert registry.resolve_scheme("ru", "cyrillic.iso9") == "cyrillic.iso9"
    assert registry.resolve_scheme("ru", None) == "cyrillic.bgn_pcgn"
    assert registry.resolve_scheme("ru", "ja.kunrei") == "cyrillic.bgn_pcgn"


def test_choose_line_b_by_authority() -> None:
    tokens = ["a", "b"]
    llm, library = ["L1", "L2"], ["B1", "B2"]
    lib = Adapter(TranslitAuthority.LIBRARY)
    assert registry.choose_line_b(tokens, llm, library, lib, "xx.test") == (library, True)
    llm_first = Adapter(TranslitAuthority.LLM)
    assert registry.choose_line_b(tokens, llm, library, llm_first, "xx.test") == (llm, True)
    # A language listed in AUTHORITIES overrides its adapter's authority.
    assert registry.AUTHORITIES["bn"] is TranslitAuthority.LLM
    assert registry.choose_line_b(tokens, llm, library, lib, "xx.test", language="bn") == (
        llm,
        True,
    )
    assert registry.choose_line_b(tokens, llm, library, lib, "xx.test", language="hi") == (
        library,
        True,
    )


def test_choose_line_b_agreement_and_gaps() -> None:
    tokens = ["a", "b"]
    lib = Adapter(TranslitAuthority.LIBRARY)
    # Agreement ignores case and apostrophes; the library's entry takes the LLM's capital.
    assert registry.choose_line_b(tokens, ["Ochen’", "x"], ["ochenʹ", "X"], lib, "s") == (
        ["Ochenʹ", "X"],
        False,
    )
    # A blank entry on the chosen side comes from the other side.
    llm_first = Adapter(TranslitAuthority.LLM)
    assert registry.choose_line_b(tokens, ["", "b"], ["a", "b"], llm_first, "s") == (
        ["a", "b"],
        True,
    )
    # One side missing or of the wrong length: the other side, no mismatch.
    assert registry.choose_line_b(tokens, None, ["a", "b"], llm_first, "s") == (["a", "b"], False)
    assert registry.choose_line_b(tokens, ["a"], ["a", "b"], lib, "s") == (["a", "b"], False)
    assert registry.choose_line_b(tokens, ["a", "b"], ["a"], lib, "s") == (["a", "b"], False)
    assert registry.choose_line_b(tokens, None, None, lib, "s") == (None, False)
    # No adapter (LLM fallback): the LLM's line as it is.
    assert registry.choose_line_b(tokens, ["x", "y"], None, None, "llm.default") == (
        ["x", "y"],
        False,
    )


def test_choose_line_b_carries_the_llm_capital_only_when_the_sides_agree() -> None:
    lib = Adapter(TranslitAuthority.LIBRARY)
    tokens = ["a", "b", "c"]
    chosen, mismatch = registry.choose_line_b(
        tokens, ["“Mira,", "Tova", "seda"], ["“mira,", "tora", "Seda"], lib, "s"
    )
    # A capital after punctuation carries over; a disagreeing entry and a lower-case LLM entry
    # leave the library's casing alone.
    assert chosen == ["“Mira,", "tora", "Seda"]
    assert mismatch


def test_choose_line_b_replaces_an_entry_in_the_wrong_script() -> None:
    llm_first = Adapter(TranslitAuthority.LLM)
    tokens = ["テレビ", "を", "OK"]
    # A kana scheme: romaji from the LLM gives way to the library's kana, and stays a mismatch;
    # when both sides are Latin (a Latin token), the LLM's entry stays.
    chosen, mismatch = registry.choose_line_b(
        tokens, ["terebi", "を", "OK"], ["てれび", "を", "OK"], llm_first, "ja.katakana"
    )
    assert (chosen, mismatch) == (["てれび", "を", "OK"], True)
    # A romanisation: a native glyph from the LLM gives way to the library's Latin.
    chosen, _ = registry.choose_line_b(["你好"], ["你好"], ["nǐhǎo"], llm_first, "zh.pinyin")
    assert chosen == ["nǐhǎo"]
    # The library side is replaced the same way under library authority.
    lib = Adapter(TranslitAuthority.LIBRARY)
    chosen, _ = registry.choose_line_b(["কথা"], ["kathā"], ["kথা"], lib, "indic.iast")
    assert chosen == ["kathā"]


def test_choose_line_b_gives_agrees_the_source_token() -> None:
    seen: list[str] = []

    class Recording(Adapter):
        def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
            seen.append(token)
            return True

    registry.choose_line_b(
        ["一", "二"], ["yī", "èr"], ["yī", "èr"], Recording(TranslitAuthority.LLM), "s"
    )
    assert seen == ["一", "二"]


@pytest.mark.parametrize(
    ("language", "mismatched"),
    [
        ("ru", set()),
        ("ko", set()),  # "Jimin" (LLM) agrees with "jimin" (library) and keeps its capital
        pytest.param("ja", set(), marks=needs_extra),  # 明日 ashita: the everyday reading
        ("ar", set()),
        ("he", set()),
        pytest.param("th", set(), marks=needs_extra),
        pytest.param("hi", set(), marks=needs_extra),
    ],
)
def test_choose_line_b_on_the_corpus(language: str, mismatched: set[str]) -> None:
    """The library goldens against the corpus translit (the LLM side): authority picks line B,
    disagreements are reported."""
    adapter = registry.get(language)
    assert adapter is not None
    scheme = adapter.default_scheme
    golden = json.loads((GOLDEN_DIR / f"transliterate/{language}.json").read_text("utf-8"))
    found = set()
    for line in lines(language):
        library = golden[scheme][line["id"]]
        chosen, mismatch = registry.choose_line_b(
            line["tokens"], line["translit"], library, adapter, scheme
        )
        assert chosen is not None
        if adapter.authority is TranslitAuthority.LIBRARY:  # the LLM may add a capital
            assert [t.casefold() for t in chosen] == [t.casefold() for t in library], line["id"]
        else:
            assert chosen == line["translit"], line["id"]
        if mismatch:
            found.add(line["id"])
    assert found == mismatched
