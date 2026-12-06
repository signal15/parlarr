import difflib
from collections.abc import Callable
from pathlib import Path

import pytest

from parlarr.core import ffmpeg
from parlarr.settings.sections.sources import OcrConfig
from parlarr.sources import ocr
from parlarr.sources.models import SourceError, TrackRef
from parlarr.sources.ocr import _crop_pgm, _tsv_text, ocr_track, tesseract_languages, traineddata
from parlarr.sources.probe import probe
from tests.helpers import require
from tests.plugins.synth import tesseract_languages as installed_languages
from tests.synth.media import SynthMedia
from tests.synth.timeline import cue_span

pytestmark = pytest.mark.anyio
TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)


def tsv(*words: tuple[int, float, str]) -> str:
    """TSV rows for (line, confidence, word)."""
    rows = [
        f"5\t1\t1\t1\t{line}\t{i}\t0\t0\t9\t9\t{conf}\t{word}"
        for i, (line, conf, word) in enumerate(words)
    ]
    return "\n".join([TSV_HEADER, "4\t1\t1\t1\t1\t0\t0\t0\t9\t9\t-1\t", *rows]) + "\n"


def similar(expected: str, got: str) -> bool:
    return difflib.SequenceMatcher(None, expected, " ".join(got.upper().split())).ratio() >= 0.8


def refs(media: SynthMedia) -> dict[str, TrackRef]:
    return {
        "pgs-embedded": TrackRef(origin="embedded", stream_index=media.streams["pgs"]),
        "vobsub-embedded": TrackRef(origin="embedded", stream_index=media.streams["vobsub"]),
        "pgs-sidecar": TrackRef(origin="sidecar", path=str(media.sidecars["fr.sup"])),
        "vobsub-sidecar": TrackRef(origin="sidecar", path=str(media.sidecars["fr.sub"])),
    }


IMAGE_TRACKS = ["pgs-embedded", "vobsub-embedded", "pgs-sidecar", "vobsub-sidecar"]


def test_traineddata_defaults_and_overrides() -> None:
    config = OcrConfig()
    assert [traineddata(code, config) for code in ("fr", "fre", "zh", "de", "ja")] == [
        "fra",
        "fra",
        "chi_sim",
        "deu",
        "jpn",
    ]
    assert traineddata("fr", OcrConfig(tesseract_languages={"fr": "fra_best"})) == "fra_best"
    with pytest.raises(ValueError, match="unknown language"):
        traineddata("nope", config)


def test_tsv_text_keeps_lines_unless_median_confidence_is_low() -> None:
    assert _tsv_text(tsv((1, 91, "BONJOUR"), (2, 45, "MARGAUX")), 60, "fr") == "BONJOUR\nMARGAUX"
    assert _tsv_text(tsv((1, 84, "ON"), (1, 78, "Y"), (1, 16, "VA")), 60, "fr") == "ON Y VA"
    assert _tsv_text(tsv((1, 20, "#~"), (1, 35, "|l")), 60, "fr") == ""
    assert _tsv_text(TSV_HEADER + "\n", 0, "fr") == ""


def test_tsv_text_joins_words_without_spaces_for_unspaced_scripts() -> None:
    words = tsv((1, 90, "你"), (1, 88, "好"), (1, 86, "吗"), (2, 90, "OK"))
    assert _tsv_text(words, 60, "zh") == "你好吗\nOK"
    assert _tsv_text(tsv((1, 90, "こんにちは"), (1, 90, "世界")), 60, "ja") == "こんにちは世界"
    assert _tsv_text(tsv((1, 90, "สวัสดี"), (1, 90, "ครับ")), 60, "th") == "สวัสดีครับ"


def test_too_many_pictures_is_ocr_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "MAX_PICTURES", 3)
    for ms in (0, 500, 1000):
        (tmp_path / f"{ms:012d}.png").touch()
    assert [p.name for p in ocr._pictures(tmp_path)][-1] == "000000001000.png"
    (tmp_path / f"{1500:012d}.png").touch()
    with pytest.raises(SourceError, match="more than 3 subtitle pictures") as info:
        ocr._pictures(tmp_path)
    assert info.value.code == "ocr_failed"


