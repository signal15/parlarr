"""Alignment of Whisper words to subtitle cues (02-contracts.md section 6.6, D-A8)."""

import time

from parlarr.core.models import SourceCue, Transcript, TranscriptSegment, Word
from parlarr.pipeline.align import AlignedCue, align, transcript_words, unheard_runs
from parlarr.pipeline.stages.fuse import needs_model


def cue(index: int, start: int, end: int, text: str) -> SourceCue:
    return SourceCue(index=index, start_ms=start, end_ms=end, text=text)


def spoken(*words: tuple[int, int, str]) -> Transcript:
    """One segment per word, Whisper style (leading space)."""
    return Transcript(
        segments=[
            TranscriptSegment(
                start_ms=s, end_ms=e, text=f" {t}", words=[Word(start_ms=s, end_ms=e, text=f" {t}")]
            )
            for s, e, t in words
        ]
    )


def test_words_go_to_the_cue_they_fall_in_and_the_text_is_compared() -> None:
    cues = [cue(0, 1000, 2600, "Salut Margaux !"), cue(1, 3000, 4600, "Tu viens ce soir ?")]
    transcript = spoken(
        (1000, 1500, "Salut"),
        (1500, 2400, "Margot"),  # misheard name
        (3000, 3400, "Tu"),
        (3400, 3800, "viens"),
        (3800, 4200, "ce"),
        (4200, 4600, "soir ?"),
    )
    aligned, unmatched = align(transcript, cues, max_offset_ms=1500)
    assert unmatched == []
    assert [a.cue.index for a in aligned] == [0, 1]
    assert aligned[0].whisper_text == "Salut Margot"
    assert aligned[1].whisper_text == "Tu viens ce soir ?"
    assert aligned[1].agreement == 1.0  # letters only: punctuation and case do not count
    assert 0.0 < aligned[0].agreement < 1.0
    assert [w.text for w in aligned[0].words] == [" Salut", " Margot"]


def test_cue_boundaries_follow_the_subtitles() -> None:
    cues = [cue(0, 1000, 2000, "Un deux"), cue(1, 2100, 3000, "trois")]
    aligned, _ = align(spoken((900, 1400, "Un"), (1400, 2050, "deux")), cues, max_offset_ms=1500)
    assert [(a.cue.start_ms, a.cue.end_ms) for a in aligned] == [(1000, 2000), (2100, 3000)]
    assert aligned[0].whisper_text == "Un deux"
    assert aligned[1].words == []


def test_a_word_inside_one_cue_is_never_taken_by_a_neighbours_margin() -> None:
    # A long cue and a short one right after it: the last word of the long cue is closer to
    # the short cue's centre but lies inside the long cue.
    cues = [cue(0, 0, 6000, "une très longue réplique"), cue(1, 6100, 6600, "Oui")]
    aligned, _ = align(spoken((5500, 5900, "réplique")), cues, max_offset_ms=1500)
    assert aligned[0].whisper_text == "réplique"
    assert aligned[1].whisper_text == ""


def test_nearest_centre_breaks_ties_between_margins() -> None:
    cues = [cue(0, 1000, 2000, "avant"), cue(1, 4000, 5000, "après")]
    aligned, _ = align(spoken((2600, 2800, "près")), cues, max_offset_ms=1500)  # mid 2700
    assert aligned[0].whisper_text == "près"  # 1200 ms from cue 0's centre, 1800 from cue 1's
    aligned, _ = align(spoken((3200, 3400, "après")), cues, max_offset_ms=1500)  # mid 3300
    assert aligned[1].whisper_text == "après"


def test_words_outside_every_window_are_unmatched() -> None:
    cues = [cue(0, 10_000, 11_000, "Bonjour")]
    words = ((1000, 1400, "La"), (1400, 1800, "la"), (10_000, 10_800, "Bonjour"))
    aligned, unmatched = align(spoken(*words), cues, max_offset_ms=1500)
    assert [w.text for w in unmatched] == [" La", " la"]
    assert aligned[0].agreement == 1.0
    # A wider window reaches them.
    aligned, unmatched = align(spoken(*words), cues, max_offset_ms=9000)
    assert unmatched == [] and aligned[0].whisper_text == "La la Bonjour"


