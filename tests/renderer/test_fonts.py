import io
import logging
import shutil
import unicodedata
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont
from pydantic import ValidationError

from parlarr.core.languages import Language, get_language
from parlarr.core.scripts import Script
from parlarr.renderer.fonts import (
    DEFAULT_FONTS,
    SYSTEM_FONT_DIR,
    FontResolver,
    embed_fonts_section,
    font_dirs,
)
from parlarr.settings.sections.output_style import OutputStyleSettings

FONTS_DIR = Path(__file__).parents[1] / "fixtures" / "fonts"
FONTS = FontResolver([FONTS_DIR], {})


def lang(code: str) -> Language:
    language = get_language(code)
    assert language is not None
    return language


def decode_fonts_section(text: str) -> dict[str, bytes]:
    """Decode a [Fonts] section the way libass does (ass.c: decode_font)."""
    fonts: dict[str, bytes] = {}
    name = None
    data: list[str] = []
    for line in [*text.splitlines(), "fontname: <end>"]:
        if line.startswith("fontname: "):
            if name:
                encoded = "".join(data).encode()
                assert len(encoded) % 4 != 1, "libass rejects this size"
                out = bytearray()
                for i in range(0, len(encoded), 4):
                    group = encoded[i : i + 4]
                    value = sum((c - 33) << 6 * (3 - k) for k, c in enumerate(group))
                    out += value.to_bytes(3)[: len(group) - 1]
                fonts[name] = bytes(out)
            name, data = line.removeprefix("fontname: "), []
        elif line and line != "[Fonts]":
            data.append(line)
    return fonts


# --- family selection --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "script", "family"),
    [
        pytest.param("fr", Script.LATIN, "Noto Sans", id="latin"),
        pytest.param("ru", Script.CYRILLIC, "Noto Sans", id="cyrillic"),
        pytest.param("he", Script.HEBREW, "Noto Sans Hebrew", id="hebrew"),
        pytest.param("he", Script.LATIN, "Noto Sans", id="latin-in-hebrew"),
        pytest.param("ar", Script.ARABIC, "Noto Naskh Arabic", id="arabic"),
        pytest.param("zh", Script.HAN, "Noto Sans CJK SC", id="chinese"),
        pytest.param("ja", Script.HAN, "Noto Sans CJK JP", id="japanese-han"),
        pytest.param("ja", Script.KATAKANA, "Noto Sans CJK JP", id="japanese-kana"),
        pytest.param("ja", Script.LATIN, "Noto Sans", id="romaji"),
        pytest.param("ko", Script.HAN, "Noto Sans CJK KR", id="korean-hanja"),
        pytest.param("yue", Script.HAN, "Noto Sans CJK TC", id="cantonese"),
        pytest.param("th", Script.THAI, "Noto Sans Thai", id="thai"),
        pytest.param("hi", Script.DEVANAGARI, "Noto Sans Devanagari", id="devanagari"),
        pytest.param("ka", Script.GEORGIAN, "Noto Sans Georgian", id="georgian"),
        pytest.param("hy", Script.ARMENIAN, "Noto Sans Armenian", id="armenian"),
        pytest.param("am", Script.ETHIOPIC, "Noto Sans Ethiopic", id="ethiopic"),
    ],
)
def test_default_family_per_script(code: str, script: Script, family: str) -> None:
    assert FONTS.family_for(lang(code), script) == family


def test_bundled_families_are_the_ones_the_spec_names() -> None:
    assert DEFAULT_FONTS["default"] == "Noto Sans"
    families = set(DEFAULT_FONTS.values())
    for name in ("Noto Sans CJK JP", "Noto Naskh Arabic", "Noto Sans Hebrew", "Noto Sans Thai"):
        assert name in families


def test_overrides_language_beats_script_beats_default() -> None:
    he = lang("he")
    both = FontResolver([FONTS_DIR], {"he": "Lang Font", "Hebrew": "Script Font"})
    assert both.family_for(he, Script.HEBREW) == "Lang Font"
    # A language override covers the language's own script only.
    assert both.family_for(he, Script.LATIN) == "Noto Sans"
    script_only = FontResolver([FONTS_DIR], {"Hebrew": "Script Font", "Latin": "Latin Font"})
    assert script_only.family_for(he, Script.HEBREW) == "Script Font"
    assert script_only.family_for(he, Script.LATIN) == "Latin Font"
    # All CJK scripts count as the language's own script.
    ja = FontResolver([FONTS_DIR], {"ja": "Japanese Font"})
    assert ja.family_for(lang("ja"), Script.HAN) == "Japanese Font"


