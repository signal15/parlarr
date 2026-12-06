"""The demo's mock servers (docs/design/04-testing.md sections 8 and 12.1).

The standard mocks from ``tests/mocks``, with demo tweaks for the Playwright flows:

- the *arr mocks serve the generated artwork of ``tests/synth/png.py``, and Sonarr takes
  ``POST /__mock/episode-files`` (``{"seriesId", "season", "number", "title", "variant"}``) to
  add an episode file, as a download does before its webhook, and Radarr takes
  ``POST /__mock/movie-files`` (``{"movieId", "fileId", "variant"}``) to give a movie a new file;
- one whisper server answers in whatever language each request names (the demo has titles in
  several languages) and takes cue overrides from ``POST /__mock/overrides``
  (``{"overrides": {"3": "text"}}``; ``/__mock/reset`` clears them);
- the Anthropic mock also lists the default translation model;
- the LLM mocks keep their translation gate (``/__mock/gate``) in ``state_dir``, so a job that
  resumes after a kill or an API restart meets the gate the test set before it.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Literal

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from parlarr.settings.sections.translation import TaskModels
from tests.corpus import LANGUAGES
from tests.demo.seed import API_KEYS, BAZARR_SEARCH_RESULTS, MOCKS
from tests.mocks import (
    arr,
    bazarr,
    llm_anthropic,
    llm_openai,
    mediaservers,
    notify,
    whisper,
)
from tests.mocks.arr_library import ArrLibrary
from tests.mocks.base import MockServer
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.server import serve

LATENCY_MOCKS = ("whisper", "anthropic", "openai")  # PARLARR_DEMO_LATENCY_MS applies to these


class DemoArr(arr.ArrMock):
    def __init__(
        self, kind: Literal["sonarr", "radarr"], library: ArrLibrary, api_key: str, artwork: Path
    ) -> None:
        self.artwork = artwork
        super().__init__(kind, library, api_key, kind.title())

    async def cover(self, request: Request) -> Response:
        name = str(request.path_params["cover"]).removesuffix(".jpg")
        kind = "series" if self.kind == "sonarr" else "movie"
        path = self.artwork / f"{kind}-{int(request.path_params['id'])}-{name}.png"
        if name not in ("poster", "fanart") or not path.is_file():
            return JSONResponse(arr.error_body(404, "Not found"), 404)
        return Response(path.read_bytes(), media_type="image/png")

    def _control(self, method: str, path: str, body: bytes) -> Response:
        if method == "POST" and path == "/__mock/episode-files" and self.kind == "sonarr":
            data = json.loads(body)
            file = self.library.add_episode_file(
                int(data["seriesId"]),
                int(data["season"]),
                int(data["number"]),
                variant=str(data.get("variant", "full")),
                title=data.get("title"),
            )
            return JSONResponse({"id": file.id, "path": str(file.path)})
        if method == "POST" and path == "/__mock/movie-files" and self.kind == "radarr":
            data = json.loads(body)
            file = self.library.add_movie_file(
                int(data["movieId"]),
                file_id=int(data["fileId"]),
                variant=data.get("variant"),
            )
            return JSONResponse({"id": file.id, "path": str(file.path)})
        return super()._control(method, path, body)


class DemoWhisper(whisper.WhisperMock):
    def __init__(self) -> None:
        super().__init__(
            api_key=None, flavor="whispercpp", language="fr", path="/v1/audio/transcriptions"
        )

    def verbose_json(self, duration_ms: int) -> dict[str, Any]:
        # Called right after the request's form was appended to ``forms`` (no await between).
        asked = (self.forms[-1].get("language") or ["fr"])[0] if self.forms else "fr"
        self.language = asked if asked in LANGUAGES else "fr"
        return super().verbose_json(duration_ms)

    def reset(self) -> None:
        super().reset()
        self.overrides = {}

    def _control(self, method: str, path: str, body: bytes) -> Response:
        if method == "POST" and path == "/__mock/overrides":
            data = json.loads(body).get("overrides") or {}
            self.overrides = {int(k): str(v) for k, v in data.items()}
            return JSONResponse({"overrides": self.overrides})
        return super()._control(method, path, body)


def offer_default_model(mock: MockServer, api_key: str) -> None:
    """Make the Anthropic mock list the default translation model next to its own, so the
    wizard's Test passes with the default and the demo shows that model's real prices."""
    ids = [TaskModels().translation.model, llm_anthropic.MODEL_ID]

    async def models(request: Request) -> JSONResponse:
        sent = request.headers.get("x-api-key") or request.headers.get("authorization", "")
        if sent.removeprefix("Bearer ") != api_key:
            error = {"type": "authentication_error", "message": "invalid x-api-key"}
            return JSONResponse({"type": "error", "error": error}, 401)
        data = [
            {"type": "model", "id": i, "display_name": i, "created_at": "2026-01-01T00:00:00Z"}
            for i in ids
        ]
        return JSONResponse(
            {"data": data, "has_more": False, "first_id": ids[0], "last_id": ids[-1]}
        )

    mock.app.router.routes.insert(0, Route("/v1/models", models, methods=["GET"]))  # type: ignore[attr-defined]


def build(library: ArrLibrary, artwork: Path) -> dict[str, MockServer]:
    """Every demo mock, keyed by its ``demo.json`` name."""
    keys = {name: key or "" for name, key in API_KEYS.items()}
    bazarr_mock = bazarr.create_app(library=library, api_key=keys["bazarr"])
    bazarr_mock.search_results = set(BAZARR_SEARCH_RESULTS)
    built: dict[str, MockServer] = {
        "sonarr": DemoArr("sonarr", library, keys["sonarr"], artwork),
        "radarr": DemoArr("radarr", library, keys["radarr"], artwork),
        "bazarr": bazarr_mock,
        "whisper": DemoWhisper(),
        "anthropic": llm_anthropic.create_app(api_key=keys["anthropic"]),
        "openai": llm_openai.create_app(api_key=keys["openai"]),
        "jellyfin": mediaservers.create_app("jellyfin", token=keys["jellyfin"]),
        "notify": notify.create_app(),
    }
    offer_default_model(built["anthropic"], keys["anthropic"])
    assert tuple(built) == MOCKS
    return built


@contextmanager
def start(
    library: ArrLibrary,
    artwork: Path,
    ports: dict[str, int],
    *,
    latency_s: float = 0.0,
    names: Collection[str] = MOCKS,
    state_dir: Path | None = None,
) -> Iterator[dict[str, str]]:
    """Serve the named mocks on 127.0.0.1 (port 0 = a free one); yields name -> base URL.
    ``state_dir``: where the LLM mocks keep their translation gate across restarts."""
    with ExitStack() as stack:
        urls = {}
        for name, mock in build(library, artwork).items():
            if name not in names:
                continue
            if name in LATENCY_MOCKS:
                mock.latency_s = latency_s
            if state_dir is not None and isinstance(mock, LlmMockServer):
                mock.persist_gate(state_dir / f"{name}-gate.json")
            urls[name] = stack.enter_context(serve(mock, port=ports.get(name, 0)))
        yield urls
