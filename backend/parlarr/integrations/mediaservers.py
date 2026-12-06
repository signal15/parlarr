"""Jellyfin, Emby and Plex: refresh the item after Parlarr writes subtitles (02-contracts.md
section 11.4). Also home of ``ServiceClient``, the small HTTP base the PR-13 integrations
(Bazarr, media servers, notifications) share: every request goes through ``core.http``, errors
are short and redacted, and a 429 is retried honouring ``Retry-After``.
"""

import asyncio
import logging
import random
from collections.abc import Iterable
from typing import Annotated, Any, ClassVar, Protocol
from urllib.parse import quote, urlsplit

import httpx2
from pydantic import AfterValidator, Field, SecretStr

from parlarr.core import http
from parlarr.core.errors import UpstreamError
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping, map_to_remote
from parlarr.core.redact import MASK, redact, register_secret, url_parts_pattern

log = logging.getLogger(__name__)

TIMEOUT = httpx2.Timeout(15.0, connect=10.0)
MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # status, section lists and send answers are small (SEC-46)
ATTEMPTS = 3  # a 429 is retried twice
MAX_WAIT_S = 30.0
_BODY_CHARS = 200


def http_url(value: str) -> str:
    """An http:// or https:// address without a trailing slash."""
    value = value.strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("enter an http:// or https:// address")
    return value


type ServiceUrl = Annotated[str, Field(max_length=2048), AfterValidator(http_url)]


def secret_url(value: SecretStr | None) -> SecretStr | None:
    """``http_url`` for a URL that is itself the secret (webhook and Discord URLs)."""
    if value is None or not value.get_secret_value():
        return None
    return SecretStr(http_url(value.get_secret_value()))


class IntegrationError(UpstreamError):
    """A call to Bazarr, a media server or a notification service failed (short, redacted)."""


def describe(exc: Exception) -> str:
    return redact(str(exc) or type(exc).__name__)[:_BODY_CHARS]


def _retry_after(response: httpx2.Response, attempt: int) -> float:
    """Seconds to wait: ``Retry-After`` (seconds or an HTTP date), Discord's ``retry_after``
    body field, else exponential backoff; bounded, with jitter."""
    wait = http.parse_retry_after(response.headers.get("retry-after"))
    if wait is None:
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            wait = http.parse_retry_after(str(body.get("retry_after", "")))
    if wait is None:
        wait = 2.0**attempt
    jitter = random.uniform(0, 0.1)  # noqa: S311 (jitter, not crypto)
    return http.clamp_delay(wait + jitter, MAX_WAIT_S)


