"""Issue #119 at the layers users reach: the schemes API (per-language defaults, Mandarin with a
cross-check), the preview API (no native glyph in line B, Pinyin from the reading table without a
model call) and the transliterate stage of a job (Mandarin's mismatch flag, kana for a kana
scheme, ISO 15919 for Malayalam). Every sentence is invented."""

from pathlib import Path
from typing import Any

import httpx2
import pytest

from parlarr.core.models import Cue, CueFlag, LitPair
from parlarr.pipeline.stages.transliterate import TransliterateStage
from tests.pipeline.test_stage_transliterate import ctx_for
from tests.plugins.app import SetupDone
from tests.transliterate.test_registry import needs_extra

pytestmark = pytest.mark.anyio

PREVIEW = "/api/v1/transliteration/preview"


def cue(index: int, tokens: list[str], translit: list[str]) -> Cue:
    return Cue(
        index=index, start_ms=index * 2000, end_ms=index * 2000 + 1500, source="".join(tokens),
        tokens=tokens, translit=translit, lit=[LitPair(gloss="x", token=0)], natural="x",
    )  # fmt: skip


async def preview(client: httpx2.AsyncClient, **body: str) -> dict[str, Any]:
    response = await client.post(PREVIEW, json=body)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def test_preview_needs_the_api_key(
    anon_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    response = await anon_client.post(PREVIEW, json={"language": "zh", "scheme": "zh.pinyin",
                                                     "text": "你好"})  # fmt: skip
    assert response.status_code == 401


@needs_extra
async def test_schemes_api_gives_each_language_its_default(
    api_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    response = await api_client.get("/api/v1/transliteration/schemes")
    found = {entry["language"]: entry for entry in response.json()}
    for language in ("ta", "te", "kn", "ml", "si"):
        entry = found[language]
        assert entry["defaultScheme"] == "indic.iso15919", language
        ids = [scheme["id"] for scheme in entry["schemes"]]
        assert ids[0] == "indic.iso15919" and "indic.iast" in ids  # IAST stays available
    assert found["bn"]["defaultScheme"] == found["hi"]["defaultScheme"] == "indic.iast"
    zh = found["zh"]
    assert zh["available"] is True and zh["missingExtra"] is None
    assert zh["defaultScheme"] == "zh.pinyin"


@needs_extra
async def test_preview_never_shows_a_native_glyph(
    api_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    text = "আমার বাড়ি নদীর পাশে।"  # ড় typed decomposed
    data = await preview(api_client, language="bn", scheme="indic.iast", text=text)
    assert data["translit"] == ["āmār", "bār̤i", "nadīr", "pāśe."]
    data = await preview(api_client, language="ml", scheme="indic.iso15919", text="ഞാൻ വരും")
    assert data["translit"] == ["ñān", "varuṁ"]
    for entry in data["translit"]:
        assert not [c for c in entry if 0x0900 <= ord(c) <= 0x0DFF]


async def test_preview_reads_pinyin_from_the_table_without_the_model(
    api_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    """No translation provider is configured: a model call would fail the request."""
    data = await preview(api_client, language="zh", scheme="zh.pinyin", text="我们去银行吧。")
    assert data == {
        "tokens": ["我", "们", "去", "银", "行", "吧。"],
        "translit": ["wǒ", "men", "qù", "yín", "xíng", "ba."],
    }


async def test_job_flags_a_mandarin_reading_the_character_does_not_have(tmp_path: Path) -> None:
    ctx, _ = ctx_for(tmp_path, "zh")
    tokens = ["我们", "去", "银行", "吧。"]
    cues = [
        cue(0, tokens, ["wǒmen", "qù", "yínháng", "ba."]),  # polyphone 行 read háng: fine
        cue(1, tokens, ["wǒmen", "qù", "yínhāng", "ba."]),  # 行 has no reading hāng
    ]
    ctx.work.write_json("translated.json", cues)
    data = await TransliterateStage().run(ctx)
    assert data == {"scheme": "zh.pinyin", "library": True, "cues": 2, "mismatches": 1}
    out = ctx.work.read_list("transliterated.json", Cue)
    assert [c.translit for c in out] == [c.translit for c in cues]  # the LLM is line B
    assert [CueFlag.TRANSLIT_MISMATCH in c.flags for c in out] == [False, True]


@needs_extra
async def test_job_with_a_kana_scheme_never_shows_romaji(tmp_path: Path) -> None:
    ctx, _ = ctx_for(tmp_path, "ja", learning={"scheme": "ja.hiragana"})
    tokens = ["明日", "は", "雨", "です。"]
    ctx.work.write_json("translated.json", [cue(0, tokens, ["ashita", "wa", "ame", "desu."])])
    data = await TransliterateStage().run(ctx)
    assert data is not None and data["scheme"] == "ja.hiragana" and data["mismatches"] == 1
    out = ctx.work.read_list("transliterated.json", Cue)[0]
    assert out.translit == ["あした", "は", "あめ", "です。"]
    assert CueFlag.TRANSLIT_MISMATCH in out.flags


@needs_extra
async def test_job_writes_malayalam_in_iso15919_by_default(tmp_path: Path) -> None:
    ctx, _ = ctx_for(tmp_path, "ml")
    ctx.work.write_json("translated.json", [cue(0, ["ഞാൻ", "കേരളം"], ["Ñān", "keralam"])])
    data = await TransliterateStage().run(ctx)
    assert data is not None and data["scheme"] == "indic.iso15919"
    out = ctx.work.read_list("transliterated.json", Cue)[0]
    assert out.translit == ["Ñān", "kēraḷaṁ"]  # the library's line, the LLM's capital
