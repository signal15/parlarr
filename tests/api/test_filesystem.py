"""``GET /api/v1/filesystem`` (D-A13, SEC-34): directory names anywhere, video files only inside
the library roots, no symlink escape."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def tree(client: httpx2.AsyncClient, tmp_path: Path) -> Path:
    root = tmp_path / "media"
    (root / "Films" / "Invented Film (2021)").mkdir(parents=True)
    (root / "Films" / "Invented Film (2021)" / "Invented Film (2021).mkv").write_bytes(b"12345")
    (root / "Films" / "notes.txt").write_text("not a video")
    (root / "Films" / ".hidden").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.mkv").write_bytes(b"video")
    (outside / "Folder").mkdir()
    (root / "Films" / "Escape.mkv").symlink_to(outside / "Secret.mkv")
    (root / "Films" / "etc").symlink_to("/etc")
    await put_settings("media_management", libraryRoots=[str(root)])
    return root


async def test_filesystem_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        assert (await anon.get("/api/v1/filesystem")).status_code == 401


async def test_start_lists_filesystem_and_library_roots(
    client: httpx2.AsyncClient, tree: Path
) -> None:
    body = (await client.get("/api/v1/filesystem")).json()
    assert body["path"] is None and body["parent"] is None
    assert [e["path"] for e in body["entries"]] == ["/", str(tree)]


async def test_inside_a_root_lists_folders_and_videos(
    client: httpx2.AsyncClient, tree: Path
) -> None:
    films = tree / "Films"
    body = (await client.get("/api/v1/filesystem", params={"path": str(films)})).json()
    assert body["path"] == str(films.resolve())
    assert body["parent"] == str(tree.resolve())
    entries = [(e["name"], e["type"], e["size"]) for e in body["entries"]]
    assert entries == [("etc", "directory", None), ("Invented Film (2021)", "directory", None)]
    film = films / "Invented Film (2021)"
    videos = (await client.get("/api/v1/filesystem", params={"path": str(film)})).json()
    assert [(e["name"], e["type"], e["size"]) for e in videos["entries"]] == [
        ("Invented Film (2021).mkv", "video", 5)
    ]


async def test_outside_the_roots_only_directory_names(
    client: httpx2.AsyncClient, tree: Path, tmp_path: Path
) -> None:
    body = await client.get("/api/v1/filesystem", params={"path": str(tmp_path / "outside")})
    assert [(e["name"], e["type"]) for e in body.json()["entries"]] == [("Folder", "directory")]
    escaped = await client.get("/api/v1/filesystem", params={"path": str(tree / "Films" / "etc")})
    assert escaped.status_code == 200
    assert all(e["type"] == "directory" for e in escaped.json()["entries"])  # names only
    assert escaped.json()["path"] == str(Path("/etc").resolve())


@pytest.mark.parametrize(
    ("path", "status"), [("relative/path", 400), ("/no/such/dir", 404), ("/etc/hosts", 404)]
)
async def test_bad_paths(client: httpx2.AsyncClient, tree: Path, path: str, status: int) -> None:
    response = await client.get("/api/v1/filesystem", params={"path": path})
    assert response.status_code == status


async def test_library_only_offers_the_library_roots(
    client: httpx2.AsyncClient, tree: Path
) -> None:
    """Issue #133: the video pickers (``libraryOnly``) start at the library roots, not at
    ``/``; "Up" from a root goes back to that list, and a symlink out of a root is not shown."""
    library = {"libraryOnly": "true"}
    start = (await client.get("/api/v1/filesystem", params=library)).json()
    assert start == {
        "path": None,
        "parent": None,
        "entries": [{"name": str(tree), "path": str(tree), "type": "directory", "size": None}],
    }
    root = (await client.get("/api/v1/filesystem", params={**library, "path": str(tree)})).json()
    assert root["parent"] is None
    films = tree / "Films"
    inside = (await client.get("/api/v1/filesystem", params={**library, "path": str(films)})).json()
    assert inside["parent"] == str(tree.resolve())
    assert [e["name"] for e in inside["entries"]] == ["Invented Film (2021)"]  # no "etc" link


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/etc",
        "{tree}/..",
        "{tree}/../outside",
        "{tree}/Films/etc",
        "{tree}/Films/../../outside",
    ],
)
async def test_library_only_refuses_paths_outside_the_roots(
    client: httpx2.AsyncClient, tree: Path, path: str
) -> None:
    """Absolute paths, ``..`` traversal and symlinks out of the roots are 403
    ``path_not_allowed``, whether the directory exists or not."""
    params = {"libraryOnly": "true", "path": path.format(tree=tree)}
    response = await client.get("/api/v1/filesystem", params=params)
    assert (response.status_code, response.json()["code"]) == (403, "path_not_allowed")
    missing = await client.get(
        "/api/v1/filesystem", params={"libraryOnly": "true", "path": "/no/such/dir"}
    )
    assert (missing.status_code, missing.json()["code"]) == (403, "path_not_allowed")
