"""Settings section ``sources`` (docs/design/01-architecture.md section 6.2).

Imports only pydantic, the stdlib and ``parlarr.core``, so the registry (PR-03) can discover it.
"""

from enum import StrEnum
from string import Template
from typing import Self

from pydantic import Field, field_validator, model_validator

from parlarr.core.models import CamelModel


class SourceKind(StrEnum):
    HYBRID = "hybrid"
    EMBEDDED = "embedded"
    SIDECAR = "sidecar"
    BAZARR = "bazarr"
    WHISPER = "whisper"
    OCR = "ocr"


class SourcePriorityItem(CamelModel):
    kind: SourceKind
    enabled: bool


def _default_priority() -> list[SourcePriorityItem]:
    # OCR of image subtitles is off by default (spec section 4, lesson 2).
    return [
        SourcePriorityItem(kind=kind, enabled=kind is not SourceKind.OCR) for kind in SourceKind
    ]


class QualityGateConfig(CamelModel):
    reject_forced: bool = Field(True, description="Reject tracks marked as forced.")
    reject_title_keywords: list[str] = Field(
        default_factory=lambda: ["forced", "signs", "songs", "commentary"],
        description="Reject tracks whose title or sidecar file name contains one of these words "
        "(case-insensitive).",
        json_schema_extra={"x-widget": "string-list"},
    )
    min_cue_ratio: float = Field(
        0.6,
        ge=0,
        le=1,
        description="Reject a track with fewer cues than this share of the most complete other "
        "text track (catches forced and partial tracks).",
    )
    min_cues: int = Field(20, ge=0, description="Reject tracks with fewer cues than this.")
    min_language_share: float = Field(
        0.7,
        ge=0,
        le=1,
        description="Share of cues that must look like the wanted language.",
    )


class OcrConfig(CamelModel):
    tesseract_languages: dict[str, str] = Field(
        default_factory=dict,
        description="Tesseract language data per language code, where the default (ISO 639-2/T, "
        "such as fra or chi_sim) is wrong.",
        json_schema_extra={"x-widget": "key-value", "x-advanced": True},
    )
    min_confidence: int = Field(
        60,
        ge=0,
        le=100,
        description="Drop OCR'd cues whose median word confidence is below this (0-100).",
    )
    psm: int = Field(
        6,
        ge=0,
        le=13,
        description="Tesseract page segmentation mode.",
        json_schema_extra={"x-advanced": True},
    )


# Placeholders of the fusion templates (02-contracts.md section 4.7): those of section 4.5 that
# a fusion request has. There is no target language, context or reference in fusion.
FUSION_TEMPLATE_VARIABLES = (
    "source_language",
    "source_language_name",
    "title",
    "cue_count",
    "cues_json",
    "schema_json",
)

# Spec section 3 stage 4 and lessons 4 and 5. ``parlarr.translate.fusion`` re-exports these
# (section modules may not import ``translate``).
DEFAULT_FUSION_SYSTEM_TEMPLATE = """\
You prepare $source_language_name subtitle lines for language learners. Every cue arrives from \
two sources that cover the same moment of $title:

- "whisper": what speech recognition heard. It has the words that were actually spoken, in the \
order they were spoken, but it mishears names, slang and rare words and never marks a change of \
speaker.
- "subtitle": an existing subtitle line. Its spelling, names, slang, punctuation and speaker \
dashes are reliable, but it often shortens or rephrases what was said.

For every input cue, return one object in "cues" with the same "i":

1. "text": the line as it was spoken, in $source_language_name. Keep Whisper's wording and word \
order. Take the spelling of every word, names, slang, capitalisation and punctuation from the \
subtitle wherever the two refer to the same word. When the subtitle marks several speakers with \
dashes, put each speaker on a line of its own that starts with "- ", separated by a line break \
("\\n"). When "whisper" is empty or the two lines say something entirely different, return the \
subtitle text unchanged.
2. "notes": one entry per word you changed from Whisper's version, as "heard → written \
(reason)", for example "jean pierre → Jean-Pierre (name)". If you changed nothing, "notes" \
is [].

Never translate, explain or censor the line. Return exactly one object per input cue, no more \
and no fewer. Output only the JSON object.
"""

