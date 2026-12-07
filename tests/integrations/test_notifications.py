"""Notifications: every kind against its mock, event toggles, redaction, retries, e-mail
(02-contracts.md sections 11.5 and 11.6)."""

from __future__ import annotations

import json
import smtplib
import socket
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from typing import Any, cast

import anyio
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from parlarr.core import events
from parlarr.core.health import CheckResult
from parlarr.core.redact import register_secret
from parlarr.integrations import notifications, subscribers
from parlarr.integrations.connections import KINDS, store
from parlarr.integrations.notifications import (
    AppriseConfig,
    AppriseNotifier,
    EmailConfig,
    EmailNotifier,
    Notification,
    NotificationEvent,
    Notifier,
    format_usd,
)
from tests.mocks.base import RecordedCall
from tests.mocks.notify import DISCORD_429, GOTIFY_TOKEN, NTFY_TOKEN, TELEGRAM_TOKEN, NotifyMock
from tests.plugins.app import SetupDone, make_client
from tests.plugins.integrations import SMTP_AUTH
from tests.plugins.jobs import wait_until

pytestmark = pytest.mark.anyio

HTTP_KINDS = ("webhook", "discord", "telegram", "ntfy", "gotify", "apprise")
DISCORD_TOKEN = "discord-webhook-secret-token"
APPRISE_URLS = "mailto://user:apprise-secret-pass@example.com\njson://notify.example.com/hook"
LEAKED_KEY = "sk-invented-provider-key-0123456789"
VIDEO = "/media/films/Invented Film (2021)/Invented Film (2021).mkv"

# Recorded path of each kind's delivery request.
PATHS = {
    "webhook": "/hook/parlarr",
    "discord": "/api/webhooks/1/*",
    "telegram": "/bot*/sendMessage",
    "ntfy": "/",
    "gotify": "/message",
    "apprise": "/notify/",
}


def good_config(kind: str, url: str) -> dict[str, Any]:
    return {
        "webhook": {"url": f"{url}/hook/parlarr"},
        "discord": {"webhookUrl": f"{url}/api/webhooks/1/{DISCORD_TOKEN}"},
        "telegram": {"botToken": TELEGRAM_TOKEN, "chatId": "42", "apiBaseUrl": url},
        "ntfy": {"serverUrl": url, "topic": "parlarr", "accessToken": NTFY_TOKEN},
        "gotify": {"serverUrl": url, "appToken": GOTIFY_TOKEN},
        "apprise": {"serverUrl": url, "urls": APPRISE_URLS},
    }[kind]


def bad_config(kind: str, url: str) -> dict[str, Any]:
    return {
        "webhook": {"url": f"{url}/missing/route"},
        "discord": {"webhookUrl": f"{url}/api/webhooks/1"},
        "telegram": {"botToken": "999:wrong-telegram-token", "chatId": "42", "apiBaseUrl": url},
        "ntfy": {"serverUrl": url, "topic": "parlarr", "accessToken": "tk_wrongtoken"},
        "gotify": {"serverUrl": url, "appToken": "wrong-gotify-token"},
        "apprise": {"serverUrl": url, "urls": ""},
    }[kind]


SECRETS = [DISCORD_TOKEN, TELEGRAM_TOKEN, NTFY_TOKEN, GOTIFY_TOKEN, "apprise-secret-pass"]
AUTH_HEADERS = {"authorization", "x-gotify-key"}


def assert_no_leak(call: RecordedCall, own_secret_in_path: str | None = None) -> None:
    """No secret in the body, query or non-auth headers; in the path only the kind's own
    addressing secret (Telegram's bot token, Discord's webhook token) may appear."""
    body = call.body.decode()
    headers = {k: v for k, v in call.headers.items() if k not in AUTH_HEADERS}
    for secret in [*SECRETS, LEAKED_KEY]:
        if secret == "apprise-secret-pass" and call.path == "/notify/":
            continue  # Apprise URLs are the payload the Apprise API server needs
        assert secret not in body and secret not in json.dumps(call.query)
        assert secret not in json.dumps(headers)
        if secret != own_secret_in_path:
            assert secret not in call.path
    assert "/media/films" not in body  # paths appear as file names only


