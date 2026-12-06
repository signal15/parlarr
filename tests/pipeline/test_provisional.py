"""Provisional gate verdicts in previews (issue #97 item 2): ``GET /probe`` and title detail read
the text sidecars, so their cue-count checks apply; embedded text tracks are judged on metadata
only and are marked provisional, and so is any verdict whose cue-ratio reference has no known
count. Jobs read every text track, so their verdicts are never provisional."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core.models import SourceCue
from parlarr.pipeline import select
from parlarr.sources.models import (
    ProbeResult,
    SidecarFormat,
    SidecarInfo,
    TrackInfo,
    TrackKind,
    TrackVerdict,
)
from tests.pipeline.test_select import snapshot
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings
from tests.plugins.synth import SynthFactory
from tests.synth.media import write_srt
from tests.synth.timeline import script

pytestmark = pytest.mark.anyio

FRENCH = [
    SourceCue(index=i, start_ms=a, end_ms=b, text=line["text"])
    for i, (a, b, line) in enumerate(script("fr"))
]


def _track(
    index: int, *, forced: bool = False, hint: int | None = None, image: bool = False
) -> TrackInfo:
    return TrackInfo(
        index=index,
        kind=TrackKind.SUBTITLE,
        codec="hdmv_pgs_subtitle" if image else "subrip",
        language="fr",
        raw_language="fre",
        title=None,
        forced=forced,
        default=False,
        hearing_impaired=False,
        is_text=not image,
        is_image=image,
        cue_count_hint=hint,
    )


def _probe(*, hint: int | None = None) -> ProbeResult:
    """Invented file: French text tracks #2 (cue-count hint optional) and #3 (forced), a PGS
    track #4, and two French sidecars."""
    sidecars = [
        SidecarInfo(
            path=f"/media/Invented Film.{name}.srt",
            format=SidecarFormat.SRT,
            language="fr",
            forced=False,
            hearing_impaired=False,
            is_text=True,
            is_image=False,
        )
        for name in ("fr", "fr.second")
    ]
    return ProbeResult(
        video_path="/media/Invented Film.mkv",
        size=1,
        mtime_ns=1,
        duration_ms=60_000,
        format_name="matroska",
        tracks=[_track(2, hint=hint), _track(3, forced=True), _track(4, image=True)],
        sidecars=sidecars,
    )


FULL, PARTIAL = "sidecar:/media/Invented Film.fr.srt", "sidecar:/media/Invented Film.fr.second.srt"


def _by_key(verdicts: list[TrackVerdict]) -> dict[str, TrackVerdict]:
    return {v.ref.key(): v for v in verdicts}


def test_metadata_only_text_verdicts_are_provisional_image_ones_are_not() -> None:
    verdicts = _by_key(select.evaluate(_probe(), "fr", snapshot(), None, None, ocr_ok=False))
    assert {k for k, v in verdicts.items() if v.provisional} == {
        "embedded:2",
        "embedded:3",
        FULL,
        PARTIAL,
    }
    assert not verdicts["embedded:4"].provisional  # image tracks: a job judges them the same


def test_read_sidecars_are_final_once_every_reference_count_is_known() -> None:
    sidecars = {FULL: FRENCH, PARTIAL: FRENCH[:5]}
    # Embedded #2 has no cue count yet: the sidecars' cue-ratio reference is incomplete.
    unknown = _by_key(select.evaluate(_probe(), "fr", snapshot(), sidecars, {}, ocr_ok=False))
    assert unknown[FULL].provisional and unknown[PARTIAL].provisional
    assert not unknown[PARTIAL].accepted  # the read sidecar is flagged anyway: too few cues

    # A cue-count hint (mkvmerge statistics) completes the reference; the unread forced track
    # never counts as a reference, so it does not hold the sidecars back.
    known = _by_key(select.evaluate(_probe(hint=28), "fr", snapshot(), sidecars, {}, ocr_ok=False))
    assert not known[FULL].provisional and known[FULL].accepted
    partial = known[PARTIAL]
    assert not partial.provisional and not partial.accepted
    assert {r.code for r in partial.reasons} >= {"too_few_cues", "low_cue_ratio"}
    assert known["embedded:2"].provisional  # its own cues were not read


def test_job_verdicts_are_never_provisional() -> None:
    """A job reads every text track; one that cannot be read is final too (``unreadable``)."""
    cues = {"embedded:2": FRENCH, "embedded:3": FRENCH[:6], FULL: FRENCH}
    errors = {PARTIAL: "the file is not valid UTF-8"}
    verdicts = select.evaluate(_probe(), "fr", snapshot(), cues, errors, ocr_ok=False)
    assert not any(v.provisional for v in verdicts)


# --- at the API ---


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def _preview(
    client: httpx2.AsyncClient, synth_media_factory: SynthFactory, variant: str
) -> tuple[Path, dict[str, Any]]:
    media = synth_media_factory(variant)
    await put_settings("media_management", libraryRoots=[str(media.video.parent)])
    await put_settings("languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}])
    if variant == "sidecar_only":  # a second French file with the first five cues only
        partial = [(a, b, line["text"]) for a, b, line in script("fr")[:5]]
        write_srt(media.video.with_name(f"{media.video.stem}.fr.second.srt"), partial)
    response = await client.get(
        "/api/v1/probe", params={"videoPath": str(media.video), "language": "fr"}
    )
    assert response.status_code == 200, response.text
    return media.video, response.json()


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson1_partial_sidecar_is_flagged_in_the_probe_preview(
    client: httpx2.AsyncClient, synth_media_factory: SynthFactory
) -> None:
    """Acceptance: before issue #97 the preview judged sidecars without their cue counts, so a
    partial file without a forced flag or title showed as accepted until a job read it."""
    video, body = await _preview(client, synth_media_factory, "sidecar_only")
    verdicts = {v["ref"]["path"]: v for v in body["verdicts"]}
    partial = verdicts[str(video.with_name(f"{video.stem}.fr.second.srt"))]
    assert not partial["accepted"] and not partial["provisional"]
    assert partial["cueCount"] == 5
    assert {r["code"] for r in partial["reasons"]} >= {"too_few_cues", "low_cue_ratio"}
    full = verdicts[str(video.with_name(f"{video.stem}.fr.srt"))]
    assert full["accepted"] and not full["provisional"] and full["cueCount"] == 28


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_embedded_text_verdicts_are_provisional_in_the_probe_preview(
    client: httpx2.AsyncClient, synth_media_factory: SynthFactory
) -> None:
    _, body = await _preview(client, synth_media_factory, "full")
    text = {t["index"]: t["isText"] for t in body["probe"]["tracks"] if t["kind"] == "subtitle"}
    embedded = {
        v["ref"]["streamIndex"]: v for v in body["verdicts"] if v["ref"]["origin"] == "embedded"
    }
    assert set(embedded) == set(text) and any(text.values()) and not all(text.values())
    for index, is_text in text.items():
        assert embedded[index]["provisional"] is is_text, embedded[index]["label"]
