"""Revision ``pr09_jobs`` (01-architecture.md section 3.3): tables, up/down migration and the
blocklist's partial unique index, on SQLite and PostgreSQL (PR-09 acceptance 10)."""

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from parlarr.db import migrate
from parlarr.db.models.jobs import BlocklistEntry
from parlarr.db.session import session_scope
from parlarr.settings.registry import load_sections
from parlarr.settings.sections.budgets import BudgetsSettings
from parlarr.settings.sections.jobs import JobsSettings

pytestmark = pytest.mark.anyio

JOB_TABLES = {"jobs", "job_stages", "job_batches", "blocklist", "usage_ledger", "scheduled_tasks"}


async def table_names(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        return set(await connection.run_sync(lambda c: sa.inspect(c).get_table_names()))


async def test_pr09_upgrade_and_downgrade(engine: AsyncEngine) -> None:
    await migrate.upgrade(engine, "pr09_jobs")
    assert await table_names(engine) >= JOB_TABLES
    await migrate.downgrade(engine, "pr03_core")
    assert not await table_names(engine) & JOB_TABLES
    await migrate.upgrade(engine, "pr09_jobs")
    assert await table_names(engine) >= JOB_TABLES


async def add(video_path: str, language: str | None) -> None:
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=video_path, language=language, reason="test"))


async def test_second_all_languages_blocklist_row_is_rejected(job_db: None) -> None:
    """A§3.3 / D-A22: NULLs are distinct in the plain unique constraint, so the partial index
    must reject a second "all languages" row for the same path."""
    await add("/media/a.mkv", None)
    with pytest.raises(IntegrityError):
        await add("/media/a.mkv", None)
    await add("/media/a.mkv", "fr")
    with pytest.raises(IntegrityError):
        await add("/media/a.mkv", "fr")
    await add("/media/b.mkv", None)  # other paths are independent


def test_jobs_and_budgets_sections_match_section_6_2() -> None:
    sections = load_sections()
    jobs, budgets = sections["jobs"], sections["budgets"]
    assert (jobs.tab, jobs.order, budgets.tab, budgets.order) == ("general", 20, "translation", 30)
    assert JobsSettings().model_dump(by_alias=False) == {
        "max_concurrent_jobs": 2,
        "probe_workers": 2,
        "ffmpeg_limit": 2,
        "transcription_limit": 1,
        "translation_limit": 4,
        "max_attempts": 3,
        "retry_delays_s": [60, 300, 1800],
        "cancel_grace_s": 30,
        "history_retention_days": 90,
    }
    assert BudgetsSettings().model_dump(by_alias=False) == {
        "job_limit_usd": 10.0,
        "daily_limit_usd": 25.0,
        "monthly_limit_usd": 200.0,
        "pause_on_unknown_price": True,
        "auto_resume": True,
    }
    with pytest.raises(ValidationError):
        JobsSettings(max_concurrent_jobs=9)
    with pytest.raises(ValidationError):
        JobsSettings(retry_delays_s=[])
    with pytest.raises(ValidationError):
        JobsSettings(retry_delays_s=[7 * 86400 + 1])  # SEC-20: bounded items
    with pytest.raises(ValidationError):
        JobsSettings(retry_delays_s=[60] * 11)  # and a bounded list
    assert JobsSettings(retry_delays_s=[0, 7 * 86400]).retry_delays_s == [0, 604800]
    with pytest.raises(ValidationError):
        BudgetsSettings(daily_limit_usd=-1)
