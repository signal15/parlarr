"""Settings section ``languages``: the native language (lines C and D) and the languages being
learned (docs/design/01-architecture.md section 6.2, spec section 7)."""

from typing import Self

from pydantic import Field, field_validator, model_validator

from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel


def _code(value: str) -> str:
    language = get_language(value)
    if language is None:
        raise ValueError(f"unknown language {value!r}")
    return language.code


class LearningLanguage(CamelModel):
    code: str = Field(description="Language being learned (ISO 639-1, else ISO 639-3).")
    transliteration: bool = Field(
        True, description="Add a transliteration line when the script needs one."
    )
    scheme: str | None = Field(
        None, description="Transliteration scheme; empty means the default for the language."
    )

    @field_validator("code")
    @classmethod
    def _check_code(cls, value: str) -> str:
        return _code(value)


class LanguagesSettings(CamelModel):
    native_language: str = Field(
        "en",
        description="Your language: the literal gloss and the natural translation use it.",
        json_schema_extra={"x-widget": "language"},
    )
    learning_languages: list[LearningLanguage] = Field(
        default_factory=list,
        description="Languages you are learning, in order of priority.",
        json_schema_extra={"x-widget": "learning-languages"},
    )
    flag_audio_languages: bool = Field(
        True, description="Also flag titles whose audio includes a learning language."
    )

    @field_validator("native_language")
    @classmethod
    def _check_native(cls, value: str) -> str:
        return _code(value)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        codes = [item.code for item in self.learning_languages]
        if len(set(codes)) != len(codes):
            raise ValueError("each learning language may be listed once")
        if self.native_language in codes:
            raise ValueError("the native language cannot also be a learning language")
        return self

    def learning(self, code: str) -> LearningLanguage | None:
        return next((item for item in self.learning_languages if item.code == code), None)


NAME = "languages"
TITLE = "Languages"
TAB = "languages"
ORDER = 10
MODEL = LanguagesSettings
