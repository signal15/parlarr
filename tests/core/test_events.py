import asyncio
import threading
from datetime import UTC, datetime

import anyio
import pytest

from parlarr.core import events
from parlarr.core.events import Event, EventBus, EventType, Resync, SettingsUpdated

pytestmark = pytest.mark.anyio


def test_every_event_type_has_a_payload_model() -> None:
    assert set(events.PAYLOADS) == set(EventType)
    assert {t.value for t in EventType} >= {"job.progress", "settings.updated", "system.shutdown"}


def test_payloads_dump_camel_case() -> None:
    job = events.JobSummary(
        id=1, type="generate", lane="media", status="running", priority=0, title="Invented",
        video_path=None, language="fr", requested_by="ui", attempt=1, max_attempts=3,
        current_stage="translate", progress=0.5, progress_message=None, eta_seconds=None,
        pause_reason=None, error_code=None, error_message=None, cost_usd=0.1, input_tokens=1,
        output_tokens=2, cached_tokens=0, created_at=datetime(2026, 1, 1, tzinfo=UTC),
        started_at=None, finished_at=None, not_before=None,
    )  # fmt: skip
    data = events.JobEvent(job=job).model_dump(mode="json", by_alias=True)
    assert data["job"]["maxAttempts"] == 3
    assert data["job"]["costUsd"] == 0.1


async def test_publish_fans_out_by_type() -> None:
    bus = EventBus()
    everything = bus.subscribe()
    only_jobs = bus.subscribe([EventType.JOB_UPDATED])
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="general"))
    item = await anext(aiter(everything))
    assert item == Event(type=EventType.SETTINGS_UPDATED, data={"section": "general"})
    with anyio.move_on_after(0.05) as scope:
        await anext(aiter(only_jobs))
    assert scope.cancelled_caught


async def test_overflow_drops_oldest_and_resyncs_once() -> None:
    bus = EventBus()
    subscription = bus.subscribe(maxsize=3)
    for i in range(5):
        bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section=f"s{i}"))
    it = aiter(subscription)
    assert await anext(it) == Resync(dropped=2)
    sections = [(await anext(it)).data["section"] for _ in range(3)]
    assert sections == ["s2", "s3", "s4"]


async def test_close_ends_iteration_and_unsubscribes() -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    subscription.close()
    assert [item async for item in subscription] == []
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="x"))  # no subscriber left


async def test_on_runs_handlers_and_survives_their_errors(caplog: pytest.LogCaptureFixture) -> None:
    bus = EventBus()
    seen: list[str] = []
    done = asyncio.Event()

    async def broken(event: Event) -> None:
        raise RuntimeError("handler bug")

    async def handler(event: Event) -> None:
        seen.append(event.data["section"])
        done.set()

    bus.on(EventType.SETTINGS_UPDATED, broken)
    unsubscribe = bus.on(EventType.SETTINGS_UPDATED, handler)
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="ui"))
    with anyio.fail_after(2):
        await done.wait()
    assert seen == ["ui"]
    assert "handler bug" in caplog.text  # its task was created first, so it already ran
    unsubscribe()
    unsubscribe()  # idempotent
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="again"))
    assert seen == ["ui"]


async def test_drain_cancels_and_awaits_running_handlers() -> None:
    bus = EventBus()
    started = asyncio.Event()
    cancelled: list[str] = []

    async def stuck(event: Event) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(event.data["section"])
            raise

    bus.on(EventType.SETTINGS_UPDATED, stuck)
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="general"))
    with anyio.fail_after(2):
        await started.wait()
        await bus.drain(grace=0.05)
    assert cancelled == ["general"]
    assert not bus._tasks
    await bus.drain()  # nothing left: returns at once


async def test_drain_lets_handlers_finish_within_the_grace() -> None:
    """Issue #82: a handler cancelled in the middle of a SQLite write can keep the write lock, so
    running handlers get the grace before they are cancelled."""
    bus = EventBus()
    release = asyncio.Event()
    finished: list[str] = []

    async def slow(event: Event) -> None:
        await release.wait()
        finished.append(event.data["section"])

    bus.on(EventType.SETTINGS_UPDATED, slow)
    bus.publish(EventType.SETTINGS_UPDATED, SettingsUpdated(section="general"))
    asyncio.get_running_loop().call_later(0.05, release.set)
    with anyio.fail_after(2):
        await bus.drain(grace=1)
    assert finished == ["general"]


async def test_publish_from_a_thread_is_delivered_on_the_loop() -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    thread = threading.Thread(
        target=bus.publish, args=(EventType.SETTINGS_UPDATED, SettingsUpdated(section="t"))
    )
    thread.start()
    thread.join()
    with anyio.fail_after(2):
        item = await anext(aiter(subscription))
    assert isinstance(item, Event)
    assert item.data == {"section": "t"}


async def test_publish_never_raises(caplog: pytest.LogCaptureFixture) -> None:
    class Broken(SettingsUpdated):
        def model_dump(self, **kwargs: object) -> dict[str, object]:
            raise ValueError("cannot dump")

    EventBus().publish(EventType.SETTINGS_UPDATED, Broken(section="x"))
    assert "publishing settings.updated failed" in caplog.text
