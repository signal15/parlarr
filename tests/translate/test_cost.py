"""Price lookup, token heuristics and cost estimates (spec section 1 lesson 10)."""

from __future__ import annotations

import math

import pytest

from parlarr.settings.sections.translation import ModelPrice, ModelRef, TranslationSettings
from parlarr.translate.base import TokenUsage
from parlarr.translate.cost import (
    cost_microusd,
    estimate_cue_count,
    estimate_remaining_microusd,
    estimate_tokens,
    estimate_translation,
    find_price,
)

SONNET_PATTERN = ModelPrice(
    provider="anthropic", model="claude-sonnet-*", input_per_mtok_usd=2.0, output_per_mtok_usd=10.0
)


def price(model: str, provider: str = "anthropic", **rates: float) -> ModelPrice:
    values = {"input_per_mtok_usd": 1.0, "output_per_mtok_usd": 1.0} | rates
    return ModelPrice(provider=provider, model=model, **values)


def settings_with(*prices: ModelPrice, **fields: object) -> TranslationSettings:
    return TranslationSettings.model_validate({"price_table": list(prices), **fields})


def test_lesson10_estimate_uses_price_table() -> None:
    """A 1,400-cue film on a Sonnet-class model, priced from a pattern entry, follows the
    formula documented in parlarr/translate/cost.py."""
    settings = settings_with(SONNET_PATTERN)
    estimate = estimate_translation(
        cue_count=1400, avg_chars=40, settings=settings, translit=False, hybrid=False
    )
    t = 40 / 3.2  # French: alphabetic, 3.2 characters per token
    words = 0.5 * t
    batches = math.ceil(1400 / 40)
    per_batch = (
        estimate_tokens(settings.system_template)
        + estimate_tokens(settings.user_template)
        + 3 * (10 + 2 * t)
    )
    expected_in = math.ceil(batches * per_batch + 1400 * (10 + t))
    expected_out = math.ceil(1400 * (30 + 2 * t + words * 12))
    expected_usd = (expected_in * 2.0 + expected_out * 10.0) / 1e6

    assert estimate.model == "claude-sonnet-5-5" and estimate.price_known
    assert (estimate.cue_count, estimate.batches) == (1400, 35)
    assert (estimate.input_tokens, estimate.output_tokens) == (expected_in, expected_out)
    assert estimate.cost_usd == pytest.approx(expected_usd)
    assert estimate.low_usd == pytest.approx(expected_usd * 0.7)
    assert estimate.high_usd == pytest.approx(expected_usd * 1.5)
    # Lesson 10: about 270k tokens for such a film on a Sonnet-class model.
    assert 200_000 < estimate.input_tokens + estimate.output_tokens < 350_000


def test_unknown_model_has_no_cost() -> None:
    settings = settings_with(price("claude-opus-*"))
    estimate = estimate_translation(
        cue_count=100, avg_chars=40, settings=settings, translit=False, hybrid=False
    )
    assert estimate.cost_usd is None and estimate.low_usd is None and estimate.high_usd is None
    assert not estimate.price_known and estimate.input_tokens > 0


def test_hybrid_adds_the_fusion_pass_priced_with_the_fusion_model() -> None:
    fusion = {"provider": "anthropic", "model": "claude-haiku-5-5"}
    settings = settings_with(
        SONNET_PATTERN, price("claude-haiku-5-5", input_per_mtok_usd=0.1, output_per_mtok_usd=0.5)
    )
    settings.models.fusion = ModelRef.model_validate(fusion)
    plain = estimate_translation(
        cue_count=200, avg_chars=40, settings=settings, translit=False, hybrid=False
    )
    hybrid = estimate_translation(
        cue_count=200, avg_chars=40, settings=settings, translit=False, hybrid=True
    )
    t = 40 / 3.2
    fusion_in = math.ceil(5 * 600 + 200 * (10 + 2 * t))
    fusion_out = math.ceil(200 * (10 + t))
    assert hybrid.input_tokens == plain.input_tokens + fusion_in
    assert hybrid.output_tokens == plain.output_tokens + fusion_out
    fusion_usd = (fusion_in * 0.1 + fusion_out * 0.5) / 1e6
    assert hybrid.cost_usd == pytest.approx(plain.cost_usd + fusion_usd, abs=2e-6)

    settings.models.fusion = ModelRef(provider="openai_compatible", model="unpriced")
    unknown = estimate_translation(
        cue_count=200, avg_chars=40, settings=settings, translit=False, hybrid=True
    )
    assert unknown.cost_usd is None and not unknown.price_known


