"""Housekeeping job handlers and their scheduled tasks, registered from ``api/lifespan.py``
(01-architecture.md section 2.1 step 9)."""

from parlarr.jobs import registry, scheduler
from parlarr.jobs.maintenance import backup, cleanup, model_check, updates, usage
from parlarr.jobs.payloads import JobType


def register() -> None:
    registry.register(JobType.CLEANUP, cleanup.run)
    scheduler.register_task(
        "cleanup",
        JobType.CLEANUP,
        title="Clean up work folders and job history",
        interval_minutes=6 * 60,
    )
    registry.register(JobType.BACKUP, backup.run)
    scheduler.register_task(
        "backup",
        JobType.BACKUP,
        title="Back up the database and settings",
        interval_minutes=backup.interval_minutes(),
    )
    registry.register(JobType.UPDATE_CHECK, updates.run)
    # The first check runs shortly after the first start-up, not a day later.
    scheduler.register_task(
        "update_check",
        JobType.UPDATE_CHECK,
        title="Check for updates",
        interval_minutes=24 * 60,
        first_run_minutes=updates.FIRST_CHECK_MINUTES,
    )
    registry.register(JobType.USAGE_PING, usage.run)
    # Brief D22: a few minutes after the first start-up, then daily with up to an hour of jitter.
    scheduler.register_task(
        usage.TASK_NAME,
        JobType.USAGE_PING,
        title="Send anonymous usage data",
        interval_minutes=usage.INTERVAL_MINUTES,
        first_run_minutes=usage.FIRST_PING_MINUTES,
        jitter_minutes=usage.JITTER_MINUTES,
    )
    registry.register(JobType.MODEL_CHECK, model_check.run)
    # Issue #11: daily, and at once after every save of the translation settings.
    scheduler.register_task(
        model_check.TASK_NAME,
        JobType.MODEL_CHECK,
        title="Check the translation models",
        interval_minutes=model_check.INTERVAL_MINUTES,
        first_run_minutes=model_check.FIRST_CHECK_MINUTES,
        rerun_on=("translation",),
    )
