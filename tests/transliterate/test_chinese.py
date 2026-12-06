"""Cantonese Jyutping (PR-22 acceptance 3) and Mandarin Pinyin (issue #119): the LLM resolves
polyphones; PyCantonese or the Unihan reading table cross-checks. Every sentence is invented."""

import importlib.util
import io
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.chinese import (
    CantoneseTransliterator,
    MandarinTransliterator,
    readings,
)
from tests.transliterate.test_registry import needs_extra

CANTONESE = CantoneseTransliterator()
MANDARIN = MandarinTransliterator()
PINYIN = "zh.pinyin"
GENERATOR = Path(__file__).resolve().parents[2] / "scripts" / "gen_unihan_pinyin.py"


def test_adapter_metadata() -> None:
    settings = TransliterationSettings(stress_marks=True)
    assert not CANTONESE.wants_vocalized(CANTONESE.default_scheme, settings)
    assert "`translit`" in CANTONESE.prompt_hint("yue.jyutping")
    assert CANTONESE.agrees("Gam1jat6", "gam1jat6", scheme="yue.jyutping")
    assert not CANTONESE.agrees("gam1jat6", "gam1jat1", scheme="yue.jyutping")


@needs_extra
def test_polyphone_keeps_the_llm_reading_and_reports_the_mismatch() -> None:
    """行路 "walk": the LLM reads 行 haang4 in context; PyCantonese, given the character alone,
    says hong6."""
    tokens, llm = ["行", "路", "。"], ["haang4", "lou6", "."]
    library = CANTONESE.transliterate(tokens, language="yue", scheme="yue.jyutping")
    assert library == ["hong6", "lou6", "."]
    line, mismatch = registry.choose_line_b(tokens, llm, library, CANTONESE, "yue.jyutping")
    assert line == llm
    assert mismatch


@needs_extra
def test_segmentation_for_previews() -> None:
    assert CANTONESE.tokenize("我哋去飲茶") == ["我哋", "去", "飲茶"]


@needs_extra
def test_jyutping() -> None:
    tokens = ["你", "今日", "得唔得閒", "？", "OK"]
    assert CANTONESE.transliterate(tokens, language="yue", scheme="yue.jyutping") == [
        "nei5",
        "gam1jat6",
        "dak1m4dak1haan4",
        "?",
        "OK",
    ]


def test_mandarin_reading_table() -> None:
    table = readings()
    assert len(table) > 40_000
    assert table["行"][0] == "xíng" and "háng" in table["行"]  # most customary first
    assert {"cháng", "zhǎng"} <= set(table["长"])  # simplified forms have every reading
    assert {"yī", "yí", "yì"} <= set(table["一"])  # tone sandhi of 一 and 不
    assert "bú" in table["不"]


def test_mandarin_metadata_and_library_line() -> None:
    assert isinstance(registry.get("zh"), MandarinTransliterator)
    assert not MANDARIN.wants_vocalized(PINYIN, TransliterationSettings())
    assert MANDARIN.agrees("Nǐhǎo", "nǐhǎo", scheme=PINYIN)  # no token: compare the lines
    assert not MANDARIN.agrees("nǐhǎo", "nǐmen", scheme=PINYIN)
    hint = MANDARIN.prompt_hint(PINYIN)
    assert "Hanyu Pinyin with tone marks" in hint and "syllables of a token together" in hint
    tokens = MANDARIN.tokenize("你好，小明！我们去银行 OK")
    assert tokens == ["你", "好，", "小", "明！", "我", "们", "去", "银", "行", "OK"]
    assert MANDARIN.transliterate(["你好，", "小明！", "OK"], language="zh", scheme=PINYIN) == [
        "nǐhǎo,",
        "xiǎomíng!",
        "OK",
    ]