def test_lesson5_cues_whisper_skipped_have_no_words_and_zero_agreement() -> None:
    cues = [cue(0, 1000, 5000, "♪ Do you hear the people sing ♪"), cue(1, 6000, 7000, "Allez")]
    aligned, _ = align(spoken((6000, 6800, "Allez")), cues, max_offset_ms=500)
    assert (aligned[0].words, aligned[0].whisper_text, aligned[0].agreement) == ([], "", 0.0)
    assert aligned[1].agreement == 1.0


def test_segments_without_word_timings_count_as_one_word() -> None:
    transcript = Transcript(
        segments=[
            TranscriptSegment(start_ms=1000, end_ms=2000, text="Bonjour à tous"),
            TranscriptSegment(start_ms=2000, end_ms=2100, text="   "),
        ]
    )
    words = transcript_words(transcript)
    assert [(w.start_ms, w.end_ms, w.text) for w in words] == [(1000, 2000, "Bonjour à tous")]
    aligned, _ = align(transcript, [cue(0, 1000, 2000, "Bonjour à tous !")], max_offset_ms=0)
    assert aligned[0].agreement == 1.0


def test_unspaced_words_are_joined_without_spaces() -> None:
    transcript = Transcript(
        segments=[
            TranscriptSegment(
                start_ms=0,
                end_ms=900,
                text="今日は",
                words=[
                    Word(start_ms=0, end_ms=300, text="今"),
                    Word(start_ms=300, end_ms=600, text="日"),
                    Word(start_ms=600, end_ms=900, text="は"),
                ],
            )
        ]
    )
    aligned, _ = align(transcript, [cue(0, 0, 900, "今日は")], max_offset_ms=0)
    assert aligned[0].whisper_text == "今日は"


def test_overlapping_and_unsorted_cues() -> None:
    cues = [cue(5, 3000, 4000, "deux"), cue(2, 1000, 3500, "un")]
    aligned, unmatched = align(
        spoken((1200, 1600, "un"), (3600, 3900, "deux")), cues, max_offset_ms=100
    )
    assert unmatched == []
    assert [(a.cue.index, a.whisper_text) for a in aligned] == [(5, "deux"), (2, "un")]


def test_no_cues_leaves_every_word_unmatched() -> None:
    aligned, unmatched = align(spoken((0, 100, "oui")), [], max_offset_ms=1500)
    assert aligned == [] and [w.text for w in unmatched] == [" oui"]


def test_a_film_length_cue_does_not_make_every_word_scan_every_cue() -> None:
    """SEC-37: one cue spanning two hours used to widen every word's candidate window to all
    cues (20,000 cues x 15,000 words took about 20 s)."""
    cues = [cue(0, 0, 7_200_000, "tout le film")]
    cues += [cue(n, n * 360, n * 360 + 300, "oui") for n in range(1, 20_000)]
    words = [Word(start_ms=n * 480, end_ms=n * 480 + 100, text=" oui") for n in range(15_000)]
    started = time.perf_counter()
    aligned, unmatched = align(
        Transcript(
            segments=[TranscriptSegment(start_ms=0, end_ms=7_200_000, text="", words=words)]
        ),
        cues,
        max_offset_ms=1500,
    )
    assert time.perf_counter() - started < 5
    assert unmatched == [] and sum(len(a.words) for a in aligned) == 15_000


def test_a_very_long_repetitive_cue_is_scored_in_linear_time() -> None:
    """SEC-37: difflib is cubic on long repetitive text (8,000 words took about 40 s)."""
    words = [Word(start_ms=n * 100, end_ms=n * 100 + 80, text=" oui") for n in range(8000)]
    started = time.perf_counter()
    aligned, _ = align(
        Transcript(segments=[TranscriptSegment(start_ms=0, end_ms=800_000, text="", words=words)]),
        [cue(0, 0, 800_000, "oui non " * 4000)],
        max_offset_ms=0,
    )
    assert time.perf_counter() - started < 5
    assert 0.0 < aligned[0].agreement < 1.0


