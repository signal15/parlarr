"""Auto-generate rules (02-contracts.md section 13.1, owner PR-17): CRUD, preview and run now."""

from datetime import datetime
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Response
from pydantic import Field, StringConstraints, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import NotFound
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel, Id
from parlarr.db.base import utcnow
from parlarr.db.models.rules import AutoRule
from parlarr.db.session import session_scope
from parlarr.jobs.queue import JobRef
from parlarr.library import rules
from parlarr.library.estimates import estimate_items, total
from parlarr.library.targets import ResolvedTarget
from parlarr.settings.sections.output_style import LayoutMode

router = APIRouter(prefix="/rules", tags=["rules"], responses=ERROR_RESPONSES)

PREVIEW_LIMIT = 100  # targets listed in a preview (total_matches counts all)
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class RuleCreate(CamelModel):
    name: Label
    enabled: bool = True
    on_import: bool = True
    scheduled: bool = False
    kinds: list[Literal["movie", "series"]] = Field(min_length=1, max_length=2)
    connection_ids: list[Id] = Field(default_factory=list, max_length=100)
    languages: list[str] = Field(default_factory=list, max_length=50)
    tags: list[Label] = Field(default_factory=list, max_length=100)
    quality_profiles: list[Label] = Field(default_factory=list, max_length=100)
    episode_scope: Literal["all", "latest_season", "new_only"] = "new_only"
    layout: LayoutMode | None = None
    max_cost_usd_per_item: float | None = Field(None, ge=0)
    max_items_per_run: int = Field(20, ge=1, le=1000)

    @field_validator("languages")
    @classmethod
    def _languages(cls, values: list[str]) -> list[str]:
        codes = []
        for value in values:
            language = get_language(value)
            if language is None:
                raise ValueError(f"unknown language {value!r}")
            codes.append(language.code)
        return list(dict.fromkeys(codes))

    @field_validator("kinds")
    @classmethod
    def _kinds(cls, values: list[Literal["movie", "series"]]) -> list[Literal["movie", "series"]]:
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def _trigger(self) -> RuleCreate:
        if not (self.on_import or self.scheduled):
            raise ValueError("choose at least one trigger: on import or scheduled")
        return self


class RuleResource(RuleCreate):
    id: int
    created_at: datetime
    updated_at: datetime
    last_run_at: datetime | None


class RulePreview(CamelModel):
    matches: list[ResolvedTarget]  # the first PREVIEW_LIMIT targets
    total_matches: int
    estimated_cost_usd: float | None  # all matches; None when a price is unknown


def _resource(rule: AutoRule) -> RuleResource:
    return RuleResource.model_validate(rule, from_attributes=True)


async def _get(session: AsyncSession, id: int) -> AutoRule:
    rule = await session.get(AutoRule, id)
    if rule is None:
        raise NotFound(f"rule {id} does not exist")
    return rule


@router.get("", response_model=list[RuleResource])
async def list_rules() -> list[RuleResource]:
    async with session_scope() as session:
        found = await session.scalars(sa.select(AutoRule).order_by(AutoRule.name, AutoRule.id))
        return [_resource(rule) for rule in found]


@router.post("", response_model=RuleResource)
async def create_rule(body: RuleCreate) -> RuleResource:
    async with session_scope() as session:
        rule = AutoRule(**body.model_dump(by_alias=False))
        session.add(rule)
        await session.flush()
        return _resource(rule)


@router.post("/preview", response_model=RulePreview)
async def preview_rule(body: RuleCreate) -> RulePreview:
    """What a manual run of this rule would target now (nothing is enqueued and nothing is
    saved; "new episodes only" counts files imported from now on, so it previews none)."""
    rule = AutoRule(**body.model_dump(by_alias=False), created_at=utcnow())
    async with session_scope() as session:
        found = await rules.rule_targets(
            rule, trigger="manual", media_file_id=None, session=session
        )
        estimates = await estimate_items([(t.video_path, t.language) for t in found], session)
    return RulePreview(
        matches=found[:PREVIEW_LIMIT],
        total_matches=len(found),
        estimated_cost_usd=total(estimates).cost_usd,
    )


@router.get("/{id:int}", response_model=RuleResource)
async def get_rule(id: int) -> RuleResource:
    async with session_scope() as session:
        return _resource(await _get(session, id))


@router.put("/{id:int}", response_model=RuleResource)
async def update_rule(id: int, body: RuleCreate) -> RuleResource:
    async with session_scope() as session:
        rule = await _get(session, id)
        for name, value in body.model_dump(by_alias=False).items():
            setattr(rule, name, value)
        rule.updated_at = utcnow()
        await session.flush()
        return _resource(rule)


@router.delete("/{id:int}", status_code=204)
async def delete_rule(id: int) -> Response:
    async with session_scope() as session:
        await session.delete(await _get(session, id))
    return Response(status_code=204)


@router.post("/{id:int}/run", response_model=JobRef)
async def run_rule(id: int) -> JobRef:
    """Enqueue an ``auto_generate`` job for this rule now (enabled or not, whatever its
    triggers)."""
    async with session_scope() as session:
        await _get(session, id)
    return await rules.enqueue_run(id, "manual")
