"""``/api/v1/style``: palettes, fonts and the live preview (PR-21; spec section 6, lesson 8).

Real preview frames need ffmpeg with libass (marker ``libass``: skips on Homebrew's ffmpeg, runs in
CI and in the Docker image). The other tests replace ffmpeg with a fake that writes a PNG.
"""

import os
import shutil
import struct
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes import style as style_route
from parlarr.core import ffmpeg
from parlarr.renderer import fonts as fonts_module
from parlarr.settings.sections.output_style import DEFAULT_PALETTE, OutputStyleSettings
from tests.helpers import TESTS_DIR
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings
from tests.synth.media import SynthMedia

pytestmark = pytest.mark.anyio

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
FIXTURE_FONTS = TESTS_DIR / "fixtures" / "fonts"
LIBASS = ffmpeg.FfmpegCapabilities(
    version="7.1",
    has_libass=True,
    subtitle_encoders=frozenset(),
    subtitle_decoders=frozenset(),
    filters=frozenset({"ass", "subtitles"}),
)


def preview_body(**extra: Any) -> dict[str, Any]:
    return {"style": {}, "layout": "inline", "language": "fr", **extra}


def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(PNG_MAGIC)
    width, height = struct.unpack(">II", data[16:24])
    return width, height


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
def fonts(app: FastAPI) -> Path:
    """The committed OFL test fonts as the user's ``<config>/fonts``."""
    target: Path = app.state.config.config_dir / "fonts"
    shutil.copytree(FIXTURE_FONTS, target)
    return target


