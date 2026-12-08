import itertools

import pytest

from parlarr.core.models import Transcript, TranscriptSegment, Word
from parlarr.transcribe import BYTES_PER_SECOND, ChunkSpec, plan_chunks, stitch
from parlarr.transcribe.chunking import merge_clip


def test_one_chunk_without_limit_or_when_it_fits() -> None:
    assert plan_chunks(3_600_000, bytes_per_second=34_000, max_bytes=None, overlap_ms=5000) == [
        ChunkSpec(0, 0, 3_600_000)
    ]
    assert plan_chunks(10_000, bytes_per_second=1000, max_bytes=10_000, overlap_ms=5000) == [
        ChunkSpec(0, 0, 10_000)
    ]


@pytest.mark.parametrize(
    ("duration_ms", "max_bytes", "overlap_ms"),
    [(60_000, 850_000, 5000), (5_400_000, 25_000_000, 5000), (100_001, 340_000, 0)],
)
def test_equal_chunks_with_overlap_fit_the_limit(
    duration_ms: int, max_bytes: int, overlap_ms: int
) -> None:
    bps = BYTES_PER_SECOND["flac"]
    chunks = plan_chunks(
        duration_ms, bytes_per_second=bps, max_bytes=max_bytes, overlap_ms=overlap_ms
    )
    assert len(chunks) > 1
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].start_ms == 0
    assert chunks[-1].end_ms == duration_ms
    for chunk in chunks:
        assert (chunk.end_ms - chunk.start_ms) / 1000 * bps <= max_bytes
    for cur, nxt in itertools.pairwise(chunks):
        assert abs((cur.end_ms - nxt.start_ms) - overlap_ms) <= 1
    lengths = {c.end_ms - c.start_ms for c in chunks}
    assert max(lengths) - min(lengths) <= 2


def test_three_chunks_for_a_minute_at_25_seconds_each() -> None:
    chunks = plan_chunks(60_000, bytes_per_second=1000, max_bytes=25_000, overlap_ms=5000)
    assert chunks == [
        ChunkSpec(0, 0, 23_333),
        ChunkSpec(1, 18_333, 41_667),
        ChunkSpec(2, 36_667, 60_000),
    ]


def test_overlap_larger_than_a_chunk_is_rejected() -> None:
    with pytest.raises(ValueError, match="overlap"):
        plan_chunks(60_000, bytes_per_second=1000, max_bytes=5000, overlap_ms=5000)


def segment(*words: tuple[int, str]) -> TranscriptSegment:
    ws = [Word(start_ms=s, end_ms=s + 300, text=f" {t}") for s, t in words]
    text = "".join(w.text for w in ws).strip()
    return TranscriptSegment(start_ms=ws[0].start_ms, end_ms=ws[-1].end_ms, text=text, words=ws)


def test_stitch_cuts_overlaps_near_the_midpoint_and_removes_duplicates() -> None:
    a, b = ChunkSpec(0, 0, 12_000), ChunkSpec(1, 8_000, 20_000)  # overlap 8-12 s, mid 10 s
    first = Transcript(
        language="fr",
        segments=[segment((1000, "un"), (2000, "deux")), segment((9000, "neuf"), (10_500, "dix"))],
    )
    second = Transcript(
        language="fr",
        segments=[
            segment((8100, "huit"), (9050, "neuf"), (10_400, "dix")),
            segment((15_000, "quinze")),
        ],
    )
    result = stitch([(b, second), (a, first)], overlap_ms=4000)  # order comes from the index
    words = [(w.start_ms, w.text.strip()) for s in result.segments for w in s.words]
    assert words == [
        (1000, "un"),
        (2000, "deux"),
        (9000, "neuf"),
        (10_400, "dix"),
        (15_000, "quinze"),
    ]
    texts = [s.text for s in result.segments]
    assert texts == ["un deux", "neuf", "dix", "quinze"]
    assert (result.segments[1].start_ms, result.segments[1].end_ms) == (9000, 9300)
    assert result.language == "fr"
    assert result.duration_ms == 20_000


def stitched_words(first: Transcript, second: Transcript) -> list[str]:
    a, b = ChunkSpec(0, 0, 12_000), ChunkSpec(1, 8_000, 20_000)  # overlap 8-12 s, mid 10 s
    result = stitch([(a, first), (b, second)], overlap_ms=4000)
    return [w.text.strip() for s in result.segments for w in s.words]


@pytest.mark.parametrize(("dix_a", "dix_b"), [(9980, 10_030), (10_030, 9980)])
def test_stitch_keeps_a_word_once_when_the_chunks_time_it_either_side_of_the_midpoint(
    dix_a: int, dix_b: int
) -> None:
    # A plain midpoint cut keeps "dix" twice in the first case and loses it in the second.
    first = Transcript(segments=[segment((9000, "neuf"), (dix_a, "dix"), (11_000, "onze"))])
    second = Transcript(segments=[segment((9040, "neuf"), (dix_b, "dix"), (11_020, "onze"))])
    assert stitched_words(first, second) == ["neuf", "dix", "onze"]


