"""Settings section ``media_management``: library roots, path mappings, output names, the
overwrite policy and work-directory clean-up (docs/design/01-architecture.md sections 5, 6.2
and 8)."""

import asyncio
import os
import string
import threading
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import Field, field_validator

from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping

PATTERN_FIELDS = frozenset({"base", "lang", "lang3", "layout", "native"})


def check_pattern(pattern: str) -> str:
    """A file name pattern: starts with ``{base}``, ends with ``.ass``, has no path separator
    and uses only the known placeholders (no attribute access or format specs)."""
    if not pattern.startswith("{base}") or not pattern.endswith(".ass"):
        raise ValueError("the pattern must start with {base} and end with .ass")
    if "/" in pattern or "\\" in pattern or "\x00" in pattern:
        raise ValueError("the pattern must not contain a path separator")
    try:
        parts = list(string.Formatter().parse(pattern))
    except ValueError as exc:
        raise ValueError(f"invalid pattern: {exc}") from None
    for _, field, spec, conversion in parts:
        if field is not None and (field not in PATTERN_FIELDS or spec or conversion):
            raise ValueError(
                f"unknown placeholder {{{field}}}; use {', '.join(sorted(PATTERN_FIELDS))}"
            )
    return pattern


type FolderProblem = Literal["missing", "unreadable", "not_writable"]

# Docker drops to PUID:PGID with setpriv, so real and effective ids match there; elsewhere the
# effective ids are the ones that open files.
EFFECTIVE_IDS = os.access in os.supports_effective_ids


def folder_problem(path: str | os.PathLike[str]) -> FolderProblem | None:
    """What stops this process from using ``path`` as a media folder: it is not a folder it can
    see, it cannot list it, or it cannot create files in it. ``os.access`` with the effective ids;
    never creates a file. Blocking (a hung network share stalls it): call it in a thread."""
    if not os.path.isdir(path):
        return "missing"
    if not os.access(path, os.R_OK | os.X_OK, effective_ids=EFFECTIVE_IDS):
        return "unreadable"
    if not os.access(path, os.W_OK | os.X_OK, effective_ids=EFFECTIVE_IDS):
        return "not_writable"
    return None


ROOT_PROBLEMS: dict[FolderProblem, str] = {
    "missing": "{} does not exist inside Parlarr's container",
    "unreadable": "Parlarr cannot read {}",
    "not_writable": "Parlarr cannot write to {}",
}
ROOT_HINT = (
    "Library roots are paths as Parlarr sees them: mount the media at that path in Parlarr's "
    "container and give the user Parlarr runs as (PUID and PGID) read and write access."
)


PROBE_TIMEOUT_S = 8.0  # inside the health refresher's 10 s budget
ROOTS_HUNG = "The library roots did not answer (a network share may be hung)"
_probe_running = threading.Lock()  # held by the probe thread until its file system calls return


async def probe_folders[T](fn: Callable[[], T]) -> T:
    """Run the blocking folder probe ``fn`` in a worker thread, at most one at a time, and wait
    at most PROBE_TIMEOUT_S in all. A thread blocked on a hung network share cannot be cancelled,
    so while an earlier probe still runs no new thread starts: the caller waits for it to finish
    (polling the lock, which starts no thread) and raises TimeoutError only when the deadline
    passes first. This keeps a hung share from filling the default executor one probe at a time,
    while overlapping probes of healthy storage both get the real answer."""
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            # The worker thread releases the lock, possibly after this loop has closed, so poll it.
            while not _probe_running.acquire(blocking=False):  # noqa: ASYNC110
                await asyncio.sleep(0.05)

            def run() -> T:
                try:
                    return fn()
                finally:
                    _probe_running.release()

            try:
                future = asyncio.get_running_loop().run_in_executor(None, run)
            except BaseException:
                _probe_running.release()
                raise
            return await asyncio.shield(future)  # a timeout leaves the thread to finish alone
    except TimeoutError:
        raise TimeoutError(ROOTS_HUNG) from None


