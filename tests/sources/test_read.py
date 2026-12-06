from pathlib import Path

import pytest

from parlarr.core import ffmpeg
from parlarr.sources.extract import extract_text_track
from parlarr.sources.models import (
    ProbeResult,
    SidecarFormat,
    SidecarInfo,
    SourceError,
    TrackRef,
)
from parlarr.sources.probe import probe
from parlarr.sources.read import MAX_CUES, MAX_SUBTITLE_BYTES, read_cues, read_subtitle_file
from tests.helpers import TESTS_DIR
from tests.plugins.synth import SynthFactory
from tests.synth.media import SynthMedia
from tests.synth.timeline import FORCED, script

pytestmark = pytest.mark.anyio
SUBS = TESTS_DIR / "fixtures" / "subtitles"


def texts(path: Path) -> list[str]:
    return [cue.text for cue in read_subtitle_file(path)]


def test_read_falls_back_to_cp1252() -> None:
    assert texts(SUBS / "cp1252.srt")[0] == "Ça va, Inès ? Le café est déjà prêt."


def test_read_strips_utf8_bom() -> None:
    assert texts(SUBS / "bom.srt") == ["Bonjour Margaux.", "On se retrouve à la gare ?"]


def test_read_sorts_and_reindexes_overlapping_cues() -> None:
    cues = read_subtitle_file(SUBS / "overlap.srt")
    assert [(c.index, c.start_ms, c.end_ms) for c in cues] == [
        (0, 1000, 3000),
        (1, 2000, 4000),
        (2, 5000, 6000),
    ]


def test_read_strips_override_tags_comments_and_drawings() -> None:
    assert texts(SUBS / "override_tags.ass") == [
        "Salut Margaux !",
        "- Tu viens ?\n- J'arrive.",
        "Dix heures pile.",
    ]


def test_read_drops_empty_cues() -> None:
    assert texts(SUBS / "empty_cues.srt") == ["Il fait froid ce matin.", "Mets ton écharpe, Yanis."]


def test_read_microdvd_without_frame_rate() -> None:
    cues = read_subtitle_file(SUBS / "microdvd.sub")
    assert [c.text for c in cues] == [
        "Le train part à huit heures.",
        "Je t'attends\ndevant la gare.",
    ]
    assert cues[0].start_ms == round(25 / 23.976 * 1000)


@pytest.mark.parametrize("name", sorted(p.name for p in SUBS.iterdir()))
def test_every_hand_written_fixture_reads(name: str) -> None:
    cues = read_subtitle_file(SUBS / name)
    assert cues and [c.index for c in cues] == list(range(len(cues)))


def test_read_garbage_is_unreadable(tmp_path: Path) -> None:
    junk = tmp_path / "junk.srt"
    junk.write_bytes(b"\x00\x01 not a subtitle \xff" * 10)
    with pytest.raises(SourceError) as info:
        read_subtitle_file(junk)
    assert info.value.code == "unreadable"
    assert str(tmp_path) not in str(info.value)


def test_read_undecodable_text_is_unreadable(tmp_path: Path) -> None:
    bad = tmp_path / "bad.srt"
    bad.write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\n\x81\x8d\x8f\x90\x9d\n")
    with pytest.raises(SourceError, match=r"cannot decode bad\.srt"):
        read_subtitle_file(bad)


def srt(count: int) -> str:
    """``count`` one-second cues."""

    def clock(s: int) -> str:
        return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d},000"

    return "".join(f"{i + 1}\n{clock(i)} --> {clock(i + 1)}\nCue {i}.\n\n" for i in range(count))


def test_read_rejects_files_over_the_size_limit(tmp_path: Path) -> None:
    big = tmp_path / "big.srt"
    big.write_text(srt(1) + " " * MAX_SUBTITLE_BYTES, encoding="utf-8")
    with pytest.raises(SourceError, match="larger than 10 MB") as info:
        read_subtitle_file(big)
    assert info.value.code == "unreadable"


def test_read_rejects_more_cues_than_the_limit(tmp_path: Path) -> None:
    many = tmp_path / "many.srt"
    many.write_text(srt(MAX_CUES + 1), encoding="utf-8")
    with pytest.raises(SourceError, match=f"more than {MAX_CUES} cues") as info:
        read_subtitle_file(many)
    assert info.value.code == "unreadable"
    many.write_text(srt(MAX_CUES), encoding="utf-8")
    assert len(read_subtitle_file(many)) == MAX_CUES


def probe_with_sidecar(sidecar: Path) -> ProbeResult:
    info = SidecarInfo(
        path=str(sidecar.resolve()),
        format=SidecarFormat.SRT,
        language="fr",
        forced=False,
        hearing_impaired=False,
        is_text=True,
        is_image=False,
    )
    return ProbeResult(
        video_path=str(sidecar.parent / "film.mkv"),
        size=0,
        mtime_ns=0,
        duration_ms=None,
        format_name=None,
        tracks=[],
        sidecars=[info],
    )


