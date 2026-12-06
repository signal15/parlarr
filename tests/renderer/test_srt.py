import json
import re
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.models import Cue
from parlarr.renderer.srt import render_srt, srt_time

CUES = Path(__file__).parents[1] / "fixtures" / "cues"


def load(name: str) -> list[Cue]:
    return [Cue.model_validate(c) for c in json.loads((CUES / name).read_text("utf-8"))]


@pytest.mark.parametrize("name", ["fr", "he"])
def test_srt_golden(golden: Any, name: str) -> None:
    golden.check(render_srt(load(f"{name}.json")), f"srt/{name}.srt")


def test_srt_cue_has_three_lines_or_four_with_translit() -> None:
    fr, he = load("fr.json")[0], load("he.json")[0]
    assert render_srt([fr]).splitlines()[2:] == [
        "Salut Margaux, t'as vu mon vélo ?",
        "hi Margaux you have seen my bike",
        "Hi Margaux, have you seen my bike?",
    ]
    assert render_srt([he]).splitlines()[2:] == [
        "בוקר טוב, דני.",
        "boqer tov, Dani.",
        "morning good Dani",
        "Good morning, Dani.",
    ]


def test_srt_never_has_a_blank_line_inside_a_cue() -> None:
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=1000,
        source="Salut\n\nça va",
        tokens=["Salut", "ça", "va"],
        lit=[],
        natural="Hi\n how are you",
    )
    assert render_srt([cue]) == "1\n00:00:00,000 --> 00:00:01,000\nSalut ça va\nHi how are you\n"


def test_srt_text_cannot_carry_markup() -> None:
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=1000,
        source='{\\an8}<font color="#ff0000" size="90">Salut</font> <b>a\\Nb</b>',
        tokens=["Salut"],
        lit=[],
        natural="<i>Hi</i>\x00 {\\pos(1,1)}there",
    )
    text = render_srt([cue])
    assert "{\\" not in text and "{" not in text
    assert re.search(r"</?[A-Za-z]", text) is None
    assert "\\N" not in text and "\x00" not in text
    assert text.splitlines()[2] == (
        '(\\\u2060an8)<\u2060font color="#ff0000" size="90">Salut<\u2060/font> '
        "<\u2060b>a\\\u2060Nb<\u2060/b>"
    )


def test_srt_time() -> None:
    assert srt_time(3_723_004) == "01:02:03,004"
