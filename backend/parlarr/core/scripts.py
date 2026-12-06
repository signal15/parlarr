"""Writing-system detection for subtitle text.

Scripts are derived from Unicode character names (stdlib ``unicodedata``), so the table stays
small and follows the Unicode version Python ships. Only letters and combining marks carry a
script; spaces, digits, punctuation, symbols and modifier letters are script-neutral (``None``).
"""

import unicodedata
from collections import Counter
from enum import StrEnum
from functools import lru_cache


class Script(StrEnum):
    LATIN = "Latin"
    CYRILLIC = "Cyrillic"
    GREEK = "Greek"
    ARABIC = "Arabic"
    HEBREW = "Hebrew"
    HAN = "Han"
    HIRAGANA = "Hiragana"
    KATAKANA = "Katakana"
    HANGUL = "Hangul"
    THAI = "Thai"
    LAO = "Lao"
    KHMER = "Khmer"
    MYANMAR = "Myanmar"
    DEVANAGARI = "Devanagari"
    BENGALI = "Bengali"
    GURMUKHI = "Gurmukhi"
    GUJARATI = "Gujarati"
    ORIYA = "Oriya"
    TAMIL = "Tamil"
    TELUGU = "Telugu"
    KANNADA = "Kannada"
    MALAYALAM = "Malayalam"
    SINHALA = "Sinhala"
    GEORGIAN = "Georgian"
    ARMENIAN = "Armenian"
    ETHIOPIC = "Ethiopic"
    OTHER = "Other"


# First word of the Unicode character name -> script. Names not listed here belong to a letter
# of some other script (OTHER) or, for marks, inherit the script of the preceding letter.
_NAME_PREFIX: dict[str, Script] = {
    "CJK": Script.HAN,
    "IDEOGRAPHIC": Script.HAN,  # 々 and 〆 are Han letters
    "KATAKANA-HIRAGANA": Script.KATAKANA,  # ー, the prolonged sound mark
    **{s.name: s for s in Script if s is not Script.OTHER and s is not Script.HAN},
}
_RTL = frozenset({Script.ARABIC, Script.HEBREW})


@lru_cache(maxsize=8192)
def script_of(char: str) -> Script | None:
    """Return the script of one character, or ``None`` for script-neutral characters."""
    if len(char) != 1:
        raise ValueError("script_of expects exactly one character")
    kind = unicodedata.category(char)[0]
    if kind not in "LM":
        return None
    words = unicodedata.name(char, "").split()
    if words and words[0] in ("FULLWIDTH", "HALFWIDTH"):
        words = words[1:]
    if words and words[0] == "MODIFIER":  # U+02BB, U+02BC, U+02C8: shared by many scripts
        return None
    script = _NAME_PREFIX.get(words[0]) if words else None
    if script is None:
        return Script.OTHER if kind == "L" else None
    return script


def dominant_script(text: str) -> Script | None:
    """The script with the most letters in ``text`` (first seen wins a tie); ``None`` if none."""
    counts = Counter(s for s in map(script_of, text) if s is not None)
    return counts.most_common(1)[0][0] if counts else None


def split_by_script(line: str) -> list[tuple[Script, str]]:
    """Split ``line`` into runs of one script each; joining the run texts gives ``line`` back.

    Neutral characters between two runs stay with the earlier run up to and including the last
    line break (or, without one, the last whitespace); what follows, such as an opening quote or
    a dialogue dash, starts the next run.
    Japanese text alternates Han and kana runs: callers that want Japanese take all three.
    A line without letters is one ``OTHER`` run.
    """
    runs: list[tuple[Script, str]] = []
    current: Script | None = None
    text = ""  # current run up to its last letter
    tail = ""  # neutral characters since that letter
    for char in line:
        script = script_of(char)
        if script is None:
            tail += char
        elif script == current or current is None:
            text, tail, current = text + tail + char, "", script
        else:
            # Break after the last line break, else after the last whitespace, else at the letter.
            cut = tail.rfind("\n") + 1 or 1 + max(
                (i for i, c in enumerate(tail) if c.isspace()), default=len(tail) - 1
            )
            runs.append((current, text + tail[:cut]))
            text, tail, current = tail[cut:] + char, "", script
    if current is None:
        return [(Script.OTHER, line)] if line else []
    runs.append((current, text + tail))
    return runs


def is_rtl(script: Script) -> bool:
    """True for right-to-left scripts."""
    return script in _RTL


def needs_transliteration(script: Script) -> bool:
    """True for scripts a learner needs romanised on line B (everything but Latin)."""
    return script not in (Script.LATIN, Script.OTHER)
