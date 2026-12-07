import json
import logging
import re
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from parlarr.core.ffmpeg import run
from parlarr.core.languages import Language, get_language
from parlarr.core.models import Cue
from parlarr.renderer.fonts import FontResolver
from parlarr.renderer.inline import render_inline
from parlarr.renderer.preview import SAMPLE_CUES
from parlarr.settings.sections.output_style import OutputStyleSettings
from tests.renderer.test_column import _gray_frame

FIXTURES = Path(__file__).parents[1] / "fixtures"
CUES = FIXTURES / "cues"
STYLE = OutputStyleSettings()
NO_FONTS = FontResolver([], {})  # no font installed: no fallback runs, nothing to embed
FONTS = FontResolver([FIXTURES / "fonts"], {})  # the committed OFL test fonts


def load(name: str) -> list[Cue]:
    return [Cue.model_validate(c) for c in json.loads((CUES / name).read_text("utf-8"))]


def lang(code: str) -> Language:
    language = get_language(code)
    assert language is not None
    return language


def ass_file(text: str) -> bytes:
    """What the output writer stores: UTF-8 with a BOM, like the prototype."""
    return text.encode("utf-8-sig")


def events(text: str) -> list[str]:
    return [line.split(",", 9)[9] for line in text.splitlines() if line.startswith("Dialogue:")]


# --- golden snapshots (invented corpus text only) -------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "code", "translit", "name"),
    [
        pytest.param("fr.json", "fr", False, "fr_acd.ass", id="fr-acd"),
        pytest.param("he.json", "he", True, "he_abcd.ass", id="he-abcd"),
        pytest.param("he.json", "he", False, "he_acd.ass", id="he-acd"),
        pytest.param("ar.json", "ar", True, "ar_abcd.ass", id="ar-abcd"),
        pytest.param("ar.json", "ar", False, "ar_acd.ass", id="ar-acd"),
        pytest.param("ru.json", "ru", True, "ru_abcd.ass", id="ru-abcd"),
        pytest.param("ja.json", "ja", True, "ja_abcd.ass", id="ja-abcd"),
    ],
)
def test_inline_golden(golden: Any, fixture: str, code: str, translit: bool, name: str) -> None:
    cues = load(fixture)
    if not translit:
        cues = [c.model_copy(update={"translit": None}) for c in cues]
    golden.check(
        ass_file(render_inline(cues, STYLE, fonts=NO_FONTS, language=lang(code))), f"inline/{name}"
    )


def test_inline_golden_escaping(golden: Any) -> None:
    cue = Cue.model_validate(
        {
            "index": 0,
            "startMs": 500,
            "endMs": 2500,
            "source": "{\\b1}Salut} \\N{\\pos(0,0)}",
            "tokens": ["{\\b1}Salut}", "\\N{\\pos(0,0)}"],
            "translit": ["sa{\\u1}lu", "\\h}"],
            "lit": [["{\\i1}hi", 0], ["\\hthere", 1]],
            "natural": "Hi {\\c&H0000FF&}there\\N\nfriend",
        }
    )
    text = render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("fr"), title="Invented {Test}")
    golden.check(ass_file(text), "inline/escaping.ass")


# --- structure ------------------------------------------------------------------------------


def test_inline_text_cannot_inject_override_tags() -> None:
    cue = Cue.model_validate(
        {
            "index": 0,
            "startMs": 0,
            "endMs": 1000,
            "source": "x",
            "tokens": ["{\\pos(1,1)\\c&H0000FF&}Salut", "a\\Nb", "}{"],
            "lit": [["{\\fs200}hi", 0], ["\\N", 1]],
            "natural": "Hi {\\alpha&HFF&} \\N there",
        }
    )
    (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("fr")))
    blocks = re.findall(r"\{([^}]*)\}", event)
    # Only the renderer's own tags appear in override blocks.
    allowed = re.compile(r"^(\\(c&H[0-9A-F]{6}&|fs\d+|b[01]|i[01]|fn[^\\]+))+$")
    assert all(allowed.match(b) for b in blocks), blocks
    # Only the renderer's two line breaks (lines A, C, D); escaped ones carry a word joiner.
    assert event.count("\\N") == 2


