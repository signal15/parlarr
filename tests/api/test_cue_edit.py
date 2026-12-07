"""``PUT /api/v1/cuesets/{id}/cues/{index}`` (PR-19, cue review editor): acceptance 1-3."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core.models import CueFlag
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.settings.sections.translation import TranslationSettings
from tests.mocks.llm_responder import LlmMockServer
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import wait_status
from tests.plugins.pipeline import configure
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def cue_set_id(client: httpx2.AsyncClient) -> int:
    flagged = cue(
        1,
        flags=[CueFlag.LOW_CONFIDENCE.value, CueFlag.SOURCE_FIXED.value],
        confidence=0.41,
        original_text="Bonjur Inès",
        whisper_text="Bonjour Agnès",
    )
    async with session_scope() as session:
        return await save_cue_set("/media/v.mkv", "fr", None, PLAN, [cue(0), flagged], session)


async def test_cue_edit_route_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.put("/api/v1/cuesets/1/cues/0", json={"natural": "x"})
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")
    async with make_client(app, api_key="0" * 32) as wrong:
        response = await wrong.put("/api/v1/cuesets/1/cues/0", json={"natural": "x"})
    assert response.status_code == 401


async def test_acceptance1_editing_the_natural_line_persists_and_clears_low_confidence(
    client: httpx2.AsyncClient, cue_set_id: int
) -> None:
    before = (await client.get(f"/api/v1/cuesets/{cue_set_id}")).json()
    assert (before["flaggedCount"], before["editedCount"], before["editedAt"]) == (1, 0, None)
    response = await client.put(
        f"/api/v1/cuesets/{cue_set_id}/cues/1", json={"natural": "Hello, Inès!"}
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert (saved["natural"], saved["edited"], saved["cueSetId"]) == (
        "Hello, Inès!",
        True,
        cue_set_id,
    )
    assert saved["flags"] == ["source_fixed"]
    listed = (await client.get(f"/api/v1/cuesets/{cue_set_id}/cues")).json()["records"]
    assert [(c["index"], c["edited"], c["natural"]) for c in listed] == [
        (0, False, "Hello Inès"),
        (1, True, "Hello, Inès!"),
    ]
    assert listed[1]["flags"] == ["source_fixed"] and listed[1]["confidence"] == 0.41
    after = (await client.get(f"/api/v1/cuesets/{cue_set_id}")).json()
    assert after["editedAt"] is not None and after["flaggedCount"] == 1  # still source-fixed
    assert after["editedCount"] == 1


async def test_a_cue_without_a_gloss_is_flagged_until_the_gloss_is_saved(
    client: httpx2.AsyncClient,
) -> None:
    """Issue #12: the verify stage's needs_gloss cue is on the review list; saving the gloss
    takes it off."""
    glossless = cue(1, lit=[], flags=[CueFlag.NEEDS_GLOSS.value])
    async with session_scope() as session:
        set_id = await save_cue_set("/media/w.mkv", "fr", None, PLAN, [cue(0), glossless], session)
    assert (await client.get(f"/api/v1/cuesets/{set_id}")).json()["flaggedCount"] == 1
    review = (await client.get(f"/api/v1/cuesets/{set_id}/cues?filter=review")).json()
    assert [(c["index"], c["flags"]) for c in review["records"]] == [(1, ["needs_gloss"])]
    lit = [["hello", 0], ["Inès", 1]]
    response = await client.put(f"/api/v1/cuesets/{set_id}/cues/1", json={"lit": lit})
    assert response.status_code == 200, response.text
    assert (response.json()["lit"], response.json()["flags"]) == (lit, [])
    assert (await client.get(f"/api/v1/cuesets/{set_id}")).json()["flaggedCount"] == 0


async def test_acceptance2_a_gloss_pointing_at_a_missing_token_is_a_field_error(
    client: httpx2.AsyncClient, cue_set_id: int
) -> None:
    response = await client.put(
        f"/api/v1/cuesets/{cue_set_id}/cues/1",
        json={"tokens": ["Bonjour"], "lit": [["hello", 0], ["Inès", 1]], "natural": "Hello"},
    )
    assert response.status_code == 422
    error = response.json()
    assert error["code"] == "validation_error"
    assert error["details"] == [
        {
            "loc": ["body", "lit", 1, "token"],
            "msg": "gloss 'Inès' points at token 1, but the cue has 1 tokens",
            "type": "token_index",
        }
    ]
    listed = (await client.get(f"/api/v1/cuesets/{cue_set_id}/cues")).json()["records"]
    assert (listed[1]["natural"], listed[1]["edited"]) == ("Hello Inès", False)  # unchanged


async def test_cue_edit_rejects_bad_requests(client: httpx2.AsyncClient, cue_set_id: int) -> None:
    url = f"/api/v1/cuesets/{cue_set_id}/cues"
    empty = await client.put(f"{url}/1", json={"tokens": []})
    assert empty.status_code == 422 and empty.json()["details"][0]["loc"] == ["body", "tokens"]
    too_long = await client.put(f"{url}/1", json={"natural": "x" * 2001})
    assert too_long.json()["details"][0]["loc"] == ["body", "natural"]
    too_many = await client.put(f"{url}/1", json={"tokens": ["a"] * 201})
    assert too_many.json()["details"][0]["loc"] == ["body", "tokens"]
    negative = await client.put(f"{url}/1", json={"startMs": -5})
    assert negative.json()["details"][0]["loc"] == ["body", "startMs"]
    huge = await client.put(f"{url}/1", json={"startMs": 0, "endMs": 10**20})  # SEC-20
    assert huge.status_code == 422 and huge.json()["details"][0]["loc"] == ["body", "endMs"]
    long_gloss = await client.put(f"{url}/1", json={"lit": [["g" * 500_000, 0]]})
    assert long_gloss.status_code == 422
    assert long_gloss.json()["details"][0]["loc"] == ["body", "lit", 0, "gloss"]
    assert len(long_gloss.content) < 2000  # the oversized gloss is not echoed back
    assert (await client.put(f"{url}/9", json={})).status_code == 404
    assert (await client.put("/api/v1/cuesets/999/cues/0", json={})).status_code == 404
    oversized = await client.put(f"{url}/{2**70}", json={})  # SEC-20
    assert (oversized.status_code, oversized.json()["code"]) == (422, "validation_error")


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_acceptance3_edit_then_rerender_replaces_outputs_and_clears_out_of_date(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
) -> None:
    """Generate, edit one cue, see the outputs go out of date, re-render (an explicit request
    that replaces Parlarr's own files), and the outputs carry the edit and are current again."""
    await configure([str(tmp_path)], translation_settings, whisper_url)
    media = synth_media_factory()
    generated = await client.post(
        "/api/v1/generate", json={"videoPaths": [str(media.video)], "language": "fr"}
    )
    first = await wait_status(generated.json()["jobs"][0]["id"], "completed", "failed", timeout=60)
    assert first.status == "completed", (first.error_code, first.error_message)
    assert first.result is not None
    cue_set_id = first.result["cue_set_id"]
    inline = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    outputs_url = "/api/v1/outputs"
    params = {"videoPath": str(media.video)}
    assert [o["status"] for o in (await client.get(outputs_url, params=params)).json()] == ["ok"]

    edited = await client.put(
        f"/api/v1/cuesets/{cue_set_id}/cues/0", json={"natural": "Reviewed by a person"}
    )
    assert edited.status_code == 200, edited.text
    stale = (await client.get(outputs_url, params=params)).json()
    assert [(o["path"], o["status"]) for o in stale] == [(str(inline), "out_of_date")]
    assert "Reviewed by a person" not in inline.read_text(encoding="utf-8-sig")

    anthropic_mock.reset()
    queued = await client.post(f"/api/v1/cuesets/{cue_set_id}/render", json={})
    assert queued.status_code == 200, queued.text
    job = await wait_status(queued.json()["id"], "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["outputs"] == [str(inline)]
    assert "Reviewed by a person" in inline.read_text(encoding="utf-8-sig")
    assert anthropic_mock.calls_to("POST", "/v1/messages") == []
    fresh = (await client.get(outputs_url, params=params)).json()
    assert [(o["path"], o["status"]) for o in fresh] == [(str(inline), "ok")]
    cue_set = (await client.get(f"/api/v1/cuesets/{cue_set_id}")).json()
    assert cue_set["renderedAt"] > cue_set["editedAt"]
