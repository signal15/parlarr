# Parlarr — interface contracts

Status: binding. Owner: PR-00 (#1). Read with `01-architecture.md` (where things live, schema, job model, settings fields).

## 0. Conventions

- Names here (modules, classes, functions, fields, enum values, event types, endpoint paths) are binding. A PR may add optional parameters or fields; renaming or removing anything requires updating this file in the same PR and recording it under "Decisions".
- Brief §2 models (`Word`, `TranscriptSegment`, `Transcript`, `SourceCue`, `LitPair`, `Cue`, `CueFlag`) and brief §3 utilities (`Language`, `get_language`, `Script`, `script_of`, `dominant_script`, `split_by_script`, `is_rtl`, `needs_transliteration`, `PathMapping`, `map_to_local`, `map_to_remote`, `resolve_within`, `PathNotAllowedError`, `OutboundPolicy`, `validate_url`, `create_client`, `BlockedDestinationError`, `redact`, `RedactingFilter`, `ffmpeg.run`, `ffmpeg.probe`, `ffmpeg.capabilities`, `FfmpegCapabilities`) are used by these names everywhere. Do not redefine them.
- `CamelModel` is the camelCase Pydantic base class PR-01 defines in `parlarr/core/models.py`. Every API body, event payload, job payload and settings model uses it. Internal value types may be frozen dataclasses.
- IO is `async`; pure logic is sync. CPU-heavy sync calls are wrapped with `asyncio.to_thread` by the caller in `pipeline`.
- Domain exceptions carry class attributes `code: str` and `retryable: bool` (duck-typed by `jobs`; subclass `core.errors.ParlarrError` when it exists on staging).
- Production code reaches the outbound client factory as a module attribute (`from parlarr.core import http` … `http.create_client(...)`), never `from parlarr.core.http import create_client`, so tests can replace that one seam (`04-testing.md` §5.4). Classes that accept an injected `httpx2.AsyncClient` (the Anthropic SDK's `http_client`) are given one built by `http.create_client`.
- `ProgressFn = Callable[[float, str], None]` (fraction 0..1, message) and `CheckpointFn = Callable[[], Awaitable[None]]` (raises when the job must stop) are plain type aliases that each L3 package declares locally in its `base.py`/`models.py` (identical everywhere, so no shared module is needed before PR-03).

---

## 1. Core additions

### 1.1 `parlarr.core.config` (PR-03)

```python
@dataclass(frozen=True)
class BootstrapConfig:
    port: int  # PARLARR_PORT, default 9797
    url_base: str  # PARLARR_URL_BASE normalised: "" or "/name" (leading slash, no trailing slash)
    # PARLARR_DATABASE_URL, default f"sqlite+aiosqlite:///{config_dir}/parlarr.db"
    database_url: str
    log_level: str  # PARLARR_LOG_LEVEL, default "info"
    config_dir: Path  # PARLARR_CONFIG_DIR, default /config

    # config_dir / "logs"; likewise work_dir, backups_dir, models_dir, cache_dir, restore_dir
    @property
    def logs_dir(self) -> Path: ...


def load_bootstrap(env: Mapping[str, str] = os.environ) -> BootstrapConfig:
    """Read and validate PARLARR_* variables; raise ValueError with the variable name on bad input."""
```

### 1.2 `parlarr.core.logging` (PR-03)

```python
def setup_logging(config: BootstrapConfig, level: str) -> None:
    """Install the JSON file handler and the console handler, both with RedactingFilter."""


def set_level(level: str) -> None:
    """Change the root level at run time (general.log_level)."""


@contextmanager
def log_context(
    *, request_id: str | None = None, job_id: int | None = None, stage: str | None = None
) -> Iterator[None]:
    """Bind contextvars that the JSON formatter adds to every record."""
```

### 1.3 `parlarr.core.errors` (PR-03)

```python
class ParlarrError(Exception):
    code: ClassVar[str] = "internal_error"
    status: ClassVar[int] = 500
    retryable: ClassVar[bool] = False

    def __init__(self, message: str, *, details: Any = None, code: str | None = None) -> None: ...


class BadRequest(ParlarrError):
    code = "bad_request"
    status = 400


class Unauthorized(ParlarrError):
    code = "unauthorized"
    status = 401


class Forbidden(ParlarrError):
    code = "forbidden"
    status = 403


class SetupRequired(ParlarrError):
    code = "setup_required"
    status = 403


class NotFound(ParlarrError):
    code = "not_found"
    status = 404


class Conflict(ParlarrError):
    code = "conflict"
    status = 409


class ValidationFailed(ParlarrError):
    code = "validation_error"
    status = 422


class RateLimited(ParlarrError):
    code = "rate_limited"
    status = 429


class UpstreamError(ParlarrError):
    code = "upstream_error"
    status = 502
    retryable = True


class Unavailable(ParlarrError):
    code = "unavailable"
    status = 503
```

### 1.4 `parlarr.core.health` (verbatim; created by the first of PR-03, PR-07, PR-08 to merge; identical content merges cleanly)

```python
"""Result type shared by connection, backend and health checks."""

from pydantic import BaseModel, Field


class CheckResult(BaseModel):
    """Outcome of a connection test or health check."""

    ok: bool
    message: str
    details: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
```

### 1.5 `parlarr.core.events` (PR-03)

```python
class EventType(StrEnum): ...  # every value in §9


class Event(CamelModel):
    type: EventType
    data: dict[str, Any]  # payload model dumped by alias


class Subscription:
    def __aiter__(self) -> AsyncIterator[Event | Resync]: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class Resync:
    """Yielded once when the subscriber's queue overflowed and events were dropped."""

    dropped: int


class EventBus:
    def publish(self, type_: EventType, data: BaseModel) -> None:
        """Fan out without blocking; never raises."""

    def subscribe(
        self, types: Collection[EventType] | None = None, *, maxsize: int = 1000
    ) -> Subscription:
        """Queue-backed subscription; None = all types."""

    def on(
        self, type_: EventType, handler: Callable[[Event], Awaitable[None]]
    ) -> Callable[[], None]:
        """Run handler as a task for each event of type_; returns an unsubscribe function."""

    async def drain(self, grace: float = 1.0) -> None:
        """Wait up to grace s for the handler tasks running on this loop, then cancel the rest
        and wait for them (shutdown, #82)."""


bus: EventBus  # process-wide instance; tests may replace it
```

---

## 2. `parlarr.sources` (PR-06)

### 2.1 Models (`sources/models.py`)

```python
class TrackKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"


class TrackInfo(CamelModel):
    index: int  # absolute ffprobe stream index
    kind: TrackKind
    codec: str  # ffprobe codec_name: "subrip", "ass", "webvtt", "mov_text", "hdmv_pgs_subtitle", "dvd_subtitle", "aac", ...
    language: str | None  # get_language(tags.language).code; None for missing/"und"
    raw_language: str | None
    title: str | None
    forced: bool  # disposition.forced
    default: bool
    hearing_impaired: bool  # disposition.hearing_impaired, or "SDH"/"CC"/"HI" in title
    is_text: bool
    is_image: bool
    channels: int | None = None
    duration_ms: int | None = None
    # NUMBER_OF_FRAMES[-xxx] tag (mkvmerge statistics) when present
    cue_count_hint: int | None = None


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

    def key(self) -> str: ...  # "embedded:3", "sidecar:/abs/path"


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
    params: dict[str, str | int | float] = {}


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
    # True when the cue checks were not applied in full: the track's own cues were not read
    # (previews and probe jobs read the text sidecars only, never extract embedded tracks), or
    # another unread non-forced text track it is compared against has no known cue count. Image
    # tracks are never provisional (jobs judge them without cues too). A job reads every text
    # track and may reach a different verdict, accepted or rejected (pipeline/select.evaluate).
    provisional: bool = False
```

### 2.2 Functions

```python
async def probe(
    video_path: Path, *, sidecar_exclude: Collection[str] = (), timeout: float = 60
) -> ProbeResult:
    """ffprobe streams + sidecar discovery; raises SourceError(code="file_missing") if absent."""


def discover_sidecars(video_path: Path, *, exclude: Collection[str] = ()) -> list[SidecarInfo]:
    """Files next to the video whose name starts with the video base; exclude = paths Parlarr generated."""


async def extract_text_track(
    video_path: Path, stream_index: int, out_dir: Path, *, timeout: float = 900
) -> Path:
    """ffmpeg -map 0:<i> to .ass (ass/ssa) or .srt (others); returns the file."""


def read_subtitle_file(path: Path) -> list[SourceCue]:
    """pysubs2 load (utf-8-sig, then cp1252 fallback); strip override tags; \\N -> \\n; drop empty; sort; reindex 0..n-1."""


async def read_cues(ref: TrackRef, probe: ProbeResult, work_dir: Path) -> list[SourceCue]:
    """Text cues for an embedded or sidecar text track."""


def language_share(cues: Sequence[SourceCue], language: str) -> float:
    """Share of cues whose dominant script, and for Latin/Cyrillic the stopword profile (sources/langid.py), matches language."""


def split_bilingual(cues: Sequence[SourceCue], language: str) -> list[SourceCue] | None:
    """If cues mix two languages per cue (lines or script runs), keep the target part; None if not bilingual."""


def evaluate(
    probe: ProbeResult,
    language: str,
    cues_by_ref: Mapping[str, Sequence[SourceCue]] | None,
    config: QualityGateConfig,
    *,
    bilingual_split: bool,
    ocr_available: bool,
) -> list[TrackVerdict]:
    """Quality gate for every subtitle track and sidecar. cues_by_ref=None: metadata-only (forced flag, titles,
    cue_count_hint); library probe jobs and previews pass the sidecars' cues only. Reference count = most cues among other non-forced text tracks."""


async def ocr_track(
    ref: TrackRef,
    probe: ProbeResult,
    language: str,
    work_dir: Path,
    config: OcrConfig,
    *,
    progress: ProgressFn | None = None,
    checkpoint: CheckpointFn | None = None,
) -> list[SourceCue]:
    """Render PGS/VobSub bitmaps with ffmpeg, OCR each with the tesseract CLI, return timed cues."""


async def tesseract_languages() -> set[str] | None:
    """Installed traineddata names; None when tesseract is missing."""


class SourceError(Exception):
    code: str  # "file_missing", "ffmpeg_failed", "unreadable", "ocr_failed"
    retryable: bool  # False except ffmpeg timeouts
```

---

## 3. `parlarr.transcribe` (PR-07)

Config models: `TranscriptionSettings`, `RemoteTranscriptionConfig`, `LocalTranscriptionConfig` in `parlarr/settings/sections/transcription.py` (fields in `01-architecture.md` §6.2).

```python
@dataclass(frozen=True)
class AudioInput:
    path: Path | None  # extracted chunk (upload mode); None in shared-path mode
    source_path: Path  # original video (local path)
    start_ms: int  # chunk start in the video; added to every returned time
    end_ms: int


class TranscriptionResult(CamelModel):
    transcript: Transcript  # absolute times (ms)
    audio_ms: int
    model: str


class Transcriber(Protocol):
    name: Literal["remote_whisper", "local_whisper"]
    max_chunk_bytes: int | None  # None = no size limit (local, shared-path)

    async def leaves_local_network(self) -> bool: ...
    async def check(self) -> CheckResult: ...
    async def transcribe(
        self,
        audio: AudioInput,
        *,
        language: str | None,
        progress: ProgressFn,
        checkpoint: CheckpointFn,
    ) -> TranscriptionResult: ...
    async def aclose(self) -> None: ...


def build_transcriber(settings: TranscriptionSettings, *, models_dir: Path) -> Transcriber | None:
    """None if backend == "none" or remote base_url is empty. Local raises TranscriptionError(code="extra_missing")
    from check()/transcribe() when faster-whisper is not installed."""


@dataclass(frozen=True)
class ChunkSpec:
    index: int
    start_ms: int
    end_ms: int


def plan_chunks(
    duration_ms: int, *, bytes_per_second: float, max_bytes: int | None, overlap_ms: int
) -> list[ChunkSpec]:
    """One chunk when max_bytes is None or the whole file fits; else equal chunks with overlap."""


def stitch(parts: Sequence[tuple[ChunkSpec, Transcript]], *, overlap_ms: int) -> Transcript:
    """Cut each overlap at its midpoint: words of chunk k with start < mid, of chunk k+1 with start >= mid; segments split the same way."""


async def extract_audio(
    video: Path,
    out: Path,
    *,
    stream_index: int | None,
    fmt: Literal["flac", "opus"],
    start_ms: int = 0,
    end_ms: int | None = None,
    timeout: float = 1800,
) -> Path:
    """ffmpeg -> 16 kHz mono FLAC or Opus (32 kb/s)."""


def parse_verbose_json(data: Mapping[str, Any], *, offset_ms: int = 0) -> Transcript:
    """OpenAI verbose_json: words nested in segments (whisper.cpp, speaches) or top-level (OpenAI) are both
    accepted and assigned to segments by time; seconds -> ms; language name or code -> get_language().code.
    No word lasts longer than MAX_WORD_MS (2000, a module constant): a longer word keeps its end and starts
    MAX_WORD_MS before it. Segments without words are unchanged."""


async def leaves_local_network(url: str) -> bool:
    """True if any resolved address of url's host is public (not loopback/private/link-local/ULA)."""


class TranscriptionError(Exception):
    code: str  # "transcription_failed", "extra_missing", "unsupported_response"
    retryable: bool  # True for timeouts, 5xx, connection errors
```

Remote request: `POST {base_url}{endpoint_path}` multipart with `file` (or `shared_path_field` = mapped path when `shared_path`), `model`, `response_format=verbose_json`, `timestamp_granularities[]=word`, `timestamp_granularities[]=segment`, `temperature`, `language` (ISO 639-1, when `language_hint`), `prompt` (if set), `max_context=0` (issue #15), plus `extra_fields`. `max_context=0` stops whisper.cpp from prompting each 30-second window with the text it decoded before, which lets one hallucinated line repeat to the end of the upload; it is left out when a prompt is set (`prompt` or an extra field named `prompt`: the field would silence it) and when the base URL's host is `api.openai.com` (OpenAI documents a fixed field list), and an extra field named `max_context` replaces it. Header `Authorization: Bearer <api_key>` when set. Client from `core.http.create_client(OutboundPolicy(allow_link_local=...), timeout=httpx2.Timeout(timeout_s, connect=10))`.

For the same reason the local backend calls faster-whisper with `condition_on_previous_text=False`. When a chunk it has just transcribed has no segment left after the filter, the transcribe stage adds the job warning `transcript_chunk_empty`, naming the chunk's range as `mm:ss to mm:ss`; a resumed run that reuses the chunk's file does not repeat it.

Whisper can also return nothing for a stretch of speech inside a chunk that kept other text, and another run of the same audio misses other stretches (issue #38). For a Whisper primary, `select` therefore keeps a coverage reference: among the text tracks it read, a track that is not partial (not forced and without a title keyword the gate flagged) first, then one in the job's language, then the one with the most cues left after `clean_cues` with the default `CleaningConfig()` and the job's junk patterns. Any language will do, because only cue times are compared. It writes that track's cleaned cues to `coverage_reference.json` and the track's label to its stage data as `coverageReference` (`null` when there is none). After stitching, the transcribe stage aligns the transcript with the reference (`pipeline.align.align`, window `sources.hybrid.max_offset_ms`); a reference cue that gets no word is unheard, and `pipeline.align.unheard_runs` returns every run of consecutive unheard cues in time order, single cues included. A run of at least 3 cues spanning at least 10 s, from its first start to its latest end, is reported in one job warning, `transcript_gaps`: `no words transcribed in N stretches where <track label> has lines: mm:ss to mm:ss, …`, at most 10 ranges, then `and N more`. The stage data gains `coverage` (the share of reference cues that got words, 3 decimals) and `unheardCues`. Without a valid reference holding cues there is no check, no warning and no new key; the check never fails the job, and Hybrid jobs are not checked here (fuse compares words with cues and warns with `hybrid_unheard`, section 6.6).

Before it warns, the stage sends every run that `unheard_runs` returns once more as a short clip (issue #39), single cues included, because another request for a missed stretch usually brings it back. A run's clip goes from its first start minus 2 s to its latest end plus 2 s, within the runtime. In time order the clips total at most 10 % of `probe.duration_ms` (the padding and the share are the constants `RETRY_PAD_MS` and `RETRY_SHARE`), and with the remote backend a clip must also fit one upload of `max_upload_mb`; a clip that would pass either limit is skipped and its run stays reported. The choice depends only on the runs, so a resumed run picks the same clips. Each clip is extracted under `Resource.FFMPEG` and always uploaded, in shared-path mode too, under `Resource.TRANSCRIPTION` with the job's language; the transcriber applies the hallucination filter as it does to every chunk. The answer is written to `transcript/gap_<start>_<end>.json` (the clip's range in ms), then recorded as one `transcription` usage entry with the clip's `audio_ms`; a valid file of that name is reused without a request or a usage entry. From each answer the stage keeps the words that start in the transcript's hole around the run: after the end of the last transcript word (`pipeline.align.transcript_words`) that starts before the run and before the start of the first one that starts at or after it. Words in the padding that the transcript already has are therefore dropped; no other filter applies to the re-sent words. `transcribe.chunking.merge_clip` merges the kept segments into the stitched transcript in time order before `transcript.json` is written. The coverage check then runs again on the merged transcript, so `transcript_gaps` lists only what is still unheard and `coverage` and `unheardCues` describe the transcript after the retry; the stage data also gains `retriedGaps` (the clips merged, reused files included) and `recoveredCues` (the reference cues that got words from them). A `TranscriptionError` or `FfmpegError` on a clip stops the retries of this run: the stage completes with the stitched transcript plus what earlier clips recovered, the `transcript_gaps` warning ends with `; re-sending unheard stretches stopped: <reason>` (the reason is only logged when no stretch is reported), and the failure never switches the source. Pause, cancel and shutdown propagate as in every stage. Hybrid jobs are not retried.

Hallucination filtering is not done here: the raw `Transcript` keeps `avg_logprob`, `no_speech_prob`, `compression_ratio` and the `segment` stage filters it (`pipeline.segment.filter_segments`).

---

## 4. `parlarr.translate` (PR-08; fusion PR-18)

Config models: `TranslationSettings`, `AnthropicProviderConfig`, `OpenAICompatibleProviderConfig`, `TaskModels`, `ModelRef`, `ModelPrice` in `parlarr/settings/sections/translation.py`.

```python
class ModelRef(CamelModel):
    provider: Literal["anthropic", "openai_compatible"]
    model: str


class ModelPrice(CamelModel):
    provider: Literal["anthropic", "openai_compatible"]
    model: str  # exact id or fnmatch pattern ("claude-sonnet-*", "*" for a free local server)
    input_per_mtok_usd: float
    output_per_mtok_usd: float
    cached_input_per_mtok_usd: float | None = None  # None = input price
    cache_write_per_mtok_usd: float | None = None  # None = input price
```

### 4.1 Providers (`translate/base.py`, `translate/providers/*`)

```python
class TokenUsage(CamelModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage: ...


class LlmRequest(CamelModel):
    model: str
    system: str
    user: str
    schema_name: str  # "parlarr_translation_batch" / "parlarr_fusion_batch"
    json_schema: dict[str, Any]
    temperature: float
    max_output_tokens: int
    timeout_s: float


class LlmResponse(CamelModel):
    data: dict[str, Any] | None  # parsed JSON object; None if nothing parseable
    text: str  # raw text (debugging, repair)
    usage: TokenUsage
    model: str  # id reported by the provider
    stop_reason: str | None


class ModelInfo(CamelModel):  # one entry of a provider's model list (issue #11)
    id: str
    display_name: str | None = None  # Anthropic only, like the fields below
    created_at: datetime | None = None
    lifecycle: Literal["active", "deprecated", "retired"] | None = None
    retires_at: datetime | None = None
    line: str | None = None  # haiku, sonnet, opus, ...; never inferred from the ID


class ModelUnavailable(TranslationError):  # code "model_unavailable", not retryable
    # message: "model <id> is no longer offered; choose another in Settings → Translation"
    model: str


class LlmProvider(Protocol):
    name: Literal["anthropic", "openai_compatible"]

    async def complete_json(self, request: LlmRequest) -> LlmResponse: ...
    async def list_models(self) -> list[ModelInfo]: ...  # TranslationError or TransientError
    async def check(self, model: str) -> CheckResult: ...  # check_model: listed and not retired
    async def aclose(self) -> None: ...


def build_provider(
    name: Literal["anthropic", "openai_compatible"], settings: TranslationSettings
) -> LlmProvider:
    """Raises TranslationError(code="provider_not_configured") if the provider lacks key/base_url."""
```

- **Anthropic**: official SDK `AsyncAnthropic(api_key=..., base_url=..., http_client=core.http.create_client(...), max_retries=0)` (Parlarr does its own retries). Structured output via one tool whose `input_schema` is `json_schema` and `tool_choice={"type": "tool", "name": schema_name}` (or the SDK's native structured-output option if available for the model; PR-08 decides and records). System prompt sent with `cache_control: {"type": "ephemeral"}`. Usage: `input_tokens`, `output_tokens`, `cache_read_input_tokens` → `cached_input_tokens`, `cache_creation_input_tokens` → `cache_write_tokens`.
- **OpenAI-compatible**: `POST {base_url}/chat/completions` with httpx2. Mode order for `auto`: `response_format={"type": "json_schema", "json_schema": {"name": schema_name, "schema": json_schema, "strict": true}}` → `tools` with one function + `tool_choice` → prompt-only (schema appended to the system prompt; first JSON object extracted from the text, code fences stripped). The first mode that does not return 400 is remembered per `(base_url, model)` in memory. Usage: `prompt_tokens`, `completion_tokens`, `prompt_tokens_details.cached_tokens`.
- HTTP retries: 429/5xx/timeouts, `translation.retries` attempts, exponential backoff starting at 2 s with jitter, honour `Retry-After`.
- Model list (issue #11): Anthropic `models.list(lifecycle=["active", "deprecated", "retired"])` (retired models are listed only when asked for, so a retired model's line stays known), OpenAI-compatible `GET {base_url}/models` (`data[].id`). A model is offered when it is listed and not `retired` (`offered()`). Any other 4xx answer to `complete_json` (not 401 or 413) makes the provider fetch its list (`model_gone()`): a model it no longer offers raises `ModelUnavailable`, which pauses the job (`PauseReason.MODEL_UNAVAILABLE`) instead of failing it; a list that cannot be fetched leaves the original `TranslationError`.

### 4.2 Translator (`translate/batch.py`)

```python
class TranslateCueInput(CamelModel):
    i: int  # cue index (stable across the job)
    text: str  # source text to translate (fused text in hybrid)


class ContextCue(CamelModel):
    i: int
    text: str
    natural: str | None


class ReferenceLine(CamelModel):
    start_ms: int
    end_ms: int
    text: str  # native-language subtitle line (reference mode only)


class TranslitSpec(CamelModel):
    scheme: str  # scheme id (§5)
    instructions: str  # inserted as $translit_instructions
    want_vocalized: bool


class BatchRequest(CamelModel):
    source_language: str
    target_language: str
    cues: list[TranslateCueInput]
    context: list[ContextCue]
    reference: list[ReferenceLine] | None
    translit: TranslitSpec | None
    title: str | None  # "Invented Film (2021)"
    model: ModelRef


class TranslatedCue(CamelModel):
    i: int
    tokens: list[str]
    translit: list[str] | None
    vocalized: list[str] | None
    lit: list[LitPair]
    natural: str
    notes: list[str]


class BatchResult(CamelModel):
    cues: list[TranslatedCue]  # exactly one per requested cue, request order
    usage: TokenUsage
    requests: int  # provider calls including repairs
    model: str


class CueProblem(CamelModel):
    i: int
    message: str  # e.g. "lit[2].token 7 is out of range (6 tokens)"
    cue: TranslatedCue | None = None  # the parsed cue when its only problem is EMPTY_LIT


class Translator(Protocol):
    async def translate_batch(
        self, request: BatchRequest, *, checkpoint: CheckpointFn
    ) -> BatchResult: ...
    async def fuse_batch(
        self, request: FusionRequest, *, checkpoint: CheckpointFn
    ) -> FusionResult: ...  # PR-18


class LlmTranslator:  # the implementation; tests use a fake Translator
    def __init__(
        self, settings: TranslationSettings, providers: Mapping[str, LlmProvider] | None = None
    ) -> None: ...
    async def aclose(self) -> None: ...


def validate_batch(
    data: Mapping[str, Any], request: BatchRequest
) -> tuple[list[TranslatedCue], list[CueProblem]]:
    """Validate a model answer: object with "cues"; each i in the request, no duplicates; tokens non-empty strings;
    0 <= lit.token < len(tokens); gloss non-empty; lit non-empty when a token contains a letter (str.isalpha, any
    script; EMPTY_LIT, the problem carries the parsed cue); translit non-null with len(tokens) items iff
    request.translit; vocalized with len(tokens) items iff want_vocalized, else null; natural non-empty. Missing cues
    are problems."""


class TranslationError(Exception):
    code: str  # "translation_failed", "provider_not_configured", "validation_failed"
    retryable: bool
```

### 4.3 The JSON schema every translation batch must return (`translate/schema.py: TRANSLATION_SCHEMA`)

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["cues"],
  "properties": {
    "cues": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["i", "tokens", "translit", "vocalized", "lit", "natural", "notes"],
        "properties": {
          "i": {"type": "integer"},
          "tokens": {"type": "array", "items": {"type": "string"}},
          "translit": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]},
          "vocalized": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]},
          "lit": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["gloss", "token"],
              "properties": {"gloss": {"type": "string"}, "token": {"type": "integer"}}
            }
          },
          "natural": {"type": "string"},
          "notes": {"type": "array", "items": {"type": "string"}}
        }
      }
    }
  }
}
```

The LLM uses the object form of `LitPair` (strict-mode providers do not support tuples); storage and the API use the array form `[gloss, token]` (brief §2). Invented example of one valid item:

```json
{"i": 41, "tokens": ["Tu", "n'as", "pas", "vu", "mon", "vélo?"], "translit": null, "vocalized": null,
 "lit": [{"gloss": "you", "token": 0}, {"gloss": "have", "token": 1}, {"gloss": "not", "token": 1},
         {"gloss": "seen", "token": 3}, {"gloss": "my", "token": 4}, {"gloss": "bike", "token": 5}],
 "natural": "Haven't you seen my bike?", "notes": []}
