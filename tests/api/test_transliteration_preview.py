"""POST /api/v1/transliteration/preview (02-contracts.md section 13, PR-23 acceptance 3): line B
of a sample sentence per scheme, with the translation model asked only for vowels (Arabic,
Hebrew) or the LLM-only scheme, its spend in the ledger and the budget respected."""

from collections.abc import AsyncIterator

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes import transliteration as route
from parlarr.api.routes.transliteration import _marked
from parlarr.jobs import costs
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.translate.base import TokenUsage
from parlarr.translate.batch import LlmTranslator
from parlarr.translate.cost import cost_microusd, find_price
from tests.corpus import by_text
from tests.mocks import llm_anthropic
from tests.mocks.llm_responder import LlmMockServer
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings
from tests.plugins.llm import ANTHROPIC_KEY, TEST_PRICES
from tests.translate.helpers import (
    CLAUDE,
    REVIEW,
    REVIEW_USAGE,
    TASK_USAGE,
    InvalidUntilReview,
)
from tests.transliterate.test_registry import needs_extra

pytestmark = pytest.mark.anyio

URL = "/api/v1/transliteration/preview"
ARABIC = "صباح الخير يا سارة."  # corpus line ar-001: the mock LLM answers with its vowels
ARABIC_VOCALIZED = "صَبَاح الْخَيْر يَا سَارَة."


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def llm(anthropic_mock: LlmMockServer, anthropic_url: str) -> LlmMockServer:
    """Translation settings pointing at the Anthropic mock."""
    await put_settings(
        "translation",
        anthropic={"api_key": ANTHROPIC_KEY, "base_url": anthropic_url},
        models={"translation": {"provider": "anthropic", "model": llm_anthropic.MODEL_ID}},
        priceTable=TEST_PRICES,
    )
    return anthropic_mock


def model_calls(mock: LlmMockServer) -> int:
    return len(mock.calls_to("POST", "/v1/messages"))


async def preview(client: httpx2.AsyncClient, **body: object) -> httpx2.Response:
    return await client.post(URL, json=body)


async def test_preview_needs_the_api_key(
    anon_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    response = await anon_client.post(URL, json={"language": "ru", "scheme": "x", "text": "да"})
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        ("ar.ala_lc", ["ṣabāḥ", "al-khayr", "yā", "sārah."]),
        ("ar.practical", ["sabah", "al-khayr", "ya", "sara."]),
    ],
)
async def test_arabic_with_vocalized_input_per_scheme(
    client: httpx2.AsyncClient, llm: LlmMockServer, scheme: str, expected: list[str]
) -> None:
    response = await preview(
        client, language="ar", scheme=scheme, text=ARABIC, vocalized=ARABIC_VOCALIZED
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"tokens": ARABIC.split(), "translit": expected}
    assert model_calls(llm) == 0  # the vowels were given


