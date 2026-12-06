"""Generated files over HTTP: list with status, download and delete (only unmodified files)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.pipeline.outputs import write_outputs
from parlarr.settings.sections.media_management import MediaManagementSettings
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def written(client: httpx2.AsyncClient, tmp_path: Path) -> list[Path]:
    """Two videos with one registered output each, inside the library root."""
    root = tmp_path / "media"
    root.mkdir()
    await put_settings("media_management", libraryRoots=[str(root)])
    paths = []
    for name in ("Alpha", "Beta"):
        video = root / f"{name}.mkv"
        video.write_bytes(b"video")
        target = root / f"{name}.fr.learn.ass"
        async with session_scope() as session:
            cue_set_id = await save_cue_set(str(video), "fr", None, PLAN, [cue(0)], session)
            await write_outputs(
                {target: f"[Script Info] {name}".encode()},
                video_path=video,
                language="fr",
                job_id=None,
                cue_set_id=cue_set_id,
                explicit=False,
                mm=MediaManagementSettings(),
                session=session,
                layouts={target: "inline"},
            )
        paths.append(target)
    return paths


async def test_output_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in [
            ("GET", "/api/v1/outputs"),
            ("GET", "/api/v1/outputs/1/content"),
            ("DELETE", "/api/v1/outputs/1"),
            ("POST", "/api/v1/outputs/delete"),
        ]:
            response = await anon.request(method, path, json={} if method == "POST" else None)
            assert response.status_code == 401, (method, path)


async def test_list_with_status(client: httpx2.AsyncClient, written: list[Path]) -> None:
    alpha, beta = written
    response = await client.get("/api/v1/outputs")
    assert response.status_code == 200
    body = response.json()
    assert [(o["path"], o["status"], o["layout"], o["kind"]) for o in body] == [
        (str(alpha), "ok", "inline", "ass"),
        (str(beta), "ok", "inline", "ass"),
    ]
    beta.write_text("edited")
    alpha_video = alpha.with_name("Alpha.mkv")
    only = await client.get("/api/v1/outputs", params={"videoPath": [str(alpha_video)]})
    assert [o["path"] for o in only.json()] == [str(alpha)]
    statuses = {o["path"]: o["status"] for o in (await client.get("/api/v1/outputs")).json()}
    assert statuses[str(beta)] == "modified"
    outside = await client.get("/api/v1/outputs", params={"videoPath": "/etc/x.mkv"})
    assert outside.status_code == 403


async def test_download_and_delete(client: httpx2.AsyncClient, written: list[Path]) -> None:
    alpha, beta = written
    listing = {o["path"]: o["id"] for o in (await client.get("/api/v1/outputs")).json()}
    content = await client.get(f"/api/v1/outputs/{listing[str(alpha)]}/content")
    assert content.status_code == 200
    assert content.content == b"[Script Info] Alpha"
    assert "attachment" in content.headers["content-disposition"]
    assert (await client.get("/api/v1/outputs/999/content")).status_code == 404
    deleted = await client.delete(f"/api/v1/outputs/{listing[str(alpha)]}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": [str(alpha)], "keptModified": []}
    assert not alpha.exists()
    assert (await client.delete(f"/api/v1/outputs/{listing[str(alpha)]}")).status_code == 404
    beta.write_text("edited by the user")
    kept = await client.delete(f"/api/v1/outputs/{listing[str(beta)]}")
    assert kept.status_code == 200
    assert kept.json() == {"deleted": [], "keptModified": [str(beta)]}  # the caller can tell
    assert beta.read_text() == "edited by the user"  # kept; only the record is gone
    assert (await client.get("/api/v1/outputs")).json() == []


async def test_bulk_delete(client: httpx2.AsyncClient, written: list[Path]) -> None:
    alpha, beta = written
    beta.write_text("edited")
    listing = {o["path"]: o["id"] for o in (await client.get("/api/v1/outputs")).json()}
    response = await client.post(
        "/api/v1/outputs/delete",
        json={"ids": [listing[str(alpha)]], "videoPaths": [str(beta.with_name("Beta.mkv"))]},
    )
    assert response.status_code == 200
    assert response.json() == {"deleted": [str(alpha)], "keptModified": [str(beta)]}
    assert not alpha.exists() and beta.exists()
    outside = await client.post("/api/v1/outputs/delete", json={"videoPaths": ["/etc/x.mkv"]})
    assert outside.status_code == 403


async def test_bulk_delete_with_an_unknown_id_deletes_nothing(
    client: httpx2.AsyncClient, written: list[Path]
) -> None:
    alpha, _ = written
    listing = {o["path"]: o["id"] for o in (await client.get("/api/v1/outputs")).json()}
    response = await client.post(
        "/api/v1/outputs/delete", json={"ids": [listing[str(alpha)], 99999]}
    )
    assert (response.status_code, response.json()["code"]) == (404, "not_found")
    assert "99999" in response.json()["message"]
    assert alpha.exists()


@pytest.mark.parametrize(
    "body",
    [{"ids": list(range(501))}, {"videoPaths": ["/a.mkv"] * 501}, {"videoPaths": [""]},
     {"videoPaths": ["/" + "a" * 4096]}],
)  # fmt: skip
async def test_bulk_delete_bounds_are_422(
    client: httpx2.AsyncClient, body: dict[str, object]
) -> None:
    response = await client.post("/api/v1/outputs/delete", json=body)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


async def test_list_video_path_bounds_are_422(client: httpx2.AsyncClient) -> None:
    many = await client.get("/api/v1/outputs", params=[("videoPath", "/a.mkv")] * 501)
    long = await client.get("/api/v1/outputs", params={"videoPath": "/" + "a" * 4096})
    assert (many.status_code, long.status_code) == (422, 422)