```

### 4.4 Batch protocol (resume from the first missing cue)

1. Build `system` and `user` from the templates (§4.5) and send one `LlmRequest`.
2. `validate_batch`. Keep valid cues.
3. If problems or missing cues remain and `repair_attempts` are left: send a repair request whose user message is the internal `REPAIR_TEMPLATE` (not user-editable) listing each `CueProblem` and only the failed/missing cues as `$cues_json`. Merge the valid answers. Repeat.
4. Still failing: retry those cues once with `models.review` (if set and different). A cue whose only problem is still an empty `lit` (`EMPTY_LIT`) is returned with it, for the verify stage (§6.5) to ask again and finally flag. Still failing: raise `TranslationError(code="translation_failed", retryable=False)` naming the cue indices. Nothing is silently degraded.
5. A response cut off by `max_tokens`/`length` is treated as "missing cues" (the parsed prefix is kept when it validates).

`source_fixed` is added by `pipeline.merge` when `notes` is non-empty or the normalised joined tokens differ from the input text.

### 4.5 Prompt templates (`translate/prompts.py`)

`string.Template` with `$name`; a literal dollar is `$$`. Settings validation substitutes sample values and rejects unknown placeholders. Variables available to `system_template` and `user_template`:

| Variable | Value |
|---|---|
| `$source_language`, `$source_language_name` | code and English name of the learning language |
| `$target_language`, `$target_language_name` | native language code and name |
| `$title` | the library title, `"Title (Year)"` or `"Series S01E02"`; `""` for a file outside the synced library (never the file name). Without a title, a template line that holds only `$title`, optionally after a label ending in `:` (the default `Title: $title`), is left out; every other line keeps its text with `$title` empty |
| `$cue_count` | number of cues in this request |
| `$cues_json` | JSON array, one `{"i": n, "text": "..."}` per line |
| `$context_json` | JSON array of previous `{"i", "text", "natural"}` (read-only), or `[]` |
| `$translit_instructions` | adapter `prompt_hint` + "Fill `translit` with one entry per token", or "Set `translit` to null." |
| `$vocalized_instructions` | instruction for `vocalized`, or "Set `vocalized` to null." |
| `$reference_block` | `""`, or (reference mode) a header plus the overlapping native lines as JSON |
| `$schema_json` | `TRANSLATION_SCHEMA` (used by prompt-only mode) |

`DEFAULT_SYSTEM` (PR-08 writes the text; it must encode the prototype rules): fix only obvious source errors (typos, misheard names) and record each as `"original → fixed (reason)"` in `notes`; `tokens` = the corrected line split into words with attached punctuation, elisions/contractions kept as one token; `lit` = literal gloss in source token order, every item pointing at the token it translates, one-to-many and many-to-one both allowed, tokens without meaning may have no gloss; `natural` = idiomatic conversational translation keeping tone, register and swearing, never taken from native-language subtitles unless a reference block is present; exactly one output per input `i`; output only the JSON object. `DEFAULT_USER` carries `$title`, `$context_json`, `$reference_block`, `$translit_instructions`, `$vocalized_instructions`, `$cues_json`.

### 4.6 Cost estimation (`translate/cost.py`)

```python
def find_price(settings: TranslationSettings, ref: ModelRef) -> ModelPrice | None:
    """Exact (provider, model) row of settings.price_table first, then the longest matching fnmatch pattern for that provider. Without a row, an openai_compatible model costs $0 when is_local_server(settings.openai_compatible.base_url)."""


def is_local_server(base_url: str) -> bool:
    """The host resolves only to loopback or private-network addresses (core.http's classification); unresolvable = False. Host names are answered from a cache."""


async def refresh_local_server(base_url: str) -> bool:
    """Resolve the host again in a worker thread and cache it; job start, estimates, system status and the transliteration preview call it before pricing."""


def cost_microusd(usage: TokenUsage, price: ModelPrice) -> int:
    """(input - cached) * in + cached * cached_in + cache_write * write + output * out, per 1e6 tokens, in micro-USD, rounded half up."""


def estimate_tokens(text: str) -> int:
    """Heuristic: alphabetic scripts ~3.2 chars/token, Han/Kana/Hangul ~1.2 tokens/char, others ~2 chars/token (PR-08 calibrates; constants documented)."""


def estimate_cue_count(duration_ms: int | None, known_cue_count: int | None) -> int:
    """known_cue_count, else 14 cues per minute of runtime, else 1,400."""


class CostEstimate(CamelModel):
    cue_count: int
    batches: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None if no price
    low_usd: float | None  # cost * 0.7
    high_usd: float | None  # cost * 1.5
    model: str
    price_known: bool


def estimate_translation(
    *, cue_count: int, avg_chars: float, settings: TranslationSettings, translit: bool, hybrid: bool
) -> CostEstimate:
    """Per batch: system prompt + context + cues in; per cue structured output out. hybrid adds the fusion pass
    (both texts in, corrected text out) with models.fusion."""


def estimate_remaining_microusd(
    *,
    remaining_cues: int,
    avg_chars: float,
    settings: TranslationSettings,
    ref: ModelRef,
    translit: bool,
) -> int | None:
    """Estimate for the rest of a running stage (budget check before each batch)."""
```

Budget checks are a `jobs` API (§8.4); `translate` never touches the DB.

### 4.7 Fusion (`translate/fusion.py`, PR-18)

```python
class FusionCueInput(CamelModel):
    i: int
    subtitle: str  # subtitle text (spelling, names, slang, speaker dashes)
    whisper: str  # what Whisper heard (spoken wording)


class FusionRequest(CamelModel):
    source_language: str
    cues: list[FusionCueInput]
    title: str | None
    model: ModelRef
    system_template: str
    user_template: str


class FusedCue(CamelModel):
    i: int
    text: str  # final source-language text
    notes: list[str]


class FusionResult(CamelModel):
    cues: list[FusedCue]
    usage: TokenUsage
    requests: int
    model: str


FUSION_SCHEMA: dict[
    str, Any
]  # {"cues": [{"i": int, "text": str, "notes": [str]}]}, same strictness rules as §4.3
```

Fusion templates use the variables of §4.5 except translit/vocalized/reference ones; `$cues_json` holds `{"i", "subtitle", "whisper"}` objects. Repair and validation follow §4.4.

---

## 5. `parlarr.transliterate` (PR-22; adapters PR-23)

```python
@dataclass(frozen=True)
class SchemeInfo:
    id: str  # "cyrillic.bgn_pcgn"
    name: str  # "BGN/PCGN"
    description: str
    languages: tuple[str, ...]  # ("*",) for LLM_SCHEME


class TranslitAuthority(StrEnum):
    LIBRARY = "library"  # library output is line B; LLM output only cross-checks
    LLM = "llm"  # LLM output is line B (polyphones, readings, vowels); library cross-checks


class Transliterator(Protocol):
    languages: frozenset[str]
    schemes: tuple[SchemeInfo, ...]
    default_scheme: str
    authority: TranslitAuthority

    def prompt_hint(self, scheme: str) -> str: ...
    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool: ...
    def tokenize(
        self, text: str
    ) -> list[str]: ...  # preview only (PyCantonese, SudachiPy, PyThaiNLP, whitespace)
    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]: ...  # len == len(tokens); sync
    def agrees(
        self, llm: str, library: str, *, scheme: str, token: str = ""
    ) -> bool: ...  # adapter-specific normalisation; token = the source token (zh reads it)


LLM_SCHEME: SchemeInfo  # id "llm.default"

ADAPTERS: dict[str, str]  # language code -> "parlarr.transliterate.cyrillic:CyrillicTransliterator"
DEFAULT_SCHEMES: dict[str, str]  # language -> default when not the adapter's default_scheme


@dataclass(frozen=True)
class Availability:
    available: bool
    missing_extra: str | None  # "translit" when the optional dependency is not installed


def get(
    language: str,
) -> Transliterator | None: ...  # lazy import; None if no adapter or extra missing
def availability(language: str) -> Availability: ...
def schemes_for(
    language: str,
) -> list[SchemeInfo]: ...  # default first; [LLM_SCHEME] if the script needs translit
def resolve_scheme(
    language: str, configured: str | None
) -> str | None: ...  # configured if valid, else default; None = no line B
def choose_line_b(
    tokens: Sequence[str],
    llm: Sequence[str] | None,
    library: Sequence[str] | None,
    adapter: Transliterator | None,
    scheme: str,
    *,
    language: str = "",  # AUTHORITIES[language] overrides adapter.authority (bn: llm)
) -> tuple[list[str] | None, bool]:
    """Pick line B by authority and report a mismatch (any token where agrees() is False) for translit_mismatch.
    An entry on the chosen side that is blank, or in the wrong script for the scheme (kana for
    ja.hiragana and ja.katakana, the Latin alphabet for every other scheme) while the other
    side's is right, comes from the other side; the mismatch stays. Under library authority an
    entry the LLM agrees with takes the LLM's capital first letter (Jimin)."""
