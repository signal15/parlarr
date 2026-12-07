"""Auto-generate rules: scope, triggers and budget guards (02-contracts.md section 12)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.core import events
from parlarr.core.errors import NotFound
from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.models.rules import AutoRule
from parlarr.db.session import session_scope
from parlarr.integrations.notifications import format_usd
from parlarr.jobs import costs, registry, workers
from parlarr.jobs.context import JobCancelled
from parlarr.jobs.payloads import AutoGeneratePayload, JobStatus, JobType
from parlarr.library import jobs as library_jobs
from parlarr.library import rules
from parlarr.library.estimates import estimate_items
from parlarr.library.rules import AutoGenerateResult, evaluate_rule
from parlarr.library.sync import LibrarySync
from parlarr.translate.base import TokenUsage
from tests.mocks.arr_library import SEEDED, ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.jobs import JobRunner, StubContext, put_settings, wait_status, wait_until
from tests.plugins.recommendations import Library, add_output

pytestmark = pytest.mark.anyio

CREATED = datetime(2026, 1, 10, tzinfo=UTC)
BEFORE, AFTER = CREATED - timedelta(days=3), CREATED + timedelta(days=3)


async def make_rule(**fields: Any) -> AutoRule:
    values: dict[str, Any] = {
        "name": "Invented rule",
        "enabled": True,
        "on_import": False,
        "scheduled": True,
        "kinds": ["movie", "series"],
        "episode_scope": "all",
        "created_at": CREATED,
    }
    values.update(fields)
    async with session_scope() as session:
        rule = AutoRule(**values)
        session.add(rule)
    return rule


async def targets(
    rule: AutoRule, trigger: str = "manual", media_file_id: int | None = None
) -> list[str]:
    async with session_scope() as session:
        found = await evaluate_rule(
            rule.id,
            trigger=trigger,
            media_file_id=media_file_id,
            session=session,  # type: ignore[arg-type]
        )
    return [t.title for t in found]


async def run(payload: AutoGeneratePayload, ctx: StubContext | None = None) -> AutoGenerateResult:
    return await rules.run(payload, ctx or StubContext())  # type: ignore[arg-type]


async def generate_jobs() -> list[Job]:
    async with session_scope() as session:
        query = sa.select(Job).where(Job.type == JobType.GENERATE).order_by(Job.id)
        return list(await session.scalars(query))


@pytest.fixture
async def imports(library: Library, job_runner: JobRunner) -> AsyncIterator[None]:
    """The import subscriber and the auto_generate handler, with worker lanes running."""
    registry.register(JobType.AUTO_GENERATE, library_jobs.run_auto_generate)
    stop = rules.start()
    yield
    for unsubscribe in stop:
        unsubscribe()


async def import_file(series_id: int, media_file_id: int, path: str, connection_id: int) -> Job:
    events.bus.publish(
        events.EventType.MEDIA_IMPORTED,
        events.MediaImported(
            connection_id=connection_id,
            media_file_id=media_file_id,
            video_path=path,
            title_kind="episode",
            title_id=series_id,
            is_upgrade=False,
        ),
    )

    async def enqueued() -> bool:
        async with session_scope() as session:
            return bool(
                await session.scalar(sa.select(Job.id).where(Job.type == JobType.AUTO_GENERATE))
            )

    await wait_until(enqueued)
    async with session_scope() as session:
        job = await session.scalar(sa.select(Job).where(Job.type == JobType.AUTO_GENERATE))
    assert job
    return await wait_status(job.id, "completed", "failed")


async def test_acceptance4_import_rule_enqueues_a_low_job_for_a_matching_tag(
    library: Library, imports: None
) -> None:
    """Acceptance 4 (trigger): "on import, language fr, tag learn, new episodes only"."""
    rule = await make_rule(
        name="French imports",
        on_import=True,
        scheduled=False,
        languages=["fr"],
        tags=["learn"],
        episode_scope="new_only",
    )
    series, files = await library.series(
        "Invented Show", [(1, 1, BEFORE), (1, 2, AFTER)], tags=["Learn"]
    )
    old = files[(1, 1)]  # imported before the rule existed: the import trigger still targets it
    job = await import_file(series, old.id, old.path, library.sonarr_id)
    assert job.status == "completed", job.error_message
    assert job.payload["trigger"] == "import" and job.requested_by == "webhook"
    [generate] = await generate_jobs()
    assert (generate.priority, generate.requested_by, generate.language) == (-10, "rule", "fr")
    assert (generate.video_path, generate.payload["rule_id"]) == (old.path, rule.id)
    assert generate.title == "Invented Show S01E01 · Invented episode 1"


async def test_acceptance4_import_rule_ignores_a_non_matching_tag(
    library: Library, imports: None
) -> None:
    await make_rule(on_import=True, scheduled=False, languages=["fr"], tags=["learn"])
    series, files = await library.series("Invented Show", [(1, 1, AFTER)], tags=["other"])
    job = await import_file(series, files[(1, 1)].id, files[(1, 1)].path, library.sonarr_id)
    assert job.status == "completed" and job.result == {
        "rules": 1,
        "job_ids": [],
        "skipped": [],
        "deferred": 0,
        "budget_stop": False,
    }
    assert await generate_jobs() == []


async def test_import_without_on_import_rules_enqueues_nothing(
    library: Library, imports: None
) -> None:
    await make_rule(on_import=False, scheduled=True)
    await make_rule(on_import=True, enabled=False)
    series, files = await library.series("Invented Show", [(1, 1, AFTER)])
    events.bus.publish(
        events.EventType.MEDIA_IMPORTED,
        events.MediaImported(
            connection_id=library.sonarr_id,
            media_file_id=files[(1, 1)].id,
            video_path=files[(1, 1)].path,
            title_kind="episode",
            title_id=series,
            is_upgrade=False,
        ),
    )
    await wait_until(lambda: _no_handlers_running())
    async with session_scope() as session:
        assert await session.scalar(sa.select(sa.func.count(Job.id))) == 0


async def _no_handlers_running() -> bool:
    return not events.bus._tasks


async def test_acceptance4_run_stops_at_max_items_per_run(library: Library) -> None:
    for n in range(5):
        await library.movie(f"Invented Film {n}")
    rule = await make_rule(max_items_per_run=2)
    result = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(result.job_ids), result.deferred, result.budget_stop) == (2, 3, False)
    assert [j.title for j in await generate_jobs()] == [
        "Invented Film 0 (2021)",
        "Invented Film 1 (2021)",
    ]
    again = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert len(again.job_ids) == 2  # queued files are no longer targets
    async with session_scope() as session:
        stored = await session.get(AutoRule, rule.id)
        assert stored and stored.last_run_at is not None


async def test_cancel_stops_the_run_at_the_next_checkpoint(library: Library) -> None:
    for n in range(5):
        await library.movie(f"Invented Film {n}")
    rule = await make_rule()
    # Checkpoints: planning the rule (1), starting its enqueues (2), before each item (3...).
    ctx = StubContext(cancel_at=5)
    with pytest.raises(JobCancelled):
        await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id), ctx)
    assert len(await generate_jobs()) == 2 and ctx.stages == ["auto_generate"] * 2


async def test_acceptance4_run_skips_items_above_max_cost_per_item(library: Library) -> None:
    await library.movie("Invented Short", runtime_ms=600_000)  # 10 minutes
    await library.movie("Invented Long", runtime_ms=12_000_000)  # 200 minutes
    async with session_scope() as session:
        rule = await make_rule()
        preview = await evaluate_rule(
            rule.id, trigger="manual", media_file_id=None, session=session
        )
        costs = [
            e.cost_usd or 0
            for e in await estimate_items([(t.video_path, "fr") for t in preview], session)
        ]
    limit = (min(costs) + max(costs)) / 2
    async with session_scope() as session:
        stored = await session.get(AutoRule, rule.id)
        assert stored
        stored.max_cost_usd_per_item = limit
    result = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert [j.title for j in await generate_jobs()] == ["Invented Short (2021)"]
    [skipped] = result.skipped
    assert skipped.reason.endswith(f"above the rule's limit of {format_usd(limit)} per item")


async def test_unknown_price_with_a_per_item_limit_is_skipped(library: Library) -> None:
    await library.movie("Invented Film")
    await put_settings(
        "translation", models={"translation": {"provider": "anthropic", "model": "invented-model"}}
    )
    await put_settings("budgets", pauseOnUnknownPrice=False)
    rule = await make_rule(max_cost_usd_per_item=5.0)
    result = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert result.job_ids == [] and "unknown price" in result.skipped[0].reason
    unlimited = await make_rule(name="No limit")
    assert (
        len((await run(AutoGeneratePayload(trigger="manual", rule_id=unlimited.id))).job_ids) == 1
    )


async def test_unknown_price_is_skipped_while_such_jobs_pause(library: Library) -> None:
    """With pause_on_unknown_price on, a job without a price entry pauses at its first budget
    check and waits for a user, so the rule does not enqueue it."""
    await library.movie("Invented Film")
    await put_settings(
        "translation", models={"translation": {"provider": "anthropic", "model": "invented-model"}}
    )
    rule = await make_rule()
    skipped = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert skipped.job_ids == [] and "jobs with an unknown price pause" in skipped.skipped[0].reason
    await put_settings("budgets", pauseOnUnknownPrice=False)
    enqueued = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(enqueued.job_ids), enqueued.skipped) == (1, [])


async def test_lesson10_a_local_server_model_is_not_skipped(
    library: Library, fake_dns: Callable[[dict[str, list[str]]], None]
) -> None:
    """Issue #10: a model on an OpenAI-compatible server in the local network (here a compose
    service name) costs nothing, so neither the unknown-price pause nor a per-item limit skips
    its files; the same model behind a public host still has an unknown price."""
    # localhost: the PostgreSQL test database is reached by that name.
    fake_dns(
        {"ollama": ["172.18.0.3"], "llm.invented.example": ["8.8.8.8"], "localhost": ["127.0.0.1"]}
    )
    await library.movie("Invented Film")
    local = {"provider": "openai_compatible", "model": "invented-local"}
    await put_settings(
        "translation",
        openaiCompatible={"baseUrl": "https://llm.invented.example/v1"},
        models={"translation": local},
    )
    rule = await make_rule(max_cost_usd_per_item=0.5)
    skipped = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert skipped.job_ids == [] and "unknown price" in skipped.skipped[0].reason
    await put_settings(
        "translation",
        openaiCompatible={"baseUrl": "http://ollama:11434/v1"},
        models={"translation": local},
    )
    enqueued = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(enqueued.job_ids), enqueued.skipped) == (1, [])


async def test_global_caps_guard_the_run(library: Library) -> None:
    await library.movie("Invented One")
    await library.movie("Invented Two")
    rule = await make_rule()
    await put_settings("budgets", jobLimitUsd=0.0001)
    result = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    # Issue #131: the sub-cent budget read "$0.00" before.
    assert result.job_ids == [] and result.skipped[0].reason.endswith("per-job budget of $0.0001")
    await put_settings("budgets", jobLimitUsd=None, dailyLimitUsd=0.0001)
    stopped = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (stopped.job_ids, stopped.budget_stop, stopped.deferred) == ([], True, 2)


async def test_worst_case_estimate_defers_at_the_daily_cap(library: Library) -> None:
    """The pre-check compares the estimate's upper bound with the budget left (less the running
    jobs' reservations), so it defers an item the runtime translate gate could pause at once."""
    await library.movie("Invented Film")
    rule = await make_rule()
    async with session_scope() as session:
        [target] = await evaluate_rule(
            rule.id, trigger="manual", media_file_id=None, session=session
        )
        [estimate] = await estimate_items([(target.video_path, "fr")], session)
    assert estimate.cost_usd and estimate.high_usd and estimate.high_usd > estimate.cost_usd
    await put_settings("budgets", dailyLimitUsd=(estimate.cost_usd + estimate.high_usd) / 2)
    deferred = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (deferred.job_ids, deferred.budget_stop, deferred.deferred) == ([], True, 1)

    await put_settings("budgets", dailyLimitUsd=estimate.high_usd * 2)
    running = 990_001  # a running job holding a reservation that leaves too little headroom
    decision = await costs.service.check(
        job_id=running, estimate_microusd=costs.to_microusd(estimate.high_usd * 1.5), reserve=True
    )
    assert decision.allowed
    try:
        held = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
        assert (held.job_ids, held.budget_stop) == ([], True)
    finally:
        costs.service.release(running)
    enqueued = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(enqueued.job_ids), enqueued.budget_stop) == (1, False)