DEFAULT_FUSION_USER_TEMPLATE = """\
Title: $title

Combine these $cue_count cues:
$cues_json
"""


def check_fusion_template(template: str, *, required: tuple[str, ...] = ()) -> str:
    """Substitute sample values; reject unknown placeholders, a stray ``$`` and missing ones."""
    try:
        Template(template).substitute(dict.fromkeys(FUSION_TEMPLATE_VARIABLES, "x"))
    except KeyError as exc:
        raise ValueError(f"unknown placeholder ${exc.args[0]}") from None
    except ValueError:
        raise ValueError("invalid placeholder; write a literal dollar sign as $$") from None
    missing = [name for name in required if name not in Template(template).get_identifiers()]
    if missing:
        raise ValueError(f"the template must contain ${missing[0]}")
    return template


class HybridConfig(CamelModel):
    min_confidence: float = Field(
        0.75,
        ge=0,
        le=1,
        title="Low-confidence threshold",
        description="Cues whose Whisper text agrees less than this with the subtitle text are "
        "flagged for review (0 to 1).",
    )
    max_offset_ms: int = Field(
        1500,
        ge=0,
        le=10_000,
        title="Alignment window",
        description="How far outside a subtitle cue a Whisper word may lie and still belong to it.",
        json_schema_extra={"x-unit": "ms"},
    )
    batch_size: int = Field(
        40,
        ge=5,
        le=200,
        title="Cues per fusion batch",
        description="Cues sent to the model in one fusion request.",
    )
    system_template: str = Field(
        DEFAULT_FUSION_SYSTEM_TEMPLATE,
        title="Fusion system prompt",
        description="System prompt of the fusion requests ($name placeholders; write $$ for a "
        "dollar sign).",
        json_schema_extra={"x-widget": "prompt", "x-advanced": True},
    )
    user_template: str = Field(
        DEFAULT_FUSION_USER_TEMPLATE,
        title="Fusion user message",
        description="User message of each fusion batch; must contain $cues_json.",
        json_schema_extra={"x-widget": "prompt", "x-advanced": True},
    )

    @field_validator("system_template")
    @classmethod
    def _system(cls, value: str) -> str:
        return check_fusion_template(value)

    @field_validator("user_template")
    @classmethod
    def _user(cls, value: str) -> str:
        return check_fusion_template(value, required=("cues_json",))


class SourcesSettings(CamelModel):
    priority: list[SourcePriorityItem] = Field(
        default_factory=_default_priority,
        description="Order in which sources are tried; disabled sources are never used.",
        json_schema_extra={"x-widget": "source-priority"},
    )
    quality_gate: QualityGateConfig = Field(
        default_factory=QualityGateConfig, json_schema_extra={"x-group": "Track-quality gate"}
    )
    bilingual_split: bool = Field(
        True, description="Use the wanted language's lines from bilingual subtitle tracks."
    )
    ocr: OcrConfig = Field(default_factory=OcrConfig, json_schema_extra={"x-group": "OCR"})
    hybrid: HybridConfig = Field(
        default_factory=HybridConfig,
        description="Whisper transcript corrected against the subtitle text.",
        json_schema_extra={"x-group": "Hybrid"},
    )

    @model_validator(mode="after")
    def _each_kind_once(self) -> Self:
        kinds = [item.kind for item in self.priority]
        if sorted(kinds) != sorted(SourceKind):
            raise ValueError("priority must list every source kind exactly once")
        return self


NAME = "sources"
TITLE = "Sources"
TAB = "sources"
ORDER = 10
MODEL = SourcesSettings
