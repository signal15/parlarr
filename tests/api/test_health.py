"""``GET /api/v1/system/health`` and the health refresher (02-contracts.md section 13.2, D-A23,
PR-15 acceptance 8)."""

import asyncio
import os
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api import testers
from parlarr.api.models import HealthCheck
from parlarr.api.routes import health
from parlarr.core import events, ffmpeg
from parlarr.core.config import load_bootstrap
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.settings.sections import media_management
from tests.plugins.app import SetupDone, make_client, running_app
from tests.plugins.jobs import put_settings, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


class Counter:
    """A HEALTH_SOURCES entry that counts its runs."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> list[HealthCheck]:
        self.calls += 1
        return [HealthCheck(source="probe", type="ok", message=f"run {self.calls}")]


@pytest.fixture
def counter(monkeypatch: pytest.MonkeyPatch) -> Counter:
    source = Counter()
    monkeypatch.setitem(testers.HEALTH_SOURCES, "probe", source)
    return source


def caps(has_libass: bool) -> ffmpeg.FfmpegCapabilities:
    return ffmpeg.FfmpegCapabilities(
        version="7.1-test",
        has_libass=has_libass,
        subtitle_encoders=frozenset(),
        subtitle_decoders=frozenset(),
        filters=frozenset(),
    )


async def test_health_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.get("/api/v1/system/health")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_health_is_served_from_the_cache(
    counter: Counter, app: FastAPI, client: httpx2.AsyncClient
) -> None:
    """Acceptance 8: GET only reads the cache (no check, so no outbound request, per call)."""

    async def refreshed() -> bool:
        return counter.calls == 1 and bool(health._cache)

    await wait_until(refreshed)
    for _ in range(3):
        response = await client.get("/api/v1/system/health")
        assert response.status_code == 200
    assert counter.calls == 1
    sources = {entry["source"]: entry for entry in response.json()}
    assert sources["probe"] == {"source": "probe", "type": "ok", "message": "run 1"}
    assert {"ffmpeg", "disk", "probe"} <= set(sources)
    assert "tesseract" not in sources  # OCR is off by default


async def test_hanging_and_failing_checks_become_errors_without_delaying_others(
    app: FastAPI, client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 8: a hanging tester, a hanging source and a raising source each yield one
    error entry attributed to its key; the fast checks still report."""
    monkeypatch.setattr(health, "CHECK_TIMEOUT_S", 0.2)

    async def hang(*args: Any) -> Any:
        await asyncio.Event().wait()

    async def boom() -> list[HealthCheck]:
        raise RuntimeError("connection refused for http://u:hunter2@nas.example/")

    async def fast() -> list[HealthCheck]:
        return [HealthCheck(source="connection:sonarr", type="ok", message="Sonarr 4.0")]

    async def untested(section: CamelModel) -> CheckResult:
        raise AssertionError("a section that was never saved is not tested")

    monkeypatch.setitem(testers.SECTION_TESTERS, "transcription", hang)
    monkeypatch.setitem(testers.SECTION_TESTERS, "translation", untested)
    monkeypatch.setitem(testers.HEALTH_SOURCES, "hangs", hang)
    monkeypatch.setitem(testers.HEALTH_SOURCES, "raises", boom)
    monkeypatch.setitem(testers.HEALTH_SOURCES, "connections", fast)
    section = (await client.get("/api/v1/settings/transcription")).json()
    assert (await client.put("/api/v1/settings/transcription", json=section)).status_code == 200

    started = time.monotonic()
    result = await health.refresh(app)
    assert time.monotonic() - started < 2  # concurrent: one timeout, not three
    by_source = {entry.source: entry for entry in result}
    assert by_source["transcription"] == HealthCheck(
        source="transcription", type="error", message="no response within 0.2 s"
    )
    assert by_source["hangs"].type == "error" and "0.2 s" in by_source["hangs"].message
    assert by_source["raises"].type == "error" and "hunter2" not in by_source["raises"].message
    assert by_source["connection:sonarr"].type == "ok"
    assert "translation" not in by_source
    assert (await client.get("/api/v1/system/health")).json() == [
        entry.model_dump(by_alias=True) for entry in result
    ]


