"""Bazarr API mock (docs/design/04-testing.md section 8.7).

``create_app(api_key=..., library=ArrLibrary)``; header ``X-API-KEY``, 401 otherwise. Shapes follow
Bazarr's API: ``GET /api/system/status``, ``GET /api/episodes?episodeid[]=N``,
``GET /api/movies?radarrid[]=N`` (``{"data": [...]}``; an unknown id gives an empty list) and the
``PATCH /api/{episodes,movies}/subtitles`` search actions, which take their arguments as request
values. ``subtitles[(kind, id)]`` lists what Bazarr already has. Like Bazarr (v1.6), a search
only queues a background job and answers 204 at once: when ``search_results`` holds
``(kind, id, language)``, the job writes ``<base>.<lang>.srt`` (from ``timeline.script``) next to
the video once the item has been listed ``search_lists`` more times, and lists it from then on.
``POST /__mock/reset`` also forgets ``subtitles`` and the queued searches (the files that searches
wrote stay on disk), so a repeated e2e flow meets a Bazarr without subtitles again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from tests.mocks.arr_library import LANGUAGES, ArrLibrary, FileItem
from tests.mocks.base import MockServer
from tests.synth.media import write_srt
from tests.synth.timeline import script

DEFAULT_KEY = "bazarr-test-key"


def error_body(status: int, message: str) -> dict[str, Any]:
    return {"message": message}


class BazarrMock(MockServer):
    def __init__(self, library: ArrLibrary, api_key: str) -> None:
        self.library = library
        self.api_key = api_key
        self.subtitles: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.search_results: set[tuple[str, int, str]] = set()
        self.search_lists = 2
        # (kind, id) → [(file, language, lists left before the queued search finishes)]
        self.queued: dict[tuple[str, int], list[tuple[FileItem, str, int]]] = {}
        routes = [
            Route("/api/system/status", self.status),
            Route("/api/episodes", self.episodes),
            Route("/api/movies", self.movies),
            Route("/api/episodes/subtitles", self.search_episode, methods=["PATCH"]),
            Route("/api/movies/subtitles", self.search_movie, methods=["PATCH"]),
        ]
        super().__init__(Starlette(routes=routes), error_body=error_body)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (
            scope["type"] == "http"
            and not scope["path"].startswith("/__mock/")
            and Request(scope).headers.get("x-api-key") != self.api_key
        ):
            await JSONResponse(error_body(401, "Unauthorized"), 401)(scope, receive, send)
            return
        await super().__call__(scope, receive, send)

    def reset(self) -> None:
        super().reset()
        with self.library.lock:
            self.subtitles.clear()
            self.queued.clear()

    def subtitle(self, path: Path, language: str, *, forced: bool = False) -> dict[str, Any]:
        code3, name = LANGUAGES[language]
        return {
            "name": name,
            "code2": language,
            "code3": code3,
            "path": self.library.remote(path),
            "forced": forced,
            "hi": False,
            "file_size": 100,
        }

    def _episode(self, episode_id: int) -> tuple[int, FileItem] | None:
        for series in self.library.series:
            for episode in series.episodes:
                if episode.id == episode_id and episode.file is not None:
                    return series.id, episode.file
        return None

    def _movie(self, movie_id: int) -> FileItem | None:
        movie = self.library.movie_by_id(movie_id)
        return movie.file if movie else None

    def _listed(self, kind: str, item_id: int) -> list[dict[str, Any]]:
        """The item's subtitles, after advancing its queued searches by one list call."""
        waiting = []
        for file, language, left in self.queued.pop((kind, item_id), []):
            if left > 1:
                waiting.append((file, language, left - 1))
                continue
            target = file.path.with_name(f"{file.path.stem}.{language}.srt")
            write_srt(target, [(a, b, line["text"]) for a, b, line in script(language)])
            self.subtitles.setdefault((kind, item_id), []).append(self.subtitle(target, language))
        if waiting:
            self.queued[(kind, item_id)] = waiting
        return self.subtitles.get((kind, item_id), [])

    async def status(self, request: Request) -> JSONResponse:
        return JSONResponse({"data": {"bazarr_version": "1.5.0", "python_version": "3.12"}})

    async def episodes(self, request: Request) -> JSONResponse:
        items = []
        with self.library.lock:
            for value in request.query_params.getlist("episodeid[]"):
                found = self._episode(int(value))
                if found is not None:
                    series_id, file = found
                    items.append(
                        {
                            "sonarrEpisodeId": int(value),
                            "sonarrSeriesId": series_id,
                            "path": self.library.remote(file.path),
                            "subtitles": self._listed("episode", int(value)),
                            "missing_subtitles": [],
                        }
                    )
        return JSONResponse({"data": items})

    async def movies(self, request: Request) -> JSONResponse:
        items = []
        with self.library.lock:
            for value in request.query_params.getlist("radarrid[]"):
                file = self._movie(int(value))
                if file is not None:
                    items.append(
                        {
                            "radarrId": int(value),
                            "path": self.library.remote(file.path),
                            "subtitles": self._listed("movie", int(value)),
                            "missing_subtitles": [],
                        }
                    )
        return JSONResponse({"data": items})

    def _search(self, kind: str, item_id: int, file: FileItem | None, language: str) -> Response:
        if file is None:
            return JSONResponse(error_body(404, "Not found"), 404)
        if (kind, item_id, language) in self.search_results:
            job = (file, language, self.search_lists)
            self.queued.setdefault((kind, item_id), []).append(job)
        return Response(status_code=204)

    async def search_episode(self, request: Request) -> Response:
        values = request.query_params
        episode_id = int(values.get("episodeid", 0))
        with self.library.lock:
            found = self._episode(episode_id)
            if found is None or found[0] != int(values.get("seriesid", 0)):
                return JSONResponse(error_body(404, "Episode not found"), 404)
            return self._search("episode", episode_id, found[1], values.get("language", ""))

    async def search_movie(self, request: Request) -> Response:
        values = request.query_params
        movie_id = int(values.get("radarrid", 0))
        with self.library.lock:
            return self._search(
                "movie", movie_id, self._movie(movie_id), values.get("language", "")
            )


def create_app(*, library: ArrLibrary, api_key: str = DEFAULT_KEY) -> BazarrMock:
    return BazarrMock(library, api_key)
