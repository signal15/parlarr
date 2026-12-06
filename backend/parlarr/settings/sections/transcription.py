"""Settings section ``transcription`` (docs/design/01-architecture.md section 6.2)."""

from typing import Any, Literal

from pydantic import Field, SecretStr

from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping


def _ui(**hints: Any) -> dict[str, Any]:
    """UI metadata for the settings schema; keys are written without the ``x-`` prefix."""
    return {f"x-{key.replace('_', '-')}": value for key, value in hints.items()}


_SHARED = {"field": "remote.sharedPath", "equals": True}


class RemoteTranscriptionConfig(CamelModel):
    """An OpenAI-compatible ``/v1/audio/transcriptions`` server (whisper.cpp, speaches, OpenAI)."""

    base_url: str = Field(
        "",
        description="Server root, for example http://mac.lan:8080. Empty means not configured.",
    )
    endpoint_path: str = Field(
        "/v1/audio/transcriptions",
        description="Path of the transcription endpoint, appended to the base URL.",
        json_schema_extra=_ui(advanced=True),
    )
    api_key: SecretStr | None = Field(
        None,
        description="Sent as 'Authorization: Bearer <key>'. Leave empty for servers without auth.",
        json_schema_extra=_ui(secret=True),
    )
    model: str = Field("whisper-1", description="Model name sent with every request.")
    language_hint: bool = Field(
        True,
        description="Send the expected language (ISO 639-1) with every request. Without it, "
        "whisper-server falls back to its -l default (English) unless started with -l auto.",
    )
    prompt: str = Field(
        "",
        description="Optional initial prompt, for example names that Whisper mishears.",
        json_schema_extra=_ui(widget="textarea", advanced=True),
    )
    temperature: float = Field(
        0.0,
        ge=0.0,
        le=1.0,
        description="Sampling temperature.",
        json_schema_extra=_ui(advanced=True),
    )
    timeout_s: int = Field(
        3600,
        ge=30,
        le=14400,
        description="Time limit for one transcription request.",
        json_schema_extra=_ui(unit="s", advanced=True),
    )
    upload_format: Literal["flac", "opus"] = Field(
        "flac",
        description="Audio format of uploads (16 kHz mono). Opus is about 8 times smaller; "
        "whisper-server accepts it only when started with --convert.",
    )
    max_upload_mb: int = Field(
        25,
        ge=1,
        le=2000,
        description="Uploads larger than this are split into overlapping chunks (OpenAI: 25 MB).",
        json_schema_extra=_ui(unit="MB"),
    )
    chunk_overlap_s: int = Field(
        5,
        ge=0,
        le=30,
        description="Overlap between chunks; duplicated words in the overlap are removed.",
        json_schema_extra=_ui(unit="s", advanced=True),
    )
    extra_fields: dict[str, str] = Field(
        default_factory=dict,
        description="Extra multipart fields for server-specific options, such as voice activity "
        "detection (speaches: vad_filter = true).",
        json_schema_extra=_ui(widget="key-value", advanced=True),
    )
    shared_path: bool = Field(
        False,
        description="Send the media file's path instead of uploading audio. Only for a server "
        "that sees the same media mount and reads a path from the multipart field below: "
        "whisper.cpp whisper-server, speaches and OpenAI accept only an uploaded file. A file "
        "whose chosen audio track is not its first and default one is uploaded anyway.",
        json_schema_extra=_ui(group="Shared path"),
    )
    shared_path_field: str = Field(
        "file_path",
        description="Multipart field that carries the path.",
        json_schema_extra=_ui(group="Shared path", show_if=_SHARED, advanced=True),
    )
    shared_path_mappings: list[PathMapping] = Field(
        default_factory=list,
        description="Path prefixes as Parlarr sees them (local) and as the server sees them "
        "(remote).",
        json_schema_extra=_ui(widget="path-mappings", group="Shared path", show_if=_SHARED),
    )
    allow_link_local: bool = Field(
        False,
        description="Allow link-local addresses (169.254.0.0/16, fe80::/10) as the server.",
        json_schema_extra=_ui(advanced=True),
    )


class LocalTranscriptionConfig(CamelModel):
    """faster-whisper inside the container (extra ``local-whisper``)."""

    model: str = Field(
        "small",
        description="faster-whisper model name or path; downloaded into /config/models on first "
        "use.",
    )
    device: Literal["cpu", "cuda", "auto"] = Field("cpu", description="Inference device.")
    compute_type: str = Field(
        "int8",
        description="CTranslate2 compute type, for example int8, int8_float16, float16.",
        json_schema_extra=_ui(advanced=True),
    )
    cpu_threads: int = Field(
        0,
        ge=0,
        description="CPU threads; 0 = library default.",
        json_schema_extra=_ui(advanced=True),
    )
    beam_size: int = Field(
        5, ge=1, le=10, description="Beam search width.", json_schema_extra=_ui(advanced=True)
    )


class TranscriptionSettings(CamelModel):
    backend: Literal["remote", "local", "none"] = Field(
        "remote",
        description="Remote OpenAI-compatible server (recommended), local faster-whisper, or no "
        "transcription (text subtitle sources only).",
    )
    remote: RemoteTranscriptionConfig = Field(
        default_factory=RemoteTranscriptionConfig,
        json_schema_extra=_ui(show_if={"field": "backend", "equals": "remote"}),
    )
    local: LocalTranscriptionConfig = Field(
        default_factory=LocalTranscriptionConfig,
        json_schema_extra=_ui(show_if={"field": "backend", "equals": "local"}),
    )
    # Local only: OpenAI-compatible servers have no common VAD field (speaches reads vad_filter,
    # whisper.cpp takes --vad at start-up), so a remote server's option goes in extra fields.
    vad: bool = Field(
        True,
        description="faster-whisper's voice activity detection filter: skips silence before "
        "transcribing.",
        json_schema_extra=_ui(show_if={"field": "backend", "equals": "local"}),
    )


NAME = "transcription"
TITLE = "Transcription"
TAB = "transcription"
ORDER = 10
MODEL = TranscriptionSettings