async def test_saved_section_testers_report_their_result(
    app: FastAPI, client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(section: CamelModel) -> CheckResult:
        return CheckResult(ok=False, message="whisper-server did not answer")

    monkeypatch.setitem(testers.SECTION_TESTERS, "transcription", failing)
    await put_settings("transcription")
    result = await health.refresh(app)
    assert (
        HealthCheck(source="transcription", type="error", message="whisper-server did not answer")
        in result
    )


async def test_settings_change_triggers_one_debounced_refresh(
    counter: Counter, monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """Acceptance 8: a burst of settings.updated (the contract's "settings changed" event) and
    connections.changed events gives one refresh after the debounce delay."""
    monkeypatch.setattr(health, "DEBOUNCE_S", 0.1)

    def calls(n: int) -> Any:
        async def check() -> bool:
            return counter.calls == n

        return check

    await wait_until(calls(1))
    for _ in range(3):
        events.bus.publish(events.EventType.SETTINGS_UPDATED, events.SettingsUpdated(section="ui"))
    events.bus.publish(
        events.EventType.CONNECTIONS_CHANGED,
        events.ConnectionsChanged(id=1, kind="sonarr", change="updated"),
    )
    await wait_until(calls(2))
    await asyncio.sleep(0.3)  # a second refresh would have happened by now
    assert counter.calls == 2


async def test_refresher_runs_on_its_interval(
    counter: Counter, monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    monkeypatch.setattr(health, "REFRESH_INTERVAL_S", 0.05)
    async with running_app():

        async def three() -> bool:
            return counter.calls >= 3

        await wait_until(three)
    assert health._task is None  # stopped with the app


async def test_stopping_waits_for_every_check_of_a_running_refresh(
    monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    """Issue #82: with gather, the first check to end its cancellation ended the refresh and the
    others (some mid-query) outlived the app."""
    started: set[str] = set()
    finished: list[str] = []

    def blocking(name: str, cleanup_s: float) -> Any:
        async def check() -> list[HealthCheck]:
            started.add(name)
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(cleanup_s)  # like a rollback after a cancelled query
                finished.append(name)
            return []

        return check

    monkeypatch.setitem(testers.HEALTH_SOURCES, "quick", blocking("quick", 0))
    monkeypatch.setitem(testers.HEALTH_SOURCES, "slow", blocking("slow", 0.3))
    async with running_app():

        async def both_running() -> bool:
            return started == {"quick", "slow"}

        await wait_until(both_running)
    assert sorted(finished) == ["quick", "slow"]


async def test_untrusted_proxy_peers_are_reported(app: FastAPI, setup_done: SetupDone) -> None:
    testers.UNTRUSTED_PROXY_PEERS.add("192.168.1.50")
    result = await health.refresh(app)
    assert (
        HealthCheck(
            source="auth",
            type="warning",
            message="proxy headers from untrusted peer 192.168.1.50; add it to trusted proxies",
        )
        in result
    )


def fake_app(**state: Any) -> Any:
    return SimpleNamespace(state=SimpleNamespace(**state))


async def test_ffmpeg_check() -> None:
    missing = await health.ffmpeg_check(fake_app(ffmpeg=None))
    assert [(e.type, e.message.split(";")[0]) for e in missing] == [
        ("error", "ffmpeg was not found")
    ]
    no_libass = await health.ffmpeg_check(fake_app(ffmpeg=caps(False)))
    assert no_libass[0].type == "warning" and "no libass" in no_libass[0].message
    good = await health.ffmpeg_check(fake_app(ffmpeg=caps(True)))
    assert good == [HealthCheck(source="ffmpeg", type="ok", message="ffmpeg 7.1-test with libass")]


async def test_tesseract_is_checked_only_when_ocr_is_enabled(app: FastAPI) -> None:
    state = fake_app(tesseract={"available": False, "version": None, "languages": []})
    assert await health.tesseract_check(state) == []
    sources = (await health.get_service().get_by_name("sources")).model_dump(by_alias=True)
    for item in sources["priority"]:
        item["enabled"] = True
    await put_settings("sources", **sources)
    result = await health.tesseract_check(state)
    assert [(e.source, e.type) for e in result] == [("tesseract", "error")]
    state.state.tesseract = {"available": True, "version": "5.5.0", "languages": ["eng"]}
    assert (await health.tesseract_check(state))[0].message == "tesseract 5.5.0"


async def test_disk_check_warns_under_1_gb_and_reports_work_folder_size(
    config_dir: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_bootstrap()
    (config.work_dir / "12").mkdir(parents=True)
    (config.work_dir / "12" / "transcript.json").write_bytes(b"x" * 3 * 1024**2)

    class Usage:
        free = 512 * 1024**2

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Usage)
    [entry] = await health.disk_check(fake_app(config=config))
    assert entry.type == "warning"
    assert entry.message == f"512.0 MiB free on {config.config_dir}; job work folders use 3.0 MiB"
    Usage.free = 50 * 1024**3
    assert (await health.disk_check(fake_app(config=config)))[0].type == "ok"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read and write any folder")
async def test_health_reports_each_library_root_parlarr_cannot_use(
    app: FastAPI, client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """Issue #7: a library root that is not mounted, cannot be read or cannot be written is
    saved (the UI warns with the section test's result) and reported by the health check, each
    by name."""
    good, unreadable, read_only = tmp_path / "good", tmp_path / "unreadable", tmp_path / "ro"
    missing = tmp_path / "not-mounted"
    for folder in (good, unreadable, read_only):
        folder.mkdir()
    unreadable.chmod(0o300)
    read_only.chmod(0o555)
    try:
        section = (await client.get("/api/v1/settings/media_management")).json()
        section["libraryRoots"] = [str(p) for p in (good, unreadable, read_only, missing)]
        test = await client.post("/api/v1/settings/media_management/test", json=section)
        assert (await client.put("/api/v1/settings/media_management", json=section)).is_success
        result = {entry.source: entry for entry in await health.refresh(app)}
    finally:
        unreadable.chmod(0o755)
        read_only.chmod(0o755)
    assert test.json()["ok"] is False
    entry = result["media_management"]
    assert entry.type == "error" and entry.message == test.json()["message"]
    assert f"Parlarr cannot read {unreadable};" in entry.message
    assert f"Parlarr cannot write to {read_only};" in entry.message
    assert f"{missing} does not exist inside Parlarr's container." in entry.message
    assert str(good) not in entry.message
    assert "PUID and PGID" in entry.message

    missing.mkdir()
    result = {entry.source: entry for entry in await health.refresh(app)}
    assert result["media_management"] == HealthCheck(
        source="media_management", type="ok", message="4 library roots are readable and writable"
    )


async def test_section_test_checks_the_unsaved_library_roots(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    section = (await client.get("/api/v1/settings/media_management")).json()
    url = "/api/v1/settings/media_management/test"
    none = (await client.post(url, json={**section, "libraryRoots": []})).json()
    assert none["ok"] is False
    assert none["message"].startswith("No library roots are configured")
    one = (await client.post(url, json={**section, "libraryRoots": [str(tmp_path)]})).json()
    assert (one["ok"], one["message"]) == (True, "The library root is readable and writable")


async def test_a_hung_library_root_blocks_at_most_one_worker_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A thread stuck in ``os.path.isdir`` on a hung network share cannot be cancelled. Checks
    that time out while it still runs report the hung share without starting another thread."""
    release, calls = threading.Event(), []

    def hung_isdir(path: object) -> bool:
        calls.append(path)
        release.wait(10)
        return True

    monkeypatch.setattr(media_management.os.path, "isdir", hung_isdir)
    monkeypatch.setattr(media_management, "PROBE_TIMEOUT_S", 0.1)
    section = media_management.MediaManagementSettings(library_roots=[str(tmp_path)])
    try:
        results = [await media_management.check_roots(section) for _ in range(2)]
    finally:
        release.set()
    assert results == [CheckResult(ok=False, message=media_management.ROOTS_HUNG)] * 2
    assert len(calls) == 1

    async def idle() -> bool:
        return not media_management._probe_running.locked()

    await wait_until(idle)  # the released thread frees the probe for the next check


async def test_overlapping_checks_of_slow_storage_both_get_the_real_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A second check that starts while the first probe of slow but healthy storage still runs
    waits for it and then probes, instead of reporting a hung share."""
    real_isdir = os.path.isdir

    def slow_isdir(path: str) -> bool:
        time.sleep(0.3)
        return real_isdir(path)

    monkeypatch.setattr(media_management.os.path, "isdir", slow_isdir)
    section = media_management.MediaManagementSettings(library_roots=[str(tmp_path)])
    results = await asyncio.gather(*(media_management.check_roots(section) for _ in range(2)))
    ok = CheckResult(ok=True, message="The library root is readable and writable")
    assert results == [ok, ok]
