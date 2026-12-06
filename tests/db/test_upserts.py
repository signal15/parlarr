"""Rows that a background job and a request can write at the same time are stored with one
atomic statement, never a check-then-insert both writers can pass (issue #160)."""

import asyncio
import hashlib
import threading
from pathlib import Path

import pytest
import sqlalchemy as sa

from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.models.pipeline import GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.jobs import scheduler
from parlarr.jobs.payloads import JobType
from parlarr.pipeline import outputs, select
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.sources.models import ProbeResult, TrackRef, TrackVerdict
from tests.pipeline.test_cuestore import PLAN, cue

pytestmark = pytest.mark.anyio

WRITERS = 8  # concurrent writers per row: enough to interleave every read and write


def probe(path: str, *, size: int = 1, duration_ms: int = 1000) -> ProbeResult:
    return ProbeResult(
        video_path=path,
        size=size,
        mtime_ns=1,
        duration_ms=duration_ms,
        format_name="matroska",
        tracks=[],
        sidecars=[],
    )


def verdict(language: str) -> TrackVerdict:
    return TrackVerdict(
        ref=TrackRef(origin="embedded", stream_index=2),
        language=language,
        accepted=True,
        usable_as="text",
        reasons=[],
        cue_count=10,
        reference_cue_count=None,
        language_share=None,
        bilingual=False,
        label="Invented track",
        provisional=False,
    )


async def stored(path: str) -> ProbeResultRow:
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, path)
    assert row is not None
    return row


async def test_concurrent_probes_of_one_file_store_one_row(job_db: None) -> None:
    """Issue #160: a probe job and a request storing the same new file at once both succeed
    (the check-then-insert failed with ``UNIQUE constraint failed: probe_results.video_path``)."""
    paths = [f"/invented/film-{i}.mkv" for i in range(4)]
    await asyncio.gather(*(select.save_probe(probe(p)) for p in paths for _ in range(WRITERS)))
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(ProbeResultRow.video_path)))
    assert sorted(rows) == paths


async def test_probe_upsert_keeps_verdicts_only_for_the_same_file(job_db: None) -> None:
    """The upsert replaces the probe and keeps the gate verdicts while the size and mtime are
    unchanged; a changed file drops them."""
    path = "/invented/lighthouse.mkv"
    await select.save_probe(probe(path))
    await select.save_verdicts(path, "fr", [verdict("fr")])
    first = (await stored(path)).probed_at
    await select.save_probe(probe(path, duration_ms=2000))  # same file, e.g. a new sidecar
    row = await stored(path)
    assert list(row.verdicts) == ["fr"]
    assert (row.duration_ms, row.data["durationMs"]) == (2000, 2000)
    assert row.probed_at >= first
    await select.save_probe(probe(path, size=2))  # the file changed
    row = await stored(path)
    assert (row.size, row.verdicts) == (2, {})


async def test_concurrent_verdicts_for_other_languages_are_all_kept(job_db: None) -> None:
    """A probe job and a request saving verdicts for different languages of one file at once
    each keep the other's (read-modify-write of one JSON column)."""
    path = "/invented/harbour.mkv"
    await select.save_probe(probe(path))
    languages = ["fr", "es", "de", "it", "pt", "nl", "sv", "pl"]
    await asyncio.gather(*(select.save_verdicts(path, code, [verdict(code)]) for code in languages))
    assert sorted((await stored(path)).verdicts) == sorted(languages)


async def test_verdicts_for_a_file_never_probed_are_not_stored(job_db: None) -> None:
    await select.save_verdicts("/invented/never.mkv", "fr", [verdict("fr")])
    async with session_scope() as session:
        assert await session.get(ProbeResultRow, "/invented/never.mkv") is None


async def test_concurrent_output_records_of_one_file_store_one_row(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two generate jobs for one video and language can run at once when one names the
    language and the other resolves it (``generate:<path>:auto``). When both passed the
    pre-write checks before either recorded the file, both record it: the second must not
    fail on the unique ``generated_files.path``."""
    video = tmp_path / "Invented Film.mkv"
    video.write_bytes(b"video")
    target = tmp_path / "Invented Film.fr.learn.ass"
    both_checked, one_writer, write = (
        threading.Barrier(2, timeout=10),
        threading.Lock(),
        (outputs._write_atomic),
    )

    def write_once_both_checked(path: Path, data: bytes) -> None:
        both_checked.wait()
        with one_writer:  # the file writes in turn: only the records race
            write(path, data)

    monkeypatch.setattr(outputs, "_write_atomic", write_once_both_checked)
    cue_sets = []
    for _ in range(2):  # one cue set per job, saved one after another
        async with session_scope() as session:
            cue_sets.append(await save_cue_set(str(video), "fr", None, PLAN, [cue(0)], session))

    async def generate(cue_set_id: int) -> bytes:
        data = f"[Script Info] set {cue_set_id}".encode()
        async with session_scope() as session:
            await outputs.write_outputs(
                {target: data},
                video_path=video,
                language="fr",
                job_id=None,
                cue_set_id=cue_set_id,
                explicit=False,
                mm=MediaManagementSettings(),
                session=session,
                layouts={target: "inline"},
            )
        return data

    written = await asyncio.gather(*(generate(c) for c in cue_sets))
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(GeneratedFile)))
    assert [row.path for row in rows] == [str(target)]
    assert rows[0].sha256 in {hashlib.sha256(data).hexdigest() for data in written}
    assert rows[0].cue_set_id in cue_sets


async def test_concurrent_task_row_creation_succeeds(job_db: None) -> None:
    """The scheduler tick and ``GET /api/v1/system/tasks`` both create missing task rows."""
    names = [f"task-{i}" for i in range(4)]
    for name in names:  # a new task each round: the later rounds overlap on a warm pool
        scheduler.register_task(name, JobType.BACKUP, title="Back up", interval_minutes=60)
        await asyncio.gather(*(scheduler.ensure_rows() for _ in range(WRITERS)))
    async with session_scope() as session:
        assert sorted(await session.scalars(sa.select(ScheduledTask.name))) == names
