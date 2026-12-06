"""Stage 1 ``probe``: ffprobe and sidecar discovery, stored in ``probe_results``."""

from typing import Any, ClassVar

from parlarr.jobs.payloads import Resource
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.select import probe_video
from parlarr.pipeline.stages import StageId


class ProbeStage:
    id: ClassVar[StageId] = StageId.PROBE
    artefacts: ClassVar[tuple[str, ...]] = ("probe.json",)

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        ctx.progress(0.0, "probing the file")
        async with ctx.resource(Resource.FFMPEG):
            result = await probe_video(ctx.video)
        ctx.work.write_json("probe.json", result)
        return {
            "tracks": len(result.tracks),
            "sidecars": len(result.sidecars),
            "durationMs": result.duration_ms,
        }
