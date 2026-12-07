"""Shared-path transcription and the chosen audio stream (issue #172): a server that reads the
shared file decodes its first or default audio stream, so when select chose another stream the
transcribe stage uploads the extracted stream instead and records a job warning."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.health import CheckResult
from parlarr.core.models import Transcript, TranscriptSegment
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline.stages.transcribe import TranscribeStage, _server_picks
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.sources.models import ProbeResult, TrackInfo, TrackKind
from parlarr.transcribe import AudioInput, TranscriptionResult
from tests.mocks.whisper import audio_duration_ms
from tests.pipeline.test_stages import context, plan, snapshot
from tests.plugins.pipeline import Pipeline

pytestmark = pytest.mark.anyio

FALLBACK = "shared_path_stream_fallback"


def film(path: Path, seconds: int, *tones: tuple[str, int]) -> Path:
    """An invented film: a test-pattern video plus one tone per (language, seconds); the first
    audio stream is the default one. Stream indices: video 0, audio 1, 2, ..."""
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi"]
    args += ["-i", f"testsrc2=size=160x90:rate=5:duration={seconds}"]
    for n, (_, length) in enumerate(tones):
        args += ["-f", "lavfi", "-i", f"sine=frequency={440 + 220 * n}:duration={length}"]
    args += ["-map", "0:v", *[a for n in range(len(tones)) for a in ("-map", f"{n + 1}:a")]]
    for n, (language, _) in enumerate(tones):
        args += [f"-metadata:s:a:{n}", f"language={language}"]
        args += [f"-disposition:a:{n}", "default" if n == 0 else "0"]
    subprocess.run([*args, "-c:v", "mpeg4", "-c:a", "aac", "-b:a", "32k", str(path)], check=True)
    return path


def track(index: int, *, default: bool = False, channels: int = 2) -> TrackInfo:
    return TrackInfo(
        index=index, kind=TrackKind.AUDIO, codec="aac", language=None, raw_language=None,
        title=None, forced=False, default=default, hearing_impaired=False, is_text=False,
        is_image=False, channels=channels,
    )  # fmt: skip


VIDEO = track(0).model_copy(update={"kind": TrackKind.VIDEO})


@pytest.mark.parametrize(
    ("tracks", "chosen", "shared"),
    [
        ([track(1)], 1, True),
        ([track(1, default=True), track(2)], 1, True),
        ([track(1, default=True), track(2)], 2, False),  # the audit case: French is stream 2
        ([track(1), track(2, default=True)], 2, False),  # decode_audio would take stream 1
        ([track(1), track(2, default=True)], 1, False),  # ffmpeg would take the default one
        ([track(1, default=True), track(2, default=True)], 1, False),
        ([track(1, channels=2), track(2, channels=6)], 1, False),  # ffmpeg: most channels
        ([track(1, channels=6), track(2, channels=2)], 1, True),
        ([track(1, default=True, channels=2), track(2, channels=6)], 1, True),
    ],
)
def test_shared_path_only_when_the_server_would_pick_the_chosen_stream(
    tracks: list[TrackInfo], chosen: int, shared: bool
) -> None:
    result = ProbeResult(
        video_path="/media/Invented.mkv", size=1, mtime_ns=1, duration_ms=1000, format_name=None,
        tracks=[VIDEO, *tracks], sidecars=[],
    )  # fmt: skip
    assert _server_picks(result, chosen) is shared


class Recorder:
    """A transcriber that records each AudioInput and the duration of its extracted audio."""

    name = "remote_whisper"
    max_chunk_bytes = None  # what RemoteTranscriber reports in shared-path mode

    def __init__(self) -> None:
        self.calls: list[tuple[AudioInput, int | None]] = []

    async def check(self) -> CheckResult:
        return CheckResult(ok=True, message="ok")

    async def transcribe(self, audio: AudioInput, **kwargs: Any) -> TranscriptionResult:
        ms = audio_duration_ms(audio.path.read_bytes()) if audio.path else None
        self.calls.append((audio, ms))
        # One segment, so no empty-chunk warning joins the warnings these tests check.
        segment = TranscriptSegment(start_ms=audio.start_ms, end_ms=audio.end_ms, text=" Salut")
        transcript = Transcript(language="fr", duration_ms=None, segments=[segment])
        return TranscriptionResult(transcript=transcript, audio_ms=1000, model="whisper-1")

    async def aclose(self) -> None:
        return None


async def run_stage(tmp_path: Path, video: Path, stream: int) -> tuple[Recorder, list[Any]]:
    remote = {"base_url": "http://w.local", "shared_path": True, "max_upload_mb": 1}
    ctx, job = context(
        tmp_path,
        snap=snapshot(transcription={"backend": "remote", "remote": remote}),
        payload=GeneratePayload(video_path=str(video), language="fr"),
        source_plan=plan(SourceKind.WHISPER).model_copy(update={"audio_stream_index": stream}),
    )
    ctx.work.write_json("probe.json", await probe.probe(video))
    recorder = Recorder()
    ctx._transcriber = recorder
    await TranscribeStage().run(ctx)
    return recorder, job.warnings


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_non_default_stream_is_uploaded_in_upload_sized_chunks(
    job_db: None, tmp_path: Path
) -> None:
    video = film(tmp_path / "Invented Duet (2022).mkv", 40, ("eng", 40), ("fre", 30))
    recorder, warnings = await run_stage(tmp_path, video, 2)
    # 1 MB of FLAC holds about 29 s, so 40 s are two uploads, not one shared-path request.
    assert len(recorder.calls) == 2
    assert all(audio.path is not None for audio, _ in recorder.calls)
    (first, first_ms), (last, last_ms) = recorder.calls
    assert first_ms is not None and abs(first_ms - (first.end_ms - first.start_ms)) <= 100
    # The French stream ends at 30 s; the default English one would run to 40 s.
    assert last_ms is not None and abs(last_ms - (30_000 - last.start_ms)) <= 100
    assert [code for code, _ in warnings] == [FALLBACK]
    assert "audio stream #2 is not the file's first and default" in warnings[0][1]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_single_stream_keeps_the_shared_path(job_db: None, tmp_path: Path) -> None:
    video = film(tmp_path / "Invented Solo (2022).mkv", 40, ("fre", 40))
    recorder, warnings = await run_stage(tmp_path, video, 1)
    ((audio, _),) = recorder.calls  # one request for the whole file, no upload limit
    assert audio.path is None and audio.start_ms == 0 and abs(audio.end_ms - 40_000) <= 100
    assert warnings == []


def shared_path(pipeline: Pipeline) -> dict[str, Any]:
    return {"remote": {"base_url": pipeline.whisper_url, "shared_path": True}}


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson9_shared_path_job_uploads_the_chosen_stream_and_warns(
    pipeline: Pipeline,
) -> None:
    """The audit's job: stream 1 English (default), stream 2 French. Select plans stream 2, so
    the request carries the extracted French audio, not the file's path."""
    video = film(pipeline.root / "Invented Duet (2022).mkv", 20, ("eng", 20), ("fre", 12))
    await pipeline.configure(transcription=shared_path(pipeline))
    job = await pipeline.generate(video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    (form,) = pipeline.whisper.forms
    assert "file_path" not in form
    (upload,) = form["file"]
    assert abs(upload["duration_ms"] - 12_000) <= 100  # French; English runs for 20 s
    warning = next(w for w in job.warnings if w["code"] == FALLBACK)
    assert warning["stage"] == "transcribe"
    assert "#2" in warning["message"] and str(pipeline.root) not in warning["message"]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson9_shared_path_job_with_one_audio_stream_sends_the_path(
    pipeline: Pipeline,
) -> None:
    media = pipeline.media("audio_only")
    await pipeline.configure(transcription=shared_path(pipeline))
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    (form,) = pipeline.whisper.forms
    assert "file" not in form
    assert Path(form["file_path"][0]).resolve() == media.video.resolve()
    assert FALLBACK not in [w["code"] for w in job.warnings]
