"""Output names, the overwrite policy, atomic writes, the registry, deletion, renames and the
file status (01-architecture.md section 5, SEC-31, SEC-32)."""

import errno
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import ParlarrError
from parlarr.core.languages import get_language
from parlarr.core.models import Cue, LitPair
from parlarr.db.models.jobs import Job
from parlarr.db.models.pipeline import CueSet, GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.pipeline import outputs
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.pipeline.models import SourceChoice, SourcePlan
from parlarr.pipeline.outputs import (
    check_targets,
    delete_output,
    file_status,
    rename_outputs,
    target_paths,
    write_outputs,
)
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.sections.sources import SourceKind

pytestmark = pytest.mark.anyio

FRENCH = get_language("fr")
JAPANESE = get_language("ja")
PLAN = SourcePlan(
    language="fr",
    primary=SourceChoice(kind=SourceKind.WHISPER, ref=None, label="Whisper transcription"),
    reference=None,
    native_reference=None,
    audio_stream_index=1,
    fallbacks=[],
    skipped=[],
    verdicts=[],
)
CUES = [
    Cue(
        index=0,
        start_ms=0,
        end_ms=1000,
        source="Bonjour",
        tokens=["Bonjour"],
        lit=[LitPair(gloss="hello", token=0)],
        natural="Hello",
    )
]


def test_default_pattern_and_variables(tmp_path: Path) -> None:
    assert FRENCH is not None and JAPANESE is not None
    video = tmp_path / "Invented Film (2021).mkv"
    mm = MediaManagementSettings()
    assert target_paths(video, FRENCH, ["inline"], mm, "en") == {
        "inline": tmp_path / "Invented Film (2021).fr.learn.ass"
    }
    both = MediaManagementSettings(srt_fallback=True)
    assert target_paths(video, FRENCH, ["inline", "column"], both, "en") == {
        "inline": tmp_path / "Invented Film (2021).fr.learn.inline.ass",
        "column": tmp_path / "Invented Film (2021).fr.learn.column.ass",
        "srt": tmp_path / "Invented Film (2021).fr.learn.srt",
    }
    custom = MediaManagementSettings(file_pattern="{base}.{lang3}-{native}.{layout}.ass")
    assert target_paths(video, JAPANESE, ["column"], custom, "English")["column"].name == (
        "Invented Film (2021).jpn-en.column.ass"
    )


def test_patterns_cannot_escape_the_video_folder(tmp_path: Path) -> None:
    """SEC-31: separators are refused in the pattern and after substitution."""
    assert FRENCH is not None
    with pytest.raises(ValueError, match="path separator"):
        MediaManagementSettings(file_pattern="{base}/../x.ass")
    tricky = MediaManagementSettings.model_construct(file_pattern="{base}.{native}.ass")
    with pytest.raises(ParlarrError) as caught:
        target_paths(tmp_path / "v.mkv", FRENCH, ["inline"], tricky, "../../etc")
    assert caught.value.code == "path_not_allowed"
    # A video whose name contains ".." still lands next to the video.
    odd = tmp_path / "..mkv"
    assert (
        target_paths(odd, FRENCH, ["inline"], MediaManagementSettings(), "en")["inline"].parent
        == tmp_path
    )


async def make_cue_set(video: Path) -> int:
    async with session_scope() as session:
        return await save_cue_set(str(video), "fr", None, PLAN, CUES, session)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def write(
    video: Path,
    data: bytes,
    *,
    explicit: bool = False,
    resumed: dict[str, str] | None = None,
    **settings: Any,
) -> list[events.GeneratedFileInfo]:
    target = video.with_name(f"{video.stem}.fr.learn.ass")
    async with session_scope() as session:
        return await write_outputs(
            {target: data},
            video_path=video,
            language="fr",
            job_id=None,
            cue_set_id=await make_cue_set(video),
            explicit=explicit,
            mm=MediaManagementSettings(**settings),
            session=session,
            layouts={target: "inline"},
            resumed=resumed,
        )


async def register(target: Path, data: bytes, video: Path) -> None:
    async with session_scope() as session:
        session.add(
            GeneratedFile(
                path=str(target),
                video_path=str(video),
                language="fr",
                kind="ass",
                layout="inline",
                sha256=sha(data),
                size=len(data),
                video_size=1,
                video_mtime_ns=1,
            )
        )


OLD, NEW, EDITED = b"old output", b"new output", b"edited by the user"


