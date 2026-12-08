"""Whisper transcript coverage (issue #38): Whisper can return nothing for a stretch of speech
inside a chunk that kept other text, and a later run misses other stretches. Select keeps a
text track's cue times as the coverage reference, and the transcribe stage warns
(``transcript_gaps``) about long runs of reference cues that got no word."""

from pathlib import Path
from typing import Any

import pytest

from parlarr.core.health import CheckResult
from parlarr.core.models import SourceCue, Transcript, TranscriptSegment, Word
from parlarr.db.models.jobs import JobStage
from parlarr.db.session import session_scope
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages import StageId, transcribe
from parlarr.pipeline.stages.select import SelectStage
from parlarr.pipeline.stages.transcribe import TranscribeStage, gaps_message
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources import probe
from parlarr.transcribe import AudioInput, TranscriptionResult
from tests.pipeline.test_stages import FakeTranscriber, context, plan, snapshot
from tests.plugins.pipeline import Pipeline
from tests.plugins.synth import SynthFactory
from tests.synth.media import write_srt
from tests.synth.timeline import cue_span, script

pytestmark = pytest.mark.anyio

GAPS = "transcript_gaps"
REFERENCE = "coverage_reference.json"
LABEL = "Sidecar · en.srt · SubRip · English"
SPANS = [cue_span(k) for k in range(28)]  # the synthetic timeline: 1.6 s cues, one every 2 s


def english_sidecar(video: Path) -> None:
    """The only text track: English, which a French job cannot use but can check against."""
    lines = [(a, b, line["natural"]) for a, b, line in script("fr")]
    write_srt(video.parent / f"{video.stem}.en.srt", lines)


class Healthy(FakeTranscriber):
    async def check(self) -> CheckResult:
        return CheckResult(ok=True, message="ok")


class Speaks(FakeTranscriber):
    """One word over each of ``spans`` inside the requested audio."""

    def __init__(self, spans: list[tuple[int, int]]) -> None:
        super().__init__(None)
        self.spans = spans

    async def transcribe(self, audio: AudioInput, **kwargs: Any) -> TranscriptionResult:
        self.calls.append((audio.start_ms, audio.end_ms))
        words = [
            Word(start_ms=a, end_ms=b, text=" mot")
            for a, b in self.spans
            if audio.start_ms <= a < audio.end_ms
        ]
        segments = [
            TranscriptSegment(start_ms=w.start_ms, end_ms=w.end_ms, text=w.text, words=[w])
            for w in words
        ]
        transcript = Transcript(language="fr", segments=segments)
        return TranscriptionResult(transcript=transcript, audio_ms=1000, model="whisper-1")


def reference(spans: list[tuple[int, int]]) -> list[PreparedCue]:
    return [
        PreparedCue(index=k, start_ms=a, end_ms=b, text="Line") for k, (a, b) in enumerate(spans)
    ]


