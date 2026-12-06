"""Fallthrough matrix (spec section 4, 01-architecture.md section 4.4): for every kind of the
default order, a file where the kinds before it are unavailable makes it the primary, the
earlier kinds are skipped with their reason, and reversing the order picks the first available
kind of the new order."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from parlarr.core.errors import ParlarrError
from parlarr.settings.sections.sources import SourceKind, SourcePriorityItem
from parlarr.sources import ocr, probe
from parlarr.sources.models import ProbeResult, TrackRef
from tests.pipeline.test_select import plan_for
from tests.plugins.synth import SynthFactory

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

DEFAULT = list(SourceKind)  # hybrid, embedded, sidecar, bazarr, whisper, ocr
EVERYTHING = [SourcePriorityItem(kind=kind, enabled=True) for kind in DEFAULT]


@dataclass(frozen=True)
class Case:
    variant: str  # synthetic media variant
    transcription: bool
    bazarr: bool
    expected: SourceKind
    # reasons of the kinds the walk passed (substring match)
    reasons: tuple[tuple[SourceKind, str], ...]


NO_TEXT = "no enabled text subtitle source has an accepted French track"
CASES = [
    Case("full", True, False, SourceKind.HYBRID, ()),
    Case("full", False, False, SourceKind.EMBEDDED, ((SourceKind.HYBRID, "transcription"),)),
    Case(
        "sidecar_only",
        False,
        False,
        SourceKind.SIDECAR,
        ((SourceKind.HYBRID, "transcription"), (SourceKind.EMBEDDED, "no accepted embedded")),
    ),
    Case(
        "audio_only",
        False,
        True,
        SourceKind.BAZARR,
        (
            (SourceKind.EMBEDDED, "no accepted embedded"),
            (SourceKind.SIDECAR, "no accepted sidecar"),
        ),
    ),
    Case(
        "audio_only",
        True,
        False,
        SourceKind.WHISPER,
        ((SourceKind.HYBRID, NO_TEXT), (SourceKind.BAZARR, "no Bazarr connection")),
    ),
    Case(
        "image_only",
        False,
        False,
        SourceKind.OCR,
        ((SourceKind.BAZARR, "no Bazarr connection"), (SourceKind.WHISPER, "not configured")),
    ),
]


class Bazarr:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def find(
        self, result: ProbeResult, language: str, work_dir: Path | None, *, search: bool
    ) -> TrackRef:
        return TrackRef(origin="bazarr", path=str(self.path))


@pytest.fixture(autouse=True)
def _tesseract_with_french(monkeypatch: pytest.MonkeyPatch) -> None:
    async def installed() -> set[str]:
        return {"eng", "fra"}

    monkeypatch.setattr(ocr, "tesseract_languages", installed)


@pytest.mark.parametrize("case", CASES, ids=[c.expected.value for c in CASES])
async def test_every_default_kind_is_reached_when_the_ones_before_it_are_unavailable(
    case: Case, synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory(case.variant)
    result = await probe.probe(media.video)
    bazarr = Bazarr(tmp_path / "work" / "tracks" / "bazarr.fr.srt") if case.bazarr else None
    plan = await plan_for(
        result, tmp_path, order=EVERYTHING, transcription_ok=case.transcription, bazarr=bazarr
    )
    assert plan.primary.kind is case.expected
    position = DEFAULT.index(case.expected)
    skipped = {s.kind: s.reason for s in plan.skipped}
    assert set(DEFAULT[:position]) <= set(skipped)  # every earlier kind was passed over
    for kind, reason in case.reasons:
        assert reason in skipped[kind], (kind, skipped[kind])
    assert all(DEFAULT.index(f.kind) > position for f in plan.fallbacks)
    assert (plan.reference is not None) is (case.expected is SourceKind.HYBRID)


@pytest.mark.parametrize("case", CASES, ids=[c.expected.value for c in CASES])
async def test_reversed_order_takes_the_first_available_kind_of_that_order(
    case: Case, synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory(case.variant)
    result = await probe.probe(media.video)
    bazarr = Bazarr(tmp_path / "work" / "tracks" / "bazarr.fr.srt") if case.bazarr else None
    available = await plan_for(
        result, tmp_path, order=EVERYTHING, transcription_ok=case.transcription, bazarr=bazarr
    )
    kinds = {available.primary.kind, *(f.kind for f in available.fallbacks)}
    reversed_order = list(reversed(EVERYTHING))
    plan = await plan_for(
        result, tmp_path, order=reversed_order, transcription_ok=case.transcription, bazarr=bazarr
    )
    assert plan.primary.kind is next(i.kind for i in reversed_order if i.kind in kinds)


async def test_disabling_the_primary_moves_to_the_next_kind(
    synth_media_factory: SynthFactory, tmp_path: Path
) -> None:
    media = synth_media_factory()
    result = await probe.probe(media.video)
    seen = []
    enabled = list(DEFAULT)

    def order() -> list[SourcePriorityItem]:
        return [SourcePriorityItem(kind=k, enabled=k in enabled) for k in DEFAULT]

    for _ in DEFAULT:
        try:
            plan = await plan_for(result, tmp_path, order=order(), transcription_ok=True)
        except ParlarrError:
            break
        seen.append(plan.primary.kind)
        enabled.remove(plan.primary.kind)
    with pytest.raises(ParlarrError, match="no usable French source"):
        await plan_for(result, tmp_path, order=order(), transcription_ok=True)
    # Bazarr has no connection here; everything else of the full file is reachable in order.
    assert seen == [
        SourceKind.HYBRID,
        SourceKind.EMBEDDED,
        SourceKind.SIDECAR,
        SourceKind.WHISPER,
        SourceKind.OCR,
    ]