def job(type_: str = "generate", **fields: Any) -> events.JobEvent:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "id": 7,
        "type": type_,
        "lane": "media",
        "status": "completed",
        "priority": 0,
        "title": "Invented Film (2021) (fr)",
        "video_path": VIDEO,
        "language": "fr",
        "requested_by": "api",
        "attempt": 1,
        "max_attempts": 3,
        "current_stage": None,
        "progress": 1.0,
        "progress_message": None,
        "eta_seconds": None,
        "pause_reason": None,
        "error_code": None,
        "error_message": None,
        "cost_usd": 0.42,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "created_at": now,
        "started_at": now,
        "finished_at": now,
        "not_before": None,
    }
    return events.JobEvent(job=events.JobSummary.model_validate(values | fields))


def publish_all() -> None:
    bus, kinds = events.bus, events.EventType
    bus.publish(kinds.JOB_COMPLETED, job())
    bus.publish(kinds.JOB_COMPLETED, job("library_sync"))  # not a generate job: no message
    failure = f"cannot read {VIDEO}: provider said {LEAKED_KEY}"
    bus.publish(kinds.JOB_FAILED, job(status="failed", error_message=failure))
    bus.publish(
        kinds.BUDGET_CAP_REACHED,
        events.BudgetCapReached(
            scope="daily", limit_usd=5.0, spent_usd=5.1, estimate_usd=None, job_id=7, job_title="X"
        ),
    )
    bus.publish(
        kinds.RECOMMENDATIONS_NEW,
        events.RecommendationsNew(
            count=1,
            items=[
                events.RecommendationItem(
                    title_kind="movie", title_id=1, title="El Faro de Papel", language="es", score=1
                )
            ],
        ),
    )


@pytest.fixture
async def running(job_db: None) -> AsyncIterator[None]:
    register_secret(LEAKED_KEY)
    await subscribers.start()
    try:
        yield
    finally:
        await wait_until(_idle)
        await subscribers.stop()


async def _idle() -> bool:
    return not events.bus._tasks


def text_of(kind: str, call: RecordedCall) -> str:
    data = call.json()
    match kind:
        case "discord":
            return f"{data['embeds'][0]['title']} {data['embeds'][0]['description']}"
        case "telegram":
            return str(data["text"])
        case "apprise":
            return f"{data['title']} {data['body']}"
        case _:
            return f"{data['title']} {data['message']}"


@pytest.mark.parametrize("kind", HTTP_KINDS)
async def test_each_kind_delivers_the_events_its_toggles_allow(
    kind: str, running: None, notify_mock: NotifyMock, notify_url: str
) -> None:
    """Acceptance 4: job completed, budget cap and recommendations are on; job failed is off."""
    toggles = {"onJobFailed": False, "onNewRecommendations": True}
    await store.create(kind, kind, True, good_config(kind, notify_url) | toggles)
    await store.create(kind, f"{kind} off", False, good_config(kind, notify_url))  # disabled
    publish_all()
    await wait_until(_idle)
    calls = notify_mock.calls_to("POST", PATHS[kind])
    texts = sorted(text_of(kind, call) for call in calls)
    assert len(texts) == 3, texts
    assert any(t.startswith("Budget cap reached") for t in texts)
    assert any("New recommendations" in t and "El Faro de Papel" in t for t in texts)
    assert any("Subtitles ready: Invented Film (2021) (fr)" in t for t in texts)
    own = {"telegram": TELEGRAM_TOKEN, "discord": DISCORD_TOKEN}.get(kind)
    for call in calls:
        assert_no_leak(call, own)


@pytest.mark.parametrize("kind", HTTP_KINDS)
async def test_failed_job_message_is_redacted_and_names_the_file_only(
    kind: str, running: None, notify_mock: NotifyMock, notify_url: str
) -> None:
    await store.create(kind, kind, True, good_config(kind, notify_url))
    failure = f"cannot read {VIDEO}: provider said {LEAKED_KEY}"
    events.bus.publish(events.EventType.JOB_FAILED, job(status="failed", error_message=failure))
    await wait_until(_idle)
    (call,) = notify_mock.calls_to("POST", PATHS[kind])
    text = text_of(kind, call)
    assert "Subtitles failed: Invented Film (2021) (fr)" in text
    assert "cannot read Invented Film (2021).mkv" in text and "***" in text
    assert_no_leak(call, {"telegram": TELEGRAM_TOKEN, "discord": DISCORD_TOKEN}.get(kind))


