import subprocess
from pathlib import Path

import pytest

from parlarr.core import ffmpeg
from parlarr.core.ffmpeg import FfmpegError
from parlarr.transcribe import BYTES_PER_SECOND, extract_audio
from tests.mocks.whisper import audio_duration_ms

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("ffmpeg")]


def make(path: Path, *inputs: str, tags: tuple[str, ...] = ()) -> Path:
    """A video-less file from lavfi sine inputs ("<freq>:<seconds>"), one audio stream each."""
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    for spec in inputs:
        freq, seconds = spec.split(":")
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}:sample_rate=48000"]
    for i in range(len(inputs)):
        args += ["-map", f"{i}:a"]
    for i, tag in enumerate(tags):
        args += [f"-metadata:s:a:{i}", f"language={tag}"]
    subprocess.run([*args, "-c:a", "pcm_s16le", str(path)], check=True)
    return path


async def stream_info(path: Path) -> tuple[str, int, int, float]:
    info = await ffmpeg.probe(path)
    (stream,) = info["streams"]
    return (
        stream["codec_name"],
        int(stream["sample_rate"]),
        int(stream["channels"]),
        float(info["format"]["duration"]),
    )


async def test_flac_is_16khz_mono_and_within_the_size_estimate(tmp_path: Path) -> None:
    source = make(tmp_path / "long.mkv", "440:60")
    out = await extract_audio(source, tmp_path / "a.flac", stream_index=None, fmt="flac")
    codec, rate, channels, duration = await stream_info(out)
    assert (codec, rate, channels) == ("flac", 16000, 1)
    assert duration == pytest.approx(60, abs=0.05)
    assert out.stat().st_size <= 60 * BYTES_PER_SECOND["flac"]
    assert audio_duration_ms(out.read_bytes()) == pytest.approx(60_000, abs=50)


async def test_opus_is_ogg_at_32_kbps(tmp_path: Path) -> None:
    source = make(tmp_path / "long.mkv", "440:60")
    out = await extract_audio(source, tmp_path / "a.opus", stream_index=None, fmt="opus")
    codec, _, channels, duration = await stream_info(out)
    assert (codec, channels) == ("opus", 1)
    assert duration == pytest.approx(60, abs=0.1)
    assert out.read_bytes()[:4] == b"OggS"
    assert out.stat().st_size <= 60 * BYTES_PER_SECOND["opus"]
    assert audio_duration_ms(out.read_bytes()) == pytest.approx(60_000, abs=50)


async def test_chunk_is_cut_from_start_to_end(tmp_path: Path) -> None:
    source = make(tmp_path / "long.mkv", "440:60")
    out = await extract_audio(
        source, tmp_path / "c.flac", stream_index=None, fmt="flac", start_ms=18_333, end_ms=41_667
    )
    assert (await stream_info(out))[3] == pytest.approx(23.334, abs=0.05)


async def test_stream_selection_uses_the_absolute_stream_index(tmp_path: Path) -> None:
    # Two audio streams told apart by length: 0 = French (3 s), 1 = English (5 s).
    source = make(tmp_path / "two.mkv", "300:3", "600:5", tags=("fre", "eng"))
    default = await extract_audio(source, tmp_path / "d.flac", stream_index=None, fmt="flac")
    english = await extract_audio(source, tmp_path / "e.flac", stream_index=1, fmt="flac")
    assert (await stream_info(default))[3] == pytest.approx(3, abs=0.05)
    assert (await stream_info(english))[3] == pytest.approx(5, abs=0.05)


async def test_missing_stream_is_an_ffmpeg_error(tmp_path: Path) -> None:
    source = make(tmp_path / "one.mkv", "440:1")
    with pytest.raises(FfmpegError):
        await extract_audio(source, tmp_path / "x.flac", stream_index=4, fmt="flac")


async def test_file_names_starting_with_a_dash_are_not_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(tmp_path / "-y.mkv", "440:2")
    monkeypatch.chdir(tmp_path)
    out = await extract_audio(Path("-y.mkv"), Path("-n.flac"), stream_index=None, fmt="flac")
    assert (tmp_path / "-n.flac").stat().st_size > 0
    assert out == Path("-n.flac")
