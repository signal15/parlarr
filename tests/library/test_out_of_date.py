"""Out of date and per-episode text tracks (issue #134, 01-architecture.md section 5 step 7).

A change of the Output & Style settings or of the user's font files marks the ``.ass`` outputs
out of date; the layout mode does not (it picks which files exist, not their look). "Generate"
brings such files up to date with a free re-render of their cue set. Episodes carry the text
track of their file, so a forced-only episode shows it.
"""

import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.jobs import Job
from parlarr.db.models.pipeline import CueSet, GeneratedFile
from parlarr.db.session import session_scope
from parlarr.jobs import registry
from parlarr.jobs.payloads import JobType
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.pipeline.outputs import current_style_hashes, style_fingerprints, write_outputs
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.sections.output_style import OutputStyleSettings
from tests.pipeline.test_outputs import CUES, PLAN
from tests.plugins.app import SetupDone, make_client
from tests.plugins.recommendations import add_output, make_library, store_probe, touch

pytestmark = pytest.mark.anyio

OTHER_PALETTE = ["#112233", "#445566", "#778899"]


async def styled_output(video: Path, layout: str = "inline") -> tuple[GeneratedFile, int]:
    """A registered output written with the current style from a stored cue set."""
    row = await add_output(video)
    async with session_scope() as session:
        cue_set = await save_cue_set(str(video), "fr", None, PLAN, CUES, session)
        stored = await session.merge(row)
        stored.layout, stored.cue_set_id = layout, cue_set
        stored.style_hash = current_style_hashes()[layout]
        stored.sha256 = hashlib.sha256(Path(row.path).read_bytes()).hexdigest()
    return row, cue_set


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    registry._handlers.pop(JobType.GENERATE, None)  # queued jobs wait; nothing runs
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def generation(client: httpx2.AsyncClient, movie: int) -> str:
    response = await client.get(f"/api/v1/movies/{movie}")
    assert response.status_code == 200, response.text
    return str(response.json()["flags"]["generation"])


async def put_style(client: httpx2.AsyncClient, **values: object) -> None:
    response = await client.put("/api/v1/settings/output_style", json=values)
    assert response.status_code == 200, response.text


