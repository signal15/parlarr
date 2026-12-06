"""Sonarr and Radarr "Connect → Webhook" payloads (02-contracts.md section 15.1).

Only the fields Parlarr uses are modelled; unknown fields are ignored and every field is
optional, so any event type parses. Field shapes follow the apps' webhook payload classes. Note
that ``deletedFiles`` is a list of files on ``Download`` (upgrades) but a boolean on
``SeriesDelete``/``MovieDelete``.
"""

from typing import Annotated, Any

from pydantic import Field

from parlarr.core.models import CamelModel

# Bounds for every field (SEC-20); the 1 MB body cap limits the total.
type FilePath = Annotated[str, Field(max_length=4096)]
type Text = Annotated[str, Field(max_length=1024)]
MAX_ITEMS = 1000


class WebhookFile(CamelModel):
    id: int | None = None
    path: FilePath | None = None
    relative_path: FilePath | None = None
    size: int | None = None
    media_info: dict[str, Any] | None = Field(None, max_length=100)


class WebhookRenamedFile(WebhookFile):
    previous_path: FilePath | None = None


class WebhookEpisode(CamelModel):
    id: int | None = None
    season_number: int | None = None
    episode_number: int | None = None
    title: Text | None = None


class WebhookSeries(CamelModel):
    id: int | None = None
    title: Text | None = None
    path: FilePath | None = None
    tvdb_id: int | None = None
    imdb_id: Text | None = None


class WebhookMovie(CamelModel):
    id: int | None = None
    title: Text | None = None
    year: int | None = None
    folder_path: FilePath | None = None
    tmdb_id: int | None = None
    imdb_id: Text | None = None


class ArrWebhookPayload(CamelModel):
    event_type: str = Field(max_length=64)
    instance_name: Text | None = None
    application_url: Text | None = None
    is_upgrade: bool = False
    deleted_files: Annotated[list[WebhookFile], Field(max_length=MAX_ITEMS)] | bool | None = None
    delete_reason: Text | None = None

    def deleted_file_list(self) -> list[WebhookFile]:
        return self.deleted_files if isinstance(self.deleted_files, list) else []


class SonarrWebhookPayload(ArrWebhookPayload):
    series: WebhookSeries | None = None
    episodes: list[WebhookEpisode] = Field(default_factory=list, max_length=MAX_ITEMS)
    episode_file: WebhookFile | None = None
    renamed_episode_files: list[WebhookRenamedFile] = Field(
        default_factory=list, max_length=MAX_ITEMS
    )


class RadarrWebhookPayload(ArrWebhookPayload):
    movie: WebhookMovie | None = None
    movie_file: WebhookFile | None = None
    renamed_movie_files: list[WebhookRenamedFile] = Field(
        default_factory=list, max_length=MAX_ITEMS
    )
