"""``GET /api/v1/filesystem``: the file browser of Settings → Media Management and manual adds.

Directory names are listed anywhere, so the user can pick library roots; video files only
inside the library roots (D-A13). The video pickers (``libraryOnly``) never leave the library
roots. Every action on a returned file still goes through ``resolve_within``.
"""

import asyncio
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.routes.generate import library_roots
from parlarr.core.errors import BadRequest, Forbidden, NotFound
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathNotAllowedError, resolve_within

router = APIRouter(tags=["filesystem"], responses=ERROR_RESPONSES)

VIDEO_EXTENSIONS = frozenset(
    {
        ".3gp", ".avi", ".divx", ".flv", ".m2ts", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg",
        ".mpg", ".mts", ".ogv", ".ts", ".vob", ".webm", ".wmv",
    }
)  # fmt: skip


class FilesystemEntry(CamelModel):
    name: str
    path: str
    type: Literal["directory", "video"]
    size: int | None


class FilesystemListing(CamelModel):
    path: str | None
    parent: str | None
    entries: list[FilesystemEntry]


def _within(path: Path, roots: list[str]) -> bool:
    try:
        resolve_within(path, roots)
    except PathNotAllowedError:
        return False
    return True


def _listing(path: str, roots: list[str], library_only: bool) -> FilesystemListing:
    if "\x00" in path or not os.path.isabs(path):
        raise BadRequest("give an absolute path")
    real = Path(os.path.realpath(path))
    if library_only:
        resolve_within(real, roots)  # 403 path_not_allowed, before revealing what exists
    if not real.is_dir():
        raise NotFound("no such directory")
    try:
        children = sorted(os.scandir(real), key=lambda entry: entry.name.casefold())
    except PermissionError:
        raise Forbidden("Parlarr may not read this directory") from None
    folders: list[FilesystemEntry] = []
    videos: list[FilesystemEntry] = []
    for child in children:
        if child.name.startswith("."):
            continue
        try:
            is_dir = child.is_dir()
        except OSError:
            continue
        if is_dir:
            if library_only and not _within(real / child.name, roots):
                continue  # a symlink out of the roots
            folders.append(
                FilesystemEntry(
                    name=child.name, path=str(real / child.name), type="directory", size=None
                )
            )
        elif Path(child.name).suffix.lower() in VIDEO_EXTENSIONS:
            try:  # a symlink that leaves the roots is not listed
                video = resolve_within(real / child.name, roots)
                size = video.stat().st_size
            except PathNotAllowedError, OSError:
                continue
            videos.append(
                FilesystemEntry(
                    name=child.name, path=str(real / child.name), type="video", size=size
                )
            )
    parent = None if real.parent == real else str(real.parent)
    if library_only and not _within(real.parent, roots):
        parent = None  # a library root: "Up" goes back to the list of roots
    return FilesystemListing(path=str(real), parent=parent, entries=folders + videos)


@router.get("/filesystem", response_model=FilesystemListing)
async def list_filesystem(
    path: str | None = None,
    library_only: Annotated[bool, Query(alias="libraryOnly")] = False,
) -> FilesystemListing:
    """Without ``path``: the filesystem root and the library roots. With ``libraryOnly`` (the
    video pickers): the library roots only, and a path outside them is 403
    ``path_not_allowed``."""
    roots = library_roots()
    if path is None:
        starts = roots if library_only else ["/", *roots]
        return FilesystemListing(
            path=None,
            parent=None,
            entries=[
                FilesystemEntry(name=start, path=start, type="directory", size=None)
                for start in dict.fromkeys(starts)
            ],
        )
    return await asyncio.to_thread(_listing, path, roots, library_only)