async def test_read_cues_only_reads_files_of_this_video(tmp_path: Path) -> None:
    video_dir, work_dir = tmp_path / "film", tmp_path / "work"
    video_dir.mkdir()
    work_dir.mkdir()
    listed = video_dir / "film.fr.srt"
    listed.write_text(srt(3), encoding="utf-8")
    secret = tmp_path / "secret.srt"
    secret.write_text(srt(3), encoding="utf-8")
    result = probe_with_sidecar(listed)
    assert len(await read_cues(TrackRef(origin="sidecar", path=str(listed)), result, work_dir)) == 3
    for path in (secret, video_dir / ".." / "secret.srt"):
        for origin in ("sidecar", "bazarr"):
            with pytest.raises(SourceError, match="not a subtitle of this video") as info:
                await read_cues(TrackRef(origin=origin, path=str(path)), result, work_dir)
            assert info.value.code == "unreadable"
    download = work_dir / "bazarr.srt"
    download.write_text(srt(2), encoding="utf-8")
    assert (
        len(await read_cues(TrackRef(origin="bazarr", path=str(download)), result, work_dir)) == 2
    )
    with pytest.raises(SourceError, match="not a subtitle of this video"):
        await read_cues(
            TrackRef(origin="bazarr", path=str(work_dir / ".." / "secret.srt")), result, work_dir
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("key", "language"),
    [
        pytest.param("de.vtt", "de", id="vtt"),
        pytest.param("ja.ass", "ja", id="ass-unspaced"),
        pytest.param("fr.srt", "fr", id="srt"),
    ],
)
async def test_read_cues_from_sidecars(synth_media: SynthMedia, key: str, language: str) -> None:
    result = await probe(synth_media.video)
    path = str(synth_media.sidecars[key].resolve())
    cues = await read_cues(TrackRef(origin="sidecar", path=path), result, Path("unused"))
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [
        (a, b, line["text"]) for a, b, line in script(language)
    ]


@pytest.mark.integration
async def test_read_cues_extracts_embedded_tracks(synth_media: SynthMedia, tmp_path: Path) -> None:
    result = await probe(synth_media.video)
    s = synth_media.streams
    full = await read_cues(TrackRef(origin="embedded", stream_index=s["fr"]), result, tmp_path)
    assert [(c.start_ms, c.end_ms, c.text) for c in full] == [
        (a, b, line["text"]) for a, b, line in script("fr")
    ]
    forced = await read_cues(
        TrackRef(origin="embedded", stream_index=s["fr_forced"]), result, tmp_path
    )
    assert [c.text for c in forced] == [script("fr")[k][2]["text"] for k in sorted(FORCED)]
    bilingual = await read_cues(
        TrackRef(origin="embedded", stream_index=s["zh_fr"]), result, tmp_path
    )
    zh, fr = script("zh"), script("fr")
    assert bilingual[0].text == f"{zh[0][2]['text']}\n{fr[0][2]['text']}"
    assert len(bilingual) == synth_media.cue_counts["zh_fr"]


@pytest.mark.integration
async def test_extract_keeps_ass_and_converts_others_to_srt(
    synth_media: SynthMedia, tmp_path: Path
) -> None:
    ass = await extract_text_track(synth_media.video, synth_media.streams["zh_fr"], tmp_path)
    srt = await extract_text_track(synth_media.video, synth_media.streams["en"], tmp_path)
    assert (ass.name, srt.name) == (
        f"track{synth_media.streams['zh_fr']}.ass",
        f"track{synth_media.streams['en']}.srt",
    )
    assert "Simplified" not in ass.read_text() and "[Events]" in ass.read_text()
    assert srt.read_text().startswith("1\n")


@pytest.mark.integration
@pytest.mark.parametrize("stream", ["pgs", "video"])
async def test_extract_refuses_image_and_non_subtitle_streams(
    synth_media: SynthMedia, tmp_path: Path, stream: str
) -> None:
    with pytest.raises(SourceError) as info:
        await extract_text_track(synth_media.video, synth_media.streams[stream], tmp_path)
    assert info.value.code == "unreadable"


@pytest.mark.integration
async def test_truncated_file_gives_an_empty_track(synth_media: SynthMedia, tmp_path: Path) -> None:
    truncated = tmp_path / "cut.mkv"
    truncated.write_bytes(synth_media.video.read_bytes()[:4096])
    result = await probe(truncated)
    ref = TrackRef(origin="embedded", stream_index=synth_media.streams["fr"])
    assert await read_cues(ref, result, tmp_path / "out") == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("error", "retryable"),
    [
        pytest.param(ffmpeg.FfmpegError("ffmpeg timed out after 900 s"), True, id="timeout"),
        pytest.param(
            ffmpeg.FfmpegError("exit 1", returncode=1, stderr="Conversion failed!"),
            False,
            id="exit",
        ),
    ],
)
async def test_extract_ffmpeg_failure_is_ffmpeg_failed(
    synth_media: SynthMedia,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: ffmpeg.FfmpegError,
    retryable: bool,
) -> None:
    real_run = ffmpeg.run

    async def run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        if "-map" in args:
            raise error
        return await real_run(args, timeout=timeout)

    monkeypatch.setattr(ffmpeg, "run", run)
    with pytest.raises(SourceError) as info:
        await extract_text_track(synth_media.video, synth_media.streams["fr"], tmp_path)
    assert (info.value.code, info.value.retryable) == ("ffmpeg_failed", retryable)


@pytest.mark.integration
async def test_read_cues_rejects_bad_references(synth_media_factory: SynthFactory) -> None:
    media = synth_media_factory()
    result = await probe(media.video)
    pgs = TrackRef(origin="embedded", stream_index=media.streams["pgs"])
    with pytest.raises(SourceError, match="not a text track"):
        await read_cues(pgs, result, media.video.parent)
    with pytest.raises(SourceError, match="without a path"):
        await read_cues(TrackRef(origin="sidecar"), result, media.video.parent)
    media.sidecars["fr.srt"].unlink()
    gone = TrackRef(origin="sidecar", path=str(media.sidecars["fr.srt"]))
    with pytest.raises(SourceError) as info:
        await read_cues(gone, result, media.video.parent)
    assert info.value.code == "file_missing"