async def test_budget_cap_message_keeps_sub_cent_amounts_and_names_the_estimate(
    running: None, notify_mock: NotifyMock, notify_url: str
) -> None:
    """Issue #131: a $0.001 cap read "$0.00 spent of $0.00" and left out the estimate that
    tripped it; a job's sub-cent cost read "$0.00" too."""
    await store.create("webhook", "Hook", True, good_config("webhook", notify_url))
    caps = [
        events.BudgetCapReached(
            scope="daily",
            limit_usd=0.001,
            spent_usd=0.0004,
            estimate_usd=0.00075,
            job_id=7,
            job_title="Invented Film (2021) (fr)",
        ),
        # Already over the cap: the refusal carries a zero estimate, which is left out.
        events.BudgetCapReached(
            scope="job",
            limit_usd=0.001,
            spent_usd=0.0012,
            estimate_usd=0.0,
            job_id=7,
            job_title=None,
        ),
        events.BudgetCapReached(
            scope="price_unknown",
            limit_usd=None,
            spent_usd=0.0,
            estimate_usd=None,
            job_id=7,
            job_title=None,
            model="invented-model",  # issue #10: the message names it
        ),
    ]
    for cap in caps:
        events.bus.publish(events.EventType.BUDGET_CAP_REACHED, cap)
        await wait_until(_idle)
    events.bus.publish(events.EventType.JOB_COMPLETED, job(cost_usd=0.0042))
    await wait_until(_idle)
    messages = [call.json()["message"] for call in notify_mock.calls_to("POST", PATHS["webhook"])]
    assert messages == [
        "Jobs are paused because of the daily budget: $0.0004 spent of $0.001, and the next"
        " step's estimate of $0.00075 would go over it. Paused job: Invented Film (2021) (fr).",
        "Jobs are paused because of the cost limit of one job: $0.0012 spent of $0.001.",
        "Jobs are paused because of a model without a known price (invented-model): $0.00 spent.",
        "Learning subtitles for Invented Film (2021) (fr) are ready (cost $0.0042).",
    ]


@pytest.mark.parametrize(
    ("usd", "text"),
    [
        (0.0, "$0.00"),
        (0.001, "$0.001"),
        (0.00042, "$0.00042"),
        (0.12345, "$0.1235"),
        (0.5, "$0.50"),
        (0.999999, "$1.00"),
        (5.1, "$5.10"),
        (1234.5, "$1,234.50"),
    ],
)
def test_format_usd_keeps_sub_cent_amounts(usd: float, text: str) -> None:
    """Issue #131: messages formatted with :.2f turned a $0.001 cap into "$0.00"."""
    assert format_usd(usd) == text


async def test_bodies_follow_each_service_format(notify_mock: NotifyMock, notify_url: str) -> None:
    note = Notification(
        event=NotificationEvent.JOB_COMPLETED, title="T", message="M", job_id=3, cost_usd=0.5
    )
    for kind in HTTP_KINDS:
        info = KINDS[kind]
        notifier = info.factory(info.model.model_validate(good_config(kind, notify_url)))
        try:
            await cast(Notifier, notifier).send(note)
        finally:
            await notifier.aclose()
    hook = notify_mock.calls_to("POST", "/hook/parlarr")[0].json()
    assert {k: hook[k] for k in ("app", "event", "title", "message", "jobId", "costUsd")} == {
        "app": "Parlarr",
        "event": "job_completed",
        "title": "T",
        "message": "M",
        "jobId": 3,
        "costUsd": 0.5,
    }
    assert hook["instanceName"] and hook["timestamp"]
    apprise = notify_mock.calls_to("POST", "/notify/")[0].json()
    assert apprise["type"] == "success" and apprise["urls"].count("://") == 2
    ntfy = notify_mock.calls_to("POST", "/")[0]
    assert ntfy.json()["topic"] == "parlarr" and ntfy.json()["priority"] == 3
    assert ntfy.headers["authorization"] == f"Bearer {NTFY_TOKEN}"
    gotify = notify_mock.calls_to("POST", "/message")[0]
    assert gotify.headers["x-gotify-key"] == GOTIFY_TOKEN and gotify.json()["priority"] == 5
    telegram = notify_mock.calls_to("POST", "/bot*/sendMessage")[0].json()
    assert telegram["chat_id"] == "42" and telegram["text"] == "T\n\nM"
    discord = notify_mock.calls_to("POST", "/api/webhooks/1/*")[0].json()
    assert discord["username"] == "Parlarr" and discord["embeds"][0]["title"] == "T"


