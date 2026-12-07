"""The generate job end to end through the worker lanes: stage order, persisted stage state,
skipped stages, progress, outputs and the result (PR-10)."""

import json
import os
from typing import Any

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import ParlarrError
from parlarr.db.models.jobs import JobStage, UsageLedger
from parlarr.db.models.pipeline import CueSet, GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.context import work_dir_of
from parlarr.jobs.payloads import JobType, ProbePayload, RequestedBy
from parlarr.pipeline.runner import GENERATE_STAGES, STAGE_WEIGHTS, STAGES
from parlarr.pipeline.stages import StageId
from parlarr.pipeline.stages import write as write_stage
from tests.plugins.integrations import register_output
from tests.plugins.jobs import job_row, wait_status, wait_until
from tests.plugins.llm import ANTHROPIC_KEY, OPENAI_KEY, TEST_PRICES
from tests.plugins.pipeline import Pipeline

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]


async def stage_rows(job_id: int) -> dict[str, JobStage]:
    async with session_scope() as session:
        rows = await session.scalars(sa.select(JobStage).where(JobStage.job_id == job_id))
        return {row.stage: row for row in rows}


def test_stage_order_weights_and_registered_stages() -> None:
    assert [s.value for s in GENERATE_STAGES] == [
        "probe", "select", "transcribe", "acquire", "fuse", "segment", "clean", "translate",
        "transliterate", "verify", "render", "write",
    ]  # fmt: skip
    assert set(STAGE_WEIGHTS) == set(GENERATE_STAGES)
    assert StageId.FUSE in STAGES  # PR-18
    assert StageId.TRANSLITERATE in STAGES  # PR-22


async def test_generate_embedded_source_writes_learning_file(
    pipeline: Pipeline, event_log: type
) -> None:
    log = event_log(events.EventType.OUTPUT_WRITTEN, events.EventType.JOB_PROGRESS)
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr", source="embedded")
    assert job.status == "completed", (job.error_code, job.error_message)
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    text = output.read_bytes()
    assert text.startswith(b"\xef\xbb\xbf")  # utf-8-sig like the prototype
    assert job.result is not None
    assert job.result["source_kind"] == "embedded"
    assert job.result["outputs"] == [str(output)]
    assert job.result["cue_count"] == 28
    stages = await stage_rows(job.id)
    assert stages["transcribe"].status == "skipped"  # embedded text source
    assert stages["fuse"].status == "skipped"  # fuse applies to hybrid plans only
    assert stages["transliterate"].status == "skipped"  # French needs no line B
    for name in ("probe", "select", "acquire", "segment", "clean", "translate", "verify"):
        assert stages[name].status == "completed", name
    assert stages["select"].data["source"] == "embedded"

    # Removed on success, just after the worker records completion (which wait_status sees).
    async def work_dir_removed() -> bool:
        return not work_dir_of(job.id).exists()

    await wait_until(work_dir_removed)
    async with session_scope() as session:
        files = list(await session.scalars(sa.select(GeneratedFile)))
        cue_set = await session.get(CueSet, job.result["cue_set_id"])
    assert [f.path for f in files] == [str(output)]
    assert cue_set is not None and cue_set.is_current and cue_set.rendered_at is not None
    written = log.of(events.EventType.OUTPUT_WRITTEN)
    assert written[0]["files"][0]["path"] == str(output)
    progress = [p["overall"] for p in log.of(events.EventType.JOB_PROGRESS)]
    assert progress == sorted(progress)
    json.dumps(job.result)


