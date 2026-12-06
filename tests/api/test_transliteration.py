"""GET /api/v1/transliteration/schemes (02-contracts.md section 13, LanguageSchemes)."""

import httpx2
import pytest

from parlarr.core.languages import all_languages
from tests.plugins.app import SetupDone
from tests.transliterate.test_registry import hide_extra, needs_extra

pytestmark = pytest.mark.anyio

FIELDS = {"language", "name", "needsTransliteration", "available", "missingExtra",
          "defaultScheme", "schemes"}  # fmt: skip


async def schemes(client: httpx2.AsyncClient) -> dict[str, dict[str, object]]:
    response = await client.get("/api/v1/transliteration/schemes")
    assert response.status_code == 200, response.text
    return {entry["language"]: entry for entry in response.json()}


async def test_schemes_need_the_api_key(
    anon_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    response = await anon_client.get("/api/v1/transliteration/schemes")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_schemes_per_language(api_client: httpx2.AsyncClient, setup_done: SetupDone) -> None:
    found = await schemes(api_client)
    assert len(found) == len(all_languages())
    assert all(set(entry) == FIELDS for entry in found.values())
    ru = found["ru"]
    assert ru["available"] is True and ru["missingExtra"] is None
    assert ru["defaultScheme"] == "cyrillic.bgn_pcgn"
    assert ru["schemes"][0] == {
        "id": "cyrillic.bgn_pcgn",
        "name": "BGN/PCGN",
        "description": ru["schemes"][0]["description"],  # type: ignore[index]
        "languages": ["ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn"],
    }
    assert [s["id"] for s in found["ko"]["schemes"]] == ["ko.rr"]  # type: ignore[attr-defined]
    fr = found["fr"]
    assert (
        fr["needsTransliteration"] is False and fr["schemes"] == [] and fr["defaultScheme"] is None
    )
    greek = found["el"]
    assert greek["available"] is False and greek["missingExtra"] is None
    assert [s["id"] for s in greek["schemes"]] == ["llm.default"]  # type: ignore[attr-defined]


async def test_settings_section(api_client: httpx2.AsyncClient, setup_done: SetupDone) -> None:
    """The transliteration section (01-architecture.md section 6.2) through the settings API."""
    section = await api_client.get("/api/v1/settings/transliteration")
    assert section.status_code == 200
    assert section.json() == {
        "flagDisagreements": True,
        "llmFallback": True,
        "stressMarks": False,
        "vowelRestoration": "llm",  # PR-23
    }
    # An unknown top-level key is refused and nothing is stored (issue #122); stored rows with a
    # removed field still load (extra="ignore", tests/settings/test_service.py).
    unknown = await api_client.put(
        "/api/v1/settings/transliteration",
        json={"stressMarks": True, "vowelRestoration": "none", "removed": 1},
    )
    assert (unknown.status_code, unknown.json()["details"][0]["loc"]) == (422, ["body", "removed"])
    saved = await api_client.put(
        "/api/v1/settings/transliteration", json={"stressMarks": True, "vowelRestoration": "none"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "flagDisagreements": True,
        "llmFallback": True,
        "stressMarks": True,
        "vowelRestoration": "none",
    }
    rejected = await api_client.put(
        "/api/v1/settings/transliteration", json={"vowelRestoration": "camel"}
    )
    assert rejected.status_code == 422
    body = (await api_client.get("/api/v1/settings/schema")).json()
    schema = next(s for s in body["sections"] if s["name"] == "transliteration")["schema"]
    assert schema["x-tab"] == "transliteration"
    assert set(schema["properties"]) == {
        "flagDisagreements",
        "llmFallback",
        "stressMarks",
        "vowelRestoration",
    }
    assert schema["properties"]["vowelRestoration"]["enum"] == ["llm", "none"]


@needs_extra
async def test_schemes_with_the_extra(
    api_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    found = await schemes(api_client)
    assert [s["id"] for s in found["ja"]["schemes"]] == [  # type: ignore[attr-defined]
        "ja.hepburn",
        "ja.kunrei",
        "ja.hiragana",
        "ja.katakana",
    ]
    assert found["yue"]["available"] is True
    assert found["yue"]["defaultScheme"] == "yue.jyutping"


async def test_schemes_show_a_missing_extra(
    api_client: httpx2.AsyncClient, setup_done: SetupDone, monkeypatch: pytest.MonkeyPatch
) -> None:
    hide_extra(monkeypatch)
    found = await schemes(api_client)
    yue = found["yue"]
    assert yue["available"] is False and yue["missingExtra"] == "translit"
    assert yue["defaultScheme"] == "llm.default"
    assert [s["id"] for s in yue["schemes"]] == ["llm.default"]  # type: ignore[attr-defined]
    # Mandarin's reading table is package data: Pinyin with a cross-check, no extra to install.
    assert found["zh"]["available"] is True and found["zh"]["missingExtra"] is None
    assert [s["id"] for s in found["zh"]["schemes"]] == ["zh.pinyin"]  # type: ignore[attr-defined]
