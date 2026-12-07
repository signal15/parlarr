"""Output files and the generated-file registry (01-architecture.md section 5).

Parlarr writes only files it can account for: every write and delete checks the registry and
the file's current sha256, and a file Parlarr did not create, or one the user edited, is never
touched (``output_exists`` / ``output_modified``).
"""

import asyncio
import contextlib
import errno
import hashlib
import json
import logging
import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.config import load_bootstrap
from parlarr.core.errors import NotFound, ParlarrError
from parlarr.core.events import GeneratedFileInfo
from parlarr.core.languages import Language, get_language
from parlarr.db.models.jobs import Job
from parlarr.db.models.pipeline import CueSet, GeneratedFile, ProbeResultRow
from parlarr.db.session import dialect_insert
from parlarr.jobs import payloads
from parlarr.jobs.context import write_json_atomic
from parlarr.jobs.payloads import ACTIVE
from parlarr.settings.sections.media_management import (
    EFFECTIVE_IDS,
    MediaManagementSettings,
    check_pattern,
)
from parlarr.settings.sections.output_style import OutputStyleSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

type FileStatus = Literal["ok", "missing", "modified", "out_of_date"]


def sha256_of(path: Path) -> str | None:
    """sha256 of the file's bytes; None when it does not exist."""
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except FileNotFoundError, IsADirectoryError, NotADirectoryError:
        return None


# Read only by renderer/column.py: an inline file looks the same whatever their values.
_COLUMN_ONLY = frozenset({"column_gap_px", "row_gap_px", "max_width_pct"})


def style_fingerprints(style: OutputStyleSettings) -> dict[str, str]:
    """What the look of an ``.ass`` output depends on besides its cues, per layout ("inline",
    "column"): the Output & Style settings that layout's renderer reads and the user's font
    files in ``<config>/fonts`` (name, size, mtime; the bundled fonts only change with the
    image). Left out: ``layout`` (it picks which files exist, not how they look), the Column
    layout fields for inline files, and ``backing_opacity`` while ``backing_box`` is off.
    Values at their default are left out too, so a new setting added by an upgrade does not
    mark every output out of date. Stored per output at write time; a difference marks it out
    of date (01-architecture.md section 5 step 7). Blocking IO."""
    fonts = []
    folder = load_bootstrap().config_dir / "fonts"  # renderer.fonts.font_dirs() looks here first
    for path in sorted(folder.rglob("*")):
        with contextlib.suppress(OSError):
            if path.is_file():
                stat = path.stat()
                fonts.append([str(path.relative_to(folder)), stat.st_size, stat.st_mtime_ns])
    unused = {"layout"} if style.backing_box else {"layout", "backing_opacity"}
    out = {}
    for layout in ("inline", "column"):
        exclude = unused if layout == "column" else unused | _COLUMN_ONLY
        style_data = style.model_dump(mode="json", exclude=exclude, exclude_defaults=True)
        data = {"style": style_data, "fonts": fonts}
        out[layout] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return out


def current_style_hashes() -> dict[str, str]:
    """``style_fingerprints`` of the saved Output & Style settings. Blocking IO."""
    return style_fingerprints(get_service().get_cached(OutputStyleSettings))


def _name(pattern: str, values: Mapping[str, str]) -> str:
    try:
        name = check_pattern(pattern).format(**values)
    except ValueError as exc:
        raise ParlarrError(f"invalid output file pattern: {exc}", code="path_not_allowed") from None
    if any(c in name for c in "/\\\x00") or name in (".", ".."):
        raise ParlarrError("output file name contains a path separator", code="path_not_allowed")
    return name


def target_paths(
    video_path: Path,
    language: Language,
    layouts: Sequence[Literal["inline", "column"]],
    mm: MediaManagementSettings,
    native: str,
) -> dict[str, Path]:
    """Output paths next to the video, keyed "inline"/"column"/"srt". A single layout uses
    ``file_pattern``, both layouts ``both_layouts_pattern``; the SRT fallback uses
    ``file_pattern`` (with the first layout) and ends in ``.srt``."""
    native_language = get_language(native)
    values = {
        "base": video_path.stem,
        "lang": language.code,
        "lang3": language.iso639_2b or language.iso639_3,
        "native": native_language.code if native_language else native,
    }
    pattern = mm.both_layouts_pattern if len(layouts) > 1 else mm.file_pattern
    names: dict[str, str] = {
        layout: _name(pattern, values | {"layout": layout}) for layout in layouts
    }
    if mm.srt_fallback:
        names["srt"] = _name(mm.file_pattern, values | {"layout": layouts[0]})[: -len(".ass")]
        names["srt"] += ".srt"
    targets = {key: video_path.parent / name for key, name in names.items()}
    if video_path in targets.values() or len(set(targets.values())) != len(targets):
        raise ParlarrError("the output file pattern gives clashing names", code="path_not_allowed")
    return targets


