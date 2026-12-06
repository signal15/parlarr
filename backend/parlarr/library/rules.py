"""Auto-generate rules (spec section 7, 02-contracts.md section 12): which files a rule targets,
the ``auto_generate`` job that enqueues them with budget guards, and the ``media.imported``
subscriber that runs the "on import" rules.

A rule targets files that have no output, no active job and no failed last job (``generation``
``none``) and that are not blocklisted; it never regenerates. Jobs are enqueued with
``Priority.LOW`` and ``requested_by=rule``.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Literal, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.base import utcnow
from parlarr.db.models.jobs import Job
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.models.rules import AutoRule
from parlarr.db.session import session_scope
from parlarr.integrations.notifications import format_usd
from parlarr.jobs import costs, queue
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import (
    AutoGeneratePayload,
    GeneratePayload,
    JobStatus,
    JobType,
    Priority,
    RequestedBy,
)
from parlarr.library.estimates import ItemEstimate, estimate_items
from parlarr.library.flags import FileState, GenerationStatus, TitleKind, TitleState, title_states
from parlarr.library.targets import ResolvedTarget, SkippedItem, display_title
from parlarr.pipeline.select import output_refusal
from parlarr.settings.sections.budgets import BudgetsSettings
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

type Trigger = Literal["import", "schedule", "manual"]


class AutoGenerateResult(CamelModel):  # jobs.result of an auto_generate job
    rules: int
    job_ids: list[int]
    skipped: list[SkippedItem]
    deferred: int  # targets left for a later run (run limit or budget left)
    budget_stop: bool  # stopped because the daily or monthly budget left was reached


def _layout(value: str | None) -> LayoutMode | None:
    return cast(LayoutMode, value) if value in ("inline", "column", "both") else None


def _matches(rule: AutoRule, state: TitleState) -> str | None:
    """The language to generate when the title is in the rule's scope, else None."""
    row = state.row
    if state.kind not in rule.kinds:
        return None
    if rule.connection_ids and row.connection_id not in rule.connection_ids:
        return None
    if rule.tags and not {t.casefold() for t in rule.tags} & {t.casefold() for t in row.tags}:
        return None
    if rule.quality_profiles and row.quality_profile not in rule.quality_profiles:
        return None
    if not rule.languages:
        return state.flags.learning_language
    effective = row.language_override or row.original_language
    return next(
        (c for c in rule.languages if c == effective or c in state.flags.audio_languages), None
    )


async def _episodes(session: AsyncSession, file_ids: Sequence[int]) -> dict[int, Episode]:
    """First episode of each file (a multi-episode file is named after its first episode)."""
    found: dict[int, Episode] = {}
    if file_ids:
        for episode in await session.scalars(
            sa.select(Episode)
            .where(Episode.media_file_id.in_(list(file_ids)))
            .order_by(Episode.season_number, Episode.episode_number)
        ):
            found.setdefault(episode.media_file_id or 0, episode)
    return found


def _new_since(file: FileState, since: datetime) -> bool:
    added = file.file.date_added or file.file.synced_at
    return added is not None and added > since


async def rule_targets(
    rule: AutoRule, *, trigger: Trigger, media_file_id: int | None, session: AsyncSession
) -> list[ResolvedTarget]:
    """Targets of a rule (stored or not yet saved, for previews). The import trigger targets
    only the imported file; otherwise ``episode_scope`` picks a series' files: ``all``,
    ``latest_season`` (the series' highest season number with files, whether or not they are
    generated: a fully generated latest season gives no targets, it never walks back into older
    seasons) or ``new_only`` (files imported after the rule was created)."""
    keys: list[tuple[TitleKind, int]]
    if trigger == "import":
        media = await session.get(MediaFile, media_file_id) if media_file_id else None
        if media is None:
            return []
        keys = [("movie", media.movie_id)] if media.movie_id else []
        keys += [("series", media.series_id)] if media.series_id else []
    else:
        keys = []
        for title_kind, model in (("movie", Movie), ("series", Series)):
            if title_kind in rule.kinds:
                query = sa.select(model.id).order_by(model.sort_title, model.id)
                if rule.connection_ids:
                    query = query.where(model.connection_id.in_(rule.connection_ids))
                keys += [(cast(TitleKind, title_kind), i) for i in await session.scalars(query)]
    states = await title_states(keys, session)
    latest = rule.episode_scope == "latest_season" and trigger != "import"
    chosen: list[tuple[TitleState, str, list[FileState]]] = []
    for key in keys:
        state = states.get(key)
        language = _matches(rule, state) if state else None
        if state is None or language is None:
            continue
        files = [
            f for f in state.files if f.generation is GenerationStatus.NONE and not f.blocklisted
        ]
        if trigger == "import":
            files = [f for f in files if f.file.id == media_file_id]
        elif state.kind == "series" and rule.episode_scope == "new_only":
            created = rule.created_at or utcnow()
            files = [f for f in files if _new_since(f, created)]
        chosen.append((state, language, files))
    # latest_season needs the season of every file of the series, generated or not.
    episodes = await _episodes(
        session,
        [
            f.file.id
            for s, _, files in chosen
            if s.kind == "series"
            for f in (s.files if latest else files)
        ],
    )
    targets: list[ResolvedTarget] = []
    for state, language, files in chosen:
        row = state.row
        if state.kind == "series" and latest:
            top = max(
                (episodes[f.file.id].season_number for f in state.files if f.file.id in episodes),
                default=None,
            )
            files = [
                f
                for f in files
                if f.file.id in episodes and episodes[f.file.id].season_number == top
            ]
        for f in files:
            if state.kind == "movie":
                kind: Literal["movie", "episode"] = "movie"
                title_id, name = row.id, display_title("movie", row.title, row.year)
            elif (episode := episodes.get(f.file.id)) is not None:
                kind, title_id = "episode", episode.id
                name = display_title(
                    "episode",
                    row.title,
                    row.year,
                    episode.season_number,
                    episode.episode_number,
                    episode.title,
                )
            else:  # a file no episode points at any more
                continue
            targets.append(
                ResolvedTarget(
                    video_path=f.file.path,
                    media_file_id=f.file.id,
                    title_kind=kind,
                    title_id=title_id,
                    title=name,
                    language=language,
                    layout=_layout(rule.layout) or _layout(row.layout_override),
                )
            )
    return targets


