"""Connections store and kind registry (02-contracts.md section 11.1)."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from parlarr.core import events, redact
from parlarr.core.errors import Conflict, NotFound, ValidationFailed
from parlarr.db.models.library import Connection, Series
from parlarr.db.session import session_scope
from parlarr.integrations import connections
from parlarr.integrations.arr import SonarrConfig
from parlarr.integrations.connections import KINDS, ConnectionCategory, store
from parlarr.settings import secrets
from tests.plugins.jobs import EventLog

pytestmark = pytest.mark.anyio

KEY = "a" * 32


def test_kinds_registry() -> None:
    assert {k: (v.category, v.model.__name__) for k, v in KINDS.items()} == {
        "sonarr": (ConnectionCategory.LIBRARY, "SonarrConfig"),
        "radarr": (ConnectionCategory.LIBRARY, "RadarrConfig"),
        # PR-13
        "bazarr": (ConnectionCategory.SUBTITLES, "BazarrConfig"),
        "jellyfin": (ConnectionCategory.MEDIA_SERVER, "JellyfinConfig"),
        "emby": (ConnectionCategory.MEDIA_SERVER, "EmbyConfig"),
        "plex": (ConnectionCategory.MEDIA_SERVER, "PlexConfig"),
        "webhook": (ConnectionCategory.NOTIFICATION, "WebhookNotifyConfig"),
        "discord": (ConnectionCategory.NOTIFICATION, "DiscordConfig"),
        "telegram": (ConnectionCategory.NOTIFICATION, "TelegramConfig"),
        "ntfy": (ConnectionCategory.NOTIFICATION, "NtfyConfig"),
        "gotify": (ConnectionCategory.NOTIFICATION, "GotifyConfig"),
        "email": (ConnectionCategory.NOTIFICATION, "EmailConfig"),
        "apprise": (ConnectionCategory.NOTIFICATION, "AppriseConfig"),
    }
    config = SonarrConfig(base_url="http://sonarr:8989")
    assert (config.sync_enabled, config.rescan_after_write, config.allow_link_local) == (
        True,
        True,
        False,
    )
    assert config.tags_filter == [] and config.source_priority_override is None
    schema = SonarrConfig.model_json_schema(by_alias=True)["properties"]
    assert schema["sourcePriorityOverride"]["x-widget"] == "source-priority"


async def test_create_list_get_and_events(job_db: None, event_log: type[EventLog]) -> None:
    log = event_log(events.EventType.CONNECTIONS_CHANGED)
    row = await store.create(
        "sonarr", "Main", True, {"baseUrl": "http://sonarr:8989", "apiKey": KEY}
    )
    await store.create("radarr", "Films", False, {"baseUrl": "http://radarr:7878"})
    assert redact.redact(f"key {KEY}") == "key ***"  # registered on save
    assert isinstance(row.config, SonarrConfig) and row.config.api_key
    assert row.config.api_key.get_secret_value() == KEY
    assert [r.name for r in await store.list()] == ["Films", "Main"]
    assert [r.name for r in await store.list(kind="sonarr")] == ["Main"]
    assert [r.name for r in await store.list(enabled_only=True)] == ["Main"]
    assert await store.list(category=ConnectionCategory.NOTIFICATION) == []
    assert (await store.get(row.id)).name == "Main"
    with pytest.raises(NotFound):
        await store.get(999)
    assert log.of(events.EventType.CONNECTIONS_CHANGED)[0] == {
        "id": row.id,
        "kind": "sonarr",
        "change": "created",
    }


async def test_validation_errors_point_into_config(job_db: None) -> None:
    with pytest.raises(ValidationFailed) as unknown:
        await store.create("plex2000", "X", True, {})
    assert unknown.value.details[0]["loc"] == ["body", "kind"]
    with pytest.raises(ValidationFailed) as bad_url:
        await store.create("sonarr", "X", True, {"baseUrl": "sonarr:8989", "apiKey": KEY})
    assert bad_url.value.details[0]["loc"] == ["body", "config", "baseUrl"]
    assert KEY not in str(bad_url.value.details)
    await store.create("sonarr", "X", True, {"baseUrl": "http://sonarr:8989"})
    with pytest.raises(Conflict):
        await store.create("sonarr", "X", True, {"baseUrl": "http://other:8989"})
    await store.create("radarr", "X", True, {"baseUrl": "http://radarr:7878"})  # other kind: fine


async def test_update_merges_secrets_only_for_the_same_origin(job_db: None) -> None:
    row = await store.create(
        "sonarr", "Main", True, {"baseUrl": "http://sonarr:8989", "apiKey": KEY}
    )
    kept = await store.update(
        row.id, name="Main", enabled=True, config={"baseUrl": "http://sonarr:8989/", "apiKey": None}
    )
    assert secrets.mask(kept.config)["apiKeySet"] is True
    with pytest.raises(ValidationFailed) as moved:
        await store.update(
            row.id, name="Main", enabled=True, config={"baseUrl": "http://attacker.test:8989"}
        )
    assert moved.value.details[0]["loc"] == ["body", "config", "apiKey"]
    entered = await store.update(
        row.id,
        name="Renamed",
        enabled=False,
        config={"baseUrl": "http://nas:8989", "apiKey": "b" * 32},
    )
    assert (entered.name, entered.enabled) == ("Renamed", False)
    cleared = await store.update(
        row.id, name="Renamed", enabled=True, config={"baseUrl": "http://nas:8989", "apiKey": ""}
    )
    assert secrets.mask(cleared.config)["apiKeySet"] is False


async def test_delete_cascades_library_rows(job_db: None, event_log: type[EventLog]) -> None:
    row = await store.create("sonarr", "Main", True, {"baseUrl": "http://sonarr:8989"})
    async with session_scope() as session:
        session.add(
            Series(
                connection_id=row.id,
                arr_id=1,
                title="Invented Show",
                sort_title="invented show",
                path="/media/tv/Invented Show",
                monitored=True,
            )
        )
    log = event_log(events.EventType.CONNECTIONS_CHANGED)
    await store.delete(row.id)
    async with session_scope() as session:
        assert await session.scalar(sa.select(sa.func.count(Series.id))) == 0
    assert log.of(events.EventType.CONNECTIONS_CHANGED)[0]["change"] == "deleted"
    with pytest.raises(NotFound):
        await store.delete(row.id)


async def test_stored_row_with_unknown_field_still_loads(job_db: None) -> None:
    async with session_scope() as session:
        session.add(
            Connection(
                kind="sonarr",
                name="Old",
                config={"base_url": "http://sonarr:8989", "removed_option": True},
            )
        )
        session.add(Connection(kind="retired-kind", name="Gone", config={}))
    assert [r.name for r in await store.list()] == ["Old"]  # unregistered kinds are skipped


async def test_check_redacts_and_closes(job_db: None, sonarr_url: str) -> None:
    config = connections.validate_config("sonarr", {"baseUrl": sonarr_url, "apiKey": "c" * 32})
    result = await connections.check("sonarr", config)
    assert (result.ok, result.message) == (False, "Sonarr rejected the API key")
    client = await store.client(
        (await store.create("sonarr", "S", True, {"baseUrl": sonarr_url})).id
    )
    await client.aclose()