async def test_queued_generate_jobs_count_against_the_headroom(library: Library) -> None:
    """Each run (one per imported file) starts from the budget left less the worst case of the
    generate jobs already queued, so a cap with room for one item gets one job, not one per run."""
    await library.movie("Invented One")
    await library.movie("Invented Two")
    rule = await make_rule(max_items_per_run=1)
    async with session_scope() as session:
        found = await evaluate_rule(rule.id, trigger="manual", media_file_id=None, session=session)
        estimates = await estimate_items([(t.video_path, "fr") for t in found], session)
    worst = max(e.high_usd or 0 for e in estimates)
    await put_settings("budgets", dailyLimitUsd=worst * 1.2)
    first = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(first.job_ids), first.deferred) == (1, 1)
    second = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (second.job_ids, second.budget_stop, second.deferred) == ([], True, 1)
    await put_settings("budgets", dailyLimitUsd=worst * 2.5)
    third = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(third.job_ids), third.budget_stop) == (1, False)


async def test_a_running_job_counts_only_its_unspent_worst_case(library: Library) -> None:
    """A running generate job without a reservation (after its last translate batch, or once its
    spending reached the reservation) has its spending in the cost summary already, so the
    headroom counts only the rest of its worst case, not the full estimate a second time."""
    await library.movie("Invented One")
    await library.movie("Invented Two")
    rule = await make_rule(max_items_per_run=1)
    async with session_scope() as session:
        found = await evaluate_rule(rule.id, trigger="manual", media_file_id=None, session=session)
        estimates = await estimate_items([(t.video_path, "fr") for t in found], session)
    worst = max(e.high_usd or 0 for e in estimates)
    await put_settings("budgets", dailyLimitUsd=worst * 2.5)
    first = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    [job_id] = first.job_ids
    async with session_scope() as session:
        await session.execute(
            sa.update(Job).where(Job.id == job_id).values(status=JobStatus.RUNNING)
        )
    await costs.service.record(
        costs.UsageEntry(
            job_id=job_id,
            task="translation",
            provider="anthropic",
            model="invented-model",
            usage=TokenUsage(input_tokens=1000, output_tokens=200),
            cost_microusd=costs.to_microusd(worst * 0.9),
        )
    )
    assert job_id not in costs.service.reserved_job_ids()
    # Left: 2.5w - 0.9w spent - (w - 0.9w) unspent worst case = 1.5w, room for the second item.
    second = await run(AutoGeneratePayload(trigger="manual", rule_id=rule.id))
    assert (len(second.job_ids), second.budget_stop) == (1, False)


