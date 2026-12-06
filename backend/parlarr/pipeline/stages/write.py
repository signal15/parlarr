"""Stage 12 ``write``: put the rendered files next to the video under the overwrite rules,
record them in the registry and publish ``output.written`` (01-architecture.md section 5)."""

import asyncio
import json
from pathlib import Path
from typing import Any, ClassVar

from parlarr.core import events
from parlarr.core.errors import ParlarrError
from parlarr.core.paths import PathNotAllowedError, resolve_within
from parlarr.db.session import session_scope
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.outputs import style_fingerprints, write_outputs
from parlarr.pipeline.stages import StageId


class WriteStage:
    id: ClassVar[StageId] = StageId.WRITE
    artefacts: ClassVar[tuple[str, ...]] = ()

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        language = ctx.language
        rendered: dict[str, dict[str, str]] = ctx.results[StageId.RENDER]["files"]
        if language is None or ctx.cue_set_id is None:
            raise ParlarrError("nothing to write: the cues were not stored", code="internal_error")
        mm = ctx.snapshot.media_management
        files: dict[Path, bytes] = {}
        layouts: dict[Path, str | None] = {}
        for key, item in rendered.items():
            target = Path(item["target"])
            if not ctx.trusted:  # API-triggered jobs: targets must stay inside a library root
                try:
                    resolve_within(target.parent, mm.library_roots)
                except PathNotAllowedError as exc:
                    raise ParlarrError(str(exc), code="path_not_allowed") from None
            files[target] = ctx.work.path(item["name"]).read_bytes()
            layouts[target] = None if key == "srt" else key
        # write_outputs records the intent once every target passed the checks, before any file
        # is replaced: a resumed attempt adopts the files this job already wrote (crash before
        # the commit) but never a stranger's file.
        intent = ctx.work.path("write_intent.json")
        resumed = json.loads(intent.read_bytes()) if intent.is_file() else {}
        # The style the render stage used (the job snapshot), not the current settings.
        style_hashes = await asyncio.to_thread(style_fingerprints, ctx.snapshot.output_style)
        async with session_scope() as session:
            infos = await write_outputs(
                files,
                video_path=ctx.video,
                language=language.code,
                job_id=ctx.job.job_id,
                cue_set_id=ctx.cue_set_id,
                explicit=ctx.payload.regenerate or ctx.payload.from_cue_set_id is not None,
                mm=mm,
                session=session,
                layouts=layouts,
                resumed=resumed,
                intent=intent,
                style_hashes=style_hashes,
            )
        events.bus.publish(  # after the commit: subscribers (rescans) see the new files
            events.EventType.OUTPUT_WRITTEN,
            events.OutputWritten(
                job_id=ctx.job.job_id,
                video_path=str(ctx.video),
                language=language.code,
                files=infos,
                title_kind=ctx.payload.title_kind,
                title_id=ctx.payload.title_id,
            ),
        )
        return {"outputs": [info.path for info in infos]}
