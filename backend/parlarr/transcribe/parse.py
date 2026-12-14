"""OpenAI ``verbose_json`` transcription responses -> ``Transcript``.

Word texts keep the leading space Whisper puts before each word (the prototype's convention):
``"".join(w.text for w in words).strip()`` rebuilds the line for spaced and unspaced scripts.
"""

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import Any

from parlarr.core.languages import get_language
from parlarr.core.models import Transcript, TranscriptSegment, Word
from parlarr.core.scripts import Script, dominant_script
from parlarr.transcribe.base import TranscriptionError

MAX_WORD_MS = 2_000  # about ten syllables; a word timed longer ran into the silence before it

# Scripts written without spaces: their tokens are words of their own and are never merged.
_UNSPACED = frozenset(
    {
        Script.HAN,
        Script.HIRAGANA,
        Script.KATAKANA,
        Script.THAI,
        Script.LAO,
        Script.KHMER,
        Script.MYANMAR,
    }
)


def _finite(value: Any) -> float:
    """float(value), refusing inf and nan (response.json() accepts Infinity and 1e400) and
    integers too large for a float (json.loads keeps a 400-digit literal as an int)."""
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError("number out of range") from exc
    if not math.isfinite(number):
        raise ValueError("non-finite number")
    return number


def _ms(seconds: Any, offset_ms: int) -> int:
    return max(0, round(_finite(seconds) * 1000)) + offset_ms


def _unit(value: Any) -> float | None:
    return None if value is None else min(1.0, max(0.0, _finite(value)))


def _float(value: Any) -> float | None:
    return None if value is None else _finite(value)


def _mapping(raw: Any) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError("segment or word is not an object")
    return raw


def _word(raw: Any, offset_ms: int) -> Word | None:
    raw = _mapping(raw)
    text = str(raw.get("word", raw.get("text", "")))
    if not text.strip():
        return None
    start = _ms(raw["start"], offset_ms)
    return Word(
        start_ms=start,
        end_ms=max(start, _ms(raw["end"], offset_ms)),
        text=text,
        probability=_unit(raw.get("probability")),
    )


def _merge_tokens(words: Sequence[Word]) -> list[Word]:
    """whisper.cpp reports tokens (" Mar", "got", ","): a token without a leading space joins
    the previous word. Punctuation always does; in unspaced scripts every other token is a word
    of its own."""
    merged: list[Word] = []
    for word in words:
        if merged and not word.text[0].isspace():
            prev = merged[-1]
            script = dominant_script(word.text)
            if script is None or (
                script not in _UNSPACED and dominant_script(prev.text) not in _UNSPACED
            ):
                probs = [p for p in (prev.probability, word.probability) if p is not None]
                merged[-1] = Word(
                    start_ms=prev.start_ms,
                    end_ms=max(prev.end_ms, word.end_ms),
                    text=prev.text + word.text,
                    probability=min(probs) if probs else None,
                )
                continue
        merged.append(word)
    return merged


def _restore_spaces(text: str, words: Sequence[Word]) -> list[Word]:
    """Restore spaces and punctuation around OpenAI's bare top-level words from the segment
    text. Keep opening marks with the following word, including internal spaces like " « bonjour".
    The last word takes any remaining punctuation, e.g. a French " ?"."""
    out: list[Word] = []
    pos = 0
    for n, word in enumerate(words):
        bare = word.text.strip()
        i = text.find(bare, pos)
        if i < 0:
            out.append(word.model_copy(update={"text": " " + bare}))
            continue
        start = i
        while start > pos and not text[start - 1].isalnum():
            start -= 1
        if start > pos:
            # The word list skipped some text. Leave its trailing punctuation behind too.
            while start < i and not text[start].isspace():
                start += 1
        end = i + len(bare)
        while end < len(text) and not text[end].isspace() and not text[end].isalnum():
            end += 1
        if n == len(words) - 1 and not any(c.isalnum() for c in text[end:]):
            end = len(text)
        lead = " " if start == 0 or text[start].isspace() else ""
        out.append(word.model_copy(update={"text": lead + text[start:end].strip()}))
        pos = end
    return out


def parse_verbose_json(data: Mapping[str, Any], *, offset_ms: int = 0) -> Transcript:
    """OpenAI verbose_json: words nested in segments (whisper.cpp, speaches) or top-level
    (OpenAI) are both accepted and assigned to segments by time; seconds -> ms; language name
    or code -> get_language().code. No word lasts longer than MAX_WORD_MS: a longer word keeps
    its end and starts MAX_WORD_MS before it (its start had run into the silence before it)."""
    raw_segments = data.get("segments")
    if not isinstance(raw_segments, list):
        raise TranscriptionError(
            "the server answered without segments; it must support response_format=verbose_json",
            code="unsupported_response",
        )
    try:
        segments: list[TranscriptSegment] = []
        for raw in sorted(map(_mapping, raw_segments), key=lambda s: _finite(s["start"])):
            start = _ms(raw["start"], offset_ms)
            nested = (_word(w, offset_ms) for w in raw.get("words") or [])
            segments.append(
                TranscriptSegment(
                    start_ms=start,
                    end_ms=max(start, _ms(raw["end"], offset_ms)),
                    text=str(raw.get("text", "")).strip(),
                    words=[w for w in nested if w is not None],
                    avg_logprob=_float(raw.get("avg_logprob")),
                    no_speech_prob=_unit(raw.get("no_speech_prob")),
                    compression_ratio=_float(raw.get("compression_ratio")),
                )
            )
        # speaches sends words both nested and at the top level: nested ones win.
        raw_top = [] if any(s.words for s in segments) else data.get("words") or []
        top = [w for w in (_word(r, offset_ms) for r in raw_top) if w is not None]
        if top and not segments:
            text = str(data.get("text", "")).strip()
            segments.append(
                TranscriptSegment(start_ms=top[0].start_ms, end_ms=top[-1].end_ms, text=text)
            )
        if top:
            starts = [s.start_ms for s in segments]
            for word in top:
                segments[max(0, bisect.bisect_right(starts, word.start_ms) - 1)].words.append(word)
            for seg in segments:
                seg.words = _restore_spaces(seg.text, seg.words)
        for seg in segments:
            seg.words = [
                w.model_copy(update={"start_ms": max(w.start_ms, w.end_ms - MAX_WORD_MS)})
                for w in _merge_tokens(seg.words)
            ]
        duration = data.get("duration")
        duration_ms = _ms(duration, 0) if duration is not None else None
        language = data.get("language")
    except (KeyError, TypeError, ValueError) as exc:
        raise TranscriptionError(
            f"malformed verbose_json response ({type(exc).__name__})", code="unsupported_response"
        ) from exc
    found = get_language(language) if isinstance(language, str) and language else None
    return Transcript(
        language=found.code if found else None,
        duration_ms=duration_ms,
        segments=segments,
    )
