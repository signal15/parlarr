import httpx2
import pytest
from fastapi import FastAPI

from parlarr import __version__
from parlarr.api.routes import system
from parlarr.core import ffmpeg
from parlarr.db import migrate
from tests.helpers import has_libass, require
from tests.plugins.app import complete_setup, make_client, running_app

pytestmark = pytest.mark.anyio


def fake_caps(has_libass: bool) -> ffmpeg.FfmpegCapabilities:
    filters = frozenset({"scale", "ass", "subtitles"} if has_libass else {"scale"})
    return ffmpeg.FfmpegCapabilities(
        version="7.1-test",
        has_libass=has_libass,
        subtitle_encoders=frozenset({"ass", "srt"}),
        subtitle_decoders=frozenset({"ass", "subrip"}),
        filters=filters,
    )


async def status_with(
    monkeypatch: pytest.MonkeyPatch, caps: ffmpeg.FfmpegCapabilities | None
) -> dict[str, object]:
    async def capabilities(*, timeout: float = 30.0) -> ffmpeg.FfmpegCapabilities:
        if caps is None:
            raise ffmpeg.FfmpegError("cannot start ffmpeg: No such file or directory")
        return caps

    monkeypatch.setattr(ffmpeg, "capabilities", capabilities)
    async with running_app() as app:
        done = await complete_setup(app)
        async with make_client(app, api_key=done.api_key) as client:
            response = await client.get("/api/v1/system/status")
            assert response.status_code == 200
            data: dict[str, object] = response.json()
            return data


@pytest.mark.parametrize("libass", [True, False])
async def test_lesson8_system_status_reports_libass(
    db_url: str, monkeypatch: pytest.MonkeyPatch, libass: bool
) -> None:
    """Spec lesson 8: Homebrew's ffmpeg lacks libass; the status page must say so."""
    ffmpeg_info = (await status_with(monkeypatch, fake_caps(libass)))["ffmpeg"]
    assert isinstance(ffmpeg_info, dict)
    assert ffmpeg_info["hasLibass"] is libass
    assert ffmpeg_info["available"] is True
    assert ffmpeg_info["version"] == "7.1-test"
    assert ffmpeg_info["encoders"] == ["ass", "srt"]


async def test_lesson8_real_ffmpeg_matches_filter_probe(
    app: FastAPI, api_client: httpx2.AsyncClient
) -> None:
    """The real probe agrees with the test suite's own libass check (skips without ffmpeg)."""
    await complete_setup(app)
    data = (await api_client.get("/api/v1/system/status")).json()
    require("ffmpeg", data["ffmpeg"]["available"], "ffmpeg/ffprobe not installed")
    assert data["ffmpeg"]["hasLibass"] is has_libass()


async def test_status_without_ffmpeg(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    data = await status_with(monkeypatch, None)
    assert data["ffmpeg"] == {
        "available": False,
        "version": None,
        "hasLibass": False,
        "encoders": [],
        "decoders": [],
        "filters": [],
    }


async def test_status_fields(app: FastAPI, db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance 9: versions, database type and revision, ffmpeg."""

    async def fake_tesseract() -> dict[str, object]:
        return {"available": True, "version": "5.5.0", "languages": ["eng", "fra"]}

    monkeypatch.setattr(system, "tesseract_info", fake_tesseract)
    done = await complete_setup(app)
    async with make_client(app, api_key=done.api_key) as client, make_client(app) as anon:
        data = (await client.get("/api/v1/system/status")).json()
        assert (await anon.get("/api/v1/system/status")).status_code == 401
    assert data["appName"] == "Parlarr"
    assert data["version"] == __version__
    assert data["pythonVersion"].startswith("3.14")
    assert data["databaseType"] == ("sqlite" if db_url.startswith("sqlite") else "postgresql")
    assert data["databaseVersion"]
    assert data["migrationRevision"] == migrate.head()
    assert data["port"] == 9797
    assert data["urlBase"] == ""
    assert data["tesseract"] == {"available": True, "version": "5.5.0", "languages": ["eng", "fra"]}
    assert isinstance(data["localWhisperAvailable"], bool)
    assert data["transcriptionLeavesLocalNetwork"] is None
    assert data["startTime"].endswith("Z")
    assert data["uptimeSeconds"] >= 0


async def test_tesseract_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    async def fake_run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        calls.append(args)
        if args[1] == "--version":
            return ffmpeg.RunResult(b"tesseract 5.5.0\n leptonica-1.85\n", b"")
        return ffmpeg.RunResult(
            b'List of available languages in "/usr/share" (2):\neng\nfra\n', b""
        )

    monkeypatch.setattr(ffmpeg, "run", fake_run)
    assert await system.tesseract_info() == {
        "available": True,
        "version": "5.5.0",
        "languages": ["eng", "fra"],
    }

    async def missing(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        raise ffmpeg.FfmpegError("cannot start tesseract")

    monkeypatch.setattr(ffmpeg, "run", missing)
    assert await system.tesseract_info() == {"available": False, "version": None, "languages": []}
