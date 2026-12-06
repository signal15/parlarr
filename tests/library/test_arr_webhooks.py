"""Webhook handling below the HTTP layer: connection matching, path collection, the event
table (02-contracts.md section 15.1)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from parlarr.core.errors import ValidationFailed
from parlarr.integrations.connections import store
from parlarr.integrations.webhooks import RadarrWebhookPayload, SonarrWebhookPayload
from parlarr.library import arr_webhooks

pytestmark = pytest.mark.anyio


async def test_connection_matching(job_db: None) -> None:
    payload = SonarrWebhookPayload(event_type="Download")
    with pytest.raises(ValidationFailed) as none:
        await arr_webhooks.match_connection("sonarr", payload)
    assert none.value.code == "unknown_instance"
    only = await store.create("sonarr", "Main", True, {"baseUrl": "http://sonarr:8989"})
    assert (await arr_webhooks.match_connection("sonarr", payload)).id == only.id
    anime = await store.create("sonarr", "Anime", True, {"baseUrl": "https://nas.lan/sonarr-anime"})
    await store.create("sonarr", "Off", False, {"baseUrl": "http://off:8989"})
    with pytest.raises(ValidationFailed):
        await arr_webhooks.match_connection("sonarr", payload)  # two enabled, no hint
    by_name = payload.model_copy(update={"instance_name": "ANIME"})
    assert (await arr_webhooks.match_connection("sonarr", by_name)).id == anime.id
    by_url = payload.model_copy(update={"application_url": "HTTPS://nas.lan:443/sonarr-anime/"})
    assert (await arr_webhooks.match_connection("sonarr", by_url)).id == anime.id
    off = payload.model_copy(update={"instance_name": "Off"})
    with pytest.raises(ValidationFailed):
        await arr_webhooks.match_connection("sonarr", off)  # disabled connections are ignored
    with pytest.raises(ValidationFailed):
        await arr_webhooks.match_connection("radarr", RadarrWebhookPayload(event_type="Download"))


def test_every_payload_path_is_collected(
    webhook_payload: Callable[[str, str], dict[str, Any]],
) -> None:
    upgrade = SonarrWebhookPayload.model_validate(webhook_payload("sonarr", "Download_upgrade"))
    assert len(arr_webhooks._payload_paths(upgrade)) == 2  # deleted file + new file
    rename = RadarrWebhookPayload.model_validate(webhook_payload("radarr", "Rename"))
    assert len(arr_webhooks._payload_paths(rename)) == 2  # new and previous path
    deleted = SonarrWebhookPayload.model_validate(webhook_payload("sonarr", "SeriesDelete"))
    assert deleted.deleted_files is True and arr_webhooks._payload_paths(deleted) == []


async def test_events_without_a_title_or_file_are_rejected(job_db: None) -> None:
    await store.create("radarr", "Main", True, {"baseUrl": "http://radarr:7878"})
    with pytest.raises(ValidationFailed, match="names no movie"):
        await arr_webhooks.handle("radarr", RadarrWebhookPayload(event_type="Download"))
    no_file = RadarrWebhookPayload(event_type="MovieFileDelete", movie={"id": 1})  # type: ignore[arg-type]
    with pytest.raises(ValidationFailed, match="names no file"):
        await arr_webhooks.handle("radarr", no_file)


def test_handled_event_table() -> None:
    assert arr_webhooks.HANDLED == {
        "sonarr": {
            "Download": "synced",
            "Rename": "renamed",
            "EpisodeFileDelete": "deleted",
            "SeriesDelete": "deleted",
        },
        "radarr": {
            "Download": "synced",
            "Rename": "renamed",
            "MovieFileDelete": "deleted",
            "MovieDelete": "deleted",
        },
    }
