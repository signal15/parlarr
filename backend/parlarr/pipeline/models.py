"""Pipeline data models (02-contracts.md section 6.4)."""

from typing import Annotated

from pydantic import Field

from parlarr.core.models import CamelModel, CueFlag, LitPair, SourceCue
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import TrackRef, TrackVerdict

# Cue flags that put a cue on the review list (cue editor ``filter=review``, ``flaggedCount``).
REVIEW_FLAGS = frozenset(
    {
        CueFlag.LOW_CONFIDENCE,
        CueFlag.CONTAMINATION_SUSPECT,
        CueFlag.TRANSLIT_MISMATCH,
        CueFlag.SOURCE_FIXED,
        CueFlag.NEEDS_GLOSS,
    }
)


class PreparedCue(SourceCue):
    original_text: str | None = None  # text before fusion (subtitle text in hybrid)
    whisper_text: str | None = None
    confidence: float | None = None
    # CueFlag values set before translation (music, sdh_stripped, low_confidence)
    flags: list[str] = Field(default_factory=list)


class SourceChoice(CamelModel):
    kind: SourceKind
    ref: TrackRef | None  # None for whisper
    label: str


class SkippedSource(CamelModel):
    kind: SourceKind
    reason: str  # "disabled", "no accepted embedded track", "transcription not configured", ...


class SourcePlan(CamelModel):
    language: str
    primary: SourceChoice
    reference: SourceChoice | None  # hybrid subtitle reference
    native_reference: TrackRef | None  # reference mode
    audio_stream_index: int | None  # audio track to transcribe (language match, else default)
    fallbacks: list[SourceChoice]
    skipped: list[SkippedSource]
    verdicts: list[TrackVerdict]


class GenerateResult(CamelModel):  # jobs.result of a generate job
    language: str
    source_kind: SourceKind
    cue_set_id: int
    cue_count: int
    flagged_count: int
    needs_gloss_count: int  # cues flagged needs_gloss (a gloss or transliteration line left out)
    outputs: list[str]  # written paths
    cost_usd: float


# Request bounds of the cue editor (SEC-20): far above any real cue, small enough to refuse junk.
_MAX_WORDS = 200
MAX_WORD_CHARS = 200
_Word = Annotated[str, Field(max_length=MAX_WORD_CHARS)]
_Text = Annotated[str, Field(max_length=2000)]
# 48 hours: longer than any film or episode, and far inside the BigInteger columns.
MAX_CUE_MS = 48 * 3600 * 1000
_Ms = Annotated[int, Field(ge=0, le=MAX_CUE_MS)]


class CueUpdate(CamelModel):
    """Cue editor changes (02-contracts.md section 13.2): the fields sent replace the stored ones,
    fields left out keep their value, and ``translit: null`` removes the transliteration. The
    merged cue is re-validated against the brief section 2 rules (``pipeline.cuestore.update_cue``).
    """

    source: _Text | None = None
    tokens: list[_Word] | None = Field(None, min_length=1, max_length=_MAX_WORDS)
    translit: list[_Word] | None = Field(None, max_length=_MAX_WORDS)
    lit: list[LitPair] | None = Field(None, max_length=_MAX_WORDS)
    natural: _Text | None = None
    start_ms: _Ms | None = None
    end_ms: _Ms | None = None
