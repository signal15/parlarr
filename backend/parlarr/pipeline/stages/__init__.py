"""Stage ids, order, progress weights and the stage protocol (02-contracts.md section 6.1).

The stage implementations live in the modules of this package; ``pipeline.runner.STAGES`` maps
each id to its implementation (PR-18 adds ``fuse``, PR-22 ``transliterate``).
"""

from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

if TYPE_CHECKING:
    from parlarr.pipeline.context import StageContext


class StageId(StrEnum):
    PROBE = "probe"
    SELECT = "select"
    TRANSCRIBE = "transcribe"
    ACQUIRE = "acquire"
    FUSE = "fuse"
    SEGMENT = "segment"
    CLEAN = "clean"
    TRANSLATE = "translate"
    TRANSLITERATE = "transliterate"
    VERIFY = "verify"
    RENDER = "render"
    WRITE = "write"


GENERATE_STAGES: tuple[StageId, ...] = tuple(StageId)
RERENDER_STAGES: tuple[StageId, ...] = (StageId.RENDER, StageId.WRITE)

# Overall progress weights (01-architecture.md section 4.3); skipped stages drop out.
STAGE_WEIGHTS: dict[StageId, int] = {
    StageId.PROBE: 1,
    StageId.SELECT: 1,
    StageId.TRANSCRIBE: 30,
    StageId.ACQUIRE: 3,
    StageId.FUSE: 15,
    StageId.SEGMENT: 1,
    StageId.CLEAN: 1,
    StageId.TRANSLATE: 40,
    StageId.TRANSLITERATE: 2,
    StageId.VERIFY: 2,
    StageId.RENDER: 2,
    StageId.WRITE: 2,
}


class Stage(Protocol):
    id: ClassVar[StageId]
    # Work-dir files that prove completion (validated on resume). A stage whose files depend on
    # the job (render) also lists them under "artefacts" in its summary.
    artefacts: ClassVar[tuple[str, ...]]

    def applies(self, ctx: StageContext) -> bool: ...
    async def run(self, ctx: StageContext) -> dict[str, Any] | None: ...  # -> job_stages.data
