"""Flag, recommendation and rule fixtures (PR-17): an invented library written straight into the
database, stored probes with gate verdicts, and registered outputs. Every title, file and track is
invented (D18); the "videos" are small placeholder files, never media."""

from __future__ import annotations

import hashlib
import itertools
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import pytest

from parlarr.db.models.library import Episode, MediaFile, Movie, Season, Series
from parlarr.db.models.pipeline import GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.settings import service as settings_service
from parlarr.sources.models import (
    ProbeResult,
    TrackInfo,
    TrackKind,
    TrackRef,
    TrackVerdict,
    VerdictCode,
    VerdictReason,
)
from tests.plugins.jobs import put_settings

_ARR_IDS = itertools.count(1)
SUBTITLE_INDEX = 9  # the stored subtitle track; its verdict points at it

type Track = Literal["full", "forced", "image", "none"]


def _track(index: int, kind: TrackKind, language: str | None, **flags: Any) -> TrackInfo:
    values: dict[str, Any] = {
        "codec": "subrip" if kind is TrackKind.SUBTITLE else "aac",
        "raw_language": language,
        "title": None,
        "forced": False,
        "default": False,
        "hearing_impaired": False,
        "is_text": kind is TrackKind.SUBTITLE,
        "is_image": False,
    }
    values.update(flags)
    return TrackInfo(index=index, kind=kind, language=language, **values)


def _verdict(language: str, track: Track, cue_count: int) -> TrackVerdict:
    reasons: list[VerdictReason] = []
    if track == "forced":
        reasons = [VerdictReason(code=VerdictCode.FORCED_FLAG, message="Marked as forced")]
    if track == "image":
        reasons = [VerdictReason(code=VerdictCode.IMAGE_NEEDS_OCR, message="Image subtitles")]
    return TrackVerdict(
        ref=TrackRef(origin="embedded", stream_index=SUBTITLE_INDEX),
        language=language,
        accepted=track == "full",
        usable_as="text" if track == "full" else "none",
        reasons=reasons,
        cue_count=cue_count,
        reference_cue_count=None,
        language_share=None,
        bilingual=False,
        label=f"Embedded #{SUBTITLE_INDEX} · SubRip",
    )


async def store_probe(
    path: Path,
    *,
    track: Track = "full",
    language: str = "fr",
    audio: Sequence[str | None] = ("fr",),
    cue_count: int = 900,
    duration_ms: int | None = 6_000_000,
    verdicts: bool = True,
) -> None:
    """A stored probe of ``path``: audio tracks plus one subtitle track as ``track`` says, with
    the matching gate verdict for ``language`` (or only the tracks, ``verdicts=False``)."""
    stat = path.stat()
    tracks = [_track(1 + n, TrackKind.AUDIO, code) for n, code in enumerate(audio)]
    if track != "none":
        tracks.append(
            _track(
                SUBTITLE_INDEX,
                TrackKind.SUBTITLE,
                language,
                forced=track == "forced",
                is_text=track != "image",
                is_image=track == "image",
                codec="hdmv_pgs_subtitle" if track == "image" else "subrip",
            )
        )
    probe = ProbeResult(
        video_path=str(path),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        duration_ms=duration_ms,
        format_name="matroska",
        tracks=tracks,
        sidecars=[],
    )
    stored = (
        {
            language: []
            if track == "none"
            else [_verdict(language, track, cue_count).model_dump(mode="json")]
        }
        if verdicts
        else {}
    )
    async with session_scope() as session:
        await session.merge(
            ProbeResultRow(
                video_path=str(path),
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                duration_ms=duration_ms,
                data=probe.model_dump(mode="json"),
                verdicts=stored,
            )
        )


async def add_output(path: Path, language: str = "fr") -> GeneratedFile:
    """A registered output next to ``path`` that matches the video as it is now."""
    output = path.with_name(f"{path.stem}.{language}.learn.ass")
    output.write_text("[Script Info]\n; invented\n", encoding="utf-8")
    video = path.stat()
    row = GeneratedFile(
        path=str(output),
        video_path=str(path),
        language=language,
        kind="ass",
        layout="inline",
        sha256=hashlib.sha256(output.read_bytes()).hexdigest(),  # ours and unmodified
        size=output.stat().st_size,
        video_size=video.st_size,
        video_mtime_ns=video.st_mtime_ns,
    )
    async with session_scope() as session:
        session.add(row)
    return row


