"""Settings section ``processing``: segmentation, Whisper hallucination filters, cleaning and
verification thresholds (docs/design/01-architecture.md section 6.2).

Defaults are the prototype's values (``prep_whisper.py`` and ``merge.py``).
"""

import re

from pydantic import ConfigDict, Field, field_validator

from parlarr.core.models import CamelModel

NAME = "processing"
TITLE = "Processing"
TAB = "sources"
ORDER = 20

# Whisper hallucinations and credit lines, matched case-insensitively with re.search against each
# segment's text. The first group is the prototype's regular expression split into its parts
# (the subtitling-community credit word gained word boundaries so names that contain it
# survive); the rest are the same hallucinations in English, Spanish and German.
DEFAULT_JUNK_PATTERNS: tuple[str, ...] = (
    r"sous-titr",
    r"\bamara\b",
    r"merci d['\u2019]avoir regard",
    r"abonnez",
    r"radio-canada",
    r"♪",
    r"\bsubtitles? by\b",
    r"\bthanks? (you )?for watching\b",
    r"\bplease subscribe\b",
    r"\bsubt[ií]tul(os|ado) (por|realizados)\b",
    r"\bgracias por ver\b",
    r"\bsuscr[ií]bete\b",
    r"\buntertitel(ung)? (im auftrag|von|der|des)\b",
    r"\bf[üu]rs zuschauen\b",
)


class _Config(CamelModel):
    model_config = ConfigDict(extra="ignore")


class SegmentationConfig(_Config):
    max_chars_per_line: int = Field(42, ge=10, le=200, description="Characters per subtitle line.")
    max_lines: int = Field(2, ge=1, le=4, description="Lines per cue.")
    min_duration_ms: int = Field(
        1000, ge=0, le=10_000, description="Shortest cue.", json_schema_extra={"x-unit": "ms"}
    )
    max_duration_ms: int = Field(
        7000, ge=500, le=60_000, description="Longest cue.", json_schema_extra={"x-unit": "ms"}
    )
    gap_split_ms: int = Field(
        800,
        ge=0,
        le=10_000,
        description="A silence between words longer than this starts a new cue.",
        json_schema_extra={"x-unit": "ms"},
    )
    sentence_end_min_chars: int = Field(
        25,
        ge=0,
        le=200,
        description="After a sentence end, a cue of at least this many characters ends.",
    )


class HallucinationConfig(_Config):
    no_speech_prob: float = Field(
        0.6,
        ge=0.0,
        le=1.0,
        description="Drop a segment whose no-speech probability is above this ...",
    )
    avg_logprob: float = Field(
        -1.0, le=0.0, description="... and whose average log probability is below this."
    )
    collapse_repeats: bool = Field(
        True, description="Collapse exact back-to-back repeats (Whisper loops)."
    )
    junk_patterns: list[str] = Field(
        default_factory=lambda: list(DEFAULT_JUNK_PATTERNS),
        description="Regular expressions (case-insensitive) for credit lines and hallucinations.",
        json_schema_extra={"x-widget": "string-list", "x-advanced": True},
    )

    @field_validator("junk_patterns")
    @classmethod
    def _compile(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            try:
                re.compile(pattern, re.IGNORECASE)  # as pipeline.segment.compile_junk does
            except re.error as exc:
                raise ValueError(f"invalid regular expression {pattern!r}: {exc}") from None
        return patterns


class CleaningConfig(_Config):
    keep_music: bool = Field(
        False, description="Keep music and lyrics cues (flagged as music), also from Whisper."
    )
    keep_sdh: bool = Field(False, description="Keep SDH sound tags and speaker labels.")
    drop_credits: bool = Field(True, description="Drop credit lines and known junk.")


class VerifyConfig(_Config):
    min_source_similarity: float = Field(
        0.5,
        ge=0.0,
        le=1.0,
        description="Translated source text must match its cue at least this closely "
        "(guards against batches swapping cues).",
    )
    duplicate_run_length: int = Field(
        4,
        ge=2,
        le=50,
        description="This many consecutive cues with the same translation but different "
        "source text are re-translated.",
    )


class ProcessingSettings(_Config):
    segmentation: SegmentationConfig = Field(
        default_factory=SegmentationConfig, json_schema_extra={"x-group": "Processing"}
    )
    hallucination: HallucinationConfig = Field(
        default_factory=HallucinationConfig, json_schema_extra={"x-group": "Processing"}
    )
    cleaning: CleaningConfig = Field(
        default_factory=CleaningConfig, json_schema_extra={"x-group": "Processing"}
    )
    verify: VerifyConfig = Field(
        default_factory=VerifyConfig, json_schema_extra={"x-group": "Processing"}
    )


MODEL = ProcessingSettings