def test_translit_and_unspaced_scripts_raise_the_estimate() -> None:
    settings = settings_with(SONNET_PATTERN)
    args = {"cue_count": 100, "avg_chars": 20, "settings": settings, "hybrid": False}
    plain = estimate_translation(translit=False, **args)
    translit = estimate_translation(translit=True, **args)
    japanese = estimate_translation(translit=False, source_language="ja", **args)
    assert translit.output_tokens > plain.output_tokens
    assert japanese.input_tokens > plain.input_tokens


def test_find_price_prefers_exact_then_longest_pattern() -> None:
    table = [
        price("*", input_per_mtok_usd=9),
        price("claude-*", input_per_mtok_usd=8),
        price("claude-sonnet-*", input_per_mtok_usd=7),
        price("claude-sonnet-5-5", input_per_mtok_usd=6),
        price("claude-sonnet-5-5", provider="openai_compatible", input_per_mtok_usd=5),
    ]

    def rate(model: str, provider: str = "anthropic") -> float | None:
        found = find_price(table, ModelRef(provider=provider, model=model))
        return found.input_per_mtok_usd if found else None

    assert rate("claude-sonnet-5-5") == 6
    assert rate("claude-sonnet-9") == 7
    assert rate("claude-haiku-5-5") == 8
    assert rate("local-llama") == 9
    assert rate("claude-sonnet-5-5", "openai_compatible") == 5
    assert rate("gpt-test", "openai_compatible") is None


def test_cost_microusd_follows_the_contract_formula() -> None:
    usage = TokenUsage(
        input_tokens=1_000_000, cached_input_tokens=400_000, cache_write_tokens=200_000,
        output_tokens=100_000,
    )  # fmt: skip
    rates = price(
        "m",
        input_per_mtok_usd=3.0,
        output_per_mtok_usd=15.0,
        cached_input_per_mtok_usd=0.3,
        cache_write_per_mtok_usd=3.75,
    )
    # 600k * 3 + 400k * 0.3 + 200k * 3.75 + 100k * 15 micro-USD
    assert cost_microusd(usage, rates) == 1_800_000 + 120_000 + 750_000 + 1_500_000
    # Cached and cache-write rates default to the input price.
    assert cost_microusd(usage, price("m", input_per_mtok_usd=1.0, output_per_mtok_usd=0)) == (
        1_200_000
    )


@pytest.mark.parametrize(
    ("tokens", "rate", "expected"),
    [(1, 0.5, 1), (1, 0.49, 0), (3, 0.5, 2), (1, 1.5, 2), (7, 0.1, 1)],
)
def test_cost_microusd_rounds_half_up(tokens: int, rate: float, expected: int) -> None:
    usage = TokenUsage(output_tokens=tokens)
    assert cost_microusd(usage, price("m", output_per_mtok_usd=rate)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", 0),
        ("abcdefgh", 3),  # 8 / 3.2 = 2.5
        ("Привет, мир", 4),  # 11 / 3.2
        ("日本語です", 6),  # 5 * 1.2
        ("안녕", 3),  # 2 * 1.2
        ("नमस्ते", 3),  # Devanagari: 6 / 2
        ("Hi 日本", 4),  # 3 / 3.2 + 2 * 1.2
    ],
)
def test_estimate_tokens_by_script(text: str, expected: int) -> None:
    assert estimate_tokens(text) == expected


@pytest.mark.parametrize(
    ("duration_ms", "known", "expected"),
    [
        (None, 812, 812),
        (6_000_000, 812, 812),
        (6_000_000, None, 1400),  # 100 min * 14
        (95_000, None, 22),
        (0, None, 1400),
        (None, None, 1400),
    ],
)
def test_estimate_cue_count(duration_ms: int | None, known: int | None, expected: int) -> None:
    assert estimate_cue_count(duration_ms, known) == expected


def test_estimate_remaining_microusd_for_budget_checks() -> None:
    settings = settings_with(SONNET_PATTERN)
    ref = settings.models.translation
    remaining = estimate_remaining_microusd(
        remaining_cues=400, avg_chars=40, settings=settings, ref=ref, translit=False
    )
    full = estimate_translation(
        cue_count=400, avg_chars=40, settings=settings, translit=False, hybrid=False
    )
    assert remaining == round(full.cost_usd * 1e6)
    assert (
        estimate_remaining_microusd(
            remaining_cues=0, avg_chars=40, settings=settings, ref=ref, translit=False
        )
        == 0
    )
    unknown = ModelRef(provider="openai_compatible", model="unpriced")
    assert (
        estimate_remaining_microusd(
            remaining_cues=10, avg_chars=40, settings=settings, ref=unknown, translit=False
        )
        is None
    )
