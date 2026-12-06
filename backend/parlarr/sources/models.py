"""Models of the sources package (docs/design/02-contracts.md section 2.1)."""

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Literal

from pydantic import Field

from parlarr.core.models import CamelModel

ProgressFn = Callable[[float, str], None]
CheckpointFn = Callable[[], Awaitable[None]]


class SourceError(Exception):
    """A source could not be used. ``code`` is one of ``file_missing``, ``ffmpeg_failed``,
    ``unreadable``, ``ocr_failed``; only ffmpeg timeouts are ``retryable``."""

    code: str = "unreadable"
    retryable: bool = False

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class TrackKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"


class TrackInfo(CamelModel):
    index: int  # absolute ffprobe stream index
    kind: TrackKind
    codec: str  # ffprobe codec_name
    language: str | None  # get_language(tags.language).code; None for missing or "und"
    raw_language: str | None
    title: str | None
    forced: bool
    default: bool
    hearing_impaired: bool  # disposition, or "SDH"/"CC"/"HI" in the title
    is_text: bool
    is_image: bool
    channels: int | None = None
    duration_ms: int | None = None
    cue_count_hint: int | None = None  # NUMBER_OF_FRAMES[-xxx] tag (mkvmerge statistics)


class SidecarFormat(StrEnum):
    SRT = "srt"
    ASS = "ass"
    SSA = "ssa"
    VTT = "vtt"
    SUB = "sub"
    IDX = "idx"
    SUP = "sup"


class SidecarInfo(CamelModel):
    path: str  # absolute local path
    format: SidecarFormat
    language: str | None  # from "<base>.<lang>[.forced|.sdh|.hi|.cc].<ext>"
    forced: bool
    hearing_impaired: bool
    is_text: bool  # srt/ass/ssa/vtt, and .sub without a sibling .idx (MicroDVD)
    is_image: bool  # .sup, .idx/.sub pair (VobSub)


class ProbeResult(CamelModel):
    video_path: str
    size: int
    mtime_ns: int
    duration_ms: int | None
    format_name: str | None
    tracks: list[TrackInfo]
    sidecars: list[SidecarInfo]


class TrackRef(CamelModel):
    origin: Literal["embedded", "sidecar", "bazarr"]
    stream_index: int | None = None  # embedded
    path: str | None = None  # sidecar or Bazarr-downloaded file

    def key(self) -> str:
        """``embedded:3``, ``sidecar:/abs/path`` or ``bazarr:/abs/path``."""
        return f"{self.origin}:{self.stream_index if self.origin == 'embedded' else self.path}"


class VerdictCode(StrEnum):
    FORCED_FLAG = "forced_flag"
    TITLE_KEYWORD = "title_keyword"  # params: keyword
    LOW_CUE_RATIO = "low_cue_ratio"  # params: cues, referenceCues, ratio, threshold
    TOO_FEW_CUES = "too_few_cues"  # params: cues, threshold
    WRONG_LANGUAGE = "wrong_language"  # params: share, threshold, detected
    LANGUAGE_UNTAGGED = "language_untagged"  # informational; accepted only if content passes
    IMAGE_NEEDS_OCR = "image_needs_ocr"
    OCR_UNAVAILABLE = "ocr_unavailable"
    BILINGUAL_SPLIT = "bilingual_split"  # informational: accepted after splitting
    HEARING_IMPAIRED = "hearing_impaired"  # informational
    EMPTY = "empty"
    UNREADABLE = "unreadable"  # params: error


class VerdictReason(CamelModel):
    code: VerdictCode
    message: str  # English sentence, e.g. "Marked as forced in the file"
    params: dict[str, str | int | float] = Field(default_factory=dict)


class TrackVerdict(CamelModel):
    ref: TrackRef
    language: str  # language evaluated for
    accepted: bool
    usable_as: Literal["text", "ocr", "none"]
    reasons: list[VerdictReason]
    cue_count: int | None
    reference_cue_count: int | None
    language_share: float | None
    bilingual: bool
    label: str  # "Embedded #3 · SubRip · French (forced)"
    # The cue checks were not applied in full: the track's cues were not read (metadata-only
    # gate), or a track it is compared against has no known cue count. A job reads every text
    # track and may reach a different verdict (set by pipeline.select.evaluate, issue #97).
    provisional: bool = False