@pytest.mark.parametrize(
    ("on_disk", "registered", "settings", "explicit", "expected"),
    [
        (None, None, {}, False, NEW),
        (OLD, None, {"overwrite": "own_files"}, True, "output_exists"),
        (OLD, OLD, {}, False, "output_exists"),
        (OLD, OLD, {"overwrite": "own_files"}, False, NEW),
        (OLD, OLD, {}, True, NEW),
        (EDITED, OLD, {"overwrite": "own_files"}, True, "output_modified"),
        (NEW, None, {}, False, "output_exists"),  # identical bytes alone prove nothing
        (NEW, None, {"resumed": True}, False, NEW),  # this job's crashed attempt: adopted
        (NEW, NEW, {}, False, NEW),  # ours and already these bytes: left alone
        (NEW, OLD, {}, True, "output_modified"),  # edited, even if to the new bytes
    ],
    ids=[
        "absent",
        "foreign",
        "own-never",
        "own-own_files",
        "own-explicit",
        "own-modified",
        "identical-foreign",
        "identical-resumed",
        "identical-own",
        "identical-edited",
    ],
)
async def test_output_policy_table(
    job_db: None,
    tmp_path: Path,
    on_disk: bytes | None,
    registered: bytes | None,
    settings: dict[str, Any],
    explicit: bool,
    expected: bytes | str,
) -> None:
    video = tmp_path / "Invented Film (2021).mkv"
    video.write_bytes(b"video")
    target = video.with_name(f"{video.stem}.fr.learn.ass")
    if on_disk is not None:
        target.write_bytes(on_disk)
    if registered is not None:
        await register(target, registered, video)
    settings = dict(settings)
    resumed = {str(target): sha(NEW)} if settings.pop("resumed", False) else None
    if isinstance(expected, str):
        with pytest.raises(ParlarrError) as caught:
            await write(video, NEW, explicit=explicit, resumed=resumed, **settings)
        assert caught.value.code == expected
        assert target.read_bytes() == on_disk  # never touched
        return
    infos = await write(video, NEW, explicit=explicit, resumed=resumed, **settings)
    assert target.read_bytes() == expected
    assert [i.path for i in infos] == [str(target)]
    async with session_scope() as session:
        row = await session.scalar(
            sa.select(GeneratedFile).where(GeneratedFile.path == str(target))
        )
    assert row is not None
    assert (row.sha256, row.size, row.layout, row.kind) == (sha(NEW), len(NEW), "inline", "ass")
    assert (row.video_size, row.video_mtime_ns) == (5, video.stat().st_mtime_ns)
    assert not list(tmp_path.glob(".*.parlarr-tmp"))


async def test_write_sets_rendered_at_and_keeps_everything_or_nothing(
    job_db: None, tmp_path: Path
) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")
    good, foreign = tmp_path / "v.fr.learn.inline.ass", tmp_path / "v.fr.learn.column.ass"
    foreign.write_bytes(b"someone else's file")
    cue_set_id = await make_cue_set(video)
    with pytest.raises(ParlarrError):
        async with session_scope() as session:
            await write_outputs(
                {good: b"a", foreign: b"b"},
                video_path=video,
                language="fr",
                job_id=None,
                cue_set_id=cue_set_id,
                explicit=False,
                mm=MediaManagementSettings(),
                session=session,
            )
    assert not good.exists()  # checked before anything is written
    async with session_scope() as session:
        await write_outputs(
            {good: b"a"},
            video_path=video,
            language="fr",
            job_id=None,
            cue_set_id=cue_set_id,
            explicit=False,
            mm=MediaManagementSettings(),
            session=session,
        )
    async with session_scope() as session:
        cue_set = await session.get(CueSet, cue_set_id)
    assert cue_set is not None and cue_set.rendered_at is not None


@pytest.mark.parametrize(
    ("on_disk", "registered", "settings", "explicit", "expected"),
    [
        (None, None, {}, False, None),
        (OLD, None, {"overwrite": "own_files"}, True, "output_exists"),
        (OLD, OLD, {}, False, "output_exists"),  # the new bytes are not known yet
        (OLD, OLD, {"overwrite": "own_files"}, False, None),
        (OLD, OLD, {}, True, None),
        (EDITED, OLD, {"overwrite": "own_files"}, True, "output_modified"),
    ],
    ids=["absent", "foreign", "own-never", "own-own_files", "own-explicit", "own-modified"],
)
async def test_preflight_policy_table(
    job_db: None,
    tmp_path: Path,
    on_disk: bytes | None,
    registered: bytes | None,
    settings: dict[str, Any],
    explicit: bool,
    expected: str | None,
) -> None:
    """Issue #121: the write checks before anything is generated (check_targets)."""
    video = tmp_path / "Invented Film (2021).mkv"
    target = video.with_name(f"{video.stem}.fr.learn.ass")
    if on_disk is not None:
        target.write_bytes(on_disk)
    if registered is not None:
        await register(target, registered, video)
    mm = MediaManagementSettings(**settings)
    async with session_scope() as session:
        if expected is None:
            await check_targets([target], explicit=explicit, mm=mm, session=session)
        else:
            with pytest.raises(ParlarrError) as caught:
                await check_targets([target], explicit=explicit, mm=mm, session=session)
            assert caught.value.code == expected
    assert (target.read_bytes() if target.exists() else None) == on_disk  # never touched


