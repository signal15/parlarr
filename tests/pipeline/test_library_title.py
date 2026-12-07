"""Issue #9: the translation provider gets the clean library title as $title, or no title at
all, and never the video's file name or path. Covers translation, Hybrid fusion and the review
pass of the verify stage."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.models import Cue
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.library import overrides
from parlarr.pipeline import select
from parlarr.pipeline.stages.verify import VerifyStage
from parlarr.translate.base import TokenUsage
from parlarr.translate.batch import BatchRequest, BatchResult
from tests.mocks import llm_anthropic
from tests.pipeline.test_stages import FakeTranslator, answer, context, prepared
from tests.plugins.jobs import make_job
from tests.plugins.pipeline import Pipeline
from tests.synth.timeline import script

pytestmark = pytest.mark.anyio

FUSION_MODEL = "claude-test-review"  # a priced test model other than the translation model


@pytest.fixture(autouse=True)
def library_lookup() -> Iterator[None]:
    """The library's title lookup, as ``library.jobs.register`` installs it at start-up."""
    before = select._lookup
    select.set_title_override_lookup(overrides.lookup)
    yield
    select.set_title_override_lookup(before)


async def add_episode(video: Path) -> None:
    """``video`` as the file of S01E02 of an invented series."""
    sonarr = await store.create("sonarr", "Sonarr", True, {"baseUrl": "http://sonarr:8989"})
    async with session_scope() as session:
        series = Series(
            connection_id=sonarr.id,
            arr_id=1,
            title="Invented Show",
            sort_title="invented show",
            year=2020,
            path=str(video.parent),
            monitored=True,
        )
        session.add(series)
        await session.flush()
        file = MediaFile(
            connection_id=sonarr.id,
            arr_file_id=1,
            kind="episode",
            series_id=series.id,
            path=str(video),
            size=1,
        )
        session.add(file)
        await session.flush()
        session.add(
            Episode(
                series_id=series.id,
                arr_id=10,
                season_number=1,
                episode_number=2,
                title="An Invented Episode Name",
                monitored=True,
                media_file_id=file.id,
            )
        )


async def add_movie(video: Path) -> None:
    radarr = await store.create("radarr", "Radarr", True, {"baseUrl": "http://radarr:7878"})
    async with session_scope() as session:
        movie = Movie(
            connection_id=radarr.id,
            arr_id=1,
            title="Invented Film",
            sort_title="invented film",
            year=2021,
            path=str(video.parent),
            monitored=True,
            has_file=True,
        )
        session.add(movie)
        await session.flush()
        session.add(
            MediaFile(
                connection_id=radarr.id,
                arr_file_id=1,
                kind="movie",
                movie_id=movie.id,
                path=str(video),
                size=1,
            )
        )


def provider_requests(pipeline: Pipeline) -> list[tuple[str, str]]:
    """(whole request body as text, user message) of every request the provider received."""
    out = []
    for call in pipeline.anthropic.calls_to("POST", "/v1/messages"):
        body = call.json()
        user = llm_anthropic._text(body["messages"][-1]["content"])
        out.append((json.dumps(body, ensure_ascii=False), user))
    return out


def assert_no_file_name(requests: list[tuple[str, str]], video: Path) -> None:
    assert requests
    for body, _ in requests:
        # The synthetic file is "Parlarr Test Pattern (2024).mkv" in the test's own folder.
        assert "Test Pattern" not in body and video.parent.name not in body
        assert "2024" not in body and ".mkv" not in body


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_library_episode_sends_the_series_title_and_episode_not_the_file_name(
    pipeline: Pipeline,
) -> None:
    media = pipeline.media()
    await add_episode(media.video)
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    requests = provider_requests(pipeline)
    assert_no_file_name(requests, media.video)
    for body, user in requests:
        assert user.startswith("Title: Invented Show S01E02\nPrevious cues"), user[:80]
        assert "An Invented Episode Name" not in body  # season and episode, no episode title


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_file_outside_the_library_sends_no_title(pipeline: Pipeline) -> None:
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    requests = provider_requests(pipeline)
    assert_no_file_name(requests, media.video)
    for body, user in requests:
        assert user.startswith("Previous cues (read-only context):\n"), user[:80]
        assert "Title" not in body and "unknown title" not in body


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_hybrid_fusion_sends_the_film_title_with_its_year(pipeline: Pipeline) -> None:
    media = pipeline.media("sidecar_only")
    await add_movie(media.video)
    misheard = script("fr")[0][2]["text"].replace("Margaux", "Margot")
    pipeline.whisper.overrides = {0: misheard}  # one cue needs the model
    models = {
        "translation": {"provider": "anthropic", "model": llm_anthropic.MODEL_ID},
        "fusion": {"provider": "anthropic", "model": FUSION_MODEL},
    }
    await pipeline.configure(translation={"models": models})
    job = await pipeline.generate(media.video, language="fr")
    assert job.status == "completed", (job.error_code, job.error_message)
    requests = provider_requests(pipeline)
    assert_no_file_name(requests, media.video)
    fusion = [user for _, user in requests if "Combine these" in user]
    assert fusion and all(u.startswith("Title: Invented Film (2021)\nCombine") for u in fusion)
    assert all(user.startswith("Title: Invented Film (2021)\n") for _, user in requests)


async def test_verify_review_request_carries_the_library_title(
    job_db: None, tmp_path: Path
) -> None:
    row = await make_job("running", type="generate", lane="media")
    ctx, _ = context(tmp_path, job_id=row.id)
    ctx.title = "Invented Show S01E02"  # what the runner looked up
    cues = prepared(2)
    ctx.work.write_json("prepared.json", cues)
    first = answer(cues[0])
    ctx.work.write_json(
        "translated.json",
        [
            Cue(
                index=0,
                start_ms=cues[0].start_ms,
                end_ms=cues[0].end_ms,
                source=" ".join(first.tokens),
                tokens=first.tokens,
                lit=first.lit,
                natural=first.natural,
            )
        ],
    )  # cue 1 is missing: the review model re-translates it
    translator = FakeTranslator()
    ctx._translator = translator
    titles: list[str | None] = []

    async def review(request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        titles.append(request.title)
        out = [answer(c) for c in request.cues]
        return BatchResult(cues=out, usage=TokenUsage(), requests=1, model="m")

    translator.review_batch = review
    await VerifyStage().run(ctx)
    assert titles == ["Invented Show S01E02"]
