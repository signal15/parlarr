"""Cue cleaning (spec section 3, stage 6): music and lyrics, credits and junk, empty lines, SDH
sound tags and speaker labels.
"""

import re
from collections.abc import Sequence

from parlarr.core.models import CueFlag
from parlarr.pipeline.merge import PreparedLike
from parlarr.pipeline.segment import MUSIC_NOTES, compile_junk
from parlarr.settings.sections.processing import CleaningConfig

# [..], (..) and *..*; an asterisk tag starts with a letter and is not attached to a word on
# either side, so masked words ("m*rde", "f***") stay.
_SOUND_TAG = re.compile(r"\[[^\]\n]*\]|\([^)\n]*\)|(?<!\w)\*[^\W\d_][^*\n]*\*(?!\w)")
# "NAME:" or "- NAME:" at the start of a line; the name is checked for capitals separately.
_SPEAKER = re.compile(r"^(\s*-?\s*)([^\W\d_][^\W_]*(?:[ .'\-][^\W_]+)*)\s*:\s+")


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def is_music(text: str) -> bool:
    """True when every line is lyrics or a music cue: it starts or ends with a music note, or the
    text has music notes and no letters."""
    lines = _lines(text)
    if not lines:
        return False
    if not any(c.isalpha() for c in text):
        return any(c in MUSIC_NOTES for c in text)
    return all(line[0] in MUSIC_NOTES or line[-1] in MUSIC_NOTES for line in lines)


def _strip_speaker(line: str) -> str:
    match = _SPEAKER.match(line)
    if match and match.group(2).isupper():
        return match.group(1) + line[match.end() :]
    return line


def strip_sdh(text: str) -> str:
    """Remove [..], (..) and *..* sound tags and upper-case speaker labels ("NAME:"); keep
    dialogue. An asterisk tag starts with a letter and is not attached to a word ("*rires*" goes,
    "m*rde" and "f***" stay).

    Lines left empty (or holding only a dialogue dash) are removed.
    """
    out = []
    for line in text.splitlines():
        line = " ".join(_strip_speaker(_SOUND_TAG.sub(" ", line)).split())
        if line.strip("-\u2013\u2014 "):
            out.append(line)
    return "\n".join(out)


def clean_cues[C: PreparedLike](
    cues: Sequence[C], config: CleaningConfig, junk_patterns: Sequence[str]
) -> list[C]:
    """Strip SDH (flag ``sdh_stripped``), drop or flag music (``music``), drop credits/junk and
    cues left without letters. Indices stay as they are (no reindexing)."""
    junk = compile_junk(junk_patterns, ignore_music=True)
    out = []
    for cue in cues:
        text = "\n".join(_lines(cue.text))
        flags = list(cue.flags)
        if not config.keep_sdh:
            stripped = strip_sdh(text)
            if stripped != text:
                text = stripped
                flags.append(CueFlag.SDH_STRIPPED.value)
        if is_music(text):
            if not config.keep_music:
                continue
            flags.append(CueFlag.MUSIC.value)
        elif not any(c.isalpha() for c in text):
            continue
        # Music notes are judged by keep_music above, not by a junk pattern such as "♪".
        if config.drop_credits and junk(text):
            continue
        if text != cue.text or flags != list(cue.flags):
            cue = cue.model_copy(update={"text": text, "flags": list(dict.fromkeys(flags))})
        out.append(cue)
    return out