def dense(*names: str) -> Transcript:
    """Back-to-back 300 ms words from 9 s: no silence near the 10 s midpoint, so it is the cut."""
    return Transcript(segments=[segment(*((9000 + 300 * i, n) for i, n in enumerate(names)))])


@pytest.mark.parametrize(
    "second_segments",
    [
        [segment((10_020, "dix,"), (10_300, "onze"))],
        [segment((10_020, "dix,")), segment((10_300, "onze"))],  # the repeat is a whole segment
    ],
)
def test_stitch_drops_a_repeat_at_the_seam_when_speech_fills_the_window(
    second_segments: list[TranscriptSegment],
) -> None:
    # "Dix" runs 9900-10 200 in the first chunk; the second hears "dix," 120 ms later.
    second = Transcript(segments=second_segments)
    words = stitched_words(dense("a", "b", "c", "Dix", "x", "y", "z", "w"), second)
    assert words == ["a", "b", "c", "Dix", "onze"]


def test_stitch_keeps_a_word_both_chunks_time_across_the_cut_in_continuous_speech() -> None:
    # Back-to-back 300 ms words from 7.6 s to 12.1 s fill the window, so the cut is the 10 s
    # midpoint. The first chunk hears "dix" at 10 020 ms (after the cut), the second at 9980 ms
    # (before it): a plain cut drops it from both.
    names = [f"w{i}" for i in range(15)]
    names[8] = "dix"

    def chunk(dix_ms: int) -> Transcript:
        times = [7600 + 300 * i for i in range(15)]
        times[8] = dix_ms
        return Transcript(segments=[segment(*zip(times, names, strict=True))])

    assert stitched_words(chunk(10_020), chunk(9980)) == names


def test_stitch_keeps_a_repeated_word_that_starts_after_the_first_one_ends() -> None:
    second = Transcript(segments=[segment((10_250, "non"), (10_600, "si"))])
    words = stitched_words(dense("a", "b", "c", "non", "x", "y", "z", "w"), second)
    assert words == ["a", "b", "c", "non", "non", "si"]


def test_stitch_splits_segments_without_words_by_their_start() -> None:
    a, b = ChunkSpec(0, 0, 12_000), ChunkSpec(1, 8_000, 20_000)
    first = Transcript(
        segments=[
            TranscriptSegment(start_ms=9000, end_ms=11_000, text="gardé"),
            TranscriptSegment(start_ms=10_500, end_ms=11_500, text="doublon"),
        ]
    )
    second = Transcript(
        language="es",
        segments=[
            TranscriptSegment(start_ms=8500, end_ms=9900, text="doublon"),
            TranscriptSegment(start_ms=10_500, end_ms=11_500, text="gardé aussi"),
        ],
    )
    result = stitch([(a, first), (b, second)], overlap_ms=4000)
    assert [s.text for s in result.segments] == ["gardé", "gardé aussi"]
    assert result.language == "es"


def test_stitch_of_one_part_is_that_transcript() -> None:
    only = Transcript(language="fr", segments=[segment((100, "seul"))])
    assert stitch([(ChunkSpec(0, 0, 1000), only)], overlap_ms=0).segments == only.segments
    assert stitch([], overlap_ms=0) == Transcript()


def _seg(*words: tuple[int, int, str]) -> TranscriptSegment:
    timed = [Word(start_ms=a, end_ms=b, text=f" {t}") for a, b, t in words]
    text = "".join(w.text for w in timed)
    return TranscriptSegment(start_ms=words[0][0], end_ms=words[-1][1], text=text, words=timed)


def test_merge_clip_keeps_only_the_words_in_the_hole_in_time_order() -> None:
    """Issue #39: the transcript heard words up to 10.5 s and from 20 s; a clip re-sent for the
    stretch between repeats both neighbours in its padding and times them a little apart."""
    transcript = Transcript(
        language="fr", segments=[_seg((9000, 10_500, "avant")), _seg((20_000, 21_000, "après"))]
    )
    clip = Transcript(
        language="fr",
        segments=[
            _seg((9050, 10_450, "avant"), (11_000, 12_000, "un")),  # split at the hole's start
            _seg((15_000, 16_000, "deux")),
            TranscriptSegment(start_ms=17_000, end_ms=18_000, text=" trois", words=[]),
            _seg((19_000, 19_500, "quatre"), (20_000, 21_000, "après")),  # split at its end
            TranscriptSegment(start_ms=22_000, end_ms=23_000, text=" après", words=[]),
        ],
    )
    merged = merge_clip(transcript, clip, 10_500, 20_000)
    assert [s.text.strip() for s in merged.segments] == [
        "avant",
        "un",
        "deux",
        "trois",
        "quatre",
        "après",
    ]
    assert [s.start_ms for s in merged.segments] == [9000, 11_000, 15_000, 17_000, 19_000, 20_000]
    assert merged.language == "fr"
    # A clip with nothing in the hole leaves the transcript as it was.
    assert merge_clip(transcript, clip, 10_500, 10_900) is transcript
