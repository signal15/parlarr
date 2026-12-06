"""Scheduled task ``cleanup`` (01-architecture.md section 4.11).

1. Prune job history: terminal jobs whose ``finished_at`` is older than
   ``jobs.history_retention_days`` are deleted (stage and batch rows cascade; ledger and blocklist
   rows keep their data with ``job_id`` NULL), and so are their work dirs.
2. Work dirs kept after failures and cancellations: delete those older than
   ``media_management.keep_failed_work_days``, then the oldest until all work dirs together are
   under ``media_management.work_dir_max_gb``. Dirs of queued, running and paused jobs are never
   touched. The same pass also runs whenever a job fails or is cancelled (``on_job_ended``).
"""

import asyncio
import os
import shutil
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs import payloads
from parlarr.jobs.context import JobContext, work_root
from parlarr.jobs.payloads import ACTIVE, TERMINAL
from parlarr.settings.sections.jobs import JobsSettings
from parlarr.settings.service import get_service

# Defaults of the `media_management` section (PR-10), used while that section does not exist.
KEEP_FAILED_WORK_DAYS = 7
WORK_DIR_MAX_GB = 5.0


class CleanupResult(CamelModel):
    pruned_jobs: int
    deleted_dirs: int
    freed_bytes: int


@dataclass
class WorkDir:
    job_id: int
    path: Path
    size: int
    modified: datetime


def _size(path: Path) -> int:
    total = 0
    for folder, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(folder) / name).lstat().st_size
            except OSError:
                continue  # removed while walking
    return total


def scan(root: Path) -> list[WorkDir]:
    """Every ``<job id>`` directory under the work root (other entries are left alone)."""
    if not root.is_dir():
        return []
    return [
        WorkDir(
            int(entry.name),
            entry,
            _size(entry),
            datetime.fromtimestamp(entry.stat().st_mtime, UTC),
        )
        for entry in root.iterdir()
        if entry.name.isdigit() and entry.is_dir() and not entry.is_symlink()
    ]


async def _media_limits() -> tuple[int, float]:
    try:
        section = await get_service().get_by_name("media_management")
    except NotFound:
        return KEEP_FAILED_WORK_DAYS, WORK_DIR_MAX_GB
    keep_days = getattr(section, "keep_failed_work_days", KEEP_FAILED_WORK_DAYS)
    return int(keep_days), float(getattr(section, "work_dir_max_gb", WORK_DIR_MAX_GB))


async def _is_active(job_id: int) -> bool:
    async with session_scope() as session:
        status = await session.scalar(sa.select(Job.status).where(Job.id == job_id))
    return status in ACTIVE


async def run(ctx: JobContext) -> CleanupResult:
    now = payloads.now()
    retention = get_service().get_cached(JobsSettings).history_retention_days
    async with session_scope() as session:
        pruned = set(
            await session.scalars(
                sa.delete(Job)
                .where(Job.status.in_(TERMINAL), Job.finished_at < now - timedelta(days=retention))
                .returning(Job.id)
            )
        )
    ctx.progress(stage="cleanup", stage_progress=0.3, overall=0.3, message="Job history pruned")
    await ctx.checkpoint()
    deleted, freed = await prune_work_dirs(pruned, ctx)
    return CleanupResult(pruned_jobs=len(pruned), deleted_dirs=deleted, freed_bytes=freed)


async def prune_work_dirs(
    pruned: Collection[int] = (), ctx: JobContext | None = None
) -> tuple[int, int]:
    """Step 2: delete the kept work dirs of ``pruned`` jobs, those older than
    ``keep_failed_work_days``, then the oldest until the total is under ``work_dir_max_gb``.
    Returns the number of dirs deleted and the bytes freed."""
    now = payloads.now()
    keep_days, max_gb = await _media_limits()
    dirs = await asyncio.to_thread(scan, work_root())
    async with session_scope() as session:
        rows = await session.execute(
            sa.select(Job.id, Job.status, Job.finished_at).where(
                Job.id.in_([d.job_id for d in dirs])
            )
        )
        jobs = {job_id: (status, finished) for job_id, status, finished in rows}
    total = sum(d.size for d in dirs)
    kept = [d for d in dirs if d.job_id not in jobs or jobs[d.job_id][0] not in ACTIVE]

    def age_of(work_dir: WorkDir) -> datetime:
        finished = jobs.get(work_dir.job_id, (None, None))[1]
        return finished or work_dir.modified

    kept.sort(key=age_of)  # oldest first
    expired = now - timedelta(days=keep_days)
    deleted = freed = 0
    for index, work_dir in enumerate(kept):
        too_big = total > max_gb * 1024**3
        if not (work_dir.job_id in pruned or age_of(work_dir) < expired or too_big):
            continue
        if ctx is not None:
            await ctx.checkpoint()
        if await _is_active(work_dir.job_id):  # retried since the scan: its run owns the dir
            continue
        await asyncio.to_thread(shutil.rmtree, work_dir.path, ignore_errors=True)
        deleted, freed, total = deleted + 1, freed + work_dir.size, total - work_dir.size
        if ctx is not None:
            share = 0.3 + 0.7 * (index + 1) / len(kept)
            ctx.progress(
                stage="cleanup", stage_progress=share, overall=share, message="Work folders"
            )
    return deleted, freed


_cap_running = False  # module flags, not an asyncio.Lock: a lock binds to one event loop
_cap_again = False


async def on_job_ended(_event: events.Event) -> None:
    """``job.failed`` and ``job.cancelled`` handler (subscribed by ``jobs.workers.start``): the job
    keeps its work dir, so the work-dir limits apply now instead of at the next scheduled run,
    which is up to 6 hours away (issue #120). Bursts (a bulk cancel) coalesce: events during a
    pass ask for one more pass, which sees every dir of the burst."""
    global _cap_running, _cap_again
    if _cap_running:
        _cap_again = True
        return
    _cap_running = True
    try:
        _cap_again = True
        while _cap_again:
            _cap_again = False
            await prune_work_dirs()
    finally:
        _cap_running = False