async def evaluate_rule(
    rule_id: int,
    *,
    trigger: Trigger,
    media_file_id: int | None,
    session: AsyncSession,
) -> list[ResolvedTarget]:
    rule = await session.get(AutoRule, rule_id)
    if rule is None:
        raise NotFound(f"rule {rule_id} does not exist")
    return await rule_targets(rule, trigger=trigger, media_file_id=media_file_id, session=session)


async def _rules_for(payload: AutoGeneratePayload, session: AsyncSession) -> list[AutoRule]:
    if payload.rule_id is not None:
        rule = await session.get(AutoRule, payload.rule_id)
        return [rule] if rule is not None else []
    flag = AutoRule.on_import if payload.trigger == "import" else AutoRule.scheduled
    return list(
        await session.scalars(
            sa.select(AutoRule).where(AutoRule.enabled, flag).order_by(AutoRule.id)
        )
    )


async def _headroom(session: AsyncSession) -> float | None:
    """Spending left today and this month under the global caps (None = no cap), less the
    running jobs' reservations, as the runtime budget check counts them, and less the worst-case
    estimate of each queued generate job (it reserves when it reaches translation) and the
    unspent part of that estimate for each running generate job that holds no reservation, so
    runs in a row (one per imported file of a season pack) do not each enqueue against the full
    headroom."""
    summary = await costs.service.summary()
    reserved = costs.to_usd(costs.service.reserved_microusd())
    left = [
        limit - spent - reserved
        for limit, spent in (
            (summary.daily_limit_usd, summary.today_usd),
            (summary.monthly_limit_usd, summary.month_usd),
        )
        if limit is not None
    ]
    if not left:
        return None
    holding = costs.service.reserved_job_ids()
    pending = [
        job
        for job in await session.scalars(
            sa.select(Job).where(
                Job.type == JobType.GENERATE,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.video_path.is_not(None),
            )
        )
        if job.id not in holding and job.video_path is not None
    ]
    estimates = await estimate_items(
        [(cast(str, job.video_path), job.language) for job in pending], session
    )
    # A running job without a reservation (after its last translate batch, or once its spending
    # reached the reservation) has its spending in the summary already: count only the rest of
    # its worst case. Job.cost_microusd is the sum of the job's usage-ledger rows.
    queued = sum(
        max(
            0.0,
            (_worst_case(estimate) or 0)
            - (costs.to_usd(job.cost_microusd) if job.status == JobStatus.RUNNING else 0),
        )
        for job, estimate in zip(pending, estimates, strict=True)
    )
    return min(left) - queued


def _worst_case(estimate: ItemEstimate) -> float | None:
    """The cost the budget guards compare with the caps: the estimate's upper bound. The runtime
    gate (``translate.cost.estimate_remaining_microusd`` before each translate batch) uses the
    same token model, but on the cue count and characters per cue the job actually read, which
    the pre-check can only estimate; the upper bound keeps a rule from enqueueing a job that the
    caps pause as soon as it reaches translation."""
    return estimate.high_usd


def _guard(rule: AutoRule, estimate: ItemEstimate, budgets: BudgetsSettings) -> str | None:
    """Why this target is skipped (None = go)."""
    cost, worst = estimate.cost_usd, _worst_case(estimate)
    per_item, job_limit = rule.max_cost_usd_per_item, budgets.job_limit_usd
    if cost is None and budgets.pause_on_unknown_price:
        # The job would pause with price_unknown at its first budget check and wait for a user.
        return "unknown price, jobs with an unknown price pause (budgets)"
    if per_item is not None and cost is None:
        return "unknown price, the rule has a per-item cost limit"
    if per_item is not None and cost is not None and cost > per_item:
        return (
            f"estimate {format_usd(cost)} is above the rule's limit of "
            f"{format_usd(per_item)} per item"
        )
    if job_limit is not None and worst is not None and worst > job_limit:
        return (
            f"estimate of up to {format_usd(worst)} is above the per-job budget of "
            f"{format_usd(job_limit)}"
        )
    return None