def test_unrelated_long_cues_still_score_as_disagreeing() -> None:
    """The bound on long cues keeps letter order: two unrelated cues of over 200 letters each
    share most letters (an order-blind measure scores them 0.87) but must stay under 0.5."""
    heard = (
        "Je suis passé à la boulangerie ce matin pour acheter du pain frais et deux croissants, "
        "puis j'ai traversé le marché où les marchands vendaient des fruits, des légumes et des "
        "fromages de toutes les régions de France avant de rentrer tranquillement chez moi à pied."
    )
    text = (
        "Le directeur a annoncé hier soir que la réunion du conseil serait reportée à la semaine "
        "prochaine, parce que plusieurs membres étaient malades et que les documents nécessaires "
        "n'avaient pas encore été envoyés aux participants concernés par le projet."
    )
    words = [
        Word(start_ms=n * 100, end_ms=n * 100 + 80, text=f" {w}")
        for n, w in enumerate(heard.split())
    ]
    aligned, _ = align(
        Transcript(segments=[TranscriptSegment(start_ms=0, end_ms=10_000, text="", words=words)]),
        [cue(0, 0, 10_000, text)],
        max_offset_ms=0,
    )
    assert aligned[0].agreement < 0.5


def long_cue(heard: str, text: str) -> AlignedCue:
    words = [
        Word(start_ms=n * 100, end_ms=n * 100 + 80, text=f" {w}")
        for n, w in enumerate(heard.split())
    ]
    aligned, _ = align(
        Transcript(segments=[TranscriptSegment(start_ms=0, end_ms=99_000, text="", words=words)]),
        [cue(0, 0, 99_000, text)],
        max_offset_ms=0,
    )
    return aligned[0]


def test_long_cues_with_the_same_start_and_different_endings_go_to_fusion() -> None:
    """Review round 3: scoring only the first 200 letters gave a long cue whose start matched
    exactly 1.0, so fusion skipped it although Whisper heard a different ending."""
    start = (
        "Nous avons longtemps marché le long de la rivière en parlant de nos projets pour l'été, "
        "des voyages que nous voulions faire ensemble et des amis que nous espérions revoir "
        "bientôt dans la petite maison au bord de la mer, pendant que le vent soufflait, "
    )
    assert sum(c.isalpha() for c in start) > 200
    aligned = long_cue(
        start + "mais la pluie a fini par tomber sur toute la vallée.",
        start + "puis le soleil est revenu sur les collines au loin.",
    )
    assert aligned.agreement < 1.0
    assert needs_model(aligned)


def test_long_cues_differing_only_in_the_middle_go_to_fusion() -> None:
    """Over 400 letters, a middle difference is outside both scored ends; it still is not 1.0."""
    text = "oui non " * 101
    heard = "oui non " * 50 + "oui si " + "oui non " * 50
    assert 0.99 < long_cue(heard, text).agreement < 1.0
    assert needs_model(long_cue(heard, text))
    assert long_cue(text, text).agreement == 1.0
    assert not needs_model(long_cue(text, text))


def test_unheard_runs_are_every_run_of_cues_without_words_in_time_order() -> None:
    """Issue #38: single unheard cues are runs too (the retry resends all of them), cues given
    out of order are ordered by time, and one heard cue splits a run."""
    cues = [cue(k, 1000 + 2000 * k, 2600 + 2000 * k, f"Ligne {k}") for k in range(8)]
    heard = [cues[2], cues[5]]  # 0-1 unheard, 2 heard, 3-4 unheard, 5 heard, 6-7 unheard
    transcript = spoken(*((c.start_ms, c.end_ms, "mot") for c in heard))
    aligned, _ = align(transcript, list(reversed(cues)), max_offset_ms=1500)
    runs = unheard_runs(aligned)
    assert [[c.index for c in run] for run in runs] == [[0, 1], [3, 4], [6, 7]]
    single = spoken((cues[1].start_ms, cues[1].end_ms, "mot"))
    aligned, _ = align(single, cues[:3], max_offset_ms=1500)
    assert [[c.index for c in run] for run in unheard_runs(aligned)] == [[0], [2]]
    everything = spoken(*((c.start_ms, c.end_ms, "mot") for c in cues))
    assert unheard_runs(align(everything, cues, max_offset_ms=1500)[0]) == []