def _write_atomic(path: Path, data: bytes) -> None:
    """``.<name>.parlarr-tmp`` in the same directory, fsync, ``os.replace``. The temp name is
    fixed, so a temp file left by a crash is truncated and replaced on the next run. Media
    folders are not trusted: ``O_NOFOLLOW`` refuses a symlink planted at the temp name (it would
    redirect the write anywhere on disk), and the temp file is removed only if this call
    opened it."""
    tmp = path.with_name(f".{path.name}.parlarr-tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ParlarrError(
                f"{tmp.name} is a symbolic link; Parlarr will not write through it",
                code="output_exists",
            ) from None
        raise
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def publish_after_commit(session: AsyncSession, type_: events.EventType, data: BaseModel) -> None:
    """Publish once the session's transaction has committed (clients refetch on the event)."""
    sa.event.listen(
        session.sync_session,
        "after_commit",
        lambda _session: events.bus.publish(type_, data),
        once=True,
    )


def _info(row: GeneratedFile) -> GeneratedFileInfo:
    return GeneratedFileInfo(
        id=row.id,
        path=row.path,
        kind="srt" if row.kind == "srt" else "ass",
        layout="inline" if row.layout == "inline" else "column" if row.layout else None,
        language=row.language,
    )


async def _rows(paths: Sequence[str], session: AsyncSession) -> dict[str, GeneratedFile]:
    found = await session.scalars(sa.select(GeneratedFile).where(GeneratedFile.path.in_(paths)))
    return {row.path: row for row in found}


def _refusal(
    path: Path, current: str | None, row: GeneratedFile | None, replace: bool
) -> ParlarrError | None:
    """Why ``path`` may not be written (section 5 step 2), or None: it is absent, or it is
    Parlarr's own unmodified file and ``replace`` (explicit regenerate or ``own_files``)."""
    if current is None:
        return None
    if row is None:
        return ParlarrError(
            f"{path.name} exists and was not written by Parlarr", code="output_exists"
        )
    if row.sha256 != current:
        return ParlarrError(
            f"{path.name} was edited since Parlarr wrote it", code="output_modified"
        )
    if replace:
        return None
    return ParlarrError(
        f"{path.name} exists; regenerate or allow replacing own files", code="output_exists"
    )


def check_writable(folder: Path) -> None:
    """``output_not_writable`` unless this process may create files in ``folder``: the outputs
    go there through a temporary file and a rename (blocking; the job's pre-flight runs it in a
    thread). ``os.access`` with the effective ids; never creates a file."""
    if not os.access(folder, os.W_OK | os.X_OK, effective_ids=EFFECTIVE_IDS):
        raise ParlarrError(
            f"Parlarr cannot create files in the folder of this video ({folder.name}): give the "
            "user and group Parlarr runs as (PUID and PGID) write access to it, then retry",
            code="output_not_writable",
        )


async def check_targets(
    targets: Iterable[Path], *, explicit: bool, mm: MediaManagementSettings, session: AsyncSession
) -> None:
    """The checks of ``write_outputs`` before anything is generated, so no transcription or LLM
    money is spent on files that could not be written. The new bytes are not known yet, so
    Parlarr's own unmodified file counts as replaced: that needs an explicit regenerate or
    ``overwrite == "own_files"``."""
    paths = list(targets)
    rows = await _rows([str(path) for path in paths], session)
    replace = explicit or mm.overwrite == "own_files"
    for path in paths:
        current = await asyncio.to_thread(sha256_of, path)
        if error := _refusal(path, current, rows.get(str(path)), replace):
            raise error


