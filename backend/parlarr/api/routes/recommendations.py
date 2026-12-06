"""Recommendations (02-contracts.md section 13.1, owner PR-17): the ranked list the
``recommendations_refresh`` task stores, with live flags."""

from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.api.routes.activity import PagingDep, paged
from parlarr.core.errors import ValidationFailed
from parlarr.core.languages import get_language
from parlarr.core.models import MAX_ID
from parlarr.db.models.library import Movie, Series
from parlarr.db.models.rules import RecommendationRow
from parlarr.db.session import session_scope
from parlarr.library.recommend import Recommendation, resources

router = APIRouter(tags=["recommendations"], responses=ERROR_RESPONSES)

SORT_KEYS = {"score": RecommendationRow.score}


@router.get("/recommendations", response_model=Page[Recommendation])
async def get_recommendations(
    paging: PagingDep,
    language: Annotated[str | None, Query(max_length=64)] = None,
    kind: Literal["movie", "series"] | None = None,
    min_score: Annotated[float | None, Query(alias="minScore", ge=0, le=100)] = None,
    connection_id: Annotated[int | None, Query(alias="connectionId", ge=1, le=MAX_ID)] = None,
) -> Page[Recommendation]:
    """Best score first; rows whose title is gone are left out."""
    movies = sa.select(Movie.id)
    series = sa.select(Series.id)
    if connection_id is not None:
        movies = movies.where(Movie.connection_id == connection_id)
        series = series.where(Series.connection_id == connection_id)
    query = sa.select(RecommendationRow).where(
        sa.or_(
            sa.and_(
                RecommendationRow.title_kind == "movie", RecommendationRow.title_id.in_(movies)
            ),
            sa.and_(
                RecommendationRow.title_kind == "series", RecommendationRow.title_id.in_(series)
            ),
        )
    )
    if language:
        found = get_language(language)
        if found is None:
            raise ValidationFailed(
                f"unknown language {language!r}",
                details=[
                    {"loc": ["query", "language"], "msg": "unknown language", "type": "value"}
                ],
            )
        query = query.where(RecommendationRow.language == found.code)
    if kind is not None:
        query = query.where(RecommendationRow.title_kind == kind)
    if min_score is not None:
        query = query.where(RecommendationRow.score >= min_score)
    total, rows = await paged(
        query,
        paging,
        SORT_KEYS,
        [RecommendationRow.score.desc(), RecommendationRow.id.asc()],
        RecommendationRow.id.asc(),
    )
    async with session_scope() as session:
        records = await resources(rows, session)
    return Page[Recommendation](
        page=paging.page, page_size=paging.page_size, total_records=total, records=records
    )