async def test_arabic_without_vowels_uses_llm_restoration(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    response = await preview(client, language="ar", scheme="ar.ala_lc", text=ARABIC)
    assert response.status_code == 200, response.text
    assert response.json()["translit"] == ["ṣabāḥ", "al-khayr", "yā", "sārah."]
    assert model_calls(llm) == 1
    prompt = str(llm.calls_to("POST", "/v1/messages")[0].body)
    assert "Fill `vocalized`" in prompt and "ALA-LC" in prompt
    # The spend is in the ledger, outside any job.
    ledger = (await client.get("/api/v1/costs/ledger")).json()["records"]
    assert len(ledger) == 1
    assert ledger[0]["jobId"] is None and ledger[0]["task"] == "translation"
    assert ledger[0]["costUsd"] is not None


async def test_arabic_without_restoration_reads_the_letters(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    await put_settings("transliteration", vowelRestoration="none")
    response = await preview(client, language="ar", scheme="ar.ala_lc", text=ARABIC)
    assert response.status_code == 200, response.text
    assert response.json()["translit"] == ["ṣbāḥ", "al-khīr", "yā", "sārah."]
    assert model_calls(llm) == 0


async def test_text_with_vowel_marks_needs_no_model(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    response = await preview(client, language="he", scheme="he.sbl", text="בֹּקֶר טוֹב")
    assert response.json() == {"tokens": ["בֹּקֶר", "טוֹב"], "translit": ["boqer", "tov"]}
    assert model_calls(llm) == 0


async def test_tanwin_alone_still_asks_for_the_vowels(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    response = await preview(client, language="ar", scheme="ar.ala_lc", text="شكرًا جزيلًا")
    assert response.status_code == 200, response.text
    assert model_calls(llm) == 1  # two marks on nine letters: the line is not vocalised


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        ("شكرًا جزيلًا", False),  # tanwin only
        ("شُكْرًا جَزِيلًا", True),
        (ARABIC_VOCALIZED, True),
        ("בוקר טוב", False),
        ("בֹּקֶר טוֹב", True),
        ("приве́т", True),  # one stress mark per word is a marked Cyrillic word
        ("привет", False),
        ("!", False),
    ],
)
def test_what_counts_as_vocalised(text: str, *, marked: bool) -> None:
    assert _marked(text) is marked


async def test_hebrew_restoration(client: httpx2.AsyncClient, llm: LlmMockServer) -> None:
    line = by_text("he")["בוקר טוב, דני."]
    response = await preview(client, language="he", scheme="he.practical", text=line["text"])
    assert response.json() == {"tokens": line["tokens"], "translit": ["boker", "tov,", "dani."]}


async def test_library_schemes_need_no_model(client: httpx2.AsyncClient) -> None:
    """No translation provider is configured: library schemes still preview."""
    ru = await preview(client, language="ru", scheme="cyrillic.iso9", text="Юля съела щи")
    assert ru.json() == {"tokens": ["Юля", "съела", "щи"], "translit": ["Ûlâ", "sʺela", "ŝi"]}
    lo = await preview(client, language="lo", scheme="lo.bgn_pcgn", text="ສະບາຍດີ")
    assert lo.json()["translit"] == ["sabaydi"]


@needs_extra
async def test_thai_and_hindi_previews(client: httpx2.AsyncClient) -> None:
    th = await preview(client, language="th", scheme="th.rtgs", text="ห้องน้ำอยู่ที่ไหน")
    assert th.json() == {
        "tokens": ["ห้องน้ำ", "อยู่", "ที่ไหน"],
        "translit": ["hongnam", "yu", "thinai"],
    }
    hi = await preview(client, language="hi", scheme="indic.iso15919", text="कल हम समुद्र जाएँगे।")
    assert hi.json()["translit"] == ["kal", "ham", "samudra", "jāēm̐gē."]


async def test_llm_only_scheme_asks_the_model(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    """Greek has no library adapter: the model writes line B."""
    response = await preview(client, language="el", scheme="llm.default", text="Καλή μέρα")
    assert response.status_code == 200, response.text
    assert response.json() == {"tokens": ["Καλή", "μέρα"], "translit": ["καλή", "μέρα"]}
    prompt = str(llm.calls_to("POST", "/v1/messages")[0].body)
    assert "Fill `translit`" in prompt and "Set `vocalized` to null." in prompt


async def test_the_model_needs_a_provider(client: httpx2.AsyncClient) -> None:
    response = await preview(client, language="el", scheme="llm.default", text="Καλή μέρα")
    assert response.status_code == 409
    assert response.json()["code"] == "provider_not_configured"


async def test_a_used_up_budget_refuses_the_model_call(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    await put_settings("budgets", dailyLimitUsd=0.01)
    await costs.service.record(
        costs.UsageEntry(
            job_id=None,
            task="translation",
            provider="anthropic",
            model=llm_anthropic.MODEL_ID,
            usage=costs.TokenUsage(input_tokens=10, output_tokens=10),
            cost_microusd=20_000,
        )
    )
    response = await preview(client, language="ar", scheme="ar.ala_lc", text=ARABIC)
    assert response.status_code == 409
    assert response.json()["code"] == "budget_daily"
    assert "daily translation budget of 0.01 USD" in response.json()["message"]
    assert model_calls(llm) == 0
    # A preview that needs no model still works.
    given = await preview(
        client, language="ar", scheme="ar.ala_lc", text=ARABIC, vocalized=ARABIC_VOCALIZED
    )
    assert given.status_code == 200


async def test_a_model_without_a_price_is_refused_like_a_job(
    client: httpx2.AsyncClient, llm: LlmMockServer, anthropic_url: str
) -> None:
    # The secret is sent again: put_settings starts from the masked section.
    key = {"api_key": ANTHROPIC_KEY, "base_url": anthropic_url}
    await put_settings("translation", anthropic=key, priceTable=[])
    response = await preview(client, language="el", scheme="llm.default", text="Καλή μέρα")
    assert response.status_code == 409
    assert response.json()["code"] == "price_unknown"
    assert model_calls(llm) == 0
    await put_settings("budgets", pauseOnUnknownPrice=False)
    allowed = await preview(client, language="el", scheme="llm.default", text="Καλή μέρα")
    assert allowed.status_code == 200, allowed.text
    ledger = (await client.get("/api/v1/costs/ledger")).json()["records"]
    assert ledger[0]["costUsd"] is None  # recorded, price unknown


async def test_a_failing_model_is_an_upstream_error(
    client: httpx2.AsyncClient, llm: LlmMockServer
) -> None:
    llm.always_invalid.add(0)
    response = await preview(client, language="ar", scheme="ar.ala_lc", text=ARABIC)
    assert response.status_code == 502
    assert response.json()["code"] == "upstream_error"
    assert "could not be translated" in response.json()["message"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"language": "xx", "scheme": "llm.default", "text": "a"}, "unknown language"),
        ({"language": "ru", "scheme": "ar.ala_lc", "text": "да"}, "cyrillic.bgn_pcgn"),
        ({"language": "fr", "scheme": "llm.default", "text": "oui"}, "none"),  # no line B
        ({"language": "ru", "scheme": "cyrillic.iso9", "text": ""}, "at least 1"),
        ({"language": "ru", "scheme": "cyrillic.iso9", "text": "д" * 301}, "at most 300"),
    ],
)
async def test_invalid_requests(
    client: httpx2.AsyncClient, body: dict[str, str], message: str
) -> None:
    response = await client.post(URL, json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert message in response.text


async def test_vocalized_must_have_the_same_words(client: httpx2.AsyncClient) -> None:
    response = await preview(
        client, language="ar", scheme="ar.ala_lc", text=ARABIC, vocalized="صَبَاح"
    )
    assert response.status_code == 422
    assert "1 words, text has 4" in response.json()["message"]


async def test_the_review_fallback_is_billed_under_the_review_model(
    client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #171: invalid JSON from the translation model sends the cue to the review model in
    the same call; each model's tokens are a ledger row at its own price."""
    await put_settings(
        "translation",
        models={"translation": CLAUDE.model_dump(), "review": REVIEW.model_dump()},
        repairAttempts=0,
        priceTable=TEST_PRICES,
    )
    provider = InvalidUntilReview()
    monkeypatch.setattr(
        route, "LlmTranslator", lambda settings: LlmTranslator(settings, {"anthropic": provider})
    )
    response = await preview(client, language="el", scheme="llm.default", text="Καλή μέρα")
    assert response.status_code == 200, response.text
    assert provider.models == [CLAUDE.model, REVIEW.model]
    prices = TranslationSettings.model_validate({"price_table": TEST_PRICES})

    def usd(usage: TokenUsage, model: str) -> float:
        price = find_price(prices, CLAUDE.model_copy(update={"model": model}))
        assert price is not None
        return costs.to_usd(cost_microusd(usage, price))

    ledger = (await client.get("/api/v1/costs/ledger")).json()["records"]
    rows = {(r["task"], r["model"], r["costUsd"]) for r in ledger}
    assert rows == {
        ("translation", CLAUDE.model, usd(TASK_USAGE, CLAUDE.model)),
        ("review", REVIEW.model, usd(REVIEW_USAGE, REVIEW.model)),
    }
    assert usd(REVIEW_USAGE, REVIEW.model) != usd(REVIEW_USAGE, CLAUDE.model)
