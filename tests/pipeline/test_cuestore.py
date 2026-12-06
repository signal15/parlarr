"""Cue sets: save and load, exactly one current set per (video, language) enforced by the
database, and the flags the pipeline persists (lesson 4)."""

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from parlarr.core.errors import NotFound
from parlarr.core.models import Cue, CueFlag, LitPair
from parlarr.db.models.pipeline import CueRow, CueSet
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import load_cues, save_cue_set
from parlarr.pipeline.models import SourceChoice, SourcePlan
from parlarr.settings.sections.sources import SourceKind
from tests.plugins.jobs import make_job
from tests.plugins.pipeline import Pipeline

pytestmark = pytest.mark.anyio

PLAN = SourcePlan(
    language="fr",
    primary=SourceChoice(kind=SourceKind.SIDECAR, ref=None, label="Sidecar fr.srt"),
    reference=None,
    native_reference=None,
    audio_stream_index=None,
    fallbacks=[],
    skipped=[],
    verdicts=[],
)


def cue(index: int, **fields: object) -> Cue:
    return Cue.model_validate(
        {
            "index": index,
            "start_ms": index * 1000,
            "end_ms": index * 1000 + 900,
            "source": "Bonjour Inès",
            "tokens": ["Bonjour", "Inès"],
            "lit": [LitPair(gloss="hello", token=0), LitPair(gloss="Inès", token=1)],
            "natural": "Hello Inès",
        }
        | fields
    )


async def test_save_and_load_round_trip(job_db: None) -> None:
    cues = [cue(0), cue(3, flags=[CueFlag.MUSIC.value]), cue(1)]
    async with session_scope() as session:
        first = await save_cue_set("/media/v.mkv", "fr", None, PLAN, cues, session)
    async with session_scope() as session:
        assert await load_cues(first, session) == sorted(cues, key=lambda c: c.index)
        cue_set = await session.get(CueSet, first)
        with pytest.raises(NotFound):
            await load_cues(first + 100, session)
    assert cue_set is not None
    assert (cue_set.cue_count, cue_set.source_kind, cue_set.is_current) == (3, "sidecar", True)
    assert cue_set.source_detail["primary"]["kind"] == "sidecar"
    async with session_scope() as session:
        second = await save_cue_set("/media/v.mkv", "fr", None, PLAN, cues[:1], session)
        other = await save_cue_set("/media/v.mkv", "de", None, PLAN, cues[:1], session)
    async with session_scope() as session:
        rows = await session.execute(sa.select(CueSet.id, CueSet.is_current))
        current = dict(rows.all())
    assert current == {first: False, second: True, other: True}


async def test_rerun_of_a_job_replaces_its_unrendered_set(job_db: None) -> None:
    job = await make_job("running", type="generate", lane="media")
    async with session_scope() as session:
        first = await save_cue_set("/media/v.mkv", "fr", job.id, PLAN, [cue(0)], session)
    async with session_scope() as session:
        second = await save_cue_set("/media/v.mkv", "fr", job.id, PLAN, [cue(0)], session)
    async with session_scope() as session:
        ids = list(await session.scalars(sa.select(CueSet.id)))
        rows = list(await session.scalars(sa.select(CueRow.cue_set_id)))
    assert ids == [second] and rows == [second]  # SQLite may reuse the first id
    assert first > 0


async def test_second_current_cue_set_is_rejected_by_the_database(job_db: None) -> None:
    """The partial unique index (video_path, language) WHERE is_current, on SQLite and on
    PostgreSQL (the db_url fixture runs this test on both)."""
    async with session_scope() as session:
        await save_cue_set("/media/v.mkv", "fr", None, PLAN, [cue(0)], session)
    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            session.add(
                CueSet(
                    video_path="/media/v.mkv",
                    language="fr",
                    source_kind="sidecar",
                    source_detail={},
                    cue_count=0,
                    is_current=True,
                )
            )
    async with session_scope() as session:  # a non-current duplicate is fine
        session.add(
            CueSet(
                video_path="/media/v.mkv",
                language="fr",
                source_kind="sidecar",
                source_detail={},
                cue_count=0,
                is_current=False,
            )
        )


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson4_source_fixed_flag_and_original_text_persisted(pipeline: Pipeline) -> None:
    """Corpus line fr-006 has a typo the model fixes ("apartement"); the stored cue keeps the
    fix, the note, the flag and the original text."""
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr", source="embedded")
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    async with session_scope() as session:
        cues = await load_cues(job.result["cue_set_id"], session)
    fixed = [c for c in cues if CueFlag.SOURCE_FIXED in c.flags]
    assert [c.index for c in fixed] == [5, 17]
    assert fixed[0].original_text == "Il fait trop froid dans cet apartement."
    assert fixed[0].source == "Il fait trop froid dans cet appartement."
    assert fixed[0].notes == ["apartement → appartement (typo)"]
    assert job.result["flagged_count"] == 2
    unfixed = next(c for c in cues if c.index == 0)
    assert unfixed.original_text is None and CueFlag.SOURCE_FIXED not in unfixed.flags
