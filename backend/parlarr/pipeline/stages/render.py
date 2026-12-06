"""Stage 11 ``render``: inline and/or column ``.ass`` and the optional SRT fallback, written to
``render/<target name>`` in the work dir. The column renderer is imported lazily, so a build
without it fails the job with ``layout_unavailable`` instead of failing to start."""

import asyncio
import importlib
from collections.abc import Sequence
from typing import Any, ClassVar

from parlarr.core.config import load_bootstrap
from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language
from parlarr.core.models import Cue
from parlarr.db.session import session_scope
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.cuestore import load_cues
from parlarr.pipeline.select import job_targets
from parlarr.pipeline.stages import StageId
from parlarr.renderer.fonts import FontResolver, font_dirs
from parlarr.renderer.inline import render_inline
from parlarr.renderer.srt import render_srt
from parlarr.settings.sections.output_style import OutputStyleSettings


def render_column(
    cues: Sequence[Cue], style: OutputStyleSettings, language: Language, title: str
) -> str:
    try:
        column = importlib.import_module("parlarr.renderer.column")
        fonts = importlib.import_module("parlarr.renderer.fonts")
    except ImportError as exc:
        raise ParlarrError(
            "the column layout is not available in this version", code="layout_unavailable"
        ) from exc
    resolver = fonts.FontResolver(fonts.font_dirs(load_bootstrap().config_dir), style.fonts)
    try:
        text: str = column.render_column(
            cues, style, language=language, fonts=resolver, title=title
        )
    except LookupError as exc:
        raise ParlarrError(
            f"no font is installed for the column layout: {exc}", code="layout_unavailable"
        ) from exc
    return text


class RenderStage:
    id: ClassVar[StageId] = StageId.RENDER
    artefacts: ClassVar[tuple[str, ...]] = ()  # listed per job in the stage summary

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        language = ctx.need_language()
        async with session_scope() as session:
            if ctx.payload.from_cue_set_id is not None:
                cues = await load_cues(ctx.payload.from_cue_set_id, session)
            else:
                cues = ctx.work.read_list("verified.json", Cue)
            layout, targets = await job_targets(
                ctx.payload, ctx.video, language, ctx.snapshot, session
            )
        style = ctx.snapshot.output_style
        title = ctx.video.stem
        files: dict[str, dict[str, str]] = {}
        for key, target in targets.items():
            await ctx.checkpoint()
            if key == "inline":
                resolver = FontResolver(font_dirs(load_bootstrap().config_dir), style.fonts)
                text = await asyncio.to_thread(
                    render_inline, cues, style, language=language, fonts=resolver, title=title
                )
            elif key == "column":
                text = await asyncio.to_thread(render_column, cues, style, language, title)
            else:
                text = render_srt(cues)
            name = f"render/{target.name}"
            # ASS as UTF-8 with BOM (as the prototype), SRT as plain UTF-8.
            ctx.work.write_bytes(name, text.encode("utf-8" if key == "srt" else "utf-8-sig"))
            files[key] = {"name": name, "target": str(target)}
        return {
            "layout": layout,
            "files": files,
            "artefacts": [f["name"] for f in files.values()],
        }