async def test_style_change_marks_outputs_out_of_date_and_layout_does_not(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    movie, media = await library.movie("Invented Film")
    assert media
    await styled_output(Path(media.path))
    original = (await client.get("/api/v1/settings/output_style")).json()["palette"]

    async def output_status() -> str:
        [output] = (await client.get("/api/v1/outputs")).json()
        return str(output["status"])

    assert (await generation(client, movie), await output_status()) == ("generated", "ok")
    await put_style(client, layout="column")  # chooses files, does not restyle this one
    assert await generation(client, movie) == "generated"
    await put_style(client, palette=OTHER_PALETTE)
    assert (await generation(client, movie), await output_status()) == (
        "out_of_date",
        "out_of_date",
    )
    await put_style(client, palette=original)  # back to the style it was written with
    assert await generation(client, movie) == "generated"
    fonts = tmp_path / "config" / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    (fonts / "Invented Sans.ttf").write_bytes(b"not a real font")
    assert (await generation(client, movie), await output_status()) == (
        "out_of_date",
        "out_of_date",
    )


async def test_column_only_setting_marks_only_column_outputs_out_of_date(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """An inline file does not depend on the Column layout settings: changing one leaves it ok
    and marks a column file of the same style out of date."""
    library = await make_library(tmp_path / "media")
    _, inline_file = await library.movie("Invented Film")
    _, column_file = await library.movie("Invented Other Film")
    assert inline_file and column_file
    await styled_output(Path(inline_file.path), "inline")
    await styled_output(Path(column_file.path), "column")
    await put_style(client, columnGapPx=60)
    outputs = (await client.get("/api/v1/outputs")).json()
    status = {o["videoPath"]: o["status"] for o in outputs}
    assert status == {inline_file.path: "ok", column_file.path: "out_of_date"}


async def test_lesson10_generate_rerenders_style_stale_files_for_free(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """Cost reality (lesson 10): "Generate" on a file that is out of date only because of the
    style re-renders its stored cues (no transcription, no LLM request); a changed video still
    regenerates."""
    library = await make_library(tmp_path / "media")
    restyled, restyled_file = await library.movie("Invented Film")
    replaced, replaced_file = await library.movie("Invented Other Film")
    assert restyled_file and replaced_file
    _, cue_set = await styled_output(Path(restyled_file.path))
    await styled_output(Path(replaced_file.path))
    await put_style(client, palette=OTHER_PALETTE)
    touch(Path(replaced_file.path))  # a new release of the video: the cues may not fit
    response = await client.post(
        "/api/v1/library/generate", json={"movieIds": [restyled, replaced], "onlyMissing": True}
    )
    assert response.status_code == 200, response.text
    async with session_scope() as session:
        jobs = {j.video_path: j for j in await session.scalars(sa.select(Job))}
    assert jobs[restyled_file.path].payload["from_cue_set_id"] == cue_set
    assert jobs[replaced_file.path].payload["from_cue_set_id"] is None
    assert jobs[replaced_file.path].payload["regenerate"] is True


async def test_edited_cues_rerender_and_an_edited_output_regenerates(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    edited, edited_file = await library.movie("Invented Film")
    by_hand, by_hand_file = await library.movie("Invented Other Film")
    assert edited_file and by_hand_file
    _, cue_set = await styled_output(Path(edited_file.path))
    output, _ = await styled_output(Path(by_hand_file.path))
    async with session_scope() as session:
        row = await session.get(CueSet, cue_set)
        assert row is not None
        row.rendered_at, row.edited_at = datetime(2026, 1, 1, tzinfo=UTC), datetime.now(UTC)
    Path(output.path).write_text("edited by hand, longer than before\n", encoding="utf-8")
    assert await generation(client, edited) == "out_of_date"
    assert await generation(client, by_hand) == "out_of_date"
    await client.post(
        "/api/v1/library/generate", json={"movieIds": [edited, by_hand], "onlyMissing": True}
    )
    async with session_scope() as session:
        jobs = {j.video_path: j for j in await session.scalars(sa.select(Job))}
    assert jobs[edited_file.path].payload["from_cue_set_id"] == cue_set
    assert jobs[by_hand_file.path].payload["from_cue_set_id"] is None


async def test_lesson1_forced_only_episode_shows_its_text_track(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """Subtitle tracks lie (lesson 1): an episode whose only French track is forced shows
    forced-only, even though the series (best of its files) has a full track."""
    library = await make_library(tmp_path / "media")
    added = datetime(2026, 1, 1, tzinfo=UTC)
    series, files = await library.series("Invented Show", [(1, 1, added), (1, 2, added)])
    await store_probe(Path(files[(1, 1)].path), track="full")
    await store_probe(Path(files[(1, 2)].path), track="forced")
    detail = (await client.get(f"/api/v1/series/{series}")).json()
    tracks = {e["episodeNumber"]: e["textTrack"] for e in detail["episodes"]}
    assert tracks == {1: "full", 2: "forced_only"}
    assert detail["flags"]["textTrack"] == "full"


def test_style_fingerprint_ignores_layout_and_follows_style_and_fonts(
    config_dir: Path,
) -> None:
    style = OutputStyleSettings()
    base = style_fingerprints(style)

    def changed(**update: object) -> dict[str, bool]:
        new = style_fingerprints(style.model_copy(update=update))
        return {layout: new[layout] != base[layout] for layout in base}

    assert changed(layout="column") == {"inline": False, "column": False}
    assert changed(palette=OTHER_PALETTE) == {"inline": True, "column": True}
    assert changed(embed_fonts=True) == {"inline": True, "column": True}
    # Read only by the column renderer, or unused while the backing box is off.
    for column_only in ({"column_gap_px": 40}, {"row_gap_px": 20}, {"max_width_pct": 70}):
        assert changed(**column_only) == {"inline": False, "column": True}
    assert changed(backing_opacity=0.3) == {"inline": False, "column": False}
    boxed = style.model_copy(update={"backing_box": True})
    dimmer = style_fingerprints(boxed.model_copy(update={"backing_opacity": 0.3}))
    assert dimmer["inline"] != style_fingerprints(boxed)["inline"]

    class Upgraded(OutputStyleSettings):  # a setting a later version adds, at its default
        invented_option: bool = True

    assert style_fingerprints(Upgraded()) == base
    (config_dir / "fonts").mkdir(parents=True)
    (config_dir / "fonts" / "Invented Sans.ttf").write_bytes(b"not a real font")
    assert style_fingerprints(style) != base


async def test_srt_outputs_carry_no_style(job_db: None, tmp_path: Path) -> None:
    video = tmp_path / "Invented Film.mkv"
    video.write_bytes(b"video")
    ass, srt = video.with_suffix(".fr.learn.ass"), video.with_suffix(".fr.learn.srt")
    async with session_scope() as session:
        cue_set = await save_cue_set(str(video), "fr", None, PLAN, CUES, session)
        await write_outputs(
            {ass: b"ass", srt: b"srt"},
            video_path=video,
            language="fr",
            job_id=None,
            cue_set_id=cue_set,
            explicit=False,
            mm=MediaManagementSettings(),
            session=session,
            layouts={ass: "inline", srt: None},
            style_hashes={"inline": "f" * 64, "column": "c" * 64},
        )
    async with session_scope() as session:
        rows = {r.kind: r.style_hash for r in await session.scalars(sa.select(GeneratedFile))}
    assert rows == {"ass": "f" * 64, "srt": None}