def test_crop_pgm_inverts_crops_and_shrinks() -> None:
    width, height = 40, 20
    blank = bytes(width * height)
    assert _crop_pgm(width, height, blank) is None
    pixels = bytearray(blank)
    pixels[5 * width + 10] = pixels[6 * width + 12] = 255
    pgm = _crop_pgm(width, height, bytes(pixels))
    assert pgm is not None
    header, data = pgm.split(b"\n255\n")
    assert header == b"P5\n23 22"  # 3 x 2 ink plus a 10-pixel margin on each side
    assert data[10 * 23 + 10] == 0 and data[0] == 255  # black ink on white
    tall = bytes([255] * (40 * 40))
    shrunk = _crop_pgm(40, 40, tall)
    assert shrunk is not None and shrunk.startswith(b"P5\n40 40\n")  # a 40-pixel line halved


async def test_tesseract_languages_missing_and_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "TESSERACT", "parlarr-no-such-tesseract")
    assert await tesseract_languages() is None

    async def run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        return ffmpeg.RunResult(b'List of available languages in "/t/" (2):\neng\nfra\n', b"")

    monkeypatch.setattr(ffmpeg, "run", run)
    assert await tesseract_languages() == {"eng", "fra"}


@pytest.fixture
def fake_tesseract(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Answers every tesseract call with one confident word per picture; real ffmpeg."""
    calls: list[list[str]] = []
    real_run = ffmpeg.run

    async def run(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        if args[0] != ocr.TESSERACT:
            return await real_run(args, timeout=timeout)
        calls.append(args)
        assert Path(args[1]).read_bytes().startswith(b"P5\n")
        return ffmpeg.RunResult(tsv((1, 95, f"WORD{len(calls)}")).encode(), b"")

    async def languages() -> set[str]:
        return {"fra"}

    monkeypatch.setattr(ffmpeg, "run", run)
    monkeypatch.setattr(ocr, "tesseract_languages", languages)
    return calls


@pytest.mark.integration
@pytest.mark.parametrize("track", IMAGE_TRACKS)
async def test_ocr_track_times_every_picture(
    synth_media: SynthMedia, tmp_path: Path, fake_tesseract: list[list[str]], track: str
) -> None:
    result = await probe(synth_media.video)
    progress: list[tuple[float, str]] = []
    checkpoints = 0

    async def checkpoint() -> None:
        nonlocal checkpoints
        checkpoints += 1

    cues = await ocr_track(
        refs(synth_media)[track],
        result,
        "fr",
        tmp_path,
        OcrConfig(),
        progress=lambda fraction, message: progress.append((fraction, message)),
        checkpoint=checkpoint,
    )
    assert [c.text for c in cues] == ["WORD1", "WORD2", "WORD3"]
    for cue, k in zip(cues, range(3), strict=True):
        start, end = cue_span(k)
        assert cue.index == k and cue.start_ms == start and abs(cue.end_ms - end) <= 10
    # One checkpoint per rendered picture (each cue and the blank that clears it), then one
    # per OCR'd event.
    assert progress[-1] == (1.0, "OCR 3/3") and checkpoints >= 2 * 3 + 3
    assert all(call[3:] == ["-l", "fra", "--psm", "6", "tsv"] for call in fake_tesseract)
    assert list(tmp_path.iterdir()) == []  # rendered pictures are removed


@pytest.mark.integration
async def test_ocr_errors(
    synth_media: SynthMedia, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await probe(synth_media.video)
    pgs = refs(synth_media)["pgs-embedded"]
    answers: dict[str, set[str] | None] = {"value": None}

    async def languages() -> set[str] | None:
        return answers["value"]

    monkeypatch.setattr(ocr, "tesseract_languages", languages)
    with pytest.raises(SourceError, match="tesseract is not installed") as info:
        await ocr_track(pgs, result, "fr", tmp_path, OcrConfig())
    assert info.value.code == "ocr_failed"
    answers["value"] = {"eng"}
    with pytest.raises(SourceError, match="no fra language data"):
        await ocr_track(pgs, result, "fr", tmp_path, OcrConfig())
    text = TrackRef(origin="embedded", stream_index=synth_media.streams["fr"])
    with pytest.raises(SourceError, match="not an image track"):
        await ocr_track(text, result, "fr", tmp_path, OcrConfig())
    srt = TrackRef(origin="sidecar", path=str(synth_media.sidecars["fr.srt"]))
    with pytest.raises(SourceError, match="not a PGS or VobSub file"):
        await ocr_track(srt, result, "fr", tmp_path, OcrConfig())
    outside = TrackRef(origin="sidecar", path=str(tmp_path / "x.sup"))
    with pytest.raises(SourceError, match="not a subtitle of this video") as foreign:
        await ocr_track(outside, result, "fr", tmp_path, OcrConfig())
    assert foreign.value.code == "unreadable"
    gone = result.sidecars[0].model_copy(update={"path": str((tmp_path / "x.sup").resolve())})
    listed = result.model_copy(update={"sidecars": [*result.sidecars, gone]})
    with pytest.raises(SourceError) as missing:
        await ocr_track(outside, listed, "fr", tmp_path, OcrConfig())
    assert missing.value.code == "file_missing"


@pytest.mark.integration
async def test_ocr_tool_failures_are_ocr_failed(
    synth_media: SynthMedia,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_tesseract: list[list[str]],
) -> None:
    result = await probe(synth_media.video)
    real_run = ffmpeg.run

    async def broken_tesseract(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        if args[0] == ocr.TESSERACT:
            raise ffmpeg.FfmpegError("exit 1", returncode=1, stderr="Error during processing.")
        return await real_run(args, timeout=timeout)

    monkeypatch.setattr(ffmpeg, "run", broken_tesseract)
    with pytest.raises(SourceError, match="tesseract failed: Error during processing") as info:
        await ocr_track(refs(synth_media)["pgs-embedded"], result, "fr", tmp_path, OcrConfig())
    assert info.value.code == "ocr_failed"

    async def broken_ffmpeg(args: list[str], *, timeout: float) -> ffmpeg.RunResult:
        raise ffmpeg.FfmpegError("exit 1", returncode=1, stderr=f"{tmp_path}/x: Invalid argument")

    monkeypatch.setattr(ffmpeg, "run", broken_ffmpeg)
    with pytest.raises(SourceError) as render:
        await ocr_track(refs(synth_media)["pgs-sidecar"], result, "fr", tmp_path, OcrConfig())
    assert render.value.code == "ffmpeg_failed" and str(tmp_path) not in str(render.value)


@pytest.mark.integration
@pytest.mark.parametrize("track", IMAGE_TRACKS)
async def test_ocr_reads_the_invented_text(
    synth_media: SynthMedia, tmp_path: Path, tesseract: frozenset[str], track: str
) -> None:
    """Acceptance 4: OCR of the generated image tracks returns the invented text (CI has
    tesseract with French data; elsewhere this skips)."""
    result = await probe(synth_media.video)
    cues = await ocr_track(refs(synth_media)[track], result, "fr", tmp_path, OcrConfig())
    assert len(cues) == len(synth_media.ocr_texts)
    for cue, expected in zip(cues, synth_media.ocr_texts, strict=True):
        assert similar(expected, cue.text), (expected, cue.text)


@pytest.mark.integration
async def test_ocr_uses_the_language_data_override(synth_media: SynthMedia, tmp_path: Path) -> None:
    require(
        "tesseract", "eng" in installed_languages(), "tesseract with eng traineddata not installed"
    )
    result = await probe(synth_media.video)
    config = OcrConfig(tesseract_languages={"fr": "eng"}, min_confidence=0)
    cues = await ocr_track(refs(synth_media)["pgs-embedded"], result, "fr", tmp_path, config)
    assert sum(similar(e, c.text) for e, c in zip(synth_media.ocr_texts, cues, strict=False)) >= 2


def test_similar_helper() -> None:
    check: Callable[[str, str], bool] = similar
    assert check("ON Y VA", "on y vu") and not check("ON Y VA", "OH")
