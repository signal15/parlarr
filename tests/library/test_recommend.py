"""Recommendation scoring, exclusions and refresh (02-contracts.md section 12, spec section 7)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.models.rules import RecommendationRow
from parlarr.db.session import session_scope
from parlarr.jobs.context import JobCancelled
from parlarr.jobs.payloads import JobType
from parlarr.library import jobs as library_jobs
from parlarr.library import recommend
from parlarr.library.flags import GenerationStatus, TextTrackStatus, title_states
from parlarr.library.recommend import compute, refresh, score
from tests.library.test_out_of_date import OTHER_PALETTE, styled_output
from tests.plugins.jobs import StubContext, make_job, put_settings, wait_until
from tests.plugins.recommendations import Library, add_output, store_probe, touch

pytestmark = pytest.mark.anyio

BASE: dict[str, Any] = {
    "language_rank": 1,
    "audio_only": False,
    "text_track": TextTrackStatus.FULL,
    "bazarr_and_whisper": False,
    "whisper": False,
    "ocr": False,
    "estimate_usd": 0.0,
    "job_limit_usd": 10.0,
    "rating": None,
    "votes": None,
    "audio_tag": "match",
}


def points(**changes: Any) -> dict[str, float]:
    result = score(**(BASE | changes))
    assert result is not None
    total, factors = result
    assert total == pytest.approx(sum(f.points for f in factors))
    assert all(f.explanation.endswith(".") for f in factors)
    return {f.name: f.points for f in factors}


@pytest.mark.parametrize(
    ("changes", "factor", "expected"),
    [
        # language: 30 - 5 (k - 1), at least 15; audio only: 15
        ({"language_rank": 1}, "language", 30),
        ({"language_rank": 2}, "language", 25),
        ({"language_rank": 3}, "language", 20),
        ({"language_rank": 4}, "language", 15),
        ({"language_rank": 6}, "language", 15),
        ({"language_rank": None, "audio_only": True}, "language", 15),
        # source quality: text 30, Bazarr + Whisper 22, Whisper 15, OCR 8
        ({"text_track": TextTrackStatus.FULL}, "source_quality", 30),
        (
            {"text_track": TextTrackStatus.NONE, "bazarr_and_whisper": True, "whisper": True},
            "source_quality",
            22,
        ),
        ({"text_track": TextTrackStatus.FORCED_ONLY, "whisper": True}, "source_quality", 15),
        ({"text_track": TextTrackStatus.IMAGE_ONLY, "ocr": True}, "source_quality", 8),
        # cost: 15 (1 - min(1, estimate / (job limit or 10))); unknown price 7.5
        ({"estimate_usd": 0.0}, "cost", 15),
        ({"estimate_usd": 2.5}, "cost", 11.25),
        ({"estimate_usd": 25.0}, "cost", 0),
        ({"estimate_usd": 5.0, "job_limit_usd": None}, "cost", 7.5),
        ({"estimate_usd": 5.0, "job_limit_usd": 0.0}, "cost", 7.5),
        ({"estimate_usd": None}, "cost", 7.5),
        # popularity: 15 rating / 10 min(1, log10(votes + 1) / 4); no rating 5
        ({"rating": 8.0, "votes": 9999}, "popularity", 12),
        ({"rating": 8.0, "votes": 99}, "popularity", 6),
        ({"rating": 10.0, "votes": 1_000_000}, "popularity", 15),
        ({"rating": None, "votes": None}, "popularity", 5),
        ({"rating": 7.0, "votes": None}, "popularity", 5),
        # audio language: tagged 10, untagged 5, other 0
        ({"audio_tag": "match"}, "audio_language", 10),
        ({"audio_tag": "untagged"}, "audio_language", 5),
        ({"audio_tag": "other"}, "audio_language", 0),
    ],
)
def test_score_weight_table(changes: dict[str, Any], factor: str, expected: float) -> None:
    assert points(**changes)[factor] == pytest.approx(expected)


def test_score_maxima_and_not_recommendable() -> None:
    result = score(**BASE)
    assert result is not None
    assert [(f.name, f.max_points) for f in result[1]] == [
        ("language", 30),
        ("source_quality", 30),
        ("cost", 15),
        ("popularity", 15),
        ("audio_language", 10),
    ]
    assert score(**(BASE | {"language_rank": None})) is None  # no language match
    assert score(**(BASE | {"text_track": TextTrackStatus.NONE})) is None  # no usable source


async def test_acceptance1_french_film_for_an_english_learner(library: Library) -> None:
    """Acceptance 1: language 30 + source quality 30, each factor explained."""
    movie, media = await library.movie("Invented French Film", rating=7.5, votes=2000)
    assert media
    await store_probe(Path(media.path), track="full")
    async with session_scope() as session:
        [(state, total, factors, estimate)] = await compute(session)
    assert (state.kind, state.row.id, state.flags.learning_language) == ("movie", movie, "fr")
    named = {f.name: f for f in factors}
    assert (named["language"].points, named["source_quality"].points) == (30, 30)
    assert named["language"].explanation == "The original language is your learning language #1."
    assert named["source_quality"].explanation == "A full text subtitle track is available."
    assert all(f.explanation for f in factors) and len(factors) == 5
    assert estimate.cost_usd is not None and total > 60


async def test_acceptance2_exclusions(library: Library) -> None:
    """Acceptance 2: up-to-date outputs, active jobs, blocklist entries and titles that are not
    flagged are excluded; out-of-date outputs are recommended again."""
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})
    kept, _ = await library.movie("Invented Kept")
    _, generated = await library.movie("Invented Generated")
    _, queued = await library.movie("Invented Queued")
    _, blocked = await library.movie("Invented Blocked")
    stale, stale_file = await library.movie("Invented Stale")
    await library.movie("Invented English", language="en", audio=["en"])  # not flagged
    await library.movie("Invented Japanese", language="ja", audio=["ja"])  # no learning match
    assert generated and queued and blocked and stale_file
    await add_output(Path(generated.path))
    await make_job("queued", type="generate", lane="media", video_path=queued.path, language="fr")
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=blocked.path, language="fr", reason="invented"))
    await add_output(Path(stale_file.path))
    touch(Path(stale_file.path))
    async with session_scope() as session:
        found = {(s.kind, s.row.id) for s, *_ in await compute(session)}
    assert found == {("movie", kept), ("movie", stale)}


async def test_style_change_recommends_nothing_new(library: Library) -> None:
    """A style change makes outputs out of date, but a free re-render brings them up to date:
    no recommendation with a paid estimate and no announcement. A replaced video is still
    recommended (acceptance 2)."""
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})
    styled, styled_file = await library.movie("Invented Styled")
    replaced, replaced_file = await library.movie("Invented Replaced")
    assert styled_file and replaced_file
    await styled_output(Path(styled_file.path))
    await styled_output(Path(replaced_file.path))
    touch(Path(replaced_file.path))
    async with session_scope() as session:
        assert [i.title_id for i in (await refresh(session)).items] == [replaced]
    await put_settings("output_style", palette=OTHER_PALETTE)
    async with session_scope() as session:
        states = await title_states([("movie", styled)], session)
        [file] = states[("movie", styled)].files
        assert file.generation is GenerationStatus.OUT_OF_DATE  # the style change counted
        assert file.rerender_cue_set_id is not None
        assert {s.row.id for s, *_ in await compute(session)} == {replaced}
        assert (await refresh(session)).count == 0


async def test_series_get_one_recommendation_for_their_open_files(library: Library) -> None:
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})
    series, files = await library.series(
        "Invented Show", [(1, 1, None), (1, 2, None), (1, 3, None)], audio=[]
    )
    await add_output(Path(files[(1, 1)].path))
    async with session_scope() as session:
        [(state, _, factors, estimate)] = await compute(session)
    assert (state.kind, state.row.id) == ("series", series)
    assert estimate.cue_count == 2 * 350  # two open 25-minute files at 14 cues per minute
    assert {f.name: f.points for f in factors}["audio_language"] == 5  # untagged audio


async def test_refresh_stores_rows_and_announces_new_ones_once(library: Library) -> None:
    first, _ = await library.movie("Invented First")
    second, second_file = await library.movie("Invented Second", rating=9.0, votes=50_000)
    assert second_file
    for path in library.root.glob("*.mkv"):
        await store_probe(path, track="full")
    async with session_scope() as session:
        news = await refresh(session)
    assert news.count == 2
    assert [i.title_id for i in news.items] == [second, first]  # best first
    assert news.items[0].title == "Invented Second (2021)"
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(RecommendationRow)))
    assert {(r.title_kind, r.title_id, r.language, r.notified) for r in rows} == {
        ("movie", first, "fr", True),
        ("movie", second, "fr", True),
    }
    seen = {r.title_id: r.first_seen_at for r in rows}
    async with session_scope() as session:
        assert (await refresh(session)).count == 0  # nothing new
    await add_output(Path(second_file.path))  # generated: no longer recommended
    third, third_file = await library.movie("Invented Third")
    assert third_file
    await store_probe(Path(third_file.path), track="full")
    async with session_scope() as session:
        news = await refresh(session)
    assert [i.title_id for i in news.items] == [third]
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(RecommendationRow)))
    assert {r.title_id for r in rows} == {first, third}
    assert next(r for r in rows if r.title_id == first).first_seen_at == seen[first]


async def test_no_learning_language_means_no_recommendations(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full")
    await put_settings("languages", learningLanguages=[])
    async with session_scope() as session:
        assert (await refresh(session)).count == 0


async def test_refresh_job_publishes_recommendations_new(
    library: Library, event_log: Callable[..., Any]
) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full")
    log = event_log(events.EventType.RECOMMENDATIONS_NEW)
    result = await library_jobs.run_recommendations_refresh(StubContext())  # type: ignore[arg-type]
    assert result.count == 1
    await log.wait(events.EventType.RECOMMENDATIONS_NEW)
    [data] = log.of(events.EventType.RECOMMENDATIONS_NEW)
    assert data["count"] == 1 and data["items"][0]["language"] == "fr"
    await library_jobs.run_recommendations_refresh(StubContext())  # type: ignore[arg-type]
    assert len(log.of(events.EventType.RECOMMENDATIONS_NEW)) == 1  # nothing new: no event


async def test_cancelled_refresh_stores_nothing(library: Library) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full")
    ctx = StubContext(cancel_at=2)  # the checkpoint after scoring, before the commit
    with pytest.raises(JobCancelled):
        await library_jobs.run_recommendations_refresh(ctx)  # type: ignore[arg-type]
    assert ctx.stages == ["recommendations"]
    async with session_scope() as session:
        assert list(await session.scalars(sa.select(RecommendationRow))) == []


async def test_refresh_follows_syncs_and_completed_jobs(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recommend, "PROBE_DEBOUNCE_S", 0.01)
    stop = recommend.start()

    async def refresh_jobs() -> list[Job]:
        async with session_scope() as session:
            query = sa.select(Job).where(Job.type == JobType.RECOMMENDATIONS_REFRESH)
            return list(await session.scalars(query))

    try:
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("cleanup"))
        events.bus.publish(
            events.EventType.LIBRARY_SYNC_FINISHED,
            events.SyncFinished(connection_id=None, added=1, updated=0, removed=0, errors=[]),
        )

        async def one_job() -> bool:
            return len(await refresh_jobs()) == 1

        await wait_until(one_job)
        [job] = await refresh_jobs()
        assert (job.priority, job.requested_by, job.status) == (-10, "system", "queued")
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("generate"))
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("probe"))
        # Both handlers have run once the bus is drained; the probe one left a debounced refresh.
        await events.bus.drain()
        await asyncio.gather(*recommend._pending)
        assert len(await refresh_jobs()) == 1  # one queued refresh serves every trigger
    finally:
        for unsubscribe in stop:
            unsubscribe()


async def test_debounced_refresh_does_not_outlive_the_test_engine(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #89: a probe completing right before teardown left a debounced refresh that fired
    after the engine was disposed ("database engine not initialised", in teardown). The job_db
    fixture now stops it, the way the lifespan does; this test errors in teardown without that."""
    monkeypatch.setattr(recommend, "PROBE_DEBOUNCE_S", 0.001)
    await make_job("queued", type="probe", lane="probe")  # more probes left: debounce
    stop = recommend.start()
    try:
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("probe"))
        await events.bus.drain()  # the handler has run and started the debounce
        assert recommend._pending
    finally:
        for unsubscribe in stop:
            unsubscribe()


