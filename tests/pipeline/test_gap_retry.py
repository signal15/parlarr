"""Unheard stretches re-sent once as short clips (issue #39): Whisper misses stretches of speech
inside a chunk, and a second request for a missed stretch usually brings it back. For a Whisper
primary the transcribe stage sends every run of unheard reference cues once more as a clip
padded by 2 s, keeps the words that start in the transcript's hole around the run, and checks
the coverage again, so ``transcript_gaps`` lists only what is still unheard."""

import logging
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.ffmpeg import FfmpegError
from parlarr.core.models import Transcript, TranscriptSegment, Word
from parlarr.db.models.jobs import JobStage
from parlarr.db.session import session_scope
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.stages import StageId
from parlarr.pipeline.stages import transcribe as stage
from parlarr.pipeline.stages.transcribe import TranscribeStage
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.transcribe import AudioInput, TranscriptionError, TranscriptionResult, remote
from tests.mocks.base import RecordedCall
from tests.pipeline.test_coverage import LABEL, REFERENCE, SPANS, english_sidecar, reference
from tests.pipeline.test_stages import FakeJob, FakeTranscriber, context, plan, snapshot
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory
from tests.synth.timeline import cue_span

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

GAPS = "transcript_gaps"
CUE = 12  # 25.0 to 26.6 s: its clip, 23.0 to 28.6 s, is within 10 % of the 60 s file
STRETCH = "00:11 to 00:22"  # cues 5 to 10: a 15.6 s clip, over 10 % of the file
TRANSCRIBE = "POST /v1/audio/transcriptions"


def clip_of(first: int, last: int) -> tuple[int, int]:
    return max(0, cue_span(first)[0] - 2000), cue_span(last)[1] + 2000


class Resends(FakeTranscriber):
    """One word per reference cue that starts in the requested audio, at the cue's times and
    named after it. The chunks miss the cues in ``missed``; a clip (an upload named gap_*)
    hears every cue in it, hears nothing (``clip="empty"``) or raises ``clip``."""

    def __init__(self, missed: set[int] | range, clip: str | Exception = "words") -> None:
        super().__init__(None)
        self.missed, self.clip = set(missed), clip
        self.inputs: list[AudioInput] = []

    async def transcribe(self, audio: AudioInput, **kwargs: Any) -> TranscriptionResult:
        self.inputs.append(audio)
        self.calls.append((audio.start_ms, audio.end_ms))
        is_clip = audio.path is not None and audio.path.name.startswith("gap_")
        if is_clip and isinstance(self.clip, Exception):
            raise self.clip
        words = [
            Word(start_ms=a, end_ms=b, text=f" mot{k}")
            for k, (a, b) in enumerate(SPANS)
            if audio.start_ms <= a < audio.end_ms and (is_clip or k not in self.missed)
        ]
        if is_clip and self.clip == "empty":
            words = []
        segments = [
            TranscriptSegment(start_ms=w.start_ms, end_ms=w.end_ms, text=w.text, words=[w])
            for w in words
        ]
        return TranscriptionResult(
            transcript=Transcript(language="fr", segments=segments),
            audio_ms=audio.end_ms - audio.start_ms,
            model="whisper-1",
        )


async def whisper_job(
    tmp_path: Path, synth: SynthFactory, transcriber: Resends, **sections: dict[str, Any]
) -> tuple[StageContext, FakeJob, int]:
    """A Whisper-primary transcribe stage over the 60 s synthetic file, checked against a
    reference with one cue per synthetic line."""
    media = synth("audio_only")
    ctx, job = context(
        tmp_path,
        snap=snapshot(**sections),
        payload=GeneratePayload(video_path=str(media.video), language="fr"),
        source_plan=plan(SourceKind.WHISPER),
    )
    probed = await probe.probe(media.video)
    assert probed.duration_ms is not None
    ctx.work.write_json("probe.json", probed)
    ctx.work.write_json(REFERENCE, reference(SPANS))
    ctx.results[StageId.SELECT] = {"coverageReference": LABEL}
    ctx._transcriber = transcriber
    return ctx, job, probed.duration_ms


def heard(ctx: StageContext) -> list[str]:
    transcript = ctx.work.read_model("transcript.json", Transcript)
    starts = [s.start_ms for s in transcript.segments]
    assert starts == sorted(starts)
    return [w.text for s in transcript.segments for w in s.words]


