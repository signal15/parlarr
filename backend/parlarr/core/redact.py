"""Secret redaction for logs, error messages and anything else that leaves the process."""

import logging
import re
import threading
from collections.abc import Iterable
from urllib.parse import parse_qsl, quote, unquote, unquote_plus, urlsplit

MASK = "***"
_MIN_SECRET_LENGTH = 4  # shorter values would mask ordinary words all over the logs
# The parts of a secret (URL path segments, query values, the halves of a Telegram
# "<bot id>:<token>") are registered on their own when they look like tokens: at least this
# long, not a word or host name ("webhooks", "Notifications", "discord.com") that also turns up
# in ordinary log lines, and holding a digit unless they are long ("sendMessage" and
# "IncomingWebhook" are API words, not tokens).
# ponytail: a word-or-host heuristic; an all-lowercase dotted token ("ab12.cd34") reads as a host
# name, and a short token without a digit reads as a word, so both are masked only inside their
# whole secret. Add an entropy test if such tokens show up.
_MIN_PART_LENGTH = 8
_LONG_PART_LENGTH = 20
_PART_SEPARATORS = re.compile(r"[\s/:?#\[\]@&=;,]+")
_PLAIN = re.compile(r"[a-z]+(?:[-_][a-z]+)*|(?:[a-z0-9-]+\.)+[a-z0-9-]+")
_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s,]+")
# Query values under these names are secrets even when they read like words (?pass=...). The
# whole name must match ("api_key", "access_token"), so "author", "monkey" and "design" do not;
# a bare "auth" does not either, since ntfy's ?auth= carries a long token-like value anyway.
_CREDENTIAL_NAME = re.compile(
    r"(?i)(?:.*[_-])?(?:pass(?:word|wd)?|secret|(?:api_?)?key|token|sig(?:nature)?)"
)
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^/\s@]+)@")
# The query of a log-viewer request: what someone searches the logs for may be a secret. It
# runs to the next whitespace: uvicorn logs the raw query, which may hold quotes or "#".
_LOG_QUERY = re.compile(r"""(/system/logs[^\s?#"']*\?)(\S+)""")
_FREE_TEXT_PARAMS = {"search"}
_HEADERS = "x-api-key|authorization|x-gotify-key|x-emby-token|x-plex-token"

_lock = threading.Lock()
_secrets: set[str] = set()
_secret_pattern: re.Pattern[str] | None = None

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # scheme://user:password@host -> scheme://***@host
    (_USERINFO, rf"\1{MASK}@"),
    # API key and token headers, as raw header lines or in dict and JSON reprs
    (
        re.compile(rf"""(?i)(["']?\b(?:{_HEADERS})["']?\s*[:=]\s*["']?)[^"'\r\n,}}]+"""),
        rf"\1{MASK}",
    ),
    # The same headers as (name, value) pairs: ASGI scopes and Headers reprs, str or bytes
    (
        re.compile(rf"""(?i)(b?["'](?:{_HEADERS})["']\s*,\s*b?["'])[^"']+"""),
        rf"\1{MASK}",
    ),
    (re.compile(r"(?i)\b(bearer\s+)[a-z0-9\-._~+/]+=*"), rf"\1{MASK}"),
    # apikey=, api_key= and token= values (also access_token=, refresh_token=, ...)
    (re.compile(r"""(?i)(?<![a-z0-9])((?:apikey|api_key|token)=)[^&#\s"']+"""), rf"\1{MASK}"),
    # Telegram Bot API paths (/bot<id>:<token>/sendMessage), whatever the token's length
    (re.compile(r"""(/bot)\d+:[^/\s?#"']+"""), rf"\1{MASK}"),
)


def _token_like(part: str) -> bool:
    if len(part) < _MIN_PART_LENGTH or _PLAIN.fullmatch(part[:1].lower() + part[1:]):
        return False
    return len(part) >= _LONG_PART_LENGTH or any(char.isdigit() for char in part)


