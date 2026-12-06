import logging

import pytest

from parlarr.core import redact as redact_module
from parlarr.core.redact import MASK, RedactingFilter, redact, register_secret


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact_module, "_secrets", set())
    monkeypatch.setattr(redact_module, "_secret_pattern", None)


def test_registered_secrets_are_masked_longest_first() -> None:
    register_secret("abcd1234")
    register_secret("abcd1234efgh")
    register_secret("abcd1234")  # registering twice is harmless
    assert redact("key abcd1234efgh and abcd1234.") == f"key {MASK} and {MASK}."


def test_short_and_empty_secrets_are_ignored() -> None:
    register_secret("")
    register_secret(None)
    register_secret("abc")
    assert redact("abc abc") == "abc abc"


def test_secret_with_regex_characters() -> None:
    register_secret("p@ss.w*rd(1)")
    assert redact("login p@ss.w*rd(1) ok") == f"login {MASK} ok"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("GET /api/v3/series?apikey=0123abcd&page=1", f"GET /api/v3/series?apikey={MASK}&page=1"),
        ("url?api_key=s3cr3t#frag", f"url?api_key={MASK}#frag"),
        ("?token=t0k3n", f"?token={MASK}"),
        ("?access_token=t0k3n", f"?access_token={MASK}"),
        ("?APIKEY=XYZ", f"?APIKEY={MASK}"),
        ("X-Api-Key: 0123456789abcdef", f"X-Api-Key: {MASK}"),
        ("{'X-Api-Key': 'abcdef', 'Accept': '*/*'}", f"{{'X-Api-Key': '{MASK}', 'Accept': '*/*'}}"),
        ('{"authorization": "Basic dXNlcjpwYXNz"}', f'{{"authorization": "{MASK}"}}'),
        ("Authorization: Bearer abc.def-ghi", f"Authorization: {MASK}"),
        ("[('x-api-key', 'abcdef123456')]", f"[('x-api-key', '{MASK}')]"),
        (
            "[(b'x-api-key', b'abcdef'), (b'Authorization', b'Basic eA==')]",
            f"[(b'x-api-key', b'{MASK}'), (b'Authorization', b'{MASK}')]",
        ),
        ("sent bearer abc.def_ghi== upstream", f"sent bearer {MASK} upstream"),
        ("http://user:pa55@sonarr:8989/api", f"http://{MASK}@sonarr:8989/api"),
        ("https://token@host/x", f"https://{MASK}@host/x"),
        (
            "nothing secret here: http://sonarr:8989/a@b",
            "nothing secret here: http://sonarr:8989/a@b",
        ),
        ("monkey=banana", "monkey=banana"),
        ("X-Gotify-Key: g0t1fy", f"X-Gotify-Key: {MASK}"),
        ("{'X-Plex-Token': 'pl3x'}", f"{{'X-Plex-Token': '{MASK}'}}"),
        ("[(b'x-emby-token', b'3mby')]", f"[(b'x-emby-token', b'{MASK}')]"),
        # A Telegram token shorter than the 4-character floor is still masked in its path.
        (
            "POST https://api.telegram.org/bot1:Q/sendMessage",
            f"POST https://api.telegram.org/bot{MASK}/sendMessage",
        ),
        ("GET /bottles/bot-names/x", "GET /bottles/bot-names/x"),
    ],
)
def test_patterns(text: str, expected: str) -> None:
    assert redact(text) == expected


def test_logging_filter_redacts_message_args_and_traceback() -> None:
    register_secret("supersecretvalue")
    records: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    handler = Collect()
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("parlarr.test.redact")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        logger.warning("calling %s with %s", "http://x/?apikey=abc", "supersecretvalue")
        try:
            raise RuntimeError("failed with supersecretvalue")
        except RuntimeError:
            logger.exception("boom")
        logger.warning("stack", stack_info=True, extra={"unused": "supersecretvalue"})
    finally:
        logger.removeHandler(handler)
    assert records[0] == f"calling http://x/?apikey={MASK} with {MASK}"
    assert "supersecretvalue" not in records[1]
    assert f"RuntimeError: failed with {MASK}" in records[1]
    assert records[2].startswith("stack\nStack (most recent call last)")
    assert all("supersecretvalue" not in r for r in records)


def test_logging_filter_redacts_unformattable_records() -> None:
    """A bad format string must not hand the raw arguments to Handler.handleError."""
    register_secret("sk-ant-SECRET123")
    record = logging.LogRecord(
        "x", logging.INFO, __file__, 1, "key %s and %d", ("sk-ant-SECRET123",), None
    )
    assert RedactingFilter().filter(record) is True
    assert record.args is None
    assert "sk-ant-SECRET123" not in record.msg
    assert record.msg == f"key %s and %d (unformattable arguments: ('{MASK}',))"
    assert record.getMessage() == record.msg  # the handler can now format it


# Issue #96: the parts of URL secrets, notification tokens, percent-encoding and log searches.

HOOK_ID = "104857600012345678"
HOOK_TOKEN = "Inv3nted-Hook_Tok3nAbCdEfGh"
THREAD = "2718281828459"
DISCORD = f"https://discord.com/api/webhooks/{HOOK_ID}/{HOOK_TOKEN}?thread_id={THREAD}&wait=true"