def test_inline_control_characters_cannot_cut_lines() -> None:
    # libass stops a line (and its file reader the whole script) at a NUL.
    cue = Cue.model_validate(
        {
            "index": 0,
            "startMs": 0,
            "endMs": 1000,
            "source": "Sa\x00lut toi",
            "tokens": ["Sa\x00lut", "toi"],
            "translit": ["sa\x00lu", "twa\x1b"],
            "lit": [["h\x00i", 0], ["you\x85", 1]],
            "natural": "Hi\x00 you",
        }
    )
    text = render_inline(
        [cue, cue.model_copy(update={"index": 1})], STYLE, fonts=NO_FONTS, language=lang("fr")
    )
    assert re.search(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]", text) is None
    first, _ = events(text)
    assert "Sa lut" in first and "sa lu" in first and "h i" in first and "Hi  you" in first


def test_inline_colours_glosses_like_their_tokens() -> None:
    (cue,) = load("fr.json")[:1]
    (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("fr")))
    line_a, line_c, _ = event.split("\\N")
    palette_tags = [f"&H{c[5:7]}{c[3:5]}{c[1:3]}&" for c in STYLE.palette]
    assert line_a.startswith("{\\c" + palette_tags[0] + "}Salut ")
    # "t'as" (token 2) is glossed "you have": both in token 2's colour.
    assert "{\\c" + palette_tags[2] + "}you {\\c" + palette_tags[2] + "}have" in line_c


def test_inline_palette_wraps_after_the_last_colour() -> None:
    tokens = [f"m{k}" for k in range(10)]
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=1000,
        source=" ".join(tokens),
        tokens=tokens,
        lit=[],
        natural="x",
    )
    style = OutputStyleSettings(palette=["#FF0000", "#00FF00", "#0000FF"])
    (event,) = events(render_inline([cue], style, fonts=NO_FONTS, language=lang("fr")))
    colours = re.findall(r"\\c(&H[0-9A-F]{6}&)", event.split("\\N")[0])
    assert colours == ["&H0000FF&", "&H00FF00&", "&HFF0000&"] * 3 + ["&H0000FF&"]


def test_inline_rtl_switches_font_for_line_a_and_back_for_glosses() -> None:
    (cue,) = load("he.json")[:1]
    (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("he")))
    line_a, line_b, line_c, _ = event.split("\\N")
    assert line_a.startswith("{\\fnNoto Sans Hebrew}")
    assert "\\fnArial" in line_b  # the transliteration is Latin
    assert "\\fn" not in line_c


def test_inline_rtl_text_lets_libass_detect_each_line_direction() -> None:
    """Issue #118: a script holding right-to-left text gets Encoding -1 (libass detects the
    direction of every line); left-to-right scripts keep the prototype's 1."""

    def encoding(text: str) -> str:
        (style_line,) = [line for line in text.splitlines() if line.startswith("Style: ")]
        return style_line.rsplit(",", 1)[1]

    for code in ("ar", "he"):
        (cue,) = load(f"{code}.json")[:1]
        assert encoding(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang(code))) == "-1"
    (french,) = load("fr.json")[:1]
    assert encoding(render_inline([french], STYLE, fonts=NO_FONTS, language=lang("fr"))) == "1"
    # A left-to-right source with a right-to-left translation (an invented Hebrew line D).
    hebrew_natural = french.model_copy(update={"natural": "נתראה מחר."})
    text = render_inline([hebrew_natural], STYLE, fonts=NO_FONTS, language=lang("fr"))
    assert encoding(text) == "-1"
    # Words stay in reading order with their colours: libass does the visual reordering.
    (cue,) = SAMPLE_CUES["Arabic"]
    (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("ar")))
    plain = re.sub(r"\{[^}]*\}", "", event.split("\\N")[0])
    assert plain == RLM + " ".join(cue.tokens)


RLM, LRM = "\u200f", "\u200e"


def _line_marks(event: str) -> list[str]:
    """The direction mark (or "") that starts each ``\\N`` line of ``event``."""
    lines = [re.sub(r"\{[^}]*\}", "", line) for line in event.split("\\N")]
    return [line[0] if line[:1] in (RLM, LRM) else "" for line in lines]