async def test_replacing_write_removes_own_outputs_of_an_earlier_pattern(
    job_db: None, tmp_path: Path, event_log: type
) -> None:
    """Section 5 step 5, issue #121: when own files may be replaced, Parlarr's other outputs of
    the same video, language and kind go (sha-checked); nothing else does."""
    log = event_log(events.EventType.OUTPUT_DELETED)
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")
    old = tmp_path / "v.fre.en.learn.inline.ass"  # the earlier pattern
    edited = tmp_path / "v.fre.en.learn.column.ass"
    srt = tmp_path / "v.fr.learn.srt"  # another kind: this write has no SRT
    spanish = tmp_path / "v.es.learn.ass"
    user = tmp_path / "v.fr.forced.ass"  # never registered
    for path in (old, edited, srt, spanish, user):
        path.write_bytes(OLD)
        if path is not user:
            await register(path, OLD, video)
    edited.write_bytes(EDITED)
    async with session_scope() as session:
        await session.execute(
            sa.update(GeneratedFile).where(GeneratedFile.path == str(srt)).values(kind="srt")
        )
        await session.execute(
            sa.update(GeneratedFile).where(GeneratedFile.path == str(spanish)).values(language="es")
        )
    await write(video, NEW)  # overwrite "never", not explicit: nothing is removed
    assert old.read_bytes() == OLD
    await write(video, NEW, explicit=True)
    assert not old.exists()
    assert edited.read_bytes() == EDITED  # the user's edit survives, unregistered
    assert srt.read_bytes() == spanish.read_bytes() == user.read_bytes() == OLD
    async with session_scope() as session:
        left = set(await session.scalars(sa.select(GeneratedFile.path)))
    assert left == {str(tmp_path / "v.fr.learn.ass"), str(srt), str(spanish)}
    assert log.of(events.EventType.OUTPUT_DELETED) == [
        {"videoPath": str(video), "paths": [str(old)]}
    ]


async def test_crash_leftover_temp_file_is_replaced(job_db: None, tmp_path: Path) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")
    leftover = tmp_path / ".v.fr.learn.ass.parlarr-tmp"
    leftover.write_bytes(b"half written garbage that is longer than the output")
    await write(video, NEW)
    assert (tmp_path / "v.fr.learn.ass").read_bytes() == NEW
    assert not leftover.exists()


async def test_symlinked_temp_file_is_refused(job_db: None, tmp_path: Path) -> None:
    media, outside = tmp_path / "media", tmp_path / "elsewhere"
    media.mkdir()
    outside.mkdir()
    victim = outside / "parlarr.db"
    victim.write_bytes(b"PRECIOUS DB")
    video = media / "v.mkv"
    video.write_bytes(b"v")
    planted = media / ".v.fr.learn.ass.parlarr-tmp"
    planted.symlink_to(victim)
    with pytest.raises(ParlarrError) as caught:
        await write(video, NEW)
    assert caught.value.code == "output_exists"
    assert victim.read_bytes() == b"PRECIOUS DB"
    assert planted.is_symlink()  # not opened by Parlarr, so not removed either
    assert not (media / "v.fr.learn.ass").exists()


