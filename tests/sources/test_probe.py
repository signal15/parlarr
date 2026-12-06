from pathlib import Path
from typing import Any

import pytest

from parlarr.core import ffmpeg
from parlarr.sources.extract import extract_text_track
from parlarr.sources.models import SidecarFormat, SourceError, TrackKind, TrackRef
from parlarr.sources.probe import _track, ffmpeg_error, probe
from parlarr.sources.read import read_cues
from tests.plugins.synth import SynthFactory
from tests.synth.media import SynthMedia

pytestmark = pytest.mark.anyio


@pytest.mark.integration
async def test_probe_lists_every_stream_and_sidecar_of_the_synthetic_file(
    synth_media: SynthMedia,
) -> None:
    result = await probe(synth_media.video)
    assert result.video_path == str(synth_media.video.resolve())
    assert result.size == synth_media.video.stat().st_size
    assert result.duration_ms is not None and abs(result.duration_ms - 60_000) < 500
    assert result.format_name and "matroska" in result.format_name
    by_index = {t.index: t for t in result.tracks}
    s = synth_media.streams
    assert by_index[s["video"]].kind is TrackKind.VIDEO
    audio = by_index[s["audio"]]
    assert (audio.kind, audio.codec, audio.language, audio.channels) == (
        TrackKind.AUDIO,
        "aac",
        "fr",
        1,
    )
    expected = {
        "fr": ("subrip", "fr", "fre", "Français", False, False, True),
        "fr_forced": ("subrip", "fr", "fre", "Forced", True, False, True),
        "en": ("subrip", "en", "eng", "English", False, True, True),
        "zh_fr": ("ass", "zh", "chi", "Simplified Chinese & French", False, False, True),
        "pgs": ("hdmv_pgs_subtitle", "fr", "fre", "PGS", False, False, False),
        "vobsub": ("dvd_subtitle", "fr", "fre", "VobSub", False, False, False),
    }
    for key, (codec, language, raw, title, forced, default, is_text) in expected.items():
        track = by_index[s[key]]
        assert track.kind is TrackKind.SUBTITLE, key
        assert (track.codec, track.language, track.raw_language, track.title) == (
            codec,
            language,
            raw,
            title,
        ), key
        assert (track.forced, track.default, track.hearing_impaired) == (forced, default, False)
        assert (track.is_text, track.is_image) == (is_text, not is_text), key
    sidecars = {
        Path(sc.path).name.removeprefix(synth_media.video.stem + "."): sc for sc in result.sidecars
    }
    assert set(sidecars) == set(synth_media.sidecars)
    assert {sc.format for sc in result.sidecars} == set(SidecarFormat) - {SidecarFormat.SSA}
    assert sidecars["fr.forced.srt"].forced and sidecars["en.sdh.srt"].hearing_impaired
    assert (
        sidecars["fr.idx"].is_image and sidecars["fr.sub"].is_image and sidecars["fr.sup"].is_image
    )


@pytest.mark.integration
async def test_probe_excludes_generated_sidecars(synth_media_factory: SynthFactory) -> None:
    media = synth_media_factory()
    result = await probe(media.video, sidecar_exclude=[str(media.sidecars["fr.srt"])])
    assert str(media.sidecars["fr.srt"].resolve()) not in {s.path for s in result.sidecars}


async def test_probe_missing_file_is_file_missing(tmp_path: Path) -> None:
    with pytest.raises(SourceError) as info:
        await probe(tmp_path / "absent.mkv")
    assert (info.value.code, info.value.retryable) == ("file_missing", False)


@pytest.mark.usefixtures("ffmpeg")
async def test_probe_zero_byte_file_is_unreadable(tmp_path: Path) -> None:
    video = tmp_path / "empty.mkv"
    video.touch()
    with pytest.raises(SourceError) as info:
        await probe(video)
    assert info.value.code == "unreadable"
    assert str(tmp_path) not in str(info.value)


def test_track_reads_mkvmerge_tags_and_sdh_title() -> None:
    stream: dict[str, Any] = {
        "index": 3,
        "codec_type": "subtitle",
        "codec_name": "subrip",
        "disposition": {"default": 0, "forced": 0},
        "tags": {
            "language": "und",
            "title": "English SDH",
            "NUMBER_OF_FRAMES-eng": "563",
            "DURATION-eng": "01:02:03.500000000",
        },
    }
    track = _track(stream)
    assert track is not None
    assert (track.language, track.raw_language, track.hearing_impaired) == (None, "und", True)
    assert (track.cue_count_hint, track.duration_ms) == (563, 3_723_500)
    assert _track({"index": 9, "codec_type": "attachment"}) is None


