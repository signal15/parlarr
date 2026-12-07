"""Notifications (02-contracts.md section 11.5): generic webhook, Discord, Telegram, ntfy,
Gotify, email and Apprise URLs (sent through an Apprise API server, so Parlarr needs no
``apprise`` library). HTTP kinds use ``core.http`` via ``ServiceClient``; email uses stdlib
``smtplib`` in a thread and connects to the address ``core.http`` vetted (DNS-rebinding safe).

Every title and message passes through ``core.redact`` before it leaves; callers put only file
names (never full paths) into notifications.
"""

import asyncio
import ipaddress
import math
import re
import smtplib
import socket
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Literal, Protocol

import httpx2
from pydantic import AfterValidator, Field, SecretStr, field_validator

from parlarr import APP_NAME
from parlarr.core import http
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.core.redact import redact, register_secret
from parlarr.integrations.mediaservers import (
    IntegrationError,
    ServiceClient,
    ServiceUrl,
    describe,
    secret_url,
)
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

SMTP_TIMEOUT_S = 30.0
# A fixed EHLO name: socket.getfqdn() can block on DNS for many seconds and reveals the host.
EHLO_NAME = "localhost"


class NotificationEvent(StrEnum):
    JOB_COMPLETED = "job_completed"
    JOB_FAILED = "job_failed"
    BUDGET_CAP = "budget_cap"
    NEW_RECOMMENDATIONS = "new_recommendations"
    MODEL_RETIREMENT = "model_retirement"
    TEST = "test"


class Notification(CamelModel):
    event: NotificationEvent
    title: str
    message: str
    job_id: int | None = None
    cost_usd: float | None = None
    url: str | None = None


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...
    async def check(self) -> CheckResult: ...  # sends a real TEST notification: Test endpoints only
    async def aclose(self) -> None: ...


class NotificationEvents(CamelModel):
    """Which events a notification connection receives."""

    on_job_completed: bool = Field(True, description="When subtitles are ready.")
    on_job_failed: bool = Field(True, description="When a generation job fails.")
    on_budget_cap: bool = Field(True, description="When a budget cap pauses jobs.")
    on_new_recommendations: bool = Field(
        False, description="When new titles are recommended for subtitles."
    )
    on_model_retirement: bool = Field(
        True, description="When a configured translation model is retired or about to be."
    )
    allow_link_local: bool = Field(
        False, description="Allow link-local and cloud metadata addresses (normally refused)."
    )

    def wants(self, event: NotificationEvent) -> bool:
        return event is NotificationEvent.TEST or bool(getattr(self, f"on_{event.value}", False))


type Text = Annotated[str, Field(max_length=256)]
type SecretUrl = Annotated[SecretStr | None, AfterValidator(secret_url)]


class WebhookNotifyConfig(NotificationEvents):
    url: SecretUrl = Field(None, description="Address that receives a JSON POST or PUT.")
    method: Literal["POST", "PUT"] = "POST"


class DiscordConfig(NotificationEvents):
    webhook_url: SecretUrl = Field(
        None, description="Channel settings → Integrations → Webhooks → Copy Webhook URL"
    )
    username: Text = Field(APP_NAME, min_length=1, description="Name the messages appear under.")


class TelegramConfig(NotificationEvents):
    bot_token: SecretStr | None = Field(None, description="The token @BotFather gave you.")
    chat_id: str = Field(min_length=1, max_length=64, description="Chat, group or channel id.")
    api_base_url: ServiceUrl = Field(
        "https://api.telegram.org",
        description="Telegram Bot API server (change only for a self-hosted one).",
        json_schema_extra={"x-advanced": True},
    )


class NtfyConfig(NotificationEvents):
    server_url: ServiceUrl = Field("https://ntfy.sh", description="ntfy server address.")
    topic: str = Field(min_length=1, max_length=64, pattern=r"^[-_A-Za-z0-9]+$")
    access_token: SecretStr | None = Field(None, description="Only for protected topics.")
    priority: int = Field(3, ge=1, le=5)


class GotifyConfig(NotificationEvents):
    server_url: ServiceUrl = Field(description="Gotify server address.")
    app_token: SecretStr | None = Field(None, description="Apps → the application's token")
    priority: int = Field(5, ge=0, le=10)


def _address(value: str) -> str:
    value = value.strip()
    _, address = parseaddr(value)
    if not address or "@" not in address or any(c in value for c in "\r\n"):
        raise ValueError("enter an e-mail address")
    return value


type Address = Annotated[str, Field(max_length=320), AfterValidator(_address)]


