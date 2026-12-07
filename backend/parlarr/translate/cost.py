"""Token and cost estimation from the editable price table (docs/design/02-contracts.md
section 4.6, spec section 1 lesson 10).

Estimate formula (constants below, calibrated against the prototype: 1,400 cues on a
Sonnet-class model came to about 270k tokens):

    t      = tokens of an average cue = avg_chars * tokens-per-character of the source script
    words  = WORDS_PER_TOKEN * t
    batches = ceil(cues / batch_size)
    input  = batches * (system + user template + context_cues * (CUE_IN + 2 t))
             + cues * (CUE_IN + t)
    output = cues * (CUE_OUT + 2 t + words * LIT_PAIR)          (+ cues * (t + words) with translit)
    hybrid adds the fusion pass: batches * FUSION_SYSTEM + cues * (CUE_IN + 2 t) in,
           cues * (CUE_IN + t) out, priced with models.fusion (else the translation model)

Prompt caching is ignored, which raises the input estimate. Thinking tokens are not modelled:
they are billed as output, and Anthropic requests keep them small with effort ``low``
(providers/anthropic.py), but a model that thinks at length can exceed the estimate, so the
estimate is not an upper bound. The shown range is 0.7x to 1.5x.
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import socket
from decimal import ROUND_HALF_UP, Decimal
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

# _blocked_reason is the outbound policy's address classification; reused, not copied.
from parlarr.core.http import IPAddress, OutboundPolicy, _blocked_reason
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.scripts import Script, script_of
from parlarr.settings.sections.translation import ModelPrice, ModelRef, TranslationSettings
from parlarr.translate.base import TokenUsage

CHARS_PER_TOKEN_ALPHABETIC = 3.2  # Latin, Cyrillic, Greek, Arabic, Hebrew, ... and punctuation
TOKENS_PER_CHAR_CJK = 1.2  # Han, Hiragana, Katakana, Hangul
CHARS_PER_TOKEN_OTHER = 2.0  # Indic, Thai and other scripts with many combining marks
CJK = frozenset({Script.HAN, Script.HIRAGANA, Script.KATAKANA, Script.HANGUL})
ALPHABETIC = frozenset(
    {Script.LATIN, Script.CYRILLIC, Script.GREEK, Script.ARABIC, Script.HEBREW}
    | {Script.ARMENIAN, Script.GEORGIAN}
)

WORDS_PER_TOKEN = 0.5  # source words per source token
CUE_IN = 10  # JSON around one input or context cue: {"i": n, "text": ""}
CUE_OUT = 30  # keys and punctuation of one answer object
LIT_PAIR = 12  # one {"gloss": "...", "token": n} item
FUSION_SYSTEM = 600  # fusion system prompt and instructions per batch
CUES_PER_MINUTE = 14
DEFAULT_CUE_COUNT = 1400
LOW_FACTOR = 0.7
HIGH_FACTOR = 1.5


_PUBLIC_ONLY = OutboundPolicy(allow_loopback=False, allow_private=False)
_local_hosts: dict[str, bool] = {}  # host name -> resolves only to local addresses


def _on_lan(ip: IPAddress) -> bool:
    """Loopback or private network (RFC 1918, IPv6 ULA, carrier-grade NAT): refused by a
    public-only policy, allowed by the default one, which still refuses link-local, cloud
    metadata, multicast and unspecified addresses. 6to4 and Teredo addresses carry a public
    IPv4 address and route to that host, so they are never local, although the standard
    library counts their ranges as private."""
    if isinstance(ip, ipaddress.IPv6Address) and (ip.sixtofour or ip.teredo):
        return False
    return (
        _blocked_reason(ip, _PUBLIC_ONLY) is not None
        and _blocked_reason(ip, OutboundPolicy()) is None
    )


def _host(base_url: str) -> tuple[str | None, bool | None]:
    """(host name to resolve, None) or (None, the answer for an IP literal or no host)."""
    try:
        host = urlsplit(base_url.strip()).hostname
    except ValueError:  # an unbalanced [ in the host
        return None, False
    if not host:
        return None, False
    try:
        return None, _on_lan(ipaddress.ip_address(host))
    except ValueError:
        return host, None


def _resolve(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        local = bool(infos) and all(_on_lan(ipaddress.ip_address(i[4][0])) for i in infos)
    except OSError, UnicodeError, ValueError:  # unresolvable, or not a valid name
        local = False
    _local_hosts[host] = local
    return local


def is_local_server(base_url: str) -> bool:
    """True when the host of ``base_url`` resolves only to loopback or private-network addresses:
    a server on the user's own network, such as a compose service named ``ollama``. A host that
    does not resolve is not local. Host names are answered from the cache that
    ``refresh_local_server`` keeps; one that was never resolved is resolved here, once."""
    host, answer = _host(base_url)
    if host is None:
        return bool(answer)
    if (cached := _local_hosts.get(host)) is not None:
        return cached
    # ponytail: a blocking lookup on a cache miss; the async entry points (job start, estimates,
    # system status, transliteration preview) refresh the cache in a worker thread first, so
    # only the CLI and code paths without one get here.
    return _resolve(host)


async def refresh_local_server(base_url: str) -> bool:
    """Resolve the host of ``base_url`` again, in a worker thread, and cache the answer for
    ``is_local_server``: the price lookups that follow (budget checks, the ledger, estimates)
    never wait for DNS on the event loop, and a server that came up since is seen."""
    host, answer = _host(base_url)
    if host is None:
        return bool(answer)
    return await asyncio.to_thread(_resolve, host)


def find_price(settings: TranslationSettings, ref: ModelRef) -> ModelPrice | None:
    """Exact (provider, model) row of ``settings.price_table`` first, then the longest matching
    fnmatch pattern for that provider. Without a row, a model on an OpenAI-compatible server on
    the local network (``is_local_server``) costs nothing: Ollama, LM Studio or vLLM on the
    user's own hardware. A row the user adds still wins."""
    candidates = [p for p in settings.price_table if p.provider == ref.provider]
    for price in candidates:
        if price.model == ref.model:
            return price
    matches = [p for p in candidates if fnmatchcase(ref.model, p.model)]
    found = max(matches, key=lambda p: len(p.model), default=None)
    if (
        found is None
        and ref.provider == "openai_compatible"
        and is_local_server(settings.openai_compatible.base_url)
    ):
        return ModelPrice(
            provider=ref.provider, model=ref.model, input_per_mtok_usd=0, output_per_mtok_usd=0
        )
    return found


