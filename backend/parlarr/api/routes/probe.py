"""``GET /api/v1/probe``: tracks, quality-gate verdicts and the source plan of a video
(metadata-only gate; the probe is cached in ``probe_results``)."""

from typing import Annotated

from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.routes.generate import confine
from parlarr.core.errors import BadRequest, NotFound
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.db.session import session_scope
from parlarr.pipeline.models import SourcePlan
from parlarr.pipeline.select import preview_plan
from parlarr.sources.models import ProbeResult, SourceError, TrackVerdict

router = APIRouter(tags=["probe"], responses=ERROR_RESPONSES)


class ProbeResponse(CamelModel):
    probe: ProbeResult
    language: str | None
    verdicts: list[TrackVerdict]
    plan: SourcePlan | None


@router.get("/probe", response_model=ProbeResponse)
async def get_probe(
    video_path: Annotated[str, Query(alias="videoPath")],
    language: str | None = None,
    refresh: bool = False,
) -> ProbeResponse:
    path = confine(video_path)
    if language is not None and get_language(language) is None:
        raise BadRequest(f"unknown language {language!r}")
    try:
        async with session_scope() as session:
            probe, verdicts, plan = await preview_plan(
                str(path), language, session, refresh=refresh
            )
    except SourceError as exc:
        if exc.code == "file_missing":
            raise NotFound(str(exc)) from None
        raise BadRequest(str(exc), code=exc.code) from None
    resolved = plan.language if plan else (verdicts[0].language if verdicts else None)
    return ProbeResponse(probe=probe, language=resolved, verdicts=verdicts, plan=plan)
