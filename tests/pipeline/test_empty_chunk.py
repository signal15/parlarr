"""A chunk with no text after the hallucination filter (issue #15): whisper.cpp can decode one
hallucinated line in every window of an upload, the filter rightly drops it, and the chunk ends
up empty. The transcribe stage records a job warning that names the chunk's time range."""

from pathlib import Path
from typing import Any

import pytest

from parlarr.core.models import Transcript
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline.stages.transcribe import TranscribeStage
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.transcribe import AudioInput, TranscriptionResult
from tests.pipeline.test_stages import FakeTranscriber, context, plan
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio

EMPTY = "transcript_chunk_empty"


class EmptySecondCall(FakeTranscriber):
    """The second request of a run comes back with nothing the filter keeps."""

    async def transcribe(self, audio: AudioInput, **kwargs: Any) -> TranscriptionResult:
        result = await super().transcribe(audio, **kwargs)
        if len(self.calls) == 2:
            return result.model_copy(update={"transcript": Transcript(language="fr")})
        return result


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_an_empty_chunk_warns_with_its_time_range_once(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory("audio_only")  # 60 s: chunks 0-23 s, 18-41 s, 36-60 s
    ctx, job = context(
        tmp_path,
        payload=GeneratePayload(video_path=str(media.video), language="fr"),
        source_plan=plan(SourceKind.WHISPER),
    )
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    transcriber = EmptySecondCall(max_chunk_bytes=34_000 * 25)  # 25 s of FLAC per chunk
    ctx._transcriber = transcriber
    data = await TranscribeStage().run(ctx)
    assert data is not None and data["chunks"] == 3 and data["segments"] == 2
    assert job.warnings == [
        (
            EMPTY,
            "no text kept from 00:18 to 00:41: the transcription of this part was empty or only "
            "text the hallucination filter removed, so it has no subtitles",
        )
    ]
    # A resumed run reuses the empty chunk's file without warning about it a second time.
    transcriber.calls.clear()
    (ctx.work.root / "transcript/chunk_002.json").unlink()
    await TranscribeStage().run(ctx)
    assert len(transcriber.calls) == 1 and len(job.warnings) == 1


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_a_chunk_lost_to_a_repeated_line_completes_the_job_with_a_warning(
    pipeline: Pipeline,
) -> None:
    """The reported case through a whole job: the first upload decodes one subtitle-credit line
    in every window, which the filter removes; the other uploads carry dialogue."""
    whisper = pipeline.whisper

    def respond(call: Any) -> dict[str, Any]:
        data = whisper.verbose_json(whisper.forms[-1]["file"][0]["duration_ms"])
        if len(whisper.forms) == 1:
            for segment in data["segments"]:
                segment.update(text=" Sous-titrage : Équipe Inventée", words=[])
        return data

    whisper.responder = respond
    remote = {"base_url": pipeline.whisper_url, "max_upload_mb": 1}  # three uploads
    await pipeline.configure(transcription={"remote": remote})
    job = await pipeline.generate(pipeline.media("audio_only").video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert len(whisper.forms) == 3
    assert all(form["max_context"] == ["0"] for form in whisper.forms)
    (warning,) = [w for w in job.warnings if w["code"] == EMPTY]
    assert warning["stage"] == "transcribe"
    assert warning["message"].startswith("no text kept from 00:00 to 00:23: ")