async def test_rate_limited_discord_is_retried_after_retry_after(
    notify_mock: NotifyMock, notify_url: str
) -> None:
    notify_mock.fail("POST /api/webhooks/*", status=429, body=DISCORD_429)
    info = KINDS["discord"]
    notifier = info.factory(info.model.model_validate(good_config("discord", notify_url)))
    try:
        result = await notifier.check()
    finally:
        await notifier.aclose()
    assert result.ok, result.message
    assert len(notify_mock.calls_to("POST", "/api/webhooks/*")) == 2


@pytest.mark.parametrize("retry_after", ["nan", "inf", "-1"])
async def test_invalid_retry_after_header_falls_back_to_the_body(
    retry_after: str, notify_mock: NotifyMock, notify_url: str
) -> None:
    """Issue #111: ``Retry-After: nan`` made the retry sleep NaN seconds (ValueError), ``inf``
    the longest wait; an invalid header is ignored for Discord's ``retry_after`` field."""
    notify_mock.fail(
        "POST /api/webhooks/*", status=429, body=DISCORD_429, headers={"retry-after": retry_after}
    )
    info = KINDS["discord"]
    notifier = info.factory(info.model.model_validate(good_config("discord", notify_url)))
    try:
        with anyio.fail_after(5):  # the body asks for 0.1 s
            result = await notifier.check()
    finally:
        await notifier.aclose()
    assert result.ok, result.message
    assert len(notify_mock.calls_to("POST", "/api/webhooks/*")) == 2


@pytest.mark.parametrize("kind", HTTP_KINDS)
async def test_connection_test_endpoint_ok_and_failed(
    kind: str, app: FastAPI, setup_done: SetupDone, notify_mock: NotifyMock, notify_url: str
) -> None:
    """Acceptance 5 over HTTP: Test sends a test notification; a bad config reports failure."""
    async with make_client(app, api_key=setup_done.api_key) as http:
        body = {"kind": kind, "config": good_config(kind, notify_url)}
        ok = await http.post("/api/v1/connections/test", json=body)
        assert ok.status_code == 200 and ok.json()["ok"] is True, ok.text
        body = {"kind": kind, "config": bad_config(kind, notify_url)}
        failed = await http.post("/api/v1/connections/test", json=body)
        assert failed.status_code == 200 and failed.json()["ok"] is False
        assert not any(s in failed.text for s in SECRETS)
    assert any("test notification" in c.body.decode() for c in notify_mock.calls)


async def test_changed_server_without_secret_needs_the_secret_again(
    app: FastAPI, setup_done: SetupDone, notify_mock: NotifyMock, notify_url: str
) -> None:
    async with make_client(app, api_key=setup_done.api_key) as http:
        body = {"kind": "telegram", "name": "TG", "config": good_config("telegram", notify_url)}
        created = (await http.post("/api/v1/connections", json=body)).json()
        assert created["category"] == "notification" and created["config"]["botTokenSet"]
        assert created["config"]["botToken"] is None
        moved = {"chatId": "42", "apiBaseUrl": "http://127.0.0.2:9"}
        response = await http.post(
            "/api/v1/connections/test",
            json={"id": created["id"], "kind": "telegram", "config": moved},
        )
    assert response.status_code == 422
    assert notify_mock.calls == []


def secret_cases(url: str, smtp: tuple[str, int]) -> dict[str, tuple[dict[str, Any], str, str]]:
    """kind → (config without its secret, secret field, secret value) for every PR-13 kind."""
    email = {
        "smtpHost": smtp[0],
        "smtpPort": smtp[1],
        "security": "starttls",
        "username": SMTP_AUTH[0],
        "fromAddress": "parlarr@example.com",
        "toAddresses": ["learner@example.com"],
    }
    return {
        "bazarr": ({"baseUrl": url}, "apiKey", "bazarr-secret-key-0001"),
        "jellyfin": ({"baseUrl": url}, "apiKey", "jellyfin-secret-key-0001"),
        "emby": ({"baseUrl": url}, "apiKey", "emby-secret-key-0001"),
        "plex": ({"baseUrl": url}, "token", "plex-secret-token-0001"),
        "webhook": ({}, "url", f"{url}/hook/parlarr"),
        "discord": ({}, "webhookUrl", f"{url}/api/webhooks/1/{DISCORD_TOKEN}"),
        "telegram": ({"chatId": "42", "apiBaseUrl": url}, "botToken", TELEGRAM_TOKEN),
        "ntfy": ({"serverUrl": url, "topic": "parlarr"}, "accessToken", NTFY_TOKEN),
        "gotify": ({"serverUrl": url}, "appToken", GOTIFY_TOKEN),
        "email": (email, "password", SMTP_AUTH[1]),
        "apprise": ({"serverUrl": url}, "urls", APPRISE_URLS),
    }


