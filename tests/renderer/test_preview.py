"""Preview frames (renderer/preview.py): ffmpeg command line, cache and sample cues; the real
libass renders run where ffmpeg has libass (CI, Docker) and skip on Homebrew's ffmpeg."""

import os
import shutil
import struct
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from parlarr.core import ffmpeg
from parlarr.core.languages import all_languages, get_language
from parlarr.core.scripts import Script, dominant_script
from parlarr.renderer import preview
from parlarr.renderer.fonts import FontResolver
from parlarr.renderer.inline import render_inline
from parlarr.renderer.preview import (
    SAMPLE_CUES,
    cache_key,
    cached_preview,
    prune_cache,
    render_preview,
)
from parlarr.settings.sections.output_style import OutputStyleSettings
from parlarr.transliterate.registry import ADAPTERS
from tests.helpers import require
from tests.synth.media import SynthMedia

pytestmark = pytest.mark.anyio

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(PNG_MAGIC)
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def sample_ass(code: str = "fr") -> str:
    language = get_language(code)
    assert language is not None
    fonts = FontResolver([], {})
    return render_inline(
        SAMPLE_CUES["Latin"], OutputStyleSettings(), language=language, fonts=fonts
    )


class FakeFfmpeg:
    """Records ffmpeg command lines and writes a tiny PNG to the output path."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path]] = []

    async def __call__(
        self, args: Sequence[str], *, timeout: float, cwd: str | os.PathLike[str] | None = None
    ) -> ffmpeg.RunResult:
        work = Path(str(cwd))
        assert (work / "preview.ass").is_file()
        self.calls.append((list(args), work))
        Path(args[-1]).write_bytes(PNG_MAGIC + b"fake")
        return ffmpeg.RunResult(b"", b"")


@pytest.fixture
def fake_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> FakeFfmpeg:
    fake = FakeFfmpeg()
    monkeypatch.setattr(ffmpeg, "run", fake)
    return fake


async def test_neutral_background_command(fake_ffmpeg: FakeFfmpeg, tmp_path: Path) -> None:
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    out = await render_preview("[Script Info]\n", out_png=tmp_path / "a.png", fonts_dir=fonts)
    assert out.read_bytes().startswith(PNG_MAGIC)
    ((args, _),) = fake_ffmpeg.calls
    assert args[args.index("-i") + 1] == "color=c=0x404040:s=1920x1080:d=1"
    # Relative names inside ffmpeg's working directory: no user path in the filter string.
    assert args[args.index("-vf") + 1] == "ass=preview.ass:shaping=complex:fontsdir=fonts"
    assert args[args.index("-frames:v") + 1] == "1"
    assert args[-1] == str(out)


async def test_video_frame_command(fake_ffmpeg: FakeFfmpeg, tmp_path: Path) -> None:
    video = tmp_path / "-y Invented: Film's {1}.mkv"  # never read as an option or a filter
    video.write_bytes(b"x")
    await render_preview(
        "x", out_png=tmp_path / "b.png", video_path=video, position_ms=12_345, fonts_dir=None
    )
    ((args, _),) = fake_ffmpeg.calls
    assert args[args.index("-ss") + 1] == "12.345"
    assert args[args.index("-i") + 1] == str(video)
    assert args[args.index("-vf") + 1] == "scale=1920:-2,ass=preview.ass:shaping=complex"
    assert args[args.index("-map") + 1] == "0:v:0"  # embedded subtitle streams are never burnt


async def test_no_frame_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def silent(args: Sequence[str], **kwargs: Any) -> ffmpeg.RunResult:
        return ffmpeg.RunResult(b"", b"")  # exit 0 without writing (seek past the end)

    monkeypatch.setattr(ffmpeg, "run", silent)
    with pytest.raises(ffmpeg.FfmpegError, match="no frame"):
        await render_preview("x", out_png=tmp_path / "c.png")


async def test_cached_preview_renders_once(fake_ffmpeg: FakeFfmpeg, tmp_path: Path) -> None:
    cache = tmp_path / "cache" / "preview"
    first = await cached_preview("script", cache_dir=cache)
    second = await cached_preview("script", cache_dir=cache)
    assert first == second == PNG_MAGIC + b"fake"
    assert len(fake_ffmpeg.calls) == 1
    assert [p.name for p in cache.iterdir()] == [f"{cache_key('script', None, 0)}.png"]
    await cached_preview("other script", cache_dir=cache)
    assert len(fake_ffmpeg.calls) == 2


async def test_failed_render_leaves_no_partial_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def failing(args: Sequence[str], **kwargs: Any) -> ffmpeg.RunResult:
        Path(args[-1]).write_bytes(b"half")
        raise ffmpeg.FfmpegError("ffmpeg exited with status 1")

    monkeypatch.setattr(ffmpeg, "run", failing)
    cache = tmp_path / "preview"
    with pytest.raises(ffmpeg.FfmpegError):
        await cached_preview("script", cache_dir=cache)
    assert list(cache.iterdir()) == []


async def test_new_font_in_the_fonts_folder_renders_again(
    fake_ffmpeg: FakeFfmpeg, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    os.utime(fonts, ns=(1_000_000_000, 1_000_000_000))
    await cached_preview("script", cache_dir=cache, fonts_dir=fonts)
    await cached_preview("script", cache_dir=cache, fonts_dir=fonts)
    assert len(fake_ffmpeg.calls) == 1
    (fonts / "New.ttf").write_bytes(b"font")  # copying a font in changes the folder's mtime
    os.utime(fonts, ns=(2_000_000_000, 2_000_000_000))
    await cached_preview("script", cache_dir=cache, fonts_dir=fonts)
    assert len(fake_ffmpeg.calls) == 2


def test_cache_key_follows_video_file_and_position(tmp_path: Path) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"1")
    key = cache_key("s", video, 0)
    assert key != cache_key("s", video, 1000)
    assert key != cache_key("s", None, 0)
    assert key != cache_key("t", video, 0)
    video.write_bytes(b"12")  # replaced file: new size
    assert key != cache_key("s", video, 0)


def test_prune_keeps_the_most_recent_files_within_the_limit(tmp_path: Path) -> None:
    for i in range(5):
        path = tmp_path / f"{i}.png"
        path.write_bytes(b"x" * 100)
        os.utime(path, ns=(i * 10**9, i * 10**9))
    (tmp_path / ".7.partial").write_bytes(b"x" * 1000)  # in-flight renders are not touched
    prune_cache(tmp_path, limit=250)
    assert sorted(p.name for p in tmp_path.iterdir()) == [".7.partial", "3.png", "4.png"]


def test_default_cache_limit_is_200_mb() -> None:
    assert preview.PREVIEW_CACHE_BYTES == 200 * 1024 * 1024


def test_sample_cues_are_written_in_their_script() -> None:
    assert "Latin" in SAMPLE_CUES
    for script, cues in SAMPLE_CUES.items():
        assert cues, script
        for cue in cues:
            found = dominant_script(cue.source)
            # Japanese is filed under Hiragana but its sample mixes Han and kana.
            expected = {Script.HAN, Script.HIRAGANA} if script == "Hiragana" else {Script(script)}
            assert found in expected, (script, found)
            assert len(cue.lit) == len(cue.tokens)
            assert (cue.translit is None) == (script == "Latin")


def test_every_language_script_with_a_sample_finds_it() -> None:
    scripts = {language.script.value for language in all_languages()}
    assert set(SAMPLE_CUES) <= scripts


def test_every_supported_language_gets_a_sample_in_its_script() -> None:
    """Issue #118: every language (and so every one the transliteration registry supports)
    previews an invented sample in its own script, never the Latin fallback, so Indic and
    right-to-left previews show the shaping and direction of real output."""
    languages = {language.code: language for language in all_languages()}
    assert set(ADAPTERS) - {"sa", "tg", "ky"} <= set(languages)  # no language entry for these
    for code, language in languages.items():
        cues = SAMPLE_CUES.get(language.script.value)
        assert cues, code
        found = dominant_script(cues[0].source)
        expected = {Script.HAN, Script.HIRAGANA} if code == "ja" else {language.script}
        assert found in expected, (code, found)


async def test_preview_command_uses_complex_shaping(
    fake_ffmpeg: FakeFfmpeg, tmp_path: Path
) -> None:
    """Issue #118: the ``subtitles`` filter shapes simply (Indic vowel signs land in the wrong
    place); the preview uses the ``ass`` filter with complex shaping, as players do."""
    hindi = get_language("hi")
    assert hindi is not None
    ass_text = render_inline(
        SAMPLE_CUES["Devanagari"], OutputStyleSettings(), language=hindi, fonts=FontResolver([], {})
    )
    await render_preview(ass_text, out_png=tmp_path / "hi.png")
    ((args, _),) = fake_ffmpeg.calls
    (filters,) = [args[i + 1] for i, arg in enumerate(args) if arg == "-vf"]
    assert filters.split(",")[-1].split(":")[:2] == ["ass=preview.ass", "shaping=complex"]
    assert "subtitles=" not in filters


def _has_font_for(char: str) -> bool:
    """True when fontconfig knows a font drawing ``char`` (libass falls back to it)."""
    fc_list = shutil.which("fc-list")
    if fc_list is None:
        return False
    out = subprocess.run(
        [fc_list, f":charset={ord(char):x}", "family"], capture_output=True, text=True, check=False
    ).stdout
    return bool(out.strip())


@pytest.mark.libass
@pytest.mark.parametrize(("script", "code"), [("Devanagari", "hi"), ("Tamil", "ta")])
async def test_render_preview_shapes_indic_scripts(tmp_path: Path, script: str, code: str) -> None:
    """Issue #118: the preview frame differs from a simple-shaping render (the ``subtitles``
    filter, which draws मिलते as मलिते), i.e. it shapes Indic text the way players do."""
    sample = SAMPLE_CUES[script]
    # Part of the libass environment: CI (PARLARR_REQUIRE=libass) installs fonts-noto-core and
    # fails here instead of skipping.
    require("libass", _has_font_for(sample[0].source[0]), f"no {script} font installed")
    language = get_language(code)
    assert language is not None
    ass_text = render_inline(
        sample, OutputStyleSettings(), language=language, fonts=FontResolver([], {})
    )
    shaped = (await render_preview(ass_text, out_png=tmp_path / "complex.png")).read_bytes()
    (tmp_path / "s.ass").write_text(ass_text, encoding="utf-8")
    simple = tmp_path / "simple.png"
    await ffmpeg.run(
        [ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error"]
        + ["-f", "lavfi", "-i", f"color=c={preview.NEUTRAL_BACKGROUND}:s=1920x1080:d=1"]
        + ["-frames:v", "1", "-vf", "subtitles=s.ass", "-c:v", "png", "-y", str(simple)],
        timeout=60,
        cwd=tmp_path,
    )
    assert png_size(shaped) == png_size(simple.read_bytes()) == (1920, 1080)
    assert shaped != simple.read_bytes()


@pytest.mark.libass
async def test_render_preview_neutral_frame(tmp_path: Path) -> None:
    out = await render_preview(sample_ass(), out_png=tmp_path / "neutral.png")
    assert png_size(out.read_bytes()) == (1920, 1080)


@pytest.mark.libass
async def test_render_preview_video_frame(synth_media: SynthMedia, tmp_path: Path) -> None:
    out = await render_preview(
        sample_ass(), out_png=tmp_path / "video.png", video_path=synth_media.video, position_ms=5000
    )
    width, _ = png_size(out.read_bytes())
    assert width == 1920


@pytest.mark.libass
async def test_render_preview_past_the_end(synth_media: SynthMedia, tmp_path: Path) -> None:
    with pytest.raises(ffmpeg.FfmpegError):
        await render_preview(
            sample_ass(),
            out_png=tmp_path / "late.png",
            video_path=synth_media.video,
            position_ms=synth_media.duration_ms + 60_000,
        )