async def test_episode_scopes(library: Library) -> None:
    _, files = await library.series(
        "Invented Show", [(1, 1, BEFORE), (1, 2, BEFORE), (2, 1, BEFORE), (2, 2, AFTER)]
    )
    everything = await make_rule(episode_scope="all", kinds=["series"])
    latest = await make_rule(episode_scope="latest_season", kinds=["series"])
    new = await make_rule(episode_scope="new_only", kinds=["series"])

    def codes(titles: list[str]) -> list[str]:
        return [t.split(" · ")[0][-6:] for t in titles]

    assert codes(await targets(everything)) == ["S01E01", "S01E02", "S02E01", "S02E02"]
    assert codes(await targets(latest)) == ["S02E01", "S02E02"]
    assert codes(await targets(new)) == ["S02E02"]
    # The latest season is the series' highest season, generated or not: once it is done the
    # rule has nothing left to do and never walks back into season 1.
    await add_output(Path(files[(2, 1)].path))
    assert codes(await targets(latest)) == ["S02E02"]
    await add_output(Path(files[(2, 2)].path))
    assert codes(await targets(latest)) == []
    assert codes(await targets(everything)) == ["S01E01", "S01E02"]


async def test_latest_season_ignores_older_seasons_when_the_latest_is_generated(
    library: Library,
) -> None:
    """Release audit case: S03E01 generated and S02E01 not must not target S02E01."""
    _, files = await library.series("Invented Saga", [(2, 1, BEFORE), (3, 1, BEFORE)])
    await add_output(Path(files[(3, 1)].path))
    latest = await make_rule(episode_scope="latest_season", kinds=["series"])
    assert await targets(latest) == []
    result = await run(AutoGeneratePayload(trigger="manual", rule_id=latest.id))
    assert result.job_ids == [] and await generate_jobs() == []