```

Scheme ids (binding; default first). The default is the scheme used when a learning language names none (`LearningLanguage.scheme` is None) or names one the language does not offer; `GET /api/v1/transliteration/schemes` returns it as `defaultScheme` and lists it first:

| Languages | Adapter module | Schemes | Authority | PR |
|---|---|---|---|---|
| ru, uk, be, bg, sr, mk, kk, ky, tg, mn | `cyrillic` | `cyrillic.bgn_pcgn`, `cyrillic.scientific`, `cyrillic.iso9` | library | 22 |
| ko | `korean` | `ko.rr` (Revised Romanization by pronunciation; in-house rules on Hangul jamo unless a D19-compliant library exists) | library | 22 |
| zh | `chinese` | `zh.pinyin` (Hanyu Pinyin with tone marks. pypinyin, the only established Pinyin library, has had no release since 2025-07-20 and fails D19; the cross-check reads `unihan_mandarin.txt`, package data from the Unihan database regenerated by `scripts/gen_unihan_pinyin.py`, and flags a token only when the LLM's syllables are not among its characters' known readings; no extra needed; see 01-architecture.md D-A25) | llm | 22, FIX-TRANSLIT |
| yue | `chinese` | `yue.jyutping` (pycantonese) | llm | 22 |
| ja | `japanese` | `ja.hepburn`, `ja.kunrei`, `ja.hiragana`, `ja.katakana` (SudachiPy + SudachiDict core readings; in-house romaji writer following cutlet's conventions; fugashi, UniDic and cutlet's mojimoji fail D19) | llm | 22 |
| ar | `arabic` | `ar.ala_lc`, `ar.practical` (on LLM-vocalised tokens) | llm | 23 |
| he | `hebrew` | `he.sbl`, `he.practical` (on LLM-vocalised tokens) | llm | 23 |
| th | `thai` | `th.rtgs` (PyThaiNLP) | library | 23 |
| lo, km, my | `sea` | `lo.bgn_pcgn`, `km.ungegn`, `my.mlcts` | llm | 23 |
| hi, mr, ne, sa, bn, pa, gu, or | `indic` | `indic.iast`, `indic.iso15919`, `indic.hk`, `indic.itrans` (indic-transliteration; schwa deletion for hi/mr/ne/pa/gu/bn; Bengali read through Devanagari so ব is b and য় ড় ঢ় compose in either Unicode form; Oriya ୱ is read as va and ୟ is IAST y; no Indic combining mark (a dotted circle) or zero-width joiner is ever left in line B, and a letter the library cannot map is kept, never dropped, and logged once. Bengali spelling does not show which final inherent vowels are spoken, and they are in the commonest verbs and adjectives (ছিল chhilo, করল korlo, হল holo, ভাল bhalo, বড় boro, ছোট chhoto, which the library reads chil, karal, hal, bhāl, bar̤, choṭ), so `registry.AUTHORITIES` gives bn LLM authority with the library as cross-check) | library (bn: llm) | 23, FIX-TRANSLIT |
| ta, te, kn, ml, si | `indic` | `indic.iso15919`, `indic.iast`, `indic.hk`, `indic.itrans` (ISO 15919 is the default, `DEFAULT_SCHEMES`: it tells short e and o from long ē and ō, which these scripts spell apart and IAST cannot; ḷ and ḻ in both Latin schemes) | library | 23, FIX-TRANSLIT |
| any other language whose script `needs_transliteration` | none | `llm.default` (when `transliteration.llm_fallback`) | llm | 22 |

Heavy libraries are in the `translit` extra and imported lazily (each adapter class lists the modules it needs in `requires: tuple[str, ...]`); a missing extra makes `get()` return None and the language falls back to `llm.default` with a job warning.

---

## 6. `parlarr.pipeline` (PR-10; logic modules PR-05; hybrid PR-18; transliterate stage PR-22)

### 6.1 Stage ids and protocol (`pipeline/runner.py`, `pipeline/stages/__init__.py`)

```python
class StageId(StrEnum):
    PROBE = "probe"
    SELECT = "select"
    TRANSCRIBE = "transcribe"
    ACQUIRE = "acquire"
    FUSE = "fuse"
    SEGMENT = "segment"
    CLEAN = "clean"
    TRANSLATE = "translate"
    TRANSLITERATE = "transliterate"
    VERIFY = "verify"
    RENDER = "render"
    WRITE = "write"


GENERATE_STAGES: tuple[StageId, ...]  # the order above
STAGE_WEIGHTS: dict[StageId, int]  # 01-architecture §4.3


class Stage(Protocol):
    id: ClassVar[StageId]
    artefacts: ClassVar[
        tuple[str, ...]
    ]  # work-dir files that prove completion (validated on resume)

    def applies(self, ctx: StageContext) -> bool: ...
    async def run(
        self, ctx: StageContext
    ) -> dict[str, Any] | None: ...  # summary -> job_stages.data


STAGES: dict[StageId, Stage]  # explicit dict; PR-18 adds FUSE, PR-22 adds TRANSLITERATE
```

### 6.2 StageContext (`pipeline/context.py`)

```python
class PipelineSnapshot(CamelModel):  # stored (secrets stripped) in jobs.snapshot
    languages: LanguagesSettings
    media_management: MediaManagementSettings
    sources: SourcesSettings
    processing: ProcessingSettings
    transcription: TranscriptionSettings
    translation: TranslationSettings
    output_style: OutputStyleSettings
    # PR-22 adds `transliteration: TransliterationSettings | None = None` here (PR-22 edit).


class StageContext:
    job: JobContext
    payload: GeneratePayload
    snapshot: PipelineSnapshot  # with live secrets re-injected
    work: WorkDir
    stage: StageId
    language: Language | None  # set by select
    plan: SourcePlan | None  # set by select (read from plan.json on resume)

    def progress(
        self,
        fraction: float,
        message: str = "",
        *,
        done: int | None = None,
        total: int | None = None,
    ) -> None: ...
    async def checkpoint(self) -> None: ...
    async def ensure_budget(
        self, estimate_microusd: int | None, model: str | None = None
    ) -> None: ...
    async def record_usage(
        self,
        task: Literal["translation", "fusion", "review", "transcription"],
        provider: str,
        model: str,
        usage: TokenUsage,
        *,
        audio_ms: int = 0,
    ) -> None: ...
    def warn(self, code: str, message: str) -> None: ...
    def resource(self, name: Resource) -> AbstractAsyncContextManager[None]: ...
    async def translator(self) -> Translator: ...  # built once per job from the snapshot
    async def transcriber(self) -> Transcriber | None: ...


class WorkDir:
    root: Path

    def path(self, name: str) -> Path: ...
    def exists(self, name: str) -> bool: ...
    def write_json(self, name: str, value: BaseModel | Sequence[BaseModel]) -> None: ...  # atomic
    def read_model[T: BaseModel](self, name: str, model: type[T]) -> T: ...
    def read_list[T: BaseModel](self, name: str, model: type[T]) -> list[T]: ...
```

### 6.3 Artefacts (work dir, relative names)

| File | Type | Stage |
|---|---|---|
| `probe.json` | `ProbeResult` | probe |
| `plan.json` | `SourcePlan` | select |
| `coverage_reference.json` | `list[PreparedCue]` | select (Whisper primary with a text track holding dialogue) |
| `audio/chunk_NNN.flac` / `.opus` | audio | transcribe |
| `transcript/chunk_NNN.json` | `Transcript` (absolute times) | transcribe |
| `audio/gap_<start>_<end>.flac` / `.opus` | audio (an unheard stretch re-sent, issue #39) | transcribe (Whisper primary) |
| `transcript/gap_<start>_<end>.json` | `Transcript` (absolute times, the whole clip's answer) | transcribe (Whisper primary) |
| `transcript.json` | `Transcript` | transcribe |
| `source_cues.json` | `list[SourceCue]` | acquire |
| `native_reference.json` | `list[SourceCue]` | acquire (reference mode) |
| `fuse/batch_NNN.json` | `FusionResult` | fuse |
| `fused.json` | `list[PreparedCue]` | fuse |
| `segmented.json` | `list[PreparedCue]` | segment |
| `prepared.json` | `list[PreparedCue]` | clean |
| `translate/batch_NNN.json` | `BatchResult` | translate |
| `translated.json` | `list[Cue]` | translate |
| `transliterated.json` | `list[Cue]` | transliterate |
| `verified.json` | `list[Cue]` | verify |
| `verify_report.json` | `VerifyReport` | verify |
| `render/<target name>` | text | render |

Each stage reads the newest available upstream artefact (`transliterated.json` if present else `translated.json`; `fused.json` if present else `source_cues.json`/`transcript.json`).

### 6.4 Models (`pipeline/models.py`)

```python
class PreparedCue(SourceCue):
    original_text: str | None = None  # text before fusion (subtitle text in hybrid)
    whisper_text: str | None = None
    confidence: float | None = None
    flags: list[
        str
    ] = []  # CueFlag values set before translation (music, sdh_stripped, low_confidence)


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
    # audio track to transcribe (language-tagged match, else default)
    audio_stream_index: int | None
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
```

### 6.5 Logic modules (PR-05; pure, sync)

```python
# pipeline/segment.py   (port of prep_whisper.py)
def filter_segments(
    segments: Sequence[TranscriptSegment], config: HallucinationConfig
) -> list[TranscriptSegment]:
    """Drop segments with no letters, junk_patterns matches, or no_speech_prob > x with avg_logprob < y;
    collapse exact back-to-back repeats. Never drop on compression_ratio (lesson 5)."""


def segment_transcript(
    transcript: Transcript, seg: SegmentationConfig, hall: HallucinationConfig
) -> list[SourceCue]:
    """Words -> cues: break on gap > gap_split_ms, chars > max_chars_per_line * max_lines, duration > max_duration_ms,
    or sentence end after sentence_end_min_chars; apply min_duration_ms without overlapping the next cue (−50 ms)."""


def batch_ranges(count: int, size: int) -> list[tuple[int, int]]:
    """Consecutive inclusive index ranges of at most size items."""


# pipeline/clean.py
def is_music(text: str) -> bool: ...
def strip_sdh(
    text: str,
) -> str: ...  # [..], (..), *..* sound tags (not masked "m*rde"), "NAME:" labels; keeps dialogue
def clean_cues(
    cues: Sequence[PreparedCue], config: CleaningConfig, junk_patterns: Sequence[str]
) -> list[PreparedCue]:
    """Drop or flag music (CueFlag.music), drop credits/junk and empty cues, strip SDH (CueFlag.sdh_stripped); reindex nothing (indices stay stable)."""


# pipeline/merge.py   (port of merge.py)
def merge_batches(
    prepared: Sequence[PreparedCue], translated: Iterable[TranslatedCue], *, unspaced: bool
) -> tuple[list[Cue], list[int]]:
    """Attach timings, confidence, flags (+ source_fixed) and original/whisper text; return cues and missing indices.
    source = tokens joined by " " (or "" for scripts written without spaces)."""


# pipeline/verify.py
def source_similarity(a: str, b: str) -> float:
    """difflib ratio over casefolded letters only (str.isalpha), any script."""


class VerifyIssue(CamelModel):
    index: int
    code: Literal[
        "missing", "bad_index", "empty_field", "translit_length", "low_similarity", "duplicate_run"
    ]
    message: str


class VerifyReport(CamelModel):
    cue_count: int
    issues: list[VerifyIssue]
    passed: bool  # no blocking issue (missing, bad_index, empty_field, translit_length)


# empty_field "lit": a blank gloss, or no gloss although a token contains a letter (as validate_batch)
# unless the cue is flagged needs_gloss
def verify(
    prepared: Sequence[PreparedCue], cues: Sequence[Cue], config: VerifyConfig
) -> VerifyReport: ...


def left_out(cue: Cue) -> list[str]:
    """The lines fill_in leaves out: "gloss" (empty or missing gloss line), "transliteration" (blank or misaligned)."""


def fill_in(cue: Cue) -> Cue:
    """The cue with the lines left_out names removed (gloss line: lit []; transliteration: translit None) and the
    flag needs_gloss. Empty tokens or an empty translation stay (verification still fails)."""
```

Verify stage behaviour (PR-10): blocking issues and `low_similarity`/`duplicate_run` cues are re-translated with the review model in one batch; the cues that still have a blocking issue are asked again, up to two more passes, stopping early when none is left. Each pass runs `checkpoint()` and `ensure_budget()` for its cues only, records its usage (`review`), applies line B and verifies again. Afterwards, when every remaining blocking issue is `empty_field` or `translit_length` and at most max(5, 2 % of the cues) cues have one, those cues go through `fill_in` (gloss line or transliteration line left out, flag `needs_gloss`, listed under "Flagged for review"), the stage adds a `needs_gloss` job warning naming them and, for each, the missing line (gloss or transliteration) and `GenerateResult.needs_gloss_count` reports them; cues whose tokens or translation are empty still fail. Any `missing` or `bad_index` issue, or more such cues, fails the job (`validation_failed`). `low_similarity` cues get `contamination_suspect`, `duplicate_run` cues get `low_confidence`. Then the cue set is persisted (`pipeline/cuestore.py`).

### 6.6 Hybrid (PR-18)

```python
# pipeline/align.py
class AlignedCue(CamelModel):
    cue: SourceCue  # subtitle cue (boundaries kept)
    words: list[Word]
    whisper_text: str
    agreement: float  # source_similarity(whisper_text, cue.text)


def align(
    transcript: Transcript, cues: Sequence[SourceCue], *, max_offset_ms: int
) -> tuple[list[AlignedCue], list[Word]]:
    """Assign each word to the cue whose [start - max_offset, end + max_offset] contains the word midpoint
    (nearest cue centre on ties); return aligned cues and unmatched words."""
```

Fuse stage: fused text from `fuse_batch`; timing = first/last aligned word (fallback: subtitle timing), at least `min_duration_ms`; `confidence = agreement`; `low_confidence` below `sources.hybrid.min_confidence`; `original_text` = subtitle text; `whisper_text` = aligned words. Subtitle cues with no words keep their text and timing with `confidence = 0.0` (Whisper skipped singing). Unmatched words are segmented with `segment_transcript` into extra cues flagged `low_confidence` (`confidence = None`). Indices are renumbered in time order before `fused.json` is written. After writing it, the stage reports where Whisper heard nothing (issue #40): `pipeline.align.unheard_runs` gives the runs of consecutive subtitle cues without words, and a run of at least 2 cues (a lone one only counts in the stage data's `unheardCues`) spans from its first start to its latest end. The five longest runs each get a job warning `hybrid_unheard`, listed in time order: `Whisper heard nothing from mm:ss to mm:ss; the subtitle's N lines were used`; the remaining runs share one more: `Whisper also heard nothing in N shorter stretches; the subtitle's N lines were used there`. They are written after the last batch, so a run resumed after a budget pause does not repeat them. Times use `pipeline.stages.transcribe.clock` (`mm:ss`), like the transcribe warnings.

### 6.7 Selection, outputs, cue store (PR-10)

```python
# pipeline/select.py (title-level lookups without a PR-12 dependency, D-A4)
@dataclass(frozen=True)
class TitleOverrides:
    language_override: str | None = None
    original_language: str | None = None
    layout_override: LayoutMode | None = None
    title_priority: list[SourcePriorityItem] | None = None  # title source_priority_override
    # owning connection's source_priority_override
    connection_priority: list[SourcePriorityItem] | None = None
    title: str | None = None  # $title of the prompts (section 4.5); None outside the library


TitleOverrideLookup = Callable[
    [str, AsyncSession], Awaitable[TitleOverrides]
]  # video_path -> overrides


def set_title_override_lookup(lookup: TitleOverrideLookup) -> None:
    ...
    # PR-10's default lookup returns TitleOverrides() (no overrides); PR-16 registers library.overrides at start-up
    # (one line in library/jobs.py). resolve_language, effective_priority and the layout choice read only this lookup.


# pipeline/language.py
async def resolve_language(
    payload: GeneratePayload,
    probe: ProbeResult,
    languages: LanguagesSettings,
    session: AsyncSession,
) -> Language: ...  # 01-architecture §4.4; raises code "language_unresolved"
# pipeline/select.py
async def build_plan(
    probe: ProbeResult,
    language: Language,
    priority: Sequence[SourcePriorityItem],
    snapshot: PipelineSnapshot,
    *,
    transcription_ok: bool,
    bazarr: BazarrLookup | None,
    force_kind: SourceKind | None,
    force_track: TrackRef | None,
    work_dir: Path | None,
) -> SourcePlan: ...
async def effective_priority(
    video_path: str, session: AsyncSession, default: Sequence[SourcePriorityItem]
) -> list[SourcePriorityItem]: ...
async def preview_plan(
    video_path: str, language: str | None, session: AsyncSession
) -> tuple[ProbeResult, list[TrackVerdict], SourcePlan | None]:
    """Probe (cached in probe_results unless size/mtime changed), gate, plan; used by GET /probe and title detail.
    The gate reads the text sidecars (sidecar_cues); embedded text tracks are judged on metadata and their
    verdicts are provisional (TrackVerdict.provisional)."""


