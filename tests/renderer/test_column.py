import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.ffmpeg import run
from parlarr.core.languages import Language, get_language
from parlarr.core.models import Cue
from parlarr.renderer.column import BOX_PADDING, render_column
from parlarr.renderer.fonts import FontResolver
from parlarr.renderer.style import token_color
from parlarr.settings.sections.output_style import OutputStyleSettings

FIXTURES = Path(__file__).parents[1] / "fixtures"
FONTS = FontResolver([FIXTURES / "fonts"], {})
STYLE = OutputStyleSettings()

EVENT = re.compile(r"^Dialogue: (\d),([^,]*),([^,]*),Learn,,0,0,0,,\{([^}]*)\}(.*)$")
TAGS = re.compile(
    r"^\\an2\\pos\((?P<x>\d+),(?P<y>\d+)\)\\q2\\fn(?P<family>[^\\]+)\\fs(?P<size>\d+)"
    r"\\b(?P<bold>[01])\\i(?P<italic>[01])\\c&H(?P<bgr>[0-9A-F]{6})&$"
)


@dataclass(frozen=True)
class Event:
    layer: int
    start: str
    tags: str
    text: str  # without override blocks and direction marks (both draw nothing)
    raw: str  # after the first override block

    @property
    def fields(self) -> dict[str, str]:
        match = TAGS.match(self.tags)
        assert match, self.tags
        return match.groupdict()

    @property
    def x(self) -> int:
        return int(self.fields["x"])

    @property
    def y(self) -> int:
        return int(self.fields["y"])

    @property
    def size(self) -> int:
        return int(self.fields["size"])


def lang(code: str) -> Language:
    language = get_language(code)
    assert language is not None
    return language


def load(name: str) -> list[Cue]:
    data = json.loads((FIXTURES / "cues" / name).read_text("utf-8"))
    return [Cue.model_validate(c) for c in data]


def cue(tokens: list[str], lit: list[Any], natural: str = "x", **extra: Any) -> Cue:
    return Cue.model_validate(
        {"index": 0, "startMs": 0, "endMs": 2000, "source": " ".join(tokens), "tokens": tokens}
        | {"lit": lit, "natural": natural}
        | extra
    )


def render(cues: list[Cue], style: OutputStyleSettings = STYLE, code: str = "fr") -> str:
    return render_column(cues, style, language=lang(code), fonts=FONTS)


def events(text: str) -> list[Event]:
    out = []
    for line in text.splitlines():
        if match := EVENT.match(line):
            layer, start, _, tags, raw = match.groups()
            plain = re.sub(r"\{[^}]*\}|[\u200e\u200f]", "", raw)
            out.append(Event(int(layer), start, tags, plain, raw))
    return out


def lines(text: str, style: OutputStyleSettings = STYLE) -> dict[int, list[Event]]:
    """Text events grouped by font size (source, translit, gloss, natural sizes differ)."""
    grouped: dict[int, list[Event]] = {}
    for event in events(text):
        if event.layer == 1:
            grouped.setdefault(event.size, []).append(event)
    return grouped


def bgr(rgb: str) -> str:
    return rgb[5:7] + rgb[3:5] + rgb[1:3]


def ass_file(text: str) -> bytes:
    return text.encode("utf-8-sig")


# --- golden snapshots (invented corpus text and the committed OFL test fonts only) ----------


@pytest.mark.parametrize(
    ("fixture", "code", "translit", "options", "name"),
    [
        pytest.param("fr.json", "fr", False, {}, "fr_acd.ass", id="ltr"),
        pytest.param(
            "fr.json",
            "fr",
            False,
            {"backing_box": True, "max_width_pct": 50},
            "fr_acd_box_wrap.ass",
            id="ltr-box-wrap",
        ),
        pytest.param("he.json", "he", True, {}, "he_abcd.ass", id="hebrew-b"),
        pytest.param("he.json", "he", False, {}, "he_acd.ass", id="hebrew"),
        pytest.param("ar.json", "ar", True, {}, "ar_abcd.ass", id="arabic-b"),
        pytest.param("ar.json", "ar", False, {}, "ar_acd.ass", id="arabic"),
        pytest.param("ja.json", "ja", True, {}, "ja_abcd.ass", id="cjk-b"),
        pytest.param("ja.json", "ja", False, {}, "ja_acd.ass", id="cjk"),
    ],
)
def test_column_golden(
    golden: Any, fixture: str, code: str, translit: bool, options: dict[str, Any], name: str
) -> None:
    cues = load(fixture)
    if not translit:
        cues = [c.model_copy(update={"translit": None}) for c in cues]
    text = render(cues, OutputStyleSettings(**options), code)
    golden.check(ass_file(text), f"column/{name}")


