"""SPA serving: static files, page fallback, shells, guards and the URL base (acceptance 10)."""

from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api import spa
from tests.plugins.app import PASSWORD, REMOTE_CLIENT, SetupDone, make_client, running_app

pytestmark = pytest.mark.anyio


async def test_static_files_are_public_with_cache_headers(
    anon_client: httpx2.AsyncClient, dist_dir: Path
) -> None:
    asset = await anon_client.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    icon = await anon_client.get("/favicon.ico")
    assert (icon.status_code, icon.headers["cache-control"]) == (200, "no-cache")


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/..%2f..%2fetc%2fpasswd", 404),
        ("/assets/..%2f..%2f..%2fpyproject.toml", 404),
        ("/assets/..%2f..%2fparlarr.db", 404),
        ("/%2fetc%2fpasswd", 303),  # an absolute path is just an unknown page
    ],
)
async def test_no_traversal_out_of_dist(
    app: FastAPI, setup_done: SetupDone, dist_dir: Path, path: str, status: int
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await client.get(path)
    assert response.status_code == status
    assert "root:" not in response.text


async def test_missing_asset_is_404_not_index(
    api_client: httpx2.AsyncClient, setup_done: SetupDone, dist_dir: Path
) -> None:
    response = await api_client.get("/assets/index-gone.js")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_symlink_out_of_dist_is_not_served(
    anon_client: httpx2.AsyncClient, setup_done: SetupDone, dist_dir: Path, tmp_path: Path
) -> None:
    (tmp_path / "outside.txt").write_text("private")
    (dist_dir / "leak.txt").symlink_to(tmp_path / "outside.txt")
    response = await anon_client.get("/leak.txt")
    assert "private" not in response.text


async def test_pages_need_a_session(app: FastAPI, setup_done: SetupDone, dist_dir: Path) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await client.get("/movies/12", params={"tab": "files"})
        assert response.status_code == 303
        assert response.headers["location"] == "/login?returnUrl=%2Fmovies%2F12%3Ftab%3Dfiles"
        for shell in ("/login", "/setup", "/setup/finish"):
            page = await client.get(shell)
            assert page.status_code == 200, shell
            assert '<base href="/">' in page.text
            assert page.headers["cache-control"] == "no-cache"
        await client.post("/login", data={"username": "admin", "password": PASSWORD})
        page = await client.get("/movies/12")
        assert (page.status_code, page.headers["content-type"]) == (200, "text/html; charset=utf-8")
        assert '<div id="root">' in page.text


async def test_basic_mode_serves_no_login_page(
    app: FastAPI, setup_done: SetupDone, dist_dir: Path
) -> None:
    """Issue #122: in Basic mode /login redirects to / (the browser prompt), never the form."""
    async with make_client(app, api_key=setup_done.api_key) as client:
        saved = await client.put("/api/v1/settings/general", json={"authMethod": "basic"})
        assert saved.status_code == 200
    async with make_client(app, REMOTE_CLIENT) as client:
        login = await client.get("/login", params={"returnUrl": "/movies"})
        assert (login.status_code, login.headers["location"]) == (303, "/")
        home = await client.get(login.headers["location"])
        assert home.status_code == 401
        assert home.headers["www-authenticate"].startswith('Basic realm="Parlarr"')
        assert (await client.get("/setup")).status_code == 200  # the wizard shell stays public


async def test_before_setup_pages_go_to_setup(
    anon_client: httpx2.AsyncClient, dist_dir: Path
) -> None:
    response = await anon_client.get("/movies")
    assert (response.status_code, response.headers["location"]) == (303, "/setup")
    for shell in ("/setup/account", "/login"):
        assert (await anon_client.get(shell)).status_code == 200


async def test_unknown_api_paths_are_json_404(
    api_client: httpx2.AsyncClient, setup_done: SetupDone, dist_dir: Path
) -> None:
    response = await api_client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_missing_build_is_a_clear_404(
    anon_client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(spa, "DIST_DIR", tmp_path / "nothing")
    response = await anon_client.get("/login")
    assert response.status_code == 404
    assert "not built" in response.json()["message"]


async def test_base_tag_is_inserted_when_absent(
    anon_client: httpx2.AsyncClient, dist_dir: Path
) -> None:
    (dist_dir / "index.html").write_text("<html><head><title>x</title></head></html>")
    page = await anon_client.get("/login")
    assert page.text.startswith('<html><head><base href="/">')


async def test_url_base(db_url: str, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SPA, API, /ping and cookies under PARLARR_URL_BASE=/parlarr (WebSocket: test_ws.py)."""
    monkeypatch.setenv("PARLARR_URL_BASE", "/parlarr")
    async with running_app() as app, make_client(app, REMOTE_CLIENT) as client:
        assert (await client.get("/parlarr/ping")).json() == {"status": "OK"}
        assert (await client.get("/ping")).status_code == 404
        setup = await client.post(
            "/parlarr/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
        )
        assert "path=/parlarr" in setup.headers["set-cookie"].lower()
        client.cookies.clear()
        page = await client.get("/parlarr/movies")
        assert page.headers["location"] == "/parlarr/login?returnUrl=%2Fparlarr%2Fmovies"
        login = await client.post(
            "/parlarr/login",
            data={"username": "admin", "password": PASSWORD, "returnUrl": "/parlarr/movies"},
        )
        assert login.headers["location"] == "/parlarr/movies"
        assert "path=/parlarr" in login.headers["set-cookie"].lower()
        # Only paths under the URL base are accepted as return targets.
        elsewhere = await client.post(
            "/parlarr/login",
            data={"username": "admin", "password": PASSWORD, "returnUrl": "/other/app"},
        )
        assert elsewhere.headers["location"] == "/parlarr/"
        shell = await client.get("/parlarr/movies")
        assert '<base href="/parlarr/">' in shell.text
        assert (await client.get("/parlarr/assets/index-abc123.js")).status_code == 200
        key = (await client.get("/parlarr/initialize.json")).json()["apiKey"]
        status = await client.get("/parlarr/api/v1/system/status", headers={"X-Api-Key": key})
        assert status.json()["urlBase"] == "/parlarr"
        assert (await client.get("/parlarr/api/openapi.json")).status_code == 200
        docs = await client.get("/parlarr/api/docs")
        assert '<script src="/parlarr/api/docs/init.js"></script>' in docs.text
        init = await client.get("/parlarr/api/docs/init.js")
        assert '"/parlarr/api/openapi.json"' in init.text
        assert (
            await client.get("/api/v1/system/status", headers={"X-Api-Key": key})
        ).status_code == 404
        logout = await client.get("/parlarr/logout")
        assert logout.headers["location"] == "/parlarr/login"
        redirect = await client.get("/parlarr")
        assert redirect.headers["location"].endswith("/parlarr/")
