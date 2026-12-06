"""The synthetic media generator (docs/design/04-testing.md section 6) produces what it says."""

from pathlib import Path

import pytest

from parlarr.sources.models import TrackKind
from parlarr.sources.probe import probe
from tests.plugins.synth import SynthFactory
from tests.synth.font8x8 import FONT8X8_BASIC, text_bitmap, wrap
from tests.synth.media import build_media
from tests.synth.pgs import rle
from tests.synth.timeline import CUE_COUNT

pytestmark = pytest.mark.anyio


def test_font_covers_printable_ascii() -> None:
    assert len(FONT8X8_BASIC) == 95 and set(map(len, FONT8X8_BASIC.values())) == {8}
    rows = text_bitmap("On y va", 320)
    assert len({len(row) for row in rows}) == 1 and len(rows[0]) <= 320
    assert set(b"".join(rows)) == {0, 1}
    assert wrap("BONJOUR MARGAUX", 9) == ["BONJOUR", "MARGAUX"]


def test_pgs_rle_encodes_runs() -> None:
    assert (
        rle([bytes([0] * 3 + [1] * 2 + [1] * 70)])
        == b"\x00\x03" + b"\x00\xc0\x48\x01" + b"\x00\x00"
    )
    assert rle([bytes([1, 1, 0])]) == b"\x01\x01\x00\x01\x00\x00"
    assert rle([bytes(100)]) == b"\x00\x40\x64\x00\x00"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("variant", "streams", "sidecars"),
    [
        pytest.param("audio_only", {"video", "audio"}, set(), id="audio-only"),
        pytest.param("sidecar_only", {"video", "audio"}, {"fr.srt"}, id="sidecar-only"),
        pytest.param("image_only", {"video", "audio", "pgs"}, set(), id="image-only"),
    ],
)
async def test_variants(
    synth_media_factory: SynthFactory, variant: str, streams: set[str], sidecars: set[str]
) -> None:
    media = synth_media_factory(variant=variant)
    assert set(media.streams) == streams and set(media.sidecars) == sidecars
    result = await probe(media.video)
    assert len(result.tracks) == len(streams)
    assert {Path(s.path).name for s in result.sidecars} == {p.name for p in media.sidecars.values()}


@pytest.mark.integration
async def test_untagged_variant_drops_the_language_tag(synth_media_factory: SynthFactory) -> None:
    media = synth_media_factory(variant="untagged")
    result = await probe(media.video)
    track = next(t for t in result.tracks if t.index == media.streams["fr"])
    assert (track.language, track.title) == (None, "Français")


@pytest.mark.integration
async def test_language_and_silent_audio_variant(synth_media_factory: SynthFactory) -> None:
    media = synth_media_factory(variant="full", language="es", audio="silent")
    assert {"es", "es_forced", "zh_es"} <= set(media.streams) and "es.srt" in media.sidecars
    assert "pt.srt" in media.sidecars  # the English decoy cannot be called es.srt
    result = await probe(media.video)
    audio = next(t for t in result.tracks if t.kind is TrackKind.AUDIO)
    assert audio.language == "es"
    assert media.cue_counts["es"] == CUE_COUNT


def test_build_media_rejects_unknown_options(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown variant"):
        build_media(tmp_path, variant="nope")
    with pytest.raises(ValueError, match="unknown language"):
        build_media(tmp_path, language="xx")


@pytest.mark.integration
def test_factory_copies_never_touch_the_session_build(synth_media_factory: SynthFactory) -> None:
    first, second = synth_media_factory(), synth_media_factory()
    assert first.video.parent != second.video.parent
    first.video.unlink()
    assert second.video.exists()
