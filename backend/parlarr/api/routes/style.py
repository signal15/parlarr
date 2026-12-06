"""Style presets, installed fonts and the live preview of Settings → Output & Style
(02-contracts.md section 13.1, owner PR-21; spec section 6, lesson 8)."""

import asyncio
import logging
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Request, Response
from pydantic import Field, NonNegativeInt, field_validator

from parlarr.api.models import ERROR_RESPONSES, ErrorResponse
from parlarr.api.routes.generate import PathStr, confine
from parlarr.core import ffmpeg
from parlarr.core.errors import NotFound, ParlarrError, Unavailable
from parlarr.core.languages import Language, get_language
from parlarr.core.models import CamelModel, Cue
from parlarr.renderer.column import render_column
from parlarr.renderer.fonts import FontInfo, FontResolver, font_dirs
from parlarr.renderer.inline import render_inline
from parlarr.renderer.preview import SAMPLE_CUES, cached_preview
from parlarr.renderer.style import PRESETS
from parlarr.settings.sections.output_style import OutputStyleSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/style", tags=["style"], responses=ERROR_RESPONSES)

DURATION_HEADER = "X-Video-Duration-Ms"
# Rapid edits each start an ffmpeg run even when the browser has moved on; two at a time is
# plenty for one settings page and keeps a burst from starving the job worker's ffmpeg runs.
_PREVIEW_SLOTS = asyncio.Semaphore(2)
_durations: dict[tuple[str, int], int | None] = {}
# Bounds of a caller-supplied preview cue: the column layout is roughly quadratic in the token
# count, so an unbounded cue could keep a worker thread busy for minutes.
MAX_PREVIEW_TOKENS = 64
MAX_PREVIEW_WORD = 200
MAX_PREVIEW_TEXT = 1_000


class PalettePresetResource(CamelModel):
    id: str
    name: str
    colors: list[str]
    colorblind_safe: bool


class PreviewRequest(CamelModel):
    style: OutputStyleSettings
    layout: Literal["inline", "column"]
    language: str
    video_path: PathStr | None = None
    position_ms: Annotated[NonNegativeInt, Field(le=86_400_000)] = 0
    cues: list[Cue] | None = Field(None, min_length=1, max_length=3)  # None = SAMPLE_CUES

    @field_validator("language")
    @classmethod
    def _language(cls, value: str) -> str:
        language = get_language(value)
        if language is None:
            raise ValueError(f"unknown language {value!r}")
        return language.code

    @field_validator("cues")
    @classmethod
    def _small_cues(cls, cues: list[Cue] | None) -> list[Cue] | None:
        for cue in cues or []:
            words = [*cue.tokens, *(cue.translit or []), *(pair.gloss for pair in cue.lit)]
            if len(cue.tokens) > MAX_PREVIEW_TOKENS or len(cue.lit) > MAX_PREVIEW_TOKENS:
                raise ValueError(f"a preview cue holds at most {MAX_PREVIEW_TOKENS} tokens")
            if any(len(word) > MAX_PREVIEW_WORD for word in words):
                raise ValueError(f"a preview word is at most {MAX_PREVIEW_WORD} characters")
            if max(len(cue.source), len(cue.natural)) > MAX_PREVIEW_TEXT:
                raise ValueError(f"a preview line is at most {MAX_PREVIEW_TEXT} characters")
        return cues


@lru_cache(maxsize=8)
def _resolver(
    dirs: tuple[Path, ...], overrides: tuple[tuple[str, str], ...], stamp: tuple[int, ...]
) -> FontResolver:
    return FontResolver(dirs, dict(overrides))


def font_resolver(config_dir: Path, overrides: dict[str, str]) -> FontResolver:
    """One resolver per font configuration, so the font folders are scanned once. A font copied
    into ``<config>/fonts`` changes that folder's mtime and so starts a fresh scan."""
    dirs = tuple(font_dirs(config_dir))
    stamp = tuple(d.stat().st_mtime_ns if d.is_dir() else 0 for d in dirs)
    return _resolver(dirs, tuple(sorted(overrides.items())), stamp)