def root_problems(roots: Iterable[str]) -> list[str]:
    """One message per library root Parlarr cannot read or write (blocking: run in a thread)."""
    return [ROOT_PROBLEMS[p].format(root) for root in roots if (p := folder_problem(root))]


async def check_roots(section: CamelModel) -> CheckResult:
    """Tester of the section (``POST /settings/media_management/test``, the save warning and the
    health check): every library root must exist, be readable and be writable by Parlarr."""
    roots = MediaManagementSettings.model_validate(section).library_roots
    if not roots:
        message = "No library roots are configured, so every path from Sonarr, Radarr, Bazarr "
        return CheckResult(ok=False, message=message + "and the web UI is rejected")
    try:
        problems = await probe_folders(lambda: root_problems(roots))
    except TimeoutError:
        return CheckResult(ok=False, message=ROOTS_HUNG)
    if problems:
        return CheckResult(ok=False, message=f"{'; '.join(problems)}. {ROOT_HINT}")
    count = f"{len(roots)} library roots are" if len(roots) > 1 else "The library root is"
    return CheckResult(ok=True, message=f"{count} readable and writable")


class MediaManagementSettings(CamelModel):
    library_roots: list[str] = Field(
        default_factory=list,
        description="Folders that hold your media. Paths from the API, webhooks and the "
        "library must lie inside one of them; with none, every such path is rejected.",
        json_schema_extra={"x-widget": "path-list"},
    )
    path_mappings: list[PathMapping] = Field(
        default_factory=list,
        description="Translate paths as Sonarr, Radarr or Bazarr see them into paths as "
        "Parlarr sees them (longest prefix wins).",
        json_schema_extra={"x-widget": "path-mappings"},
    )
    file_pattern: str = Field(
        "{base}.{lang}.learn.ass",
        description="Output file name. Placeholders: {base}, {lang}, {lang3}, {layout}, {native}.",
    )
    both_layouts_pattern: str = Field(
        "{base}.{lang}.learn.{layout}.ass",
        description="Output file names when both layouts are written; must contain {layout}.",
    )
    srt_fallback: bool = Field(
        False, description="Also write a plain three-line .srt for players that ignore styling."
    )
    overwrite: Literal["never", "own_files"] = Field(
        "never",
        description=(
            "Replace earlier outputs Parlarr wrote. Regenerate, re-render and Bazarr "
            "post-processing replace Parlarr's own unchanged files even with Never. Files "
            "Parlarr did not create, or that someone changed, are never replaced."
        ),
    )
    delete_outputs_with_media: bool = Field(
        True, description="Delete Parlarr's outputs when Sonarr or Radarr deletes the video."
    )
    work_dir_max_gb: float = Field(
        5.0,
        ge=0.5,
        le=500,
        description="Total size of kept work folders of failed jobs.",
        json_schema_extra={"x-unit": "GB", "x-advanced": True},
    )
    keep_failed_work_days: int = Field(
        7,
        ge=0,
        le=90,
        description="Days to keep the work folder of a failed or cancelled job.",
        json_schema_extra={"x-advanced": True},
    )

    @field_validator("library_roots")
    @classmethod
    def _absolute(cls, roots: list[str]) -> list[str]:
        cleaned = [root.strip() for root in roots if root.strip()]
        for root in cleaned:
            if "\x00" in root or not os.path.isabs(root):
                raise ValueError(f"library root {root!r} must be an absolute path")
        return cleaned

    @field_validator("file_pattern")
    @classmethod
    def _file_pattern(cls, pattern: str) -> str:
        return check_pattern(pattern)

    @field_validator("both_layouts_pattern")
    @classmethod
    def _both_pattern(cls, pattern: str) -> str:
        if "{layout}" not in pattern:
            raise ValueError("the pattern for both layouts must contain {layout}")
        return check_pattern(pattern)


NAME = "media_management"
TITLE = "Media management"
TAB = "media_management"
ORDER = 10
MODEL = MediaManagementSettings
