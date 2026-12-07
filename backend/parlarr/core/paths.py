"""Path mappings between the *arr apps and Parlarr, and confinement to the library roots."""

import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

_SEPARATORS = ("/", "\\")


class PathNotAllowedError(ValueError):
    """The path is malformed or resolves outside every configured library root."""


@dataclass(frozen=True, slots=True)
class PathMapping:
    """``remote`` is the path prefix as the *arr app sees it, ``local`` as Parlarr sees it.
    Pydantic reads the ``description`` metadata into the settings schema and the docs."""

    remote: str = field(
        metadata={
            "description": "The folder as the other side sees it: Sonarr, Radarr or Bazarr, a "
            "media server, or a transcription server that shares the media (for example /tv)."
        }
    )
    local: str = field(
        metadata={
            "description": "The same folder as Parlarr sees it inside its own container (for "
            "example /data/media/tv)."
        }
    )


def _map(path: str, pairs: Iterable[tuple[str, str]]) -> str:
    best: tuple[str, str] | None = None
    for source, target in pairs:
        prefix = source.rstrip("/\\")
        rest = path[len(prefix) :]
        matches = path.startswith(prefix) and (not rest or rest[0] in _SEPARATORS)
        if matches and (best is None or len(prefix) > len(best[0])):
            best = (prefix, target)
    if best is None:
        return path
    prefix, target = best
    sep = "\\" if "\\" in target and "/" not in target else "/"
    rest = path[len(prefix) :].replace("\\" if sep == "/" else "/", sep)
    return target.rstrip("/\\") + rest if rest else target


def map_to_local(path: str, mappings: Iterable[PathMapping]) -> str:
    """Translate a path reported by an *arr app into Parlarr's view (longest prefix wins)."""
    return _map(path, ((m.remote, m.local) for m in mappings))


def map_to_remote(path: str, mappings: Iterable[PathMapping]) -> str:
    """Translate a Parlarr path back into the *arr app's view (longest prefix wins)."""
    return _map(path, ((m.local, m.remote) for m in mappings))


def resolve_within(path: str | os.PathLike[str], roots: Iterable[str | os.PathLike[str]]) -> Path:
    """Return the real path of ``path`` if it lies inside one of ``roots``.

    Symlinks and ``..`` are resolved first, so neither can escape a root. Raises
    ``PathNotAllowedError`` for NUL bytes, relative paths and anything outside the roots.
    """
    if isinstance(roots, (str, bytes, os.PathLike)):
        # A bare string would be iterated character by character, and "/" matches every path.
        raise TypeError("roots must be a collection of paths, not a single path")
    raw = os.fspath(path)
    if "\x00" in raw:
        raise PathNotAllowedError("path contains a NUL byte")
    if not os.path.isabs(raw):
        raise PathNotAllowedError("path must be absolute")
    real = Path(os.path.realpath(raw))
    for root in roots:
        if real.is_relative_to(os.path.realpath(root)):
            return real
    raise PathNotAllowedError("path is outside the configured library roots")