def test_track_without_tags_or_duration() -> None:
    track = _track({"index": 0, "codec_type": "video", "codec_name": "h264", "duration": "x"})
    assert track is not None
    assert (track.language, track.title, track.duration_ms, track.cue_count_hint) == (
        None,
        None,
        None,
        None,
    )
    weird = _track({"index": 1, "codec_type": "audio", "tags": {"DURATION": "1:2"}})
    assert weird is not None and weird.duration_ms is None and weird.codec == "unknown"
    bad = _track({"index": 1, "codec_type": "audio", "tags": {"DURATION": "a:b:c"}})
    assert bad is not None and bad.duration_ms is None


def test_track_ignores_hostile_tags() -> None:
    # "²" passes str.isdigit() but not int(); "1e400" parses to inf, which round() rejects.
    tags = {"NUMBER_OF_FRAMES": "²", "DURATION": "00:00:1e400"}
    track = _track({"index": 2, "codec_type": "subtitle", "codec_name": "subrip", "tags": tags})
    assert track is not None and (track.cue_count_hint, track.duration_ms) == (None, None)
    nan = _track({"index": 0, "codec_type": "video", "duration": "nan"})
    assert nan is not None and nan.duration_ms is None
    # Finite seconds that overflow once scaled to ms, an int too large for a float, and an
    # integer string over Python's 4300-digit int() limit must all be ignored, never raised.
    for hostile in (
        {"DURATION": "00:00:1e306"},
        {"DURATION": "9" * 400 + ":00:00"},
        {"NUMBER_OF_FRAMES": "9" * 5000},
    ):
        stream = {"index": 2, "codec_type": "subtitle", "codec_name": "subrip", "tags": hostile}
        track = _track(stream)
        assert track is not None and (track.cue_count_hint, track.duration_ms) == (None, None)
    huge = _track({"index": 0, "codec_type": "video", "duration": "1e306"})
    assert huge is not None and huge.duration_ms is None


@pytest.mark.integration
@pytest.mark.parametrize("frames", ["²", "9" * 5000])
async def test_probe_survives_a_hostile_frame_count(tmp_path: Path, frames: str) -> None:
    srt = tmp_path / "cues.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour.\n", encoding="utf-8")
    video = tmp_path / "hostile.mkv"
    await ffmpeg.run(
        [ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(srt)]
        + ["-c:s", "srt", "-metadata:s:s:0", f"NUMBER_OF_FRAMES={frames}", str(video)],
        timeout=60,
    )
    result = await probe(video)
    assert [(t.is_text, t.cue_count_hint) for t in result.tracks] == [(True, None)]


def test_ffmpeg_error_maps_timeouts_to_retryable() -> None:
    timeout = ffmpeg_error(ffmpeg.FfmpegError("ffmpeg timed out after 5 s"), "cannot extract")
    assert (timeout.code, timeout.retryable) == ("ffmpeg_failed", True)
    failed = ffmpeg_error(
        ffmpeg.FfmpegError("exit 1", returncode=1, stderr="a\nInvalid data\n"), "x"
    )
    assert (failed.code, failed.retryable, str(failed)) == (
        "ffmpeg_failed",
        False,
        "x: Invalid data",
    )


def test_track_ref_key() -> None:
    assert TrackRef(origin="embedded", stream_index=3).key() == "embedded:3"
    assert TrackRef(origin="sidecar", path="/m/a.srt").key() == "sidecar:/m/a.srt"
    assert TrackRef(origin="bazarr", path="/m/b.srt").key() == "bazarr:/m/b.srt"


async def test_probe_bad_ffprobe_output_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "film.mkv"
    video.write_bytes(b"x")

    async def run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        return ffmpeg.RunResult(b"not json", b"")

    monkeypatch.setattr(ffmpeg, "run", run)
    for call in (probe(video), extract_text_track(video, 2, tmp_path)):
        with pytest.raises(SourceError, match="bad ffprobe output") as info:
            await call
        assert info.value.code == "unreadable"


@pytest.mark.integration
async def test_file_names_starting_with_a_dash_are_not_options(
    synth_media_factory: SynthFactory,
) -> None:
    media = synth_media_factory(variant="sidecar_only")
    video = media.video.rename(media.video.with_name("-y.mkv"))
    media.sidecars["fr.srt"].rename(video.with_name("-y.fr.srt"))
    result = await probe(video)
    assert len(result.tracks) == 2 and [Path(s.path).name for s in result.sidecars] == ["-y.fr.srt"]
    cues = await read_cues(
        TrackRef(origin="sidecar", path=result.sidecars[0].path), result, video.parent
    )
    assert len(cues) == 28
