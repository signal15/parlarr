"""Stage 6 ``segment``: Whisper transcripts become subtitle-sized cues (``pipeline.segment``);
text sources keep their cues (line breaks are already normalised by ``SourceCue``)."""

from typing import Any, ClassVar

from parlarr.core.models import SourceCue, Transcript
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.segment import segment_transcript
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind


class SegmentStage:
    id: ClassVar[StageId] = StageId.SEGMENT
    artefacts: ClassVar[tuple[str, ...]] = ("segmented.json",)

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        plan = ctx.need_plan()
        processing = ctx.snapshot.processing
        if ctx.work.exists("fused.json"):  # hybrid (PR-18)
            cues = ctx.work.read_list("fused.json", PreparedCue)
        elif plan.primary.kind is SourceKind.WHISPER:
            transcript = ctx.work.read_model("transcript.json", Transcript)
            segmented = segment_transcript(
                transcript,
                processing.segmentation,
                processing.hallucination,
                keep_music=processing.cleaning.keep_music,
            )
            cues = [PreparedCue.model_validate(cue.model_dump()) for cue in segmented]
        else:
            source = ctx.work.read_list("source_cues.json", SourceCue)
            cues = [PreparedCue.model_validate(cue.model_dump()) for cue in source]
        ctx.work.write_json("segmented.json", cues)
        return {"cues": len(cues)}
