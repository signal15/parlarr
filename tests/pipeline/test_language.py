"""Language resolution order (01-architecture.md section 4.4)."""

from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.errors import ParlarrError
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline import select
from parlarr.pipeline.language import audio_languages, resolve_language
from parlarr.pipeline.select import TitleOverrides
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.sources.models import ProbeResult, TrackInfo, TrackKind

pytestmark = pytest.mark.anyio

LEARNING = LanguagesSettings.model_validate(
    {"native_language": "en", "learning_languages": [{"code": "es"}, {"code": "fr"}]}
)


def audio(*languages: str | None) -> ProbeResult:
    tracks = [
        TrackInfo(
            index=i,
            kind=TrackKind.AUDIO,
            codec="aac",
            language=language,
            raw_language=language,
            title=None,
            forced=False,
            default=i == 0,
            hearing_impaired=False,
            is_text=False,
            is_image=False,
        )
        for i, language in enumerate(languages)
    ]
    return ProbeResult(
        video_path="/media/v.mkv",
        size=1,
        mtime_ns=1,
        duration_ms=1000,
        format_name="matroska",
        tracks=tracks,
        sidecars=[],
    )


@pytest.fixture
def overrides() -> Iterator[dict[str, TitleOverrides]]:
    table: dict[str, TitleOverrides] = {}

    async def lookup(video_path: str, session: AsyncSession) -> TitleOverrides:
        return table.get(video_path, TitleOverrides())

    select.set_title_override_lookup(lookup)
    yield table
    select.set_title_override_lookup(select._no_overrides)


async def resolve(probe: ProbeResult, language: str | None = None) -> str:
    payload = GeneratePayload(video_path="/media/v.mkv", language=language)
    return (await resolve_language(payload, probe, LEARNING, None)).code


async def test_payload_language_wins(overrides: dict[str, TitleOverrides]) -> None:
    overrides["/media/v.mkv"] = TitleOverrides(language_override="de")
    assert await resolve(audio("fr"), "French") == "fr"
    with pytest.raises(ParlarrError) as caught:
        await resolve(audio("fr"), "klingon-ish")
    assert caught.value.code == "language_unresolved"


async def test_title_override_then_original_language(
    overrides: dict[str, TitleOverrides],
) -> None:
    overrides["/media/v.mkv"] = TitleOverrides(language_override="de", original_language="fr")
    assert await resolve(audio("fr")) == "de"
    overrides["/media/v.mkv"] = TitleOverrides(original_language="fr")
    assert await resolve(audio("es")) == "fr"
    overrides["/media/v.mkv"] = TitleOverrides(original_language="ja")  # not a learning language
    assert await resolve(audio("fr", "es")) == "es"  # learning-language order


async def test_audio_languages_in_learning_order(overrides: dict[str, TitleOverrides]) -> None:
    assert await resolve(audio("de", "fr")) == "fr"
    assert audio_languages(audio("fr", None, "fr", "de")) == ["fr", "de"]


async def test_unresolved_names_the_audio_languages(overrides: dict[str, TitleOverrides]) -> None:
    with pytest.raises(ParlarrError) as caught:
        await resolve(audio("de", None))
    assert caught.value.code == "language_unresolved"
    assert "audio in de" in caught.value.message
    assert "(es, fr)" in caught.value.message


def test_languages_section_validates_codes() -> None:
    settings = LanguagesSettings.model_validate(
        {"nativeLanguage": "English", "learningLanguages": [{"code": "fre", "scheme": None}]}
    )
    assert (settings.native_language, settings.learning_languages[0].code) == ("en", "fr")
    assert settings.learning("fr") is not None and settings.learning("de") is None
    for bad, message in (
        ({"learningLanguages": [{"code": "en"}]}, "native language cannot"),
        ({"learningLanguages": [{"code": "fr"}, {"code": "French"}]}, "listed once"),
        ({"nativeLanguage": "Klingon"}, "unknown language"),
        ({"learningLanguages": [{"code": "Elvish"}]}, "unknown language"),
    ):
        with pytest.raises(ValueError, match=message):
            LanguagesSettings.model_validate(bad)
