import httpx2
import pytest

from parlarr.core.languages import all_languages
from tests.plugins.app import SetupDone

pytestmark = pytest.mark.anyio


async def test_languages_list(
    api_client: httpx2.AsyncClient, anon_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    assert (await anon_client.get("/api/v1/languages")).status_code == 401
    response = await api_client.get("/api/v1/languages")
    assert response.status_code == 200
    languages = {lang["code"]: lang for lang in response.json()}
    assert len(languages) == len(all_languages())
    assert languages["fr"]["name"] == "French"
    assert languages["fr"]["script"] == "Latin"
    assert languages["fr"]["needsTransliteration"] is False
    assert languages["ja"]["needsTransliteration"] is True
    assert languages["he"]["rtl"] is True
    assert {"code", "name", "nativeName", "iso6393", "script", "rtl"} <= set(languages["fr"])