@dataclass
class Library:
    root: Path
    radarr_id: int
    sonarr_id: int

    def video(self, name: str) -> Path:
        path = self.root / f"{name}.mkv"
        path.write_bytes(b"placeholder " + name.encode())
        return path

    async def movie(
        self,
        title: str,
        *,
        language: str | None = "fr",
        audio: Sequence[str] = ("fr",),
        rating: float | None = 7.5,
        votes: int | None = 2000,
        tags: Sequence[str] = (),
        quality_profile: str | None = "HD-1080p",
        year: int = 2021,
        runtime_ms: int | None = 6_000_000,
        with_file: bool = True,
    ) -> tuple[int, MediaFile | None]:
        async with session_scope() as session:
            movie = Movie(
                connection_id=self.radarr_id,
                arr_id=next(_ARR_IDS),
                title=title,
                sort_title=title.lower(),
                year=year,
                path=str(self.root),
                original_language=language,
                monitored=True,
                tags=list(tags),
                rating=rating,
                votes=votes,
                quality_profile=quality_profile,
                poster_url="https://posters.invalid/p.jpg",
                has_file=with_file,
            )
            session.add(movie)
            await session.flush()
            media = None
            if with_file:
                media = MediaFile(
                    connection_id=self.radarr_id,
                    arr_file_id=movie.id,
                    kind="movie",
                    movie_id=movie.id,
                    path=str(self.video(title)),
                    size=12,
                    audio_languages=list(audio),
                    runtime_ms=runtime_ms,
                    date_added=datetime(2026, 1, 1, tzinfo=UTC),
                )
                session.add(media)
            await session.flush()
            return movie.id, media

    async def series(
        self,
        title: str,
        episodes: Sequence[tuple[int, int, datetime | None]],
        *,
        language: str | None = "fr",
        audio: Sequence[str] = ("fr",),
        tags: Sequence[str] = (),
        rating: float | None = 8.0,
        votes: int | None = 500,
    ) -> tuple[int, dict[tuple[int, int], MediaFile]]:
        """A series whose episodes ``(season, episode, date added)`` each have a file."""
        async with session_scope() as session:
            series = Series(
                connection_id=self.sonarr_id,
                arr_id=next(_ARR_IDS),
                title=title,
                sort_title=title.lower(),
                year=2020,
                path=str(self.root),
                original_language=language,
                monitored=True,
                tags=list(tags),
                rating=rating,
                votes=votes,
                quality_profile="HD-720p",
            )
            session.add(series)
            await session.flush()
            files: dict[tuple[int, int], MediaFile] = {}
            for season in sorted({s for s, _, _ in episodes}):
                session.add(Season(series_id=series.id, season_number=season, monitored=True))
            for n, (season, number, added) in enumerate(episodes, start=1):
                media = MediaFile(
                    connection_id=self.sonarr_id,
                    arr_file_id=series.id * 1000 + n,
                    kind="episode",
                    series_id=series.id,
                    path=str(self.video(f"{title} S{season:02d}E{number:02d}")),
                    size=12,
                    audio_languages=list(audio),
                    runtime_ms=1_500_000,
                    date_added=added,
                )
                session.add(media)
                await session.flush()
                session.add(
                    Episode(
                        series_id=series.id,
                        arr_id=series.id * 1000 + n,
                        season_number=season,
                        episode_number=number,
                        title=f"Invented episode {number}",
                        monitored=True,
                        media_file_id=media.id,
                    )
                )
                files[(season, number)] = media
            return series.id, files


async def make_library(root: Path) -> Library:
    """Native English, learning French then Spanish, ``root`` as the library root, one Radarr
    and one Sonarr connection."""
    root.mkdir(parents=True, exist_ok=True)
    await put_settings(
        "languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}, {"code": "es"}]
    )
    service = settings_service.get_service()
    current = (await service.get_by_name("media_management")).model_dump(by_alias=True)
    await service.put("media_management", current | {"libraryRoots": [str(root)]})
    radarr = await store.create(
        "radarr", "Radarr", True, {"baseUrl": "http://radarr.invalid:7878", "apiKey": "a" * 32}
    )
    sonarr = await store.create(
        "sonarr", "Sonarr", True, {"baseUrl": "http://sonarr.invalid:8989", "apiKey": "b" * 32}
    )
    return Library(root=root, radarr_id=radarr.id, sonarr_id=sonarr.id)


@pytest.fixture
async def library(job_db: None, tmp_path: Path) -> Library:
    return await make_library(tmp_path / "media")


def touch(path: Path, seconds: int = 60) -> None:
    """Move the file's mtime ``seconds`` forward (a replaced or re-muxed video)."""
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + seconds * 1_000_000_000))
