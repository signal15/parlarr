"""Settings → Transliteration: line B behaviour shared by every language (01-architecture.md
section 6.2). Per-language on/off and scheme live in ``languages.learning_languages``."""

from typing import Literal

from pydantic import ConfigDict, Field

from parlarr.core.models import CamelModel

NAME = "transliteration"
TITLE = "Transliteration"
TAB = "transliteration"
ORDER = 10


class TransliterationSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    flag_disagreements: bool = Field(
        True,
        description="Flag a cue for review when the translation model's line B and the "
        "transliteration library disagree.",
    )
    llm_fallback: bool = Field(
        True,
        description="Use the translation model's line B when no transliteration library is "
        "installed for the language.",
    )
    stress_marks: bool = Field(
        False,
        description="Cyrillic: ask the translation model for stressed forms and show the stress "
        "on line B.",
    )
    vowel_restoration: Literal["llm", "none"] = Field(
        "llm",
        description="Arabic and Hebrew: ask the translation model for the vowel marks before "
        "transliterating (none: transliterate the letters as written).",
    )


MODEL = TransliterationSettings
