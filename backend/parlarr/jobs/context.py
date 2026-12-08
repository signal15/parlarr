"""The job context handed to handlers, its exceptions and the registry of running jobs
(02-contracts.md section 8.4, 01-architecture.md sections 4.5 to 4.9 and 4.11)."""

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Protocol

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.config import load_bootstrap
from parlarr.core.models import CamelModel
from parlarr.core.redact import redact
from parlarr.db.models.jobs import Job, JobBatch, JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import costs, payloads, resources
from parlarr.jobs.costs import BudgetDecision, BudgetScope, UsageEntry
from parlarr.jobs.payloads import JOB_TYPES, JobType, PauseReason, Resource, StageStatus
from parlarr.translate.base import TokenUsage

log = logging.getLogger(__name__)

EVENT_INTERVAL_S = 0.5  # job.progress at most every 500 ms per job (section 4.9)
DB_INTERVAL_S = 2.0  # progress written to the jobs row at most every 2 s
ETA_MIN_PROGRESS = 0.05  # progress below 5 % (of the run, or of a stage) gives no rate yet


class JobCancelled(Exception): ...


class JobPauseRequested(Exception): ...


class ShutdownRequested(Exception): ...


class BudgetPaused(Exception):
    def __init__(
        self,
        reason: PauseReason,
        decision: BudgetDecision | None = None,
        model: str | None = None,  # the model the estimate was for (names it in price_unknown)
    ) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.decision = decision
        self.model = model


class StageState(CamelModel):
    stage: str
    position: int
    status: StageStatus
    attempt: int
    data: dict[str, Any] | None


class BatchState(CamelModel):
    batch_index: int
    status: StageStatus
    first_item: int
    last_item: int
    attempt: int


