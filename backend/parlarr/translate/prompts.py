"""Prompt templates (stdlib ``string.Template``) and the values they are rendered with
(docs/design/02-contracts.md section 4.5). The editable defaults live in the settings section
(section modules may not import ``translate``) and are re-exported here."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from string import Template
from typing import TYPE_CHECKING

from parlarr.core.languages import get_language
from parlarr.settings.sections.translation import DEFAULT_SYSTEM_TEMPLATE, DEFAULT_USER_TEMPLATE
from parlarr.translate.schema import TRANSLATION_SCHEMA

if TYPE_CHECKING:
    from parlarr.translate.batch import BatchRequest, CueProblem, ReferenceLine, TranslateCueInput

DEFAULT_SYSTEM = DEFAULT_SYSTEM_TEMPLATE
DEFAULT_USER = DEFAULT_USER_TEMPLATE

# Internal and not user-editable: re-requests only the cues whose answers failed validation.
REPAIR_TEMPLATE = """\
Your previous answer had these problems:
$problems

Translate only these $cue_count cues again, following every rule:
$cues_json
$reference_block
$translit_instructions
$vocalized_instructions
"""

NO_TRANSLIT = "Set `translit` to null."
NO_VOCALIZED = "Set `vocalized` to null."
FILL_TRANSLIT = "Fill `translit` with one entry per token."
FILL_VOCALIZED = (
    "Fill `vocalized` with one entry per token: the token written with its full vowel marks."
)
REFERENCE_HEADER = (
    "Reference: existing native-language subtitles that overlap these cues. You may consult "
    "them for the natural line; the gloss must still follow the source words."
)


# A line that holds only ``$title``, optionally after a label such as the default "Title:".
_TITLE_LINE = re.compile(r"[ \t]*(?:[^$:\n]*:[ \t]*)?\$(?:title|\{title\})[ \t]*\r?\n?")


def render(template: str, values: Mapping[str, str]) -> str:
    """Fill ``template``. Without a title, a line that holds only ``$title`` and an optional
    label (the default "Title: $title") is left out, so the prompt has no label without a value.
    Every other line keeps its text, with ``$title`` empty."""
    if not values.get("title"):
        lines = template.splitlines(keepends=True)
        template = "".join(t for t in lines if not _TITLE_LINE.fullmatch(t))
    return Template(template).substitute(values)


def language_name(code: str) -> str:
    language = get_language(code)
    return language.name if language else code


def cues_json(cues: Sequence[TranslateCueInput]) -> str:
    """One ``{"i": n, "text": "..."}`` object per line inside a JSON array."""
    lines = (json.dumps({"i": c.i, "text": c.text}, ensure_ascii=False) for c in cues)
    return "[\n" + ",\n".join(lines) + "\n]"


def reference_block(reference: Sequence[ReferenceLine] | None) -> str:
    if not reference:
        return ""
    lines = [{"start_ms": r.start_ms, "end_ms": r.end_ms, "text": r.text} for r in reference]
    return f"\n{REFERENCE_HEADER}\n{json.dumps(lines, ensure_ascii=False)}\n"


def template_values(
    request: BatchRequest,
    cues: Sequence[TranslateCueInput],
    reference: Sequence[ReferenceLine] | None,
) -> dict[str, str]:
    """Values of every template variable for ``cues`` of ``request``. ``reference`` is passed
    separately: the translator sends it only in reference mode."""
    spec = request.translit
    context = [{"i": c.i, "text": c.text, "natural": c.natural} for c in request.context]
    return {
        "source_language": request.source_language,
        "source_language_name": language_name(request.source_language),
        "target_language": request.target_language,
        "target_language_name": language_name(request.target_language),
        "title": request.title or "",  # the library title or nothing, never the file name
        "cue_count": str(len(cues)),
        "cues_json": cues_json(cues),
        "context_json": json.dumps(context, ensure_ascii=False),
        "translit_instructions": (
            " ".join(filter(None, [spec.instructions.strip(), FILL_TRANSLIT]))
            if spec
            else NO_TRANSLIT
        ),
        "vocalized_instructions": FILL_VOCALIZED if spec and spec.want_vocalized else NO_VOCALIZED,
        "reference_block": reference_block(reference),
        "schema_json": json.dumps(TRANSLATION_SCHEMA),
    }


def repair_message(
    request: BatchRequest,
    cues: Sequence[TranslateCueInput],
    problems: Sequence[CueProblem],
    reference: Sequence[ReferenceLine] | None,
) -> str:
    values = template_values(request, cues, reference)
    values["problems"] = "\n".join(f"- cue {p.i}: {p.message}" for p in problems)
    return render(REPAIR_TEMPLATE, values)
