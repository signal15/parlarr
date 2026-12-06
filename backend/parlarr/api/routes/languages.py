"""The language table (``parlarr.core.languages``) for pickers in the UI."""

from fastapi import APIRouter

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.languages import all_languages
from parlarr.core.models import CamelModel
from parlarr.core.scripts import needs_transliteration

router = APIRouter(prefix="/languages", tags=["languages"], responses=ERROR_RESPONSES)


class LanguageResource(CamelModel):
    code: str
    name: str
    native_name: str
    iso639_2b: str | None
    iso639_3: str | None
    script: str
    rtl: bool
    needs_transliteration: bool


@router.get("", response_model=list[LanguageResource])
async def list_languages() -> list[LanguageResource]:
    return [
        LanguageResource(
            code=lang.code,
            name=lang.name,
            native_name=lang.native_name,
            iso639_2b=lang.iso639_2b,
            iso639_3=lang.iso639_3,
            script=lang.script.value,
            rtl=lang.rtl,
            needs_transliteration=needs_transliteration(lang.script),
        )
        for lang in all_languages()
    ]
