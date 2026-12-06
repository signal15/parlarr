"""``library.commands``: path handling and dispatch without HTTP (02-contracts.md section 13.2).
The HTTP layer is covered in tests/api/test_command.py."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from parlarr.core.errors import ValidationFailed
from parlarr.core.paths import PathNotAllowedError
from parlarr.library import commands
from parlarr.library.commands import CommandRequest

pytestmark = pytest.mark.anyio

parse: TypeAdapter[CommandRequest] = TypeAdapter(CommandRequest)


@pytest.fixture
async def library(
    job_db: None, tmp_path: Path, media_management: Callable[..., Awaitable[None]]
) -> Path:
    root = tmp_path / "media"
    (root / "films").mkdir(parents=True)
    (root / "films" / "Invented Film.mkv").write_bytes(b"video")
    await media_management(roots=[root], mappings=[("/remote/media", str(root))])
    return root


async def test_local_path_maps_remote_paths_and_keeps_local_ones(library: Path) -> None:
    video = (library / "films" / "Invented Film.mkv").resolve()
    assert await commands.local_path("/remote/media/films/Invented Film.mkv") == video
    assert await commands.local_path(str(library / "films" / "Invented Film.mkv")) == video
    with pytest.raises(PathNotAllowedError):
        await commands.local_path("/remote/elsewhere/film.mkv")
    with pytest.raises(PathNotAllowedError):
        await commands.local_path("/remote/media/../../etc/passwd")
    with pytest.raises(ValidationFailed, match="does not exist"):
        await commands.local_path("/remote/media/films/Missing.mkv")


async def test_run_dispatches_on_the_name(library: Path) -> None:
    generate = parse.validate_python(
        {"name": "Generate", "path": "/remote/media/films/Invented Film.mkv", "language": "FR"}
    )
    assert isinstance(generate, commands.GenerateCommand) and generate.language == "fr"
    result = await commands.run(generate)
    assert (result.name, result.message, len(result.job_ids)) == (
        "Generate",
        "generation queued",
        1,
    )
    probe = await commands.run(
        parse.validate_python(
            {"name": "Probe", "path": str(library / "films" / "Invented Film.mkv")}
        )
    )
    assert probe.message == "probe queued" and probe.job_ids != result.job_ids
    sync = await commands.run(parse.validate_python({"name": "LibrarySync"}))
    assert sync.message == "library sync queued"