def moved_destinations(kind: str, url: str) -> list[dict[str, Any]]:
    """Changes that point a kept secret somewhere else. Webhook and Discord have none: their
    URL is itself the secret, so a new URL is a new secret."""
    other = url.replace("127.0.0.1", "localhost")  # same mock, different origin
    field = {"bazarr": "baseUrl", "jellyfin": "baseUrl", "emby": "baseUrl", "plex": "baseUrl"}
    field |= {"telegram": "apiBaseUrl", "ntfy": "serverUrl", "gotify": "serverUrl"}
    field |= {"apprise": "serverUrl"}
    if kind in field:
        return [{field[kind]: other}]
    if kind == "email":  # the host, the port, or a downgrade to plain-text AUTH (security)
        return [{"smtpHost": "localhost"}, {"smtpPort": 2525}, {"security": "none"}]
    return []


@pytest.mark.parametrize(
    "kind",
    [
        "bazarr",
        "jellyfin",
        "emby",
        "plex",
        "webhook",
        "discord",
        "telegram",
        "ntfy",
        "gotify",
        "email",
        "apprise",
    ],
)
async def test_secrets_are_masked_kept_cleared_and_bound_to_their_destination(
    kind: str,
    app: FastAPI,
    setup_done: SetupDone,
    notify_mock: NotifyMock,
    notify_url: str,
    smtp_sink: tuple[str, int, list[EmailMessage]],
) -> None:
    """SEC-43 for every secret field PR-13 adds: GET masks it (``null`` plus ``<field>Set``),
    PUT without it keeps it and ``""`` clears it, and a Test or PUT that moves its destination
    without re-entering it is refused with 422 before any request is sent."""
    base, field, secret = secret_cases(notify_url, smtp_sink[:2])[kind]
    async with make_client(app, api_key=setup_done.api_key) as http:
        body = {"kind": kind, "name": "Secret", "config": base | {field: secret}}
        created = await http.post("/api/v1/connections", json=body)
        assert created.status_code == 201, created.text
        row_id = created.json()["id"]
        fetched = await http.get(f"/api/v1/connections/{row_id}")
        for response in (created, fetched):
            config = response.json()["config"]
            assert (config[field], config[f"{field}Set"]) == (None, True)
            assert secret not in response.text

        kept = await http.put(
            f"/api/v1/connections/{row_id}",
            json={"name": "Renamed", "enabled": True, "config": base},
        )
        assert kept.status_code == 200 and kept.json()["config"][f"{field}Set"], kept.text
        stored = (await store.get(row_id)).config
        assert getattr(stored, notifications_field(field)).get_secret_value() == secret

        for moved in moved_destinations(kind, notify_url):
            config = base | moved
            tested = await http.post(
                "/api/v1/connections/test", json={"id": row_id, "kind": kind, "config": config}
            )
            assert tested.status_code == 422, (moved, tested.text)
            assert tested.json()["code"] == "validation_error"
            put = await http.put(
                f"/api/v1/connections/{row_id}",
                json={"name": "Renamed", "enabled": True, "config": config},
            )
            assert put.status_code == 422, (moved, put.text)

        cleared = await http.put(
            f"/api/v1/connections/{row_id}",
            json={"name": "Renamed", "enabled": True, "config": base | {field: ""}},
        )
        assert cleared.status_code == 200 and not cleared.json()["config"][f"{field}Set"]
        assert getattr((await store.get(row_id)).config, notifications_field(field)) is None
    assert notify_mock.calls == [] and smtp_sink[2] == []


def notifications_field(alias: str) -> str:
    """Python attribute name of a camelCase config key."""
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in alias)


