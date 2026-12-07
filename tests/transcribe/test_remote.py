import json
import logging
import re
import socket
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from parlarr.core import http
from parlarr.core.models import TranscriptSegment
from parlarr.core.paths import PathMapping
from parlarr.settings.sections.transcription import RemoteTranscriptionConfig
from parlarr.transcribe import (
    AudioInput,
    RemoteTranscriber,
    TranscriptionError,
    leaves_local_network,
    remote,
)
from tests.helpers import TESTS_DIR
from tests.mocks.whisper import WhisperMock
from tests.synth import timeline

pytestmark = pytest.mark.anyio

KEY = "sk-test-0123456789abcdef"
URL = "http://whisper.test"


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 0.0)


def flac_bytes(ms: int, rate: int = 16_000) -> bytes:
    """A FLAC header whose STREAMINFO says ms of 16-bit mono audio (enough for the mock)."""
    bits = (rate << 44) | (15 << 36) | (rate * ms // 1000)
    return b"fLaC" + b"\x80\x00\x00\x22" + bytes(10) + bits.to_bytes(8, "big") + bytes(16)


def chunk(tmp_path: Path, start_ms: int = 0, end_ms: int = 10_000) -> AudioInput:
    path = tmp_path / "chunk_000.flac"
    path.write_bytes(flac_bytes(end_ms - start_ms))
    return AudioInput(
        path=path, source_path=tmp_path / "video.mkv", start_ms=start_ms, end_ms=end_ms
    )


def config(**changes: Any) -> RemoteTranscriptionConfig:
    return RemoteTranscriptionConfig(**{"base_url": URL} | changes)


async def run(
    transcriber: RemoteTranscriber, audio: AudioInput, language: str | None = "fr", **kwargs: Any
) -> Any:
    async def checkpoint() -> None:
        return None

    kwargs.setdefault("progress", lambda fraction, message: None)
    kwargs.setdefault("checkpoint", checkpoint)
    try:
        return await transcriber.transcribe(audio, language=language, **kwargs)
    finally:
        await transcriber.aclose()


async def test_request_carries_verbose_json_word_granularity_language_and_key(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    whisper_client.api_key = KEY
    transcriber = RemoteTranscriber(config(api_key=SecretStr(KEY), model="large-v3"))
    result = await run(transcriber, chunk(tmp_path, 120_000, 130_000), language="French")

    (call,) = whisper_client.calls
    assert call.path == "/v1/audio/transcriptions"
    assert call.headers["authorization"] == f"Bearer {KEY}"
    assert call.headers["content-type"].startswith("multipart/form-data")
    assert KEY not in json.dumps(call.query)
    (form,) = whisper_client.forms
    assert form["model"] == ["large-v3"]
    assert form["response_format"] == ["verbose_json"]
    assert form["timestamp_granularities[]"] == ["word", "segment"]
    assert form["language"] == ["fr"]
    assert form["temperature"] == ["0.0"]
    assert form["file"] == [
        {"filename": "chunk_000.flac", "size": len(flac_bytes(10_000)), "duration_ms": 10_000}
    ]
    assert "prompt" not in form

    transcript = result.transcript
    assert (result.audio_ms, result.model, transcript.language) == (10_000, "large-v3", "fr")
    # The mock answers cues 0-4 of the timeline for 10 s of audio; times are absolute.
    assert [s.start_ms for s in transcript.segments] == [
        121_000,
        123_000,
        125_000,
        127_000,
        129_000,
    ]
    assert transcript.segments[0].words[0].start_ms == 121_000
    assert transcript.segments[-1].end_ms == 130_000  # cut at the end of the upload


async def test_prompt_extra_fields_and_temperature_are_sent(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    cfg = config(prompt="Margaux, Yanis", temperature=0.2, extra_fields={"vad": "true"})
    await run(RemoteTranscriber(cfg), chunk(tmp_path))
    (form,) = whisper_client.forms
    assert (form["prompt"], form["temperature"], form["vad"]) == (
        ["Margaux, Yanis"],
        ["0.2"],
        ["true"],
    )
    assert "authorization" not in whisper_client.calls[0].headers
    assert "max_context" not in form  # max_context=0 would silence the prompt


async def test_lesson5_requests_carry_max_context_0_against_whisper_cpp_loops(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    """Issue #15: no decoded text is carried from one 30-second window into the next, so a
    hallucinated line cannot repeat to the end of the upload."""
    await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert whisper_client.forms[0]["max_context"] == ["0"]


async def test_an_extra_field_replaces_the_default_max_context(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    await run(RemoteTranscriber(config(extra_fields={"max_context": "64"})), chunk(tmp_path))
    assert whisper_client.forms[0]["max_context"] == ["64"]


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt": "Margaux, Yanis"},
        {"extra_fields": {"prompt": "Margaux, Yanis"}},
        {"base_url": "https://api.openai.com"},
        {"base_url": "https://API.OpenAI.com:443/"},
    ],
)
async def test_max_context_is_not_sent_with_a_prompt_or_to_openai(
    whisper_client: WhisperMock, tmp_path: Path, changes: dict[str, Any]
) -> None:
    await run(RemoteTranscriber(config(**changes)), chunk(tmp_path))
    assert "max_context" not in whisper_client.forms[0]


@pytest.mark.parametrize(
    ("hint", "language"), [(False, "fr"), (True, None), (True, "Klingon"), (True, "yue")]
)
async def test_language_is_sent_only_as_a_hinted_iso639_1_code(
    whisper_client: WhisperMock, tmp_path: Path, hint: bool, language: str | None
) -> None:
    await run(RemoteTranscriber(config(language_hint=hint)), chunk(tmp_path), language=language)
    assert "language" not in whisper_client.forms[0]


@pytest.mark.parametrize("flavor", ["whispercpp", "speaches", "openai"])
async def test_every_server_flavor_gives_the_same_transcript(
    whisper_client: WhisperMock, tmp_path: Path, flavor: str
) -> None:
    whisper_client.flavor = flavor
    result = await run(RemoteTranscriber(config()), chunk(tmp_path))
    transcript = result.transcript
    expected = [
        (start, text)
        for cue_start, cue_end, line in timeline.script("fr", 5)
        for start, _, text in timeline.words("fr", cue_start, cue_end, line)
        if start < 10_000
    ]
    words = [(w.start_ms, w.text.strip()) for s in transcript.segments for w in s.words]
    assert words == expected
    assert transcript.language == "fr"
    for seg in transcript.segments:
        assert "".join(w.text for w in seg.words).strip() == seg.text


async def test_shared_path_mode_sends_the_mapped_server_path_and_no_audio(
    whisper_client: WhisperMock,
) -> None:
    cfg = config(
        shared_path=True,
        shared_path_mappings=[
            PathMapping(remote="/data", local="/media"),
            PathMapping(remote="/srv/tv", local="/media/tv"),
        ],
    )
    transcriber = RemoteTranscriber(cfg)
    assert transcriber.max_chunk_bytes is None
    video = Path("/media/tv/Les Escargots/S01E02.mkv")
    result = await run(
        transcriber, AudioInput(path=None, source_path=video, start_ms=0, end_ms=60_000)
    )
    (form,) = whisper_client.forms
    assert form["file_path"] == ["/srv/tv/Les Escargots/S01E02.mkv"]
    assert "file" not in form
    assert whisper_client.calls[0].headers["content-type"].startswith("multipart/form-data")
    assert len(result.transcript.segments) == timeline.CUE_COUNT


async def test_shared_path_field_name_is_configurable(whisper_client: WhisperMock) -> None:
    cfg = config(shared_path=True, shared_path_field="path")
    audio = AudioInput(path=None, source_path=Path("/media/a.mkv"), start_ms=0, end_ms=1000)
    with pytest.raises(TranscriptionError, match="HTTP 400"):
        await run(RemoteTranscriber(cfg), audio)
    assert whisper_client.forms[0]["path"] == ["/media/a.mkv"]


async def test_shared_path_mode_uploads_an_extracted_chunk_without_the_path(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    """Issue #172: the job passes extracted audio when the server could not pick the chosen
    stream from the shared file; the request then carries the upload and no path."""
    cfg = config(shared_path=True, shared_path_mappings=[PathMapping(remote="/data", local="/")])
    await run(RemoteTranscriber(cfg), chunk(tmp_path))
    (form,) = whisper_client.forms
    assert form["file"] == [
        {"filename": "chunk_000.flac", "size": len(flac_bytes(10_000)), "duration_ms": 10_000}
    ]
    assert "file_path" not in form


@pytest.mark.parametrize(
    ("source", "match"),
    [
        ("media/tv/a.mkv", "absolute"),
        ("/media/tv/../../config/parlarr.db", "'..'"),
        ("/media/tv/a\x00.mkv", "absolute"),
        ("/home/parlarr/a.mkv", "no shared-path mapping covers"),
        ("/mediaextra/a.mkv", "no shared-path mapping covers"),
    ],
)
async def test_shared_path_mode_refuses_paths_the_server_must_not_see(
    whisper_client: WhisperMock, source: str, match: str
) -> None:
    cfg = config(
        shared_path=True, shared_path_mappings=[PathMapping(remote="/data", local="/media")]
    )
    audio = AudioInput(path=None, source_path=Path(source), start_ms=0, end_ms=1000)
    with pytest.raises(TranscriptionError, match=match) as info:
        await run(RemoteTranscriber(cfg), audio)
    assert not info.value.retryable
    assert whisper_client.calls == []


async def test_no_audio_without_shared_path_mode_is_an_error(whisper_client: WhisperMock) -> None:
    audio = AudioInput(path=None, source_path=Path("/media/a.mkv"), start_ms=0, end_ms=1000)
    with pytest.raises(TranscriptionError, match="shared-path mode is off"):
        await run(RemoteTranscriber(config()), audio)
    assert whisper_client.calls == []


async def test_an_oversized_answer_is_an_unsupported_response(
    whisper_client: WhisperMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(remote, "MAX_RESPONSE_BYTES", 1000)  # the canned answer is far larger
    with pytest.raises(TranscriptionError, match="larger than 1000 bytes") as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert info.value.code == "unsupported_response"
    assert not info.value.retryable
    assert len(whisper_client.calls) == 1


def test_upload_limit_comes_from_max_upload_mb() -> None:
    assert RemoteTranscriber(config(max_upload_mb=25)).max_chunk_bytes == 25_000_000


@pytest.mark.parametrize("status", [429, 500, 502, 503])
async def test_retries_twice_on_429_and_5xx(
    whisper_client: WhisperMock, tmp_path: Path, status: int
) -> None:
    whisper_client.fail("POST /v1/audio/transcriptions", status=status, times=2)
    result = await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(whisper_client.calls) == 3
    assert result.transcript.segments


async def test_gives_up_after_three_attempts_and_stays_retryable(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    whisper_client.fail("POST /v1/audio/transcriptions", status=503, times=None)
    with pytest.raises(TranscriptionError) as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(whisper_client.calls) == 3
    assert (info.value.code, info.value.retryable) == ("transcription_failed", True)
    assert "HTTP 503" in str(info.value)


@pytest.mark.parametrize(
    ("status", "hint"),
    [
        (400, "HTTP 400"),
        (401, "rejected the API key"),
        (404, "endpoint path"),
        (413, "upload is too large"),
    ],
)
async def test_client_errors_are_not_retried(
    whisper_client: WhisperMock, tmp_path: Path, status: int, hint: str
) -> None:
    whisper_client.fail("POST /v1/audio/transcriptions", status=status)
    with pytest.raises(TranscriptionError, match=hint) as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(whisper_client.calls) == 1
    assert not info.value.retryable


async def test_size_limit_of_the_server_is_reported(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    whisper_client.max_bytes = 10
    with pytest.raises(TranscriptionError, match="HTTP 413") as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert not info.value.retryable


@pytest.mark.parametrize("kind", ["malformed", "empty"])
async def test_non_json_answers_are_unsupported(
    whisper_client: WhisperMock, tmp_path: Path, kind: str
) -> None:
    whisper_client.fail("POST /v1/audio/transcriptions", kind=kind)
    with pytest.raises(TranscriptionError) as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert info.value.code == "unsupported_response"


async def test_json_without_segments_is_unsupported(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    whisper_client.responder = lambda call: {"text": "Bonjour."}
    with pytest.raises(TranscriptionError) as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert info.value.code == "unsupported_response"


def failing_transport(
    monkeypatch: pytest.MonkeyPatch, error: Exception, then: Any = None
) -> list[int]:
    """create_client returns clients whose requests raise error (once if then is a mock)."""
    attempts: list[int] = []

    async def handler(request: httpx2.Request) -> httpx2.Response:
        attempts.append(1)
        if then is not None and len(attempts) > 1:
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=then)) as client:
                return await client.send(request)
        raise error

    def create_client(policy: http.OutboundPolicy, **kwargs: Any) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler), timeout=kwargs["timeout"]
        )

    monkeypatch.setattr(http, "create_client", create_client)
    return attempts


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (httpx2.ReadTimeout("slow"), "no answer within 3600 s"),
        (httpx2.ConnectError("refused"), "cannot reach"),
    ],
)
async def test_timeouts_and_connection_errors_are_retried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception, message: str
) -> None:
    attempts = failing_transport(monkeypatch, error)
    with pytest.raises(TranscriptionError, match=message) as info:
        await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(attempts) == 3
    assert info.value.retryable


async def test_a_timeout_then_success(
    monkeypatch: pytest.MonkeyPatch, whisper_mock: WhisperMock, tmp_path: Path
) -> None:
    attempts = failing_transport(monkeypatch, httpx2.ReadTimeout("slow"), then=whisper_mock)
    result = await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(attempts) == 2
    assert result.transcript.segments


async def test_api_key_never_appears_in_logs_or_exceptions(
    whisper_client: WhisperMock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    echo = {"error": {"message": f"Incorrect API key provided: {KEY}"}}
    whisper_client.fail("POST /v1/audio/transcriptions", status=401, body=echo)
    whisper_client.fail("POST /v1/audio/transcriptions", status=500, body=echo, times=None)
    for _ in range(2):
        transcriber = RemoteTranscriber(config(api_key=SecretStr(KEY)))
        with pytest.raises(TranscriptionError) as info:
            await run(transcriber, chunk(tmp_path))
        error = info.value
        assert KEY not in str(error) and KEY not in repr(error)
        assert "***" in str(error)
    assert KEY not in caplog.text
    assert KEY not in repr(transcriber.config)


async def test_progress_and_checkpoint(whisper_client: WhisperMock, tmp_path: Path) -> None:
    seen: list[tuple[float, str]] = []
    await run(
        RemoteTranscriber(config()), chunk(tmp_path), progress=lambda f, m: seen.append((f, m))
    )
    assert [f for f, _ in seen] == [0.0, 1.0]

    class Stop(Exception):
        pass

    async def stop() -> None:
        raise Stop

    with pytest.raises(Stop):
        await run(RemoteTranscriber(config()), chunk(tmp_path), checkpoint=stop)
    assert len(whisper_client.calls) == 1  # the cancelled job sent nothing


def load_hallucinations() -> list[dict[str, Any]]:
    data = json.loads(
        (TESTS_DIR / "fixtures/transcripts/hallucinations.json").read_text(encoding="utf-8")
    )
    return [{**s, "start": s["start"] + 60, "end": s["end"] + 60} for s in data["segments"]]


async def test_lesson5_hallucination_hook_applied(
    whisper_client: WhisperMock, tmp_path: Path
) -> None:
    whisper_client.extra_segments = load_hallucinations()
    junk = re.compile(r"sous-titrage|amara|merci d'avoir regardé", re.IGNORECASE)
    received: list[list[TranscriptSegment]] = []

    def hook(segments: Sequence[TranscriptSegment]) -> list[TranscriptSegment]:
        received.append(list(segments))
        return [s for s in segments if any(c.isalpha() for c in s.text) and not junk.search(s.text)]

    audio = chunk(tmp_path, 0, 120_000)
    filtered = (await run(RemoteTranscriber(config(), segment_filter=hook), audio)).transcript
    (seen,) = received
    assert len(seen) == timeline.CUE_COUNT + 13  # the raw segments reach the hook
    texts = [s.text for s in filtered.segments]
    assert "..." not in texts and "Amara.org" not in texts
    assert not any(junk.search(t) for t in texts)
    # Heated dialogue with a high compression ratio is the filter's call, and it is kept here.
    assert "Non, c'est toi qui arrêtes, Margaux !" in texts

    raw = (await run(RemoteTranscriber(config()), audio)).transcript
    assert len(raw.segments) == timeline.CUE_COUNT + 13
    ghost = next(s for s in raw.segments if s.text == "Bon appétit.")
    assert (ghost.no_speech_prob, ghost.avg_logprob, ghost.compression_ratio) == (0.9, -1.5, 1.0)


async def test_check_reports_a_reachable_server(whisper_client: WhisperMock) -> None:
    transcriber = RemoteTranscriber(config())
    result = await transcriber.check()
    assert (result.ok, result.details) == (True, {"probe": "/health"})
    whisper_client.fail("GET /health", status=404)
    result = await transcriber.check()
    assert (result.ok, result.details) == (True, {"probe": "/v1/models"})
    await transcriber.aclose()


async def test_check_reports_a_rejected_key_and_other_errors(whisper_client: WhisperMock) -> None:
    whisper_client.api_key = KEY
    transcriber = RemoteTranscriber(config(api_key=SecretStr("sk-wrong-key")))
    whisper_client.fail("GET /health", status=404)
    result = await transcriber.check()
    assert (result.ok, result.message) == (False, "the server rejected the API key")
    whisper_client.fail("* /*", status=404, times=2)
    result = await transcriber.check()
    assert result == result.model_copy(update={"ok": False})
    assert "HTTP 404 on /health and /v1/models" in result.message
    await transcriber.aclose()


async def test_check_reports_unreachable_and_blocked_servers(
    unused_port: int, tmp_path: Path
) -> None:
    down = RemoteTranscriber(RemoteTranscriptionConfig(base_url=f"http://127.0.0.1:{unused_port}"))
    result = await down.check()
    assert not result.ok and result.message.startswith("cannot reach the server")
    await down.aclose()
    metadata = RemoteTranscriber(RemoteTranscriptionConfig(base_url="http://169.254.169.254"))
    result = await metadata.check()
    assert not result.ok and result.message.startswith("address not allowed")
    with pytest.raises(TranscriptionError, match="address not allowed") as info:
        await run(metadata, chunk(tmp_path), language=None)
    assert not info.value.retryable


@pytest.fixture
def unused_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


@pytest.mark.parametrize(
    ("url", "dns", "expected"),
    [
        ("https://api.openai.com", {"api.openai.com": ["162.159.140.245"]}, True),
        ("http://nas.lan:8080", {"nas.lan": ["192.168.1.10"]}, False),
        ("http://mixed.example", {"mixed.example": ["10.0.0.2", "2606:4700::6810:84e5"]}, True),
        ("http://tailnet.example", {"tailnet.example": ["100.101.102.103"]}, False),
        ("http://ula.example", {"ula.example": ["fd12:3456::1"]}, False),
        ("http://mapped.example", {"mapped.example": ["::ffff:192.168.0.9"]}, False),
        ("http://gone.example", {}, True),
        ("http://10.1.2.3:9000", {}, False),
        ("http://172.16.5.4", {}, False),
        ("http://127.0.0.1:8080", {}, False),
        ("http://[::1]:8080", {}, False),
        ("http://169.254.10.10", {}, False),
        ("http://8.8.8.8", {}, True),
        ("http://mac.local:8080", {}, False),
        ("http://localhost:8080", {}, False),
        ("", {}, False),
    ],
)
async def test_leaves_local_network(
    fake_dns: Callable[[dict[str, list[str]]], None],
    url: str,
    dns: dict[str, list[str]],
    expected: bool,
) -> None:
    fake_dns(dns)
    assert await leaves_local_network(url) is expected


@pytest.mark.parametrize("url", ["http://a..b:8080", f"http://{'x' * 64}.example"])
async def test_a_host_that_is_not_a_valid_name_counts_as_leaving(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    # Like socket.getaddrinfo, encode the name first: IDNA rejects an empty or 64-character
    # label with UnicodeError before any DNS query.
    def getaddrinfo(host: str, *args: object, **kwargs: object) -> list[Any]:
        host.encode("idna")
        raise AssertionError("unreachable")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    assert await leaves_local_network(url) is True


async def test_transcriber_privacy_flag_uses_the_base_url(
    fake_dns: Callable[[dict[str, list[str]]], None],
) -> None:
    fake_dns({"api.openai.com": ["162.159.140.245"]})
    public = RemoteTranscriber(RemoteTranscriptionConfig(base_url="https://api.openai.com/"))
    lan = RemoteTranscriber(RemoteTranscriptionConfig(base_url="http://192.168.1.20:8080"))
    assert await public.leaves_local_network() is True
    assert await lan.leaves_local_network() is False
    await public.aclose()
    await lan.aclose()


async def test_retry_after_is_honoured(whisper_client: WhisperMock, tmp_path: Path) -> None:
    whisper_client.fail(
        "POST /v1/audio/transcriptions", status=429, headers={"retry-after": "0.01"}, times=1
    )
    result = await run(RemoteTranscriber(config()), chunk(tmp_path))
    assert len(whisper_client.calls) == 2
    assert result.transcript.segments


def test_backoff_is_exponential_jittered_and_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 2.0)
    for attempt, (lo, hi) in enumerate([(1, 2), (2, 4), (4, 8)]):
        delays = [remote._backoff(attempt) for _ in range(50)]
        assert all(lo <= d <= hi for d in delays)
    assert remote._backoff(20) <= remote.RETRY_MAX_DELAY_S


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, 0.0),
        ("3", 3.0),
        ("1.5", 1.5),
        ("-4", 0.0),
        ("999", 60.0),
        ("nan", 0.0),  # issue #111: invalid, so no Retry-After (the backoff applies)
        ("inf", 0.0),
        ("-inf", 0.0),
        ("Wed, 21 Oct 2026 07:28:00 GMT", 0.0),
    ],
)
def test_retry_after_parsing(header: str | None, expected: float) -> None:
    headers = {"retry-after": header} if header is not None else {}
    assert remote._retry_after(httpx2.Response(429, headers=headers)) == expected