async def test_first_sync_scores_reflect_the_probes_without_the_debounce(
    library: Library,
) -> None:
    """Issue #95: the refresh after a first sync ran before its probe jobs finished, and the
    titles kept "No full text track" for up to PROBE_DEBOUNCE_S. The last probe of the burst
    now refreshes at once; earlier ones still only start the debounce (kept at 60 s here)."""
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})
    _, media = await library.movie("Invented French Film")
    assert media
    probes = [await make_job("queued", type="probe", lane="probe") for _ in range(2)]
    stop = recommend.start()

    async def queued_refresh() -> Job | None:
        async with session_scope() as session:
            return await session.scalar(
                sa.select(Job).where(
                    Job.type == JobType.RECOMMENDATIONS_REFRESH, Job.status == "queued"
                )
            )

    async def run_refresh() -> float:
        job = await queued_refresh()
        assert job is not None
        async with session_scope() as session:
            await refresh(session)
            done = {"status": "completed", "active_key": None}  # as queue.terminal_values
            await session.execute(sa.update(Job).where(Job.id == job.id).values(**done))
        async with session_scope() as session:
            [row] = await session.scalars(sa.select(RecommendationRow))
            return next(f["points"] for f in row.factors if f["name"] == "source_quality")

    async def finish(job: Job, status: str) -> None:
        async with session_scope() as session:
            await session.execute(sa.update(Job).where(Job.id == job.id).values(status=status))
        done = (
            events.EventType.JOB_COMPLETED if status == "completed" else events.EventType.JOB_FAILED
        )
        events.bus.publish(done, _job_event("probe"))
        await events.bus.drain()

    try:
        events.bus.publish(
            events.EventType.LIBRARY_SYNC_FINISHED,
            events.SyncFinished(connection_id=None, added=1, updated=0, removed=0, errors=[]),
        )
        await wait_until(lambda: _is_not_none(queued_refresh))
        assert await run_refresh() == 15  # no probe yet: Whisper
        await store_probe(Path(media.path), track="full")
        await finish(probes[0], "completed")
        assert recommend._pending and await queued_refresh() is None  # one probe left: debounce
        await finish(probes[1], "failed")  # the last one, even failed, ends the burst
        assert not recommend._pending  # the debounced refresh is replaced, not added
        assert await run_refresh() == 30  # the probe's full text track counts
    finally:
        for unsubscribe in stop:
            unsubscribe()
        await recommend.stop()