@pytest.mark.parametrize(
    ("fixture", "code", "name"),
    [
        pytest.param("fr.json", "fr", "fr_acd_embedded.ass", id="ltr"),
        pytest.param("he.json", "he", "he_abcd_embedded.ass", id="rtl"),
    ],
)
def test_column_golden_embedded_fonts(golden: Any, fixture: str, code: str, name: str) -> None:
    style = OutputStyleSettings(embed_fonts=True)
    text = render_column(
        load(fixture)[:2], style, language=lang(code), fonts=FONTS, title="Invented Title"
    )
    data = ass_file(text)
    assert len(data) < 50_000
    golden.check(data, f"column/{name}")


# --- alignment ---------------------------------------------------------------------------


def test_lesson6_column_gloss_under_its_token() -> None:
    """Spec lesson 6: every gloss sits under the token it points at, one-to-many ("t'as" ->
    "you have") and many-to-one ("ne ... pas" -> "not", pointing at "ne") alike."""
    tokens = ["Je", "ne", "sais", "pas", "si", "t'as", "faim."]
    lit = [
        ["I", 0],
        ["not", 1],  # many-to-one: "ne ... pas" -> "not"
        ["know", 2],
        ["if", 4],
        ["you", 5],  # one-to-many: "t'as" -> "you have"
        ["are", 6],
        ["have", 5],
        ["hungry", 6],
    ]
    text = render([cue(tokens, lit, translit=[t.lower() for t in tokens])])
    by_size = lines(text)
    sources = by_size[STYLE.source_size]
    assert [e.text for e in sources] == tokens
    glosses = {e.x: e for e in by_size[STYLE.gloss_size]}
    translits = {e.x: e for e in by_size[STYLE.translit_size]}
    expected = {0: "I", 1: "not", 2: "know", 4: "if", 5: "you have", 6: "are hungry"}
    for index, source in enumerate(sources):
        colour = bgr(token_color(STYLE.palette, index))
        assert source.fields["bgr"] == colour
        assert translits[source.x].text == tokens[index].lower()
        assert translits[source.x].fields["bgr"] == colour
        assert source.y < translits[source.x].y
        if index not in expected:  # "pas" has no gloss of its own
            assert source.x not in glosses
            continue
        gloss = glosses[source.x]
        assert gloss.text == expected[index]  # glosses joined in lit order
        assert gloss.fields["bgr"] == colour
        assert gloss.y == translits[source.x].y + STYLE.gloss_size
    assert len(glosses) == len(expected)


def test_lines_stack_with_their_sizes() -> None:
    style = OutputStyleSettings(source_size=60, translit_size=30, gloss_size=36, natural_size=44)
    (first,) = load("he.json")[:1]
    by_size = lines(render([first], style, "he"), style)
    (natural,) = by_size[44]
    assert natural.y == 1080 - style.margin_v and natural.x == 960
    for source in by_size[60]:
        translit = next(e for e in by_size[30] if e.x == source.x)
        gloss = next(e for e in by_size[36] if e.x == source.x)
        assert (translit.y - source.y, gloss.y - translit.y) == (30, 36)
        assert gloss.y == natural.y - 44  # line C sits right above line D
        assert source.fields["bold"] == "1" and gloss.fields["italic"] == "1"
        assert translit.fields["bold"] == translit.fields["italic"] == "0"
        assert natural.fields["bgr"] == "FFFFFF"


