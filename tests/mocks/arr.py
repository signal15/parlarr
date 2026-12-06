"""Sonarr v3 and Radarr v3 API mocks (docs/design/04-testing.md section 8.6).

Endpoints and field names follow the official Sonarr and Radarr v3 OpenAPI documents, limited to
the fields of 02-contracts.md section 11.2. Every route needs the API key (``X-Api-Key`` header or
``apikey`` query) and answers 401 otherwise. ``POST /api/v3/command`` is recorded for rescan
assertions (``ArrMock.commands``).
"""

from __future__ import annotations

import itertools
import struct
import zlib
from typing import Any, Literal

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from tests.mocks.arr_library import ArrLibrary
from tests.mocks.base import MockServer

DEFAULT_KEY = "0123456789abcdef0123456789abcdef"


def error_body(status: int, message: str) -> dict[str, Any]:
    return {"message": message, "description": f"HTTP {status}"}


def cover_png(seed: int, width: int = 20, height: int = 30) -> bytes:
    """A generated solid-colour PNG (never a real poster)."""
    colour = bytes(((seed * 67) % 256, (seed * 131) % 256, (seed * 199) % 256))
    raw = b"".join(b"\x00" + colour * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class ArrMock(MockServer):
    def __init__(
        self, kind: Literal["sonarr", "radarr"], library: ArrLibrary, api_key: str, name: str
    ) -> None:
        self.kind = kind
        self.library = library
        self.api_key = api_key
        self.instance_name = name
        self._ids = itertools.count(1)
        routes = [
            Route("/api/v3/system/status", self.status),
            Route("/api/v3/rootfolder", self.root_folders),
            Route("/api/v3/tag", self.tags),
            Route("/api/v3/qualityprofile", self.profiles),
            Route("/api/v3/command", self.command, methods=["POST"]),
            Route("/MediaCover/{id:int}/{cover}", self.cover),
        ]
        if kind == "sonarr":
            routes += [
                Route("/api/v3/series", self.series_list),
                Route("/api/v3/series/{id:int}", self.series_one),
                Route("/api/v3/episode", self.episodes),
                Route("/api/v3/episodefile", self.episode_files),
            ]
        else:
            routes += [
                Route("/api/v3/movie", self.movie_list),
                Route("/api/v3/movie/{id:int}", self.movie_one),
            ]
        super().__init__(Starlette(routes=routes), error_body=error_body)

    @property
    def commands(self) -> list[dict[str, Any]]:
        return [call.json() for call in self.calls_to("POST", "/api/v3/command")]

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and not scope["path"].startswith("/__mock/"):
            request = Request(scope)
            key = request.headers.get("x-api-key") or request.query_params.get("apikey")
            if key != self.api_key:
                await JSONResponse(error_body(401, "Unauthorized"), 401)(scope, receive, send)
                return
        await super().__call__(scope, receive, send)

    # --- shared ---

    async def status(self, request: Request) -> JSONResponse:
        app = "Sonarr" if self.kind == "sonarr" else "Radarr"
        version = "4.0.0.0" if self.kind == "sonarr" else "5.0.0.0"
        return JSONResponse(
            {
                "appName": app,
                "instanceName": self.instance_name,
                "version": version,
                "isDocker": True,
            }
        )

    async def root_folders(self, request: Request) -> JSONResponse:
        return JSONResponse(self.library.root_folders())

    async def tags(self, request: Request) -> JSONResponse:
        return JSONResponse([{"id": k, "label": v} for k, v in self.library.tags.items()])

    async def profiles(self, request: Request) -> JSONResponse:
        return JSONResponse(
            [{"id": k, "name": v, "upgradeAllowed": True} for k, v in self.library.profiles.items()]
        )

    async def command(self, request: Request) -> JSONResponse:
        body = await request.json()
        return JSONResponse(
            {"id": next(self._ids), "name": body.get("name"), "status": "queued"}, 201
        )

    async def cover(self, request: Request) -> Response:
        title_id = int(request.path_params["id"])
        if request.path_params["cover"] not in ("poster.jpg", "fanart.jpg"):
            return JSONResponse(error_body(404, "Not found"), 404)
        return Response(cover_png(title_id), media_type="image/png")

    # --- Sonarr ---

    async def series_list(self, request: Request) -> JSONResponse:
        with self.library.lock:
            return JSONResponse([self.library.series_resource(s) for s in self.library.series])

    async def series_one(self, request: Request) -> JSONResponse:
        with self.library.lock:
            series = self.library.series_by_id(int(request.path_params["id"]))
            if series is None:
                return JSONResponse(error_body(404, "Series not found"), 404)
            return JSONResponse(self.library.series_resource(series))

    async def episodes(self, request: Request) -> JSONResponse:
        with self.library.lock:
            series = self.library.series_by_id(int(request.query_params.get("seriesId", 0)))
            return JSONResponse(self.library.episode_resources(series) if series else [])

    async def episode_files(self, request: Request) -> JSONResponse:
        with self.library.lock:
            series = self.library.series_by_id(int(request.query_params.get("seriesId", 0)))
            return JSONResponse(self.library.episode_file_resources(series) if series else [])

    # --- Radarr ---

    async def movie_list(self, request: Request) -> JSONResponse:
        with self.library.lock:
            return JSONResponse([self.library.movie_resource(m) for m in self.library.movies])

    async def movie_one(self, request: Request) -> JSONResponse:
        with self.library.lock:
            movie = self.library.movie_by_id(int(request.path_params["id"]))
            if movie is None:
                return JSONResponse(error_body(404, "Movie not found"), 404)
            return JSONResponse(self.library.movie_resource(movie))


def create_app(
    kind: Literal["sonarr", "radarr"],
    library: ArrLibrary,
    *,
    api_key: str = DEFAULT_KEY,
    name: str | None = None,
) -> ArrMock:
    return ArrMock(kind, library, api_key, name or kind.title())
