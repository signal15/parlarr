"""Poster and fanart proxy (02-contracts.md section 13.1, owner PR-12; SEC-27, SEC-47).

Images come from the title's Sonarr/Radarr through ``core.http`` (image types only, at most
5 MB) and are cached in ``/config/cache/mediacover/<connection id>/<kind>-<title id>-<type>``,
next to a JSON file holding the source URL: a changed URL (the apps add ``?lastWrite=``) fetches
the image again. Remote file names are never used.
"""

import asyncio
import builtins
import json
import os
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.config import BootstrapConfig
from parlarr.core.errors import NotFound
from parlarr.db.models.library import Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.arr import ArrConfig, RadarrClient, SonarrClient
from parlarr.integrations.connections import store
from parlarr.jobs.context import write_json_atomic

router = APIRouter(prefix="/mediacover", tags=["library"], responses=ERROR_RESPONSES)

CACHE_CONTROL = "private, max-age=86400"


def _read(data: Path, meta: Path, url: str) -> tuple[bytes, str] | None:
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
        if info.get("url") != url:
            return None
        return data.read_bytes(), str(info["contentType"])
    except OSError, ValueError, KeyError:
        return None


def _write(data: Path, meta: Path, url: str, body: bytes, content_type: str) -> None:
    data.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data.parent, prefix=f".{data.name}.", suffix=".parlarr-tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
        os.replace(tmp, data)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    write_json_atomic(meta, {"url": url, "contentType": content_type})


@router.get(
    "/{kind}/{id:int}/{type}",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}, "description": "The image"}},
)
async def get_media_cover(
    kind: Literal["movie", "series"], id: int, type: Literal["poster", "fanart"], request: Request
) -> Response:
    """A title's poster or fanart (``?apikey=`` works, for ``<img>``)."""
    model: builtins.type[Movie] | builtins.type[Series] = Movie if kind == "movie" else Series
    async with session_scope() as session:
        row: Movie | Series | None = await session.get(model, id)
    url = (row.poster_url if type == "poster" else row.fanart_url) if row else None
    if row is None or not url:
        raise NotFound(f"{kind} {id} has no {type}")
    config: BootstrapConfig = request.app.state.config
    folder = config.cache_dir / "mediacover" / str(row.connection_id)
    data, meta = folder / f"{kind}-{id}-{type}", folder / f"{kind}-{id}-{type}.json"
    cached = await asyncio.to_thread(_read, data, meta, url)
    if cached is None:
        connection = await store.get(row.connection_id)
        settings = connection.config
        # A disabled connection is never contacted (01-architecture.md section 6.3): only
        # cached images are served for its titles.
        if not connection.enabled or not isinstance(settings, ArrConfig):
            raise NotFound(f"{kind} {id} has no {type}")
        client = SonarrClient(settings) if kind == "series" else RadarrClient(settings)
        try:
            cached = await client.media_cover(url)
        finally:
            await client.aclose()
        await asyncio.to_thread(_write, data, meta, url, *cached)
    body, content_type = cached
    return Response(body, media_type=content_type, headers={"Cache-Control": CACHE_CONTROL})
