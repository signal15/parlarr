import pytest
from pydantic import ValidationError

from parlarr.renderer.style import (
    PRESETS,
    adjacent_min_distance,
    ciede2000,
    contrast_ratio,
    simulate_cvd,
    srgb_to_lab,
    token_color,
)
from parlarr.settings.sections import output_style
from parlarr.settings.sections.output_style import DEFAULT_PALETTE, OutputStyleSettings

# Sharma, Wu and Dalal (2005), "The CIEDE2000 color-difference formula", Table 1 (selected pairs).
SHARMA = [
    ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
    ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
    ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0),
    ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
    ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0011), 7.2195),
    ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492),
    ((50.0, 2.5, 0.0), (50.0, 3.2592, 0.335), 1.0),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((22.7233, 20.0904, -46.694), (23.0331, 14.973, -42.5619), 2.0373),
    ((90.8027, -2.0831, 1.441), (91.1528, -1.6435, 0.0447), 1.4441),
    ((2.0776, 0.0795, -1.135), (0.9033, -0.0636, -0.5514), 0.9082),
]


@pytest.mark.parametrize(("lab1", "lab2", "expected"), SHARMA)
def test_ciede2000_matches_sharma_reference_data(
    lab1: tuple[float, float, float], lab2: tuple[float, float, float], expected: float
) -> None:
    assert ciede2000(lab1, lab2) == pytest.approx(expected, abs=1e-4)
    assert ciede2000(lab2, lab1) == pytest.approx(expected, abs=1e-4)


def test_srgb_to_lab_reference_points() -> None:
    assert srgb_to_lab("#FFFFFF") == pytest.approx((100.0, 0.0, 0.0), abs=0.01)
    assert srgb_to_lab("#000000") == pytest.approx((0.0, 0.0, 0.0), abs=0.01)
    assert srgb_to_lab("#FF0000") == pytest.approx((53.24, 80.09, 67.20), abs=0.05)


def test_simulate_cvd() -> None:
    # Achromatic colours are unchanged; red and green collapse for protan and deutan viewers.
    for kind in ("protan", "deutan", "tritan"):
        assert simulate_cvd("#FFFFFF", kind) == "#FFFFFF"
        assert simulate_cvd("#000000", kind) == "#000000"
    red, green = "#E02020", "#20A020"
    assert ciede2000(srgb_to_lab(red), srgb_to_lab(green)) > 60
    for kind in ("protan", "deutan"):
        seen = [srgb_to_lab(simulate_cvd(c, kind)) for c in (red, green)]
        assert ciede2000(*seen) < 25


def test_contrast_ratio_wcag() -> None:
    assert contrast_ratio("#FFFFFF", "#000000") == pytest.approx(21.0)
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert contrast_ratio("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)


def test_adjacent_min_distance_includes_wrap_around() -> None:
    colours = ["#FF0000", "#00FF00", "#FF0000"]
    assert adjacent_min_distance(colours) == 0.0  # the last and first entry are neighbours


def test_token_color_cycles() -> None:
    palette = ["#111111", "#222222"]
    assert [token_color(palette, i) for i in range(5)] == ["#111111", "#222222"] * 2 + ["#111111"]


def test_presets_hold_only_the_default() -> None:
    # The prototype palette is not shipped, not even as a preset (brief D13).
    assert [(p.id, p.colors, p.colorblind_safe) for p in PRESETS] == [
        ("parlarr", DEFAULT_PALETTE, True)
    ]


def test_output_style_section_constants_and_defaults() -> None:
    assert (output_style.NAME, output_style.TAB, output_style.ORDER) == (
        "output_style",
        "output_style",
        10,
    )
    assert output_style.MODEL is OutputStyleSettings
    s = OutputStyleSettings()
    assert s.layout == "inline"
    assert s.palette == list(DEFAULT_PALETTE)
    assert (s.source_size, s.translit_size, s.gloss_size, s.natural_size) == (58, 40, 42, 46)
    assert (s.natural_color, s.outline_color, s.outline, s.shadow) == (
        "#FFFFFF",
        "#000000",
        3.5,
        1.5,
    )
    assert (s.source_bold, s.gloss_italic, s.backing_box, s.backing_opacity) == (
        True,
        True,
        False,
        0.6,
    )
    assert (s.margin_v, s.margin_h, s.max_width_pct, s.space_unspaced_scripts) == (50, 80, 90, True)


def test_output_style_schema_is_camel_case_with_palette_widget() -> None:
    schema = OutputStyleSettings.model_json_schema(by_alias=True)
    assert schema["properties"]["palette"]["x-widget"] == "palette"
    assert {"spaceUnspacedScripts", "maxWidthPct", "naturalColor"} <= set(schema["properties"])
    s = OutputStyleSettings.model_validate({"sourceSize": 60, "removedField": 1})
    assert s.source_size == 60


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"palette": ["#FFFFFF"]}, id="one-colour"),
        pytest.param({"palette": ["#FFFFFF"] * 17}, id="seventeen-colours"),
        pytest.param({"palette": ["#FFF", "#000"]}, id="short-hex"),
        pytest.param({"naturalColor": "white"}, id="named-colour"),
        pytest.param({"layout": "stacked"}, id="unknown-layout"),
        pytest.param({"backingOpacity": 1.5}, id="opacity"),
        pytest.param({"maxWidthPct": 40}, id="width"),
    ],
)
def test_output_style_rejects_invalid_values(update: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        OutputStyleSettings.model_validate(update)
