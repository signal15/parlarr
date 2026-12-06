"""Sonarr and Radarr webhooks (02-contracts.md section 15.1, owner PR-12).

``POST /api/v1/webhook/sonarr?apikey=<key>`` and ``/radarr``; the paste-ready URL comes from
``GET /api/v1/connections/{id}/webhook``. Bodies over 1 MB are refused (413) by the app's body
limit before they are parsed.
"""

from fastapi import APIRouter

from parlarr.api.models import ERROR_RESPONSES
from parlarr.integrations.webhooks import RadarrWebhookPayload, SonarrWebhookPayload
from parlarr.library import arr_webhooks
from parlarr.library.arr_webhooks import WebhookResult

router = APIRouter(
    prefix="/webhook", tags=["webhooks"], responses={**ERROR_RESPONSES, 413: {}, 502: {}}
)


@router.post("/sonarr", response_model=WebhookResult)
async def sonarr_webhook(body: SonarrWebhookPayload) -> WebhookResult:
    """Test, Download (import/upgrade), Rename, EpisodeFileDelete and SeriesDelete; other
    events answer ``accepted=false``."""
    return await arr_webhooks.handle("sonarr", body)


@router.post("/radarr", response_model=WebhookResult)
async def radarr_webhook(body: RadarrWebhookPayload) -> WebhookResult:
    """Test, Download (import/upgrade), Rename, MovieFileDelete and MovieDelete; other events
    answer ``accepted=false``."""
    return await arr_webhooks.handle("radarr", body)
