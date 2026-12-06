"""Merge translated batches back onto the prepared cues (port of the prototype's ``merge.py``).

The inputs are typed structurally: ``pipeline.models.PreparedCue`` (PR-10) and
``translate.batch.TranslatedCue`` (PR-08) satisfy these protocols, and so does anything with the
same fields.
"""

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol, Self

from pydantic import ValidationError

from parlarr.core.models import Cue, CueFlag, LitPair


def _norm(text: str) -> str:
    """NFC text without whitespace, so re-tokenising or re-spacing is not a source fix."""
    return "".join(unicodedata.normalize("NFC", text).split())


class PreparedLike(Protocol):
    """A source cue ready for translation (``pipeline.models.PreparedCue``)."""

    @property
    def index(self) -> int: ...
    @property
    def start_ms(self) -> int: ...
    @property
    def end_ms(self) -> int: ...
    @property
    def text(self) -> str: ...
    @property
    def original_text(self) -> str | None: ...
    @property
    def whisper_text(self) -> str | None: ...
    @property
    def confidence(self) -> float | None: ...
    @property
    def flags(self) -> Sequence[str]: ...
    def model_copy(
        self, *, update: Mapping[str, Any] | None = None, deep: bool = False
    ) -> Self: ...


class TranslatedLike(Protocol):
    """One cue of a translation batch (``translate.batch.TranslatedCue``)."""

    @property
    def i(self) -> int: ...
    @property
    def tokens(self) -> Sequence[str]: ...
    @property
    def translit(self) -> Sequence[str] | None: ...
    @property
    def lit(self) -> Sequence[LitPair]: ...
    @property
    def natural(self) -> str: ...
    @property
    def notes(self) -> Sequence[str]: ...


def merge_batches(
    prepared: Sequence[PreparedLike], translated: Iterable[TranslatedLike], *, unspaced: bool
) -> tuple[list[Cue], list[int]]:
    """Attach timings, confidence, flags (plus ``source_fixed`` when the model fixed the source)
    and original/Whisper text to each translation; return the cues in prepared order and the
    indices still missing.

    The source is the tokens joined by a space ("" for scripts written without spaces). The model
    fixed the source when it left notes or when the source differs from the prepared text other
    than in whitespace; the prepared text is then kept as ``original_text``. A
    translation that cannot form a valid ``Cue`` (a gloss index outside the tokens, a
    transliteration of the wrong length) counts as missing so the batch protocol asks again.
    Translations for indices that are not prepared are ignored; a later translation of the same
    index replaces an earlier one.
    """
    by_index = {t.i: t for t in translated}
    cues: list[Cue] = []
    missing: list[int] = []
    for p in prepared:
        t = by_index.get(p.index)
        if t is None:
            missing.append(p.index)
            continue
        source = ("" if unspaced else " ").join(t.tokens)
        fixed = bool(t.notes) or _norm(source) != _norm(p.text)
        flags = list(p.flags)
        if fixed and CueFlag.SOURCE_FIXED not in flags:
            flags.append(CueFlag.SOURCE_FIXED.value)
        try:
            cue = Cue(
                index=p.index,
                start_ms=p.start_ms,
                end_ms=p.end_ms,
                source=source,
                tokens=list(t.tokens),
                translit=None if t.translit is None else list(t.translit),
                lit=list(t.lit),
                natural=t.natural,
                notes=list(t.notes),
                confidence=p.confidence,
                flags=flags,
                original_text=p.original_text
                if p.original_text is not None
                else (p.text if fixed else None),
                whisper_text=p.whisper_text,
            )
        except ValidationError:
            missing.append(p.index)
            continue
        cues.append(cue)
    return cues, missing
