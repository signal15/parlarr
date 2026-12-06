"""Stage 7 ``clean``: drop or flag music, drop credits, junk and empty cues, strip SDH tags
(``pipeline.clean``; indices stay stable)."""

from typing import Any, ClassVar

from parlarr.core.errors import ParlarrError
from parlarr.pipeline.clean import clean_cues
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages import StageId


class CleanStage:
    id: ClassVar[StageId] = StageId.CLEAN
    artefacts: ClassVar[tuple[str, ...]] = ("prepared.json",)

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        processing = ctx.snapshot.processing
        segmented = ctx.work.read_list("segmented.json", PreparedCue)
        prepared = clean_cues(
            segmented, processing.cleaning, processing.hallucination.junk_patterns
        )
        if not prepared:
            raise ParlarrError("no dialogue is left after cleaning", code="validation_failed")
        ctx.work.write_json("prepared.json", prepared)
        return {"cues": len(prepared), "dropped": len(segmented) - len(prepared)}