# pipeline/outputs.py
def target_paths(
    video_path: Path,
    language: Language,
    layouts: Sequence[Literal["inline", "column"]],
    mm: MediaManagementSettings,
    native: str,
) -> dict[str, Path]: ...  # key "inline"/"column"/"srt"
async def write_outputs(
    files: Mapping[Path, bytes],
    *,
    video_path: Path,
    language: str,
    job_id: int | None,
    cue_set_id: int,
    explicit: bool,
    mm: MediaManagementSettings,
    session: AsyncSession,
) -> list[GeneratedFileInfo]: ...  # 01-architecture §5
async def delete_output(
    file_id: int, session: AsyncSession
) -> bool: ...  # False if modified (row dropped only)
async def rename_outputs(
    old_video: Path, new_video: Path, session: AsyncSession
) -> list[GeneratedFileInfo]: ...
# pipeline/cuestore.py
async def save_cue_set(
    video_path: str,
    language: str,
    job_id: int | None,
    plan: SourcePlan,
    cues: Sequence[Cue],
    session: AsyncSession,
) -> int: ...
async def load_cues(cue_set_id: int, session: AsyncSession) -> list[Cue]: ...
async def update_cue(
    cue_set_id: int, index: int, update: CueUpdate, session: AsyncSession
) -> Cue: ...  # PR-19; CueUpdate is pipeline.models.CueUpdate (§13.2)
```

`GeneratedFileInfo` is defined in `parlarr.core.events` (§9) and reused here.

Job warnings of the `select` stage (issue #37):

- `transcription_unavailable`: the transcription check failed, so the plan was rebuilt without
  Whisper and Hybrid; the message is the check's message.
- `hybrid_skipped`: the priority list chose the source (no forced `source`), the plan's primary
  is Whisper and Hybrid is enabled and ranked above Whisper. The message is "Hybrid was not used,
  so this job uses Whisper alone: " followed by Hybrid's skipped reason. That reason names every
  text kind in list order: a disabled kind as `<kind>: disabled`, an enabled one with its own
  reason, including the gate rejections of same-language text and image tracks (an image track
  says it needs OCR) and whether Bazarr was asked (`no Bazarr connection is configured`, or
  `Bazarr has no <language> subtitle for this file`). It is added after the model check, so a
  job that pauses there and resumes warns once.
  A transcription fallback during the job (`transcription_fallback`) drops it: the new plan has
  no Whisper, and the fallback warning names the source the job continues with.

---

## 7. `parlarr.renderer` (PR-05; column PR-20; preview PR-21)

Style config: `OutputStyleSettings` (and `LayoutMode`) in `parlarr/settings/sections/output_style.py`.

```python
# renderer/ass.py
PLAY_RES: tuple[int, int] = (1920, 1080)


def ass_time(ms: int) -> str: ...  # "H:MM:SS.cc", truncated to centiseconds like the prototype
def ass_color(rgb: str, alpha: int = 0) -> str: ...  # "#RRGGBB" -> "&HAABBGGRR" (styles)
def tag_color(rgb: str) -> str: ...  # "#RRGGBB" -> "&HBBGGRR&" (override tags)
def escape_text(
    text: str,
) -> str: ...  # "{" -> "(", "}" -> ")", "\\" -> "\\" + U+2060, newlines -> space
def script_header(
    style: OutputStyleSettings, *, title: str | None, fonts_section: str = ""
) -> str: ...


# renderer/style.py
@dataclass(frozen=True)
class PalettePreset:
    id: str  # "parlarr": the colour-blind-safe default, the only preset (brief D13)
    name: str
    colors: tuple[str, ...]  # "#RRGGBB"
    colorblind_safe: bool


PRESETS: tuple[PalettePreset, ...]  # (PalettePreset("parlarr", ..., DEFAULT_PALETTE, True),)


def token_color(
    palette: Sequence[str], token_index: int
) -> str: ...  # palette[token_index % len(palette)]
def srgb_to_lab(rgb: str) -> tuple[float, float, float]: ...
def ciede2000(lab1: tuple[float, float, float], lab2: tuple[float, float, float]) -> float: ...
def simulate_cvd(
    rgb: str, kind: Literal["protan", "deutan", "tritan"]
) -> str: ...  # Machado et al. 2009, severity 1.0; clipped to [0,1], rounded to 8-bit #RRGGBB
def adjacent_min_distance(
    colors: Sequence[str], kind: Literal["protan", "deutan", "tritan"] | None = None
) -> float: ...  # cyclic neighbours
def contrast_ratio(a: str, b: str) -> float: ...  # WCAG 2.x


# renderer/inline.py   (port of make_ass.py)
def render_inline(
    cues: Sequence[Cue],
    style: OutputStyleSettings,
    *,
    language: Language,
    fonts: FontResolver,  # families and overrides per line, fallback runs, [Fonts] subsets
    title: str | None = None,
) -> str: ...
# renderer/srt.py
def render_srt(
    cues: Sequence[Cue],
) -> str: ...  # per cue: A, B (if translit), C (glosses in lit order), D; no styling


# renderer/fonts.py (PR-20)
DEFAULT_FONTS: dict[str, str]  # keys: Script values and language codes; "default": "Noto Sans"


class FontInfo(CamelModel):
    family: str
    scripts: list[str]
    file: str | None  # basename of the resolved font file
    available: bool


class FontResolver:
    def __init__(self, font_dirs: Sequence[Path], overrides: Mapping[str, str]) -> None: ...
    def family_for(
        self, language: Language, script: Script, *, default: str = "Noto Sans"
    ) -> str: ...  # override(language) > override(script) > DEFAULT_FONTS > default
    def measure(
        self, text: str, family: str, size: float, *, bold: bool = False, italic: bool = False
    ) -> float: ...
    def font_file(
        self, family: str, *, bold: bool = False, italic: bool = False
    ) -> Path | None: ...
    def available(self) -> list[FontInfo]: ...


def embed_fonts_section(
    fonts: Iterable[tuple[str, bytes]],
) -> str: ...  # "[Fonts]" with ASS font encoding of subsetted files


# renderer/column.py (PR-20)
def render_column(
    cues: Sequence[Cue],
    style: OutputStyleSettings,
    *,
    language: Language,
    fonts: FontResolver,
    title: str | None = None,
) -> str: ...


# renderer/preview.py (PR-21)
async def render_preview(
    ass_text: str,
    *,
    out_png: Path,
    video_path: Path | None = None,
    position_ms: int = 0,
    timeout: float = 30,
) -> Path: ...  # ffmpeg + libass; neutral #404040 1920x1080 background if no video


SAMPLE_CUES: dict[str, list[Cue]]  # invented sample cues per script group (PR-21)
```

Rendering rules:
- Lines top to bottom: A source (per-token colours, `source_size`, bold per `source_bold`), B transliteration (if any; per-token colours, `translit_size`, upright), C gloss (`gloss_size`, italic per `gloss_italic`, each gloss coloured like its token), D natural (`natural_color`, `natural_size`).
- Inline: one `Dialogue` per cue, style `Learn` (prototype header values), lines joined with `\N`; colour via `{\c&HBBGGRR&}` before each word; `\fn` switches to each line's family from `FontResolver.family_for` (overrides from `output_style.fonts`; the style font Arial is the default for Latin, Cyrillic and Greek, except that with `embed_fonts` on and Arial not installed those lines take the embedded `DEFAULT_FAMILY` Noto Sans, since libass drops an event whose font it cannot load), plus `\fn` to the fallback font for each run of characters the family lacks, as in the column layout; a `[Fonts]` section of subsets when `embed_fonts` is on. Tokens joined by a space (unspaced scripts: space only if `space_unspaced_scripts`).
- Column (PR-20): columns = tokens; gloss of a column = its `lit` glosses joined by spaces in `lit` order; width = max(measured A, B, C) + `column_gap_px`; columns wrap greedily into rows of at most `max_width_pct` of 1920; each row centred; rows stacked upward from line D at `margin_v`; each text placed with `{\an2\pos(x,y)}`; RTL languages fill each row right to left; backing box as a `\p1` drawing on layer 0 with text on layer 1.
- Golden snapshots (`tests/fixtures/golden/`) use only invented cues; column snapshots use OFL fonts committed under `tests/fixtures/fonts/` (subsetted, with `OFL.txt`).
- Output is a pure function of the cues, the style and the explicit arguments: no wall-clock time, version string, random id or absolute path unless passed in as a parameter. A resumed job and an uninterrupted job therefore write identical bytes (`04-testing.md` D-T7, §11).

---

## 8. `parlarr.jobs` (PR-09)

### 8.1 Enums (`jobs/payloads.py`)

```python
class JobType(StrEnum):
    GENERATE = "generate"
    PROBE = "probe"
    LIBRARY_SYNC = "library_sync"
    AUTO_GENERATE = "auto_generate"
    RECOMMENDATIONS_REFRESH = "recommendations_refresh"
    BACKUP = "backup"
    UPDATE_CHECK = "update_check"
    CLEANUP = "cleanup"
    USAGE_PING = "usage_ping"  # brief D22
    MODEL_CHECK = "model_check"  # issue #11


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Lane(StrEnum):
    MEDIA = "media"
    PROBE = "probe"
    SYSTEM = "system"


class Resource(StrEnum):
    FFMPEG = "ffmpeg"
    TRANSCRIPTION = "transcription"
    TRANSLATION = "translation"


class Priority(IntEnum):
    LOW = -10
    NORMAL = 0
    HIGH = 10


class RequestedBy(StrEnum):
    UI = "ui"
    API = "api"
    WEBHOOK = "webhook"
    RULE = "rule"
    SCHEDULE = "schedule"
    CLI = "cli"
    SYSTEM = "system"


class PauseReason(StrEnum):
    USER = "user"
    BUDGET_JOB = "budget_job"
    BUDGET_DAILY = "budget_daily"
    BUDGET_MONTHLY = "budget_monthly"
    PRICE_UNKNOWN = "price_unknown"
    MODEL_UNAVAILABLE = "model_unavailable"  # issue #11: a model the provider no longer offers


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
```

### 8.2 Payloads

```python
class GeneratePayload(CamelModel):
    video_path: str
    language: str | None = None
    layout: LayoutMode | None = None  # None = title override, else output_style.layout
    source: SourceKind | None = None  # force a kind
    track: TrackRef | None = None  # force a track
    regenerate: bool = False  # explicit user regenerate (may replace own files)
    from_cue_set_id: int | None = None  # re-render only
    title_kind: Literal["movie", "episode"] | None = None
    title_id: int | None = None  # movies.id / episodes.id
    rule_id: int | None = None


class ProbePayload(CamelModel):
    video_path: str
    languages: list[str] = []  # gate verdicts to compute (default: learning languages)


class LibrarySyncPayload(CamelModel):
    connection_id: int | None = None  # None = all enabled sonarr/radarr connections
    full: bool = False
    series_arr_id: int | None = None  # single-item sync (webhooks)
    movie_arr_id: int | None = None


class AutoGeneratePayload(CamelModel):
    trigger: Literal["import", "schedule", "manual"]
    rule_id: int | None = None  # None = all enabled rules for the trigger
    media_file_id: int | None = None  # import trigger


class TaskPayload(CamelModel):
    manual: bool = False


JOB_TYPES: dict[
    JobType, tuple[Lane, type[CamelModel]]
]  # lane and payload model per type (01-architecture §4.1)
```

### 8.3 Queue API (`jobs/queue.py`, `jobs/registry.py`)

```python
class JobRef(CamelModel):
    id: int
    created: bool  # False = an active duplicate was returned
    status: JobStatus


async def enqueue(
    job_type: JobType,
    payload: CamelModel,
    *,
    title: str,
    requested_by: RequestedBy,
    priority: int = Priority.NORMAL,
    video_path: str | None = None,
    language: str | None = None,
    dedupe_key: str | None = None,
    not_before: datetime | None = None,
) -> JobRef:
    """Insert a queued job (dedupe on active_key, 01-architecture §4.9), publish job.created, wake the lane."""


async def enqueue_generate(
    payload: GeneratePayload,
    *,
    title: str,
    requested_by: RequestedBy,
    priority: int = Priority.NORMAL,
    respect_blocklist: bool = True,
) -> JobRef | None:
    """None when (video_path, language) is blocklisted and respect_blocklist is True."""


async def cancel(job_id: int) -> JobSummary: ...
async def pause(job_id: int) -> JobSummary: ...
async def resume(job_id: int, *, override_budget: bool = False) -> JobSummary: ...
async def retry(job_id: int, *, from_scratch: bool = False) -> JobSummary: ...
async def set_priority(job_id: int, priority: int) -> JobSummary: ...
async def remove(job_id: int) -> None: ...  # terminal jobs only; deletes the work dir
async def recover() -> int: ...  # start-up crash recovery; returns jobs requeued
async def run_inline(
    job_type: JobType,
    payload: CamelModel,
    *,
    title: str,
    on_progress: Callable[[JobProgress], None],
) -> JobSummary:
    """CLI: create the job already claimed by this process and run its handler in the foreground."""


async def is_blocklisted(video_path: str, language: str | None) -> bool: ...


class JobHandler(Protocol):
    async def __call__(
        self, ctx: JobContext
    ) -> CamelModel | None: ...  # return value -> jobs.result


def register(job_type: JobType, handler: JobHandler) -> None: ...
def has_handler(job_type: JobType) -> bool: ...


# jobs/scheduler.py
def register_task(
    name: str,
    job_type: JobType,
    *,
    title: str,
    interval_minutes: int,
    enabled: bool = True,
    first_run_minutes: int | None = None,  # first run after the row is created; None = one interval
    jitter_minutes: int = 0,  # each next run is one interval plus a random 0..jitter_minutes later
    rerun_on: tuple[str, ...] = (),  # settings sections whose save runs the task at once
) -> None: ...  # update_check: first_run_minutes=5, so the first check follows the first start-up;
# usage_ping (D22): first_run_minutes=5, jitter_minutes=60
# model_check (#11): first_run_minutes=15, rerun_on=("translation",)
async def run_task_now(name: str) -> JobRef: ...
```

### 8.4 JobContext, exceptions, costs (`jobs/context.py`, `jobs/costs.py`)

```python
class JobCancelled(Exception): ...


class JobPauseRequested(Exception): ...


class ShutdownRequested(Exception): ...


class BudgetPaused(Exception):
    def __init__(
        self, reason: PauseReason, decision: BudgetDecision | None = None, model: str | None = None
    ) -> None: ...


class StageState(CamelModel):
    stage: str
    position: int
    status: StageStatus
    attempt: int
    data: dict[str, Any] | None


class BatchState(CamelModel):
    batch_index: int
    status: StageStatus
    first_item: int
    last_item: int
    attempt: int


