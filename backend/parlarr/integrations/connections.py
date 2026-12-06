"""Connections (Connect tab): the kind registry and the ``connections`` store (02-contracts.md
section 11.1, 01-architecture.md section 6.3).

Secrets are handled exactly like settings (01-architecture.md section 7): stored in
``connections.config``, masked on read by ``settings.secrets.mask``, merged on update and Test by
``settings.secrets.merge`` (which refuses to reuse a stored key for a changed URL origin), and
registered with ``core.redact`` whenever a row is loaded or saved.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, Protocol

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events, redact
from parlarr.core.errors import Conflict, NotFound, ValidationFailed
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.db.models.library import Connection
from parlarr.db.session import session_scope
from parlarr.integrations.arr import RadarrClient, RadarrConfig, SonarrClient, SonarrConfig
from parlarr.integrations.bazarr import BazarrClient, BazarrConfig
from parlarr.integrations.mediaservers import (
    EmbyClient,
    EmbyConfig,
    JellyfinClient,
    JellyfinConfig,
    PlexClient,
    PlexConfig,
)
from parlarr.integrations.notifications import NOTIFIER_KINDS
from parlarr.settings import secrets


class ConnectionCategory(StrEnum):
    LIBRARY = "library"
    SUBTITLES = "subtitles"
    MEDIA_SERVER = "media_server"
    NOTIFICATION = "notification"


class IntegrationClient(Protocol):
    async def check(self) -> CheckResult: ...
    async def aclose(self) -> None: ...


@dataclass(frozen=True)
class ConnectionKind:
    kind: str
    category: ConnectionCategory
    title: str
    model: type[CamelModel]
    factory: Callable[[Any], IntegrationClient]  # called with an instance of ``model``


# PR-12: sonarr, radarr; PR-13 appends bazarr, jellyfin, emby, plex and the notification kinds.
KINDS: dict[str, ConnectionKind] = {
    "sonarr": ConnectionKind(
        "sonarr", ConnectionCategory.LIBRARY, "Sonarr", SonarrConfig, SonarrClient
    ),
    "radarr": ConnectionKind(
        "radarr", ConnectionCategory.LIBRARY, "Radarr", RadarrConfig, RadarrClient
    ),
    "bazarr": ConnectionKind(
        "bazarr", ConnectionCategory.SUBTITLES, "Bazarr", BazarrConfig, BazarrClient
    ),
    "jellyfin": ConnectionKind(
        "jellyfin", ConnectionCategory.MEDIA_SERVER, "Jellyfin", JellyfinConfig, JellyfinClient
    ),
    "emby": ConnectionKind("emby", ConnectionCategory.MEDIA_SERVER, "Emby", EmbyConfig, EmbyClient),
    "plex": ConnectionKind("plex", ConnectionCategory.MEDIA_SERVER, "Plex", PlexConfig, PlexClient),
}
KINDS.update(
    (kind, ConnectionKind(kind, ConnectionCategory.NOTIFICATION, title, model, factory))
    for kind, (title, model, factory) in NOTIFIER_KINDS.items()
)


class ConnectionRow(CamelModel):
    id: int
    kind: str
    name: str
    enabled: bool
    config: CamelModel
    created_at: datetime
    updated_at: datetime


def kind_info(kind: str) -> ConnectionKind:
    info = KINDS.get(kind)
    if info is None:
        raise ValidationFailed(
            f"unknown connection kind {kind!r}",
            details=[{"loc": ["body", "kind"], "msg": "unknown kind", "type": "enum"}],
        )
    return info


def validate_config(
    kind: str, data: Mapping[str, Any], stored: CamelModel | None = None
) -> CamelModel:
    """Validate a config body; with ``stored``, omitted secrets keep their stored value (only
    while the URL origin is unchanged). Error locations point into ``body.config``."""
    model = kind_info(kind).model
    try:
        config = secrets.merge(data, stored) if stored is not None else model.model_validate(data)
    except ValidationError as exc:
        details = [
            {
                "loc": ["body", "config", *e["loc"]],
                "msg": redact.redact(e["msg"]),
                "type": e["type"],
            }
            for e in exc.errors()
        ]
        raise ValidationFailed("The connection settings are not valid", details=details) from None
    except ValidationFailed as exc:  # a stored secret for a new address
        exc.details = [{**d, "loc": ["body", "config", *d["loc"][1:]]} for d in exc.details or []]
        raise
    for value in secrets.secret_values(config):
        redact.register_secret(value)
    return config


def _row(connection: Connection) -> ConnectionRow:
    config = KINDS[connection.kind].model.model_validate(connection.config)
    for value in secrets.secret_values(config):
        redact.register_secret(value)
    return ConnectionRow(
        id=connection.id,
        kind=connection.kind,
        name=connection.name,
        enabled=connection.enabled,
        config=config,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def _changed(
    connection_id: int, kind: str, change: Literal["created", "updated", "deleted"]
) -> None:
    events.bus.publish(
        events.EventType.CONNECTIONS_CHANGED,
        events.ConnectionsChanged(id=connection_id, kind=kind, change=change),
    )


class ConnectionStore:
    async def list(
        self,
        *,
        kind: str | None = None,
        category: ConnectionCategory | None = None,
        enabled_only: bool = False,
    ) -> list[ConnectionRow]:
        """Rows of registered kinds (a row whose kind is no longer registered is skipped)."""
        kinds = [k for k, info in KINDS.items() if category is None or info.category == category]
        if kind is not None:
            kinds = [k for k in kinds if k == kind]
        query = sa.select(Connection).where(Connection.kind.in_(kinds))
        if enabled_only:
            query = query.where(Connection.enabled.is_(True))
        async with session_scope() as session:
            rows = await session.scalars(query.order_by(Connection.kind, Connection.name))
            return [_row(row) for row in rows]

    async def get(self, id: int) -> ConnectionRow:
        async with session_scope() as session:
            row = await session.get(Connection, id)
            if row is None or row.kind not in KINDS:
                raise NotFound(f"connection {id} does not exist")
            return _row(row)

    async def create(
        self, kind: str, name: str, enabled: bool, config: Mapping[str, Any]
    ) -> ConnectionRow:
        model = validate_config(kind, config)
        async with session_scope() as session:
            await self._check_name(session, kind, name, None)
            row = Connection(
                kind=kind, name=name, enabled=enabled, config=secrets.dump_with_secrets(model)
            )
            session.add(row)
            await session.flush()
            result = _row(row)
        _changed(result.id, kind, "created")
        return result

    async def update(
        self, id: int, *, name: str, enabled: bool, config: Mapping[str, Any]
    ) -> ConnectionRow:
        """Replace name, enabled and config; omitted secrets keep the stored value."""
        current = await self.get(id)
        model = validate_config(current.kind, config, current.config)
        async with session_scope() as session:
            await self._check_name(session, current.kind, name, id)
            row = await session.get(Connection, id)
            if row is None:
                raise NotFound(f"connection {id} does not exist")
            row.name, row.enabled = name, enabled
            row.config = secrets.dump_with_secrets(model)
            await session.flush()
            result = _row(row)
        _changed(id, current.kind, "updated")
        return result

    async def delete(self, id: int) -> None:
        """Delete the connection; its library rows go with it (ON DELETE CASCADE)."""
        current = await self.get(id)
        async with session_scope() as session:
            await session.execute(sa.delete(Connection).where(Connection.id == id))
        _changed(id, current.kind, "deleted")

    async def client(self, id: int) -> IntegrationClient:
        row = await self.get(id)
        return KINDS[row.kind].factory(row.config)

    @staticmethod
    async def _check_name(session: AsyncSession, kind: str, name: str, own_id: int | None) -> None:
        query = sa.select(Connection.id).where(Connection.kind == kind, Connection.name == name)
        if own_id is not None:
            query = query.where(Connection.id != own_id)
        if await session.scalar(query) is not None:
            raise Conflict(f"a {KINDS[kind].title} connection named {name!r} already exists")


async def check(kind: str, config: CamelModel) -> CheckResult:
    """Build the kind's client for ``config``, run its check and close it."""
    client = KINDS[kind].factory(config)
    try:
        result = await client.check()
    finally:
        await client.aclose()
    return CheckResult(ok=result.ok, message=redact.redact(result.message), details=result.details)


store = ConnectionStore()