def test_cue_without_glosses_has_no_gloss_line() -> None:
    """Issue #12: a cue flagged needs_gloss (empty lit) shows its source and transliteration
    right above the translation: no gloss events and no empty gloss row."""
    style = OutputStyleSettings(source_size=60, translit_size=30, gloss_size=36, natural_size=44)
    (first,) = load("he.json")[:1]
    glossless = first.model_copy(update={"lit": [], "flags": ["needs_gloss"]})
    by_size = lines(render([glossless], style, "he"), style)
    assert 36 not in by_size
    (natural,) = by_size[44]
    assert {e.y for e in by_size[30]} == {natural.y - 44}  # line B sits right above line D
    assert len(by_size[60]) == len(first.tokens)
    bare = lines(render([glossless.model_copy(update={"translit": None})], style, "he"), style)
    assert sorted(bare) == [44, 60] and {e.y for e in bare[60]} == {natural.y - 44}


def test_column_width_is_the_widest_line_plus_the_gap() -> None:
    tokens = ["a", "b"]
    lit = [["a very long gloss", 0], ["b", 1]]
    narrow = lines(render([cue(tokens, lit)]))[STYLE.source_size]
    wide = lines(render([cue(tokens, lit)], OutputStyleSettings(column_gap_px=100)))
    wide_sources = wide[STYLE.source_size]
    gloss_width = FONTS.measure("a very long gloss", "Noto Sans", STYLE.gloss_size, italic=True)
    b_width = FONTS.measure("b", "Noto Sans", STYLE.source_size, bold=True)
    assert narrow[1].x - narrow[0].x == pytest.approx(gloss_width / 2 + 28 + b_width / 2, abs=1)
    assert (wide_sources[1].x - wide_sources[0].x) - (narrow[1].x - narrow[0].x) == pytest.approx(
        72, abs=1
    )


def test_rtl_cues_start_at_the_right_edge() -> None:
    """Acceptance 3: right-to-left languages place the first token at the right edge and go
    leftwards, mirroring the left-to-right layout of the same columns."""
    for code, fixture in (("he", "he.json"), ("ar", "ar.json")):
        for one in load(fixture):
            rtl = lines(render([one], code=code))[STYLE.source_size]
            ltr = lines(render([one], code="fr"))[STYLE.source_size]  # same fonts, LTR order
            assert [e.text for e in rtl] == [e.text for e in ltr] == one.tokens
            xs = [e.x for e in rtl]
            assert xs == sorted(xs, reverse=True)
            assert all(abs(r.x - (1920 - left.x)) <= 1 for r, left in zip(rtl, ltr, strict=True))


def test_rtl_text_lets_libass_detect_the_direction_of_each_event() -> None:
    """Issue #118: with right-to-left text the style's Encoding is -1, so a token's trailing
    punctuation and a right-to-left natural line sit on the correct side; left-to-right
    scripts keep the prototype's 1."""

    def encoding(text: str) -> str:
        return next(ln for ln in text.splitlines() if ln.startswith("Style: ")).rsplit(",", 1)[1]

    assert encoding(render(load("he.json")[:1], code="he")) == "-1"
    assert encoding(render(load("ar.json")[:1], code="ar")) == "-1"
    assert encoding(render(load("fr.json")[:1])) == "1"
    assert encoding(render([cue(["Salut"], [["hi", 0]], natural="שלום")])) == "-1"