def test_config_validation() -> None:
    with pytest.raises(ValidationError):
        KINDS["webhook"].model.model_validate({"url": "file:///etc/passwd"})
    with pytest.raises(ValidationError):
        KINDS["ntfy"].model.model_validate({"topic": "../admin"})
    with pytest.raises(ValidationError):  # header injection
        EmailConfig.model_validate(
            {"smtpHost": "mail", "fromAddress": "a@b.c\r\nBcc: x@y.z", "toAddresses": ["d@e.f"]}
        )
    with pytest.raises(ValidationError):
        EmailConfig.model_validate(
            {"smtpHost": "mail:25", "fromAddress": "a@b.c", "toAddresses": ["d@e.f"]}
        )
    toggles = KINDS["gotify"].model.model_validate({"serverUrl": "http://g"})
    assert (toggles.on_job_completed, toggles.on_new_recommendations) == (True, False)


# --- e-mail ---


def email_config(host: str, port: int, **extra: Any) -> EmailConfig:
    return EmailConfig.model_validate(
        {
            "smtpHost": host,
            "smtpPort": port,
            "security": "none",
            "username": SMTP_AUTH[0],
            "password": SMTP_AUTH[1],
            "fromAddress": "Parlarr <parlarr@example.com>",
            "toAddresses": ["learner@example.com", "second@example.com"],
            **extra,
        }
    )


async def test_email_delivers_through_the_smtp_sink(
    smtp_sink: tuple[str, int, list[EmailMessage]],
) -> None:
    host, port, received = smtp_sink
    notifier = EmailNotifier(email_config(host, port))
    note = Notification(
        event=NotificationEvent.JOB_FAILED, title="Subtitles\nfailed", message=f"key {LEAKED_KEY}"
    )
    register_secret(LEAKED_KEY)
    await notifier.send(note)
    assert (await notifier.check()).ok
    first = received[0]
    assert first["Subject"] == "Subtitles failed"  # a newline cannot inject headers
    assert first["To"] == "learner@example.com, second@example.com"
    content = first.get_content()
    assert LEAKED_KEY not in content and "***" in content
    assert SMTP_AUTH[1] not in first.as_string()
    assert "test notification" in received[1]["Subject"]
    # Issue #176: RFC 5322 Date and a Message-ID in the sender's domain, read from the sink.
    for mail in received:
        sent = parsedate_to_datetime(mail["Date"])
        assert sent.tzinfo is not None and abs((datetime.now(UTC) - sent).total_seconds()) < 120
        assert mail["Message-ID"].startswith("<") and mail["Message-ID"].endswith("@example.com>")
    assert received[0]["Message-ID"] != received[1]["Message-ID"]


async def test_email_failures_are_reported(smtp_sink: tuple[str, int, list[EmailMessage]]) -> None:
    from tests.mocks.smtp import serve_smtp

    host, port, _ = smtp_sink
    wrong = EmailNotifier(email_config(host, port, password="wrong-password"))
    result = await wrong.check()
    # Issue #176: the server's reply, not smtplib's (535, b'5.7.8 Bad') tuple.
    assert result == CheckResult(ok=False, message="E-mail: the server answered 535 5.7.8 Bad")
    with serve_smtp(fail={"RCPT": 550}) as (host2, port2, received):
        rejected = await EmailNotifier(email_config(host2, port2, username="")).check()
    assert rejected == CheckResult(
        ok=False, message="E-mail: the server answered 550 injected failure"
    )
    assert received == []
    with serve_smtp(fail={"DATA": 554}) as (host3, port3, _):
        refused = await EmailNotifier(email_config(host3, port3, username="")).check()
    assert refused.message == "E-mail: the server answered 554 injected failure"
    blocked = await EmailNotifier(email_config("169.254.169.254", 25)).check()
    assert not blocked.ok and "not allowed" in blocked.message


@pytest.mark.parametrize("security", ["starttls", "ssl"])
async def test_email_tls_branches(security: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, Any]] = []

    class FakeSMTP:
        pinned = ""

        def __init__(self, **kwargs: Any) -> None:
            seen.append(("init", sorted(kwargs)))

        def connect(self, host: str, port: int) -> None:
            seen.append(("connect", (host, port, self.pinned)))

        def ehlo(self) -> None:
            seen.append(("ehlo", None))

        def starttls(self, context: Any) -> None:
            seen.append(("starttls", context.check_hostname))

        def login(self, user: str, password: str) -> None:
            seen.append(("login", user))

        def send_message(self, mail: EmailMessage) -> None:
            seen.append(("send", mail["To"]))

        def quit(self) -> None:
            raise smtplib.SMTPServerDisconnected("gone")

        def close(self) -> None:
            seen.append(("close", None))

    monkeypatch.setattr(notifications, "_PinnedSMTP", FakeSMTP)
    monkeypatch.setattr(notifications, "_PinnedSMTPSSL", FakeSMTP)
    notifier = EmailNotifier(email_config("127.0.0.1", 465, security=security))
    await notifier.send(notifications.TEST)
    steps = [name for name, _ in seen]
    assert ("connect", ("127.0.0.1", 465, "127.0.0.1")) in seen
    if security == "starttls":
        assert steps == ["init", "connect", "ehlo", "starttls", "ehlo", "login", "send", "close"]
        assert ("starttls", True) in seen
    else:
        assert (
            "init",
            ["context", "local_hostname", "timeout"],
        ) in seen and "starttls" not in steps


