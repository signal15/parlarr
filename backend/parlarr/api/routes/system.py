"""System status: versions, database, ffmpeg (incl. libass), tesseract (System → Status)."""

import asyncio
import importlib.util
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Request

from parlarr import APP_NAME, __version__
from parlarr.api.deps import auth_state
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core import ffmpeg
from parlarr.core.models import CamelModel
from parlarr.db import migrate
from parlarr.db.session import get_engine
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.service import get_service
from parlarr.transcribe import leaves_local_network
from parlarr.translate.cost import is_local_server

IS_DOCKER = Path("/.dockerenv").exists()
router = APIRouter(prefix="/system", tags=["system"], responses=ERROR_RESPONSES)


class SystemStatus(CamelModel):
    app_name: str
    version: str
    python_version: str
    platform: str
    is_docker: bool
    start_time: datetime
    uptime_seconds: int
    url_base: str
    port: int
    config_dir: str
    database_type: Literal["sqlite", "postgresql"]
    database_version: str
    migration_revision: str
    ffmpeg: dict[str, Any]  # FfmpegCapabilities as JSON
    tesseract: dict[str, Any]  # {"available", "version", "languages"}
    local_whisper_available: bool
    transcription_leaves_local_network: bool | None  # None when transcription is off
    # The saved OpenAI-compatible server is on the local network: its models cost nothing
    # without a price row (translate.cost.find_price).
    translation_server_local: bool
    setup_wizard_completed: bool


def ffmpeg_info(caps: ffmpeg.FfmpegCapabilities | None) -> dict[str, Any]:
    if caps is None:
        return {
            "available": False,
            "version": None,
            "hasLibass": False,
            "encoders": [],
            "decoders": [],
            "filters": [],
        }
    return {
        "available": True,
        "version": caps.version,
        "hasLibass": caps.has_libass,
        "encoders": sorted(caps.subtitle_encoders),
        "decoders": sorted(caps.subtitle_decoders),
        "filters": sorted(caps.filters),
    }


async def tesseract_info() -> dict[str, Any]:
    try:
        version = await ffmpeg.run(["tesseract", "--version"], timeout=10)
        langs = await ffmpeg.run(["tesseract", "--list-langs"], timeout=10)
    except ffmpeg.FfmpegError:
        return {"available": False, "version": None, "languages": []}
    first = (version.stdout or version.stderr).decode(errors="replace").split()
    lines = langs.stdout.decode(errors="replace").splitlines()
    return {
        "available": True,
        "version": first[1] if len(first) > 1 else None,
        "languages": sorted(line.strip() for line in lines[1:] if line.strip()),
    }


async def transcription_leaves_local_network() -> bool | None:
    """Whether audio goes to a public address (privacy notice, D14); None without
    transcription."""
    settings = get_service().get_cached(TranscriptionSettings)
    if settings.backend == "local":
        return False
    if settings.backend == "remote" and settings.remote.base_url.strip():
        return await leaves_local_network(settings.remote.base_url)
    return None


@router.get("/status", response_model=SystemStatus)
async def get_system_status(request: Request) -> SystemStatus:
    app_state = request.app.state
    if getattr(app_state, "tesseract", None) is None:
        app_state.tesseract = await tesseract_info()  # probed once, on first use
    engine = get_engine()
    async with engine.connect():  # the first connection fills in server_version_info
        pass
    db_version = ".".join(str(part) for part in engine.dialect.server_version_info or ())
    started: datetime = app_state.start_time
    return SystemStatus(
        app_name=APP_NAME,
        version=__version__,
        python_version=platform.python_version(),
        platform=platform.platform(),
        is_docker=IS_DOCKER,
        start_time=started,
        uptime_seconds=int((datetime.now(UTC) - started).total_seconds()),
        url_base=app_state.config.url_base,
        port=app_state.config.port,
        config_dir=str(app_state.config.config_dir),
        database_type="sqlite" if engine.dialect.name == "sqlite" else "postgresql",
        database_version=db_version,
        migration_revision=await migrate.current(engine) or "",
        ffmpeg=ffmpeg_info(app_state.ffmpeg),
        tesseract=app_state.tesseract,
        local_whisper_available=importlib.util.find_spec("faster_whisper") is not None,
        transcription_leaves_local_network=await transcription_leaves_local_network(),
        translation_server_local=await asyncio.to_thread(
            is_local_server,
            get_service().get_cached(TranslationSettings).openai_compatible.base_url,
        ),
        setup_wizard_completed=auth_state(request).wizard_completed,
    )