@pytest.mark.parametrize(
    ("token", "llm", "agrees"),
    [
        ("银行", "yínháng", True),  # polyphone 行, either reading agrees
        ("行走", "xíngzǒu", True),
        ("银行", "yínhāng", False),  # háng exists, hāng does not
        ("好", "hāo", False),
        ("朋友", "Péngyou", True),  # capital, neutral tone without a mark
        ("朋友", "péngyǒu", True),
        ("长城", "Chángchéng", True),
        ("长城", "chǎngchéng", False),
        ("西安", "Xī'ān", True),  # syllable apostrophe
        ("哪儿？", "nǎr?", True),  # erhua: 儿 as r
        ("不要", "búyào", True),  # tone sandhi
        ("一起", "yìqǐ", True),
        ("你好", "nihao", False),  # 你 and 好 have no neutral-tone reading at the start
        ("你好", "ni3hao3", False),  # tone numbers are not tone marks
        ("我", "wo3", False),
        ("东西", "dōngxi", True),  # neutral tone after the first character
        ("的", "de", True),  # the table lists de unmarked
        ("我们", "wǒmen", True),
        ("你好", "nǐhǎo ma", False),  # a syllable too many
        ("我们", "wǒ", False),  # a syllable too few
        ("。", ".", True),
        ("OK", "OK", True),
        ("３个", "3gè", True),  # full-width digit folds to ASCII
    ],
)
def test_mandarin_cross_check(token: str, llm: str, agrees: bool) -> None:
    assert MANDARIN.agrees(llm, "", scheme=PINYIN, token=token) is agrees


def test_mandarin_line_b_keeps_the_llm_and_flags_an_unknown_reading() -> None:
    """Invented line 我们去银行吧。 "Let's go to the bank": the LLM reads 行 háng in context, the
    table's customary reading is xíng; only a reading 行 does not have is a mismatch."""
    tokens = ["我们", "去", "银行", "吧。"]
    library = MANDARIN.transliterate(tokens, language="zh", scheme=PINYIN)
    assert library == ["wǒmen", "qù", "yínxíng", "ba."]
    llm = ["wǒmen", "qù", "yínháng", "ba."]
    assert registry.choose_line_b(tokens, llm, library, MANDARIN, PINYIN) == (llm, False)
    wrong = ["wǒmen", "qù", "yínhéng", "bā."]  # héng is a reading of 行, bā one of 吧
    assert registry.choose_line_b(tokens, wrong, library, MANDARIN, PINYIN) == (wrong, False)
    wrong = ["wǒmen", "qù", "yínhāng", "ba."]
    assert registry.choose_line_b(tokens, wrong, library, MANDARIN, PINYIN) == (wrong, True)
    # A blank or Han entry from the LLM is filled from the table.
    gaps = ["", "去", "yínháng", "ba."]
    assert registry.choose_line_b(tokens, gaps, library, MANDARIN, PINYIN) == (
        ["wǒmen", "qù", "yínháng", "ba."],
        True,
    )


def generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gen_unihan_pinyin", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generator_builds_the_table_from_unihan(tmp_path: Path) -> None:
    """scripts/gen_unihan_pinyin.py on a small synthetic Unihan_Readings.txt and licence."""
    readings_txt = "\n".join(
        [
            "# Unihan_Readings.txt (synthetic)",
            "U+884C\tkHanyuPinyin\t10001.010:xíng,háng 10002.020:hàng",
            "U+884C\tkMandarin\txíng",
            "U+884C\tkDefinition\tgo; walk",
            "U+957F\tkXHC1983\t0001.010:cháng 0002.020:zhǎng",
            "U+957F\tkMandarin\tzhǎng",
            "U+4E00\tkTGHZ2013\t1.010:yī",
        ]
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as unihan:
        unihan.writestr("Unihan_Readings.txt", readings_txt)
    (tmp_path / "Unihan.zip").write_bytes(archive.getvalue())
    (tmp_path / "license.txt").write_text("SYNTHETIC LICENCE\n\nTerms.\n", encoding="utf-8")
    out = tmp_path / "table.txt"
    args = ["--zip", str(tmp_path / "Unihan.zip"), "--license", str(tmp_path / "license.txt")]
    assert generator().main([*args, "--output", str(out)]) == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert "# SYNTHETIC LICENCE" in lines and "#" in lines
    assert [line for line in lines if not line.startswith("#")] == [
        "一\tyī",
        "行\txíng háng hàng",  # kMandarin first, no repeats
        "长\tzhǎng cháng",
    ]


def test_shipped_table_has_the_unicode_licence() -> None:
    path = GENERATOR.parents[1] / "backend/parlarr/transliterate/unihan_mandarin.txt"
    text = path.read_text(encoding="utf-8")[:4000]
    assert "UNICODE LICENSE V3" in text and "Generated by scripts/gen_unihan_pinyin.py" in text
