"""Fallback after a transcription failure (issue #97 item 1, D-A9): when the transcription
server fails after its own retries (connection error, timeout, HTTP 429/5xx), the job re-runs
select once with transcription unavailable and continues with the next enabled source of the
priority list, recording why; with no other source the transcribe stage fails with a message
naming every kind's reason. Other transcription errors and forced sources never switch."""

import pytest

from parlarr.db.models.jobs import Job
from parlarr.jobs import queue, resources
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy, Resource
from parlarr.transcribe import remote
from tests.mocks.server import serve
from tests.pipeline.test_resume import hold_translation, wait_event
from tests.pipeline.test_runner import stage_rows
from tests.plugins.jobs import job_row, wait_status, wait_until
from tests.plugins.pipeline import FINAL, Pipeline

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

TRANSCRIBE = "POST /v1/audio/transcriptions"


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 0.0)


async def _attempted(job_id: int) -> Job:
    """The job's first run has ended (a transient failure requeues it with attempt 1)."""

    async def done() -> bool:
        job = await job_row(job_id)
        return job.attempt > 0 or job.status in FINAL

    await wait_until(done, timeout=60)
    return await job_row(job_id)


async def test_lesson9_server_that_disappears_mid_job_falls_back_to_the_embedded_track(
    pipeline: Pipeline,
) -> None:
    """Acceptance: select checks the server (it answers) and plans Hybrid; the server is gone
    before the first chunk is sent, so the job continues with the embedded French track."""
    media = pipeline.media()
    limiter = resources.limiter(Resource.TRANSCRIPTION)
    with serve(pipeline.whisper) as url:  # a server of its own that the test can stop
        await pipeline.configure(transcription={"remote": {"base_url": url}})
        await limiter.acquire()  # holds the transcribe stage before its first request
        try:
            ref = await queue.enqueue(
                JobType.GENERATE,
                GeneratePayload(video_path=str(media.video), language="fr"),
                title=media.video.stem,
                requested_by=RequestedBy.API,
            )

            async def selected() -> bool:
                select = (await stage_rows(ref.id)).get("select")
                return select is not None and select.status == "completed"

            await wait_until(selected, timeout=30)
        except BaseException:
            limiter.release()
            raise
    limiter.release()  # the server has stopped: every request now fails to connect
    job = await wait_status(ref.id, *FINAL, timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "embedded"
    assert pipeline.whisper.calls_to(*TRANSCRIBE.split()) == []
    warning = next(w for w in job.warnings if w["code"] == "transcription_fallback")
    assert warning["stage"] == "transcribe"
    assert "cannot reach the transcription server" in warning["message"]
    stages = await stage_rows(job.id)
    assert stages["transcribe"].status == "skipped"
    assert stages["transcribe"].message == warning["message"]
    assert stages["transcribe"].message.startswith("transcription failed during the job (")
    assert "; continuing with Embedded #" in stages["transcribe"].message
    assert stages["select"].data["source"] == "embedded"
    hybrid = next(s for s in stages["select"].data["skipped"] if s["kind"] == "hybrid")
    assert hybrid["reason"].startswith("transcription failed during the job")
    assert stages["acquire"].message != stages["transcribe"].message  # its own message


async def test_server_errors_fall_back_to_the_sidecar(pipeline: Pipeline) -> None:
    """HTTP 503 on every transcription request after the retries: a file whose only French
    text is a sidecar continues with that sidecar."""
    media = pipeline.media("sidecar_only")
    pipeline.whisper.fail(TRANSCRIBE, status=503, times=None)
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "sidecar"
    assert len(pipeline.whisper.calls_to(*TRANSCRIBE.split())) == remote.RETRIES + 1
    assert [w["code"] for w in job.warnings] == ["transcription_fallback"]
    assert "HTTP 503" in job.warnings[0]["message"]
    assert "continuing with Sidecar · fr.srt" in job.warnings[0]["message"]


async def test_no_other_source_fails_the_stage_with_every_reason(pipeline: Pipeline) -> None:
    """Whisper is the only source of an audio-only file: the transcribe stage fails with a
    clear message and the job keeps its transient retry (the server may come back)."""
    media = pipeline.media("audio_only")
    pipeline.whisper.fail(TRANSCRIBE, status=503, times=None)
    ref = await queue.enqueue(
        JobType.GENERATE,
        GeneratePayload(video_path=str(media.video), language="fr"),
        title=media.video.stem,
        requested_by=RequestedBy.API,
    )
    job = await _attempted(ref.id)
    assert (job.status, job.attempt, job.error_code) == ("queued", 1, "transcription_failed")
    assert job.not_before is not None  # retried after jobs.retry_delays_s[0]
    message = job.error_message or ""
    assert message.startswith("no other source can be used instead: no usable French source: ")
    assert (
        "whisper: transcription failed during the job (transcription server answered HTTP 503"
        in message
    )
    assert "embedded: no accepted embedded French text track" in message
    stages = await stage_rows(ref.id)
    assert stages["transcribe"].status == "failed"
    assert stages["transcribe"].error == message  # the retry runs it again
    # Issue #130: the row and the job show why transcription failed, not the select re-run's
    # "checking subtitle tracks".
    reason = "transcription failed during the job (transcription server answered HTTP 503"
    assert (stages["transcribe"].message or "").startswith(reason)
    assert (job.progress_message or "").startswith(reason)
    # No fallback warning; only the select stage's note that Hybrid was passed over (issue #37).
    assert [w["code"] for w in job.warnings] == ["hybrid_skipped"]
    await queue.cancel(ref.id)


async def test_a_forced_source_and_client_errors_never_switch(pipeline: Pipeline) -> None:
    """D-A9 still holds where no fallback applies: a forced Whisper source fails instead of
    switching, and a non-transient error (HTTP 400) fails the stage as before."""
    media = pipeline.media()
    pipeline.whisper.fail(TRANSCRIBE, status=503, times=None)
    ref = await queue.enqueue(
        JobType.GENERATE,
        GeneratePayload(video_path=str(media.video), language="fr", source="whisper"),
        title=media.video.stem,
        requested_by=RequestedBy.API,
    )
    forced = await _attempted(ref.id)
    assert forced.error_code == "transcription_failed"
    assert (forced.error_message or "").startswith("no other source can be used instead")
    await queue.cancel(ref.id)

    pipeline.whisper.reset()
    pipeline.whisper.fail(TRANSCRIBE, status=400, times=None)
    job = await pipeline.generate(pipeline.media().video, language="fr")
    assert (job.status, job.error_code) == ("failed", "transcription_failed")
    assert "HTTP 400" in (job.error_message or "")
    assert job.warnings == []
    assert (await stage_rows(job.id))["transcribe"].status == "failed"


async def test_a_job_paused_after_the_fallback_resumes_from_the_fallback_source(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resume mid-fallback: the job falls back to the sidecar, is paused during translation and
    resumed. The resumed run keeps the sidecar plan and the skipped transcribe stage, sends no
    further transcription request and records the fallback warning once."""
    media = pipeline.media("sidecar_only")
    pipeline.whisper.fail(TRANSCRIBE, status=503, times=None)
    with hold_translation(monkeypatch, at_cue=0) as (reached, release):
        ref = await queue.enqueue(
            JobType.GENERATE,
            GeneratePayload(video_path=str(media.video), language="fr"),
            title=media.video.stem,
            requested_by=RequestedBy.API,
        )
        await wait_event(reached)
        await queue.pause(ref.id)
        paused = await wait_status(ref.id, "paused", timeout=30)
        release.set()
    assert paused.pause_reason == "user"
    requests = len(pipeline.whisper.calls_to(*TRANSCRIBE.split()))
    assert requests == remote.RETRIES + 1
    await queue.resume(ref.id)
    job = await wait_status(ref.id, *FINAL, timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "sidecar"
    assert len(pipeline.whisper.calls_to(*TRANSCRIBE.split())) == requests
    fallbacks = [w for w in job.warnings if w["code"] == "transcription_fallback"]
    assert len(fallbacks) == 1
    stages = await stage_rows(job.id)
    assert stages["transcribe"].status == "skipped"
    assert stages["transcribe"].message == fallbacks[0]["message"]
    assert stages["select"].data["source"] == "sidecar"
