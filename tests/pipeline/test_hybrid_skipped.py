"""The ``hybrid_skipped`` job warning (issue #37): a job whose priority list ranks Hybrid above
Whisper but ends up with Whisper alone says so, and why, in the select stage."""

from pathlib import Path
from typing import Any

import pytest

from parlarr.core.models import SourceCue
from parlarr.db.models.jobs import Job
from parlarr.jobs import queue
from parlarr.jobs.maintenance import model_check
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy
from parlarr.pipeline.stages import acquire
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import ocr
from parlarr.transcribe import remote
from parlarr.translate.base import ModelUnavailable
from tests.pipeline.test_select import add_forced_sidecar
from tests.plugins.jobs import wait_status
from tests.plugins.pipeline import FINAL, Pipeline
from tests.synth.media import write_srt

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

PREFIX = "Hybrid was not used, so this job uses Whisper alone: "


def order(*kinds: SourceKind, disabled: tuple[SourceKind, ...] = ()) -> list[dict[str, Any]]:
    """``kinds`` first, then the rest in the default order; OCR and ``disabled`` are off."""
    rest = [k for k in SourceKind if k not in kinds]
    return [
        {"kind": k.value, "enabled": k is not SourceKind.OCR and k not in disabled}
        for k in (*kinds, *rest)
    ]


def add_english_sidecar(video: Path) -> None:
    """A full English subtitle next to the video: a text track, but not in the job's language."""
    lines = ["The kettle is on.", "Who left the gate open?", "Bring the blue umbrella."]
    write_srt(
        video.with_name(f"{video.stem}.en.srt"),
        [(k * 3000, k * 3000 + 2000, lines[k % len(lines)]) for k in range(30)],
    )


def hybrid_warnings(job: Job) -> list[dict[str, Any]]:
    return [w for w in job.warnings or [] if w["code"] == "hybrid_skipped"]


async def whisper_job(pipeline: Pipeline, video: Path) -> Job:
    job = await pipeline.generate(video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "whisper"
    return job


async def test_english_sidecar_only_warns_once_with_every_reason(pipeline: Pipeline) -> None:
    """The reported case: French audio, only an English subtitle, default order."""
    media = pipeline.media("audio_only")
    add_english_sidecar(media.video)
    job = await whisper_job(pipeline, media.video)
    (warning,) = hybrid_warnings(job)
    assert warning["stage"] == "select"
    assert warning["message"].startswith(PREFIX)
    assert "French" in warning["message"]
    assert "embedded: no accepted embedded French text track" in warning["message"]
    assert "sidecar: no accepted sidecar French text track" in warning["message"]
    assert "bazarr: no Bazarr connection is configured" in warning["message"]


async def test_image_track_only_names_the_pgs_track(pipeline: Pipeline) -> None:
    (warning,) = hybrid_warnings(await whisper_job(pipeline, pipeline.media("image_only").video))
    assert "PGS" in warning["message"] and "need OCR" in warning["message"]


async def test_forced_sidecar_only_names_the_gate_rejection(pipeline: Pipeline) -> None:
    media = pipeline.media("audio_only")
    add_forced_sidecar(media.video)
    (warning,) = hybrid_warnings(await whisper_job(pipeline, media.video))
    assert "Marked as forced" in warning["message"]


async def test_disabled_bazarr_is_named(pipeline: Pipeline) -> None:
    await pipeline.configure(sources={"priority": order(disabled=(SourceKind.BAZARR,))})
    (warning,) = hybrid_warnings(await whisper_job(pipeline, pipeline.media("audio_only").video))
    assert "bazarr: disabled" in warning["message"]


@pytest.mark.parametrize(
    ("variant", "priority", "fields", "source"),
    [
        ("sidecar_only", None, {}, "hybrid"),
        ("audio_only", order(SourceKind.WHISPER), {}, "whisper"),
        ("audio_only", order(disabled=(SourceKind.HYBRID,)), {}, "whisper"),
        ("audio_only", None, {"source": "whisper"}, "whisper"),
    ],
    ids=["hybrid-primary", "whisper-above-hybrid", "hybrid-disabled", "forced-whisper"],
)
async def test_no_warning_unless_the_priority_list_passed_over_hybrid(
    pipeline: Pipeline,
    variant: str,
    priority: list[dict[str, Any]] | None,
    fields: dict[str, Any],
    source: str,
) -> None:
    if priority is not None:
        await pipeline.configure(sources={"priority": priority})
    job = await pipeline.generate(pipeline.media(variant).video, language="fr", **fields)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == source
    assert hybrid_warnings(job) == []


async def test_select_paused_at_the_model_check_warns_once(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The select stage runs twice (model-check pause, then resume): one warning."""
    calls = 0
    real = model_check.ensure_available

    async def gone_once(settings: Any, *, hybrid: bool) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ModelUnavailable("invented-model")
        await real(settings, hybrid=hybrid)

    monkeypatch.setattr(model_check, "ensure_available", gone_once)
    media = pipeline.media("audio_only")
    ref = await queue.enqueue(
        JobType.GENERATE,
        GeneratePayload(video_path=str(media.video), language="fr"),
        title=media.video.stem,
        requested_by=RequestedBy.API,
    )
    paused = await wait_status(ref.id, "paused", timeout=60)
    assert paused.pause_reason == "model_unavailable"
    await queue.resume(ref.id)
    job = await wait_status(ref.id, *FINAL, timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert calls == 2
    assert len(hybrid_warnings(job)) == 1


async def test_a_transcription_fallback_drops_the_warning(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a PGS track, OCR enabled after Whisper: select warns, then the transcription server
    fails during the job and the job continues with OCR, so "uses Whisper alone" is dropped and
    only the fallback warning remains."""

    async def installed() -> set[str]:
        return {"eng", "fra"}

    async def read_bitmaps(*args: Any, **kwargs: Any) -> list[SourceCue]:
        lines = ["Le chat dort.", "Il pleut encore.", "On part demain."]
        return [
            SourceCue(index=k, start_ms=k * 3000, end_ms=k * 3000 + 2000, text=lines[k % 3])
            for k in range(30)
        ]

    monkeypatch.setattr(ocr, "tesseract_languages", installed)
    monkeypatch.setattr(acquire, "ocr_track", read_bitmaps)
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 0.0)
    await pipeline.configure(
        sources={"priority": [{"kind": k.value, "enabled": True} for k in SourceKind]}
    )
    pipeline.whisper.fail("POST /v1/audio/transcriptions", status=503, times=None)
    job = await pipeline.generate(pipeline.media("image_only").video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "ocr"
    assert [w["code"] for w in job.warnings] == ["transcription_fallback"]
