"""Connect tab: connection kinds, CRUD, Test, root folders and webhook info (02-contracts.md
section 13.1, owner PR-12). Secrets are write-only: read as ``null`` plus ``<field>Set``."""

from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from parlarr.api import auth
from parlarr.api.deps import general_settings
from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.testers import redact_check
from parlarr.core.errors import BadRequest, Unavailable
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.integrations import connections
from parlarr.integrations.arr import ArrClient
from parlarr.integrations.connections import KINDS, ConnectionCategory, ConnectionRow, store
from parlarr.library.sync import media_paths
from parlarr.settings import secrets
from parlarr.settings.sections.media_management import (
    FolderProblem,
    folder_problem,
    probe_folders,
)
from parlarr.settings.service import _add_secret_hints

router = APIRouter(prefix="/connections", tags=["connections"], responses=ERROR_RESPONSES)
MAX_CONFIG_KEYS = 64  # each value is then bounded by the kind's config model (SEC-20)


class ConnectionKindSchema(CamelModel):
    kind: str
    category: str
    title: str
    json_schema: dict[str, Any] = Field(alias="schema")


class ConnectionResource(CamelModel):
    id: int
    kind: str
    category: str
    name: str
    enabled: bool
    config: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ConnectionCreate(CamelModel):
    kind: str = Field(max_length=32)
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    config: dict[str, Any] = Field(max_length=MAX_CONFIG_KEYS)


class ConnectionUpdate(CamelModel):
    name: str = Field(min_length=1, max_length=128)
    enabled: bool
    config: dict[str, Any] = Field(max_length=MAX_CONFIG_KEYS)


class ConnectionTestRequest(CamelModel):
    id: int | None = None
    kind: str = Field(max_length=32)
    config: dict[str, Any] = Field(max_length=MAX_CONFIG_KEYS)


class RootFolderResource(CamelModel):
    path: str
    local_path: str | None
    accessible: bool = Field(description="The Sonarr or Radarr app's own flag for the folder.")
    readable: bool = Field(
        description="Parlarr itself finds the local path inside its container and can read it."
    )
    writable: bool = Field(description="Parlarr itself can create files in the local path.")
    in_library_roots: bool


class WebhookInfo(CamelModel):
    url: str
    events: list[str]
    instructions: str


WEBHOOK_EVENTS = {
    "sonarr": [
        "On File Import",
        "On File Upgrade",
        "On Rename",
        "On Series Delete",
        "On Episode File Delete",
        "On Episode File Delete For Upgrade",
    ],
    "radarr": [
        "On File Import",
        "On File Upgrade",
        "On Rename",
        "On Movie Delete",
        "On Movie File Delete",
        "On Movie File Delete For Upgrade",
    ],
}