def test_rtl_scripts_start_every_line_with_a_direction_mark() -> None:
    """Issue #118 review: under Encoding -1 libass takes each line's direction from its first
    strong letter, so every event line starts with an invisible mark: U+200F for a token of a
    right-to-left language (even a Latin one, so its punctuation sits on its reading side),
    U+200E for Latin transliterations and glosses, and every wrapped line of the natural
    translation by its script. Scripts without right-to-left text get no marks. Invented
    text."""
    rlm, lrm = "\u200f", "\u200e"

    def first_marks(group: list[Event]) -> set[str]:
        parts = [part for e in group for part in e.raw.split("\\N")]
        return {re.sub(r"\{[^}]*\}", "", part)[:1] for part in parts}

    (hebrew,) = load("he.json")[:1]
    hebrew = hebrew.model_copy(update={"tokens": ["OK,", *hebrew.tokens[1:]]})
    grouped = lines(render([hebrew], code="he"))
    assert first_marks(grouped[STYLE.source_size]) == {rlm}
    assert first_marks(grouped[STYLE.translit_size] + grouped[STYLE.gloss_size]) == {lrm}
    assert first_marks(grouped[STYLE.natural_size]) == {lrm}
    narrow = STYLE.model_copy(update={"max_width_pct": 20})
    french = cue(["שלום", "Salut"], [["hi", 1]], natural="נתראה מחר ליד התחנה הישנה.")
    grouped = lines(render([french], narrow), narrow)
    assert first_marks(grouped[STYLE.source_size]) == {lrm}
    assert "\\N" in grouped[STYLE.natural_size][0].raw  # wrapped
    assert first_marks(grouped[STYLE.natural_size]) == {rlm}
    plain = render(load("fr.json"))
    assert rlm not in plain and lrm not in plain


def test_rtl_tokens_name_the_fallback_font_for_punctuation() -> None:
    (first,) = load("he.json")[:1]  # "בוקר טוב, דני."
    raw = [e.raw for e in lines(render([first], code="he"))[STYLE.source_size]]
    # Each token starts with U+200F RIGHT-TO-LEFT MARK (its punctuation sits on the left).
    assert raw == ["\u200fבוקר", "\u200fטוב{\\fnNoto Sans},", "\u200fדני{\\fnNoto Sans}."]


# --- wrapping ----------------------------------------------------------------------------

# Every token of the invented French cues: one cue far wider than the screen.
LONG = [token for c in load("fr.json") for token in c.tokens]


def column_widths(text: str) -> dict[Event, float]:
    """Line A event -> widest measured line of its column (events come column by column)."""
    widths: dict[Event, float] = {}
    source = None
    for event in events(text):
        if event.layer != 1 or event.size == STYLE.natural_size:
            continue
        if event.size == STYLE.source_size:
            source = event
        assert source is not None and event.x == source.x
        f = event.fields
        width = FONTS.measure(
            event.text, f["family"], event.size, bold=f["bold"] == "1", italic=f["italic"] == "1"
        )
        widths[source] = max(widths.get(source, 0), width)
    return widths


@pytest.mark.parametrize(
    ("options", "max_width"),
    [
        pytest.param({"max_width_pct": 50}, 960, id="50pct"),
        pytest.param({"max_width_pct": 70}, 1344, id="70pct"),
        pytest.param({"max_width_pct": 90}, 1728, id="90pct"),
        pytest.param({"max_width_pct": 90, "margin_h": 400}, 1120, id="margins"),
    ],
)
def test_long_cues_wrap_into_rows_within_the_max_width(
    options: dict[str, Any], max_width: int
) -> None:
    """Acceptance 4: long cues wrap into several rows, none wider than the maximum width."""
    style = OutputStyleSettings(**options)
    long_cue = cue(LONG, [[w.lower(), i] for i, w in enumerate(LONG)])
    text = render([long_cue], style)
    widths = column_widths(text)
    sources = lines(text)[STYLE.source_size]
    assert [e.text for e in sources] == LONG
    rows: dict[int, list[Event]] = {}
    for event in sources:
        rows.setdefault(event.y, []).append(event)
    assert len(rows) >= 2
    ys = sorted(rows)
    assert [e.text for y in ys for e in rows[y]] == LONG  # reading order: top row first
    for y in ys:
        row = rows[y]
        left = row[0].x - widths[row[0]] / 2
        right = row[-1].x + widths[row[-1]] / 2
        assert right - left <= max_width + 1
        assert abs((left - 0) - (1920 - right)) <= 2  # centred
    for upper, lower in itertools.pairwise(ys):
        assert lower - upper == STYLE.source_size + STYLE.gloss_size + STYLE.row_gap_px
    for y, following in itertools.pairwise(ys):  # greedy: the next column did not fit
        row, nxt = rows[y], rows[following][0]
        width = (row[-1].x + widths[row[-1]] / 2) - (row[0].x - widths[row[0]] / 2)
        assert width + STYLE.column_gap_px + widths[nxt] > max_width - 1


