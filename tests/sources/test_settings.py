import pytest
from pydantic import ValidationError

from parlarr.settings.sections import sources as section
from parlarr.settings.sections.sources import (
    OcrConfig,
    QualityGateConfig,
    SourceKind,
    SourcePriorityItem,
    SourcesSettings,
)


def test_section_constants_for_the_registry() -> None:
    assert (section.NAME, section.TITLE, section.TAB, section.ORDER) == (
        "sources",
        "Sources",
        "sources",
        10,
    )
    assert section.MODEL is SourcesSettings


def test_defaults_match_the_architecture() -> None:
    settings = SourcesSettings()
    assert [(i.kind.value, i.enabled) for i in settings.priority] == [
        ("hybrid", True),
        ("embedded", True),
        ("sidecar", True),
        ("bazarr", True),
        ("whisper", True),
        ("ocr", False),
    ]
    assert settings.quality_gate == QualityGateConfig(
        reject_forced=True,
        reject_title_keywords=["forced", "signs", "songs", "commentary"],
        min_cue_ratio=0.6,
        min_cues=20,
        min_language_share=0.7,
    )
    assert settings.bilingual_split is True
    assert settings.ocr == OcrConfig(tesseract_languages={}, min_confidence=60, psm=6)


def test_camel_case_round_trip_and_unknown_fields_ignored() -> None:
    data = SourcesSettings().model_dump(mode="json")
    assert {"priority", "qualityGate", "bilingualSplit", "ocr"} <= set(data)
    assert {"rejectTitleKeywords", "minCueRatio", "minLanguageShare"} <= set(data["qualityGate"])
    data["removedField"] = 1
    data["qualityGate"]["minCues"] = 5
    assert SourcesSettings.model_validate(data).quality_gate.min_cues == 5


@pytest.mark.parametrize(
    "priority",
    [
        pytest.param(
            [SourcePriorityItem(kind=SourceKind.EMBEDDED, enabled=True)], id="missing-kinds"
        ),
        pytest.param(
            [SourcePriorityItem(kind=k, enabled=True) for k in SourceKind]
            + [SourcePriorityItem(kind=SourceKind.OCR, enabled=True)],
            id="duplicate",
        ),
    ],
)
def test_priority_lists_each_kind_once(priority: list[SourcePriorityItem]) -> None:
    with pytest.raises(ValidationError, match="every source kind exactly once"):
        SourcesSettings(priority=priority)


def test_reordered_priority_is_valid() -> None:
    order = [SourcePriorityItem(kind=k, enabled=True) for k in reversed(SourceKind)]
    assert SourcesSettings(priority=order).priority[0].kind is SourceKind.OCR


@pytest.mark.parametrize(
    "bad",
    [{"minCueRatio": 1.5}, {"minLanguageShare": -0.1}, {"minCues": -1}],
)
def test_quality_gate_limits(bad: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        QualityGateConfig.model_validate(bad)


def test_schema_carries_ui_hints() -> None:
    schema = SourcesSettings.model_json_schema(by_alias=True)
    assert schema["properties"]["priority"]["x-widget"] == "source-priority"
    assert schema["properties"]["bilingualSplit"]["description"]
    ocr = schema["$defs"]["OcrConfig"]["properties"]
    assert ocr["tesseractLanguages"]["x-widget"] == "key-value"