async def write_outputs(
    files: Mapping[Path, bytes],
    *,
    video_path: Path,
    language: str,
    job_id: int | None,
    cue_set_id: int,
    explicit: bool,
    mm: MediaManagementSettings,
    session: AsyncSession,
    layouts: Mapping[Path, str | None] | None = None,
    resumed: Mapping[str, str] | None = None,
    intent: Path | None = None,
    style_hashes: Mapping[str, str] | None = None,
) -> list[GeneratedFileInfo]:
    """Write every target or none (01-architecture.md section 5 step 2): absent → write; ours
    and unmodified → replace only with ``overwrite == "own_files"`` or an explicit regenerate
    (left alone when it already holds these bytes); edited by the user → ``output_modified``;
    not ours → ``output_exists``. ``resumed`` maps the paths an earlier attempt of the same job
    was about to write to their sha256: a target holding exactly those bytes is that attempt's
    own file (it crashed between ``os.replace`` and the commit) and is adopted; identical bytes
    are never adopted otherwise. ``intent`` is where that map is recorded for the next
    attempt: only after every target passed the checks and before the first file is replaced,
    and only for the targets this attempt writes or adopts. Registry rows and
    ``cue_sets.rendered_at`` are updated in ``session``; the caller publishes ``output.written``
    after the commit. ``layouts`` maps ``.ass`` targets to their layout and ``style_hashes``
    layouts to the ``style_fingerprints`` the render used. When own files may be
    replaced, the registered outputs of the same video, language and kind under other names (an
    earlier file pattern) go through ``delete_output``; for ``.ass`` only those of a layout this
    write produces, so an inline write keeps the column file: an unmodified file is deleted,
    an edited one keeps its file and only loses its record."""
    paths = [str(path) for path in files]
    rows = await _rows(paths, session)
    replace = explicit or mm.overwrite == "own_files"
    pending: dict[Path, tuple[bytes, str]] = {}
    claimed: dict[str, str] = {}  # written or adopted by this job: recorded in ``intent``
    for path, data in files.items():
        new = hashlib.sha256(data).hexdigest()
        current = await asyncio.to_thread(sha256_of, path)
        row = rows.get(str(path))
        ours = row is not None and row.sha256 == current
        if current == new and not ours and (resumed or {}).get(str(path)) == new:
            claimed[str(path)] = new  # this job's crashed attempt wrote it: adopted
        elif not (ours and current == new) and (error := _refusal(path, current, row, replace)):
            raise error
        pending[path] = (data, new if current != new else "")
        if current != new:
            claimed[str(path)] = new
    if intent is not None:
        await asyncio.to_thread(write_json_atomic, intent, claimed)
    for path, (data, write) in pending.items():
        if write:
            await asyncio.to_thread(_write_atomic, path, data)
    stat = await asyncio.to_thread(video_path.stat)
    out: list[GeneratedFile] = []
    for path, (data, _) in pending.items():
        is_srt = path.suffix == ".srt"
        layout = None if is_srt else (layouts or {}).get(path)
        values = {
            "video_path": str(video_path),
            "language": language,
            "kind": "srt" if is_srt else "ass",
            "layout": layout,
            # An SRT file carries no style.
            "style_hash": None if is_srt else (style_hashes or {}).get(layout or ""),
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "video_size": stat.st_size,
            "video_mtime_ns": stat.st_mtime_ns,
            "job_id": job_id,
            "cue_set_id": cue_set_id,
            "updated_at": payloads.now(),
        }
        # One statement: another job for this video and language can record the same file at
        # once (one names the language, the other resolves it: generate:<path>:auto, #160).
        insert = dialect_insert(session, GeneratedFile).values(path=str(path), **values)
        upsert = insert.on_conflict_do_update(index_elements=[GeneratedFile.path], set_=values)
        result = await session.scalars(
            upsert.returning(GeneratedFile), execution_options={"populate_existing": True}
        )
        out.append(result.one())
    if replace:  # section 5 step 5: own outputs of an earlier file pattern
        # An .ass row counts only when this write produces its layout: an inline regenerate
        # (the Bazarr hook uses the style default) must not delete the column file of `both`.
        written = [(row.kind, row.layout) for row in out]
        same = [
            GeneratedFile.kind == "srt"
            if kind == "srt"
            else sa.and_(GeneratedFile.kind == "ass", GeneratedFile.layout == layout)
            for kind, layout in set(written)
        ]
        stale = await session.scalars(
            sa.select(GeneratedFile.id).where(
                GeneratedFile.video_path == str(video_path),
                GeneratedFile.language == language,
                sa.or_(*same),
                GeneratedFile.path.not_in(paths),
            )
        )
        for file_id in list(stale):
            await delete_output(file_id, session)
    await session.execute(
        sa.update(CueSet).where(CueSet.id == cue_set_id).values(rendered_at=payloads.now())
    )
    await session.flush()
    return [_info(row) for row in out]


async def delete_output(file_id: int, session: AsyncSession) -> bool:
    """Delete an output file only if its bytes still match the registry; otherwise (edited by
    the user) only the registry row is dropped. Returns False in that case."""
    row = await session.get(GeneratedFile, file_id)
    if row is None:
        raise NotFound(f"output {file_id} does not exist")
    path = Path(row.path)
    current = await asyncio.to_thread(sha256_of, path)
    if current == row.sha256:
        await asyncio.to_thread(path.unlink, missing_ok=True)
        log.info("deleted %s", path.name)
        publish_after_commit(
            session,
            events.EventType.OUTPUT_DELETED,
            events.OutputDeleted(video_path=row.video_path, paths=[row.path]),
        )
    elif current is not None:
        log.warning("%s was edited since Parlarr wrote it; only its record is removed", path.name)
    await session.delete(row)
    return current is None or current == row.sha256