def test_row_gap_setting_spaces_the_rows() -> None:
    long_cue = cue(LONG, [[w.lower(), i] for i, w in enumerate(LONG)])
    tight = sorted({e.y for e in lines(render([long_cue]))[STYLE.source_size]})
    loose_style = OutputStyleSettings(row_gap_px=40)
    loose = sorted({e.y for e in lines(render([long_cue], loose_style))[STYLE.source_size]})
    assert tight[1] - tight[0] + 28 == loose[1] - loose[0]


def test_a_column_wider_than_the_limit_gets_its_own_row() -> None:
    tokens = ["a", "Anticonstitutionnellementissimementextraordinairement", "b"]
    text = render([cue(tokens, [])], OutputStyleSettings(max_width_pct=50))
    assert len({e.y for e in lines(text)[STYLE.source_size]}) == 3


def test_natural_line_wraps_and_rows_sit_above_it() -> None:
    natural = " ".join(["Somebody left the little blue bike outside the bakery again"] * 3)
    style = OutputStyleSettings(max_width_pct=50)
    text = render([cue(["Salut", "toi"], [["hi", 0], ["you", 1]], natural)], style)
    (event,) = lines(text)[STYLE.natural_size]
    parts = event.raw.split("\\N")
    assert len(parts) >= 3
    plain = [re.sub(r"\{[^}]*\}", "", p) for p in parts]
    assert " ".join(plain) == natural
    for part in plain:
        assert FONTS.measure(part, "Noto Sans", STYLE.natural_size) <= 960
    gloss_y = {e.y for e in lines(text)[STYLE.gloss_size]}
    assert gloss_y == {1080 - STYLE.margin_v - STYLE.natural_size * len(parts)}


def test_unspaced_natural_line_breaks_between_characters() -> None:
    natural = "今日は雨が降っています" * 8
    text = render([cue(["今日"], [["today", 0]], natural)], code="ja")
    (event,) = lines(text)[STYLE.natural_size]
    parts = [re.sub(r"\{[^}]*\}", "", p) for p in event.raw.split("\\N")]
    assert len(parts) >= 2 and "".join(parts) == natural
    for part in parts:
        assert FONTS.measure(part, "Noto Sans CJK JP", STYLE.natural_size) <= 1728


def block_ranges(text: str) -> dict[str, tuple[int, int]]:
    """(top, bottom) of everything each cue draws, keyed by its start time."""
    ranges: dict[str, tuple[int, int]] = {}
    for event in events(text):
        if event.layer == 0:
            pos = re.search(r"\\pos\(-?\d+,(-?\d+)\)", event.tags)
            height = re.fullmatch(r"m 0 0 l \d+ 0 \d+ (\d+) 0 \d+", event.raw)
            assert pos and height, event
            top, bottom = int(pos[1]), int(pos[1]) + int(height[1])
        else:
            top, bottom = event.y - event.size, event.y
        low, high = ranges.get(event.start, (top, bottom))
        ranges[event.start] = (min(low, top), max(high, bottom))
    return ranges


@pytest.mark.parametrize("box", [False, True])
def test_overlapping_cues_stack_instead_of_covering_each_other(box: bool) -> None:
    style = OutputStyleSettings(backing_box=box)
    words = cue(["Salut", "toi"], [["hi", 0], ["you", 1]], "Hi you")
    first = words.model_copy(update={"start_ms": 0, "end_ms": 3000})
    second = words.model_copy(update={"index": 1, "start_ms": 1000, "end_ms": 4000})
    third = words.model_copy(update={"index": 2, "start_ms": 2000, "end_ms": 2500})
    later = words.model_copy(update={"index": 3, "start_ms": 5000, "end_ms": 6000})
    ranges = block_ranges(render([first, second, third, later], style))
    assert len(ranges) == 4
    stacked = [ranges[s] for s in ("0:00:00.00", "0:00:01.00", "0:00:02.00")]
    for (top, _), (_, bottom) in itertools.pairwise(stacked):
        assert bottom + STYLE.row_gap_px <= top  # each later cue sits above the earlier ones
    assert ranges["0:00:05.00"] == ranges["0:00:00.00"]  # nothing visible: back at the bottom


