"""Track-quality gate (spec section 4 and lesson 1: subtitle tracks lie).

Every subtitle track and sidecar gets a ``TrackVerdict`` with readable reasons: forced flag,
title keywords, cue count against the most complete other track, content in another language,
image tracks that need OCR, and bilingual tracks that are usable after splitting.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from parlarr.core.languages import Language, get_language, language_names
from parlarr.core.models import SourceCue
from parlarr.core.scripts import Script, script_of
from parlarr.settings.sections.sources import QualityGateConfig
from parlarr.sources.bilingual import split_bilingual
from parlarr.sources.langid import language_share, most_common_language, require_language
from parlarr.sources.models import (
    ProbeResult,
    SidecarFormat,
    TrackKind,
    TrackRef,
    TrackVerdict,
    VerdictCode,
    VerdictReason,
)
from parlarr.sources.sidecars import name_tags

_INFORMATIONAL = frozenset(
    {VerdictCode.LANGUAGE_UNTAGGED, VerdictCode.BILINGUAL_SPLIT, VerdictCode.HEARING_IMPAIRED}
)
_CODEC_NAMES = {
    "subrip": "SubRip",
    "srt": "SubRip",
    "ass": "ASS",
    "ssa": "SSA",
    "webvtt": "WebVTT",
    "mov_text": "MP4 text",
    "hdmv_pgs_subtitle": "PGS",
    "dvd_subtitle": "VobSub",
    "dvb_subtitle": "DVB",
}
_FORMAT_NAMES = {
    SidecarFormat.SRT: "SubRip",
    SidecarFormat.ASS: "ASS",
    SidecarFormat.SSA: "SSA",
    SidecarFormat.VTT: "WebVTT",
    SidecarFormat.SUB: "MicroDVD",
    SidecarFormat.IDX: "VobSub",
    SidecarFormat.SUP: "PGS",
}


@dataclass(frozen=True, slots=True)
class _Track:
    ref: TrackRef
    sidecar: bool
    name: str  # "Embedded #3" or the sidecar file name after the video's base name
    format: str  # "SubRip", "PGS", ...
    language: str | None
    title: str  # what title keywords are matched against
    forced: bool
    hearing_impaired: bool
    is_text: bool
    is_image: bool
    hint: int | None


def _tracks(probe: ProbeResult) -> list[_Track]:
    video = Path(probe.video_path)
    out = [
        _Track(
            TrackRef(origin="embedded", stream_index=t.index),
            False,
            f"Embedded #{t.index}",
            _CODEC_NAMES.get(t.codec, t.codec),
            t.language,
            t.title or "",
            t.forced,
            t.hearing_impaired,
            t.is_text,
            t.is_image,
            t.cue_count_hint,
        )
        for t in probe.tracks
        if t.kind is TrackKind.SUBTITLE
    ]
    for s in probe.sidecars:
        if s.format is SidecarFormat.SUB and s.is_image:
            continue  # the .idx of the VobSub pair stands for both files
        path = Path(s.path)
        fmt = "VobSub" if s.format is SidecarFormat.SUB and s.is_image else _FORMAT_NAMES[s.format]
        out.append(
            _Track(
                TrackRef(origin="sidecar", path=s.path),
                True,
                path.name[len(video.stem) + 1 :] if path.name.startswith(video.stem) else path.name,
                fmt,
                s.language,
                " ".join(name_tags(video, path)),
                s.forced,
                s.hearing_impaired,
                s.is_text,
                s.is_image,
                None,
            )
        )
    return out


def _language_name(code: str | None) -> str:
    language = get_language(code) if code else None
    return language.name if language else (code or "an unknown language")


def _label(track: _Track) -> str:
    flags = [f for f, on in (("forced", track.forced), ("SDH", track.hearing_impaired)) if on]
    language = _language_name(track.language) if track.language else "Unknown language"
    suffix = f" ({', '.join(flags)})" if flags else ""
    prefix = f"Sidecar · {track.name}" if track.sidecar else track.name
    return f"{prefix} · {track.format} · {language}{suffix}"


# Scripts written without spaces between words: a name in one needs no word boundary there
# ("日本語字幕", "ซับไทย").
_S = Script
_UNSPACED = frozenset({_S.HAN, _S.HIRAGANA, _S.KATAKANA, _S.THAI, _S.LAO, _S.KHMER, _S.MYANMAR})


# Hearing-impaired title tags (see probe.py): "HI" is never read as the Hindi code.
_HEARING_IMPAIRED_TAGS = frozenset({"sdh", "cc", "hi"})
# Separators between the items of a language list in a title ("JA / FR", "jpn+fre", "(FRA)").
_LIST_ITEM = re.compile(r"[^/&+,|()\[\]-]+")


def _in_region_position(title: str, start: int, previous: str | None) -> bool:
    """Whether a 2-letter item starting at ``start`` (its leading spaces included) is a region
    qualifier, not a language: "English (UK)", "English [ID]", "English - UK", "fr-CA".
    Many ISO 3166 regions are also ISO 639-1 codes (uk, ca, id, ar, be). A bracket after
    another item always opens a qualifier. A dash does when it joins two items with no space
    on either side (a BCP 47 tag: "fr-CA", so "EN-FR" names no French) or when the
    item before it is a word longer than a code ("English - UK"); between two codes with
    spaces it separates a language list ("EN - FR", "English (US) - FR")."""
    if previous is None:
        return False
    opener = title[start - 1]
    if opener in "([":
        return True
    if opener != "-":
        return False
    unspaced = not title[start].isspace() and not title[start - 2].isspace()
    return unspaced or len(previous) > 3


def _names_language(language: Language) -> Callable[[str], bool]:
    """Whether a title names the language (issue #175). An English or native name (or another
    name of the table) counts as a whole word, so "French" matches "Japanese & French" but not
    "Frenchmen". An ISO 639 code is often an ordinary word ("no", "is", "per") or the HI tag,
    so a code counts only as an item of a language list, alone between separators or the ends
    of the title, and then only when written in upper case ("JA / FR", "Japonais (FRA)") or when
    every other item is a language too ("jpn+fre"): "English (he/him)" and "No subtitles"
    name neither Hebrew nor Norwegian. A 2-letter code in the region position ("English (UK)",
    "fr-CA", see ``_in_region_position``) never counts."""

    def edge(char: str, boundary: str) -> str:
        return "" if script_of(char) in _UNSPACED else boundary

    full = {language.name.casefold(), language.native_name.casefold()}
    keys = language_names(language)
    codes = {k for k in keys if len(k) <= 3 and k.isascii() and k not in full}
    names = re.compile(
        "|".join(
            edge(name[0], r"(?<!\w)") + re.escape(name) + edge(name[-1], r"(?!\w)")
            for name in keys
            if name not in codes
        )
    )
    codes -= _HEARING_IMPAIRED_TAGS

    def names_it(title: str) -> bool:
        if names.search(title.casefold()):
            return True
        matches = [m for m in _LIST_ITEM.finditer(title) if m.group().strip()]
        items = [m.group().strip() for m in matches]
        return any(
            item.casefold() in codes
            and not (
                len(item) == 2
                and _in_region_position(title, m.start(), items[i - 1] if i else None)
            )
            and (item.isupper() or all(get_language(o) for j, o in enumerate(items) if j != i))
            for i, (m, item) in enumerate(zip(matches, items, strict=True))
        )

    return names_it


def _keyword(title: str, keywords: Sequence[str]) -> str | None:
    for keyword in keywords:
        if keyword.strip() and re.search(
            rf"(?<!\w){re.escape(keyword.strip())}(?!\w)", title, re.I
        ):
            return keyword.strip()
    return None


def evaluate(
    probe: ProbeResult,
    language: str,
    cues_by_ref: Mapping[str, Sequence[SourceCue]] | None,
    config: QualityGateConfig,
    *,
    bilingual_split: bool,
    ocr_available: bool,
    read_errors: Mapping[str, str] | None = None,
) -> list[TrackVerdict]:
    """Quality gate for every subtitle track and sidecar. cues_by_ref=None: metadata-only
    (forced flag, titles, cue_count_hint) as used by library probe jobs. Reference count = most
    cues among other non-forced text tracks.

    ``read_errors`` maps a ``TrackRef.key()`` to the error that stopped its cues being read
    (verdict ``unreadable``). A text track missing from ``cues_by_ref`` is judged on metadata.
    """
    target = require_language(language)
    names_target = _names_language(target)
    tracks = _tracks(probe)
    cues_by_ref = cues_by_ref or {}
    read_errors = read_errors or {}
    counts = {
        t.ref.key(): len(cues_by_ref[t.ref.key()]) if t.ref.key() in cues_by_ref else t.hint
        for t in tracks
    }

    def judge(track: _Track) -> TrackVerdict:
        key = track.ref.key()
        reasons: list[VerdictReason] = []

        def add(code: VerdictCode, message: str, **params: str | int | float) -> None:
            reasons.append(VerdictReason(code=code, message=message, params=params))

        where = "file name" if track.sidecar else "file"
        if track.forced and config.reject_forced:
            add(VerdictCode.FORCED_FLAG, f"Marked as forced in the {where}")
        if keyword := _keyword(track.title, config.reject_title_keywords):
            what = "File name" if track.sidecar else "Title"
            add(VerdictCode.TITLE_KEYWORD, f'{what} contains "{keyword}"', keyword=keyword)
        if track.hearing_impaired:
            add(VerdictCode.HEARING_IMPAIRED, "Subtitles for the deaf and hard of hearing (SDH)")
        if track.is_image:
            add(VerdictCode.IMAGE_NEEDS_OCR, f"Image-based subtitles ({track.format}) need OCR")
            if not ocr_available:
                add(
                    VerdictCode.OCR_UNAVAILABLE,
                    f"OCR for {target.name} is off or tesseract and its {target.name} data are "
                    "not installed",
                )
        if track.language is None:
            add(VerdictCode.LANGUAGE_UNTAGGED, "No language tag; judged by its content")

        cues = cues_by_ref.get(key)
        count, share, bilingual = counts[key], None, False
        verified = False  # the content itself was checked
        if key in read_errors:
            add(
                VerdictCode.UNREADABLE,
                f"Could not be read: {read_errors[key]}",
                error=read_errors[key],
            )
        elif track.is_text and cues is not None:
            if not cues:
                add(VerdictCode.EMPTY, "Contains no text cues")
            else:
                if bilingual_split and (split := split_bilingual(cues, target.code)) is not None:
                    cues, count, bilingual = split, len(split), True
                    add(
                        VerdictCode.BILINGUAL_SPLIT,
                        f"Bilingual track: only its {target.name} lines are used",
                    )
                share = round(language_share(cues, target.code), 3)
                verified = share >= config.min_language_share
                if not verified:
                    detected = most_common_language(c.text for c in cues) or track.language or "und"
                    lead = (
                        f"Mostly {_language_name(detected)}: only"
                        if detected != target.code
                        else "Only"
                    )
                    add(
                        VerdictCode.WRONG_LANGUAGE,
                        f"{lead} {share:.0%} of cues look {target.name} "
                        f"(at least {config.min_language_share:.0%} needed)",
                        share=share,
                        threshold=config.min_language_share,
                        detected=detected,
                    )
        elif track.language not in (None, target.code):
            if bilingual_split and names_target(track.title):
                bilingual = True
                add(
                    VerdictCode.BILINGUAL_SPLIT,
                    f"Bilingual track: only its {target.name} lines are used",
                )
            else:
                add(
                    VerdictCode.WRONG_LANGUAGE,
                    f"Tagged {_language_name(track.language)}, not {target.name}",
                    threshold=config.min_language_share,
                    detected=track.language or "und",
                )

        reference = max(
            (
                n
                for t in tracks
                if t is not track
                and t.is_text
                and not t.forced
                and (n := counts[t.ref.key()]) is not None
            ),
            default=None,
        )
        content_failed = any(r.code in (VerdictCode.EMPTY, VerdictCode.UNREADABLE) for r in reasons)
        if track.is_text and count is not None and not content_failed:
            if count < config.min_cues:
                add(
                    VerdictCode.TOO_FEW_CUES,
                    f"Only {count} cues (at least {config.min_cues} needed)",
                    cues=count,
                    threshold=config.min_cues,
                )
            if reference and count / reference < config.min_cue_ratio:
                ratio = round(count / reference, 3)
                add(
                    VerdictCode.LOW_CUE_RATIO,
                    f"Only {count} cues against {reference} in the most complete other track "
                    f"({ratio:.0%}, below {config.min_cue_ratio:.0%}): probably forced or partial",
                    cues=count,
                    referenceCues=reference,
                    ratio=ratio,
                    threshold=config.min_cue_ratio,
                )

        rejected = any(r.code not in _INFORMATIONAL for r in reasons)
        # An untagged track is accepted only once its content has passed.
        accepted = track.is_text and not rejected and (track.language is not None or verified)
        ocr_only = {r.code for r in reasons} <= {
            VerdictCode.IMAGE_NEEDS_OCR,
            VerdictCode.HEARING_IMPAIRED,
        }
        usable = (
            "text"
            if accepted
            else "ocr"
            if track.is_image and ocr_available and track.language == target.code and ocr_only
            else "none"
        )
        return TrackVerdict(
            ref=track.ref,
            language=target.code,
            accepted=accepted,
            usable_as=usable,
            reasons=reasons,
            cue_count=count,
            reference_cue_count=reference,
            language_share=share,
            bilingual=bilingual,
            label=_label(track),
        )

    return [judge(track) for track in tracks]