def test_inline_rtl_lines_start_with_a_direction_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #118 review: under Encoding -1 libass takes each line's direction from its first
    strong letter, so every line starts with an invisible mark of its own direction: U+200F
    for a right-to-left line A (even when its first token is Latin), U+200E for the Latin
    transliteration and glosses, and the natural line by its script. A left-to-right line A
    gets U+200E even when it opens with a Hebrew word. Scripts without right-to-left text get
    no marks. The marks never reach the font runs or the embedded subsets. Invented text."""
    for code in ("ar", "he"):
        (cue,) = load(f"{code}.json")[:1]
        (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang(code)))
        assert _line_marks(event) == [RLM, LRM, LRM, LRM][: 3 + bool(cue.translit)], code
        latin_first = cue.model_copy(update={"tokens": ["OK", *cue.tokens[1:]]})
        (event,) = events(render_inline([latin_first], STYLE, fonts=NO_FONTS, language=lang(code)))
        assert _line_marks(event)[0] == RLM, code
    (french,) = load("fr.json")[:1]
    (event,) = events(render_inline([french], STYLE, fonts=NO_FONTS, language=lang("fr")))
    assert _line_marks(event) == ["", "", ""]
    assert "\u200e" not in event and "\u200f" not in event
    hebrew_first = french.model_copy(
        update={"tokens": ["שלום", *french.tokens[1:]], "natural": "נתראה מחר."}
    )
    (event,) = events(render_inline([hebrew_first], STYLE, fonts=NO_FONTS, language=lang("fr")))
    assert _line_marks(event) == [LRM, LRM, RLM]
    (cue,) = load("he.json")[:1]
    resolver = FontResolver([FIXTURES / "fonts"], {})
    used: set[str] = set()
    subsets = resolver.subsets

    def spy(texts: Mapping[tuple[str, bool, bool], Iterable[str]]) -> list[tuple[str, bytes]]:
        used.update(c for text in texts.values() for c in text)
        return subsets(texts)

    monkeypatch.setattr(resolver, "subsets", spy)
    render_inline([cue], OutputStyleSettings(embed_fonts=True), fonts=resolver, language=lang("he"))
    assert used and not used & {RLM, LRM}


def test_inline_unspaced_scripts_follow_the_spacing_setting() -> None:
    cue = Cue.model_validate(
        {
            "index": 0,
            "startMs": 0,
            "endMs": 1000,
            "source": "今日は雨です",
            "tokens": ["今日", "は", "雨", "です"],
            "translit": ["kyō", "wa", "ame", "desu"],
            "lit": [["today", 0], ["rain", 2], ["is", 3]],
            "natural": "It's raining today.",
        }
    )
    spaced = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang("ja")))[0].split(
        "\\N"
    )
    tight_style = OutputStyleSettings(space_unspaced_scripts=False)
    tight = events(render_inline([cue], tight_style, fonts=NO_FONTS, language=lang("ja")))[0].split(
        "\\N"
    )
    plain = re.compile(r"\{[^}]*\}")
    assert plain.sub("", spaced[0]) == "今日 は 雨 です"
    assert plain.sub("", tight[0]) == "今日は雨です"
    assert plain.sub("", tight[1]) == "kyō wa ame desu"  # line B keeps its spaces
    assert spaced[0].startswith("{\\fnNoto Sans CJK JP}")


@pytest.mark.parametrize(
    ("text", "code", "family"),
    [
        pytest.param("Salut", "fr", "Arial", id="latin"),
        pytest.param("Привет", "ru", "Arial", id="cyrillic"),
        pytest.param("مرحبا", "ar", "Noto Naskh Arabic", id="arabic"),
        pytest.param("你好", "zh", "Noto Sans CJK SC", id="chinese"),
        pytest.param("一緒", "ja", "Noto Sans CJK JP", id="japanese-han"),
        pytest.param("안녕", "ko", "Noto Sans CJK KR", id="korean"),
        pytest.param("สวัสดี", "th", "Noto Sans Thai", id="thai"),
        pytest.param("नमस्ते", "hi", "Noto Sans Devanagari", id="devanagari"),
        pytest.param("?!", "fr", "Arial", id="no-letters"),
    ],
)
def test_line_a_font_follows_the_script(text: str, code: str, family: str) -> None:
    cue = Cue(index=0, start_ms=0, end_ms=1000, source=text, tokens=[text], lit=[], natural="x")
    (event,) = events(render_inline([cue], STYLE, fonts=NO_FONTS, language=lang(code)))
    line_a = event.split("\\N")[0]
    # Arial is the Learn style's font, so it needs no switch.
    expected = "" if family == "Arial" else "{\\fn" + family + "}"
    expected += "\u200f" if code == "ar" else ""  # right-to-left mark (issue #118)
    assert re.sub(r"\{\\c.*", "", line_a) == expected


def test_inline_style_sizes_and_flags_reach_the_tags() -> None:
    (cue,) = load("fr.json")[:1]
    style = OutputStyleSettings(
        gloss_size=30, natural_size=40, source_size=60, gloss_italic=False, source_bold=False
    )
    (event,) = events(render_inline([cue], style, fonts=NO_FONTS, language=lang("fr")))
    _, line_c, line_d = event.split("\\N")
    assert line_c.startswith("{\\fs30\\i0\\b0}") and line_c.endswith("{\\i0\\b0\\fs60}")
    assert line_d.startswith("{\\c&HFFFFFF&\\fs40\\b0}")


# --- fonts: overrides, fallback runs, [Fonts] (issue #49) ----------------------------------

OVERRIDES = FontResolver([], {"he": "Invented Serif", "Latin": "Invented Sans"})


def test_inline_golden_font_overrides(golden: Any) -> None:
    text = render_inline(load("he.json"), STYLE, fonts=OVERRIDES, language=lang("he"))
    golden.check(ass_file(text), "inline/he_abcd_override.ass")


@pytest.mark.parametrize(
    ("fixture", "code", "name"),
    [
        pytest.param("he.json", "he", "he_abcd_embedded.ass", id="rtl"),
        pytest.param("ja.json", "ja", "ja_abcd_embedded.ass", id="cjk"),
    ],
)
def test_inline_golden_embedded_fonts(golden: Any, fixture: str, code: str, name: str) -> None:
    style = OutputStyleSettings(embed_fonts=True)
    text = render_inline(
        load(fixture)[:2], style, fonts=FONTS, language=lang(code), title="Invented Title"
    )
    data = ass_file(text)
    assert len(data) < 50_000
    assert text.index("[Fonts]\nfontname: ") < text.index("[Events]")
    golden.check(data, f"inline/{name}")


def test_inline_overrides_reach_every_line() -> None:
    (cue,) = load("he.json")[:1]
    (event,) = events(render_inline([cue], STYLE, fonts=OVERRIDES, language=lang("he")))
    line_a, line_b, line_c, line_d = event.split("\\N")
    assert line_a.startswith("{\\fnInvented Serif}")
    assert "\\fnInvented Sans" in line_b  # the Latin transliteration: the script override
    assert "\\fn" not in line_c + line_d  # Latin too, so Invented Sans stays in effect


def test_inline_language_override_applies_to_latin_cues() -> None:
    fonts = FontResolver([], {"fr": "Invented Serif"})
    (cue,) = load("fr.json")[:1]
    (event,) = events(render_inline([cue], STYLE, fonts=fonts, language=lang("fr")))
    assert event.startswith("{\\fnInvented Serif}")
    # A language key covers its own script, so the Latin glosses and translation keep it.
    assert event.count("\\fn") == 1


def test_inline_language_override_covers_letterless_and_empty_lines() -> None:
    fonts = FontResolver([], {"fr": "Invented Serif"})
    digits = Cue(
        index=0,
        start_ms=0,
        end_ms=1000,
        source="42 !",
        tokens=["42", "!"],
        lit=[],
        natural="Forty-two!",
    )
    no_gloss = Cue(
        index=1, start_ms=1000, end_ms=2000, source="Salut", tokens=["Salut"], lit=[], natural="Hi"
    )
    first, second = events(
        render_inline([digits, no_gloss], STYLE, fonts=fonts, language=lang("fr"))
    )
    # Letterless text takes the cue language's script, so the language override applies.
    assert first.startswith("{\\fnInvented Serif}")
    # An empty gloss line keeps the override in effect instead of switching to Arial and back.
    assert second.count("\\fn") == 1


def test_inline_cue_without_glosses_has_no_gloss_line() -> None:
    """Issue #12: a cue flagged needs_gloss (empty lit, transliteration kept or left out) shows
    its source, transliteration and translation, with no empty styled line between them."""
    (cue,) = load("he.json")[:1]
    glossless = cue.model_copy(update={"lit": [], "flags": ["needs_gloss"]})
    bare = glossless.model_copy(update={"translit": None})
    with_translit, without = events(
        render_inline([glossless, bare], STYLE, fonts=NO_FONTS, language=lang("he"))
    )
    line_a, line_b, line_d = with_translit.split("\\N")
    assert line_b.startswith(f"{{\\fs{STYLE.translit_size}\\b0")
    assert line_d.startswith("{\\c") and line_d.endswith(cue.natural)
    assert f"\\fs{STYLE.gloss_size}" not in with_translit
    bare_a, bare_d = without.split("\\N")
    assert bare_a == line_a and bare_d.endswith(cue.natural)


def test_inline_names_the_fallback_font_per_run() -> None:
    (cue,) = load("he.json")[:1]  # Noto Sans Hebrew has no comma or full stop
    (event,) = events(render_inline([cue], STYLE, fonts=FONTS, language=lang("he")))
    line_a, line_b, _, _ = event.split("\\N")
    _, word_b, word_c = cue.tokens
    assert line_a.startswith("{\\fnNoto Sans Hebrew}")
    assert word_b[:-1] + "{\\fnNoto Sans},{\\fnNoto Sans Hebrew} {" in line_a
    assert line_a.endswith(word_c[:-1] + "{\\fnNoto Sans}.")
    assert "\\fnArial" in line_b  # back to the style font for the Latin transliteration


def test_inline_without_either_setting_matches_the_fontless_output() -> None:
    """Installed fonts change nothing for Latin cues, and [Fonts] needs embed_fonts."""
    cues = load("fr.json")
    assert render_inline(cues, STYLE, fonts=FONTS, language=lang("fr")) == render_inline(
        cues, STYLE, fonts=NO_FONTS, language=lang("fr")
    )
    hebrew = render_inline(load("he.json"), STYLE, fonts=FONTS, language=lang("he"))
    assert "[Fonts]" not in hebrew


def test_inline_embeds_only_installed_fonts() -> None:
    style = OutputStyleSettings(embed_fonts=True)
    # Arial, the style font, is not installed and so cannot be embedded: Latin lines take the
    # embedded Noto Sans instead, or libass would drop every event naming Arial.
    french = render_inline(load("fr.json"), style, fonts=FONTS, language=lang("fr"))
    assert "\\fnArial" not in french
    assert all(event.startswith("{\\fnNoto Sans}") for event in events(french))
    names = re.findall(r"^fontname: (.+)$", french, re.MULTILINE)
    assert names == ["NotoSans_0.ttf", "NotoSans_B0.ttf", "NotoSans_I0.ttf"]
    hebrew = render_inline(load("he.json")[:1], style, fonts=FONTS, language=lang("he"))
    assert "\\fnArial" not in hebrew
    names = re.findall(r"^fontname: (.+)$", hebrew, re.MULTILINE)
    assert names == [
        "NotoSansHebrew_B0.ttf",
        "NotoSans_0.ttf",
        "NotoSans_B0.ttf",
        "NotoSans_I0.ttf",
    ]


def test_inline_keeps_the_style_font_without_embedding_or_noto_sans(tmp_path: Path) -> None:
    """Without embed_fonts the player's own Arial is used, and with no Noto Sans installed
    there is nothing better to switch Latin lines to."""
    (cue,) = load("he.json")[:1]
    plain = render_inline([cue], STYLE, fonts=FONTS, language=lang("he"))
    shutil.copy(FIXTURES / "fonts" / "NotoSansHebrew-Bold.ttf", tmp_path)
    hebrew_only = FontResolver([tmp_path], {})
    embedded = OutputStyleSettings(embed_fonts=True)
    alone = render_inline([cue], embedded, fonts=hebrew_only, language=lang("he"))
    for text in (plain, alone):
        (event,) = events(text)
        _, line_b, line_c, line_d = event.split("\\N")
        assert "\\fnArial" in line_b  # the Latin transliteration switches back to Arial
        assert "Noto Sans" not in line_c + line_d  # and the glosses and translation keep it


@pytest.mark.parametrize(
    ("fs_type", "embedded"),
    [
        pytest.param(0x0000, True, id="installable"),
        pytest.param(0x0008, True, id="editable"),
        pytest.param(0x0002, False, id="restricted"),
        pytest.param(0x0100, False, id="no-subsetting"),
        pytest.param(0x0204, False, id="bitmap-only"),
    ],
)
def test_inline_never_embeds_fonts_whose_licence_forbids_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, fs_type: int, embedded: bool
) -> None:
    font = TTFont(FIXTURES / "fonts" / "NotoSansHebrew-Bold.ttf")
    font["OS/2"].fsType = fs_type
    font.save(tmp_path / "NotoSansHebrew-Bold.ttf")
    style = OutputStyleSettings(embed_fonts=True)
    resolver = FontResolver([tmp_path], {})
    with caplog.at_level(logging.WARNING, logger="parlarr.renderer.fonts"):
        text = render_inline(load("he.json")[:1], style, fonts=resolver, language=lang("he"))
    names = re.findall(r"^fontname: (.+)$", text, re.MULTILINE)
    assert names == (["NotoSansHebrew_B0.ttf"] if embedded else [])
    assert ("Noto Sans Hebrew" in caplog.text) is not embedded


# --- libass --------------------------------------------------------------------------------


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
async def test_libass_renders_inline_with_embedded_fonts_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """libass reads the inline [Fonts] section and draws every line, Latin ones included, from
    the embedded subsets with no font installed at all (spec lesson 8: needs an ffmpeg with
    libass)."""
    empty = tmp_path / "nofonts"
    empty.mkdir()
    conf = tmp_path / "fonts.conf"
    conf.write_text(
        f"<?xml version='1.0'?>\n<fontconfig><dir>{empty}</dir>"
        f"<cachedir>{tmp_path / 'cache'}</cachedir></fontconfig>\n"
    )
    monkeypatch.setenv("FONTCONFIG_FILE", str(conf))
    style = OutputStyleSettings(embed_fonts=True)
    for code, family in (
        ("he", "Noto Sans Hebrew"),
        ("ar", "Noto Naskh Arabic"),
        ("ja", "Noto Sans CJK JP"),
        ("fr", "Noto Sans"),
    ):
        (first,) = load(f"{code}.json")[:1]
        first = first.model_copy(update={"start_ms": 0, "end_ms": 5000, "translit": None})
        text = render_inline([first], style, fonts=FONTS, language=lang(code))
        assert f"\\fn{family}" in text and "[Fonts]" in text
        script = tmp_path / f"{code}.ass"
        script.write_text(text, "utf-8-sig")
        frame, log = await _gray_frame(script, empty, 1)
        assert sum(1 for p in frame if p != 0x40) > 300, code
        selected = [line for line in log.splitlines() if f"fontselect: ({family}," in line]
        assert selected and all("/" not in line.split("->")[1] for line in selected), log


RTL_PALETTE = ["#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#FF00FF", "#00FFFF"]
_CROP_TOP = 600  # the bottom-aligned cue block lies below this row


async def _rgb_rows(ass: Path, fonts_dir: Path) -> list[bytes]:
    """The rows below ``_CROP_TOP`` of a libass render (``ass`` filter, complex shaping, as
    players and the preview render) on the neutral grey, as RGB24."""
    result = await run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error"]
        + ["-f", "lavfi", "-i", "color=c=0x404040:s=1920x1080:d=5", "-ss", "1", "-vf"]
        + [f"format=rgb24,ass={ass}:fontsdir={fonts_dir}:shaping=complex,crop=1920:480:0:600"]
        + ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        timeout=60,
    )
    row = 1920 * 3
    return [result.stdout[i : i + row] for i in range(0, len(result.stdout), row)]


# Every channel of an RTL_PALETTE colour is 0x00 or 0xFF. Some ffmpeg builds (8.0 with libass
# 0.17.4) write the frame in limited range, so 0xFF arrives as about 0xEB and 0x00 as 0x10. Snap
# each channel within 40 of either end to that end and mark the rest (the grey background,
# anti-aliased edges) with 0x80, which no palette colour has.
_SNAP = bytes(0 if v <= 40 else 0xFF if v >= 215 else 0x80 for v in range(256))


def _token_centres(rows: list[bytes]) -> list[dict[int, float]]:
    """For every band of rows drawn in palette colours (line A, B, C from the top): the mean x
    of the pixels of each palette colour, keyed by palette index."""
    colours = {
        bytes(int(c[i : i + 2], 16) for i in (1, 3, 5)): n for n, c in enumerate(RTL_PALETTE)
    }
    bands: list[dict[int, list[int]]] = []
    previous = -2
    for y, row in enumerate(rows):
        snapped = row.translate(_SNAP)
        hits: dict[int, list[int]] = {}
        for x in range(1920):
            index = colours.get(snapped[3 * x : 3 * x + 3])
            if index is not None:
                hits.setdefault(index, []).append(x)
        if not hits:
            continue
        # Lines are at least 7 blank rows apart, even with the snapped anti-aliased edges;
        # marks above letters (hamza) sit at most 2 blank rows above them.
        if y > previous + 5:
            bands.append({})
        previous = y
        for index, xs in hits.items():
            bands[-1].setdefault(index, []).extend(xs)
    return [{i: sum(xs) / len(xs) for i, xs in band.items()} for band in bands]


async def _line_bands(tmp_path: Path, cue: Cue, code: str, lines: int) -> list[dict[int, float]]:
    """Token colour centres of the first ``lines`` lines (see ``_token_centres``) of ``cue``
    rendered inline by libass with the committed fonts."""
    cue = cue.model_copy(update={"start_ms": 0, "end_ms": 5000})
    text = render_inline(
        [cue], OutputStyleSettings(palette=RTL_PALETTE), fonts=FONTS, language=lang(code)
    )
    ass = tmp_path / f"{code}.ass"
    ass.write_text(text, "utf-8-sig")
    bands = _token_centres(await _rgb_rows(ass, FIXTURES / "fonts"))
    assert len(bands) >= lines, f"expected {lines} palette-coloured lines, found {len(bands)}"
    return bands[:lines]


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
@pytest.mark.parametrize(("script", "code"), [("Arabic", "ar"), ("Hebrew", "he")])
@pytest.mark.parametrize("latin_first", [False, True], ids=["rtl-first", "latin-first"])
async def test_libass_draws_rtl_line_a_right_to_left(
    tmp_path: Path, script: str, code: str, latin_first: bool
) -> None:
    """Issue #118: libass draws an Arabic or Hebrew line A from right to left, token 0 (the
    first colour) rightmost, while the Latin lines B and C stay left to right (each line is
    its own paragraph). The leading right-to-left mark keeps line A right to left when its
    first token is Latin (an invented "OK"). Invented sample cues only."""
    (cue,) = SAMPLE_CUES[script]
    if latin_first:
        cue = cue.model_copy(update={"tokens": ["OK", *cue.tokens[1:]]})
    line_a, line_b, line_c = await _line_bands(tmp_path, cue, code, 3)
    tokens = range(len(cue.tokens))
    assert sorted(line_a) == list(tokens), line_a
    assert [line_a[i] for i in tokens] == sorted(line_a.values(), reverse=True), line_a
    for latin in (line_b, line_c):  # transliteration and glosses, in token order
        assert [latin[i] for i in tokens] == sorted(latin.values()), latin


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
async def test_libass_draws_ltr_line_a_left_to_right_when_it_opens_in_hebrew(
    tmp_path: Path,
) -> None:
    """Issue #118 review: the Hebrew word sets Encoding -1 for the whole script, and the
    leading left-to-right mark keeps a French line A that opens with it left to right.
    Invented text."""
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=5000,
        source="שלום mon vieil ami.",
        tokens=["שלום", "mon", "vieil", "ami."],
        lit=[("hello", 0), ("my", 1), ("old", 2), ("friend.", 3)],
        natural="Hello, my old friend.",
    )
    line_a, line_c = await _line_bands(tmp_path, cue, "fr", 2)
    for line in (line_a, line_c):
        assert sorted(line) == [0, 1, 2, 3], line
        assert [line[i] for i in range(4)] == sorted(line.values()), line


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
@pytest.mark.parametrize(("script", "code"), [("Arabic", "ar"), ("Hebrew", "he")])
async def test_libass_direction_marks_draw_nothing(tmp_path: Path, script: str, code: str) -> None:
    """Issue #118 review: the direction marks are invisible and move no glyph. For a cue whose
    lines already open with a letter of their own direction, the frame with the marks is
    identical to the frame of the same script with the marks removed."""
    (cue,) = SAMPLE_CUES[script]
    cue = cue.model_copy(update={"start_ms": 0, "end_ms": 5000})
    text = render_inline(
        [cue], OutputStyleSettings(palette=RTL_PALETTE), fonts=FONTS, language=lang(code)
    )
    assert "\u200f" in text and "\u200e" in text
    marked, plain = tmp_path / "marked.ass", tmp_path / "plain.ass"
    marked.write_text(text, "utf-8-sig")
    plain.write_text(text.replace("\u200f", "").replace("\u200e", ""), "utf-8-sig")
    frame = await _rgb_rows(marked, FIXTURES / "fonts")
    assert frame == await _rgb_rows(plain, FIXTURES / "fonts")