def test_parts_of_a_secret_url_are_masked_on_their_own() -> None:
    register_secret(DISCORD)
    assert redact(f"POST {DISCORD}") == f"POST {MASK}"
    normalised = f"https://DISCORD.com:443/api/webhooks/{HOOK_ID}/{HOOK_TOKEN}"
    assert redact(normalised) == f"https://DISCORD.com:443/api/webhooks/{MASK}/{MASK}"
    assert redact(f"Discord said: unknown webhook {HOOK_TOKEN}") == (
        f"Discord said: unknown webhook {MASK}"
    )
    assert redact(f"thread {THREAD} not found") == f"thread {MASK} not found"


def test_ordinary_words_and_host_names_of_a_secret_url_stay_readable() -> None:
    register_secret(DISCORD)
    register_secret("json://192.168.1.20/notify-parlarr?format=markdown&overflow=truncate")
    register_secret("https://hooks.example.org/services/Notifications/Parlarr-Events")
    register_secret(f"https://api.telegram.org/bot5512345678:{HOOK_TOKEN}/sendMessage")
    register_secret(f"https://example.webhook.office.com/webhookb2/x/IncomingWebhook/{HOOK_TOKEN}")
    text = (
        "api webhooks wait=true discord.com 192.168.1.20 notify-parlarr markdown truncate "
        "Notifications sent to Parlarr-Events; sendMessage IncomingWebhook"
    )
    assert redact(text) == text
    assert redact(f"POST /bot5512345678:{HOOK_TOKEN}/sendMessage").endswith(f"{MASK}/sendMessage")


def test_query_values_count_as_credentials_only_under_credential_names() -> None:
    """Issue #96: the whole parameter name must be a credential name, not just contain one."""
    register_secret("ntfy://ntfy.example.org/alerts?auth=token&priority=high")
    register_secret("https://hooks.example.org/x?author=Parlarr&design=dark&monkey=banana")
    register_secret("https://hooks.example.org/y?pass=correcthorse&api_key=plainword")
    text = "the token expired; Parlarr dark mode; banana high priority"
    assert redact(text) == text
    assert redact("correcthorse plainword") == f"{MASK} {MASK}"


def test_password_of_a_secret_url_is_masked_on_its_own() -> None:
    register_secret("mailto://bob:hunter22@mail.example.org?to=ops@example.org")
    register_secret("https://hooks.example.org/x?user=alice&pass=correcthorse")
    assert redact("login with hunter22 failed") == f"login with {MASK} failed"
    assert redact("password correcthorse") == f"password {MASK}"  # ?pass= reads like a word


def test_each_apprise_url_and_its_tokens_are_registered() -> None:
    urls = (
        "tgram://987654321:AAHInventedBotSecret42/12345\n"
        "pover://uQiRzpo4DXghDmr9QzzfQu27cmVRsG@aSuperInventedAppToken7, "
        "discord://4174216/JHMHI8qBe7bk2ZwO5U711o3dV_js"
    )
    register_secret(urls)
    for part in (
        "987654321",
        "AAHInventedBotSecret42",
        "uQiRzpo4DXghDmr9QzzfQu27cmVRsG",
        "aSuperInventedAppToken7",
        "JHMHI8qBe7bk2ZwO5U711o3dV_js",
        "discord://4174216/JHMHI8qBe7bk2ZwO5U711o3dV_js",
    ):
        assert redact(f"<{part}>") == f"<{MASK}>", part


def test_token_like_halves_of_a_notification_token_are_masked() -> None:
    register_secret("5512345678:AAFInventedTelegramSecret9x")
    assert redact("bot 5512345678 rejected") == f"bot {MASK} rejected"
    assert redact("token AAFInventedTelegramSecret9x") == f"token {MASK}"


def test_percent_encoded_secret_is_masked() -> None:
    """uvicorn quotes request paths (``:`` -> ``%3A``) and clients encode query values."""
    register_secret("4821:Qz7Kx")
    register_secret("p@ss w0rd!")
    assert (
        redact('"GET /api/v1/x/4821%3AQz7Kx HTTP/1.1" 404')
        == f'"GET /api/v1/x/{MASK} HTTP/1.1" 404'
    )
    assert redact("GET /x/4821%3aQz7Kx") == f"GET /x/{MASK}"
    assert redact("GET /x?q=p%40ss%20w0rd%21") == f"GET /x?q={MASK}"
    assert redact("progress 50% done") == "progress 50% done"  # no secret: text unchanged


def test_log_search_is_always_masked() -> None:
    """Whatever someone searches the logs for may be a secret, registered or not."""
    line = (
        '127.0.0.1:5 - "GET /api/v1/system/logs?level=info&search=hunter2%3Aplain&page=2 HTTP/1.1"'
    )
    assert redact(line) == (
        f'127.0.0.1:5 - "GET /api/v1/system/logs?level=info&search={MASK}&page=2 HTTP/1.1"'
    )
    assert redact("/parlarr/api/v1/system/logs?se%61rch=x&search=y") == (
        f"/parlarr/api/v1/system/logs?se%61rch={MASK}&search={MASK}"
    )
    assert redact("/api/v1/system/logs?search") == f"/api/v1/system/logs?search={MASK}"
    # uvicorn logs the raw query: quotes and "#" do not end the masked search.
    for raw in ("foo'hunter2xx", 'foo"hunter2xx', "foo#hunter2xx"):
        assert redact(f"GET /api/v1/system/logs?search={raw}&page=1 HTTP/1.1") == (
            f"GET /api/v1/system/logs?search={MASK}&page=1 HTTP/1.1"
        ), raw
    # Only the log endpoints: a library search stays readable.
    assert redact("GET /api/v1/titles?search=Lighthouse") == "GET /api/v1/titles?search=Lighthouse"