def register_secret(value: str | None) -> None:
    """Add a secret value (API key, password, token, secret URL) to the process-wide redaction
    list, with the parts of it that must not leak on their own: each URL in the value, the
    password of its userinfo, query values under credential names, and every token-like part
    (a path segment, a query value, either half of an ``id:token`` pair), also percent-decoded
    and percent-encoded."""
    global _secret_pattern
    if not value:
        return
    found = {value}
    for url in _URL.findall(value):
        found.add(url)
        if userinfo := _USERINFO.match(url):
            found.add(userinfo[2].partition(":")[2])
        query = url.partition("?")[2].partition("#")[0]
        found.update(v for k, v in parse_qsl(query) if _CREDENTIAL_NAME.fullmatch(k))
    found |= {unquote(item) for item in found}
    found |= {quote(item, safe="") for item in found}  # as uvicorn logs it in a request path
    found = {item for item in found if len(item) >= _MIN_SECRET_LENGTH}
    found.update(filter(_token_like, _PART_SEPARATORS.split(f"{value} {unquote(value)}")))
    with _lock:
        if not found <= _secrets:
            _secrets.update(found)
            ordered = sorted(_secrets, key=len, reverse=True)  # longest first: no partial leaks
            _secret_pattern = re.compile("|".join(map(re.escape, ordered)))


def _mask_log_query(match: re.Match[str]) -> str:
    params = match[2].split("&")
    for index, param in enumerate(params):
        name = param.partition("=")[0]
        if unquote_plus(name).lower() in _FREE_TEXT_PARAMS:
            params[index] = f"{name}={MASK}"
    return match[1] + "&".join(params)


def _redact(text: str) -> str:
    pattern = _secret_pattern
    if pattern is not None:
        text = pattern.sub(MASK, text)
    for regex, replacement in _PATTERNS:
        text = regex.sub(replacement, text)
    return _LOG_QUERY.sub(_mask_log_query, text)


def redact(text: str) -> str:
    """Mask registered secrets and well-known credential patterns in ``text``.

    A secret that is there only percent-encoded (uvicorn quotes request paths, so ``id:token``
    is logged as ``id%3Atoken``; clients encode query values) is found in the decoded text,
    which is then returned instead, masked.
    """
    masked = _redact(text)
    if "%" in masked:
        decoded = unquote(masked)
        redecoded = _redact(decoded)
        if redecoded != decoded:
            return redecoded
    return masked


def url_parts_pattern(
    values: Iterable[str | None], keep: Iterable[str] = ()
) -> re.Pattern[str] | None:
    """The path segments, query values and userinfo of every URL in ``values`` (Apprise holds
    one per line), and the host of non-HTTP URLs (``discord://id/token``), as whole words in any
    case, plain or after a percent-escape (``%2Fhook%2F<part>``). ``register_secret`` registers
    such parts on their own only when they look like tokens; this pattern masks a server's echo
    of its own secret URL in the answer to one call. Parts equal to a word of ``keep`` in any case
    (Parlarr's own service labels, such as ``Webhook`` for ``/webhook/<token>``) are left out."""
    parts: set[str] = set()
    for value in values:
        for word in (value or "").split():
            url = urlsplit(word)
            if not (url.scheme and url.netloc):
                continue
            parts.update(url.path.split("/"))
            parts.update(v for _, v in parse_qsl(url.query))
            parts.update(p for p in (url.username, url.password) if p)
            if url.scheme not in ("http", "https"):
                parts.add(url.netloc.rpartition("@")[2])
    parts |= {unquote(part) for part in parts}
    kept = {word.casefold() for word in keep}
    found = sorted(
        (p for p in parts if len(p) >= _MIN_SECRET_LENGTH and p.casefold() not in kept),
        key=len,
        reverse=True,
    )
    if not found:
        return None
    before = r"(?:(?<![A-Za-z0-9])|(?<=%[0-9A-Fa-f]{2}))"
    words = "|".join(map(re.escape, found))
    return re.compile(rf"{before}(?:{words})(?![A-Za-z0-9])", re.IGNORECASE)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts the formatted message, traceback and stack of each record.

    Attach it to handlers (not loggers) so records from every logger pass through it.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            # A bad format string. Keep the raw parts, redacted, instead of leaving them for
            # Handler.handleError, which would print the unredacted arguments to stderr.
            message = f"{record.msg} (unformattable arguments: {record.args!r})"
        record.msg, record.args = redact(message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True