def gaps(message: str) -> list[tuple[str, str]]:
    return [(GAPS, f"no words transcribed in {message}")]


@pytest.mark.parametrize("cue", [CUE, 0], ids=["middle", "clamped-at-start"])
async def test_an_unheard_cue_is_recovered_from_one_padded_clip(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory, cue: int
) -> None:
    transcriber = Resends({cue})
    ctx, job, duration = await whisper_job(tmp_path, synth_media_factory, transcriber)
    data = await TranscribeStage().run(ctx)
    start, end = clip = clip_of(cue, cue)
    assert transcriber.calls == [(0, duration), clip]
    assert heard(ctx) == [f" mot{k}" for k in range(28)]  # the words once, in time order
    assert [(u.task, u.audio_ms) for u in job.usage] == [
        ("transcription", duration),
        ("transcription", end - start),
    ]
    assert data == {
        "chunks": 1,
        "segments": 28,
        "coverage": 1.0,
        "unheardCues": 0,
        "retriedGaps": 1,
        "recoveredCues": 1,
    }
    assert job.warnings == []
    assert ctx.work.exists(f"audio/gap_{start}_{end}.flac")
    assert "re-sending unheard stretch 1 of 1" in job.messages


async def test_words_a_clip_repeats_in_its_padding_are_added_once(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cues 12 and 14 are unheard: both clips hold cue 13 in their padding, the first also
    cue 11 and the second cue 15, which the transcript already has."""
    monkeypatch.setattr(stage, "RETRY_SHARE", 0.2)  # two 5.6 s clips
    transcriber = Resends({CUE, CUE + 2})
    ctx, _, _ = await whisper_job(tmp_path, synth_media_factory, transcriber)
    data = await TranscribeStage().run(ctx)
    assert transcriber.calls[1:] == [clip_of(CUE, CUE), clip_of(CUE + 2, CUE + 2)]
    start, end = clip_of(CUE, CUE)
    answer = ctx.work.read_model(f"transcript/gap_{start}_{end}.json", Transcript)
    assert [s.text for s in answer.segments] == [" mot11", " mot12", " mot13"]
    assert heard(ctx) == [f" mot{k}" for k in range(28)]
    assert data is not None and data["retriedGaps"] == 2 and data["recoveredCues"] == 2


async def test_a_rerun_reuses_the_clip_file_without_a_request(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    transcriber = Resends({CUE})
    ctx, job, _ = await whisper_job(tmp_path, synth_media_factory, transcriber)
    first = await TranscribeStage().run(ctx)
    transcriber.calls.clear()
    (ctx.work.root / "transcript.json").unlink()
    again = await TranscribeStage().run(ctx)
    assert transcriber.calls == []
    assert len(job.usage) == 2  # the chunk and the clip of the first run
    assert again == first and again is not None and again["recoveredCues"] == 1
    assert heard(ctx) == [f" mot{k}" for k in range(28)]


@pytest.mark.parametrize("limit", ["share", "upload"])
async def test_a_clip_over_the_cap_is_not_sent_and_stays_reported(
    job_db: None,
    tmp_path: Path,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
) -> None:
    """In time order: the 15.6 s clip of cues 5 to 10 passes 10 % of the runtime (or, with the
    cap raised, a 1 MB upload holds 29 s of FLAC and cues 5 to 20 need 35.6 s) and is skipped;
    the later clip of cue 24 still fits and is sent."""
    last, sections = 10, {}
    if limit == "upload":
        monkeypatch.setattr(stage, "RETRY_SHARE", 1.0)
        last, sections = 20, {"transcription": {"remote": {"max_upload_mb": 1}}}
    transcriber = Resends({*range(5, last + 1), 24})
    ctx, job, duration = await whisper_job(tmp_path, synth_media_factory, transcriber, **sections)
    data = await TranscribeStage().run(ctx)
    assert transcriber.calls == [(0, duration), clip_of(24, 24)]
    stretch = STRETCH if limit == "share" else "00:11 to 00:42"
    assert job.warnings == gaps(f"1 stretch where {LABEL} has lines: {stretch}")
    assert data is not None and data["retriedGaps"] == 1 and data["recoveredCues"] == 1
    assert data["unheardCues"] == last - 4


async def test_a_local_backend_sends_a_clip_longer_than_one_upload(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the remote backend uploads, so only it limits a clip to max_upload_mb."""
    monkeypatch.setattr(stage, "RETRY_SHARE", 1.0)
    transcriber = Resends(range(5, 21))
    transcriber.name = "local_whisper"
    sections = {"transcription": {"remote": {"max_upload_mb": 1}}}
    ctx, job, duration = await whisper_job(tmp_path, synth_media_factory, transcriber, **sections)
    data = await TranscribeStage().run(ctx)
    assert transcriber.calls == [(0, duration), clip_of(5, 20)]
    assert job.warnings == [] and data is not None and data["recoveredCues"] == 16


@pytest.mark.parametrize("error", ["transcription", "ffmpeg"])
async def test_a_failed_clip_stops_the_retries_and_keeps_the_transcript(
    job_db: None,
    tmp_path: Path,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
    error: str,
) -> None:
    monkeypatch.setattr(stage, "RETRY_SHARE", 1.0)
    failure = TranscriptionError("no answer within 600 s", retryable=True)
    transcriber = Resends({*range(5, 11), 20}, clip=failure)
    if error == "ffmpeg":
        transcriber.clip = "words"
        extract = stage.extract_audio

        async def broken(video: Path, out: Path, **kwargs: Any) -> Path:
            if out.name.startswith("gap_"):
                raise FfmpegError("ffmpeg exited with status 1", returncode=1)
            return await extract(video, out, **kwargs)

        monkeypatch.setattr(stage, "extract_audio", broken)
    ctx, job, duration = await whisper_job(tmp_path, synth_media_factory, transcriber)
    data = await TranscribeStage().run(ctx)
    sent = [(0, duration), clip_of(5, 10)] if error == "transcription" else [(0, duration)]
    assert transcriber.calls == sent  # the clip of cue 20 is not tried after the failure
    reason = "no answer within 600 s" if error == "transcription" else "ffmpeg exited with status 1"
    assert job.warnings == gaps(
        f"1 stretch where {LABEL} has lines: {STRETCH}; re-sending unheard stretches stopped: "
        f"{reason}"
    )
    assert len(heard(ctx)) == 21 and len(job.usage) == 1
    assert data is not None and data["retriedGaps"] == 0 and data["recoveredCues"] == 0


@pytest.mark.parametrize(
    ("message", "reason"),
    [("no answer within 600 s", "no answer within 600 s"), ("", "TranscriptionError")],
)
async def test_a_failed_clip_without_a_reported_stretch_is_logged(
    job_db: None,
    tmp_path: Path,
    synth_media_factory: SynthFactory,
    caplog: pytest.LogCaptureFixture,
    message: str,
    reason: str,
) -> None:
    """A single unheard cue is never reported, so the reason the retry stopped goes to the log.
    An error without a message is named by its type."""
    failure = TranscriptionError(message, retryable=True)
    transcriber = Resends({CUE}, clip=failure)
    ctx, job, _ = await whisper_job(tmp_path, synth_media_factory, transcriber)
    with caplog.at_level(logging.WARNING, logger=stage.__name__):
        data = await TranscribeStage().run(ctx)
    assert job.warnings == []
    assert f"re-sending unheard stretches stopped: {reason}\n" in caplog.text + "\n"
    assert data is not None and data["unheardCues"] == 1 and data["retriedGaps"] == 0


async def test_a_cue_past_the_end_of_the_audio_gets_no_clip(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    """A reference cue that starts more than the padding after the audio ends has nothing to
    re-send."""
    transcriber = Resends(set())
    ctx, _, duration = await whisper_job(tmp_path, synth_media_factory, transcriber)
    ctx.work.write_json(REFERENCE, reference([*SPANS, (duration + 2500, duration + 4000)]))
    data = await TranscribeStage().run(ctx)
    assert transcriber.calls == [(0, duration)]
    assert data is not None and data["unheardCues"] == 1 and data["retriedGaps"] == 0


async def test_an_empty_clip_answer_leaves_the_stretch_reported(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stage, "RETRY_SHARE", 1.0)
    transcriber = Resends(range(5, 11), clip="empty")
    ctx, job, _ = await whisper_job(tmp_path, synth_media_factory, transcriber)
    data = await TranscribeStage().run(ctx)
    assert transcriber.calls[1:] == [clip_of(5, 10)]
    assert job.warnings == gaps(f"1 stretch where {LABEL} has lines: {STRETCH}")
    assert len(job.usage) == 2 and len(heard(ctx)) == 22
    assert data is not None and data["retriedGaps"] == 1 and data["recoveredCues"] == 0
    assert data["unheardCues"] == 6


async def test_a_clip_is_uploaded_in_shared_path_mode(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    transcriber = Resends({CUE})
    remote_cfg = {"base_url": "http://w.local", "shared_path": True}
    ctx, _, _ = await whisper_job(
        tmp_path, synth_media_factory, transcriber, transcription={"remote": remote_cfg}
    )
    await TranscribeStage().run(ctx)
    chunk, clip = transcriber.inputs
    start, end = clip_of(CUE, CUE)
    assert chunk.path is None  # the server reads the shared file
    assert clip.path == ctx.work.path(f"audio/gap_{start}_{end}.flac") and clip.path.is_file()
    assert (clip.source_path, clip.start_ms, clip.end_ms) == (ctx.video, start, end)
    assert heard(ctx) == [f" mot{k}" for k in range(28)]


# --- a whole job ---


def clip_responder(pipeline: Pipeline, start_ms: int) -> None:
    """The first upload (the chunk) misses what ``drop`` names; later uploads are clips that
    start at start_ms and hear everything."""
    whisper = pipeline.whisper

    def respond(call: RecordedCall) -> dict[str, Any]:
        duration = whisper.forms[-1]["file"][0]["duration_ms"]
        if len(whisper.forms) == 1:
            return whisper.verbose_json(duration)
        whisper.drop = set()
        return whisper.verbose_json(duration, offset_ms=start_ms)

    whisper.responder = respond


async def test_lesson5_a_stretch_whisper_skipped_is_recovered_from_a_short_clip(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reported case: Whisper returns nothing for six lines in a row inside an upload that
    kept the rest, and a second request for that stretch brings them back. The job completes
    with every line and without a gap warning."""
    monkeypatch.setattr(stage, "RETRY_SHARE", 0.5)  # the 15.6 s clip is over 10 % of 60 s
    media = pipeline.media("audio_only")
    english_sidecar(media.video)
    start, end = clip_of(5, 10)
    pipeline.whisper.drop = set(range(5, 11))
    clip_responder(pipeline, start)
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert not [w for w in job.warnings if w["code"] == GAPS]
    uploads = [form["file"][0]["duration_ms"] for form in pipeline.whisper.forms]
    assert len(uploads) == 2 and uploads[1] == end - start
    async with session_scope() as session:
        transcribe = await session.get(JobStage, (job.id, "transcribe"))
    assert transcribe is not None
    assert transcribe.data["coverage"] == 1.0
    assert transcribe.data["retriedGaps"] == 1 and transcribe.data["recoveredCues"] == 6


async def test_a_clip_the_server_fails_neither_fails_the_job_nor_switches_the_source(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retryable server error on a clip, after the client's own retries, stops the retries:
    the job completes from the stitched transcript and names the reason in the gap warning,
    without the transcription_fallback that a failed chunk causes."""
    monkeypatch.setattr(stage, "RETRY_SHARE", 0.5)
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 0.0)
    media = pipeline.media("audio_only")
    english_sidecar(media.video)
    whisper = pipeline.whisper
    whisper.drop = set(range(5, 11))

    def respond(call: RecordedCall) -> dict[str, Any]:
        whisper.fail(TRANSCRIBE, status=503, times=None)  # every later request
        return whisper.verbose_json(whisper.forms[-1]["file"][0]["duration_ms"])

    whisper.responder = respond
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert [w["code"] for w in job.warnings if w["code"] == "transcription_fallback"] == []
    (warning,) = [w for w in job.warnings if w["code"] == GAPS]
    assert warning["message"].startswith(
        f"no words transcribed in 1 stretch where {LABEL} has lines: {STRETCH}; "
        "re-sending unheard stretches stopped: "
    )
    assert job.result is not None and job.result["source_kind"] == "whisper"
    assert len(whisper.calls_to(*TRANSCRIBE.split())) == 1 + 1 + remote.RETRIES