def test_font_dirs_put_the_users_fonts_first(tmp_path: Path) -> None:
    assert font_dirs(tmp_path) == [tmp_path / "fonts", SYSTEM_FONT_DIR]


# --- files and styles --------------------------------------------------------------------


def test_font_file_picks_the_style_variant() -> None:
    def name(family: str, **style: bool) -> str | None:
        path = FONTS.font_file(family, **style)
        return path.name if path else None

    assert name("Noto Sans") == "NotoSans-Regular.ttf"
    assert name("noto sans", bold=True) == "NotoSans-Bold.ttf"  # family match ignores case
    assert name("Noto Sans", italic=True) == "NotoSans-Italic.ttf"
    # No bold italic file: the nearest style (the player synthesises the rest).
    assert name("Noto Sans", bold=True, italic=True) == "NotoSans-Italic.ttf"
    assert name("Noto Sans Hebrew") == "NotoSansHebrew-Bold.ttf"
    assert name("Noto Sans CJK JP", bold=True) == "NotoSansCJKjp-Bold.otf"
    assert name("No Such Font") is None


def test_earlier_font_dirs_win(tmp_path: Path) -> None:
    first, second = tmp_path / "config", tmp_path / "system"
    (first / "nested").mkdir(parents=True)
    second.mkdir()
    shutil.copy(FONTS_DIR / "NotoSans-Regular.ttf", first / "nested" / "b.ttf")
    shutil.copy(FONTS_DIR / "NotoSans-Regular.ttf", second / "a.ttf")
    resolver = FontResolver([tmp_path / "missing", first, second], {})
    assert resolver.font_file("Noto Sans") == first / "nested" / "b.ttf"


