"""System → Updates: the result of the last ``update_check`` task (spec section 12)."""

from datetime import datetime

from fastapi import APIRouter

from parlarr import __version__
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.models import CamelModel
from parlarr.jobs.maintenance import updates

router = APIRouter(prefix="/system", tags=["system"], responses=ERROR_RESPONSES)
# Every release with its changelog (git-cliff writes it into the release body, spec section 12).
RELEASES_URL = f"https://github.com/{updates.REPO}/releases"


class UpdateInfo(CamelModel):
    """No release body: the UI links to the release page and never renders release notes.

    ``checked_at`` is the last successful check; a ``latest_version`` of ``None`` after one means
    no release is published. ``last_error`` is set while the most recent attempt
    (``last_attempt_at``) failed."""

    current_version: str
    latest_version: str | None
    update_available: bool
    release_url: str | None  # the latest release, else the releases page (never None)
    changelog_url: str | None
    published_at: datetime | None
    checked_at: datetime | None
    last_attempt_at: datetime | None
    last_error: str | None


@router.get("/updates", response_model=UpdateInfo)
async def get_updates() -> UpdateInfo:
    """Stored result of the last check ("Check now" runs the ``update_check`` task)."""
    state = await updates.load_state()
    return UpdateInfo(
        current_version=__version__,
        latest_version=state.latest_version,
        update_available=updates.is_newer(state.latest_version),
        release_url=state.release_url or RELEASES_URL,
        changelog_url=state.changelog_url,
        published_at=state.published_at,
        checked_at=state.checked_at,
        last_attempt_at=state.last_attempt_at,
        last_error=state.last_error,
    )
