"""Settings section ``translation``: LLM providers, per-task models, request limits, prompt
templates and the price table (docs/design/01-architecture.md section 6.2, 02-contracts.md
section 4).

Section modules import only pydantic, the standard library and ``parlarr.core``, so the default
prompt templates live here and ``parlarr.translate.prompts`` re-exports them as
``DEFAULT_SYSTEM`` and ``DEFAULT_USER``.
"""

from string import Template
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, SecretStr, field_validator

from parlarr.core.models import CamelModel

NAME = "translation"
TITLE = "Translation"
TAB = "translation"
ORDER = 10

type ProviderName = Literal["anthropic", "openai_compatible"]

# Every placeholder the system and user templates may use (02-contracts.md section 4.5).
TEMPLATE_VARIABLES = (
    "source_language",
    "source_language_name",
    "target_language",
    "target_language_name",
    "title",
    "cue_count",
    "cues_json",
    "context_json",
    "translit_instructions",
    "vocalized_instructions",
    "reference_block",
    "schema_json",
)

# Port of the prototype's translation rules (spec section 5 "Translation", lessons 4 and 6).
DEFAULT_SYSTEM_TEMPLATE = """\
You translate $source_language_name subtitles into $target_language_name for language learners. \
The learner reads each cue word by word, with a literal gloss under every word, and then a \
natural $target_language_name translation of the whole line.

For every input cue, return one object in "cues" with the same "i":

1. Source fixes. The source text may come from subtitle files or speech recognition. Fix only \
obvious errors: typos, misheard words, misspelled names. Never rephrase, modernise or censor the \
line. Record each fix in "notes" as "original → fixed (reason)", for example \
"apartement → appartement (typo)". If you change nothing, "notes" is [].
2. "tokens": the corrected line split into words, in their original order. Punctuation stays \
attached to the word it follows; elisions and contractions stay one token ("c'est", "j'sais", \
"don't"). A free-standing punctuation mark (French " ?" or " !") is its own token. Split scripts \
written without spaces into words.
3. "lit": a literal, word-for-word $target_language_name gloss in source token order. Each item \
is {"gloss": "<one word>", "token": <index of the source token it translates, counting from 0>}. \
One token may have several glosses (one-to-many: "c'est" gives "it" and "is"), and one gloss may \
stand for several tokens by pointing at the first of them (many-to-one: "ne ... pas" gives one \
"not"). Tokens without a meaning of their own may have no gloss. Every "token" index must point \
at an existing token.
4. "natural": an idiomatic, conversational $target_language_name translation of the whole line, \
the way a native speaker would say it. Keep the tone, register, slang and swearing; do not soften \
or explain. Translate from the source line only: never copy or consult existing \
$target_language_name subtitles unless the request contains a reference block.
5. "translit" and "vocalized": fill them exactly as the request says.

Previous cues may be given as read-only context for continuity; never return them. Return \
exactly one object per input cue, no more and no fewer. Output only the JSON object.
"""

DEFAULT_USER_TEMPLATE = """\
Title: $title
Previous cues (read-only context):
$context_json
$reference_block
$translit_instructions
$vocalized_instructions

Translate these $cue_count cues:
$cues_json
"""

# Anthropic list prices per million tokens (USD) as of 2026-11; cache writes use the 5-minute
# rate (1.25 x input). Edit in Settings when prices change or to add other models.
DEFAULT_PRICE_TABLE: tuple[dict[str, Any], ...] = (
    {
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "input_per_mtok_usd": 2.0,
        "output_per_mtok_usd": 10.0,
        "cached_input_per_mtok_usd": 0.10,
        "cache_write_per_mtok_usd": 2.50,
    },
    {
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "input_per_mtok_usd": 4.0,
        "output_per_mtok_usd": 20.0,
        "cached_input_per_mtok_usd": 0.20,
        "cache_write_per_mtok_usd": 5.0,
    },
    {
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "input_per_mtok_usd": 0.10,
        "output_per_mtok_usd": 0.50,
        "cached_input_per_mtok_usd": 0.01,
        "cache_write_per_mtok_usd": 0.125,
    },
)


def check_template(template: str, *, required: tuple[str, ...] = ()) -> str:
    """Substitute sample values; reject unknown placeholders, a stray ``$`` and missing ones."""
    try:
        Template(template).substitute(dict.fromkeys(TEMPLATE_VARIABLES, "x"))
    except KeyError as exc:
        raise ValueError(f"unknown placeholder ${exc.args[0]}") from None
    except ValueError:
        raise ValueError("invalid placeholder; write a literal dollar sign as $$") from None
    identifiers = Template(template).get_identifiers()
    for name in required:
        if name not in identifiers:
            raise ValueError(f"the template must contain ${name}")
    return template


def _check_base_url(value: str) -> str:
    value = value.strip()
    if value and not value.lower().startswith(("http://", "https://")):
        raise ValueError("must be an http:// or https:// URL")
    return value


type BaseUrl = Annotated[str, AfterValidator(_check_base_url)]


class ModelRef(CamelModel):
    provider: ProviderName
    # A searchable list of the provider's models that still accepts a typed ID (issue #11).
    model: str = Field(min_length=1, json_schema_extra={"x-widget": "model-select"})


class ModelPrice(CamelModel):
    provider: ProviderName
    model: str = Field(
        min_length=1,
        description='Exact model id or a pattern such as "claude-sonnet-*" ("*" matches all).',
    )
    input_per_mtok_usd: float = Field(ge=0, allow_inf_nan=False)
    output_per_mtok_usd: float = Field(ge=0, allow_inf_nan=False)
    cached_input_per_mtok_usd: float | None = Field(None, ge=0, allow_inf_nan=False)  # None = input
    cache_write_per_mtok_usd: float | None = Field(None, ge=0, allow_inf_nan=False)  # None = input