class JobContext(Protocol):
    job_id: int
    job_type: JobType
    payload: CamelModel
    attempt: int
    title: str

    @property
    def work_dir(self) -> Path: ...  # /config/work/<job id>, created on first access
    @property
    def snapshot(self) -> dict[str, Any] | None: ...
    async def save_snapshot(self, data: dict[str, Any]) -> None: ...
    def progress(
        self,
        *,
        stage: str | None,
        stage_progress: float,
        overall: float,
        message: str = "",
        done: int | None = None,
        total: int | None = None,
    ) -> None: ...  # throttled (01-architecture §4.9)
    # Expected seconds of the stages still to run; seeds the ETA (issue #174, 01-architecture §4.9)
    def set_estimate(self, stage_seconds: Mapping[str, float]) -> None: ...
    # raises JobCancelled / JobPauseRequested / ShutdownRequested
    async def checkpoint(self) -> None: ...
    def resource(self, name: Resource) -> AbstractAsyncContextManager[None]: ...
    async def ensure_budget(
        self, estimate_microusd: int | None, model: str | None = None
    ) -> None: ...  # raises BudgetPaused; model names it in a price_unknown pause
    async def record_usage(self, entry: UsageEntry) -> int | None: ...  # returns cost_microusd
    def warn(self, code: str, message: str, *, stage: str | None = None) -> None: ...
    def drop_warning(self, code: str) -> None: ...  # removes every warning with that code
    async def stages(self) -> list[StageState]: ...
    async def init_stages(self, stages: Sequence[str]) -> None: ...  # idempotent
    async def set_stage(
        self,
        stage: str,
        status: StageStatus,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None: ...
    async def batches(self, stage: str) -> list[BatchState]: ...
    async def plan_batches(
        self, stage: str, ranges: Sequence[tuple[int, int]]
    ) -> list[BatchState]: ...  # idempotent
    async def set_batch(
        self,
        stage: str,
        index: int,
        status: StageStatus,
        *,
        usage: TokenUsage | None = None,
        cost_microusd: int | None = None,
        error: str | None = None,
    ) -> None: ...


class BudgetScope(StrEnum):
    JOB = "job"
    DAILY = "daily"
    MONTHLY = "monthly"


class BudgetDecision(CamelModel):
    allowed: bool
    scope: BudgetScope | None  # the cap that would be exceeded
    limit_usd: float | None
    spent_usd: float
    estimate_usd: float | None


class UsageEntry(CamelModel):
    job_id: int | None
    task: Literal["translation", "fusion", "review", "transcription"]
    provider: str
    model: str
    usage: TokenUsage
    audio_ms: int = 0
    cost_microusd: int | None  # computed by the caller with translate.cost; None = unknown price


class CostSummary(CamelModel):
    today_usd: float
    month_usd: float
    total_usd: float
    daily_limit_usd: float | None
    monthly_limit_usd: float | None
    job_limit_usd: float | None
    by_model: list[
        dict[str, Any]
    ]  # [{provider, model, costUsd, inputTokens, outputTokens}] this month
    unknown_price_calls: int  # this month


class CostService:
    async def check(self, *, job_id: int, estimate_microusd: int | None) -> BudgetDecision: ...
    async def record(self, entry: UsageEntry) -> int | None: ...
    async def summary(self) -> CostSummary: ...
```

---

## 9. Events (`parlarr.core.events`, PR-03 implements every model)

Envelope on the bus and the WebSocket: `{"type": "<event type>", "data": {...}}`. Payload models (CamelModel):

```python
class JobSummary(CamelModel):  # also the REST JobResource
    id: int
    type: str
    lane: str
    status: str
    priority: int
    title: str
    video_path: str | None
    language: str | None
    requested_by: str
    attempt: int
    max_attempts: int
    current_stage: str | None
    progress: float
    progress_message: str | None
    eta_seconds: int | None
    pause_reason: str | None
    error_code: str | None
    error_message: str | None
    cost_usd: float
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    not_before: datetime | None


class JobEvent(CamelModel):
    job: JobSummary


class JobProgress(CamelModel):
    job_id: int
    status: str
    stage: str | None
    stage_index: int | None
    stage_count: int | None
    stage_progress: float
    overall: float
    message: str
    done: int | None
    total: int | None  # "batch 3/8"
    eta_seconds: int | None
    cost_usd: float


class CostUpdated(CamelModel):
    job_id: int | None
    job_cost_usd: float | None
    today_usd: float
    month_usd: float


class BudgetCapReached(CamelModel):
    scope: Literal["job", "daily", "monthly", "price_unknown"]
    limit_usd: float | None
    spent_usd: float
    estimate_usd: float | None
    job_id: int | None
    job_title: str | None
    model: str | None = None  # price_unknown: the model without a price


class TaskEvent(CamelModel):
    name: str
    job_id: int
    status: str


class GeneratedFileInfo(CamelModel):
    id: int
    path: str
    kind: Literal["ass", "srt"]
    layout: Literal["inline", "column"] | None
    language: str


class OutputWritten(CamelModel):
    job_id: int | None
    video_path: str
    language: str
    files: list[GeneratedFileInfo]
    title_kind: str | None
    title_id: int | None


class OutputDeleted(CamelModel):
    video_path: str
    paths: list[str]


class CueSetUpdated(CamelModel):
    cue_set_id: int
    video_path: str
    language: str
    edited_indexes: list[int]


class SyncStarted(CamelModel):
    connection_id: int | None
    full: bool


class SyncFinished(CamelModel):
    connection_id: int | None
    added: int
    updated: int
    removed: int
    errors: list[str]


class ItemChanged(CamelModel):
    kind: Literal["movie", "series", "episode", "media_file"]
    id: int
    change: Literal["added", "updated", "deleted", "renamed"]
    video_path: str | None
    previous_path: str | None


class MediaImported(CamelModel):
    connection_id: int
    media_file_id: int
    video_path: str
    title_kind: Literal["movie", "episode"]
    title_id: int
    is_upgrade: bool


class RecommendationItem(CamelModel):
    title_kind: Literal["movie", "series"]
    title_id: int
    title: str
    language: str
    score: float


class RecommendationsNew(CamelModel):
    count: int
    items: list[RecommendationItem]


class SettingsUpdated(CamelModel):
    section: str


class ConnectionsChanged(CamelModel):
    id: int
    kind: str
    change: Literal["created", "updated", "deleted"]


class SystemShutdown(CamelModel):
    restart: bool
```

| `EventType` value | Payload | Published by (PR) | Main consumers |
|---|---|---|---|
| `job.created` | `JobEvent` | jobs (09) | UI queue |
| `job.updated` | `JobEvent` | jobs (09) | UI queue/history |
| `job.progress` | `JobProgress` | jobs (09) | UI progress bars |
| `job.completed` | `JobEvent` | jobs (09) | UI, notifications (13), recommendations refresh (17) |
| `job.failed` | `JobEvent` | jobs (09) | UI, notifications (13) |
| `job.cancelled` | `JobEvent` | jobs (09) | UI |
| `cost.updated` | `CostUpdated` | jobs (09) | UI cost display |
| `budget.cap_reached` | `BudgetCapReached` | jobs (09) | UI banner, notifications (13) |
| `task.started` / `task.finished` | `TaskEvent` | jobs scheduler (09) | System → Tasks |
| `output.written` | `OutputWritten` | pipeline (10) | *arr rescan (12), media-server refresh (13), UI |
| `output.deleted` | `OutputDeleted` | pipeline (10) | UI |
| `cueset.updated` | `CueSetUpdated` | cue editor API (19) | UI |
| `library.sync_started` | `SyncStarted` | library (12) | UI |
| `library.sync_finished` | `SyncFinished` | library (12) | UI, recommendations refresh (17) |
| `library.item_changed` | `ItemChanged` | library (12) | probe-on-change (17), UI |
| `media.imported` | `MediaImported` | library webhooks (12) | auto-generate on import (17) |
| `recommendations.new` | `RecommendationsNew` | library (17) | notifications (13), UI |
| `settings.updated` | `SettingsUpdated` | settings (03) | limiter resize (09), log level (03), UI |
| `connections.changed` | `ConnectionsChanged` | integrations (12) | UI, client caches |
| `system.shutdown` | `SystemShutdown` | api (03) | UI reconnect banner |

---

## 10. `parlarr.settings` (PR-03)

```python
# settings/registry.py
@dataclass(frozen=True)
class SectionInfo:
    name: str
    title: str
    tab: str
    order: int
    model: type[CamelModel]


def load_sections() -> dict[str, SectionInfo]:
    """Import every module in parlarr.settings.sections and read NAME, TITLE, TAB, ORDER, MODEL."""


# settings/secrets.py
def mask(model: BaseModel) -> dict[str, Any]: ...  # by_alias dump; SecretStr -> None + "<field>Set"
def merge(incoming: Mapping[str, Any], stored: BaseModel) -> BaseModel:
    ...  # secrets: omitted/None keep, "" clears, value replaces;
    # non-secret fields: incoming is the full section (PUT replaces), so an omitted non-secret field takes its default; validates


def secret_values(model: BaseModel) -> list[str]: ...
def strip_secrets(model: BaseModel) -> dict[str, Any]: ...  # snapshot dump with secrets None


# settings/service.py
class SettingsService:
    async def get[T: CamelModel](self, model: type[T]) -> T: ...
    async def get_by_name(self, name: str) -> CamelModel: ...
    async def put(
        self, name: str, data: Mapping[str, Any]
    ) -> CamelModel: ...  # merge, validate, store, redact-register, publish
    def schema(self) -> dict[str, Any]: ...


async def init(sections: Mapping[str, SectionInfo]) -> SettingsService: ...
def get_service() -> SettingsService: ...  # also a FastAPI dependency
```

Section model classes (fields in `01-architecture.md` §6.2): `GeneralSettings`, `UiSettings` (03); `ProcessingSettings` (+ `SegmentationConfig`, `HallucinationConfig`, `CleaningConfig`, `VerifyConfig`), `OutputStyleSettings` (+ `LayoutMode`) (05); `SourcesSettings` (+ `SourceKind`, `SourcePriorityItem`, `QualityGateConfig`, `OcrConfig`, `HybridConfig`) (06); `TranscriptionSettings` (07); `TranslationSettings` (08); `JobsSettings`, `BudgetsSettings` (09); `LanguagesSettings` (+ `LearningLanguage`), `MediaManagementSettings` (10); `TransliterationSettings` (22).

API testers and health sources live in `api/testers.py`. PR-03 creates the file, and owner PRs add their registrations to it (add-only):

- `SECTION_TESTERS: dict[str, Callable[[CamelModel], Awaitable[CheckResult]]]`. PR-10 registers `transcription` (builds the transcriber and calls `check()`, plus `details.audioLeavesLocalNetwork`) and `translation` (`check()` of each provider used by `models.*`). Issue #7 registers `media_management` (`check_roots` in `settings/sections/media_management.py`): it checks that each library root exists, is readable and is writable by Parlarr, and returns `ok: false` when no roots are configured. The file system probe runs in one worker thread at a time under an 8 s bound (`probe_folders`, shared with `GET /connections/{id}/rootfolders`); a check that starts while another probe runs waits for it within the same 8 s bound (it starts no thread while waiting), and when a probe of a hung network share is still running at the deadline it returns `ok: false` with "The library roots did not answer (a network share may be hung)" (the root-folder endpoint answers `503 unavailable` with that message).
- `HEALTH_SOURCES: dict[str, Callable[[], Awaitable[list[HealthCheck]]]]`, keyed by the source label, with `HealthCheck` from `api/models.py` (C§13.2). A source returns zero or more entries. For an expected failure it returns an `error` entry instead of raising, and it makes only the outbound calls its checks need. PR-15's refresher runs every source (C§13.2). When a source raises or exceeds the 10 s timeout, the refresher records one `error` entry whose `source` is the dict key, so the failure stays attributable.
  - PR-03 registers `auth_health` (formerly `untrusted_proxy_health`) under the key `auth`. When the auth dependency first sees proxy headers from a peer outside `trusted_proxies`, it adds the peer address to `api/deps.py` `UNTRUSTED_PROXY_PEERS: set[str]` and logs one warning (A§12). The set lives until restart. The source returns one `warning` per recorded peer: `source="auth"`, message "proxy headers from untrusted peer <ip>; add it to trusted proxies".
  - Port forwarders (issue #122): every client a port forwarder passes on, even one from the internet, arrives from the forwarder's address, so `disabledForLocalAddresses` never skips the login for a client address in Docker Desktop's `192.168.65.0/24` (`api/auth.py` `DOCKER_DESKTOP_NETWORK`) or equal to a default gateway of the kernel routing tables (`/proc/net/route`, `/proc/net/ipv6_route`; read once, none where they are missing) unless the address is in `general.trusted_forwarders`. The check applies to the resolved client address (the direct peer, or the `X-Forwarded-For` client behind a trusted proxy), so a reverse proxy on the Docker host listed in `trusted_proxies` still forwards its LAN clients. A refused forwarder is added to `api/auth.py` `FORWARDER_PEERS: set[str]` (normalised address, until restart, at most 100) and logged once. While `authentication_required` is `disabledForLocalAddresses`, `auth_health` also returns one `warning` per recorded forwarder that is still not trusted: `source="auth"`, message "clients from <ip> still log in: it is a port forwarder (Docker Desktop or the default gateway), so every client it passes on looks local; add it to trusted port forwarders only if Parlarr's port is not reachable from outside your network". The General settings tab shows these `auth` warnings in its port-forwarder note (`03-ui.md` §5.11).
  - PR-12 registers `connection_health` under the key `connections`. It returns one entry per enabled connection, except notification connections, from its `IntegrationClient.check()`. A notifier's `check()` sends a real TEST notification (§11.5), and the refresher runs every 5 minutes and after every save, so notifiers are never in the health list; only `POST /connections/test` and `POST /connections/{id}/test` check them (issue #131). For the others: `source="connection:<name>"`; ok → `ok`; failure → `error` with the redacted message. It checks the connections concurrently (`asyncio.gather`), each under its own 8 s timeout, so one unreachable host cannot use up the refresher's 10 s budget. A connection that times out yields `error` with `source="connection:<name>"` and the message "no response within 8 s"; the other connections still report their own results. Kinds that PR-13 adds to `KINDS` are covered without another registration.

---

## 11. `parlarr.integrations` (PR-12; PR-13)

### 11.1 Connections (`integrations/connections.py`)

```python
class ConnectionCategory(StrEnum):
    LIBRARY = "library"
    SUBTITLES = "subtitles"
    MEDIA_SERVER = "media_server"
    NOTIFICATION = "notification"


class IntegrationClient(Protocol):
    async def check(self) -> CheckResult: ...
    async def aclose(self) -> None: ...


@dataclass(frozen=True)
class ConnectionKind:
    kind: str
    category: ConnectionCategory
    title: str
    model: type[CamelModel]
    factory: Callable[[CamelModel], IntegrationClient]


KINDS: dict[
    str, ConnectionKind
]  # PR-12: sonarr, radarr; PR-13: bazarr, jellyfin, emby, plex, webhook, discord, telegram, ntfy, gotify, email, apprise


class ConnectionRow(CamelModel):
    id: int
    kind: str
    name: str
    enabled: bool
    config: CamelModel
    created_at: datetime
    updated_at: datetime


class ConnectionStore:
    async def list(
        self,
        *,
        kind: str | None = None,
        category: ConnectionCategory | None = None,
        enabled_only: bool = False,
    ) -> list[ConnectionRow]: ...
    async def get(self, id: int) -> ConnectionRow: ...  # NotFound
    async def create(
        self, kind: str, name: str, enabled: bool, config: Mapping[str, Any]
    ) -> ConnectionRow: ...
    async def update(
        self, id: int, *, name: str, enabled: bool, config: Mapping[str, Any]
    ) -> ConnectionRow: ...  # secrets.merge
    async def delete(self, id: int) -> None: ...
    async def client(self, id: int) -> IntegrationClient: ...
```

Config models (all CamelModel; `allow_link_local: bool = False` on every one):

| Model | Kind(s) | Fields |
|---|---|---|
| `SonarrConfig`, `RadarrConfig` | sonarr, radarr | `base_url: str`, `api_key: SecretStr \| None`, `sync_enabled: bool = True`, `rescan_after_write: bool = True`, `tags_filter: list[str] = []` (sync only titles with one of these tags; empty = all), `source_priority_override: list[SourcePriorityItem] \| None = None` (declared by PR-12 with `x-widget: source-priority`, so PR-16's `library/overrides.py` reads it from the start; PR-18 only adds the widget file) |
| `BazarrConfig` | bazarr | `base_url`, `api_key: SecretStr \| None`, `search_on_missing: bool = True` |
| `JellyfinConfig`, `EmbyConfig` | jellyfin, emby | `base_url`, `api_key: SecretStr \| None`, `path_mappings: list[PathMapping] = []` (local → server) |
| `PlexConfig` | plex | `base_url`, `token: SecretStr \| None`, `path_mappings: list[PathMapping] = []` |
| `NotificationEvents` (mixin) | all notification kinds | `on_job_completed: bool = True`, `on_job_failed: bool = True`, `on_budget_cap: bool = True`, `on_new_recommendations: bool = False` |
| `WebhookNotifyConfig` | webhook | `url: SecretStr \| None`, `method: Literal["POST", "PUT"] = "POST"` |
| `DiscordConfig` | discord | `webhook_url: SecretStr \| None`, `username: str = "Parlarr"` |
| `TelegramConfig` | telegram | `bot_token: SecretStr \| None`, `chat_id: str`, `api_base_url: str = "https://api.telegram.org"` (self-hosted Bot API servers; tests point it at the mock) |
| `NtfyConfig` | ntfy | `server_url: str = "https://ntfy.sh"`, `topic: str`, `access_token: SecretStr \| None`, `priority: int = 3` |
| `GotifyConfig` | gotify | `server_url: str`, `app_token: SecretStr \| None`, `priority: int = 5` |
| `EmailConfig` | email | `smtp_host: str`, `smtp_port: int = 587`, `security: Literal["starttls", "ssl", "none"] = "starttls"`, `username: str = ""`, `password: SecretStr \| None`, `from_address: str`, `to_addresses: list[str]` |
| `AppriseConfig` | apprise | `server_url: str` (an Apprise API server, e.g. the `caronc/apprise-api` container), `urls: SecretStr \| None` (Apprise URLs separated by new lines, commas or spaces; a JSON list of strings is accepted too). Delivery: `POST {server_url}/notify/` with `{"urls", "title", "body", "type"}` through `core.http` (SSRF policy applies, D11). Parlarr does not depend on the `apprise` library. |

### 11.2 Sonarr/Radarr (`integrations/arr.py`, API v3, header `X-Api-Key`)

```python
class ArrClient:
    def __init__(self, config: SonarrConfig | RadarrConfig) -> None: ...
    async def check(self) -> CheckResult: ...  # GET /api/v3/system/status -> "Sonarr 4.x.y"
    async def root_folders(self) -> list[ArrRootFolder]: ...  # GET /api/v3/rootfolder
    async def tags(self) -> dict[int, str]: ...  # GET /api/v3/tag
    async def quality_profiles(self) -> dict[int, str]: ...  # GET /api/v3/qualityprofile
    async def media_cover(
        self, url_path: str
    ) -> tuple[bytes, str]: ...  # GET {base}{url} -> bytes, content type
    async def command(self, name: str, **body: Any) -> None: ...  # POST /api/v3/command
    async def aclose(self) -> None: ...


class SonarrClient(ArrClient):
    async def series(self) -> list[SonarrSeries]: ...  # GET /api/v3/series
    async def series_by_id(self, series_id: int) -> SonarrSeries: ...
    async def episodes(
        self, series_id: int
    ) -> list[SonarrEpisode]: ...  # GET /api/v3/episode?seriesId=
    async def episode_files(
        self, series_id: int
    ) -> list[SonarrEpisodeFile]: ...  # GET /api/v3/episodefile?seriesId=
    async def rescan_series(
        self, series_id: int
    ) -> None: ...  # command("RescanSeries", seriesId=...)


class RadarrClient(ArrClient):
    async def movies(self) -> list[RadarrMovie]: ...  # GET /api/v3/movie (includes movieFile)
    async def movie(self, movie_id: int) -> RadarrMovie: ...
    async def rescan_movie(self, movie_id: int) -> None: ...  # command("RescanMovie", movieId=...)
```

Resource models (`extra="ignore"`, every field optional except ids) use these *arr fields: series `id, title, sortTitle, year, path, tvdbId, imdbId, tmdbId, originalLanguage{id,name}, monitored, status, network, genres, ratings{votes,value}, tags[int], qualityProfileId, overview, images[{coverType,url,remoteUrl}], added, statistics{episodeFileCount,sizeOnDisk}, seasons[{seasonNumber,monitored}]`; episode `id, seriesId, seasonNumber, episodeNumber, title, airDateUtc, monitored, hasFile, episodeFileId`; episode file / movie file `id, path, relativePath, size, dateAdded, quality{quality{name}}, mediaInfo{audioLanguages, subtitles, runTime}, languages[{id,name}]`; movie `id, title, sortTitle, year, path, tmdbId, imdbId, originalLanguage, monitored, status, studio, genres, ratings{imdb{value,votes}, tmdb{value,votes}}, popularity, tags, qualityProfileId, overview, images, added, hasFile, movieFile`. `mediaInfo.audioLanguages`/`subtitles` are strings ("eng/fre" or "English / French"): split on `/`, strip, `get_language()` each. `runTime` "H:MM:SS" → ms. Radarr rating = TMDb if present else IMDb.

### 11.3 Bazarr (`integrations/bazarr.py`, PR-13; header `X-API-KEY`)

```python
class BazarrSubtitle(CamelModel):
    path: str | None
    language: str
    forced: bool
    hi: bool


class BazarrClient:
    async def check(self) -> CheckResult: ...  # GET /api/system/status
    async def episode_subtitles(
        self, sonarr_episode_id: int
    ) -> list[BazarrSubtitle] | None: ...  # GET /api/episodes?episodeid[]=; None = unknown item
    async def movie_subtitles(
        self, radarr_movie_id: int
    ) -> list[BazarrSubtitle] | None: ...  # GET /api/movies?radarrid[]=; None = unknown item
    async def search_episode(
        self,
        sonarr_series_id: int,
        sonarr_episode_id: int,
        language: str,
        *,
        forced: bool = False,
        hi: bool = False,
    ) -> None: ...  # PATCH /api/episodes/subtitles
    async def search_movie(
        self, radarr_movie_id: int, language: str, *, forced: bool = False, hi: bool = False
    ) -> None: ...  # PATCH /api/movies/subtitles
```

PR-13 checks these paths against the current Bazarr release's OpenAPI document and adjusts client and mock together.

`pipeline.select.BazarrLookup` (protocol defined by PR-10, which passes `bazarr=None`): `async def subtitles_for(video_path: str, language: str, *, search: bool) -> list[str]` (local paths of downloaded subtitles), resolving the Sonarr/Radarr ids from `media_files`/`episodes`/`movies`. PR-13 implements it as `integrations.bazarr.BazarrLookupImpl` and wires it into the `select` and `acquire` stages. As built: PR-10's `pipeline.select.BazarrLookup` protocol is `find(probe, language, work_dir) -> TrackRef | None`; `pipeline.stages.select.ConnectedBazarr` adapts `BazarrLookupImpl.subtitles_for` to it (a reference to the subtitle next to the video; `find(..., *, search)` searches only when `search` is True, which `build_plan` passes only while no primary is chosen, so only for Bazarr as the primary or the Hybrid reference, never for a display-only fallback (issue #130); no search when `work_dir` is None, so previews such as `GET /probe` list only; one job searches a language at most once, even when `select` rebuilds the plan), and `acquire` checks the file against `MAX_SUBTITLE_BYTES`, then copies it atomically into the job's `tracks/` folder before reading it. In Bazarr v1.6 the subtitle PATCH actions only queue a background job and answer 204 at once, so after a search `BazarrLookupImpl` lists the item again every `SEARCH_POLL_SECONDS` (5 s), calling the job's checkpoint before each poll, until the subtitle appears or `SEARCH_WAIT_SECONDS` (120 s) have passed; the mock models this by adding the subtitle only after a few list calls.

### 11.4 Media servers (`integrations/mediaservers.py`, PR-13)

```python
class MediaServerClient(Protocol):
    async def check(self) -> CheckResult: ...
    async def refresh_path(self, server_path: str) -> None: ...
```

Jellyfin: `GET /System/Info` (check); `POST /Library/Media/Updated` body `{"Updates": [{"Path": "<server path of the video>", "UpdateType": "Modified"}]}`; header `Authorization: MediaBrowser Token="<api key>"`. Emby: same endpoints with header `X-Emby-Token`. Plex: `GET /identity` (check); `GET /library/sections` (JSON, `Accept: application/json`) to find the section whose location is a prefix of the path, then `GET /library/sections/{key}/refresh?path=<url-encoded directory>`; header `X-Plex-Token`.

### 11.5 Notifications (`integrations/notifications.py`, PR-13)

```python
class NotificationEvent(StrEnum):
    JOB_COMPLETED = "job_completed"
    JOB_FAILED = "job_failed"
    BUDGET_CAP = "budget_cap"
    NEW_RECOMMENDATIONS = "new_recommendations"
    MODEL_RETIREMENT = "model_retirement"  # issue #11; toggle on_model_retirement, on by default
    TEST = "test"


class Notification(CamelModel):
    event: NotificationEvent
    title: str
    message: str
    job_id: int | None = None
    cost_usd: float | None = None
    url: str | None = None


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...
    async def check(self) -> CheckResult: ...  # sends a real TEST notification: Test endpoints only
    async def aclose(self) -> None: ...
```

Generic webhook body: `{"app": "Parlarr", "instanceName": ..., "event": ..., "title": ..., "message": ..., "jobId": ..., "costUsd": ..., "timestamp": ...}`. Email uses stdlib `smtplib` in a thread. Messages never contain secrets; paths appear only as the file name.

`model_retirement` (issue #11) is sent by the `model_check` task through `integrations.subscribers.notify`, once per newly found problem: "Translation model no longer offered: <id>" or "… deprecated: <id>", with the health warning's text as the message.

`check()` has no side-effect-free form: it sends the TEST notification, so only the explicit Test endpoints call it, never the health refresher (§10, issue #131). Amounts in messages use `format_usd` from this module, which matches the UI's `formatUsd`: 2 decimals at $1 or more, up to 4 significant digits below (`$0.001`, `$0.00042`). The `budget_cap` message names the cap, the amount spent, the limit and, when the event has one, the estimate that tripped it: "Jobs are paused because of the daily budget: $0.0004 spent of $0.001, and the next step's estimate of $0.00075 would go over it." The auto-rule guard's skip reasons (§12) format the estimate and the limit the same way.

### 11.6 Webhook payload models (`integrations/webhooks.py`)

See §15. Subscribers (`integrations/subscribers.py`): `output.written` → *arr rescan (PR-12; debounced 30 s per title; only `rescan_after_write`) and media-server `refresh_path` (PR-13); `job.completed`/`job.failed` (generate jobs only), `budget.cap_reached`, `recommendations.new` → notifiers whose toggles match (PR-13). Failures are logged and never fail the job.

---

## 12. `parlarr.library` (PR-12; PR-13; PR-17)

```python
# library/sync.py (PR-12)
class SyncResult(CamelModel):
    added: int
    updated: int
    removed: int
    errors: list[str]


class LibrarySync:
    async def sync(
        self, connection_id: int | None, *, full: bool, ctx: JobContext | None = None
    ) -> SyncResult:
        """Incremental: refetch the title list; refetch episodes/files only for titles whose fingerprint changed.
        Full: refetch everything. Paths mapped and resolved (01-architecture §8); unmappable files are skipped
        with an error entry. Publishes library.item_changed per change."""

    async def sync_series(self, connection_id: int, arr_series_id: int) -> SyncResult: ...
    async def sync_movie(self, connection_id: int, arr_movie_id: int) -> SyncResult: ...


# library/targets.py (PR-12)
class ResolvedTarget(CamelModel):
    video_path: str
    media_file_id: int
    title_kind: Literal["movie", "episode"]
    title_id: int
    title: str
    language: str | None
    layout: LayoutMode | None


async def resolve_targets(
    request: LibraryGenerateRequest, session: AsyncSession
) -> list[ResolvedTarget]: ...
async def enqueue_targets(
    targets: Sequence[ResolvedTarget],
    *,
    language: str | None,
    layout: LayoutMode | None,
    regenerate: bool,
    priority: int,
    requested_by: RequestedBy,
    respect_blocklist: bool,
) -> GenerateResponse: ...
def display_title(
    kind: Literal["movie", "episode"],
    title: str,
    year: int | None,
    season: int | None = None,
    episode: int | None = None,
    episode_title: str | None = None,
) -> str:
    ...
    # "Invented Show S01E02 · Episode Title" / "Invented Film (2021)"


# library/flags.py (PR-17)
class TextTrackStatus(StrEnum):
    FULL = "full"
    FORCED_ONLY = "forced_only"
    IMAGE_ONLY = "image_only"
    NONE = "none"
    UNKNOWN = "unknown"


class GenerationStatus(StrEnum):
    NONE = "none"
    QUEUED = "queued"
    RUNNING = "running"
    GENERATED = "generated"
    OUT_OF_DATE = "out_of_date"
    FAILED = "failed"


class TitleFlags(CamelModel):
    foreign: bool  # effective language != native
    learning_language: str | None  # matched learning language
    audio_languages: list[str]
    text_track: TextTrackStatus  # series: best status across episode files
    needs_whisper: bool  # no accepted text source
    generation: GenerationStatus  # series: worst across files that have outputs or jobs
    last_generated_at: datetime | None
    blocklisted: bool
    file_counts: dict[str, int] | None  # series only: counts per GenerationStatus value


async def compute_flags(
    titles: Sequence[tuple[Literal["movie", "series"], int]], session: AsyncSession
) -> dict[tuple[str, int], TitleFlags]: ...


# library/estimates.py (PR-17)
class ItemEstimate(CamelModel):
    cue_count: int
    cost_usd: float | None
    low_usd: float | None
    high_usd: float | None
    # transcription (history-based speed factor) + translation time + the worst-case wait of
    # a Bazarr search when the job would search
    duration_seconds: int
    source_kind: SourceKind | None
    # property, not serialised: duration_seconds per stage id (transcribe, translate, and the
    # Bazarr search wait in select)
    stage_seconds: dict[str, float]


# source_kind is the primary of the pipeline's metadata-only plan (pipeline/select.build_plan with
# effective_priority, as preview_plan builds it; None when no source is usable). The plan sees the
# stored probe (none: no tracks) with the sidecar subtitles a directory listing finds now (no
# ffprobe). A Whisper or Hybrid plan adds the transcription time; Hybrid adds the fusion pass to
# the cost. The cue count is the planned text track's stored count, else its reference count,
# else one from the runtime. Bazarr is never asked (issue #130): for a file with a Sonarr or
# Radarr id (read in bulk from media_files/episodes, the ids a job asks Bazarr with) it counts
# as listing the current non-forced text sidecar in the language (non-SDH first) and as having
# nothing when there is none, as GET /probe and the job see it with Bazarr's default storage
# next to the video; a file without an *arr id gets no Bazarr subtitle and no search, as in the
# job. When the job would ask Bazarr to search (it is the primary or Hybrid reference
# candidate, lists nothing, and a connection has search_on_missing), the time adds
# SEARCH_WAIT_SECONDS. Limits: (1) a sidecar Bazarr does not list although the file has an
# *arr id (not indexed yet, or no Bazarr linked to that *arr) is planned as the Bazarr subtitle
# with no wait when Bazarr precedes Sidecar, while the job searches when Bazarr knows the file,
# waits up to SEARCH_WAIT_SECONDS and falls back to the sidecar; (2) a subtitle Bazarr stores
# outside the video's folder (its subtitle-folder setting, or another base name) is not seen
# by the estimate, which then plans the source a job would use without it, plus the wait.
async def estimate_item(
    video_path: str,
    language: str,
    session: AsyncSession,
    *,
    force_kind: SourceKind | None = None,
    force_track: TrackRef | None = None,  # a job's forcing
) -> ItemEstimate: ...
# Registered with pipeline.runner.set_estimator by library.jobs.register: seeds a generate job's
# queue ETA once probe has stored the runtime (issue #174).
async def stage_seconds(payload: GeneratePayload) -> dict[str, float]: ...


# library/recommend.py (PR-17)
class ScoreFactor(CamelModel):
    name: Literal["language", "source_quality", "cost", "popularity", "audio_language"]
    points: float
    max_points: float
    explanation: str


class Recommendation(CamelModel):
    id: int
    title_kind: Literal["movie", "series"]
    title_id: int
    title: str
    year: int | None
    language: str
    score: float
    factors: list[ScoreFactor]
    estimate: ItemEstimate
    poster_url: str | None
    flags: TitleFlags


def score(
    *,
    language_rank: int | None,
    audio_only: bool,
    text_track: TextTrackStatus,
    bazarr_and_whisper: bool,
    whisper: bool,
    ocr: bool,
    estimate_usd: float | None,
    job_limit_usd: float | None,
    rating: float | None,
    votes: int | None,
    audio_tag: Literal["match", "untagged", "other"],
) -> tuple[float, list[ScoreFactor]] | None:
    """None = not recommendable (no usable source or no language match). Weights in the table below."""


async def refresh(session: AsyncSession) -> RecommendationsNew: ...


# library/rules.py (PR-17)
async def evaluate_rule(
    rule_id: int,
    *,
    trigger: Literal["import", "schedule", "manual"],
    media_file_id: int | None,
    session: AsyncSession,
) -> list[ResolvedTarget]: ...
```

Recommendation score (binding weights, total 0..100):

| Factor | Max | Rule |
|---|---|---|
| `language` | 30 | original language is learning language #k: `30 − 5·(k−1)` (min 15); only the audio contains a learning language: 15 |
| `source_quality` | 30 | accepted full text track: 30; Bazarr connected and Whisper configured (hybrid after a Bazarr fetch): 22; Whisper only: 15; OCR only: 8; nothing usable: not recommended |
| `cost` | 15 | `15 × (1 − min(1, estimate_usd / (budgets.job_limit_usd or 10)))`; unknown price: 7.5 |
| `popularity` | 15 | `15 × rating/10 × min(1, log10(votes + 1)/4)`; no rating: 5 |
| `audio_language` | 10 | an audio track tagged with the language: 10; untagged: 5; only other languages: 0 |

Excluded: titles not flagged, up-to-date outputs, active jobs, blocklisted. Series get one recommendation (estimate = sum over episode files without current outputs). Every factor carries an English `explanation` sentence.

Rules (PR-17): enqueue with `Priority.LOW`, `requested_by=rule`, `respect_blocklist=True`, skip items whose estimate exceeds `max_cost_usd_per_item`, stop after `max_items_per_run`; `episode_scope`: `all` = every episode file, `latest_season` = highest season number with files, `new_only` = files imported after the rule's `created_at` (import trigger always targets the imported file).

---

## 13. REST API

Conventions: `01-architecture.md` §10. Integer path parameters use Starlette's `:int` convertor (`/movies/{id:int}`), so literal segments such as `/movies/editor` never collide with them. Auth column: **none** (public), **setup** (public only while no user exists), **session** (UI session or local bypass), **key** (API key: `X-Api-Key` header or `apikey` query). All `/api/v1` routes are **key** unless marked. Every key route has a "no key → 401" test in its owner PR.

### 13.1 Endpoint table

| Method | Path | Auth | Request | Response | PR |
|---|---|---|---|---|---|
| GET | `{urlBase}/ping` | none | – | `{"status": "OK"}` | 01, 03 |
| GET | `{urlBase}/initialize.json` | session | – | `InitializeResponse` | 03 |
| GET | `{urlBase}/login`, `{urlBase}/setup`, `{urlBase}/setup/*` | none | – | SPA `index.html` (page shells; `01-architecture.md` §12). In Basic mode (`general.auth_method == "basic"`) `/login` is no page: 303 to `{urlBase}/`, whose page gate sends the Basic challenge | 03 |
| POST | `{urlBase}/login` | none | form `username`, `password`, `rememberMe`, `returnUrl` | 303 to `returnUrl` (same-origin only) / 303 to `/login?error=1` (bad credentials) / 303 to `/login?error=rate_limited` (auth-failure limit) | 03 |
| GET | `{urlBase}/logout` | session | – | 303 to `/login` | 03 |
| GET | `{urlBase}/api/openapi.json`, `{urlBase}/api/docs`, `{urlBase}/api/docs/init.js` | session | – | OpenAPI JSON / Swagger UI (Parlarr's own page, `01-architecture.md` §12 "API docs") | 03 |
| GET | `{urlBase}/*` | none (assets) / session (pages) | – | SPA `index.html` fallback with `<base href="{urlBase}/">` rewritten, `/assets/*` | 03 |
| GET | `/api/v1/setup/status` | none | – | `SetupStatus` | 03 |
| POST | `/api/v1/setup/credentials` | setup | `SetupCredentials` | 204 + session cookie | 03 |
| POST | `/api/v1/setup/complete` | key | – | `SetupStatus` | 03 |
| PUT | `/api/v1/auth/credentials` | key | `CredentialsUpdate` | 204 | 03 |
| POST | `/api/v1/auth/apikey/regenerate` | key | – | `ApiKeyResponse` | 03 |
| GET | `/api/v1/ws` | key (query) | WebSocket (§14) | – | 03 |
| GET | `/api/v1/settings/schema` | key | – | `SettingsSchema` | 03 |
| GET | `/api/v1/settings/{section}` | key | – | masked section object | 03 |
| PUT | `/api/v1/settings/{section}` | key | section object | masked section object; 422 `validation_error` when a top-level key is no field of the section (camelCase or snake_case name, or a `<secret>Set` flag as GET returns it): message "Unknown key in settings section '<section>': <keys>. Send the section's fields at the top level of the body.", one `details` entry per key (`loc: ["body", key]`, `type: "extra_forbidden"`), nothing stored | 03 |
| POST | `/api/v1/settings/{section}/test` | key | section object (secrets merged) | `CheckResult` | 03 (testers 10) |
| POST | `/api/v1/settings/translation/models?provider=anthropic\|openai_compatible[&refresh=true]` | key | the unsaved provider connections (`anthropic`, `openaiCompatible`), merged over the stored section with its secrets like Test | `ModelList` (newest first where the provider sends dates, else by ID); cached in memory 5 min per connection unless `refresh=true`; 400 `provider_not_configured` without key or base URL; 502 `upstream_error` "the model list could not be fetched: …" (redacted like Test) when the provider is unreachable or refuses | #11 |
| GET | `/api/v1/languages` | key | – | `list[LanguageResource]` | 03 |
| GET | `/api/v1/system/status` | key | – | `SystemStatus` | 03 |
| GET | `/api/v1/system/health` | key | – | `list[HealthCheck]` | 15 |
| GET | `/api/v1/system/tasks` | key | – | `list[TaskResource]` | 09 |
| PUT | `/api/v1/system/tasks/{name}` | key | `TaskUpdate` | `TaskResource` | 09 |
| POST | `/api/v1/system/tasks/{name}/run` | key | – | `JobRef` | 09 |
| GET | `/api/v1/system/logs` | key | query `level`, `search`, `jobId`, `page`, `pageSize` | `Page[LogEntry]` | 15 |
| GET | `/api/v1/system/logs/files` | key | – | `list[LogFile]` | 15 |
| GET | `/api/v1/system/logs/files/{name}` | key | – | `text/plain` attachment | 15 |
| GET | `/api/v1/system/backups` | key | – | `list[BackupResource]` | 15 |
| POST | `/api/v1/system/backups` | key | – | `BackupResource` | 15 |
| GET | `/api/v1/system/backups/{name}` | key | – | `application/zip` attachment | 15 |
| DELETE | `/api/v1/system/backups/{name}` | key | – | 204 | 15 |
| POST | `/api/v1/system/backups/{name}/restore` | key | – | `RestoreResponse` | 15 |
| POST | `/api/v1/system/backups/upload` | key | multipart `file` | `RestoreResponse` | 15 |
| POST | `/api/v1/system/restart` | key | – | 202 | 15 |
| GET | `/api/v1/system/updates` | key | – | `UpdateInfo` | 15 |
| GET | `/api/v1/queue` | key | `page`, `pageSize`, `lane` (default `media`), `status` | `Page[JobSummary]` | 09 |
| GET | `/api/v1/history` | key | `page`, `pageSize`, `status` (repeatable; default terminal), `type`, `videoPath` (repeatable), `since` | `Page[JobSummary]` | 09 |
| GET | `/api/v1/jobs/{id}` | key | – | `JobDetail` | 09 |
| POST | `/api/v1/jobs/{id}/cancel` | key | – | `JobSummary` | 09 |
| POST | `/api/v1/jobs/{id}/pause` | key | – | `JobSummary` | 09 |
| POST | `/api/v1/jobs/{id}/resume` | key | `ResumeRequest` | `JobSummary` | 09 |
| POST | `/api/v1/jobs/{id}/retry` | key | `RetryRequest` | `JobSummary` | 09 |
| PUT | `/api/v1/jobs/{id}/priority` | key | `PriorityUpdate` | `JobSummary` | 09 |
| DELETE | `/api/v1/jobs/{id}` | key | – | 204 (terminal jobs) | 09 |
| POST | `/api/v1/jobs/bulk` | key | `JobBulkRequest` | `JobBulkResult` | 09 |
| GET | `/api/v1/blocklist` | key | `page`, `pageSize` | `Page[BlocklistResource]` | 09 |
| POST | `/api/v1/blocklist` | key | `BlocklistCreate` | `BlocklistResource` | 09 |
| DELETE | `/api/v1/blocklist/{id}` | key | – | 204 | 09 |
| GET | `/api/v1/costs/summary` | key | – | `CostSummary` | 09 |
| GET | `/api/v1/costs/ledger` | key | `page`, `pageSize`, `since`, `until`, `jobId` | `Page[LedgerEntry]` | 09 |
| POST | `/api/v1/generate` | key | `GenerateRequest` | `GenerateResponse` | 10 |
| GET | `/api/v1/probe` | key | `videoPath`, `language`, `refresh` | `ProbeResponse` | 10 |
| GET | `/api/v1/outputs` | key | `videoPath` (repeatable) | `list[GeneratedFileResource]` | 10 |
| GET | `/api/v1/outputs/{id}/content` | key | – | file attachment | 10 |
| DELETE | `/api/v1/outputs/{id}` | key | – | `OutputsDeleteResult` (`deleted` or `keptModified` names the file) | 10 |
| POST | `/api/v1/outputs/delete` | key | `OutputsDeleteRequest` | `OutputsDeleteResult` | 10 |
| GET | `/api/v1/cuesets` | key | `videoPath`, `language` | `list[CueSetResource]` | 10 |
| GET | `/api/v1/cuesets/{id}` | key | – | `CueSetResource` | 10 |
| GET | `/api/v1/cuesets/{id}/cues` | key | `filter` (`all`\|`review`), `page`, `pageSize` | `Page[CueResource]` | 10 |
| PUT | `/api/v1/cuesets/{id}/cues/{index}` | key | `CueUpdate` | `CueResource` | 19 |
| POST | `/api/v1/cuesets/{id}/render` | key | `RenderRequest` | `JobRef` | 16 |
| GET | `/api/v1/connections/schema` | key | – | `list[ConnectionKindSchema]` | 12 |
| GET | `/api/v1/connections` | key | `kind`, `category` | `list[ConnectionResource]` | 12 |
| POST | `/api/v1/connections` | key | `ConnectionCreate` | `ConnectionResource` | 12 |
| GET | `/api/v1/connections/{id}` | key | – | `ConnectionResource` | 12 |
| PUT | `/api/v1/connections/{id}` | key | `ConnectionUpdate` | `ConnectionResource` | 12 |
| DELETE | `/api/v1/connections/{id}` | key | – | 204 | 12 |
| POST | `/api/v1/connections/test` | key | `ConnectionTestRequest` | `CheckResult` (message and string details pass through `api/testers.py` `redact_check`: registered secrets, plus every path segment, query value and userinfo part of the tested config's secret URLs, token-like or not; the same for `settings/{section}/test` and the `connections` health source) | 12 (kinds 13) |
| POST | `/api/v1/connections/{id}/test` | key | – | `CheckResult` (as above) | 12 |
| GET | `/api/v1/connections/{id}/rootfolders` | key | – | `list[RootFolderResource]` | 12 |
| GET | `/api/v1/connections/{id}/webhook` | key | – | `WebhookInfo` (URL from `api/auth.py` `external_origin` + URL base, see §15.2) | 12 |
| GET | `/api/v1/movies` | key | `page`, `pageSize`, `sortKey` (`sortTitle` default, `year`, `originalLanguage`, `rating`, `popularity`, `lastGeneratedAt` from PR-17 on; series: `episodeFileCount` instead of `popularity`), `sortDirection`, `search`, `connectionId`, `language`, `monitored`, `flag` (`foreign`\|`learning`), `textTrack`, `generation` | `Page[MovieResource]` | 12 (flag filters 17) |
| GET | `/api/v1/movies/{id}` | key | – | `MovieDetail` | 12 |
| PUT | `/api/v1/movies/{id}` | key | `TitleOverridesUpdate` | `MovieResource` | 16 |
| PUT | `/api/v1/movies/editor` | key | `TitleEditorRequest` | `list[MovieResource]` | 16 |
| GET | `/api/v1/series` | key | as movies | `Page[SeriesResource]` | 12 (flag filters 17) |
| GET | `/api/v1/series/{id}` | key | – | `SeriesDetail` | 12 |
| PUT | `/api/v1/series/{id}` | key | `TitleOverridesUpdate` | `SeriesResource` | 16 |
| PUT | `/api/v1/series/editor` | key | `TitleEditorRequest` | `list[SeriesResource]` | 16 |
| GET | `/api/v1/mediafiles/{id}` | key | – | `MediaFileDetail` | 16 |
| GET | `/api/v1/library/search` | key | `term`, `limit` (default 20) | `list[SearchResult]` | 12 |
| POST | `/api/v1/library/sync` | key | `SyncRequest` | `JobRef` | 12 |
| POST | `/api/v1/library/generate` | key | `LibraryGenerateRequest` | `GenerateResponse` | 12 |
| GET | `/api/v1/mediacover/{kind}/{id}/{type}` | key (query) | `kind` movie\|series, `type` poster\|fanart | image (cached in `/config/cache/mediacover`) | 12 |
| POST | `/api/v1/webhook/sonarr` | key | `SonarrWebhookPayload` | `WebhookResult` | 12 |
| POST | `/api/v1/webhook/radarr` | key | `RadarrWebhookPayload` | `WebhookResult` | 12 |
| POST | `/api/v1/webhook/bazarr` | key | `BazarrPostProcess` (JSON or form) | `WebhookResult` | 13 |
| GET | `/api/v1/integrations/bazarr/command` | key | – | `BazarrCommandInfo` | 13 |
| POST | `/api/v1/command` | key | `CommandRequest` | `CommandResponse` | 13 |
| GET | `/api/v1/recommendations` | key | `page`, `pageSize`, `language`, `kind`, `minScore`, `connectionId` | `Page[Recommendation]` | 17 |
| POST | `/api/v1/estimate` | key | `EstimateRequest` | `EstimateResponse` | 17 |
| GET | `/api/v1/rules` | key | – | `list[RuleResource]` | 17 |
| POST | `/api/v1/rules` | key | `RuleCreate` | `RuleResource` | 17 |
| GET | `/api/v1/rules/{id}` | key | – | `RuleResource` | 17 |
| PUT | `/api/v1/rules/{id}` | key | `RuleCreate` | `RuleResource` | 17 |
| DELETE | `/api/v1/rules/{id}` | key | – | 204 | 17 |
| POST | `/api/v1/rules/{id}/run` | key | – | `JobRef` | 17 |
| POST | `/api/v1/rules/preview` | key | `RuleCreate` | `RulePreview` | 17 |
| GET | `/api/v1/filesystem` | key | `path` (omit = filesystem roots and library roots), `libraryOnly` (the video pickers: the library roots only; a path outside them is 403 `path_not_allowed`, and `parent` is `null` at a root) | `FilesystemListing` (directories anywhere, names only; video files only inside library roots) | 10 |
| GET | `/api/v1/style/palettes` | key | – | `list[PalettePresetResource]` | 21 |
| GET | `/api/v1/style/fonts` | key | – | `list[FontInfo]` | 21 |
| POST | `/api/v1/style/preview` | key | `PreviewRequest` | `image/png` | 21 |
| GET | `/api/v1/transliteration/schemes` | key | – | `list[LanguageSchemes]` | 22 |
| POST | `/api/v1/transliteration/preview` | key | `TranslitPreviewRequest` | `TranslitPreviewResponse` | 23 |

CORS (`general.cors_allowed_origins`, `api/app.py` `SettingsCorsMiddleware`) applies only to paths under `{urlBase}/api/`: page shells, `/initialize.json`, `/login`, `/logout` and `/ping` never carry `Access-Control-*` headers (issue #122).

`GET /api/v1/connections/{id}/webhook` builds `url` from the address the browser used; its `instructions` tell the user to replace that address when Sonarr or Radarr reaches Parlarr elsewhere, naming `http://parlarr:<port><urlBase>` for the example Docker Compose stack (the service name).

UI page → endpoints: Library (movies/series lists, search, editor, library/generate, mediacover); Title detail (movies|series/{id}, mediafiles/{id}, probe, outputs, cuesets, history?videoPath, generate/library/generate, PUT overrides); Cue review (cuesets/{id}/cues?filter=review, PUT cue, render); Recommendations (recommendations, estimate, library/generate, rules, filesystem + generate for manual add); Activity (queue, history, jobs/*, blocklist, costs/*, WebSocket); Settings (settings/*, connections/*, languages, style/*, transliteration/*, auth/*); System (system/*); Setup wizard (setup/*, settings/*, connections/*, settings/{section}/test, initialize.json).

### 13.2 Request and response models (all CamelModel)

Each model lives in the route module that uses it (`api/routes/<area>.py`); only models shared by several areas (`Page[T]`, `ErrorResponse`, `HealthCheck`) live in `api/models.py` (PR-03). One exception: `CueUpdate` lives in `pipeline/models.py` (PR-19), because `pipeline.cuestore.update_cue` takes it and the pipeline (layer 5) must not import the API (layer 7); `api/routes/cue_edit.py` imports it from there.

```python
class InitializeResponse: api_key: str; url_base: str; version: str; instance_name: str; theme: str; auth_method: str; setup_wizard_completed: bool
class SetupStatus: setup_required: bool; wizard_completed: bool; auth_method: str
class SetupCredentials: username: str (1–64); password: str (min 8)
class CredentialsUpdate: current_password: str; username: str; new_password: str | None = None
class ApiKeyResponse: api_key: str
class SectionSchema: name: str; title: str; tab: str; order: int; json_schema: dict[str, Any]   # serialised as "schema"
class SettingsSchema: tabs: list[str]; sections: list[SectionSchema]
class ModelList: provider: ProviderName; models: list[ModelInfo]; local: bool   # api/routes/translation_models.py (#11); local = an OpenAI-compatible server on the local network (the picker shows no missing-price hint; its jobs still pause on an unknown price unless the price table has an entry, 0 is fine)
class LanguageResource: code: str; name: str; native_name: str; iso639_2b: str | None; iso639_3: str | None; script: str; rtl: bool; needs_transliteration: bool
class SystemStatus: app_name: str; version: str; python_version: str; platform: str; is_docker: bool
    start_time: datetime; uptime_seconds: int; url_base: str; port: int; config_dir: str
    database_type: Literal["sqlite", "postgresql"]; database_version: str; migration_revision: str
    ffmpeg: dict[str, Any]                 # FfmpegCapabilities as JSON (version, hasLibass, encoders, decoders, filters)
    tesseract: dict[str, Any]              # {"available": bool, "version": str|None, "languages": [str]}
    local_whisper_available: bool          # importlib.util.find_spec("faster_whisper") is not None
    transcription_leaves_local_network: bool | None   # None until PR-10 wires transcribe.leaves_local_network
    translation_server_local: bool                     # saved OpenAI-compatible server is local (translate.cost.is_local_server)
    setup_wizard_completed: bool
class HealthCheck: source: str; type: Literal["ok", "warning", "error"]; message: str   # api/models.py (PR-03)
    # GET /system/health only reads a cache and never makes an outbound call. A background refresher (PR-15)
    # recomputes the list at start-up, every 5 minutes, and 10 s after settings.changed / connections.changed
    # (debounced), running the checks concurrently with a 10 s timeout each (a timeout is an "error" entry).
    # Checks, in three groups. (1) PR-15's fixed checks: ffmpeg present and built with libass; tesseract
    # present when an OCR source is enabled; free space on /config (warning under 1 GB). (2) Each
    # SECTION_TESTERS entry of api/testers.py whose section is configured. (3) Each HEALTH_SOURCES entry
    # (section 10): untrusted proxy peers (PR-03) and enabled connections (PR-12, once merged). A
    # HEALTH_SOURCES entry that raises or times out yields one "error" entry whose source is its dict key;
    # a SECTION_TESTERS entry that does so yields one whose source is the section name.
    # Until the first refresh finishes the cache is an empty list.
class TaskResource: name: str; title: str; job_type: str; interval_minutes: int; enabled: bool
    last_started_at: datetime | None; last_finished_at: datetime | None; last_duration_ms: int | None
    last_status: str | None; next_run_at: datetime | None; running: bool
class TaskUpdate: interval_minutes: int (5–43200); enabled: bool
class LogEntry: ts: datetime; level: str; logger: str; message: str; request_id: str | None; job_id: int | None; stage: str | None; exception: str | None   # logger: uvicorn's loggers are "server" and "server.access"; HTTP access and WebSocket handshake/open/close lines are debug records
class LogFile: name: str; size: int; modified_at: datetime
class BackupResource: name: str; size: int; created_at: datetime; kind: Literal["scheduled", "manual"]
class RestoreResponse: restart_required: bool; message: str
class UpdateInfo: current_version: str; latest_version: str | None; update_available: bool; release_url: str | None; changelog_url: str | None; published_at: datetime | None; checked_at: datetime | None; last_attempt_at: datetime | None; last_error: str | None
    # no release body: the UI links to the release page and never renders release notes
    # checked_at = last successful check; latest_version None after one = no published release (GitHub 404).
    # A failed attempt keeps the last successful result and sets last_attempt_at and last_error (cleared by
    # the next success). The update_check job retries 429, a 403 with X-RateLimit-Remaining: 0, 5xx and
    # network errors (UpstreamError); any other non-200 answer and a malformed or oversized body fail it at
    # once (PermanentUpstreamError, retryable=False).
class Page[T]: page: int; page_size: int; total_records: int; records: list[T]
class ErrorResponse: code: str; message: str; details: list[dict[str, Any]] | None = None; request_id: str   # 01-architecture §10
class StageResource: stage: str; position: int; status: str; progress: float; message: str | None; attempt: int; error: str | None; started_at: datetime | None; finished_at: datetime | None; data: dict[str, Any] | None
class BatchSummary: total: int; completed: int; failed: int
class JobDetail(JobSummary): payload: dict[str, Any]; stages: list[StageResource]; batches: dict[str, BatchSummary]; warnings: list[dict[str, Any]]; result: dict[str, Any] | None
class ResumeRequest: override_budget: bool = False
class RetryRequest: from_scratch: bool = False
class PriorityUpdate: priority: int (−100..100)
class JobBulkRequest: ids: list[int] (1–1000); action: Literal["cancel", "retry", "remove", "blocklist"]
class JobBulkResult: succeeded: list[int]; failed: list[dict[str, Any]]   # [{"id", "code", "message"}]
class BlocklistResource: id: int; video_path: str; language: str | None; job_id: int | None; reason: str; created_at: datetime
class BlocklistCreate: video_path: str | None = None; job_id: int | None = None; language: str | None = None; reason: str = "Added manually"
class LedgerEntry: id: int; job_id: int | None; task: str; provider: str; model: str; input_tokens: int; output_tokens: int; cached_input_tokens: int; cache_write_tokens: int; audio_ms: int; cost_usd: float | None; created_at: datetime
class GenerateRequest: video_paths: list[str] (1–500); language: str | None = None; layout: LayoutMode | None = None
    source: SourceKind | None = None; track: TrackRef | None = None; regenerate: bool = False; priority: int | None = None
class SkippedItem: video_path: str; reason: str
class GenerateResponse: jobs: list[JobRef]; skipped: list[SkippedItem]
class ProbeResponse: probe: ProbeResult; language: str | None; verdicts: list[TrackVerdict]; plan: SourcePlan | None
class GeneratedFileResource: id: int; path: str; video_path: str; language: str; kind: str; layout: str | None; size: int; sha256: str
    status: Literal["ok", "missing", "modified", "out_of_date"]; job_id: int | None; cue_set_id: int | None; created_at: datetime; updated_at: datetime
class OutputsDeleteRequest: ids: list[int] = []; video_paths: list[str] = []  # at most 500 each; an unknown id → 404 listing it, nothing deleted
class OutputsDeleteResult: deleted: list[str]; kept_modified: list[str]
class CueSetResource: id: int; video_path: str; language: str; job_id: int | None; source_kind: str; source_detail: dict[str, Any]
    cue_count: int; flagged_count: int; edited_count: int; is_current: bool; created_at: datetime; edited_at: datetime | None; rendered_at: datetime | None
class CueResource(Cue): cue_set_id: int; edited: bool
class CueUpdate: source: str | None = None; tokens: list[str] | None = None; translit: list[str] | None = None   # in pipeline/models.py (see above)
    lit: list[LitPair] | None = None; natural: str | None = None; start_ms: int | None = None; end_ms: int | None = None
    # merged into the stored Cue and re-validated (brief §2 rules); sets edited=true; removes low_confidence, contamination_suspect and needs_gloss
class RenderRequest: layout: LayoutMode | None = None
class ConnectionKindSchema: kind: str; category: str; title: str; json_schema: dict[str, Any]   # serialised as "schema"
class ConnectionResource: id: int; kind: str; category: str; name: str; enabled: bool; config: dict[str, Any]; created_at: datetime; updated_at: datetime
class ConnectionCreate: kind: str; name: str (1–128); enabled: bool = True; config: dict[str, Any]
class ConnectionUpdate: name: str; enabled: bool; config: dict[str, Any]
class ConnectionTestRequest: id: int | None = None; kind: str; config: dict[str, Any]
class RootFolderResource: path: str; local_path: str | None; accessible: bool; readable: bool; writable: bool; in_library_roots: bool  # accessible: the *arr app's own flag; readable/writable: Parlarr's own check of local_path
class WebhookInfo: url: str; events: list[str]; instructions: str
class MediaFileSummary: id: int; path: str; size: int; quality: str | None; audio_languages: list[str]; subtitle_languages: list[str]; runtime_ms: int | None
class EpisodeResource: id: int; season_number: int; episode_number: int; title: str | None; air_date_utc: datetime | None; monitored: bool; file: MediaFileSummary | None; generation: GenerationStatus | None; text_track: TextTrackStatus | None  # of the episode's file (#134)
    generation: str | None = None          # GenerationStatus, filled from PR-17 on
class SeasonResource: season_number: int; monitored: bool; episode_count: int; file_count: int; generated_count: int
class TitleBase: id: int; connection_id: int; arr_id: int; title: str; sort_title: str; year: int | None; original_language: str | None
    effective_language: str | None; monitored: bool; status: str | None; genres: list[str]; rating: float | None; votes: int | None
    tags: list[str]; quality_profile: str | None; overview: str | None; poster_url: str | None; fanart_url: str | None; path: str
    language_override: str | None; layout_override: str | None; source_priority_override: list[SourcePriorityItem] | None
    flags: TitleFlags | None = None        # filled from PR-17 on
class MovieResource(TitleBase): studio: str | None; popularity: float | None; has_file: bool; file: MediaFileSummary | None
class SeriesResource(TitleBase): network: str | None; season_count: int; episode_file_count: int
class MovieDetail(MovieResource): jobs: list[JobSummary]; cost_usd: float   # outputs come from MediaFileDetail / GET /outputs
class SeriesDetail(SeriesResource): seasons: list[SeasonResource]; episodes: list[EpisodeResource]; cost_usd: float
class MediaFileDetail: file: MediaFileSummary; title_kind: Literal["movie", "episode"]; title_id: int; display_title: str
    probe: ProbeResult | None; verdicts: dict[str, list[TrackVerdict]]; plan: SourcePlan | None
    outputs: list[GeneratedFileResource]; cue_sets: list[CueSetResource]; jobs: list[JobSummary]; cost_usd: float
    # no estimate field: the Cost card calls POST /estimate (PR-17) for this file
class TitleOverridesUpdate: language_override: str | None = None; layout_override: LayoutMode | None = None; source_priority_override: list[SourcePriorityItem] | None = None
    # only fields present in the body change (model_fields_set); an explicit null clears the override
class TitleEditorRequest(TitleOverridesUpdate): ids: list[int] (1–1000)   # same partial-update rule for every id
class SearchResult: kind: Literal["movie", "series"]; id: int; title: str; year: int | None; poster_url: str | None
class SyncRequest: connection_id: int | None = None; full: bool = False
class LibraryGenerateRequest: movie_ids: list[int] = []; series_ids: list[int] = []; episode_ids: list[int] = []; media_file_ids: list[int] = []
    season_number: int | None = None; only_missing: bool = True; language: str | None = None; layout: LayoutMode | None = None
    regenerate: bool = False; priority: int | None = None
class WebhookResult: accepted: bool; event_type: str; action: Literal["queued", "synced", "renamed", "deleted", "ignored", "test"]; job_ids: list[int]; message: str
class BazarrCommandInfo: command: str; variables: list[str]; instructions: str
class EstimateRequest: video_paths: list[str] = []; movie_ids: list[int] = []; series_ids: list[int] = []; episode_ids: list[int] = []; language: str | None = None
class EstimateResponse: items: list[dict[str, Any]]   # [{"videoPath", "title", "estimate": ItemEstimate}]; total_cost_usd: float | None; total_seconds: int
class RuleCreate: name: str; enabled: bool = True; on_import: bool = True; scheduled: bool = False; kinds: list[Literal["movie", "series"]]
    connection_ids: list[int] = []; languages: list[str] = []; tags: list[str] = []; quality_profiles: list[str] = []
    episode_scope: Literal["all", "latest_season", "new_only"] = "new_only"; layout: LayoutMode | None = None
    max_cost_usd_per_item: float | None = None; max_items_per_run: int = 20
class RuleResource(RuleCreate): id: int; created_at: datetime; updated_at: datetime; last_run_at: datetime | None
class RulePreview: matches: list[ResolvedTarget]; total_matches: int; estimated_cost_usd: float | None
class FilesystemEntry: name: str; path: str; type: Literal["directory", "video"]; size: int | None
class FilesystemListing: path: str | None; parent: str | None; entries: list[FilesystemEntry]
class PalettePresetResource: id: str; name: str; colors: list[str]; colorblind_safe: bool
class PreviewRequest: style: OutputStyleSettings; layout: Literal["inline", "column"]; language: str
    video_path: str | None = None; position_ms: int = 0; cues: list[Cue] | None = None   # max 3; None = SAMPLE_CUES
class LanguageSchemes: language: str; name: str; needs_transliteration: bool; available: bool; missing_extra: str | None
    default_scheme: str | None; schemes: list[dict[str, Any]]   # SchemeInfo as JSON
class TranslitPreviewRequest: language: str; scheme: str; text: str; vocalized: str | None = None
class TranslitPreviewResponse: tokens: list[str]; translit: list[str]
```

`CommandRequest` is a discriminated union on `name`:

| `name` | Fields | Effect |
|---|---|---|
| `Generate` | `path`, `language?`, `layout?`, `regenerate?` | path mapped + validated (§8 of architecture), `enqueue_generate` (`requested_by=api`) |
| `Regenerate` | `path`, `language?` | same with `regenerate=true` |
| `Probe` | `path` | enqueue `probe` |
| `LibrarySync` | `connectionId?`, `full?` | enqueue `library_sync` |
| `RunTask` | `task` | `run_task_now` |
| `CancelJob` | `jobId` | cancel |

`CommandResponse`: `name: str`, `job_ids: list[int]`, `message: str`. `path` values in commands are remote paths (mapped with `media_management.path_mappings`) unless already local.

---

## 14. WebSocket protocol (PR-03)

- URL `{urlBase}/api/v1/ws?apikey=<key>`. The server accepts the upgrade, then closes with code **4401** if the key is wrong (browsers cannot read handshake status codes), **4403** during setup. Uvicorn sends protocol pings every 20 s.
- Server → client messages are JSON text frames `{"type": "<type>", "data": {...}}`:
  - `hello` `{"version": str, "serverTime": datetime, "instanceName": str}` once after accept;
  - every event type of §9;
  - `resync` `{"dropped": int}` after the client's queue overflowed (client refetches everything it shows).
- Client → server: `{"type": "ping"}` → `{"type": "pong", "data": {}}`. Anything else is ignored. No subscriptions: every client receives every event.
- Client behaviour (PR-04): reconnect with backoff 1, 2, 4 … 30 s; on (re)connect invalidate all TanStack queries; `job.progress` updates cached queue rows in place.

---

## 15. Webhooks

### 15.1 Sonarr / Radarr (PR-12)

`POST /api/v1/webhook/sonarr?apikey=<key>` and `/radarr`; the URL is shown by `GET /api/v1/connections/{id}/webhook`. Payload models use `extra="ignore"` and optional fields. Fields used:

- Common: `eventType`, `instanceName`, `applicationUrl`, `isUpgrade`.
- Sonarr: `series{id, title, path, tvdbId, imdbId}`, `episodes[{id, seasonNumber, episodeNumber, title}]`, `episodeFile{id, path, relativePath, size, mediaInfo}`, `deletedFiles[{path}]`, `renamedEpisodeFiles[{id, path, previousPath}]`, `deleteReason`.
- Radarr: `movie{id, title, year, folderPath, tmdbId, imdbId}`, `movieFile{id, path, relativePath, size, mediaInfo}`, `deletedFiles[{path}]`, `renamedMovieFiles[{id, path, previousPath}]`, `deleteReason`.

The connection is matched by `applicationUrl`/`instanceName` against Sonarr/Radarr connections (fallback: the only connection of that kind; none → 422 `unknown_instance`).

| `eventType` | Action |
|---|---|
| `Test` | 200 `action="test"` |
| `Download` (import; `isUpgrade` = upgrade) | single-item sync (`sync_series`/`sync_movie`) in the request, publish `media.imported` per imported file (PR-17 rules react), `action="synced"`; upgrade: own outputs of `deletedFiles` paths become out of date (no deletion) |
| `Rename` | update paths of renamed files (PR-12); rename own outputs with `pipeline.outputs.rename_outputs` (PR-13, which depends on PR-10); `action="renamed"` |
| `EpisodeFileDelete`, `MovieFileDelete` | remove the media file row (PR-12); if `delete_outputs_with_media` and `deleteReason != "upgrade"`, delete own outputs (architecture §5 rules; PR-13); `action="deleted"` |
| `SeriesDelete`, `MovieDelete` | remove the title rows; outputs as above |
| anything else (`Grab`, `Health`, `ApplicationUpdate`, `SeriesAdd`, `MovieAdded`, ...) | 200 `accepted=false`, `action="ignored"` |

Every path is mapped and validated (architecture §8); a rejected path answers 422 `path_not_allowed` and is logged (file name only).

### 15.2 Bazarr post-processing (PR-13)

`GET /api/v1/integrations/bazarr/command` returns the ready-to-paste command (the key inserted). Its URL, like the Sonarr/Radarr webhook URL, is `api/auth.py` `external_origin()` plus the URL base: the request's own scheme and `Host`; when the direct peer is in `general.trusted_proxies`, the scheme from `X-Forwarded-Proto`, the host from the effective host (A§12; else `Host`) and the port from the last `X-Forwarded-Port` value, added when the host has no port and it is not the scheme's default. Proxy headers from other peers are ignored. `{urlBase}` without the slash redirects (307) to `{urlBase}/` with a relative `Location`, so a TLS proxy keeps its scheme and host.

```
sh -c 'curl -fsS -X POST "$0" --data-urlencode "video=$1" --data-urlencode "subtitle=$2" --data-urlencode "language=$3" --data-urlencode "language3=$4" --data-urlencode "provider=$5" -o /dev/null' "http://<host>:9797/api/v1/webhook/bazarr?apikey=<key>" {{episode}} {{subtitles}} {{subtitles_language_code2}} {{subtitles_language_code3}} {{provider}}
```

Bazarr variables used: `{{episode}}` (full path of the episode or movie file), `{{subtitles}}` (full path of the downloaded subtitle), `{{subtitles_language_code2}}`, `{{subtitles_language_code3}}`, `{{provider}}`.

Why this shape: current Bazarr (checked against v1.6.2, `bazarr/utilities/post_processing.py`) splits the command with `shlex`, replaces a placeholder only when it is a whole argument, drops placeholder arguments whose value is empty, strips double quotes from both ends of every argument (`arg.strip('"')`), and runs the resulting argument list without a shell. A placeholder inside a larger argument (`"video={{episode}}"`) would reach curl literally. So each placeholder is a standalone argument, and quoting happens inside a fixed single-quoted `sh -c` script that only uses quoted positional parameters (`$0` is the URL), which keeps spaces, quotes, `$`, backticks and `$(...)` in paths inert. No argument may start or end with a double quote (the script argument starts with `curl` and ends with `/dev/null`). The only variable that can be empty, `{{provider}}`, is last, so dropping it shifts nothing (`$5` is then empty). Series and episode ids are not sent (they can be empty for movies, which would shift later arguments); `BazarrPostProcess` still accepts them from other callers. Form encoding avoids JSON quoting problems.

`BazarrPostProcess` (form or JSON): `video: str`, `subtitle: str | None`, `language: str`, `language3: str | None`, `provider: str | None`, `seriesId: str | None`, `episodeId: str | None`. Handling: map and validate `video`; ignore (200, `ignored`) unless the language is the file's effective learning language; ignore forced subtitles (`.forced.` in the name); otherwise `enqueue_generate(GeneratePayload(video_path, language, source=SourceKind.HYBRID if hybrid is enabled and transcription is configured else None, regenerate=<own outputs exist>), priority=LOW, requested_by=webhook)` → `action="queued"`.

---

## 16. CLI (`parlarr`, stdlib argparse; parser in `parlarr/cli.py` from PR-03 on)

| Command | Behaviour | PR |
|---|---|---|
| `parlarr --version` | prints `Parlarr <version>` | 01 |
| `parlarr serve [--host 0.0.0.0] [--port N]` | runs Uvicorn with `api.app.create_app()`; port default from `PARLARR_PORT` (9797) | 01, 03 |
| `parlarr db upgrade` / `db downgrade <revision>` / `db current` | Alembic operations on `PARLARR_DATABASE_URL` | 03 |
| `parlarr apikey [--regenerate]` | prints (or regenerates and prints) the API key | 03 |
| `parlarr auth reset` | deletes the UI user so the setup wizard asks for new credentials (lock-out recovery) | 03 |
| `parlarr settings schema [--format json\|markdown]` | settings JSON Schema / Markdown reference to stdout | 03 |
| `parlarr openapi [--output FILE]` | OpenAPI document (frontend type generation, docs) | 03 |
| `parlarr probe <video> [--language L] [--json]` | probe + gate verdicts + source plan | 10 |
| `parlarr generate <video> [--language L] [--layout inline\|column\|both] [--source KIND] [--regenerate] [--dry-run] [--yes] [--json]` | runs a generate job in the foreground via `jobs.queue.run_inline` with a progress line; `--dry-run` prints plan + cost estimate and exits; without `--yes`, asks for confirmation when the estimate exceeds $1. Exit codes: 0 done, 1 failed, 2 usage, 3 paused (budget/price), 130 interrupted | 10 |
| `parlarr demo [--port 0] [--seed-only]` | seeds an invented library with generated artwork and starts mock *arr/LLM/whisper servers plus the app; prints one line `PARLARR_DEMO_URL=<url>` and writes `<config>/demo/demo.json` (ports reused on restart); works only from a source checkout and exits 2 elsewhere (`04-testing.md` §12.1) | 26 |

CLI jobs use the same DB and config dir as the server (`PARLARR_CONFIG_DIR`); a running server will see them in History.