# --- backing box, header, escaping -------------------------------------------------------


def test_backing_box_is_a_drawing_behind_the_text() -> None:
    style = OutputStyleSettings(backing_box=True, backing_opacity=0.6, max_width_pct=50)
    long_cue = cue(LONG[:12], [[w, i] for i, w in enumerate(LONG[:12])], "Invented natural.")
    text = render([long_cue], style)
    header = text.split("[Events]")[0]
    assert ",1,3.5,1.5,2," in header  # BorderStyle 1: the box is drawn per cue, not per line
    box, *rest = events(text)
    match = re.match(
        r"\\an7\\pos\((\d+),(\d+)\)\\fnNoto Sans\\p1\\bord0\\shad0\\c&H000000&"
        r"\\1a&H66&$",
        box.tags,
    )
    assert box.layer == 0 and match, box.tags
    left, top = int(match[1]), int(match[2])
    width, height = map(int, re.fullmatch(r"m 0 0 l (\d+) 0 \1 (\d+) 0 \2", box.raw).groups())
    assert left + width / 2 == 960 and top + height == 1080 - style.margin_v + BOX_PADDING
    widths = column_widths(text)
    assert all(e.layer == 1 for e in rest)
    for source, column_width in widths.items():
        assert left + BOX_PADDING <= source.x - column_width / 2 + 1
        assert source.x + column_width / 2 <= left + width - BOX_PADDING + 1
        assert top + BOX_PADDING <= source.y - source.size
    no_box = events(render([long_cue]))
    assert all(e.layer == 1 for e in no_box) and "\\p1" not in render([long_cue])


# Noto Sans CJK has a backslash but no U+2060 WORD JOINER (Noto Sans has both): the escaped
# backslash and its joiner must stay in one font run. The RTL fonts lack both characters, so
# their backslashes switch to Noto Sans together with the joiner.
@pytest.mark.parametrize(
    ("code", "word", "family"),
    [
        ("fr", "Salut", "Noto Sans"),
        ("ja", "今日中", "Noto Sans CJK JP"),
        ("he", "שלום", "Noto Sans Hebrew"),
        ("ar", "سلام", "Noto Naskh Arabic"),
    ],
)
def test_column_text_cannot_inject_override_tags(code: str, word: str, family: str) -> None:
    hostile = cue(
        ["{\\pos(1,1)\\c&H0000FF&}" + word * 3, word + "\\N" + word, "}{", word + "\\h" + word],
        [["{\\fs200}hi", 0], ["\\N", 1], ["}", 2], ["\\h", 3]],
        word + " {\\alpha&HFF&} \\N " + word + " }",
        translit=["{\\i1}sa", "\\N", "{", "\\h"],
    )
    text = render([hostile], OutputStyleSettings(backing_box=True), code)
    texts = [e for e in events(text) if e.layer == 1]
    assert any(e.fields["family"] == family for e in texts)
    for event in texts:
        assert TAGS.match(event.tags), event.tags
        rest = re.findall(r"\{([^}]*)\}", event.raw)
        assert all(re.fullmatch(r"\\fn[^\\]+", block) for block in rest), rest
        # Escaped backslashes carry a word joiner, so no "\N", "\h" or tag survives, and no
        # font switch falls between a backslash and its joiner.
        assert "\\{" not in event.raw, event.raw
        assert re.search(r"\\(?!\u2060|fn)", event.raw) is None, event.raw
    assert re.search(r"[\x00-\x09\x0b-\x1f\x7f]", text) is None


def test_control_characters_never_reach_the_file() -> None:
    nul = cue(["Sa\x00lut", "toi\x1b"], [["h\x00i", 0], ["you\x85", 1]], "Hi\x00 you")
    text = render([nul, nul.model_copy(update={"index": 1, "translit": ["a\x00", "b"]})])
    assert re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", text) is None
    assert "Sa lut" in text