async def test_work_dir_is_gone_before_the_completed_status_commits(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for the flaky "completed but the work dir still exists" assertion: the dir is
    removed by the completed transition's hook, which runs before the commit, so no observer can
    see both at once."""
    seen: dict[int, bool] = {}
    real = queue.transition

    async def spy(job_id: int, from_: Any, then: Any = None, **values: Any) -> Any:
        if values.get("status") != "completed":
            return await real(job_id, from_, then, **values)

        async def hook(session: Any, job: Any) -> None:
            await then(session, job)
            seen[job.id] = work_dir_of(job.id).exists()  # still inside the transaction

        return await real(job_id, from_, hook, **values)

    monkeypatch.setattr(queue, "transition", spy)
    job = await pipeline.generate(pipeline.media().video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert seen == {job.id: False}
    assert not work_dir_of(job.id).exists()


async def test_job_that_leaves_running_before_completing_keeps_its_work_dir(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If another actor (fail_stale_inline, say) moves the job off `running` just before the
    completed write, that write is rejected and the dir stays, so a retry resumes from it instead
    of paying for every stage again."""
    real = queue.transition
    rejected: list[Any] = []

    async def spy(job_id: int, from_: Any, then: Any = None, **values: Any) -> Any:
        if values.get("status") != "completed":
            return await real(job_id, from_, then, **values)
        await queue.update_job(job_id, ("running",), status="failed")
        rejected.append(result := await real(job_id, from_, then, **values))
        return result

    monkeypatch.setattr(queue, "transition", spy)
    job = await pipeline.generate(pipeline.media().video, language="fr")

    async def written() -> bool:
        return bool(rejected)

    await wait_until(written)
    assert rejected == [None]
    assert (await job_row(job.id)).status == "failed"
    assert work_dir_of(job.id).exists()


async def test_rerender_runs_only_render_and_write(pipeline: Pipeline) -> None:
    """A re-render (from a stored cue set) is an explicit regenerate: it replaces Parlarr's own
    unmodified output even with overwrite "never", without asking the LLM again."""
    media = pipeline.media()
    first = await pipeline.generate(media.video, language="fr")
    assert first.status == "completed", (first.error_code, first.error_message)
    assert first.result is not None
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    before = output.read_bytes()
    await pipeline.configure(output_style={"natural_color": "#FFFF00"})
    pipeline.anthropic.reset()
    again = await pipeline.generate(media.video, language="fr")
    assert (again.status, again.error_code) == ("failed", "output_exists")  # pre-flight
    assert pipeline.anthropic.calls_to("POST", "/v1/messages") == []
    assert output.read_bytes() == before
    rerender = await pipeline.generate(
        media.video, from_cue_set_id=first.result["cue_set_id"], language="fr"
    )
    assert rerender.status == "completed", (rerender.error_code, rerender.error_message)
    assert set(await stage_rows(rerender.id)) == {"render", "write"}
    assert pipeline.anthropic.calls_to("POST", "/v1/messages") == []
    assert output.read_bytes() != before
    assert rerender.result is not None
    assert rerender.result["cue_set_id"] == first.result["cue_set_id"]


async def test_failed_stage_is_marked_and_keeps_the_work_dir(pipeline: Pipeline) -> None:
    media = pipeline.media()
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    output.write_bytes(b"a file the user put there")
    job = await pipeline.generate(media.video, language="fr")
    assert (job.status, job.error_code) == ("failed", "output_exists")
    assert output.read_bytes() == b"a file the user put there"
    stages = await stage_rows(job.id)
    assert stages["select"].status == "failed"  # the output pre-flight
    assert "was not written by Parlarr" in (stages["select"].error or "")
    assert stages["probe"].status == "completed"
    assert work_dir_of(job.id).is_dir()
    # The stored snapshot is secret-free (section 4.6 step 1) and keeps the LLM settings.
    stored = (work_dir_of(job.id) / "settings.json").read_text(encoding="utf-8")
    assert job.snapshot is not None and "anthropic" in json.dumps(job.snapshot)
    for secret in (ANTHROPIC_KEY, OPENAI_KEY):
        assert secret not in json.dumps(job.snapshot)
        assert secret not in stored


async def ledger_costs() -> list[int | None]:
    async with session_scope() as session:
        return list(await session.scalars(sa.select(UsageLedger.cost_microusd)))


async def test_lesson10_a_local_server_runs_free_without_a_price_row(pipeline: Pipeline) -> None:
    """Issue #10: the OpenAI-compatible mock listens on loopback, so its model, which has no
    price row, costs nothing: the job neither pauses nor records calls without a cost."""
    local = {"provider": "openai_compatible", "model": "invented-local-model"}
    await pipeline.configure(translation={"models": {"translation": local}})
    job = await pipeline.generate(pipeline.media().video, language="fr", source="embedded")
    assert job.status == "completed", (job.pause_reason, job.error_message)
    costs = await ledger_costs()
    assert costs and all(cost == 0 for cost in costs)


async def test_lesson10_unknown_price_pause_names_the_model_and_resume_reads_new_prices(
    pipeline: Pipeline,
) -> None:
    """Issue #10: the pause names the model without a price; once the user adds its price, a
    plain Resume runs the job at that price (the price table is read live, not from the job's
    settings snapshot)."""
    unpriced = {"provider": "anthropic", "model": "claude-invented-unpriced"}
    await pipeline.configure(translation={"models": {"translation": unpriced}})
    job = await pipeline.generate(pipeline.media().video, language="fr", source="embedded")
    assert (job.status, job.pause_reason, job.current_stage) == (
        "paused",
        "price_unknown",
        "translate",
    )
    assert job.progress_message == "No price for claude-invented-unpriced in the price table"
    row = {"provider": "anthropic", "model": "claude-invented-*"}
    rates = {"input_per_mtok_usd": 3.0, "output_per_mtok_usd": 15.0}
    await pipeline.configure(translation={"price_table": [*TEST_PRICES, row | rates]})
    await queue.resume(job.id)
    job = await wait_status(job.id, "completed", "paused", "failed", timeout=60)
    assert job.status == "completed", (job.pause_reason, job.error_message)
    costs = await ledger_costs()
    assert costs and all(cost is not None and cost > 0 for cost in costs)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write to any folder")
async def test_unwritable_video_folder_fails_before_any_paid_stage(pipeline: Pipeline) -> None:
    """Issue #7: when PUID:PGID cannot write into the video's folder, the select pre-flight
    fails the job with ``output_not_writable`` before transcription or translation is paid."""
    media = pipeline.media()
    folder = media.video.parent
    folder.chmod(0o555)
    try:
        job = await pipeline.generate(media.video, language="fr")
    finally:
        folder.chmod(0o755)
    assert (job.status, job.error_code) == ("failed", "output_not_writable")
    assert "PUID and PGID" in (job.error_message or "")
    stages = await stage_rows(job.id)
    assert (stages["probe"].status, stages["select"].status) == ("completed", "failed")
    assert {stages[s].status for s in ("transcribe", "translate", "write")} == {"pending"}
    assert not pipeline.whisper.calls
    assert not pipeline.anthropic.calls_to("POST", "/v1/messages")
    assert job.cost_microusd == 0


@pytest.mark.parametrize(
    ("own", "code"), [(False, "output_exists"), (True, "output_modified")], ids=["user", "edited"]
)
async def test_write_refuses_a_file_that_appeared_after_the_preflight(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch, own: bool, code: str
) -> None:
    """The select pre-flight passed, then (while the paid stages ran) the user dropped a file
    at the target or edited Parlarr's own file: the write stage repeats the checks and fails
    the job without touching the file."""
    media = pipeline.media()
    video = media.video.resolve()
    output = video.with_name(f"{video.stem}.fr.learn.ass")
    if own:
        await register_output(video, ".fr.learn.ass", b"Parlarr's output")
    original = write_stage.write_outputs

    async def user_acts_first(*args: Any, **kwargs: Any) -> Any:
        output.write_bytes(b"the user's file")
        return await original(*args, **kwargs)

    monkeypatch.setattr(write_stage, "write_outputs", user_acts_first)
    job = await pipeline.generate(video, language="fr", regenerate=own)
    assert (job.status, job.error_code) == ("failed", code)
    stages = await stage_rows(job.id)
    assert stages["select"].status == "completed"
    assert stages["translate"].status == "completed"
    assert stages["write"].status == "failed"
    assert output.read_bytes() == b"the user's file"


async def test_retry_adopts_the_file_its_crashed_write_left(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is replaced but the registry commit fails: the retried job (same work dir)
    recognises its own bytes from write_intent.json and registers them."""
    media = pipeline.media()
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    original = write_stage.write_outputs

    async def crash_after_replace(*args: Any, **kwargs: Any) -> Any:
        await original(*args, **kwargs)
        raise ParlarrError("database went away", code="internal_error")

    monkeypatch.setattr(write_stage, "write_outputs", crash_after_replace)
    job = await pipeline.generate(media.video, language="fr")
    assert (job.status, job.error_code) == ("failed", "internal_error")
    assert output.is_file()
    async with session_scope() as session:
        assert await session.scalar(sa.select(GeneratedFile)) is None
    monkeypatch.setattr(write_stage, "write_outputs", original)
    await queue.retry(job.id)
    job = await wait_status(job.id, "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    async with session_scope() as session:
        assert [f.path for f in await session.scalars(sa.select(GeneratedFile))] == [str(output)]


async def test_retry_never_adopts_a_strangers_identical_file(pipeline: Pipeline) -> None:
    """A file Parlarr cannot account for that holds exactly the new bytes is output_exists, and
    the failed attempt records no intent for it, so a retry cannot adopt (and later delete) it."""
    media = pipeline.media()
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    first = await pipeline.generate(media.video, language="fr")
    assert first.status == "completed", (first.error_code, first.error_message)
    async with session_scope() as session:
        await session.execute(sa.delete(GeneratedFile))
    job = await pipeline.generate(media.video, language="fr")
    assert (job.status, job.error_code) == ("failed", "output_exists")
    await queue.retry(job.id)
    job = await wait_status(job.id, "completed", "failed", timeout=60)
    assert (job.status, job.error_code) == ("failed", "output_exists")
    assert output.is_file()
    async with session_scope() as session:
        assert await session.scalar(sa.select(GeneratedFile)) is None


async def test_probe_job_stores_metadata_verdicts(pipeline: Pipeline) -> None:
    media = pipeline.media()
    ref = await queue.enqueue(
        JobType.PROBE,
        ProbePayload(video_path=str(media.video)),
        title="probe",
        requested_by=RequestedBy.SYSTEM,
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["video_path"] == str(media.video)
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, str(media.video))
    assert row is not None and set(row.verdicts) == {"fr"}  # the learning languages
    outside = await queue.enqueue(
        JobType.PROBE,
        ProbePayload(video_path="/etc/hosts"),
        title="probe",
        requested_by=RequestedBy.SYSTEM,
    )
    failed = await wait_status(outside.id, "completed", "failed")
    assert (failed.status, failed.error_code) == ("failed", "path_not_allowed")
