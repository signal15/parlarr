"""Prompt templates: default rules, rendering (golden files) and template validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from parlarr.settings.sections.translation import TEMPLATE_VARIABLES, TranslationSettings
from parlarr.translate.batch import ContextCue, CueProblem, ReferenceLine, TranslitSpec
from parlarr.translate.prompts import (
    DEFAULT_SYSTEM,
    DEFAULT_USER,
    render,
    repair_message,
    template_values,
)
from tests.helpers import Golden
from tests.translate.helpers import batch


def test_default_system_prompt_encodes_the_prototype_rules() -> None:
    for rule in (
        "Fix only obvious errors",  # lesson 4
        '"original → fixed (reason)"',
        "one-to-many",  # lesson 6
        "many-to-one",
        "in source token order",
        'Every "token" index must point at an existing token',
        "Keep the tone, register, slang and swearing",
        "unless the request contains a reference block",
        "exactly one object per input cue",
        "Output only the JSON object",
    ):
        assert rule in DEFAULT_SYSTEM, rule
    for variable in ("title", "context_json", "reference_block", "translit_instructions"):
        assert f"${variable}" in DEFAULT_USER
    assert "$vocalized_instructions" in DEFAULT_USER and "$cues_json" in DEFAULT_USER


def test_template_values_cover_every_documented_variable() -> None:
    request = batch(2)
    assert sorted(template_values(request, request.cues, None)) == sorted(TEMPLATE_VARIABLES)


def test_default_prompts_render_for_a_plain_batch(golden: Golden) -> None:
    request = batch(3)
    values = template_values(request, request.cues, None)
    golden.check(render(DEFAULT_SYSTEM, values), "prompts/system_fr_en.txt")
    golden.check(render(DEFAULT_USER, values), "prompts/user_fr_en.txt")


def test_default_user_prompt_renders_context_reference_and_translit(golden: Golden) -> None:
    spec = TranslitSpec(
        scheme="ar-test", instructions="Use the invented test romanization.", want_vocalized=True
    )
    request = batch(
        2,
        language="ar",
        first=10,
        context=[ContextCue(i=9, text="سطر سابق مخترع", natural="An invented earlier line.")],
        translit=spec,
        title=None,
    )
    reference = [ReferenceLine(start_ms=1000, end_ms=2500, text="An invented native line.")]
    golden.check(
        render(DEFAULT_USER, template_values(request, request.cues, reference)),
        "prompts/user_ar_en_reference_translit.txt",
    )


def test_default_prompts_render_cleanly_without_a_title() -> None:
    """Issue #9: without a library title $title is empty and the "Title:" line is left out."""
    request = batch(3, title=None)
    values = template_values(request, request.cues, None)
    assert values["title"] == ""
    user = render(DEFAULT_USER, values)
    assert user.startswith("Previous cues (read-only context):\n")
    for text in (user, render(DEFAULT_SYSTEM, values)):
        assert "Title" not in text and "unknown title" not in text


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("Film: ${title}\n$cues_json", "[]"),  # the line only holds $title: left out
        ("$title\n$cues_json", "[]"),
        ("Cues of $title: $cue_count\n$cues_json", "Cues of : 0\n[]"),  # other values: kept
        # prose that names the title keeps its text, with the title empty
        (
            "Translate the dialogue of $title. Keep names.\n$cues_json",
            "Translate the dialogue of . Keep names.\n[]",
        ),
        ("Translate the dialogue of $title\n$cues_json", "Translate the dialogue of \n[]"),
        (
            "Translate $title faithfully: never censor a line.\n$cues_json",
            "Translate  faithfully: never censor a line.\n[]",
        ),
        ("Price: $$title\n$cues_json", "Price: $title\n[]"),  # a literal, not the placeholder
    ],
)
def test_custom_templates_keep_their_placeholders_without_a_title(
    template: str, expected: str
) -> None:
    values = template_values(batch(1, title=None), [], None)
    assert render(template, values) == expected.replace("[]", "[\n\n]")


def test_repair_message_lists_problems_and_only_failed_cues(golden: Golden) -> None:
    request = batch(5)
    failed = request.cues[3:]
    problems = [
        CueProblem(i=4, message="lit[2].token 7 is out of range (6 tokens)"),
        CueProblem(i=5, message="missing from the answer"),
    ]
    golden.check(repair_message(request, failed, problems, None), "prompts/repair_fr_en.txt")


def test_literal_dollar_renders_from_double_dollar() -> None:
    settings = TranslationSettings(system_template="Costs $$5 for $source_language_name.")
    request = batch(1)
    assert render(settings.system_template, template_values(request, request.cues, None)) == (
        "Costs $5 for French."
    )


@pytest.mark.parametrize(
    ("field", "template", "message"),
    [
        ("system_template", "Hello $nope", "unknown placeholder $nope"),
        ("system_template", "Costs $5", "write a literal dollar sign as $$"),
        ("user_template", "Translate: $title", "the template must contain $cues_json"),
        ("user_template", "$cues_json ${broken", "write a literal dollar sign as $$"),
    ],
)
def test_settings_reject_bad_templates(field: str, template: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message.replace("$", r"\$")):
        TranslationSettings.model_validate({field: template})