def test_column_output_is_deterministic_and_keeps_the_title() -> None:
    cues = load("fr.json")
    style = OutputStyleSettings(embed_fonts=True, backing_box=True)
    first = render_column(cues, style, language=lang("fr"), fonts=FONTS, title="Invented")
    again = render_column(
        cues,
        style,
        language=lang("fr"),
        fonts=FontResolver([FIXTURES / "fonts"], {}),
        title="Invented",
    )
    assert first == again
    assert "Title: Invented\n" in first and "[Fonts]\nfontname: NotoSans_0.ttf\n" in first
    assert first.index("[Fonts]") < first.index("[Events]")
    assert "[Fonts]" not in render(cues)


def test_font_overrides_reach_the_tags() -> None:
    resolver = FontResolver([FIXTURES / "fonts"], {"he": "Invented Serif", "Latin": "Noto Sans"})
    (first,) = load("he.json")[:1]
    text = render_column([first], STYLE, language=lang("he"), fonts=resolver)
    families = {e.fields["family"] for e in lines(text)[STYLE.source_size]}
    assert families == {"Invented Serif"}  # not installed: kept, measured with Noto Sans


def test_render_without_fonts_says_which_font_is_missing(tmp_path: Path) -> None:
    with pytest.raises(LookupError, match="Noto Sans"):
        render_column(
            load("fr.json"), STYLE, language=lang("fr"), fonts=FontResolver([tmp_path], {})
        )


# --- libass ------------------------------------------------------------------------------


async def _gray_frame(ass: Path, fonts_dir: Path, at: float) -> tuple[bytes, str]:
    result = await run(
        ["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "color=c=0x404040:s=1920x1080:d=5"]
        + ["-ss", str(at), "-vf", f"subtitles=filename={ass}:fontsdir={fonts_dir}"]
        + ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        timeout=60,
    )
    return result.stdout, result.stderr.decode(errors="replace")


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
async def test_libass_renders_embedded_fonts_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 5: the [Fonts] section is valid and libass draws every embedded font with no
    font installed at all (lesson 8: this needs an ffmpeg with libass)."""
    empty = tmp_path / "nofonts"
    empty.mkdir()
    conf = tmp_path / "fonts.conf"
    conf.write_text(
        f"<?xml version='1.0'?>\n<fontconfig><dir>{empty}</dir>"
        f"<cachedir>{tmp_path / 'cache'}</cachedir></fontconfig>\n"
    )
    monkeypatch.setenv("FONTCONFIG_FILE", str(conf))
    style = OutputStyleSettings(embed_fonts=True, backing_box=True)
    for code in ("fr", "he", "ar", "ja"):
        (first,) = load(f"{code}.json")[:1]
        first = first.model_copy(update={"start_ms": 0, "end_ms": 5000})
        text = render_column([first], style, language=lang(code), fonts=FONTS)
        header, body = text.split("[Events]\n")
        script = tmp_path / f"{code}.ass"
        script.write_text(text, "utf-8-sig")
        frame, log = await _gray_frame(script, empty, 1)
        assert sum(1 for p in frame if p < 0x30) > 10_000, code  # the translucent box
        families = {e.fields["family"] for e in events(text) if e.layer == 1}
        for family in families:
            # Only this font's events: each embedded subset must draw on its own.
            mine = [line for line in body.splitlines()[1:] if f"\\fn{family}\\fs" in line]
            script = tmp_path / f"{code}-{family}.ass"
            script.write_text(
                header + "[Events]\n" + body.splitlines()[0] + "\n" + "\n".join(mine) + "\n",
                "utf-8-sig",
            )
            frame, log = await _gray_frame(script, empty, 1)
            assert sum(1 for p in frame if p != 0x40) > 300, (code, family)
            selected = [line for line in log.splitlines() if f"fontselect: ({family}," in line]
            assert selected and all("/" not in line.split("->")[1] for line in selected), log