async def test_new_only_rule_targets_a_file_imported_after_it(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    sonarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    """Live: a mock Sonarr import stamped with the current time is the only target of a "new
    episodes only" rule created before it; the seeded files predate the rule."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await LibrarySync().sync(None, full=False)
    rule_body = {
        "name": "Invented new episodes",
        "kinds": ["series"],
        "languages": ["French"],
        "onImport": False,
        "scheduled": True,
        "episodeScope": "new_only",
        "maxItemsPerRun": 5,
    }
    async with make_client(app, api_key=setup_done.api_key) as http:
        created = await http.post("/api/v1/rules", json=rule_body)
        assert created.status_code == 200, created.text
        rule_id = created.json()["id"]

        async def run_rule() -> list[int]:
            response = await http.post(f"/api/v1/rules/{rule_id}/run")
            assert response.status_code == 200, response.text
            job = await wait_status(response.json()["id"], "completed", "failed")
            assert job.status == "completed" and job.result, job.error_message
            return list(job.result["job_ids"])

        assert await run_rule() == []  # every seeded file was added before the rule

        new_file = arr_library.add_episode_file(1, 1, 3, title="Le Marché")
        assert new_file.date_added != SEEDED
        added = datetime.fromisoformat(new_file.date_added)
        assert abs(datetime.now(UTC) - added) < timedelta(minutes=1)
        await LibrarySync().sync(None, full=False)
        [job_id] = await run_rule()
    await workers.stop()
    async with session_scope() as session:
        job = await session.get(Job, job_id)
    assert job and job.video_path and job.video_path.endswith("S01E03 - Le Marché.mkv")
    assert job.requested_by == "rule"


async def test_scope_filters(library: Library) -> None:
    await library.movie("Invented Tagged", tags=["learn"], quality_profile="Ultra-HD")
    await library.movie("Invented Untagged")
    await library.movie("Invented Spanish Dub", language="en", audio=["en", "es"])
    await library.movie("Invented English", language="en", audio=["en"])
    _, generated = await library.movie("Invented Generated")
    _, blocked = await library.movie("Invented Blocked")
    assert generated and blocked
    await add_output(Path(generated.path))
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=blocked.path, language=None, reason="invented"))
    await library.series("Invented Show", [(1, 1, BEFORE)])

    async def titles(**fields: Any) -> list[str]:
        return sorted(await targets(await make_rule(**fields)))

    assert await titles(kinds=["movie"]) == [
        "Invented Spanish Dub (2021)",
        "Invented Tagged (2021)",
        "Invented Untagged (2021)",
    ]
    assert await titles(kinds=["movie"], tags=["LEARN"]) == ["Invented Tagged (2021)"]
    assert await titles(kinds=["movie"], quality_profiles=["Ultra-HD"]) == [
        "Invented Tagged (2021)"
    ]
    assert await titles(languages=["es"]) == ["Invented Spanish Dub (2021)"]
    assert await titles(connection_ids=[library.sonarr_id]) == [
        "Invented Show S01E01 · Invented episode 1"
    ]
    assert await titles(kinds=["movie"], connection_ids=[library.sonarr_id]) == []


async def test_targets_carry_language_and_layout(library: Library) -> None:
    await library.movie("Invented Film")
    rule = await make_rule(layout="column")
    async with session_scope() as session:
        [target] = await evaluate_rule(
            rule.id, trigger="manual", media_file_id=None, session=session
        )
    assert (target.language, target.layout, target.title_kind) == ("fr", "column", "movie")


async def test_scheduled_run_uses_enabled_scheduled_rules(library: Library) -> None:
    await library.movie("Invented Film")
    await make_rule(name="Import only", on_import=True, scheduled=False)
    await make_rule(name="Disabled", enabled=False)
    scheduled = await make_rule(name="Nightly")
    result = await run(AutoGeneratePayload(trigger="schedule"))
    assert result.rules == 1 and len(result.job_ids) == 1
    [job] = await generate_jobs()
    assert job.payload["rule_id"] == scheduled.id


async def test_evaluate_unknown_rule(library: Library) -> None:
    async with session_scope() as session:
        with pytest.raises(NotFound):
            await evaluate_rule(999, trigger="manual", media_file_id=None, session=session)
        assert (
            await rules.rule_targets(
                AutoRule(kinds=["movie"]), trigger="import", media_file_id=999, session=session
            )
            == []
        )