async def test_failed_replace_leaves_no_temp_file(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")

    def broken(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(outputs.os, "replace", broken)
    with pytest.raises(OSError, match="disk full"):
        await write(video, NEW)
    assert not list(tmp_path.glob(".*.parlarr-tmp"))
    assert not (tmp_path / "v.fr.learn.ass").exists()


async def test_delete_only_unmodified_files(job_db: None, tmp_path: Path, event_log: type) -> None:
    log = event_log(events.EventType.OUTPUT_DELETED)
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")
    [info] = await write(video, NEW)
    async with session_scope() as session:
        assert await delete_output(info.id, session) is True
    assert not Path(info.path).exists()
    assert log.of(events.EventType.OUTPUT_DELETED) == [
        {"videoPath": str(video), "paths": [info.path]}
    ]
    [info] = await write(video, NEW)
    Path(info.path).write_bytes(EDITED)
    async with session_scope() as session:
        assert await delete_output(info.id, session) is False
    assert Path(info.path).read_bytes() == EDITED  # the user's edit survives
    async with session_scope() as session:
        assert await session.get(GeneratedFile, info.id) is None  # only the row is dropped
        with pytest.raises(ParlarrError):
            await delete_output(info.id, session)


async def test_rename_follows_the_video(job_db: None, tmp_path: Path) -> None:
    old = tmp_path / "Old Name.mkv"
    old.write_bytes(b"v")
    [info] = await write(old, NEW)
    edited_target = tmp_path / "Old Name.fr.learn.srt"
    edited_target.write_bytes(EDITED)
    await register(edited_target, OLD, old)
    async with session_scope() as session:
        session.add(ProbeResultRow(video_path=str(old), size=1, mtime_ns=1, data={}, verdicts={}))
        session.add(
            Job(
                type="generate",
                lane="media",
                status="queued",
                payload={"video_path": str(old)},
                title="t",
                requested_by="api",
                video_path=str(old),
                warnings=[],
            )
        )
    new = tmp_path / "New Name.mkv"
    os.rename(old, new)
    async with session_scope() as session:
        renamed = await rename_outputs(old, new, session)
    assert [r.path for r in renamed] == [str(tmp_path / "New Name.fr.learn.ass")]
    assert (tmp_path / "New Name.fr.learn.ass").read_bytes() == NEW
    assert edited_target.read_bytes() == EDITED  # modified: not renamed
    async with session_scope() as session:
        videos = set(await session.scalars(sa.select(GeneratedFile.video_path)))
        cue_videos = set(await session.scalars(sa.select(CueSet.video_path)))
        probe = await session.get(ProbeResultRow, str(new))
        job = await session.scalar(sa.select(Job))
    assert videos == cue_videos == {str(new)}
    assert probe is not None
    assert job is not None and job.video_path == str(new)
    assert job.payload["video_path"] == str(new)
    assert info.id in {r.id for r in renamed}


def no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """FAT/exFAT, many SMB and FUSE mounts: os.link is not supported."""

    def link(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(outputs.os, "link", link)


async def test_rename_works_without_hard_links(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_hard_links(monkeypatch)
    old = tmp_path / "Old.mkv"
    old.write_bytes(b"v")
    [info] = await write(old, NEW)
    new = tmp_path / "New.mkv"
    os.rename(old, new)
    async with session_scope() as session:
        renamed = await rename_outputs(old, new, session)
    assert [r.path for r in renamed] == [str(tmp_path / "New.fr.learn.ass")]
    assert (tmp_path / "New.fr.learn.ass").read_bytes() == NEW
    assert not Path(info.path).exists()


async def test_rename_undoes_the_link_when_the_old_name_cannot_go(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = tmp_path / "Old.mkv"
    old.write_bytes(b"v")
    [info] = await write(old, NEW)
    real_unlink = os.unlink

    def unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        if str(path) == info.path:
            raise OSError(errno.EACCES, "Permission denied")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(outputs.os, "unlink", unlink)
    new = tmp_path / "New.mkv"
    os.rename(old, new)
    async with session_scope() as session:
        assert await rename_outputs(old, new, session) == []  # logged, never raised
    assert Path(info.path).read_bytes() == NEW
    assert not (tmp_path / "New.fr.learn.ass").exists()


@pytest.mark.parametrize("links", [True, False], ids=["hard-links", "no-hard-links"])
@pytest.mark.parametrize("kind", ["file", "dangling-symlink"])
async def test_rename_never_replaces_an_existing_target(
    job_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, links: bool
) -> None:
    if not links:
        no_hard_links(monkeypatch)
    old = tmp_path / "Old.mkv"
    old.write_bytes(b"v")
    [info] = await write(old, NEW)
    target = tmp_path / "New.fr.learn.ass"
    if kind == "file":
        target.write_bytes(b"the user's own file")
    else:
        target.symlink_to(tmp_path / "nowhere")
    new = tmp_path / "New.mkv"
    os.rename(old, new)
    async with session_scope() as session:
        assert await rename_outputs(old, new, session) == []
    assert Path(info.path).read_bytes() == NEW  # keeps its old name
    if kind == "file":
        assert target.read_bytes() == b"the user's own file"
    else:
        assert target.is_symlink() and not target.exists()


async def test_file_status(job_db: None, tmp_path: Path) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"v")
    [info] = await write(video, NEW)
    async with session_scope() as session:
        row = await session.get(GeneratedFile, info.id)
    assert row is not None
    now = row.updated_at
    assert file_status(row, edited_at=None, rendered_at=now) == "ok"
    assert file_status(row, edited_at=now, rendered_at=None) == "out_of_date"
    video.write_bytes(b"a longer video")
    assert file_status(row, edited_at=None, rendered_at=now) == "out_of_date"
    Path(row.path).write_bytes(EDITED)
    assert file_status(row, edited_at=None, rendered_at=now) == "modified"
    Path(row.path).unlink()
    assert file_status(row, edited_at=None, rendered_at=now) == "missing"
