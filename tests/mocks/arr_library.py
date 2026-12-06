"""The invented Sonarr/Radarr library behind the *arr mocks (docs/design/04-testing.md section
8.6). Titles, people and dialogue are invented for Parlarr; the files are synthetic test patterns.

``ArrLibrary.build(media_root, media=...)`` lays the files out on disk the way Sonarr and Radarr
name them. ``media(variant, language)`` returns a synthetic video (``tests/synth``) to place;
without it a small placeholder file is written. ``remote_root`` makes the apps report paths under
another prefix (for example ``/data``), so tests have to configure path mappings.

Knobs for incremental-sync and webhook tests: ``add_episode_file``, ``add_movie_file``,
``move`` and ``remove``. The seeded files were added on ``SEEDED``; a file the knobs add is
stamped with the current time, as a real import is, so "new episodes only" rules see it.
"""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MediaSource = Callable[[str, str], Path]  # (variant, language) -> synthetic .mkv

# ISO 639-2/B code and the English name the apps use, per corpus language.
LANGUAGES = {
    "fr": ("fre", "French"),
    "es": ("spa", "Spanish"),
    "de": ("ger", "German"),
    "ja": ("jpn", "Japanese"),
    "ru": ("rus", "Russian"),
    "en": ("eng", "English"),
}
LANGUAGE_IDS = {"en": 1, "fr": 2, "es": 3, "de": 4, "ja": 8, "ru": 11}
TAGS = {1: "learn", 2: "kids"}
PROFILES = {1: "HD-1080p", 2: "Any"}
PLACEHOLDER = b"parlarr synthetic placeholder\n"


SEEDED = "2024-05-01T12:00:00Z"  # dateAdded of the files the library is built with


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class FileItem:
    id: int
    path: Path  # on disk, under the media root
    variant: str
    language: str
    size: int = 0
    date_added: str = SEEDED

    def media_info(self) -> dict[str, Any]:
        code, name = LANGUAGES[self.language]
        # Alternate between the two forms the apps produce ("fre/eng", "French / English").
        audio = code if self.id % 2 else name
        texts = {"full": [self.language, self.language, "en"], "image_only": [self.language]}
        subs = [
            LANGUAGES[x][0] if self.id % 2 else LANGUAGES[x][1] for x in texts.get(self.variant, [])
        ]
        joiner = "/" if self.id % 2 else " / "
        return {"audioLanguages": audio, "subtitles": joiner.join(subs), "runTime": "1:00"}


@dataclass
class EpisodeItem:
    id: int
    season: int
    number: int
    title: str
    file: FileItem | None = None


@dataclass
class TitleItem:
    id: int
    title: str
    year: int
    language: str
    tags: list[int]
    profile_id: int
    genres: list[str]
    rating: float
    votes: int
    overview: str
    tmdb_id: int
    imdb_id: str
    folder: Path = Path()


@dataclass
class SeriesItem(TitleItem):
    tvdb_id: int = 0
    network: str = "Invented Network"
    episodes: list[EpisodeItem] = field(default_factory=list)


@dataclass
class MovieItem(TitleItem):
    studio: str = "Invented Studio"
    popularity: float = 10.0
    file: FileItem | None = None


SERIES = [
    # title, year, language, tags, episodes (season, number, title, variant)
    (
        "Les Escargots de Minuit",
        2023,
        "fr",
        [1],
        [(1, 1, "La Pluie", "full"), (1, 2, "Le Phare", "audio_only")],
    ),
    ("Tokyo Bento Club", 2022, "ja", [1], [(1, 1, "Onigiri", "image_only")]),
]
MOVIES = [
    # title, year, language, tags, variant
    ("Le Dernier Croissant", 2022, "fr", [1], "full"),
    ("El Faro de Papel", 2021, "es", [1], "audio_only"),
    ("Der Kleine Uhrmacher", 2019, "de", [], "sidecar_only"),
    ("Belaya Lodka", 2018, "ru", [2], "sidecar_only"),
    ("The Quiet Lighthouse", 2020, "en", [], "audio_only"),
]


