"""Sonarr and Radarr API v3 clients (02-contracts.md section 11.2), header ``X-Api-Key``.

The resource models below keep only the fields Parlarr uses (checked against the official
Sonarr and Radarr v3 OpenAPI documents); everything else in the answers is ignored.
"""

import logging
from datetime import datetime
from typing import Annotated, Any, ClassVar
from urllib.parse import urlsplit

import httpx2
from pydantic import Field, SecretStr, ValidationError, field_validator

from parlarr.core import http
from parlarr.core.errors import UpstreamError
from parlarr.core.health import CheckResult
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.redact import redact, register_secret
from parlarr.settings.sections.sources import SourcePriorityItem

log = logging.getLogger(__name__)

TIMEOUT = httpx2.Timeout(60.0, connect=10.0)  # a full series list of a large library is slow
CHECK_TIMEOUT = httpx2.Timeout(15.0, connect=10.0)
MAX_COVER_BYTES = 5 * 1024 * 1024
MAX_LIST_BYTES = 256 * 1024 * 1024  # the series or movie list of a very large library
MAX_SMALL_BYTES = 1024 * 1024  # system/status and command answers (SEC-46)
COVER_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})  # no SVG
_BODY_CHARS = 200


class ArrConfig(CamelModel):
    base_url: str = Field(
        max_length=2048, description="Address of the app, e.g. http://sonarr:8989"
    )
    api_key: SecretStr | None = Field(None, description="Settings → General → API Key")
    sync_enabled: bool = Field(True, description="Include this instance in library syncs.")
    rescan_after_write: bool = Field(
        True, description="Ask the app to rescan a title after Parlarr writes subtitles for it."
    )
    tags_filter: list[Annotated[str, Field(max_length=128)]] = Field(
        default_factory=list,
        max_length=100,
        description="Sync only titles with one of these tags (empty = all).",
    )
    source_priority_override: list[SourcePriorityItem] | None = Field(
        None,
        description="Source priority for titles of this instance (empty = the global setting).",
        json_schema_extra={"x-widget": "source-priority"},
    )
    allow_link_local: bool = Field(
        False, description="Allow link-local and cloud metadata addresses (normally refused)."
    )

    @field_validator("base_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("enter an http:// or https:// address")
        return value


class SonarrConfig(ArrConfig):
    pass


class RadarrConfig(ArrConfig):
    pass


# --- resources (extra fields ignored, every field optional except ids) ---


class ArrLanguage(CamelModel):
    id: int | None = None
    name: str | None = None


class ArrImage(CamelModel):
    cover_type: str | None = None
    url: str | None = None
    remote_url: str | None = None


class ArrQualityName(CamelModel):
    name: str | None = None


class ArrQuality(CamelModel):
    quality: ArrQualityName | None = None


class ArrMediaInfo(CamelModel):
    audio_languages: str | None = None
    subtitles: str | None = None
    run_time: str | None = None


class ArrRating(CamelModel):
    votes: int | None = None
    value: float | None = None


class ArrFile(CamelModel):
    """An episode file or a movie file."""

    id: int
    path: str | None = None
    relative_path: str | None = None
    size: int | None = None
    date_added: datetime | None = None
    quality: ArrQuality | None = None
    media_info: ArrMediaInfo | None = None
    languages: list[ArrLanguage] = Field(default_factory=list)


class SonarrEpisodeFile(ArrFile):
    series_id: int | None = None
    season_number: int | None = None


class RadarrMovieFile(ArrFile):
    movie_id: int | None = None


class SonarrSeasonStatistics(CamelModel):
    episode_file_count: int | None = None


class SonarrSeason(CamelModel):
    season_number: int
    monitored: bool = False


class SonarrStatistics(CamelModel):
    episode_file_count: int | None = None
    episode_count: int | None = None
    size_on_disk: int | None = None


class _ArrTitle(CamelModel):
    id: int
    title: str | None = None
    sort_title: str | None = None
    year: int | None = None
    path: str | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None
    original_language: ArrLanguage | None = None
    monitored: bool = False
    status: str | None = None
    genres: list[str] = Field(default_factory=list)
    tags: list[int] = Field(default_factory=list)
    quality_profile_id: int | None = None
    overview: str | None = None
    images: list[ArrImage] = Field(default_factory=list)
    added: datetime | None = None


class SonarrSeries(_ArrTitle):
    tvdb_id: int | None = None
    network: str | None = None
    ratings: ArrRating | None = None
    statistics: SonarrStatistics | None = None
    seasons: list[SonarrSeason] = Field(default_factory=list)


class SonarrEpisode(CamelModel):
    id: int
    series_id: int | None = None
    season_number: int = 0
    episode_number: int = 0
    title: str | None = None
    air_date_utc: datetime | None = None
    monitored: bool = False
    has_file: bool = False
    episode_file_id: int | None = None


class RadarrRatings(CamelModel):
    imdb: ArrRating | None = None
    tmdb: ArrRating | None = None


class RadarrMovie(_ArrTitle):
    studio: str | None = None
    ratings: RadarrRatings | None = None
    popularity: float | None = None
    has_file: bool = False
    movie_file_id: int | None = None
    movie_file: RadarrMovieFile | None = None


class ArrTag(CamelModel):
    id: int
    label: str


class ArrQualityProfile(CamelModel):
    id: int
    name: str


class ArrRootFolder(CamelModel):
    id: int | None = None
    path: str
    accessible: bool = False
    free_space: int | None = None


# --- helpers shared with the sync ---


def languages_of(value: str | None) -> list[str]:
    """``"eng/fre"`` or ``"English / French"`` → ``["en", "fr"]`` (unknown names dropped)."""
    found: list[str] = []
    for part in (value or "").split("/"):
        language = get_language(part.strip()) if part.strip() else None
        if language is not None and language.code not in found:
            found.append(language.code)
    return found


def runtime_ms(value: str | None) -> int | None:
    """``"1:02:03"`` or ``"45:12"`` (the *arr runTime format) → milliseconds."""
    if not value:
        return None
    try:
        parts = [float(p) for p in value.split(":")]
    except ValueError:
        return None
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return round(seconds * 1000)


def rating_of(item: SonarrSeries | RadarrMovie) -> ArrRating | None:
    """Sonarr's single rating, or Radarr's TMDb rating if present, else IMDb."""
    if isinstance(item, SonarrSeries):
        return item.ratings
    ratings = item.ratings
    if ratings is None:
        return None
    if ratings.tmdb is not None and ratings.tmdb.value:
        return ratings.tmdb
    return ratings.imdb


def image_url(item: _ArrTitle, cover_type: str) -> str | None:
    """The *arr-relative MediaCover URL of a poster or fanart image."""
    return next((i.url for i in item.images if i.cover_type == cover_type and i.url), None)


class ArrError(UpstreamError):
    """A Sonarr/Radarr call failed; the message is redacted and short."""


def _describe(exc: Exception) -> str:
    return redact(str(exc) or type(exc).__name__)[:_BODY_CHARS]


class ArrClient:
    app_name: ClassVar[str] = "Sonarr"

    def __init__(self, config: ArrConfig) -> None:
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        key = config.api_key.get_secret_value() if config.api_key else ""
        register_secret(key)
        policy = http.OutboundPolicy(allow_link_local=config.allow_link_local)
        headers = {"X-Api-Key": key} if key else None
        # Response bodies are capped (SEC-46); such clients refuse compressed bodies. The small
        # client serves the calls whose answers are tiny, so a hostile server cannot make a
        # connection test buffer hundreds of megabytes.
        self._client = http.create_client(
            policy, timeout=TIMEOUT, headers=headers, max_response_bytes=MAX_LIST_BYTES
        )
        self._small = http.create_client(
            policy, timeout=TIMEOUT, headers=headers, max_response_bytes=MAX_SMALL_BYTES
        )

    async def aclose(self) -> None:
        await self._client.aclose()
        await self._small.aclose()

    def _transport_error(self, exc: httpx2.HTTPError) -> ArrError:
        if isinstance(exc, http.BlockedDestinationError):
            return ArrError(f"{self.app_name}: address not allowed: {_describe(exc)}")
        if isinstance(exc, http.ResponseTooLargeError):
            return ArrError(f"{self.app_name} answer refused: {_describe(exc)}")
        return ArrError(f"{self.app_name}: cannot reach the server: {_describe(exc)}")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        timeout: httpx2.Timeout = TIMEOUT,
        small: bool = False,
        **kwargs: Any,
    ) -> httpx2.Response:
        client = self._small if small else self._client
        try:
            response = await client.request(method, self.base_url + path, timeout=timeout, **kwargs)
        except httpx2.HTTPError as exc:
            raise self._transport_error(exc) from None
        if response.status_code in (401, 403):
            raise ArrError(f"{self.app_name} rejected the API key")
        if response.status_code == 404:
            raise ArrError(f"{self.app_name}: {path.split('?')[0]} was not found", code="not_found")
        if not response.is_success:
            body = redact(response.text[: _BODY_CHARS * 10])[:_BODY_CHARS].strip()
            raise ArrError(f"{self.app_name} answered HTTP {response.status_code}: {body}")
        return response

    async def _get[M: CamelModel](self, path: str, model: type[M], **params: Any) -> M:
        return (await self._list(path, model, one=True, **params))[0]

    async def _list[M: CamelModel](
        self, path: str, model: type[M], *, one: bool = False, **params: Any
    ) -> list[M]:
        response = await self._request("GET", path, params=params or None)
        try:
            data = response.json()
            return [model.model_validate(item) for item in ([data] if one else data)]
        except ValueError, TypeError, ValidationError:  # not JSON, or not the expected shape
            raise ArrError(f"{self.app_name} sent an unexpected answer to {path}") from None

    async def check(self) -> CheckResult:
        """GET /api/v3/system/status → "Sonarr 4.x.y"; the app must be the configured kind."""
        try:
            response = await self._request(
                "GET", "/api/v3/system/status", timeout=CHECK_TIMEOUT, small=True
            )
            status = response.json()
        except ArrError as exc:
            return CheckResult(ok=False, message=exc.message)
        except ValueError:
            return CheckResult(ok=False, message=f"{self.app_name} did not answer with JSON")
        app = str(status.get("appName") or "") if isinstance(status, dict) else ""
        version = str(status.get("version") or "") if isinstance(status, dict) else ""
        if app.casefold() != self.app_name.casefold():
            found = redact(app)[:40] or "an unknown server"
            return CheckResult(ok=False, message=f"this is {found}, not {self.app_name}")
        return CheckResult(
            ok=True, message=f"{app} {version}".strip(), details={"version": version or None}
        )

    async def root_folders(self) -> list[ArrRootFolder]:
        return await self._list("/api/v3/rootfolder", ArrRootFolder)

    async def tags(self) -> dict[int, str]:
        return {t.id: t.label for t in await self._list("/api/v3/tag", ArrTag)}

    async def quality_profiles(self) -> dict[int, str]:
        profiles = await self._list("/api/v3/qualityprofile", ArrQualityProfile)
        return {p.id: p.name for p in profiles}

    async def media_cover(self, url_path: str) -> tuple[bytes, str]:
        """GET a MediaCover URL from the app's resources: only a path on the app's own origin
        (it already contains the app's URL base), an image type and at most 5 MB."""
        if not url_path.startswith("/") or url_path.startswith("//"):
            raise ArrError(f"{self.app_name}: unexpected cover URL")
        parts = urlsplit(self.base_url)
        url = f"{parts.scheme}://{parts.netloc}{url_path}"
        try:
            async with self._client.stream("GET", url) as response:
                if not response.is_success:
                    raise ArrError(f"{self.app_name} answered HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "").split(";")[0].strip()
                if content_type.lower() not in COVER_TYPES:
                    raise ArrError(f"{self.app_name}: the cover is not an image")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_COVER_BYTES:
                        raise ArrError(f"{self.app_name}: the cover is larger than 5 MB")
        except httpx2.HTTPError as exc:
            raise self._transport_error(exc) from None
        return bytes(body), content_type.lower()

    async def command(self, name: str, **body: Any) -> None:
        await self._request("POST", "/api/v3/command", json={"name": name, **body}, small=True)


class SonarrClient(ArrClient):
    app_name = "Sonarr"

    async def series(self) -> list[SonarrSeries]:
        return await self._list("/api/v3/series", SonarrSeries)

    async def series_by_id(self, series_id: int) -> SonarrSeries:
        return await self._get(f"/api/v3/series/{series_id}", SonarrSeries)

    async def episodes(self, series_id: int) -> list[SonarrEpisode]:
        return await self._list("/api/v3/episode", SonarrEpisode, seriesId=series_id)

    async def episode_files(self, series_id: int) -> list[SonarrEpisodeFile]:
        return await self._list("/api/v3/episodefile", SonarrEpisodeFile, seriesId=series_id)

    async def rescan_series(self, series_id: int) -> None:
        await self.command("RescanSeries", seriesId=series_id)


class RadarrClient(ArrClient):
    app_name = "Radarr"

    async def movies(self) -> list[RadarrMovie]:
        return await self._list("/api/v3/movie", RadarrMovie)

    async def movie(self, movie_id: int) -> RadarrMovie:
        return await self._get(f"/api/v3/movie/{movie_id}", RadarrMovie)

    async def rescan_movie(self, movie_id: int) -> None:
        await self.command("RescanMovie", movieId=movie_id)