_NO_HARD_LINKS = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.EMLINK}


def _move(source: Path, target: Path) -> bool:
    """Rename without replacing anything: ``os.link`` fails atomically when the target exists
    (a dangling symlink included). Filesystems without hard links (FAT/exFAT, many SMB and
    FUSE mounts) reserve the target with ``O_EXCL`` instead. A cross-device or other error
    keeps the old name; nothing here raises."""
    try:
        os.link(source, target, follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in _NO_HARD_LINKS:
            log.warning("cannot rename %s to %s: %s", source.name, target.name, exc.strerror)
            return False
        return _reserve_and_replace(source, target)
    try:
        os.unlink(source)
    except OSError as exc:  # undo the link so the file keeps exactly one name
        log.warning("cannot rename %s to %s: %s", source.name, target.name, exc.strerror)
        try:
            os.unlink(target)
        except OSError:
            log.warning("%s is now also named %s", source.name, target.name)
        return False
    return True


def _reserve_and_replace(source: Path, target: Path) -> bool:
    # ponytail: something could swap the reserved placeholder between os.open and os.replace;
    # renameat2(RENAME_NOREPLACE) closes that window where the platform and filesystem have it.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        os.close(os.open(target, flags, 0o600))
    except OSError as exc:  # taken, a dangling symlink included
        log.warning("cannot rename %s to %s: %s", source.name, target.name, exc.strerror)
        return False
    try:
        os.replace(source, target)
    except OSError as exc:
        log.warning("cannot rename %s to %s: %s", source.name, target.name, exc.strerror)
        with contextlib.suppress(OSError):
            os.unlink(target)
        return False
    return True


async def rename_outputs(
    old_video: Path, new_video: Path, session: AsyncSession
) -> list[GeneratedFileInfo]:
    """Follow an *arr rename: own unmodified outputs get the new video base name (a modified or
    missing file, or a taken name, is left alone), and ``video_path`` moves in
    ``generated_files``, ``cue_sets``, ``probe_results`` and active jobs."""
    old, new = str(old_video), str(new_video)
    rows = list(
        await session.scalars(sa.select(GeneratedFile).where(GeneratedFile.video_path == old))
    )
    renamed: list[GeneratedFile] = []
    for row in rows:
        path = Path(row.path)
        name = path.name
        if name.startswith(old_video.stem):
            name = new_video.stem + name[len(old_video.stem) :]
        target = new_video.parent / name
        if await asyncio.to_thread(sha256_of, path) == row.sha256 and target != path:
            if await asyncio.to_thread(_move, path, target):
                row.path = str(target)
                renamed.append(row)
        elif target != path:
            log.warning("%s is missing or was edited; it keeps its name", path.name)
        row.video_path = new
    await session.execute(sa.update(CueSet).where(CueSet.video_path == old).values(video_path=new))
    await session.execute(sa.delete(ProbeResultRow).where(ProbeResultRow.video_path == new))
    await session.execute(
        sa.update(ProbeResultRow).where(ProbeResultRow.video_path == old).values(video_path=new)
    )
    jobs = await session.scalars(
        sa.select(Job).where(Job.video_path == old, Job.status.in_(list(ACTIVE)))
    )
    for job in jobs:
        job.video_path = new
        job.payload = {**job.payload, "video_path": new}
    await session.flush()
    return [_info(row) for row in renamed]


def file_status(
    row: GeneratedFile,
    *,
    edited_at: datetime | None,
    rendered_at: datetime | None,
    style_hashes: Mapping[str, str] | None = None,
) -> FileStatus:
    """``missing``, ``modified`` (user edit), ``out_of_date`` (the video changed, the cues were
    edited after rendering, or the style differs from ``style_hashes``, the current
    ``style_fingerprints``) or ``ok`` (01-architecture.md section 5 step 7). Blocking IO."""
    path = Path(row.path)
    current = sha256_of(path)
    if current is None:
        return "missing"
    if current != row.sha256:
        return "modified"
    try:
        stat = os.stat(row.video_path)
    except OSError:
        return "out_of_date"
    if (stat.st_size, stat.st_mtime_ns) != (row.video_size, row.video_mtime_ns):
        return "out_of_date"
    if edited_at is not None and (rendered_at is None or edited_at > rendered_at):
        return "out_of_date"
    if style_changed(row, style_hashes):
        return "out_of_date"
    return "ok"


def style_changed(row: GeneratedFile, style_hashes: Mapping[str, str] | None) -> bool:
    """The output was rendered with another style than the current fingerprint for its layout
    in ``style_hashes``; rows without a fingerprint (SRT, written before it was recorded) never
    count as changed."""
    current = (style_hashes or {}).get(row.layout or "")
    return None not in (row.style_hash, current) and row.style_hash != current
