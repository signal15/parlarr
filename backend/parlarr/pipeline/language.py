"""Which language a file is learned in (01-architecture.md section 4.4)."""

from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language, get_language
from parlarr.jobs.payloads import GeneratePayload
from parlarr.pipeline.select import title_overrides
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.sources.models import ProbeResult, TrackKind


def audio_languages(probe: ProbeResult) -> list[str]:
    """Language codes of the file's audio tracks, in stream order, without duplicates."""
    found = [t.language for t in probe.tracks if t.kind is TrackKind.AUDIO and t.language]
    return list(dict.fromkeys(found))


async def resolve_language(
    payload: GeneratePayload,
    probe: ProbeResult,
    languages: LanguagesSettings,
    session: AsyncSession,
) -> Language:
    """``payload.language`` → title ``language_override`` → title ``original_language`` if it
    is a learning language → the first learning language among the file's audio languages.
    Raises ``language_unresolved``."""
    if payload.language:
        language = get_language(payload.language)
        if language is None:
            raise ParlarrError(f"unknown language {payload.language!r}", code="language_unresolved")
        return language
    overrides = await title_overrides(payload.video_path, session)
    if overrides.language_override and (found := get_language(overrides.language_override)):
        return found
    learning = [item.code for item in languages.learning_languages]
    original = get_language(overrides.original_language or "")
    if original is not None and original.code in learning:
        return original
    audio = audio_languages(probe)
    for code in learning:
        if code in audio and (found := get_language(code)):
            return found
    heard = ", ".join(audio) or "no tagged language"
    wanted = ", ".join(learning) or "none configured"
    raise ParlarrError(
        f"choose the language to learn: the file has audio in {heard}, and none of it is a "
        f"learning language ({wanted})",
        code="language_unresolved",
    )