def test_collections_and_unreadable_files(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    collection = TTCollection()
    collection.fonts = [
        TTFont(FONTS_DIR / "NotoSans-Bold.ttf"),
        TTFont(FONTS_DIR / "NotoSansHebrew-Bold.ttf"),
    ]
    collection.save(tmp_path / "pair.ttc")
    (tmp_path / "broken.otf").write_bytes(b"not a font")
    (tmp_path / "notes.txt").write_text("ignored")
    resolver = FontResolver([tmp_path], {})
    with caplog.at_level(logging.WARNING):
        assert resolver.font_file("Noto Sans Hebrew", bold=True) == tmp_path / "pair.ttc"
    assert "broken.otf" in caplog.text and str(tmp_path) not in caplog.text
    # The second font of the collection is measured, not the first.
    assert resolver.measure("שלום", "Noto Sans Hebrew", 50) == FONTS.measure(
        "שלום", "Noto Sans Hebrew", 50
    )
    (name, data), *_ = resolver.subsets({("Noto Sans Hebrew", True, False): "שלום"})
    assert name == "NotoSansHebrew_B0.ttf"
    assert TTFont(io.BytesIO(data))["name"].getDebugName(1) == "Noto Sans Hebrew"


def test_available_lists_installed_and_configured_families() -> None:
    resolver = FontResolver([FONTS_DIR], {"fr": "Invented Sans"})
    infos = {info.family: info for info in resolver.available()}
    assert infos["Noto Sans"].available and infos["Noto Sans"].file == "NotoSans-Regular.ttf"
    assert infos["Noto Sans"].scripts == ["Latin"]
    assert infos["Noto Sans Hebrew"].scripts == ["Hebrew"]
    assert infos["Noto Naskh Arabic"].scripts == ["Arabic"]
    assert infos["Noto Sans CJK JP"].scripts == ["Han", "Hiragana"]
    for missing in ("Noto Sans Thai", "Invented Sans"):
        assert infos[missing].model_dump(by_alias=True) == {
            "family": missing,
            "scripts": [],
            "file": None,
            "available": False,
        }
    families = [info.family for info in resolver.available()]
    assert families == sorted(families, key=str.casefold)


# --- measurement -------------------------------------------------------------------------


def test_measure_uses_the_libass_scale_of_the_exact_font() -> None:
    font = TTFont(FONTS_DIR / "NotoSans-Bold.ttf")
    cmap, hmtx, os2 = font.getBestCmap(), font["hmtx"], font["OS/2"]
    units = sum(hmtx[cmap[ord(c)]][0] for c in "Salut")
    expected = units * 58 / (os2.usWinAscent + os2.usWinDescent)
    assert FONTS.measure("Salut", "Noto Sans", 58, bold=True) == pytest.approx(expected)
    assert expected == pytest.approx(108.633, abs=1e-3)


def test_measure_scales_with_size_and_style() -> None:
    regular = FONTS.measure("Margaux", "Noto Sans", 40)
    assert FONTS.measure("Margaux", "Noto Sans", 80) == pytest.approx(2 * regular)
    assert FONTS.measure("Margaux", "Noto Sans", 40, bold=True) > regular
    assert FONTS.measure("Margaux", "Noto Sans", 40, italic=True) != regular
    assert FONTS.measure("", "Noto Sans", 40) == 0


def test_measure_cjk_and_rtl_fonts() -> None:
    # Full-width ideographs are one em; Noto Sans CJK's em is 1000 of 1448 units.
    assert FONTS.measure("今日", "Noto Sans CJK JP", 58, bold=True) == pytest.approx(
        2 * 58 * 1000 / 1448
    )
    assert FONTS.measure("בוקר", "Noto Sans Hebrew", 58, bold=True) > 0
    assert FONTS.measure("صباح", "Noto Naskh Arabic", 58, bold=True) > 0


def test_measure_falls_back_like_a_player() -> None:
    hebrew = FONTS.measure("טוב", "Noto Sans Hebrew", 58, bold=True)
    comma = FONTS.measure(",", "Noto Sans", 58, bold=True)  # Noto Sans Hebrew has no comma
    assert FONTS.measure("טוב,", "Noto Sans Hebrew", 58, bold=True) == pytest.approx(hebrew + comma)
    # A family that is not installed is measured with the default family.
    assert FONTS.measure("abc", "Invented Sans", 50) == FONTS.measure("abc", "Noto Sans", 50)
    # Combining marks and format characters take no space.
    assert unicodedata.category("ּ") == "Mn"
    assert FONTS.measure("בּ", "Noto Sans Hebrew", 50) == FONTS.measure("ב", "Noto Sans Hebrew", 50)
    assert FONTS.measure("a⁠b", "Noto Sans", 50) == FONTS.measure("ab", "Noto Sans", 50)
    # A character no font has is measured as the font's .notdef box.
    assert FONTS.measure("☃", "Noto Sans", 50) > 0


def test_measure_without_any_font_raises(tmp_path: Path) -> None:
    with pytest.raises(LookupError, match="Noto Sans"):
        FontResolver([tmp_path], {}).measure("abc", "Noto Sans", 50)


def test_runs_name_the_fallback_font() -> None:
    assert FONTS.runs("טוב, דני.", "Noto Sans Hebrew", bold=True) == [
        ("Noto Sans Hebrew", "טוב"),
        ("Noto Sans", ","),
        ("Noto Sans Hebrew", " דני"),
        ("Noto Sans", "."),
    ]
    assert FONTS.runs("abc", "Invented Sans") == [("Invented Sans", "abc")]
    assert FONTS.runs("", "Noto Sans") == []


# --- embedding ---------------------------------------------------------------------------


def test_embed_fonts_section_encoding() -> None:
    assert embed_fonts_section([]) == ""
    section = embed_fonts_section(
        [("a_0.ttf", b"\x00\x00\x00\xff"), ("b_0.ttf", bytes(range(256)))]
    )
    lines = section.splitlines()
    assert lines[:4] == ["[Fonts]", "fontname: a_0.ttf", "!!!!`Q", "fontname: b_0.ttf"]
    assert section.endswith("\n\n")
    assert all(len(line) <= 80 and " " not in line for line in lines[1:] if line[:9] != "fontname:")
    assert all(33 <= ord(c) <= 96 for line in lines[4:] for c in line if line[:9] != "fontname:")


@pytest.mark.parametrize("size", [0, 1, 2, 3, 4, 5, 59, 60, 61, 1000])
def test_embed_round_trip(size: int) -> None:
    data = bytes((i * 37 + 11) % 256 for i in range(size))
    section = embed_fonts_section([("x_0.ttf", data), ("y_B0.otf", data[::-1])])
    if not size:
        assert decode_fonts_section(section) == {"x_0.ttf": b"", "y_B0.otf": b""}
    else:
        assert decode_fonts_section(section) == {"x_0.ttf": data, "y_B0.otf": data[::-1]}


def test_embed_round_trip_decodes_back_to_the_subset() -> None:
    used = {
        ("Noto Sans", True, False): "Salut",
        ("Noto Sans", False, True): "hi you",
        ("Noto Sans Hebrew", False, False): "שלום",  # only a bold file: shares it
        ("Noto Sans Hebrew", True, False): "טוב",
        ("Noto Sans CJK JP", True, False): "今日",
        ("Invented Sans", False, False): "skipped",
    }
    subsets = FONTS.subsets(used)
    names = [name for name, _ in subsets]
    assert names == [
        "NotoSansCJKJP_B0.otf",
        "NotoSansHebrew_B0.ttf",
        "NotoSans_B0.ttf",
        "NotoSans_I0.ttf",
    ]
    decoded = decode_fonts_section(embed_fonts_section(subsets))
    assert decoded == dict(subsets)
    for name, chars in [
        ("NotoSans_B0.ttf", "Salut"),
        ("NotoSans_I0.ttf", "hi you"),
        ("NotoSansHebrew_B0.ttf", "שלוםטוב"),
        ("NotoSansCJKJP_B0.otf", "今日"),
    ]:
        font = TTFont(io.BytesIO(decoded[name]))
        assert set(font.getBestCmap()) == {ord(c) for c in chars}
        assert font["name"].getDebugName(13).startswith("This Font Software is licensed")
    # Deterministic bytes: subsetting keeps the source's timestamp instead of the current time.
    assert FONTS.subsets(used) == subsets
    bold = TTFont(io.BytesIO(decoded["NotoSans_B0.ttf"]))["head"].modified
    assert bold == TTFont(FONTS_DIR / "NotoSans-Bold.ttf")["head"].modified


def test_arabic_subsets_keep_presentation_forms() -> None:
    """ffmpeg's subtitles filter shapes Arabic through presentation forms (libass simple
    shaping); without them an embedded Arabic subset draws nothing."""
    ((_, data),) = FONTS.subsets({("Noto Naskh Arabic", True, False): "سلام"})
    cmap = TTFont(io.BytesIO(data)).getBestCmap()
    assert {ord(c) for c in "سلام"} <= set(cmap)
    assert {0xFEB3, 0xFEB4, 0xFEDF, 0xFEE2, 0xFEFB, 0xFE8E} <= set(
        cmap
    )  # seen, lam, meem, lam-alef
    assert 0xFEC9 not in cmap  # ain is not used


# --- settings ----------------------------------------------------------------------------


def test_output_style_font_fields() -> None:
    style = OutputStyleSettings()
    assert (style.fonts, style.embed_fonts, style.column_gap_px, style.row_gap_px) == (
        {},
        False,
        28,
        12,
    )
    custom = OutputStyleSettings.model_validate(
        {"fonts": {"he": " Invented Serif ", "Arabic": "Noto Kufi Arabic"}, "embedFonts": True}
    )
    assert custom.fonts == {"he": "Invented Serif", "Arabic": "Noto Kufi Arabic"}
    schema = OutputStyleSettings.model_json_schema(by_alias=True)["properties"]
    assert schema["fonts"]["x-widget"] == "font-map"
    assert schema["columnGapPx"]["x-unit"] == schema["rowGapPx"]["x-unit"] == "px"


@pytest.mark.parametrize(
    "fonts",
    [
        {"he": "Bad}Font"},
        {"he": "Bad{\\pos(0,0)}"},
        {"he": "Back\\slash"},
        {"he": "Comma, Font"},
        {"he": "Line\nBreak"},
        {"he": ""},
        {"he": "x" * 101},
        {"HE!": "Noto Sans"},
        {"hebrew": "Noto Sans"},
    ],
)
def test_output_style_rejects_font_values_that_could_inject_tags(fonts: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        OutputStyleSettings.model_validate({"fonts": fonts})
