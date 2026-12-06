import asyncio
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from parlarr.core import ffmpeg
from parlarr.core.ffmpeg import FfmpegError, capabilities, probe, run

pytestmark = pytest.mark.anyio

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)

# Trimmed copies of the listing formats ffmpeg prints (ffmpeg 7+ adds the ------ separator).
ENCODERS = """Encoders:
 V..... = Video
 S..... = Subtitle
 ------
 V....D libx264              libx264 H.264 / AVC
 S..... ass                  ASS (Advanced SubStation Alpha) subtitle
 S..... srt                  SubRip subtitle
 A....D aac                  AAC (Advanced Audio Coding)
"""
DECODERS = """Decoders:
 S..... = Subtitle
 ------
 S..... ass                  ASS (Advanced SubStation Alpha) subtitle
 S..... pgssub               HDMV Presentation Graphic Stream subtitles
 V....D h264                 H.264 / AVC
"""
FILTERS_WITH_LIBASS = """Filters:
  T.. = Timeline support
  | = Source or sink filter
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
 T.. scale             V->V       Scale the input video size and/or convert the image format.
 ... subtitles         V->V       Render text subtitles onto input video using the libass library.
"""
FILTERS_WITHOUT_LIBASS = """Filters:
  T.. = Timeline support
  ------
 T.. scale             V->V       Scale the input video size and/or convert the image format.
"""
VERSION = "ffmpeg version 7.1.1-1+b1 Copyright (c) 2000-2025 the FFmpeg developers\n"


def fake_ffmpeg(
    monkeypatch: pytest.MonkeyPatch, filters: str, version: str = VERSION
) -> list[list[str]]:
    calls: list[list[str]] = []
    outputs = {
        "-version": version,
        "-encoders": ENCODERS,
        "-decoders": DECODERS,
        "-filters": filters,
    }

    async def fake_run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        calls.append(list(args))
        return ffmpeg.RunResult(outputs[args[-1]].encode(), b"")

    monkeypatch.setattr(ffmpeg, "run", fake_run)
    return calls


async def test_run_passes_arguments_without_a_shell() -> None:
    script = "import sys, os; print(repr(sys.argv[1:])); print(os.getcwd())"
    tricky = ["a b", "$(touch pwned)", "; rm -rf /", "*"]
    result = await run([sys.executable, "-c", script, *tricky], timeout=10, cwd="/")
    lines = result.stdout.decode().splitlines()
    assert lines[0] == repr(tricky)
    assert Path(lines[1]).resolve() == Path("/").resolve()


async def test_run_closes_stdin() -> None:
    result = await run(
        [sys.executable, "-c", "import sys; print(sys.stdin.read() == '')"], timeout=10
    )
    assert result.stdout.strip() == b"True"


async def test_run_kills_the_process_on_timeout() -> None:
    started = time.monotonic()
    with pytest.raises(FfmpegError, match="timed out") as info:
        await run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.3)
    assert time.monotonic() - started < 10
    assert info.value.returncode is None


async def test_run_kills_the_process_on_cancellation(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
    task = asyncio.ensure_future(run([sys.executable, "-c", code], timeout=60))
    while not pid_file.exists() or not pid_file.read_text():
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_run_reports_non_zero_exit_with_stderr() -> None:
    code = "import sys; sys.stderr.write('x' * 5000 + 'boom'); sys.exit(3)"
    with pytest.raises(FfmpegError, match="exited with status 3") as info:
        await run([sys.executable, "-c", code], timeout=10)
    assert info.value.returncode == 3
    assert info.value.stderr.endswith("boom")
    assert len(info.value.stderr) == 2000


async def test_run_missing_program() -> None:
    with pytest.raises(FfmpegError, match="cannot start"):
        await run(["parlarr-no-such-binary"], timeout=5)


async def test_run_requires_a_positive_timeout() -> None:
    with pytest.raises(ValueError, match="positive"):
        await run([sys.executable, "-c", "pass"], timeout=0)


async def test_capabilities_parses_listings(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_ffmpeg(monkeypatch, FILTERS_WITH_LIBASS)
    caps = await capabilities()
    assert caps.version == "7.1.1-1+b1"
    assert caps.subtitle_encoders == {"ass", "srt"}
    assert caps.subtitle_decoders == {"ass", "pgssub"}
    assert caps.filters == {"ass", "scale", "subtitles"}
    assert sorted(c[-1] for c in calls) == ["-decoders", "-encoders", "-filters", "-version"]
    assert all(c[:2] == ["ffmpeg", "-hide_banner"] for c in calls)


async def test_failing_listing_leaves_no_sibling_running(monkeypatch: pytest.MonkeyPatch) -> None:
    running: set[str] = set()
    started: list[str] = []

    async def fake_run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        started.append(args[-1])
        running.add(args[-1])
        try:
            await asyncio.sleep(0.01)
            if args[-1] == "-encoders":
                raise FfmpegError("encoders failed")
            return ffmpeg.RunResult(VERSION.encode(), b"")
        finally:
            running.discard(args[-1])

    monkeypatch.setattr(ffmpeg, "run", fake_run)
    with pytest.raises(FfmpegError, match="encoders failed"):
        await capabilities()
    assert running == set()
    assert started == ["-version", "-encoders"]  # nothing started after the failure


async def test_lesson8_libass_is_detected_from_the_filter_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec lesson 8: Homebrew ffmpeg lacked libass, so rendering must check for it."""
    fake_ffmpeg(monkeypatch, FILTERS_WITH_LIBASS)
    assert (await capabilities()).has_libass
    fake_ffmpeg(monkeypatch, FILTERS_WITHOUT_LIBASS, version="weird banner")
    caps = await capabilities()
    assert not caps.has_libass
    assert caps.version == "unknown"


@needs_ffmpeg
async def test_real_capabilities() -> None:
    caps = await capabilities()
    assert caps.version != "unknown"
    assert {"srt", "ass"} <= caps.subtitle_decoders
    assert "scale" in caps.filters


@pytest.fixture
async def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mkv"
    await run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i"]
        + ["testsrc=duration=1:size=64x48:rate=10", "-f", "lavfi", "-i", "sine=duration=1"]
        + ["-c:v", "ffv1", "-c:a", "flac", "-shortest", str(path)],
        timeout=60,
    )
    return path


@needs_ffmpeg
@pytest.mark.integration
async def test_probe_a_generated_clip(clip: Path) -> None:
    info = await probe(clip)
    kinds = sorted(s["codec_type"] for s in info["streams"])
    assert kinds == ["audio", "video"]
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (64, 48)
    assert float(info["format"]["duration"]) == pytest.approx(1.0, abs=0.2)


@needs_ffmpeg
async def test_probe_treats_the_path_as_a_file_not_a_protocol(tmp_path: Path) -> None:
    with pytest.raises(FfmpegError, match="ffprobe exited"):
        await probe("http://169.254.169.254/latest")
    with pytest.raises(FfmpegError):
        await probe(tmp_path / "missing.mkv")


@needs_ffmpeg
@pytest.mark.libass
@pytest.mark.integration
async def test_burn_in_ass_subtitles_with_libass(clip: Path, tmp_path: Path) -> None:
    ass = tmp_path / "invented.ass"
    ass.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 64\nPlayResY: 48\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
        "Style: Default,Sans,12,&H00FFFFFF,2\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,{\\c&H0000FF&}Salut\n"
    )
    frame = tmp_path / "frame.png"
    await run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(clip)]
        + ["-vf", f"subtitles=filename={ass}", "-frames:v", "1", str(frame)],
        timeout=60,
    )
    assert frame.stat().st_size > 0
