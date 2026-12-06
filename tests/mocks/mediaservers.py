"""Jellyfin, Emby and Plex mocks (docs/design/04-testing.md section 8.8).

``create_app(flavor, token=..., sections=None)``. Jellyfin wants
``Authorization: MediaBrowser Token="<token>"``, Emby ``X-Emby-Token``, Plex ``X-Plex-Token``
(header or query); 401 otherwise. ``refreshed`` lists the server paths that were refreshed.
"""

from __future__ import annotations

from typing import Any, Literal

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from tests.mocks.base import MockServer

DEFAULT_TOKEN = "mediaserver-test-token"
SECTIONS: list[dict[str, Any]] = [
    {
        "key": "1",
        "type": "movie",
        "title": "Movies",
        "Location": [{"id": 1, "path": "/data/movies"}],
    },
    {"key": "2", "type": "show", "title": "TV", "Location": [{"id": 2, "path": "/data/tv"}]},
]

type Flavor = Literal["jellyfin", "emby", "plex"]


def error_body(status: int, message: str) -> dict[str, Any]:
    return {"error": message}


class MediaServerMock(MockServer):
    def __init__(self, flavor: Flavor, token: str, sections: list[dict[str, Any]]) -> None:
        self.flavor, self.token, self.sections = flavor, token, sections
        if flavor == "plex":
            routes = [
                Route("/identity", self.identity),
                Route("/library/sections", self.list_sections),
                Route("/library/sections/{key}/refresh", self.refresh_section),
            ]
        else:
            routes = [
                Route("/System/Info", self.info),
                Route("/Library/Media/Updated", self.media_updated, methods=["POST"]),
            ]
        super().__init__(Starlette(routes=routes), error_body=error_body)

    @property
    def refreshed(self) -> list[str]:
        if self.flavor == "plex":
            calls = self.calls_to("GET", "/library/sections/*/refresh")
            return [c.query["path"][0] for c in calls]
        calls = self.calls_to("POST", "/Library/Media/Updated")
        return [u["Path"] for c in calls for u in c.json()["Updates"]]

    def _authorised(self, request: Request) -> bool:
        headers = request.headers
        if self.flavor == "jellyfin":
            return headers.get("authorization") == f'MediaBrowser Token="{self.token}"'
        if self.flavor == "emby":
            return headers.get("x-emby-token") == self.token
        given = headers.get("x-plex-token") or request.query_params.get("X-Plex-Token")
        return given == self.token

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (
            scope["type"] == "http"
            and not scope["path"].startswith("/__mock/")
            and not self._authorised(Request(scope))
        ):
            await JSONResponse(error_body(401, "Unauthorized"), 401)(scope, receive, send)
            return
        await super().__call__(scope, receive, send)

    async def info(self, request: Request) -> JSONResponse:
        name = "Mock Jellyfin" if self.flavor == "jellyfin" else "Mock Emby"
        return JSONResponse({"ServerName": name, "Version": "10.10.0", "Id": "mock"})

    async def media_updated(self, request: Request) -> Response:
        body = await request.json()
        if not isinstance(body.get("Updates"), list):
            return JSONResponse(error_body(400, "Updates required"), 400)
        return Response(status_code=204)

    async def identity(self, request: Request) -> JSONResponse:
        return JSONResponse({"MediaContainer": {"machineIdentifier": "mock", "version": "1.41.0"}})

    async def list_sections(self, request: Request) -> JSONResponse:
        return JSONResponse({"MediaContainer": {"Directory": self.sections}})

    async def refresh_section(self, request: Request) -> Response:
        if request.path_params["key"] not in {s["key"] for s in self.sections}:
            return JSONResponse(error_body(404, "Not found"), 404)
        return Response(status_code=200)


def create_app(
    flavor: Flavor, *, token: str = DEFAULT_TOKEN, sections: list[dict[str, Any]] | None = None
) -> MediaServerMock:
    return MediaServerMock(flavor, token, SECTIONS if sections is None else sections)