async def test_lone_probe_without_a_sync_only_starts_the_debounce(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Probes that change detection enqueues one by one while a sync runs drain the probe queue
    now and then: only the last probe a finished sync left behind skips the debounce."""
    monkeypatch.setattr(recommend, "_after_sync", False)
    stop = recommend.start()
    try:
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("probe"))
        await events.bus.drain()
        assert recommend._pending  # no finished sync waits for it: debounce, no refresh yet
        async with session_scope() as session:
            query = sa.select(Job).where(Job.type == JobType.RECOMMENDATIONS_REFRESH)
            assert list(await session.scalars(query)) == []
        events.bus.publish(events.EventType.JOB_FAILED, _job_event("generate"))
        await events.bus.drain()  # a failed generate job does not refresh (nothing changed)
    finally:
        for unsubscribe in stop:
            unsubscribe()
        await recommend.stop()


async def test_sync_without_probes_left_does_not_arm_the_immediate_refresh(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recommend, "_after_sync", False)
    stop = recommend.start()
    try:
        events.bus.publish(
            events.EventType.LIBRARY_SYNC_FINISHED,
            events.SyncFinished(connection_id=None, added=1, updated=0, removed=0, errors=[]),
        )
        await events.bus.drain()
        assert not recommend._after_sync  # the sync's own refresh already sees every probe
    finally:
        for unsubscribe in stop:
            unsubscribe()


async def test_request_during_a_running_refresh_refreshes_again(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request deduplicated onto a running refresh (the last probe ending while it computes)
    is not dropped: that refresh's completion enqueues another one."""
    monkeypatch.setattr(recommend, "_requested", 0)
    monkeypatch.setattr(recommend, "_covered", 0)
    monkeypatch.setattr(recommend, "_after_sync", True)  # a sync left one probe running
    stop = recommend.start()

    async def refresh_jobs() -> list[Job]:
        async with session_scope() as session:
            query = sa.select(Job).where(Job.type == JobType.RECOMMENDATIONS_REFRESH)
            return list(await session.scalars(query.order_by(Job.id)))

    async def run(job: Job) -> None:  # the job starts and its handler refreshes
        async with session_scope() as session:
            await session.execute(sa.update(Job).where(Job.id == job.id).values(status="running"))
            await refresh(session)

    async def complete(job: Job) -> None:
        async with session_scope() as session:
            done = {"status": "completed", "active_key": None}  # as queue.terminal_values
            await session.execute(sa.update(Job).where(Job.id == job.id).values(**done))
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("recommendations_refresh"))
        await events.bus.drain()

    try:
        await recommend.request_refresh()
        [first] = await refresh_jobs()
        await run(first)
        events.bus.publish(events.EventType.JOB_COMPLETED, _job_event("probe"))  # the last probe
        await events.bus.drain()
        assert len(await refresh_jobs()) == 1  # deduplicated onto the running refresh
        await complete(first)
        [_, second] = await refresh_jobs()
        assert second.status == "queued"  # the follow-up
        await run(second)
        await complete(second)  # nothing was requested while it ran: no third refresh
        assert len(await refresh_jobs()) == 2
    finally:
        for unsubscribe in stop:
            unsubscribe()
        await recommend.stop()


async def _is_not_none(get: Callable[[], Any]) -> bool:
    return await get() is not None


def _job_event(job_type: str) -> events.JobEvent:
    now = datetime.now(UTC)
    return events.JobEvent.model_validate(
        {
            "job": {
                "id": 1,
                "type": job_type,
                "lane": "media",
                "status": "completed",
                "priority": 0,
                "title": "t",
                "videoPath": None,
                "language": None,
                "requestedBy": "ui",
                "attempt": 1,
                "maxAttempts": 3,
                "currentStage": None,
                "progress": 1.0,
                "progressMessage": None,
                "etaSeconds": None,
                "pauseReason": None,
                "errorCode": None,
                "errorMessage": None,
                "costUsd": 0,
                "inputTokens": 0,
                "outputTokens": 0,
                "cachedTokens": 0,
                "createdAt": now,
                "startedAt": now,
                "finishedAt": now,
                "notBefore": None,
            }
        }
    )