def _resource(row: ConnectionRow) -> ConnectionResource:
    return ConnectionResource(
        id=row.id,
        kind=row.kind,
        category=KINDS[row.kind].category,
        name=row.name,
        enabled=row.enabled,
        config=secrets.mask(row.config),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _library_row(id: int) -> ConnectionRow:
    row = await store.get(id)
    if KINDS[row.kind].category != ConnectionCategory.LIBRARY:
        raise BadRequest(f"{KINDS[row.kind].title} connections have no root folders or webhooks")
    return row


@router.get("/schema", response_model=list[ConnectionKindSchema])
async def get_connection_schema() -> list[ConnectionKindSchema]:
    """Every connection kind with the JSON Schema of its config (secrets marked
    ``x-secret``)."""
    result = []
    for info in KINDS.values():
        schema = info.model.model_json_schema(by_alias=True)
        _add_secret_hints(schema)
        result.append(
            ConnectionKindSchema(
                kind=info.kind, category=info.category, title=info.title, json_schema=schema
            )
        )
    return result


@router.get("", response_model=list[ConnectionResource])
async def get_connections(
    kind: Annotated[str | None, Query(max_length=32)] = None,
    category: ConnectionCategory | None = None,
) -> list[ConnectionResource]:
    return [_resource(row) for row in await store.list(kind=kind, category=category)]


@router.post("", response_model=ConnectionResource, status_code=201)
async def create_connection(body: ConnectionCreate) -> ConnectionResource:
    row = await store.create(body.kind, body.name, body.enabled, body.config)
    return _resource(row)


@router.get("/{id:int}", response_model=ConnectionResource)
async def get_connection(id: int) -> ConnectionResource:
    return _resource(await store.get(id))


@router.put("/{id:int}", response_model=ConnectionResource)
async def update_connection(id: int, body: ConnectionUpdate) -> ConnectionResource:
    """Replace the connection. Omitted or ``null`` secrets keep the stored value (only while
    the URL origin is unchanged), ``""`` clears them."""
    row = await store.update(id, name=body.name, enabled=body.enabled, config=body.config)
    return _resource(row)


@router.delete("/{id:int}", status_code=204, response_class=Response)
async def delete_connection(id: int) -> Response:
    await store.delete(id)
    return Response(status_code=204)


@router.post("/test", response_model=CheckResult)
async def test_connection(body: ConnectionTestRequest) -> CheckResult:
    """Test unsaved values; with ``id``, stored secrets of that connection are merged in."""
    stored = None
    if body.id is not None:
        row = await store.get(body.id)
        if row.kind != body.kind:
            raise BadRequest(f"connection {body.id} is a {row.kind} connection, not {body.kind}")
        stored = row.config
    config = connections.validate_config(body.kind, body.config, stored)
    return redact_check(await connections.check(body.kind, config), config)


@router.post("/{id:int}/test", response_model=CheckResult)
async def test_saved_connection(id: int) -> CheckResult:
    row = await store.get(id)
    return redact_check(await connections.check(row.kind, row.config), row.config)


@router.get("/{id:int}/rootfolders", response_model=list[RootFolderResource])
async def get_root_folders(id: int) -> list[RootFolderResource]:
    """The app's root folders with their local paths (after path mapping), whether Parlarr can
    read and write those paths itself, and whether they lie inside Parlarr's library roots."""
    row = await _library_row(id)
    client = cast(ArrClient, KINDS[row.kind].factory(row.config))
    try:
        folders = await client.root_folders()
    finally:
        await client.aclose()
    paths = await media_paths()
    remotes = [f.path for f in folders]

    def look() -> tuple[list[bool], list[FolderProblem | None]]:  # file system: in a thread
        return paths.allowed(remotes), [folder_problem(paths.mapped(r)) for r in remotes]

    try:
        inside, problems = await probe_folders(look)
    except TimeoutError as exc:
        raise Unavailable(str(exc)) from None
    return [
        RootFolderResource(
            path=folder.path,
            local_path=paths.mapped(folder.path),
            accessible=folder.accessible,
            readable=problem in (None, "not_writable"),
            writable=problem is None,
            in_library_roots=ok,
        )
        for folder, ok, problem in zip(folders, inside, problems, strict=True)
    ]


@router.get("/{id:int}/webhook", response_model=WebhookInfo)
async def get_webhook_info(id: int, request: Request) -> WebhookInfo:
    """The paste-ready webhook URL (with ``?apikey=``) and the triggers to tick."""
    row = await _library_row(id)
    title = KINDS[row.kind].title
    config = request.app.state.config
    base = auth.external_origin(request, general_settings()) + config.url_base
    url = f"{base}/api/v1/webhook/{row.kind}?apikey={request.app.state.auth.api_key}"
    instructions = (
        f"In {title}, open Settings → Connect, add a Webhook, paste this URL, choose the POST "
        f"method and tick the triggers listed here. If {title} reaches Parlarr at another "
        f"address, replace the address before /api in the URL; in the example Docker Compose "
        f"stack it is http://parlarr:{config.port}{config.url_base} (the service name). Set the "
        f'{title} instance name (Settings → General) to "{row.name}" when you connect more than '
        f"one {title}."
    )
    return WebhookInfo(url=url, events=WEBHOOK_EVENTS[row.kind], instructions=instructions)