async def run(payload: AutoGeneratePayload, ctx: JobContext) -> AutoGenerateResult:
    """Run the rules of an ``auto_generate`` job. Per rule: skip targets whose estimate is above
    ``max_cost_usd_per_item``, whose worst case is above the per-job budget or whose price is
    unknown while ``pause_on_unknown_price`` is on; stop when a worst case exceeds the
    daily/monthly budget left (less the queued generate jobs) and after ``max_items_per_run``
    new jobs.
    Checkpoints before each rule and each enqueue, so a cancel or pause stops the run there (jobs
    enqueued so far stay)."""
    budgets = get_service().get_cached(BudgetsSettings)
    job_ids: list[int] = []
    skipped: list[SkippedItem] = []
    async with session_scope() as session:
        headroom = await _headroom(session)
        rules = await _rules_for(payload, session)
        plans = []
        for rule in rules:
            await ctx.checkpoint()
            found = await rule_targets(
                rule, trigger=payload.trigger, media_file_id=payload.media_file_id, session=session
            )
            estimates = await estimate_items([(t.video_path, t.language) for t in found], session)
            plans.append((rule, list(zip(found, estimates, strict=True))))
            rule.last_run_at = utcnow()
    deferred = 0
    budget_stop = False
    total, done = sum(len(items) for _, items in plans), 0
    for rule, items in plans:
        await ctx.checkpoint()
        created = 0
        for n, (target, estimate) in enumerate(items):
            await ctx.checkpoint()
            ctx.progress(
                stage="auto_generate",
                stage_progress=done / total,
                overall=done / total,
                message=rule.name,
                done=done,
                total=total,
            )
            done += 1
            cost = _worst_case(estimate)
            if budget_stop or created >= rule.max_items_per_run:
                deferred += len(items) - n
                break
            reason = _guard(rule, estimate, budgets)
            if reason is not None:
                skipped.append(SkippedItem(video_path=target.video_path, reason=reason))
                continue
            if headroom is not None and cost is not None and cost > headroom:
                budget_stop = True
                deferred += len(items) - n
                break
            generate = GeneratePayload(
                video_path=target.video_path,
                language=target.language,
                layout=target.layout,
                title_kind=target.title_kind,
                title_id=target.title_id,
                rule_id=rule.id,
            )
            if (refusal := await output_refusal(generate)) is not None:
                skipped.append(SkippedItem(video_path=target.video_path, reason=refusal))
                continue
            ref = await queue.enqueue_generate(
                generate,
                title=target.title,
                requested_by=RequestedBy.RULE,
                priority=Priority.LOW,
                respect_blocklist=True,
            )
            if ref is None:
                skipped.append(SkippedItem(video_path=target.video_path, reason="blocklisted"))
            elif ref.created:
                created += 1
                job_ids.append(ref.id)
                if headroom is not None and cost is not None:
                    headroom -= cost
        log.info("rule %r enqueued %d job(s)", rule.name, created)
    return AutoGenerateResult(
        rules=len(plans),
        job_ids=job_ids,
        skipped=skipped,
        deferred=deferred,
        budget_stop=budget_stop,
    )


async def enqueue_run(
    rule_id: int | None, trigger: Trigger, media_file_id: int | None = None
) -> queue.JobRef:
    """Enqueue an ``auto_generate`` job (one active run per rule or imported file)."""
    # Priorities of 01-architecture.md section 4.9: webhooks LOW, a single UI action HIGH.
    if trigger == "import":
        key, title = f"auto_generate:import:{media_file_id}", "Auto-generate: imported file"
        by, priority = RequestedBy.WEBHOOK, Priority.LOW
    else:
        key, title = f"auto_generate:rule:{rule_id}", "Auto-generate rule"
        by, priority = RequestedBy.UI, Priority.HIGH
    return await queue.enqueue(
        JobType.AUTO_GENERATE,
        AutoGeneratePayload(trigger=trigger, rule_id=rule_id, media_file_id=media_file_id),
        title=title,
        requested_by=by,
        priority=priority,
        dedupe_key=key,
    )


async def _on_imported(event: events.Event) -> None:
    async with session_scope() as session:
        any_rule = await session.scalar(
            sa.select(AutoRule.id).where(AutoRule.enabled, AutoRule.on_import).limit(1)
        )
    if any_rule is not None:
        await enqueue_run(None, "import", int(event.data["mediaFileId"]))


def start() -> list[Callable[[], None]]:
    """Run the "on import" rules for each ``media.imported``; returns the unsubscribe function."""
    return [events.bus.on(events.EventType.MEDIA_IMPORTED, _on_imported)]