def test_smtp_errors_read_as_the_server_reply() -> None:
    """Issue #176 (b): multi-line and text replies on one line; other errors unchanged."""
    multi = smtplib.SMTPAuthenticationError(535, b"5.7.8 Bad\n5.7.8 try again")
    assert notifications._smtp_error(multi) == "the server answered 535 5.7.8 Bad 5.7.8 try again"
    hostile = smtplib.SMTPAuthenticationError(535, b"bad \x1b[31mred\x00 \xff\r\nend")
    assert notifications._smtp_error(hostile) == "the server answered 535 bad [31mred \ufffd end"
    text_reply = smtplib.SMTPResponseException(-1, "")
    assert notifications._smtp_error(text_reply) == "the server answered -1"
    assert notifications._smtp_error(ConnectionRefusedError("refused")) == "refused"
    gone = smtplib.SMTPServerDisconnected()
    assert notifications._smtp_error(gone) == "SMTPServerDisconnected"


@pytest.mark.parametrize(
    ("from_address", "domain"),
    [
        ("Parlarr <parlarr@bücher.example>", "xn--bcher-kva.example"),  # the header is ASCII
        ("parlarr@x..example", "localhost"),  # not IDNA-encodable: the fixed EHLO name
    ],
)
async def test_email_message_id_domain_is_ascii(
    from_address: str, domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[bytes] = []
    monkeypatch.setattr(
        EmailNotifier, "_deliver", lambda self, address, mail: sent.append(mail.as_bytes())
    )
    config = email_config("127.0.0.1", 25, fromAddress=from_address)
    await EmailNotifier(config).send(notifications.TEST)
    assert f"@{domain}>".encode() in sent[0] and b"\nDate: " in sent[0]


def test_email_host_accepts_ipv6_literals_only_as_the_colon_case() -> None:
    """Issue #176 (a): IPv6 literals are hosts; host:port, brackets and zone IDs are not."""
    for host in ("::1", "2001:db8::25", "::ffff:192.0.2.1", " mail.example.com ", "192.0.2.25"):
        assert email_config(host, 25).smtp_host == host.strip()
    for host in ("mail:25", "[::1]", "fe80::1%eth0", "::1:25:", "mail/x", "user@mail"):
        with pytest.raises(ValidationError):
            email_config(host, 25)


def _ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as probe:
            probe.bind(("::1", 0))
    except OSError:
        return False
    return True


@pytest.mark.skipif(not _ipv6_loopback(), reason="no IPv6 loopback on this host")
async def test_email_delivers_to_an_ipv6_literal_host(app: FastAPI, setup_done: SetupDone) -> None:
    """Issue #176 (a): over the Test endpoint, the bracketed netloc passes the outbound check
    and the pinned socket connects over IPv6."""
    from tests.mocks.smtp import serve_smtp

    with serve_smtp(require_auth=SMTP_AUTH, host="::1") as (host, port, received):
        config = email_config(host, port).model_dump(by_alias=True, mode="json")
        config["password"] = SMTP_AUTH[1]
        async with make_client(app, api_key=setup_done.api_key) as http:
            body = {"kind": "email", "config": config}
            response = await http.post("/api/v1/connections/test", json=body)
    assert response.json()["ok"] is True, response.text
    assert len(received) == 1 and received[0]["Message-ID"].endswith("@example.com>")


@pytest.mark.parametrize("host", ["fd00:ec2::254", "::ffff:169.254.169.254", "fe80::1"])
async def test_email_ipv6_metadata_and_link_local_hosts_are_refused(host: str) -> None:
    """Issue #176 (a): an IPv6 literal goes through the same outbound check as a name."""
    result = await EmailNotifier(email_config(host, 25)).check()
    assert not result.ok and "not allowed" in result.message


async def test_email_port_465_is_suggested_for_ssl(app: FastAPI, setup_done: SetupDone) -> None:
    """Issue #176 (c): the form's help text (schema descriptions) names port 465 for SSL."""
    async with make_client(app, api_key=setup_done.api_key) as http:
        kinds = {k["kind"]: k for k in (await http.get("/api/v1/connections/schema")).json()}
    properties = kinds["email"]["schema"]["properties"]
    assert "465" in properties["smtpPort"]["description"]
    assert "465" in properties["security"]["description"]
    assert properties["smtpPort"]["default"] == 587


async def test_email_connection_test_endpoint(
    app: FastAPI, setup_done: SetupDone, smtp_sink: tuple[str, int, list[EmailMessage]]
) -> None:
    """Acceptance 5 for the e-mail kind over HTTP."""
    host, port, received = smtp_sink
    config = email_config(host, port).model_dump(by_alias=True, mode="json")
    async with make_client(app, api_key=setup_done.api_key) as http:
        good = config | {"password": SMTP_AUTH[1]}
        ok = await http.post("/api/v1/connections/test", json={"kind": "email", "config": good})
        assert ok.json()["ok"] is True, ok.text
        bad = config | {"password": "wrong-password"}
        failed = await http.post("/api/v1/connections/test", json={"kind": "email", "config": bad})
        assert failed.json()["ok"] is False and "wrong-password" not in failed.text
        assert failed.json()["message"] == "E-mail: the server answered 535 5.7.8 Bad"
    assert len(received) == 1


async def test_apprise_urls_accept_a_string_or_a_list_over_http(
    app: FastAPI, setup_done: SetupDone, notify_mock: NotifyMock, notify_url: str
) -> None:
    """Issue #100: the form sends ``urls`` as a string; a list is accepted too, not a 422."""
    urls = APPRISE_URLS.splitlines()
    async with make_client(app, api_key=setup_done.api_key) as http:
        for shape in (APPRISE_URLS, urls):
            config = {"serverUrl": notify_url, "urls": shape}
            tested = await http.post(
                "/api/v1/connections/test", json={"kind": "apprise", "config": config}
            )
            assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
        config = {"serverUrl": notify_url, "urls": urls}
        body = {"kind": "apprise", "name": "Apprise", "config": config}
        created = await http.post("/api/v1/connections", json=body)
        assert created.status_code == 201, created.text
        assert created.json()["config"]["urlsSet"] is True
        assert "apprise-secret-pass" not in created.text
        bad = {"kind": "apprise", "config": {"serverUrl": notify_url, "urls": [1, 2]}}
        rejected = await http.post("/api/v1/connections/test", json=bad)
        assert rejected.status_code == 422
    sent = [call.json()["urls"] for call in notify_mock.calls_to("POST", "/notify/")]
    assert sent == [", ".join(urls)] * 2


def test_apprise_splits_urls_on_new_lines_commas_and_spaces_but_not_inside_a_url() -> None:
    """A single-line form field holds several URLs; commas inside one URL stay."""
    urls = "mailto://a@example.com, json://h.example.com/x?to=a,b tgram://1/2\nntfy://t"
    config = AppriseConfig.model_validate({"serverUrl": "http://apprise.lan:8000", "urls": urls})
    assert AppriseNotifier(config).urls == [
        "mailto://a@example.com",
        "json://h.example.com/x?to=a,b",
        "tgram://1/2",
        "ntfy://t",
    ]
    blank = {"serverUrl": "http://apprise.lan:8000", "urls": [" ", ""]}
    assert AppriseConfig.model_validate(blank).urls is None


def test_apprise_url_split_is_linear_and_urls_are_length_limited() -> None:
    """A long run of separators splits quickly (no quadratic regex backtracking)."""
    base = {"serverUrl": "http://apprise.lan:8000"}
    runs = "a://x" + " " * 4000 + "," * 4000 + "b://y"
    config = AppriseConfig.model_validate({**base, "urls": runs})
    started = time.perf_counter()
    assert AppriseNotifier(config).urls == ["a://x", "b://y"]
    assert notifications._split_urls(" ,\t" * 300_000 + "x") == ["x"]
    # Takes milliseconds; the old lookahead regex needed hours for this input. The generous bound
    # keeps the test stable on a loaded machine under coverage.
    assert time.perf_counter() - started < 10
    with pytest.raises(ValidationError):
        AppriseConfig.model_validate({**base, "urls": "a://x" + " " * 8192})
