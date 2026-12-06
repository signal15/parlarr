"""``POST /api/v1/command`` (02-contracts.md section 13.2): Generate, Regenerate, Probe,
LibrarySync, RunTask and CancelJob, e.g. ``{"name": "Generate", "path": "/tv/Show/S01E01.mkv"}``.
"""

from fastapi import APIRouter

from parlarr.api.models import ERROR_RESPONSES
from parlarr.library import commands
from parlarr.library.commands import CommandRequest, CommandResponse

router = APIRouter(tags=["command"], responses=ERROR_RESPONSES)


@router.post("/command", response_model=CommandResponse)
async def run_command(body: CommandRequest) -> CommandResponse:
    """Run one command. ``path`` values are mapped with the path mappings unless already local
    and must lie inside the library roots."""
    return await commands.run(body)