def cost_microusd(usage: TokenUsage, price: ModelPrice) -> int:
    """(input - cached) * in + cached * cached_in + cache_write * write + output * out, per 1e6
    tokens, in micro-USD, rounded half up."""

    def rate(value: float | None) -> Decimal:
        return Decimal(str(price.input_per_mtok_usd if value is None else value))

    total = (
        (usage.input_tokens - usage.cached_input_tokens) * rate(price.input_per_mtok_usd)
        + usage.cached_input_tokens * rate(price.cached_input_per_mtok_usd)
        + usage.cache_write_tokens * rate(price.cache_write_per_mtok_usd)
        + usage.output_tokens * rate(price.output_per_mtok_usd)
    )
    # tokens / 1e6 * USD per Mtok * 1e6 micro-USD per USD = tokens * USD per Mtok
    return int(total.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _tokens_per_char(script: Script | None) -> float:
    if script in CJK:
        return TOKENS_PER_CHAR_CJK
    if script is None or script in ALPHABETIC:
        return 1 / CHARS_PER_TOKEN_ALPHABETIC
    return 1 / CHARS_PER_TOKEN_OTHER


def estimate_tokens(text: str) -> int:
    """Heuristic: alphabetic scripts ~3.2 chars/token, Han/Kana/Hangul ~1.2 tokens/char, others
    ~2 chars/token; spaces, digits and punctuation count as alphabetic."""
    return math.ceil(sum(_tokens_per_char(script_of(char)) for char in text))


def estimate_cue_count(duration_ms: int | None, known_cue_count: int | None) -> int:
    """known_cue_count, else 14 cues per minute of runtime, else 1,400."""
    if known_cue_count is not None:
        return known_cue_count
    if duration_ms is not None and duration_ms > 0:
        return max(1, round(duration_ms / 60_000 * CUES_PER_MINUTE))
    return DEFAULT_CUE_COUNT


class CostEstimate(CamelModel):
    cue_count: int
    batches: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None if no price
    low_usd: float | None  # cost * 0.7
    high_usd: float | None  # cost * 1.5
    model: str
    price_known: bool


def _cue_tokens(avg_chars: float, source_language: str | None) -> float:
    language = get_language(source_language) if source_language else None
    return max(avg_chars, 0.0) * _tokens_per_char(language.script if language else None)


def _translation_usage(
    cues: int, t: float, settings: TranslationSettings, translit: bool
) -> tuple[int, TokenUsage]:
    batches = math.ceil(cues / settings.batch_size)
    words = WORDS_PER_TOKEN * t
    per_batch = (
        estimate_tokens(settings.system_template)
        + estimate_tokens(settings.user_template)
        + settings.context_cues * (CUE_IN + 2 * t)
    )
    per_cue_out = CUE_OUT + 2 * t + words * LIT_PAIR + ((t + words) if translit else 0)
    return batches, TokenUsage(
        input_tokens=math.ceil(batches * per_batch + cues * (CUE_IN + t)),
        output_tokens=math.ceil(cues * per_cue_out),
    )


def _fusion_usage(cues: int, t: float, settings: TranslationSettings) -> TokenUsage:
    batches = math.ceil(cues / settings.batch_size)
    return TokenUsage(
        input_tokens=math.ceil(batches * FUSION_SYSTEM + cues * (CUE_IN + 2 * t)),
        output_tokens=math.ceil(cues * (CUE_IN + t)),
    )


def estimate_translation(
    *,
    cue_count: int,
    avg_chars: float,
    settings: TranslationSettings,
    translit: bool,
    hybrid: bool,
    source_language: str | None = None,
) -> CostEstimate:
    """Per batch: system prompt + context + cues in; per cue structured output out. hybrid adds
    the fusion pass (both texts in, corrected text out) with models.fusion. ``source_language``
    (optional) picks the tokens-per-character ratio of its script; alphabetic otherwise."""
    t = _cue_tokens(avg_chars, source_language)
    ref = settings.models.translation
    batches, usage = _translation_usage(cue_count, t, settings, translit)
    parts = [(usage, ref)]
    if hybrid:
        parts.append((_fusion_usage(cue_count, t, settings), settings.models.fusion or ref))
    prices = [find_price(settings, part_ref) for _, part_ref in parts]
    known = all(price is not None for price in prices)
    cost = (
        sum(cost_microusd(u, p) for (u, _), p in zip(parts, prices, strict=True) if p) / 1e6
        if known
        else None
    )
    return CostEstimate(
        cue_count=cue_count,
        batches=batches,
        input_tokens=sum(u.input_tokens for u, _ in parts),
        output_tokens=sum(u.output_tokens for u, _ in parts),
        cost_usd=cost,
        low_usd=None if cost is None else cost * LOW_FACTOR,
        high_usd=None if cost is None else cost * HIGH_FACTOR,
        model=ref.model,
        price_known=known,
    )


def estimate_remaining_microusd(
    *,
    remaining_cues: int,
    avg_chars: float,
    settings: TranslationSettings,
    ref: ModelRef,
    translit: bool,
    source_language: str | None = None,
) -> int | None:
    """Estimate for the rest of a running stage (budget check before each batch)."""
    price = find_price(settings, ref)
    if price is None:
        return None
    if remaining_cues <= 0:
        return 0
    t = _cue_tokens(avg_chars, source_language)
    _, usage = _translation_usage(remaining_cues, t, settings, translit)
    return cost_microusd(usage, price)