class AnthropicProviderConfig(CamelModel):
    api_key: SecretStr | None = Field(None, description="Anthropic API key.")
    base_url: BaseUrl = Field("https://api.anthropic.com", description="Anthropic API base URL.")
    allow_link_local: bool = Field(
        False,
        description="Allow link-local and cloud metadata addresses for this connection.",
        json_schema_extra={"x-advanced": True},
    )


class OpenAICompatibleProviderConfig(CamelModel):
    base_url: BaseUrl = Field(
        "",
        description=(
            "Base URL of an OpenAI-compatible API, e.g. https://api.openai.com/v1 or "
            "http://ollama:11434/v1; /chat/completions is appended."
        ),
        # Notes under the field that models on a server in the local network cost nothing.
        json_schema_extra={"x-widget": "openai-base-url"},
    )
    api_key: SecretStr | None = Field(None, description="Sent as a bearer token; may be empty.")
    structured_output: Literal["auto", "json_schema", "tools", "prompt"] = Field(
        "auto",
        description="auto tries a JSON schema response format, then tool calling, then a prompt.",
    )
    allow_link_local: bool = Field(
        False,
        description="Allow link-local and cloud metadata addresses for this connection.",
        json_schema_extra={"x-advanced": True},
    )


class TaskModels(CamelModel):
    translation: ModelRef = Field(
        default_factory=lambda: ModelRef(provider="anthropic", model="claude-haiku-5-5"),
        description=(
            "Model that translates cues. If the gloss or alignment is not good enough for a "
            "language, choose claude-sonnet-5-5 in Settings → Translation."
        ),
    )
    fusion: ModelRef | None = Field(
        None, description="Model for hybrid fusion; empty uses the translation model."
    )
    review: ModelRef | None = Field(
        None,
        description="Model that retries cues that still fail; empty uses the translation model.",
    )


class TranslationSettings(CamelModel):
    anthropic: AnthropicProviderConfig = Field(
        default_factory=AnthropicProviderConfig,
        description="Anthropic (Claude) connection.",
        json_schema_extra={"x-group": "Anthropic"},
    )
    openai_compatible: OpenAICompatibleProviderConfig = Field(
        default_factory=OpenAICompatibleProviderConfig,
        description="OpenAI-compatible connection (OpenAI, OpenRouter, Ollama, LM Studio, vLLM).",
        json_schema_extra={"x-group": "OpenAI-compatible"},
    )
    models: TaskModels = Field(
        default_factory=TaskModels,
        description="Model per task.",
        json_schema_extra={"x-group": "Models"},
    )
    temperature: float = Field(
        0.2,
        ge=0,
        le=2,
        description="Sampling temperature (OpenAI-compatible only; the Anthropic API fixes it).",
        json_schema_extra={"x-group": "Requests"},
    )
    max_output_tokens: int = Field(
        16000,
        ge=256,
        le=128000,
        description="Maximum output tokens per request.",
        json_schema_extra={"x-group": "Requests", "x-advanced": True},
    )
    batch_size: int = Field(
        40, ge=5, le=200, description="Cues per batch.", json_schema_extra={"x-group": "Requests"}
    )
    concurrency: int = Field(
        2,
        ge=1,
        le=16,
        description="Batches of one job translated in parallel.",
        json_schema_extra={"x-group": "Requests"},
    )
    request_timeout_s: int = Field(
        300,
        ge=10,
        le=1800,
        description="Timeout of one request.",
        json_schema_extra={"x-group": "Requests", "x-unit": "s", "x-advanced": True},
    )
    retries: int = Field(
        3,
        ge=0,
        le=10,
        description="Retries of a request after a rate limit, server error or timeout.",
        json_schema_extra={"x-group": "Requests", "x-advanced": True},
    )
    repair_attempts: int = Field(
        2,
        ge=0,
        le=5,
        description="Re-requests per batch when an answer fails validation.",
        json_schema_extra={"x-group": "Requests", "x-advanced": True},
    )
    context_cues: int = Field(
        3,
        ge=0,
        le=10,
        description="Previous cues sent as read-only context.",
        json_schema_extra={"x-group": "Requests"},
    )
    reference_mode: bool = Field(
        False,
        description=(
            "Let the model consult existing native-language subtitles for the natural line. "
            "Off: they are never sent."
        ),
        json_schema_extra={"x-group": "Prompts"},
    )
    system_template: str = Field(
        DEFAULT_SYSTEM_TEMPLATE,
        description="System prompt ($name placeholders; write $$ for a dollar sign).",
        json_schema_extra={"x-group": "Prompts", "x-widget": "prompt"},
    )
    user_template: str = Field(
        DEFAULT_USER_TEMPLATE,
        description="User message for each batch; must contain $cues_json.",
        json_schema_extra={"x-group": "Prompts", "x-widget": "prompt"},
    )
    price_table: list[ModelPrice] = Field(
        default_factory=lambda: [ModelPrice.model_validate(p) for p in DEFAULT_PRICE_TABLE],
        description="Prices per million tokens, used for estimates and budgets.",
        json_schema_extra={"x-group": "Costs", "x-widget": "price-table"},
    )

    @field_validator("system_template")
    @classmethod
    def _system(cls, value: str) -> str:
        return check_template(value)

    @field_validator("user_template")
    @classmethod
    def _user(cls, value: str) -> str:
        return check_template(value, required=("cues_json",))


MODEL = TranslationSettings