class EmailConfig(NotificationEvents):
    smtp_host: str = Field(
        min_length=1,
        max_length=253,
        description="Mail server name or IP address (an IPv6 address without brackets).",
    )
    smtp_port: int = Field(
        587, ge=1, le=65535, description="Usually 587 for STARTTLS and 465 for SSL/TLS."
    )
    security: Literal["starttls", "ssl", "none"] = Field(
        "starttls", description="SSL/TLS usually needs port 465."
    )
    username: str = Field("", max_length=320)
    password: SecretStr | None = None
    from_address: Address
    to_addresses: list[Address] = Field(min_length=1, max_length=50)

    @field_validator("smtp_host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip()
        bad = any(c in value for c in "/@% \r\n")
        if ":" in value:  # only an IPv6 literal has a colon; "host:port" goes in two fields
            try:
                ipaddress.IPv6Address(value)
            except ValueError:
                bad = True
        if bad:
            raise ValueError("enter a host name or IP address only")
        return value


class AppriseConfig(NotificationEvents):
    server_url: ServiceUrl = Field(
        description="Apprise API server, e.g. http://apprise:8000 (the caronc/apprise-api "
        "container)."
    )
    urls: SecretStr | None = Field(
        None,
        max_length=8192,
        description="Apprise URLs, separated by new lines, commas or spaces.",
    )

    @field_validator("urls", mode="before")
    @classmethod
    def _join_url_list(cls, value: Any) -> Any:
        """Accepts a list of Apprise URLs as well as the string (issue #100): one per line."""
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return "\n".join(item.strip() for item in value if item.strip()) or None
        return value


# --- notifiers ---


def _instance_name() -> str:
    try:
        return get_service().get_cached(GeneralSettings).instance_name
    except RuntimeError, KeyError:  # settings not loaded (CLI, unit tests)
        return APP_NAME


def format_usd(usd: float) -> str:
    """USD for messages, like the UI's ``formatUsd``: 2 decimals at $1 or more, up to 4
    significant digits below, so a $0.001 cap reads "$0.001" and not "$0.00"."""
    if not 0 < usd < 1:
        return f"${usd:,.2f}"
    digits = max(2, 3 - math.floor(math.log10(usd)))
    whole, _, fraction = f"{usd:.{digits}f}".rstrip("0").partition(".")
    return f"${whole}.{fraction.ljust(2, '0')}"


def _clean(notification: Notification) -> tuple[str, str]:
    return redact(notification.title)[:250], redact(notification.message)[:3500]


TEST = Notification(
    event=NotificationEvent.TEST,
    title=f"{APP_NAME} test notification",
    message=f"{APP_NAME} can send notifications to this connection.",
)


class _HttpNotifier(ServiceClient):
    async def check(self) -> CheckResult:
        try:
            await self.send(TEST)
        except IntegrationError as exc:
            return CheckResult(ok=False, message=exc.message)
        return CheckResult(ok=True, message=f"{self.service} accepted a test notification")

    async def send(self, notification: Notification) -> None:
        raise NotImplementedError


def _secret(value: SecretStr | None) -> str:
    return value.get_secret_value() if value is not None else ""


class WebhookNotifier(_HttpNotifier):
    service = "Webhook"

    def __init__(self, config: WebhookNotifyConfig) -> None:
        self.url, self.method = _secret(config.url), config.method
        super().__init__("", allow_link_local=config.allow_link_local, secrets=[self.url])

    async def send(self, notification: Notification) -> None:
        if not self.url:
            raise IntegrationError("Webhook: no URL is set")
        title, message = _clean(notification)
        body = {
            "app": APP_NAME,
            "instanceName": _instance_name(),
            "event": notification.event.value,
            "title": title,
            "message": message,
            "jobId": notification.job_id,
            "costUsd": notification.cost_usd,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        await self._request(self.method, self.url, json=body)


class DiscordNotifier(_HttpNotifier):
    service = "Discord"
    COLOURS: ClassVar[dict[NotificationEvent, int]] = {
        NotificationEvent.JOB_COMPLETED: 0x2F9E44,
        NotificationEvent.JOB_FAILED: 0xE03131,
        NotificationEvent.BUDGET_CAP: 0xF08C00,
        NotificationEvent.MODEL_RETIREMENT: 0xF08C00,
    }

    def __init__(self, config: DiscordConfig) -> None:
        self.url, self.username = _secret(config.webhook_url), config.username
        super().__init__("", allow_link_local=config.allow_link_local, secrets=[self.url])

    async def send(self, notification: Notification) -> None:
        if not self.url:
            raise IntegrationError("Discord: no webhook URL is set")
        title, message = _clean(notification)
        embed = {
            "title": title,
            "description": message,
            "color": self.COLOURS.get(notification.event, 0x1971C2),
        }
        await self._request("POST", self.url, json={"username": self.username, "embeds": [embed]})


class TelegramNotifier(_HttpNotifier):
    service = "Telegram"

    def __init__(self, config: TelegramConfig) -> None:
        self.token, self.chat_id = _secret(config.bot_token), config.chat_id
        super().__init__(
            config.api_base_url, allow_link_local=config.allow_link_local, secrets=[self.token]
        )

    async def send(self, notification: Notification) -> None:
        if not self.token:
            raise IntegrationError("Telegram: no bot token is set")
        title, message = _clean(notification)
        body = {
            "chat_id": self.chat_id,
            "text": f"{title}\n\n{message}",
            "disable_web_page_preview": True,
        }
        await self._request("POST", f"/bot{self.token}/sendMessage", json=body)


class NtfyNotifier(_HttpNotifier):
    service = "ntfy"
    TAGS: ClassVar[dict[NotificationEvent, str]] = {
        NotificationEvent.JOB_COMPLETED: "white_check_mark",
        NotificationEvent.JOB_FAILED: "x",
        NotificationEvent.BUDGET_CAP: "money_with_wings",
        NotificationEvent.MODEL_RETIREMENT: "warning",
    }

    def __init__(self, config: NtfyConfig) -> None:
        token = _secret(config.access_token)
        self.topic, self.priority = config.topic, config.priority
        super().__init__(
            config.server_url,
            allow_link_local=config.allow_link_local,
            headers={"Authorization": f"Bearer {token}"} if token else None,
            secrets=[token],
        )

    async def send(self, notification: Notification) -> None:
        title, message = _clean(notification)
        body: dict[str, Any] = {
            "topic": self.topic,
            "title": title,
            "message": message,
            "priority": self.priority,
        }
        if tag := self.TAGS.get(notification.event):
            body["tags"] = [tag]
        await self._request("POST", "/", json=body)


class GotifyNotifier(_HttpNotifier):
    service = "Gotify"

    def __init__(self, config: GotifyConfig) -> None:
        token = _secret(config.app_token)
        self.priority = config.priority
        super().__init__(
            config.server_url,
            allow_link_local=config.allow_link_local,
            headers={"X-Gotify-Key": token} if token else None,
            secrets=[token],
        )

    async def send(self, notification: Notification) -> None:
        title, message = _clean(notification)
        body = {"title": title, "message": message, "priority": self.priority}
        await self._request("POST", "/message", json=body)


_URL_SEPARATOR = re.compile(r"[\s,]+")
_URL_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)


def _split_urls(text: str) -> list[str]:
    """Splits Apprise URLs on new lines, and on commas or spaces where the next URL's scheme starts.

    A single-line form field holds several URLs, so commas inside one URL must survive. Each
    separator run is matched once and the scheme is checked only at its end, which keeps this
    linear in the input (a lookahead after ``[\\s,]+`` backtracks quadratically on long runs).
    """
    urls: list[str] = []
    for line in text.splitlines():
        start = 0
        for gap in _URL_SEPARATOR.finditer(line):
            if _URL_SCHEME.match(line, gap.end()):
                urls.append(line[start : gap.start()])
                start = gap.end()
        urls.append(line[start:])
    return [url.strip(" \t,") for url in urls if url.strip(" \t,")]


class AppriseNotifier(_HttpNotifier):
    service = "Apprise"
    TYPES: ClassVar[dict[NotificationEvent, str]] = {
        NotificationEvent.JOB_COMPLETED: "success",
        NotificationEvent.JOB_FAILED: "failure",
        NotificationEvent.BUDGET_CAP: "warning",
        NotificationEvent.MODEL_RETIREMENT: "warning",
    }

    def __init__(self, config: AppriseConfig) -> None:
        self.urls = _split_urls(_secret(config.urls))
        super().__init__(
            config.server_url, allow_link_local=config.allow_link_local, secrets=self.urls
        )

    async def send(self, notification: Notification) -> None:
        if not self.urls:
            raise IntegrationError("Apprise: no Apprise URLs are set")
        title, message = _clean(notification)
        body = {
            "urls": ", ".join(self.urls),
            "title": title,
            "body": message,
            "type": self.TYPES.get(notification.event, "info"),
        }
        await self._request("POST", "/notify/", json=body)


# --- email ---


class _PinnedSMTP(smtplib.SMTP):
    """Connects to a vetted address while TLS still checks the configured host name."""

    pinned = ""

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return socket.create_connection((self.pinned, port), timeout, self.source_address)


class _PinnedSMTPSSL(smtplib.SMTP_SSL):
    pinned = ""

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        plain = socket.create_connection((self.pinned, port), timeout, self.source_address)
        return self.context.wrap_socket(plain, server_hostname=host)


def _smtp_error(exc: OSError | smtplib.SMTPException) -> str:
    """The server's own reply ("the server answered 535 5.7.8 Bad"), not smtplib's tuple."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused) and exc.recipients:
        exc = smtplib.SMTPResponseException(*next(iter(exc.recipients.values())))
    if not isinstance(exc, smtplib.SMTPResponseException):
        return describe(exc)
    text = exc.smtp_error
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    # The reply can come from a network attacker (the plaintext STARTTLS answer): control
    # characters such as ESC would reach the console log raw, so they become spaces.
    text = "".join(c if c.isprintable() else " " for c in str(text))
    reply = " ".join([str(exc.smtp_code), *text.split()])  # multi-line replies on one line
    return describe(smtplib.SMTPException(f"the server answered {reply}"))  # redacted, capped


class EmailNotifier:
    service = "E-mail"

    def __init__(self, config: EmailConfig) -> None:
        self.config = config
        register_secret(_secret(config.password))

    async def aclose(self) -> None:
        return None

    async def check(self) -> CheckResult:
        try:
            await self.send(TEST)
        except IntegrationError as exc:
            return CheckResult(ok=False, message=exc.message)
        return CheckResult(ok=True, message="the mail server accepted a test message")

    async def send(self, notification: Notification) -> None:
        config = self.config
        policy = http.OutboundPolicy(allow_link_local=config.allow_link_local)
        host = config.smtp_host
        try:
            netloc = f"[{host}]" if ":" in host else host  # IPv6 literal (see EmailConfig)
            addresses = await http.validate_url(f"http://{netloc}:{config.smtp_port}", policy)
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise IntegrationError(f"E-mail: address not allowed: {describe(exc)}") from None
        title, message = _clean(notification)
        mail = EmailMessage()
        mail["Subject"] = " ".join(title.split())
        mail["From"] = config.from_address
        mail["To"] = ", ".join(config.to_addresses)
        # RFC 5322 requires Date; spam filters penalise mail without a Message-ID. The ID uses
        # the sender's domain (socket.getfqdn() can block on DNS and reveals the host).
        mail["Date"] = formatdate(localtime=True)
        domain = parseaddr(config.from_address)[1].rpartition("@")[2]
        try:
            domain = domain.encode("idna").decode()  # the header must be ASCII
        except UnicodeError:
            domain = ""
        mail["Message-ID"] = make_msgid(domain=domain or EHLO_NAME)
        mail.set_content(message)
        try:
            await asyncio.to_thread(self._deliver, str(addresses[0]), mail)
        except (OSError, smtplib.SMTPException) as exc:
            raise IntegrationError(f"E-mail: {_smtp_error(exc)}") from None

    def _deliver(self, address: str, mail: EmailMessage) -> None:
        config = self.config
        context = ssl.create_default_context()
        smtp: _PinnedSMTP | _PinnedSMTPSSL
        if config.security == "ssl":
            smtp = _PinnedSMTPSSL(local_hostname=EHLO_NAME, timeout=SMTP_TIMEOUT_S, context=context)
        else:
            smtp = _PinnedSMTP(local_hostname=EHLO_NAME, timeout=SMTP_TIMEOUT_S)
        smtp.pinned = address
        try:
            smtp.connect(config.smtp_host, config.smtp_port)
            smtp.ehlo()
            if config.security == "starttls":
                smtp.starttls(context=context)
                smtp.ehlo()
            if config.username:
                smtp.login(config.username, _secret(config.password))
            smtp.send_message(mail)
        finally:
            try:
                smtp.quit()
            except OSError, smtplib.SMTPException:
                smtp.close()


NOTIFIER_KINDS: dict[str, tuple[str, type[CamelModel], Any]] = {
    "webhook": ("Webhook", WebhookNotifyConfig, WebhookNotifier),
    "discord": ("Discord", DiscordConfig, DiscordNotifier),
    "telegram": ("Telegram", TelegramConfig, TelegramNotifier),
    "ntfy": ("ntfy", NtfyConfig, NtfyNotifier),
    "gotify": ("Gotify", GotifyConfig, GotifyNotifier),
    "email": ("E-mail", EmailConfig, EmailNotifier),
    "apprise": ("Apprise", AppriseConfig, AppriseNotifier),
}