@pytest.fixture
async def library(client: httpx2.AsyncClient, tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    await put_settings("media_management", libraryRoots=[str(root)])
    return root


class FakeFfmpeg:
    """ffmpeg stand-in: records preview runs (script text, args) and writes a PNG."""

    def __init__(self) -> None:
        self.scripts: list[str] = []
        self.args: list[list[str]] = []

    async def run(
        self, args: Sequence[str], *, timeout: float, cwd: str | os.PathLike[str] | None = None
    ) -> ffmpeg.RunResult:
        self.scripts.append((Path(str(cwd)) / "preview.ass").read_text(encoding="utf-8"))
        self.args.append(list(args))
        Path(args[-1]).write_bytes(PNG_MAGIC + b"fake")
        return ffmpeg.RunResult(b"", b"")

    async def probe(self, path: str | os.PathLike[str], *, timeout: float = 60) -> dict[str, Any]:
        return {"format": {"duration": "60.000"}}


@pytest.fixture
def fake_ffmpeg(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FakeFfmpeg:
    fake = FakeFfmpeg()
    monkeypatch.setattr(ffmpeg, "run", fake.run)
    monkeypatch.setattr(ffmpeg, "probe", fake.probe)
    app.state.ffmpeg = LIBASS
    return fake


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/api/v1/style/palettes"), ("GET", "/api/v1/style/fonts")]
    + [("POST", "/api/v1/style/preview")],
)
async def test_style_routes_need_the_api_key(
    app: FastAPI, setup_done: SetupDone, method: str, path: str
) -> None:
    async with make_client(app) as anon:
        response = await anon.request(method, path, json=preview_body())
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_palettes_list_only_the_safe_default(client: httpx2.AsyncClient) -> None:
    body = (await client.get("/api/v1/style/palettes")).json()
    assert body == [
        {
            "id": "parlarr",
            "name": "Parlarr (colour-blind safe)",
            "colors": list(DEFAULT_PALETTE),
            "colorblindSafe": True,
        }
    ]


async def test_fonts_list_installed_and_missing_families(
    client: httpx2.AsyncClient, fonts: Path
) -> None:
    await put_settings("output_style", fonts={"he": "Invented Serif"})
    body = (await client.get("/api/v1/style/fonts")).json()
    by_family = {font["family"]: font for font in body}
    assert by_family["Noto Sans"] == {
        "family": "Noto Sans",
        "scripts": by_family["Noto Sans"]["scripts"],
        "file": "NotoSans-Regular.ttf",
        "available": True,
    }
    assert "Latin" in by_family["Noto Sans"]["scripts"]
    assert by_family["Invented Serif"]["available"] is False


async def test_a_font_added_later_is_listed(
    client: httpx2.AsyncClient, app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty system font folder: CI and the Docker image ship Noto Sans in /usr/share/fonts.
    monkeypatch.setattr(fonts_module, "SYSTEM_FONT_DIR", tmp_path / "system-fonts")
    target: Path = app.state.config.config_dir / "fonts"
    target.mkdir()
    before = (await client.get("/api/v1/style/fonts")).json()
    assert not any(f["available"] and f["family"] == "Noto Sans" for f in before)
    shutil.copy(FIXTURE_FONTS / "NotoSans-Regular.ttf", target)
    os.utime(target, ns=(1, 1))  # a different folder mtime, however coarse the filesystem clock
    after = (await client.get("/api/v1/style/fonts")).json()
    assert any(f["available"] and f["family"] == "Noto Sans" for f in after)


async def test_preview_outside_library_roots_is_403(
    client: httpx2.AsyncClient, library: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere" / "Invented Film (2021).mkv"
    outside.parent.mkdir()
    outside.write_bytes(b"video")
    response = await client.post("/api/v1/style/preview", json=preview_body(videoPath=str(outside)))
    assert response.status_code == 403
    assert response.json()["code"] == "path_not_allowed"
    assert str(outside) not in response.text


@pytest.mark.parametrize("relative", ["../outside.mkv", "../media2/film.mkv", "film\x00.mkv"])
async def test_preview_escaping_paths_are_rejected(
    client: httpx2.AsyncClient, library: Path, relative: str
) -> None:
    (library.parent / "media2").mkdir()
    (library.parent / "media2" / "film.mkv").write_bytes(b"video")
    (library.parent / "outside.mkv").write_bytes(b"video")
    response = await client.post(
        "/api/v1/style/preview", json=preview_body(videoPath=f"{library}/{relative}")
    )
    assert response.status_code == 403
    assert response.json()["code"] == "path_not_allowed"


async def test_preview_symlink_escaping_the_roots_is_403(
    client: httpx2.AsyncClient, library: Path, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.mkv"
    secret.write_bytes(b"video")
    (library / "link.mkv").symlink_to(secret)
    response = await client.post(
        "/api/v1/style/preview", json=preview_body(videoPath=str(library / "link.mkv"))
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "path", ["/", "/etc/hosts", "Invented Film (2021).mkv", "{library}/../../../etc/hosts"]
)
async def test_preview_confines_video_path_like_probe(
    client: httpx2.AsyncClient, library: Path, path: str
) -> None:
    """Issue #133: ``POST /style/preview`` confines ``videoPath`` with the ``confine()`` of
    ``GET /probe``: system paths, relative paths and traversal are 403 for both."""
    video = path.format(library=library)
    preview = await client.post("/api/v1/style/preview", json=preview_body(videoPath=video))
    probe = await client.get("/api/v1/probe", params={"videoPath": video})
    assert (preview.status_code, preview.json()["code"]) == (403, "path_not_allowed")
    assert (probe.status_code, probe.json()["code"]) == (403, "path_not_allowed")


async def test_preview_missing_video_is_404(client: httpx2.AsyncClient, library: Path) -> None:
    response = await client.post(
        "/api/v1/style/preview", json=preview_body(videoPath=str(library / "gone.mkv"))
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        preview_body(language="not-a-language"),
        preview_body(layout="both"),
        preview_body(positionMs=-1),
        preview_body(style={"palette": ["#FFFFFF"]}),
        preview_body(
            cues=[{"index": 0, "startMs": 0, "endMs": 1, "source": "a", "tokens": ["a"],
                   "lit": [["a", 0]], "natural": "a"}] * 4
        ),
        preview_body(
            cues=[{"index": 0, "startMs": 0, "endMs": 1, "source": "a", "tokens": ["a"] * 65,
                   "lit": [["a", 0]], "natural": "a"}]
        ),
        preview_body(
            cues=[{"index": 0, "startMs": 0, "endMs": 1, "source": "a", "tokens": ["a" * 201],
                   "lit": [["a", 0]], "natural": "a"}]
        ),
        preview_body(
            cues=[{"index": 0, "startMs": 0, "endMs": 1, "source": "a", "tokens": ["a"],
                   "lit": [["a", 0]], "natural": "a" * 1_001}]
        ),
    ],
)  # fmt: skip
async def test_preview_rejects_invalid_requests(
    client: httpx2.AsyncClient, body: dict[str, Any]
) -> None:
    response = await client.post("/api/v1/style/preview", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_preview_without_libass_is_503(
    client: httpx2.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.state.ffmpeg = None
    response = await client.post("/api/v1/style/preview", json=preview_body())
    assert response.status_code == 503
    assert response.json()["code"] == "libass_unavailable"
    assert "System" in response.json()["message"]
    no_libass = ffmpeg.FfmpegCapabilities("6.1", False, frozenset(), frozenset(), frozenset())
    app.state.ffmpeg = no_libass
    response = await client.post("/api/v1/style/preview", json=preview_body())
    assert response.status_code == 503


async def test_preview_renders_the_unsaved_style(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg
) -> None:
    style = {"palette": ["#112233", "#445566"], "sourceSize": 77}
    response = await client.post("/api/v1/style/preview", json=preview_body(style=style))
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG_MAGIC + b"fake"
    (script,) = fake_ffmpeg.scripts
    assert "&H332211&" in script and ",77," in script  # palette colour, Learn style size
    assert "retrouve" in script  # the invented French sample
    assert "color=c=0x404040" in " ".join(fake_ffmpeg.args[0])
    # The same request again comes from /config/cache/preview.
    again = await client.post("/api/v1/style/preview", json=preview_body(style=style))
    assert again.content == response.content
    assert len(fake_ffmpeg.scripts) == 1


async def test_preview_picks_the_sample_of_the_language_script(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg, fonts: Path
) -> None:
    await client.post("/api/v1/style/preview", json=preview_body(language="ru"))
    await client.post("/api/v1/style/preview", json=preview_body(language="ka"))
    await client.post("/api/v1/style/preview", json=preview_body(language="he", layout="column"))
    await client.post("/api/v1/style/preview", json=preview_body(language="ta"))
    russian, georgian, hebrew, tamil = fake_ffmpeg.scripts
    assert "встретимся" in russian and "vstretimsya" in russian
    assert "სადგურთან" in georgian  # issue #118: its own script, never the Latin sample
    assert "\\pos(" in hebrew and "התחנה" in hebrew  # column layout
    assert ",50,-1\n" in hebrew  # right-to-left text: libass detects each line's direction
    assert "நிலையத்தில்" in tamil and "retrouve" not in tamil
    assert "fontsdir=fonts" in " ".join(fake_ffmpeg.args[2])
    # Issue #118: complex shaping (the ass filter), as players render Indic scripts.
    assert all("ass=preview.ass:shaping=complex" in " ".join(a) for a in fake_ffmpeg.args)


async def test_inline_preview_honours_font_overrides_and_embedding(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg, fonts: Path
) -> None:
    """Issue #49: the inline layout reads output_style.fonts and embed_fonts too."""
    style = {"fonts": {"Latin": "Invented Sans"}}
    await client.post("/api/v1/style/preview", json=preview_body(style=style))
    style = {"embedFonts": True}
    await client.post("/api/v1/style/preview", json=preview_body(language="he", style=style))
    french, hebrew = fake_ffmpeg.scripts
    assert "{\\fnInvented Sans}" in french and "[Fonts]" not in french
    assert "\\fnNoto Sans Hebrew" in hebrew and "\\pos(" not in hebrew  # inline, not column
    assert "[Fonts]\nfontname: NotoSansHebrew_B0.ttf\n" in hebrew


async def test_preview_renders_given_cues(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg
) -> None:
    cue = {
        "index": 7,
        "startMs": 90_000,
        "endMs": 92_000,
        "source": "Bonjour Margaux",
        "tokens": ["Bonjour", "Margaux"],
        "lit": [["hello", 0], ["Margaux", 1]],
        "natural": "Hello Margaux",
    }
    response = await client.post("/api/v1/style/preview", json=preview_body(cues=[cue]))
    assert response.status_code == 200
    (script,) = fake_ffmpeg.scripts
    # Retimed to start at the frame, whatever its original timing.
    assert "Dialogue: 0,0:00:00.00," in script and "Bonjour" in script


async def test_preview_of_a_video_frame(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg, library: Path
) -> None:
    video = library / "Invented Film (2021).mkv"
    video.write_bytes(b"video")
    response = await client.post(
        "/api/v1/style/preview", json=preview_body(videoPath=str(video), positionMs=12_000)
    )
    assert response.status_code == 200
    assert response.headers[style_route.DURATION_HEADER] == "60000"
    args = fake_ffmpeg.args[0]
    assert args[args.index("-ss") + 1] == "12.000"
    # A position past the end is clamped to the last half second.
    await client.post(
        "/api/v1/style/preview", json=preview_body(videoPath=str(video), positionMs=600_000)
    )
    args = fake_ffmpeg.args[1]
    assert args[args.index("-ss") + 1] == "59.500"


async def test_unknown_duration_sends_no_header(
    client: httpx2.AsyncClient,
    fake_ffmpeg: FakeFfmpeg,
    library: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken_probe(path: object, *, timeout: float = 60) -> dict[str, Any]:
        raise ffmpeg.FfmpegError("ffprobe exited with status 1")

    monkeypatch.setattr(ffmpeg, "probe", broken_probe)
    video = library / "Broken.mkv"
    video.write_bytes(b"not a video")
    response = await client.post("/api/v1/style/preview", json=preview_body(videoPath=str(video)))
    assert response.status_code == 200
    assert style_route.DURATION_HEADER not in response.headers


async def test_ffmpeg_failure_is_preview_failed(
    client: httpx2.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch, library: Path
) -> None:
    async def failing(args: Sequence[str], **kwargs: Any) -> ffmpeg.RunResult:
        raise ffmpeg.FfmpegError("ffmpeg exited with status 1", stderr=f"{args} broken")

    monkeypatch.setattr(ffmpeg, "run", failing)
    monkeypatch.setattr(ffmpeg, "probe", FakeFfmpeg().probe)
    app.state.ffmpeg = LIBASS
    video = library / "Invented Film (2021).mkv"
    video.write_bytes(b"video")
    response = await client.post("/api/v1/style/preview", json=preview_body(videoPath=str(video)))
    assert response.status_code == 500
    assert response.json()["code"] == "preview_failed"
    assert str(library) not in response.text  # no media paths in API errors


async def test_column_preview_without_any_font_is_503(
    client: httpx2.AsyncClient, fake_ffmpeg: FakeFfmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(style_route, "font_dirs", lambda config_dir: [config_dir / "none"])
    response = await client.post("/api/v1/style/preview", json=preview_body(layout="column"))
    assert response.status_code == 503
    assert response.json()["code"] == "fonts_unavailable"


@pytest.mark.libass
@pytest.mark.parametrize("layout", ["inline", "column"])
async def test_lesson8_preview_requires_libass(
    client: httpx2.AsyncClient, fonts: Path, layout: str
) -> None:
    """Spec lesson 8: with libass (CI, the Docker image) the preview is a real 1920x1080 PNG."""
    response = await client.post("/api/v1/style/preview", json=preview_body(layout=layout))
    assert response.status_code == 200, response.text
    assert png_size(response.content) == (1920, 1080)


@pytest.mark.libass
async def test_preview_on_a_frame_of_the_title(
    client: httpx2.AsyncClient, fonts: Path, synth_media: SynthMedia, library: Path
) -> None:
    video = library / synth_media.video.name
    shutil.copy(synth_media.video, video)
    response = await client.post(
        "/api/v1/style/preview",
        json=preview_body(layout="column", videoPath=str(video), positionMs=4000),
    )
    assert response.status_code == 200, response.text
    assert png_size(response.content)[0] == 1920
    assert int(response.headers[style_route.DURATION_HEADER]) >= synth_media.duration_ms - 100


def test_single_colours_use_the_colour_widget() -> None:
    props = OutputStyleSettings.model_json_schema(by_alias=True)["properties"]
    assert props["naturalColor"]["x-widget"] == props["outlineColor"]["x-widget"] == "colour"
    assert props["naturalColor"]["x-group"] == "Colours"
