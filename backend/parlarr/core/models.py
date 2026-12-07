"""Pipeline data contracts shared by every stage. Times are integer milliseconds.

JSON uses camelCase field names (the API contract); Python uses snake_case. Both are accepted
on input.
"""

from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic.alias_generators import to_camel

Probability = Annotated[float, Field(ge=0.0, le=1.0)]
MAX_ID = 2**63 - 1  # BIGINT: larger ids overflow the database driver
Id = Annotated[int, Field(ge=1, le=MAX_ID)]  # a database row id in a request body


class CamelModel(BaseModel):
    """Base for API-facing models: camelCase JSON, snake_case attributes."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )


class CueFlag(StrEnum):
    LOW_CONFIDENCE = "low_confidence"
    SOURCE_FIXED = "source_fixed"
    TRANSLIT_MISMATCH = "translit_mismatch"
    CONTAMINATION_SUSPECT = "contamination_suspect"
    MUSIC = "music"
    SDH_STRIPPED = "sdh_stripped"
    NEEDS_GLOSS = "needs_gloss"  # the gloss or transliteration line is left out (verify stage)


class Word(CamelModel):
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    text: str
    probability: Probability | None = None


class TranscriptSegment(CamelModel):
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    text: str
    words: list[Word] = Field(default_factory=list)
    avg_logprob: float | None = None
    no_speech_prob: Probability | None = None
    compression_ratio: float | None = None


class Transcript(CamelModel):
    language: str | None = None
    duration_ms: NonNegativeInt | None = None
    segments: list[TranscriptSegment] = Field(default_factory=list)


def _check_timing(start_ms: int, end_ms: int) -> None:
    if end_ms <= start_ms:
        raise ValueError(f"end_ms ({end_ms}) must be greater than start_ms ({start_ms})")


class SourceCue(CamelModel):
    """One cue of source-language text; line breaks (CRLF, CR, ASS ``\\N``) become ``\\n``."""

    index: NonNegativeInt
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    text: str

    @field_validator("text")
    @classmethod
    def _normalise_breaks(cls, text: str) -> str:
        for old in ("\r\n", "\r", "\\N", "\u2028", "\u2029"):
            text = text.replace(old, "\n")
        return text

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_timing(self.start_ms, self.end_ms)
        return self


class LitPair(CamelModel):
    """A literal gloss word and the index of the source token it translates.

    Serialised as the prototype's two-item array ``[gloss, token]``; the object form
    ``{"gloss": ..., "token": ...}`` is accepted too.
    """

    gloss: str
    token: NonNegativeInt

    @model_validator(mode="before")
    @classmethod
    def _from_array(cls, data: Any) -> Any:
        if isinstance(data, list | tuple):
            if len(data) != 2:
                raise ValueError("a lit pair is a two-item array [gloss, token]")
            return {"gloss": data[0], "token": data[1]}
        return data

    @model_serializer(mode="plain")
    def _to_array(self) -> tuple[str, int]:
        return (self.gloss, self.token)


class Cue(CamelModel):
    """One learning cue: source tokens, optional transliteration, glosses and translation."""

    index: NonNegativeInt
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    source: str
    tokens: list[str] = Field(min_length=1)
    translit: list[str] | None = None
    lit: list[LitPair]
    natural: str
    notes: list[str] = Field(default_factory=list)
    confidence: Probability | None = None
    flags: list[str] = Field(default_factory=list)
    original_text: str | None = None
    whisper_text: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_timing(self.start_ms, self.end_ms)
        for pair in self.lit:
            if pair.token >= len(self.tokens):
                raise ValueError(
                    f"lit token index {pair.token} is out of range for {len(self.tokens)} tokens"
                )
        if self.translit is not None and len(self.translit) != len(self.tokens):
            raise ValueError(
                f"translit has {len(self.translit)} items but there are {len(self.tokens)} tokens"
            )
        return self
