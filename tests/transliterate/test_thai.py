"""Thai (PR-23 acceptance 1): PyThaiNLP segmentation and the RTGS writer on everyday words,
library authority, and the corpus golden."""

import os
import random
from pathlib import Path

import pytest

from parlarr.core.errors import Unavailable
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry, thai
from parlarr.transliterate.thai import ThaiTransliterator, romanize
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden, needs_extra

THAI = ThaiTransliterator()


@pytest.mark.parametrize(
    ("word", "rtgs"),
    [
        ("สวัสดี", "sawatdi"),  # implicit a before ว (PyThaiNLP's royin: swatdi)
        ("ห้องน้ำ", "hongnam"),  # initial ห, sara o, sara am (royin: ongnam)
        ("อร่อย", "aroi"),  # silent-อ open syllable, -อย oi
        ("ตลาด", "talat"),  # ตล is no cluster
        ("ขนม", "khanom"),  # kha-nom
        ("รถไฟ", "rotfai"),  # closed implicit o
        ("คนดี", "khondi"),
        ("กรุงเทพ", "krungthep"),  # true cluster
        ("เพลง", "phleng"),  # cluster after a leading vowel
        ("ใคร", "khrai"),
        ("ความ", "khwam"),
        ("ขวด", "khuat"),  # ว as the vowel ua
        ("สวย", "suai"),
        ("หนังสือ", "nangsue"),  # silent ห
        ("ไหน", "nai"),
        ("เหนื่อย", "nueai"),
        ("ผู้หญิง", "phuying"),
        ("ทราบ", "sap"),  # ทร s
        ("สร้าง", "sang"),  # silent ร
        ("จริง", "ching"),
        ("เศร้า", "sao"),
        ("เกลียด", "kliat"),  # เ-ีย
        ("เมือง", "mueang"),  # เ-ือ
        ("แล้ว", "laeo"),  # แ-ว
        ("เลย", "loei"),  # เ-ย
        ("เกิด", "koet"),  # เ-ิ
        ("เด็ก", "dek"),  # mai taikhu
        ("ก็", "ko"),
        ("ไทย", "thai"),  # silent ย
        ("ทำไม", "thammai"),
        ("ธรรม", "tham"),  # ro han
        ("ฤดู", "ruedu"),
        ("ศัพท์", "sap"),  # thanthakhat
        ("อาหาร", "ahan"),  # final ร n
        ("ขอบคุณ", "khopkhun"),
        ("เพื่อนๆ", "phuean phuean"),  # mai yamok
        ("เพื่อน ๆ", "phuean phuean"),  # mai yamok with the customary spaces
        ("ไห", "hai"),  # ห at the end of the word is a plain h, not silent
        ("โห", "ho"),
        ("เห", "he"),
        ("ท\u0e4d\u0e32ไม", "thammai"),  # sara am typed as nikhahit + sara aa
        ("๒๕", "25"),
    ],
)
def test_rtgs_word_table(word: str, rtgs: str) -> None:
    assert romanize(word) == rtgs


def test_tokens_and_metadata() -> None:
    line = THAI.transliterate(["ไป", "ตลาด", "OK", "?"], language="th", scheme="th.rtgs")
    assert line == ["pai", "talat", "OK", "?"]
    assert not THAI.wants_vocalized("th.rtgs", TransliterationSettings(vowel_restoration="llm"))
    assert "RTGS" in THAI.prompt_hint("th.rtgs")
    assert THAI.agrees("Sawatdi", "sawatdi", scheme="th.rtgs")
    assert not THAI.agrees("swatdi", "sawatdi", scheme="th.rtgs")


def test_library_authority_overrides_the_llm_and_reports_it() -> None:
    tokens = ["ห้องน้ำ"]
    library = THAI.transliterate(tokens, language="th", scheme="th.rtgs")
    assert registry.choose_line_b(tokens, ["hongnam"], library, THAI, "th.rtgs") == (
        ["hongnam"],
        False,
    )
    assert registry.choose_line_b(tokens, ["hong nam"], library, THAI, "th.rtgs") == (
        ["hongnam"],
        False,  # spaces do not count as a disagreement
    )
    assert registry.choose_line_b(tokens, ["hongnum"], library, THAI, "th.rtgs") == (
        ["hongnam"],
        True,
    )


def test_any_thai_text_romanizes_without_raising() -> None:
    """One bad cue must not fail a job: seeded random strings from the Thai block."""
    rng = random.Random(23)  # noqa: S311 - a reproducible test input, not a secret
    for _ in range(5000):
        text = "".join(chr(rng.randint(0x0E01, 0x0E5B)) for _ in range(rng.randint(1, 6)))
        assert isinstance(romanize(text), str), text


@pytest.fixture
def pythainlp_data(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """PYTHAINLP_DATA unset, and unset again after the test; the segmenter is re-imported."""
    monkeypatch.delenv("PYTHAINLP_DATA", raising=False)
    thai._tokenizer.cache_clear()
    return config_dir


@needs_extra
def test_pythainlp_segments_previews(pythainlp_data: Path) -> None:
    assert THAI.tokenize("ห้องน้ำอยู่ที่ไหน") == ["ห้องน้ำ", "อยู่", "ที่ไหน"]
    # PyThaiNLP's data directory is in Parlarr's cache, not the home directory (SEC-33).
    assert os.environ["PYTHAINLP_DATA"] == str(pythainlp_data / "cache" / "pythainlp")


@needs_extra
@pytest.mark.parametrize("text", ["เพื่อนๆ", "เพื่อน ๆ"])
def test_the_repetition_mark_reads_as_the_word_before_it(pythainlp_data: Path, text: str) -> None:
    tokens = THAI.tokenize(text)  # PyThaiNLP: ["เพื่อน", "ๆ"] or ["เพื่อน ๆ"]
    readings = THAI.transliterate(tokens, language="th", scheme="th.rtgs")
    assert " ".join(readings) == "phuean phuean"
    assert THAI.transliterate(["เพื่อน", "ๆ"], language="th", scheme="th.rtgs") == [
        "phuean",
        "phuean",
    ]
    assert THAI.transliterate(["ๆ"], language="th", scheme="th.rtgs") == ["ๆ"]  # nothing before


def test_a_segmenter_that_cannot_start_is_unavailable(
    pythainlp_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read_only(name: str) -> None:
        raise PermissionError(30, "Read-only file system", "/home/parlarr/pythainlp-data")

    monkeypatch.setattr(thai.importlib, "import_module", read_only)
    with pytest.raises(Unavailable, match="Thai word segmentation cannot start"):
        THAI.tokenize("สวัสดี")
    thai._tokenizer.cache_clear()


@needs_extra
def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("th"), "transliterate/th.json")