@dataclass
class ArrLibrary:
    media_root: Path
    remote_root: str
    media: MediaSource | None = None
    series: list[SeriesItem] = field(default_factory=list)
    movies: list[MovieItem] = field(default_factory=list)
    tags: dict[int, str] = field(default_factory=lambda: dict(TAGS))
    profiles: dict[int, str] = field(default_factory=lambda: dict(PROFILES))
    lock: threading.Lock = field(default_factory=threading.Lock)  # the mock serves from a thread

    @classmethod
    def build(
        cls,
        media_root: Path,
        *,
        media: MediaSource | None = None,
        remote_root: str | None = None,
        only: Collection[str] | None = None,
    ) -> ArrLibrary:
        """The invented library of 04-testing.md section 8.6 (``only``: a subset of titles, so two
        instances of one app can serve different titles)."""
        library = cls(media_root, remote_root or str(media_root), media)
        for index, (title, year, language, tags, episodes) in enumerate(SERIES, start=1):
            if only is not None and title not in only:
                continue
            item = SeriesItem(
                id=index,
                title=title,
                year=year,
                language=language,
                tags=tags,
                profile_id=1,
                genres=["Comedy"],
                rating=7.5 + index / 10,
                votes=1000 * index,
                overview=f"An invented series ({title}).",
                tmdb_id=9000 + index,
                imdb_id=f"tt90000{index:02d}",
                tvdb_id=8000 + index,
                folder=media_root / "tv" / f"{title} ({year})",
            )
            library.series.append(item)
            for season, number, name, variant in episodes:
                library.add_episode_file(
                    item.id, season, number, variant=variant, title=name, date_added=SEEDED
                )
        for index, (title, year, language, tags, variant) in enumerate(MOVIES, start=1):
            if only is not None and title not in only:
                continue
            movie = MovieItem(
                id=index,
                title=title,
                year=year,
                language=language,
                tags=tags,
                profile_id=1 if index % 2 else 2,
                genres=["Drama"],
                rating=6.0 + index / 2,
                votes=500 * index,
                overview=f"An invented film ({title}).",
                tmdb_id=7000 + index,
                imdb_id=f"tt70000{index:02d}",
                popularity=5.0 * index,
                folder=media_root / "movies" / f"{title} ({year})",
            )
            library.movies.append(movie)
            path = movie.folder / f"{title} ({year}).mkv"
            movie.file = FileItem(100 + index, path, variant, language)
            library._place(movie.file)
        return library

    # --- paths and files ---

    def remote(self, path: Path) -> str:
        return self.remote_root + str(path)[len(str(self.media_root)) :]

    def _place(self, file: FileItem) -> None:
        file.path.parent.mkdir(parents=True, exist_ok=True)
        if self.media is None:
            file.path.write_bytes(PLACEHOLDER)
        else:
            source = self.media(file.variant, file.language)
            for sidecar in source.parent.iterdir():
                if sidecar.name.startswith(source.stem):
                    target = file.path.parent / (file.path.stem + sidecar.name[len(source.stem) :])
                    _link(sidecar, target)
        file.size = file.path.stat().st_size

    def series_by_id(self, series_id: int) -> SeriesItem | None:
        return next((s for s in self.series if s.id == series_id), None)

    def movie_by_id(self, movie_id: int) -> MovieItem | None:
        return next((m for m in self.movies if m.id == movie_id), None)

    def files(self) -> list[FileItem]:
        found = [e.file for s in self.series for e in s.episodes if e.file]
        return found + [m.file for m in self.movies if m.file]

    # --- knobs ---

    def add_episode_file(
        self,
        series_id: int,
        season: int,
        number: int,
        *,
        variant: str = "full",
        title: str | None = None,
        language: str | None = None,
        file_id: int | None = None,
        date_added: str | None = None,
    ) -> FileItem:
        """Add (or replace) the file of an episode; the episode is created when missing. The
        file's ``dateAdded`` is now unless ``date_added`` is given."""
        with self.lock:
            series = self.series_by_id(series_id)
            if series is None:
                raise KeyError(series_id)
            episode = next(
                (e for e in series.episodes if (e.season, e.number) == (season, number)), None
            )
            if episode is None:
                episode = EpisodeItem(
                    series_id * 100 + season * 10 + number,
                    season,
                    number,
                    title or f"Episode {number}",
                )
                series.episodes.append(episode)
            name = f"{series.title} - S{season:02d}E{number:02d} - {episode.title}.mkv"
            path = series.folder / f"Season {season:02d}" / name
            # 1101 = series 1, S01E01; a replacement (upgrade) gets a new id, as in the apps.
            file_id = file_id or series_id * 1000 + season * 100 + number
            while any(f.id == file_id for f in self.files()):
                file_id += 10000
            episode.file = FileItem(
                file_id, path, variant, language or series.language, date_added=date_added or _now()
            )
            self._place(episode.file)
            return episode.file

    def add_movie_file(
        self, movie_id: int, *, file_id: int, variant: str | None = None
    ) -> FileItem:
        """Give a movie a (new) file, replacing its current one (an import or an upgrade)."""
        with self.lock:
            movie = self.movie_by_id(movie_id)
            if movie is None:
                raise KeyError(movie_id)
            path = movie.folder / f"{movie.title} ({movie.year}).mkv"
            old = movie.file
            movie.file = FileItem(
                file_id,
                path,
                variant or (old.variant if old else "full"),
                movie.language,
                date_added=_now(),
            )
            self._place(movie.file)
            return movie.file

    def move(self, file_id: int, new_name: str) -> FileItem:
        """Rename a file on disk (the apps' Rename). Like Sonarr and Radarr, a taken name is never
        replaced: the video's new name must be free, and a sidecar whose new name is taken keeps
        its old one (``os.link`` fails when the target exists, a dangling symlink included)."""
        with self.lock:
            file = next(f for f in self.files() if f.id == file_id)
            target = file.path.with_name(new_name)
            if target.exists() or target.is_symlink():
                raise FileExistsError(target)
            for sidecar in list(file.path.parent.iterdir()):
                if sidecar.name.startswith(file.path.stem):
                    new = target.parent / (target.stem + sidecar.name[len(file.path.stem) :])
                    try:
                        os.link(sidecar, new, follow_symlinks=False)
                    except FileExistsError:
                        continue
                    sidecar.unlink()
            file.path = target
            return file

    def remove(self, file_id: int) -> None:
        """Delete a file from disk and from its episode or movie."""
        with self.lock:
            for series in self.series:
                for episode in series.episodes:
                    if episode.file and episode.file.id == file_id:
                        episode.file.path.unlink(missing_ok=True)
                        episode.file = None
            for movie in self.movies:
                if movie.file and movie.file.id == file_id:
                    movie.file.path.unlink(missing_ok=True)
                    movie.file = None

    # --- resources with exactly the fields of 02-contracts.md section 11.2 ---

    def _language(self, code: str) -> dict[str, Any]:
        return {"id": LANGUAGE_IDS[code], "name": LANGUAGES[code][1]}

    def _images(self, kind: str, item: TitleItem) -> list[dict[str, Any]]:
        return [
            {
                "coverType": cover,
                "url": f"/MediaCover/{item.id}/{cover}.jpg?lastWrite=638000000000000000",
                "remoteUrl": f"https://images.invalid/{kind}/{item.id}/{cover}.jpg",
            }
            for cover in ("poster", "fanart")
        ]

    def _common(self, kind: str, item: TitleItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "title": item.title,
            "sortTitle": item.title.lower(),
            "year": item.year,
            "path": self.remote(item.folder),
            "tmdbId": item.tmdb_id,
            "imdbId": item.imdb_id,
            "originalLanguage": self._language(item.language),
            "monitored": True,
            "genres": item.genres,
            "tags": item.tags,
            "qualityProfileId": item.profile_id,
            "overview": item.overview,
            "images": self._images(kind, item),
            "added": "2024-04-01T10:00:00Z",
        }

    def file_resource(self, file: FileItem, **owner: Any) -> dict[str, Any]:
        return {
            "id": file.id,
            **owner,
            "path": self.remote(file.path),
            "relativePath": file.path.name,
            "size": file.size,
            "dateAdded": file.date_added,
            "quality": {"quality": {"id": 7, "name": "Bluray-1080p"}, "revision": {"version": 1}},
            "mediaInfo": file.media_info(),
            "languages": [self._language(file.language)],
        }

    def series_resource(self, series: SeriesItem) -> dict[str, Any]:
        files = [e.file for e in series.episodes if e.file]
        seasons = sorted({e.season for e in series.episodes})
        return {
            **self._common("series", series),
            "tvdbId": series.tvdb_id,
            "status": "continuing",
            "network": series.network,
            "ratings": {"votes": series.votes, "value": series.rating},
            "statistics": {
                "episodeFileCount": len(files),
                "episodeCount": len(series.episodes),
                "sizeOnDisk": sum(f.size for f in files),
            },
            "seasons": [{"seasonNumber": n, "monitored": True} for n in seasons],
        }

    def episode_resources(self, series: SeriesItem) -> list[dict[str, Any]]:
        return [
            {
                "id": e.id,
                "seriesId": series.id,
                "seasonNumber": e.season,
                "episodeNumber": e.number,
                "title": e.title,
                "airDateUtc": f"2023-0{e.season}-{e.number:02d}T20:00:00Z",
                "monitored": True,
                "hasFile": e.file is not None,
                "episodeFileId": e.file.id if e.file else 0,
            }
            for e in sorted(series.episodes, key=lambda e: (e.season, e.number))
        ]

    def episode_file_resources(self, series: SeriesItem) -> list[dict[str, Any]]:
        return [
            self.file_resource(e.file, seriesId=series.id, seasonNumber=e.season)
            for e in series.episodes
            if e.file
        ]

    def movie_resource(self, movie: MovieItem) -> dict[str, Any]:
        resource = {
            **self._common("movie", movie),
            "status": "released",
            "studio": movie.studio,
            "ratings": {
                "imdb": {"votes": movie.votes * 2, "value": movie.rating - 0.5, "type": "user"},
                "tmdb": {"votes": movie.votes, "value": movie.rating, "type": "user"},
            },
            "popularity": movie.popularity,
            "hasFile": movie.file is not None,
            "movieFileId": movie.file.id if movie.file else 0,
        }
        if movie.file:
            resource["movieFile"] = self.file_resource(movie.file, movieId=movie.id)
        return resource

    def root_folders(self) -> list[dict[str, Any]]:
        return [
            {
                "id": n,
                "path": self.remote(self.media_root / name),
                "accessible": True,
                "freeSpace": 10**12,
            }
            for n, name in enumerate(("tv", "movies"), start=1)
        ]


def _link(source: Path, target: Path) -> None:
    """Hard link the synthetic file (fast, no copy); copy across file systems."""
    target.unlink(missing_ok=True)
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)