class ServiceClient:
    service: ClassVar[str] = "Service"

    def __init__(
        self,
        base_url: str,
        *,
        allow_link_local: bool,
        headers: dict[str, str] | None = None,
        secrets: Iterable[str | None] = (),
    ) -> None:
        secrets = list(secrets)
        for value in secrets:
            register_secret(value)
        # Masked before an error body is cut, so a secret part that crosses the cut never leaks
        # its first characters (redact_check masks these parts again in the whole result).
        self._url_parts = url_parts_pattern(secrets)
        self.base_url = base_url.rstrip("/")
        self._client = http.create_client(
            http.OutboundPolicy(allow_link_local=allow_link_local),
            timeout=TIMEOUT,
            headers=headers,
            max_response_bytes=MAX_RESPONSE_BYTES,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        """``path`` is appended to the base URL unless it is a full URL."""
        url = path if path.startswith(("http://", "https://")) else self.base_url + path
        for attempt in range(ATTEMPTS):
            try:
                response = await self._client.request(method, url, **kwargs)
            except http.BlockedDestinationError as exc:
                raise IntegrationError(
                    f"{self.service}: address not allowed: {describe(exc)}"
                ) from None
            except httpx2.HTTPError as exc:
                raise IntegrationError(
                    f"{self.service}: cannot reach the server: {describe(exc)}"
                ) from None
            if response.status_code != 429 or attempt == ATTEMPTS - 1:
                break
            await asyncio.sleep(_retry_after(response, attempt))
        if response.status_code in (401, 403):
            raise IntegrationError(f"{self.service} rejected the credentials")
        if not response.is_success:
            body = redact(response.text[: _BODY_CHARS * 10])
            if self._url_parts:
                body = self._url_parts.sub(MASK, body)
            body = body[:_BODY_CHARS].strip()
            raise IntegrationError(f"{self.service} answered HTTP {response.status_code}: {body}")
        return response

    async def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._request(method, path, **kwargs)
        try:
            return response.json()
        except ValueError:
            raise IntegrationError(f"{self.service} did not answer with JSON") from None


# --- media servers ---


class MediaServerConfig(CamelModel):
    base_url: ServiceUrl = Field(description="Address of the server, e.g. http://jellyfin:8096")
    api_key: SecretStr | None = Field(None, description="Dashboard → API Keys")
    path_mappings: list[PathMapping] = Field(
        default_factory=list,
        max_length=100,
        description="Translate paths as Parlarr sees them (local) into paths as the server "
        "sees them (remote).",
        json_schema_extra={"x-widget": "path-mappings"},
    )
    allow_link_local: bool = Field(
        False, description="Allow link-local and cloud metadata addresses (normally refused)."
    )


class JellyfinConfig(MediaServerConfig):
    pass


class EmbyConfig(MediaServerConfig):
    pass


class PlexConfig(CamelModel):
    base_url: ServiceUrl = Field(description="Address of the server, e.g. http://plex:32400")
    token: SecretStr | None = Field(None, description="Your X-Plex-Token")
    path_mappings: list[PathMapping] = Field(
        default_factory=list,
        max_length=100,
        description="Translate paths as Parlarr sees them (local) into paths as the server "
        "sees them (remote).",
        json_schema_extra={"x-widget": "path-mappings"},
    )
    allow_link_local: bool = Field(
        False, description="Allow link-local and cloud metadata addresses (normally refused)."
    )


class MediaServerClient(Protocol):
    async def check(self) -> CheckResult: ...
    async def refresh_path(self, server_path: str) -> None: ...
    async def aclose(self) -> None: ...


def server_path(local_path: str, config: MediaServerConfig | PlexConfig) -> str:
    return map_to_remote(local_path, config.path_mappings)


class JellyfinClient(ServiceClient):
    service = "Jellyfin"

    def __init__(self, config: MediaServerConfig) -> None:
        key = config.api_key.get_secret_value() if config.api_key else ""
        super().__init__(
            config.base_url,
            allow_link_local=config.allow_link_local,
            headers=self._auth(key) if key else None,
            secrets=[key],
        )

    @staticmethod
    def _auth(key: str) -> dict[str, str]:
        return {"Authorization": f'MediaBrowser Token="{key}"'}

    async def check(self) -> CheckResult:
        try:
            info = await self._json("GET", "/System/Info")
        except IntegrationError as exc:
            return CheckResult(ok=False, message=exc.message)
        if not isinstance(info, dict) or not info.get("Version"):
            return CheckResult(ok=False, message=f"this is not a {self.service} server")
        version = str(info["Version"])[:40]
        name = redact(str(info.get("ServerName") or ""))[:80]
        message = f"{self.service} {version}" + (f" ({name})" if name else "")
        return CheckResult(ok=True, message=message, details={"version": version})

    async def refresh_path(self, server_path: str) -> None:
        body = {"Updates": [{"Path": server_path, "UpdateType": "Modified"}]}
        await self._request("POST", "/Library/Media/Updated", json=body)


class EmbyClient(JellyfinClient):
    service = "Emby"

    @staticmethod
    def _auth(key: str) -> dict[str, str]:
        return {"X-Emby-Token": key}


class PlexClient(ServiceClient):
    service = "Plex"

    def __init__(self, config: PlexConfig) -> None:
        token = config.token.get_secret_value() if config.token else ""
        headers = {"Accept": "application/json"}
        if token:
            headers["X-Plex-Token"] = token
        super().__init__(
            config.base_url,
            allow_link_local=config.allow_link_local,
            headers=headers,
            secrets=[token],
        )

    async def check(self) -> CheckResult:
        try:
            data = await self._json("GET", "/identity")
        except IntegrationError as exc:
            return CheckResult(ok=False, message=exc.message)
        container = data.get("MediaContainer") if isinstance(data, dict) else None
        if not isinstance(container, dict) or not container.get("machineIdentifier"):
            return CheckResult(ok=False, message="this is not a Plex server")
        version = str(container.get("version") or "")[:40]
        return CheckResult(ok=True, message=f"Plex {version}".strip(), details={"version": version})

    async def refresh_path(self, server_path: str) -> None:
        """Refresh the folder of the video in the library section whose location holds it."""
        data = await self._json("GET", "/library/sections")
        container = data.get("MediaContainer") if isinstance(data, dict) else None
        directories = container.get("Directory") if isinstance(container, dict) else None
        best: tuple[int, str] | None = None
        for section in directories if isinstance(directories, list) else []:
            if not isinstance(section, dict):
                continue
            for location in section.get("Location") or []:
                root = (
                    str(location.get("path") or "").rstrip("/")
                    if isinstance(location, dict)
                    else ""
                )
                if (
                    root
                    and server_path.startswith(root + "/")
                    and (best is None or len(root) > best[0])
                ):
                    best = (len(root), str(section.get("key")))
        if best is None:
            raise IntegrationError("Plex: no library section contains this file")
        folder = server_path.rsplit("/", 1)[0]
        await self._request(
            "GET", f"/library/sections/{quote(best[1], safe='')}/refresh", params={"path": folder}
        )
