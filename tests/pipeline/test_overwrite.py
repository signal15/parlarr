"""The overwrite policy around a whole generate job (01-architecture.md section 5, issue #121):
the output pre-flight runs before any paid stage, and a replacing run removes Parlarr's own
outputs of an earlier file pattern."""

import pytest
import sqlalchemy as sa

from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.jobs.payloads import GeneratePayload, RequestedBy
from parlarr.pipeline.select import output_refusal
from tests.pipeline.test_runner import stage_rows
from tests.plugins.integrations import register_output
from tests.plugins.pipeline import Pipeline

pytestmark = pytest.mark.anyio

TRANSCRIBE = "/v1/audio/transcriptions"
OLD_PATTERN = "{base}.{lang3}.{native}.learn.{layout}.ass"


async def registry() -> set[str]:
    async with session_scope() as session:
        return set(await session.scalars(sa.select(GeneratedFile.path)))


@pytest.mark.parametrize(
    ("case", "regenerate", "code", "reason"),
    [
        ("foreign", False, "output_exists", "was not written by Parlarr"),
        ("foreign", True, "output_exists", "was not written by Parlarr"),
        ("edited", True, "output_modified", "was edited since Parlarr wrote it"),
        ("own", False, "output_exists", "regenerate or allow replacing own files"),
    ],
    ids=["user-file", "user-file-regenerate", "edited-own-file", "own-file-never"],
)
async def test_lesson10_preflight_stops_the_job_before_any_paid_stage(
    pipeline: Pipeline, case: str, regenerate: bool, code: str, reason: str
) -> None:
    """A file the job could not write fails it in ``select``: no transcription request, no LLM
    request, cost 0, and the file is left as it was. An explicit regenerate (the Bazarr hook's
    kind of job) still never replaces a file Parlarr did not write or one somebody edited."""
    media = pipeline.media()
    video = media.video.resolve()
    target = video.with_name(f"{video.stem}.fr.learn.ass")
    if case == "foreign":
        target.write_bytes(b"the user's own subtitle")
    else:
        await register_output(video, ".fr.learn.ass", b"Parlarr's output")
        if case == "edited":
            target.write_bytes(b"edited by the user")
    before = target.read_bytes()
    job = await pipeline.generate(
        video,
        language="fr",
        source="whisper",
        regenerate=regenerate,
        requested_by=RequestedBy.WEBHOOK if regenerate else RequestedBy.API,
    )
    assert (job.status, job.error_code) == ("failed", code)
    assert reason in (job.error_message or "")
    stages = await stage_rows(job.id)
    assert stages["select"].status == "failed"
    for paid in ("transcribe", "fuse", "translate", "verify"):
        assert stages[paid].status == "pending", paid
    assert pipeline.whisper.calls_to("POST", TRANSCRIBE) == []
    assert pipeline.anthropic.calls_to("POST", "/v1/messages") == []
    assert job.cost_microusd == 0
    assert target.read_bytes() == before


async def test_preflight_lets_a_regenerate_replace_own_files(pipeline: Pipeline) -> None:
    media = pipeline.media()
    video = media.video.resolve()
    target = await register_output(video, ".fr.learn.ass", b"Parlarr's output")
    job = await pipeline.generate(video, language="fr", regenerate=True)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert target.read_bytes() != b"Parlarr's output"
    assert pipeline.anthropic.calls_to("POST", "/v1/messages")  # the paid stages ran


async def test_regenerate_after_a_pattern_change_removes_the_old_outputs(
    pipeline: Pipeline,
) -> None:
    """Changing ``file_pattern`` and generating again without regenerate leaves both files under
    overwrite "never"; the explicit regenerate then removes Parlarr's own file of the old pattern
    and keeps the user's files."""
    media = pipeline.media()
    video = media.video.resolve()
    await pipeline.configure(media_management={"file_pattern": OLD_PATTERN})
    first = await pipeline.generate(video, language="fr")
    assert first.status == "completed", (first.error_code, first.error_message)
    old = video.with_name(f"{video.stem}.fre.en.learn.inline.ass")
    assert await registry() == {str(old)}
    edited = await register_output(video, ".fre.en.learn.column.ass", b"original")
    edited.write_bytes(b"edited by the user")
    user = video.with_name(f"{video.stem}.fr.learn.notes.txt")
    user.write_bytes(b"the user's own file")

    await pipeline.configure(media_management={"file_pattern": "{base}.{lang}.learn.ass"})
    new = video.with_name(f"{video.stem}.fr.learn.ass")
    second = await pipeline.generate(video, language="fr")
    assert second.status == "completed", (second.error_code, second.error_message)
    assert old.is_file() and new.is_file()  # no replacing allowed: nothing removed
    third = await pipeline.generate(video, language="fr", regenerate=True)
    assert third.status == "completed", (third.error_code, third.error_message)
    assert new.is_file() and not old.exists()
    assert edited.read_bytes() == b"edited by the user"
    assert user.read_bytes() == b"the user's own file"
    assert await registry() == {str(new)}  # the edited file is the user's now


async def test_output_refusal_leaves_what_it_cannot_judge_to_the_job(pipeline: Pipeline) -> None:
    """The enqueue-time check answers only when it knows the language and the path is inside a
    library root; otherwise the job decides (path_not_allowed, or its pre-flight in select)."""
    video = pipeline.media().video.resolve()
    video.with_name(f"{video.stem}.fr.learn.ass").write_bytes(b"the user's own subtitle")
    refusal = await output_refusal(GeneratePayload(video_path=str(video), language="fr"))
    assert refusal is not None and "was not written by Parlarr" in refusal
    assert await output_refusal(GeneratePayload(video_path=str(video))) is None
    outside = GeneratePayload(video_path="/nonexistent-root/Invented.mkv", language="fr")
    assert await output_refusal(outside) is None


async def test_an_inline_regenerate_keeps_the_column_file_of_both(pipeline: Pipeline) -> None:
    """The cleanup of an earlier pattern only covers the layouts the write produces: a later
    inline regenerate (the Bazarr hook uses the style default) keeps Parlarr's column file."""
    media = pipeline.media()
    video = media.video.resolve()
    # What a generate with layout "both" registers (rendering the column needs fonts).
    column = await register_output(video, ".fr.learn.column.ass", b"column", layout="column")
    inline = await register_output(video, ".fr.learn.inline.ass", b"inline", layout="inline")

    job = await pipeline.generate(video, language="fr", layout="inline", regenerate=True)
    assert job.status == "completed", (job.error_code, job.error_message)
    single = video.with_name(f"{video.stem}.fr.learn.ass")
    assert single.is_file() and column.read_bytes() == b"column"
    assert not inline.exists()  # the inline output of the earlier (both) pattern is replaced
    assert await registry() == {str(column), str(single)}