class JobContext(Protocol):
    job_id: int
    job_type: JobType
    payload: CamelModel
    attempt: int
    title: str

    @property
    def work_dir(self) -> Path: ...  # /config/work/<job id>, created on first access
    @property
    def snapshot(self) -> dict[str, Any] | None: ...
    async def save_snapshot(self, data: dict[str, Any]) -> None: ...
    def progress(
        self,
        *,
        stage: str | None,
        stage_progress: float,
        overall: float,
        message: str = "",
        done: int | None = None,
        total: int | None = None,
    ) -> None: ...  # throttled (01-architecture §4.9)
    # Expected seconds of the stages still to run (generate: the pre-run estimate); seeds the ETA.
    def set_estimate(self, stage_seconds: Mapping[str, float]) -> None: ...
    # raises JobCancelled / JobPauseRequested / ShutdownRequested
    async def checkpoint(self) -> None: ...
    def resource(self, name: Resource) -> AbstractAsyncContextManager[None]: ...
    async def ensure_budget(  # raises BudgetPaused
        self, estimate_microusd: int | None, model: str | None = None
    ) -> None: ...
    async def record_usage(self, entry: UsageEntry) -> int | None: ...  # returns cost_microusd
    def warn(self, code: str, message: str, *, stage: str | None = None) -> None: ...
    def drop_warning(self, code: str) -> None: ...  # removes every warning with that code
    async def stages(self) -> list[StageState]: ...
    async def init_stages(self, stages: Sequence[str]) -> None: ...  # idempotent
    async def set_stage(
        self,
        stage: str,
        status: StageStatus,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None: ...
    async def batches(self, stage: str) -> list[BatchState]: ...
    async def plan_batches(
        self, stage: str, ranges: Sequence[tuple[int, int]]
    ) -> list[BatchState]: ...  # idempotent
    async def set_batch(
        self,
        stage: str,
        index: int,
        status: StageStatus,
        *,
        usage: TokenUsage | None = None,
        cost_microusd: int | None = None,
        error: str | None = None,
    ) -> None: ...


def work_root() -> Path:
    return load_bootstrap().work_dir


def work_dir_of(job_id: int) -> Path:
    return work_root() / str(job_id)


def write_json_atomic(path: Path, data: Any) -> None:
    """Temp file in the same directory, then ``os.replace`` (never a half-written file)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".parlarr-tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


_PAUSE_REASONS = {
    BudgetScope.JOB: PauseReason.BUDGET_JOB,
    BudgetScope.DAILY: PauseReason.BUDGET_DAILY,
    BudgetScope.MONTHLY: PauseReason.BUDGET_MONTHLY,
    None: PauseReason.PRICE_UNKNOWN,
}


class WorkerContext:
    """``JobContext`` of one run of one job (worker lane or ``run_inline``)."""

    def __init__(
        self, job: Job, *, on_progress: Callable[[events.JobProgress], None] | None = None
    ) -> None:
        self.job_id = job.id
        self.job_type = JobType(job.type)
        self.payload: CamelModel = JOB_TYPES[self.job_type][1].model_validate(job.payload)
        self.attempt = job.attempt
        self.max_attempts = job.max_attempts
        self.title = job.title
        self._snapshot = job.snapshot
        self._cost = job.cost_microusd
        self._on_progress = on_progress
        # Signals from the queue API and the worker lanes, read by checkpoint().
        self.cancel_requested = job.cancel_requested
        self.pause_requested = job.pause_requested
        self.shutdown_requested = False
        # True when cancelling the task means "cancel the job" (grace timeout, CLI interrupt);
        # False when it means "stop for shutdown, recover at the next start".
        self.cancel_task_cancels_job = False
        self.task: asyncio.Task[Any] | None = None
        self._grace: asyncio.TimerHandle | None = None
        # Progress state; written to the jobs row by flush().
        self.stage = job.current_stage
        self.stage_progress = 0.0
        self.overall = job.progress
        self._overall_at_start = job.progress  # ETA counts the progress of this run only
        self.message = job.progress_message or ""
        self.done: int | None = None
        self.total: int | None = None
        self.eta_s: int | None = None
        self._estimate: dict[str, float] | None = None  # set_estimate: seconds per stage to run
        self.warnings: list[dict[str, Any]] = list(job.warnings or [])
        self._positions: dict[str, int] = {}
        self._started = payloads.monotonic()
        self._reported = self._started  # time of the last progress report
        self._stage_started = self._started
        self._stage_base = 0.0  # fraction of the current stage done before this run
        # Stage progress of the first report of the current stage in this run that gained over
        # the stage's start. The stage keeps its estimate until it has gained ETA_MIN_PROGRESS
        # beyond this report, so one early milestone, or two parallel batches that finish
        # together, give no rate; the rate itself is measured from the stage's start.
        self._first_gain: float | None = None
        self._last_event = float("-inf")
        self._last_db = payloads.monotonic()
        self._dirty = False

    # --- signals ---

    def request_cancel(self, grace_s: float) -> None:
        """Ask the handler to stop at its next checkpoint; cancel its task after ``grace_s``."""
        self.cancel_requested = True
        if self._grace is None and self.task is not None:
            self._grace = asyncio.get_running_loop().call_later(grace_s, self._force_cancel)

    def _force_cancel(self) -> None:
        if self.task is not None and not self.task.done():
            log.warning("job %s ignored the cancel request; cancelling it", self.job_id)
            self.cancel_task_cancels_job = True
            self.task.cancel()

    def close(self) -> None:
        if self._grace is not None:
            self._grace.cancel()
        costs.service.release(self.job_id)  # the rest of this run's budget reservation

    async def checkpoint(self) -> None:
        if self._dirty and payloads.monotonic() - self._last_db >= DB_INTERVAL_S:
            await self.flush()
        if self.cancel_requested:
            raise JobCancelled
        if self.pause_requested:
            raise JobPauseRequested
        if self.shutdown_requested:
            raise ShutdownRequested
        await asyncio.sleep(0)

    # --- work dir and snapshot ---

    @property
    def work_dir(self) -> Path:
        path = work_dir_of(self.job_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def snapshot(self) -> dict[str, Any] | None:
        return self._snapshot

    async def save_snapshot(self, data: dict[str, Any]) -> None:
        """Store the settings snapshot on the job and a copy as ``settings.json`` in the work
        dir (for debugging, section 4.11)."""
        async with session_scope() as session:
            await session.execute(sa.update(Job).where(Job.id == self.job_id).values(snapshot=data))
        self._snapshot = data
        await asyncio.to_thread(write_json_atomic, self.work_dir / "settings.json", data)

    # --- progress ---

    def progress(
        self,
        *,
        stage: str | None,
        stage_progress: float,
        overall: float,
        message: str = "",
        done: int | None = None,
        total: int | None = None,
    ) -> None:
        now = payloads.monotonic()
        if stage != self.stage:
            self._stage_started, self._stage_base, self._first_gain = now, 0.0, None
        # A report that gained nothing over the stage's start (the runner's 0.0 when a stage
        # starts) is not the first gain.
        if self._first_gain is None and stage_progress > self._stage_base:
            self._first_gain = stage_progress
        self.stage, self.stage_progress, self.overall = stage, stage_progress, overall
        self.message, self.done, self.total = message, done, total
        self._reported = now
        self.eta_s = self._eta()
        self._dirty = True
        self._publish()

    def set_estimate(self, stage_seconds: Mapping[str, float]) -> None:
        self._estimate = dict(stage_seconds)
        self.eta_s = self._eta()
        self._dirty = True

    def _eta(self) -> int | None:
        """Seconds left (01-architecture.md section 4.9, issue #174), never negative.

        With an estimate (``set_estimate``) the stages still to run take their estimated time,
        and the current stage counts its own estimate down until it has gained
        ``ETA_MIN_PROGRESS`` beyond its first report in this run that gained over the stage's
        start (so the runner's 0.0 at stage start, one early milestone such as select's 0.2
        before the Bazarr search, and two parallel translate batches that finish together keep
        the estimate); from then on its rate since the stage started in this run (over the
        progress gained above the part an earlier run did) projects its end. Never None. Without an
        estimate: the progress rate of this run once the job is ``ETA_MIN_PROGRESS`` done, else
        None. Rates project from the last report and count down after it, so ``tick`` shows a
        long request with no progress shrinking."""
        now = payloads.monotonic()
        since = now - self._reported
        if self._estimate is None:
            gained = self.overall - self._overall_at_start  # a resumed run started above 0
            if self.overall < ETA_MIN_PROGRESS or gained <= 0:
                return None
            left = (self._reported - self._started) * (1 - self.overall) / gained - since
            return round(max(left, 0.0))
        later = sum(s for stage, s in self._estimate.items() if stage != self.stage)
        left = 0.0  # a finished stage (set_stage drops it)
        if self.stage in self._estimate:
            p, base, first = self.stage_progress, self._stage_base, self._first_gain
            if first is not None and p - max(first, base) >= ETA_MIN_PROGRESS:  # so p > base
                left = (self._reported - self._stage_started) * (1 - p) / (p - base) - since
            else:  # the part an earlier run left over
                expected = self._estimate[self.stage] * (1 - self._stage_base)
                left = expected - (now - self._stage_started)
        return round(max(left, 0.0) + later)

    def _publish(self) -> None:
        """A ``job.progress`` event with the current state, at most every 500 ms."""
        now = payloads.monotonic()
        if now - self._last_event < EVENT_INTERVAL_S:
            return
        self._last_event = now
        stage = self.stage
        position = self._positions.get(stage) if stage else None
        event = events.JobProgress(
            job_id=self.job_id,
            status=payloads.JobStatus.RUNNING,
            stage=stage,
            stage_index=position,
            stage_count=len(self._positions) or None,
            stage_progress=self.stage_progress,
            overall=self.overall,
            message=self.message,
            done=self.done,
            total=self.total,
            eta_seconds=self.eta_s,
            cost_usd=costs.to_usd(self._cost),
        )
        events.bus.publish(events.EventType.JOB_PROGRESS, event)
        if self._on_progress is not None:
            self._on_progress(event)

    async def tick(self) -> None:
        """Write and publish a changed ETA between progress reports, at most every
        ``DB_INTERVAL_S``; ``workers.execute`` calls it while the handler runs, so the ETA
        counts down during one long request (a remote transcription, one LLM batch)."""
        if payloads.monotonic() - self._last_db < DB_INTERVAL_S:
            return
        if self._dirty or self._eta() != self.eta_s:
            await self.flush()
            self._publish()

    def state_values(self) -> dict[str, Any]:
        """Progress columns of the jobs row."""
        return {
            "current_stage": self.stage,
            "progress": self.overall,
            "progress_message": self.message or None,
            "eta_s": self.eta_s,
            "warnings": self.warnings,
        }

    async def flush(self) -> None:
        self.eta_s = self._eta()
        async with session_scope() as session:
            await session.execute(
                sa.update(Job)
                .where(Job.id == self.job_id)
                .values(updated_at=payloads.now(), **self.state_values())
            )
            if self.stage:
                await session.execute(
                    sa.update(JobStage)
                    .where(
                        JobStage.job_id == self.job_id,
                        JobStage.stage == self.stage,
                        JobStage.status == StageStatus.RUNNING,
                    )
                    .values(progress=self.stage_progress, message=self.message or None)
                )
        self._dirty = False
        self._last_db = payloads.monotonic()

    def warn(self, code: str, message: str, *, stage: str | None = None) -> None:
        message = redact(message)
        log.warning("job %s warning %s: %s", self.job_id, code, message)
        self.warnings = [*self.warnings, {"code": code, "message": message, "stage": stage}]
        self._dirty = True

    def drop_warning(self, code: str) -> None:
        self.warnings = [w for w in self.warnings if w["code"] != code]
        self._dirty = True

    # --- resources and money ---

    def resource(self, name: Resource) -> AbstractAsyncContextManager[None]:
        return resources.limiter(name)

    async def ensure_budget(self, estimate_microusd: int | None, model: str | None = None) -> None:
        decision = await costs.service.check(
            job_id=self.job_id, estimate_microusd=estimate_microusd, reserve=True
        )
        if not decision.allowed:
            raise BudgetPaused(_PAUSE_REASONS[decision.scope], decision, model)

    async def record_usage(self, entry: UsageEntry) -> int | None:
        cost = await costs.service.record(entry.model_copy(update={"job_id": self.job_id}))
        self._cost += cost or 0
        return cost

    # --- stages and batches ---

    async def stages(self) -> list[StageState]:
        async with session_scope() as session:
            rows = await session.scalars(
                sa.select(JobStage)
                .where(JobStage.job_id == self.job_id)
                .order_by(JobStage.position)
            )
            found = [
                StageState(
                    stage=r.stage,
                    position=r.position,
                    status=StageStatus(r.status),
                    attempt=r.attempt,
                    data=r.data,
                )
                for r in rows
            ]
        self._positions = {s.stage: s.position for s in found}
        return found

    async def init_stages(self, stages: Sequence[str]) -> None:
        existing = {s.stage for s in await self.stages()}
        async with session_scope() as session:
            for position, stage in enumerate(stages):
                if stage not in existing:
                    session.add(
                        JobStage(
                            job_id=self.job_id,
                            stage=stage,
                            position=position,
                            status=StageStatus.PENDING,
                        )
                    )
        self._positions = {**{s: i for i, s in enumerate(stages)}, **self._positions}

    async def set_stage(
        self,
        stage: str,
        status: StageStatus,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status}
        now = payloads.now()
        if status is StageStatus.RUNNING:
            values |= {"started_at": now, "finished_at": None, "attempt": JobStage.attempt + 1}
            values["message"] = None
            # A stage starts without the message of the stage before it (issue #97).
            self.stage, self.message, self.done, self.total = stage, "", None, None
            self.stage_progress, self._stage_base, self._first_gain = 0.0, 0.0, None
            self._stage_started = payloads.monotonic()
        elif status is StageStatus.PENDING:
            values |= {"started_at": None, "finished_at": None, "progress": 0.0}
        else:
            values["finished_at"] = now
            if status is not StageStatus.FAILED:
                values["progress"] = 1.0
            if stage == self.stage:  # its own last message, even when no flush has written it
                values["message"] = self.message or None
            if self._estimate is not None:
                self._estimate.pop(stage, None)  # no time left in an ended stage
        if data is not None:
            values["data"] = data
        # A stage row's error describes its latest attempt only (issue #14): every status but
        # failed clears the error of an earlier attempt.
        values["error"] = None if error is None else redact(error)
        async with session_scope() as session:
            await session.execute(
                sa.update(JobStage)
                .where(JobStage.job_id == self.job_id, JobStage.stage == stage)
                .values(**values)
            )
        await self.flush()  # always at stage boundaries

    async def batches(self, stage: str) -> list[BatchState]:
        async with session_scope() as session:
            rows = await session.scalars(
                sa.select(JobBatch)
                .where(JobBatch.job_id == self.job_id, JobBatch.stage == stage)
                .order_by(JobBatch.batch_index)
            )
            return [
                BatchState(
                    batch_index=r.batch_index,
                    status=StageStatus(r.status),
                    first_item=r.first_item,
                    last_item=r.last_item,
                    attempt=r.attempt,
                )
                for r in rows
            ]

    async def plan_batches(self, stage: str, ranges: Sequence[tuple[int, int]]) -> list[BatchState]:
        """Store batch boundaries once; later calls return the stored plan unchanged."""
        existing = await self.batches(stage)
        if existing:
            if stage == self.stage:  # the ETA rates only the batches this run does
                done = sum(b.status is StageStatus.COMPLETED for b in existing)
                self._stage_base = done / len(existing)
            return existing
        async with session_scope() as session:
            for index, (first, last) in enumerate(ranges):
                session.add(
                    JobBatch(
                        job_id=self.job_id,
                        stage=stage,
                        batch_index=index,
                        status=StageStatus.PENDING,
                        first_item=first,
                        last_item=last,
                    )
                )
        return await self.batches(stage)

    async def set_batch(
        self,
        stage: str,
        index: int,
        status: StageStatus,
        *,
        usage: TokenUsage | None = None,
        cost_microusd: int | None = None,
        error: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status, "updated_at": payloads.now()}
        if status is StageStatus.RUNNING:
            values["attempt"] = JobBatch.attempt + 1
        if usage is not None:
            values |= {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cached_tokens": usage.cached_input_tokens,
            }
        if cost_microusd is not None:
            values["cost_microusd"] = cost_microusd
        if error is not None:
            values["error"] = redact(error)
        async with session_scope() as session:
            await session.execute(
                sa.update(JobBatch)
                .where(
                    JobBatch.job_id == self.job_id,
                    JobBatch.stage == stage,
                    JobBatch.batch_index == index,
                )
                .values(**values)
            )
        await self.flush()  # always at batch boundaries


# Contexts of the jobs this process is running, by job id (cancel, pause and shutdown signals).
RUNNING: dict[int, WorkerContext] = {}