# --- select ---


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_select_keeps_a_whisper_plans_coverage_reference(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory("audio_only")
    english_sidecar(media.video)
    snap = snapshot(transcription={"backend": "remote", "remote": {"base_url": "http://w.local"}})
    payload = GeneratePayload(video_path=str(media.video), language="fr")
    ctx, _ = context(tmp_path, snap=snap, payload=payload)
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    ctx._transcriber = Healthy(None)
    data = await SelectStage().run(ctx)
    assert data is not None and data["source"] == SourceKind.WHISPER
    assert data["coverageReference"] == LABEL
    assert ctx.work.valid(REFERENCE)
    cues = ctx.work.read_list(REFERENCE, PreparedCue)
    assert [(c.start_ms, c.end_ms) for c in cues] == SPANS


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_select_writes_no_coverage_reference_for_a_text_plan(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory
) -> None:
    media = synth_media_factory("sidecar_only")
    english_sidecar(media.video)
    payload = GeneratePayload(video_path=str(media.video), language="fr")
    ctx, _ = context(tmp_path, payload=payload)
    ctx.plan = None
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    ctx.work.write_json(REFERENCE, reference(SPANS))  # left by an earlier Whisper plan
    data = await SelectStage().run(ctx)
    assert data is not None and data["source"] == SourceKind.SIDECAR
    assert data["coverageReference"] is None
    assert not ctx.work.exists(REFERENCE)


# --- transcribe ---


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
@pytest.mark.parametrize(
    ("spans", "unheard", "expected"),
    [
        (SPANS, range(5, 11), f"1 stretch where {LABEL} has lines: 00:11 to 00:22"),
        # three cues over exactly 10 s, from the first start to the latest end
        (
            [(1000, 2000), (4000, 5000), (7000, 11_000), (12_000, 13_000)],
            range(3),
            f"1 stretch where {LABEL} has lines: 00:01 to 00:11",
        ),
        # three cues over 1 ms less than 10 s, and two cues over 20 s
        ([(1000, 2000), (4000, 5000), (7000, 10_999), (12_000, 13_000)], range(3), None),
        ([(1000, 2000), (15_000, 21_000), (22_000, 23_000)], range(2), None),
        # two long runs; the single unheard cues between them are not reported
        (
            SPANS,
            [*range(6), 8, 12, *range(20, 28)],
            f"2 stretches where {LABEL} has lines: 00:01 to 00:12, 00:41 to 00:56",
        ),
    ],
    ids=["six-cues", "three-cues-10s", "three-cues-under-10s", "two-cues-20s", "two-runs"],
)
async def test_transcribe_warns_about_long_unheard_stretches(
    job_db: None,
    tmp_path: Path,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
    spans: list[tuple[int, int]],
    unheard: range | list[int],
    expected: str | None,
) -> None:
    monkeypatch.setattr(transcribe, "RETRY_SHARE", 0.0)  # the warning alone, no clip re-sent
    media = synth_media_factory("audio_only")
    ctx, job = context(
        tmp_path,
        payload=GeneratePayload(video_path=str(media.video), language="fr"),
        source_plan=plan(SourceKind.WHISPER),
    )
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    ctx.work.write_json(REFERENCE, reference(spans))
    ctx.results[StageId.SELECT] = {"coverageReference": LABEL}
    heard = [span for k, span in enumerate(spans) if k not in unheard]
    ctx._transcriber = Speaks(heard)
    data = await TranscribeStage().run(ctx)
    assert data == {
        "chunks": 1,
        "segments": len(heard),
        "coverage": round(len(heard) / len(spans), 3),
        "unheardCues": len(spans) - len(heard),
        "retriedGaps": 0,
        "recoveredCues": 0,
    }
    assert data["coverage"] < 1
    gaps = [(GAPS, f"no words transcribed in {expected}")] if expected else []
    assert job.warnings == gaps


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
@pytest.mark.parametrize("case", ["missing", "corrupt", "invalid", "empty", "hybrid", "no label"])
async def test_transcribe_without_a_usable_reference_completes_without_checking(
    job_db: None, tmp_path: Path, synth_media_factory: SynthFactory, case: str
) -> None:
    """No reference, a damaged one, or no cues in it: no check, no warning, no new keys. A
    Hybrid job is not checked here either; its fuse stage compares the words with the cues."""
    media = synth_media_factory("audio_only")
    kind = SourceKind.HYBRID if case == "hybrid" else SourceKind.WHISPER
    ctx, job = context(
        tmp_path,
        payload=GeneratePayload(video_path=str(media.video), language="fr"),
        source_plan=plan(kind),
    )
    ctx.work.write_json("probe.json", await probe.probe(media.video))
    files = {
        "corrupt": b'[{"index": 0, "startMs": 10',
        "invalid": b'[{"index": 0, "text": "Line"}]',
        "empty": b"[]",
    }
    if case in files:
        ctx.work.write_bytes(REFERENCE, files[case])
    elif case in ("hybrid", "no label"):
        ctx.work.write_json(REFERENCE, reference(SPANS))
    ctx._transcriber = Speaks(SPANS[:5])  # nothing heard after 00:10
    data = await TranscribeStage().run(ctx)
    if case == "no label":  # select's summary lost: the warning still names the track kind
        assert data is not None and data["unheardCues"] == 23
        (message,) = [m for c, m in job.warnings if c == GAPS]
        assert message.startswith("no words transcribed in 1 stretch where the subtitle track ")
        return
    assert data == {"chunks": 1, "segments": 5}
    assert job.warnings == []


def test_the_gap_warning_names_at_most_ten_ranges() -> None:
    def run(minute: int) -> list[SourceCue]:
        start = minute * 60_000
        # The latest end closes the range, not the last cue's end.
        return [
            SourceCue(index=0, start_ms=start + 1000, end_ms=start + 30_000, text="Line"),
            SourceCue(index=1, start_ms=start + 2000, end_ms=start + 3000, text="Line"),
        ]

    message = gaps_message([run(m) for m in range(12)], LABEL)
    head = f"no words transcribed in 12 stretches where {LABEL} has lines: 00:01 to 00:30, "
    assert message.startswith(head)
    assert message.endswith(", 09:01 to 09:30, and 2 more")
    assert message.count(" to ") == 10
    ten = gaps_message([run(m) for m in range(10)], LABEL)
    assert ten.endswith(", 09:01 to 09:30") and "more" not in ten
    assert gaps_message([run(65)], LABEL) == (
        f"no words transcribed in 1 stretch where {LABEL} has lines: 65:01 to 65:30"
    )


# --- a whole job ---


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson5_a_whisper_job_warns_about_speech_missing_from_its_transcript(
    pipeline: Pipeline,
) -> None:
    """The reported case: a French job whose only text track is English produces Whisper-only
    output, and Whisper returns nothing for six lines in a row inside an upload that kept the
    rest. The job completes with a warning that names the stretch."""
    media = pipeline.media("audio_only")
    english_sidecar(media.video)
    pipeline.whisper.drop = set(range(5, 11))  # 00:11 to 00:22
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    (warning,) = [w for w in job.warnings if w["code"] == GAPS]
    assert warning["stage"] == "transcribe"
    assert warning["message"] == (
        f"no words transcribed in 1 stretch where {LABEL} has lines: 00:11 to 00:22"
    )
    async with session_scope() as session:
        select = await session.get(JobStage, (job.id, "select"))
        transcribe = await session.get(JobStage, (job.id, "transcribe"))
    assert select is not None and select.data["coverageReference"] == LABEL
    assert transcribe is not None
    assert transcribe.data["coverage"] == round(22 / 28, 3)
    assert transcribe.data["unheardCues"] == 6
