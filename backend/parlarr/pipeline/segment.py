"""Whisper transcript -> subtitle-sized cues (port of the prototype's ``prep_whisper.py``).

Hallucination filtering follows spec section 1, lesson 5: Whisper's ``compression_ratio`` flags
whole 30-second windows, so dropping on it deletes real heated dialogue; exact back-to-back
repeats are collapsed instead, and segments without letters or with known credit junk go.
"""

import re
import unicodedata
from collections.abc import Callable, Sequence

from parlarr.core.models import SourceCue, Transcript, TranscriptSegment, Word
from parlarr.core.scripts import script_of
from parlarr.renderer.inline import UNSPACED_SCRIPTS
from parlarr.settings.sections.processing import HallucinationConfig, SegmentationConfig

# Final characters that end a sentence (Latin, CJK full-width, Arabic, Devanagari).
_SENTENCE_END = frozenset(".?!\u3002\uff1f\uff01\u061f\u0964")
_NEXT_CUE_GAP_MS = 50  # a stretched cue ends this long before the next one starts
MUSIC_NOTES = "♪♫♬♩"
# Text ending inside an asterisk sound description ("*bruit de"): an asterisk that starts with a
# letter and is not attached to a word, with no closing asterisk after it. Asterisks inside a
# masked word ("m*rde") neither open nor close one.
_OPEN_ASTERISK_TAG = re.compile(r"(?<!\w)\*[^\W\d_](?:[^*\n]|\*(?=\w))*\Z")
# An open description holds its cue together for at most this long past max_duration_ms, and
# for at most this many times max_chars_per_line * max_lines characters (word timings may be
# zero-length or go backwards, so the time limit alone does not end a cue).
OPEN_TAG_EXTRA_MS = 30_000
OPEN_TAG_MAX_CHARS_FACTOR = 4
_NO_MUSIC = str.maketrans("", "", MUSIC_NOTES)


def _has_letter(text: str) -> bool:
    return any(c.isalpha() for c in text)


def compile_junk(patterns: Sequence[str], *, ignore_music: bool = False) -> Callable[[str], bool]:
    """A test for text matching any of ``patterns`` (each compiled on its own, case-insensitive,
    so inline flags, group names and backreferences behave as validated).

    With ``ignore_music`` the music notes are removed first, so a pattern such as "♪" never
    matches and music is left to ``keep_music``.
    """
    compiled = [re.compile(p, re.IGNORECASE) for p in patterns]

    def is_junk(text: str) -> bool:
        if ignore_music:
            text = text.translate(_NO_MUSIC)
        return any(p.search(text) for p in compiled)

    return is_junk


def filter_segments(
    segments: Sequence[TranscriptSegment],
    config: HallucinationConfig,
    *,
    keep_music: bool = False,
) -> list[TranscriptSegment]:
    """Drop segments with no letters, junk_patterns matches, or no_speech_prob above the limit
    together with avg_logprob below it; collapse exact back-to-back repeats.

    Never drops on compression_ratio (lesson 5). ``keep_music`` is ``cleaning.keep_music``: when
    set, music notes do not count towards junk matches, so lyrics reach ``clean_cues``, which
    flags them as music.
    """
    junk = compile_junk(config.junk_patterns, ignore_music=keep_music)
    kept = []
    previous: str | None = None
    for segment in segments:
        text = segment.text.strip()
        repeat = config.collapse_repeats and text == previous
        # Like the prototype, compare with the previous segment even when that one was dropped.
        previous = text
        if repeat or not _has_letter(text) or junk(text):
            continue
        if (
            segment.no_speech_prob is not None
            and segment.avg_logprob is not None
            and segment.no_speech_prob > config.no_speech_prob
            and segment.avg_logprob < config.avg_logprob
        ):
            continue
        kept.append(segment)
    return kept


def _unspaced(char: str) -> bool:
    """A letter of a script written without spaces, or full-width punctuation."""
    script = script_of(char)
    if script is None:
        return unicodedata.east_asian_width(char) in ("W", "F")
    return script in UNSPACED_SCRIPTS


def _join(words: Sequence[Word], spaced: bool) -> str:
    """Join Whisper words. When the words carry their own leading spaces (``spaced``: Whisper's
    tokeniser, as in the prototype) they are concatenated as they are; otherwise (APIs that
    return bare words) they get a space, except between two characters of an unspaced script.
    """
    if spaced:
        return "".join(w.text for w in words).strip()
    text = ""
    for word in words:
        if text and not (_unspaced(text[-1]) and _unspaced(word.text[0])):
            text += " "
        text += word.text
    return text.strip()


def segment_transcript(
    transcript: Transcript,
    seg: SegmentationConfig,
    hall: HallucinationConfig,
    *,
    keep_music: bool = False,
) -> list[SourceCue]:
    """Words -> cues: break on a gap over gap_split_ms, more than max_chars_per_line * max_lines
    characters, a duration over max_duration_ms, or a sentence end after sentence_end_min_chars;
    stretch short cues to min_duration_ms without reaching the next cue (less 50 ms).

    No break happens while an asterisk sound description is open (a word starting with "*" and a
    letter opens one, a word ending with "*" closes it; masked words such as "m*rde" do neither),
    so ``clean.strip_sdh`` sees the whole description in one cue. A stray asterisk holds a cue
    open for at most OPEN_TAG_EXTRA_MS past max_duration_ms and at most
    OPEN_TAG_MAX_CHARS_FACTOR times the cue character limit.

    A segment without word timings counts as one word spanning the segment. ``keep_music`` is
    passed to ``filter_segments``.
    """
    words: list[Word] = []
    for segment in filter_segments(transcript.segments, hall, keep_music=keep_music):
        if segment.words:
            words += [w for w in segment.words if w.text.strip()]
        else:
            words.append(Word(start_ms=segment.start_ms, end_ms=segment.end_ms, text=segment.text))
    spaced = any(w.text[:1].isspace() for w in words)
    max_chars = seg.max_chars_per_line * seg.max_lines
    groups: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        if current:
            text = _join(current, spaced)
            duration = word.end_ms - current[0].start_ms
            if _OPEN_ASTERISK_TAG.search(text):
                split = (
                    duration > seg.max_duration_ms + OPEN_TAG_EXTRA_MS
                    or len(_join([*current, word], spaced)) > max_chars * OPEN_TAG_MAX_CHARS_FACTOR
                )
            else:
                split = (
                    word.start_ms - current[-1].end_ms > seg.gap_split_ms
                    or len(_join([*current, word], spaced)) > max_chars
                    or duration > seg.max_duration_ms
                    or (text[-1] in _SENTENCE_END and len(text) > seg.sentence_end_min_chars)
                )
            if split:
                groups.append(current)
                current = []
        current.append(word)
    if current:
        groups.append(current)

    cues = []
    for k, group in enumerate(groups):
        start, end = group[0].start_ms, group[-1].end_ms
        following = groups[k + 1][0].start_ms if k + 1 < len(groups) else end + seg.min_duration_ms
        end = min(max(end, start + seg.min_duration_ms), max(following - _NEXT_CUE_GAP_MS, end))
        cues.append(
            SourceCue(
                index=k, start_ms=start, end_ms=max(end, start + 1), text=_join(group, spaced)
            )
        )
    return cues


def batch_ranges(count: int, size: int) -> list[tuple[int, int]]:
    """Consecutive inclusive index ranges of at most ``size`` items."""
    if size < 1:
        raise ValueError("batch size must be at least 1")
    return [(start, min(start + size, count) - 1) for start in range(0, count, size)]