def _mtime_ns(path: Path) -> int:
    return path.stat().st_mtime_ns


async def _duration_ms(video: Path) -> int | None:
    key = (str(video), _mtime_ns(video))
    if key not in _durations:
        if len(_durations) >= 256:  # one entry per previewed file: forget them now and then
            _durations.clear()
        try:
            info = await ffmpeg.probe(video, timeout=30)
            _durations[key] = int(float(info["format"]["duration"]) * 1000)
        except ffmpeg.FfmpegError, KeyError, ValueError, TypeError:
            _durations[key] = None
    return _durations[key]


@router.get("/palettes", response_model=list[PalettePresetResource])
async def list_palettes() -> list[PalettePresetResource]:
    """Built-in palettes: the colour-blind-safe default (the palette editor's Presets menu)."""
    return [
        PalettePresetResource(
            id=p.id, name=p.name, colors=list(p.colors), colorblind_safe=p.colorblind_safe
        )
        for p in PRESETS
    ]


@router.get("/fonts", response_model=list[FontInfo])
async def list_fonts(request: Request) -> list[FontInfo]:
    """Installed font families plus the configured and default ones (``available`` false when
    missing)."""
    style = get_service().get_cached(OutputStyleSettings)
    resolver = font_resolver(request.app.state.config.config_dir, style.fonts)
    return await asyncio.to_thread(resolver.available)


@router.post(
    "/preview",
    response_class=Response,
    responses={
        200: {
            "content": {"image/png": {}},
            "description": "The preview frame. With a video, the "
            f"`{DURATION_HEADER}` header gives its duration.",
        },
        404: {"model": ErrorResponse},
        503: {"model": ErrorResponse, "description": "ffmpeg or libass is missing"},
    },
)
async def preview(body: PreviewRequest, request: Request) -> Response:
    """Render the first cue (``cues`` or the invented sample for the language's script) with
    the unsaved ``style`` onto a frame of ``videoPath`` or a neutral background."""
    language = cast(Language, get_language(body.language))  # checked by the model
    video = confine(body.video_path) if body.video_path else None
    if video is not None and not video.is_file():
        raise NotFound("the video file does not exist")
    caps: ffmpeg.FfmpegCapabilities | None = request.app.state.ffmpeg
    if caps is None or not caps.has_libass:
        # Spec lesson 8: Homebrew's ffmpeg lacks libass; the Docker image's has it.
        raise Unavailable(
            "The preview needs ffmpeg built with libass; see System → Status",
            code="libass_unavailable",
        )
    sample = body.cues or SAMPLE_CUES.get(language.script.value, SAMPLE_CUES["Latin"])
    cue = sample[0].model_copy(update={"index": 0, "start_ms": 0, "end_ms": 3_600_000})
    config_dir: Path = request.app.state.config.config_dir
    style = body.style
    headers: dict[str, str] = {}
    position = body.position_ms
    if video is not None:
        duration = await _duration_ms(video)
        if duration is not None:
            headers[DURATION_HEADER] = str(duration)
            position = min(position, max(duration - 500, 0))
    try:
        async with _PREVIEW_SLOTS:  # bounds the column render's worker threads too
            render = render_column if body.layout == "column" else render_inline
            resolver = font_resolver(config_dir, style.fonts)
            ass = await asyncio.to_thread(render, [cue], style, language=language, fonts=resolver)
            png = await cached_preview(
                ass,
                cache_dir=request.app.state.config.cache_dir / "preview",
                video_path=video,
                position_ms=position,
                fonts_dir=config_dir / "fonts",
            )
    except LookupError as exc:  # not even the default font is installed (column layout)
        raise Unavailable(
            "No font is installed for the column layout", code="fonts_unavailable"
        ) from exc
    except ffmpeg.FfmpegError as exc:
        log.warning("preview frame failed: %s", exc)
        raise ParlarrError("Could not render the preview frame", code="preview_failed") from exc
    return Response(png, media_type="image/png", headers=headers)
